"""
catalog.hampers
~~~~~~~~~~~~~~~
Hamper box templates: selectors and admin services.

A template = a box product variant + slots ("room for N of category X").
Packing hampers in carts and orders lives in the cart / orders apps; this
module only manages what each box is and what it can hold.
"""

from django.core.exceptions import ValidationError as DjangoValidationError
from django.db import transaction
from django.db.models import Prefetch
from django.utils.text import slugify

from core.exceptions import NotFoundError, ValidationError
from core.logging import get_logger

from .models import Category, HamperSlot, HamperTemplate, ProductVariant

logger = get_logger(__name__)


# ─────────────────────────────────────────────────────────────
#  Switch
# ─────────────────────────────────────────────────────────────

def hampers_enabled() -> bool:
    """The `hampers_enabled` AppSetting (off by default, fail-closed)."""
    try:
        from apps.features.services import get_setting
        value = get_setting("hampers_enabled", default=False)
    except Exception:
        return False
    if isinstance(value, str):
        return value.strip().lower() in {"1", "true", "yes", "on"}
    return bool(value)


# ─────────────────────────────────────────────────────────────
#  Selectors
# ─────────────────────────────────────────────────────────────

def _base_queryset():
    return (
        HamperTemplate.objects
        .select_related("box_variant__product")
        .prefetch_related(
            Prefetch("slots", queryset=HamperSlot.objects.select_related("category")),
            "box_variant__product__media",
        )
    )


def list_templates(*, active_only: bool = True):
    qs = _base_queryset()
    if active_only:
        qs = qs.filter(
            is_active=True,
            box_variant__is_active=True,
            box_variant__product__is_active=True,
            box_variant__product__deleted_at__isnull=True,
        )
    return qs.order_by("sort_order", "name")


def get_template(*, template_id=None, slug=None, active_only: bool = False):
    qs = list_templates(active_only=active_only)
    try:
        if template_id is not None:
            return qs.get(id=template_id)
        return qs.get(slug=slug)
    except (HamperTemplate.DoesNotExist, ValueError, DjangoValidationError):  # bad UUID
        return None


# ─────────────────────────────────────────────────────────────
#  Services
# ─────────────────────────────────────────────────────────────

def _resolve_box_variant(box_variant_id, *, current: HamperTemplate | None = None) -> ProductVariant:
    try:
        variant = ProductVariant.objects.select_related("product").get(id=box_variant_id)
    except (ProductVariant.DoesNotExist, ValueError, DjangoValidationError):
        raise ValidationError(
            "Box product not found.", extra={"box_variant_id": ["Box product not found."]},
        )
    existing = HamperTemplate.objects.filter(box_variant=variant)
    if current is not None:
        existing = existing.exclude(id=current.id)
    if existing.exists():
        raise ValidationError(
            "This box product is already used by another hamper.",
            extra={"box_variant_id": ["This box product is already used by another hamper."]},
        )
    return variant


def _validate_slots(slots: list[dict], box_variant: ProductVariant) -> list[dict]:
    if not slots:
        raise ValidationError(
            "A hamper needs at least one slot.", extra={"slots": ["Add at least one slot."]},
        )
    category_ids = [str(s["category_id"]) for s in slots]
    if len(set(category_ids)) != len(category_ids):
        raise ValidationError(
            "Each category can appear only once per hamper — raise its quantity instead.",
            extra={"slots": ["Duplicate category."]},
        )
    categories = {str(c.id): c for c in Category.all_objects.filter(id__in=category_ids)}
    missing = [cid for cid in category_ids if cid not in categories]
    if missing:
        raise ValidationError("Category not found.", extra={"slots": ["Category not found."]})
    box_category_id = str(box_variant.product.category_id) if box_variant.product_id else ""
    if box_category_id and box_category_id in categories:
        raise ValidationError(
            "A slot cannot use the hamper boxes' own category.",
            extra={"slots": ["A slot cannot use the box's own category."]},
        )
    resolved = []
    for index, slot in enumerate(slots):
        resolved.append({
            "category": categories[str(slot["category_id"])],
            "quantity": int(slot.get("quantity") or 1),
            "label": (slot.get("label") or "").strip(),
            "sort_order": int(slot.get("sort_order", index) or 0),
        })
    return resolved


def _unique_slug(base: str, *, exclude_id=None) -> str:
    base = slugify(base)[:130] or "hamper"
    slug, n = base, 2
    qs = HamperTemplate.objects.all()
    if exclude_id:
        qs = qs.exclude(id=exclude_id)
    while qs.filter(slug=slug).exists():
        slug = f"{base}-{n}"
        n += 1
    return slug


def _replace_slots(template: HamperTemplate, slots: list[dict]) -> None:
    keep = {}
    for slot in slots:
        obj, _ = HamperSlot.objects.update_or_create(
            template=template,
            category=slot["category"],
            defaults={
                "quantity": slot["quantity"],
                "label": slot["label"],
                "sort_order": slot["sort_order"],
            },
        )
        keep[obj.id] = obj
    # Removed slots: packed cart lines pointing at them keep working
    # (CartItem.hamper_slot is SET_NULL); orders hold a label snapshot.
    template.slots.exclude(id__in=list(keep)).delete()


@transaction.atomic
def create_template(*, box_variant_id, name: str, slots: list[dict], slug: str = "",
                    description: str = "", is_active: bool = True, sort_order: int = 0) -> HamperTemplate:
    box_variant = _resolve_box_variant(box_variant_id)
    resolved = _validate_slots(slots, box_variant)
    template = HamperTemplate.objects.create(
        box_variant=box_variant,
        name=name.strip(),
        slug=_unique_slug(slug or name),
        description=description,
        is_active=is_active,
        sort_order=sort_order,
    )
    _replace_slots(template, resolved)
    logger.info("hamper_template_created", template_id=str(template.id), name=template.name)
    return get_template(template_id=template.id)


@transaction.atomic
def update_template(*, template: HamperTemplate, **fields) -> HamperTemplate:
    template = HamperTemplate.objects.select_for_update().get(id=template.id)
    box_variant = template.box_variant
    if "box_variant_id" in fields:
        box_variant = _resolve_box_variant(fields.pop("box_variant_id"), current=template)
        template.box_variant = box_variant
    slots = fields.pop("slots", None)
    if "slug" in fields:
        template.slug = _unique_slug(fields.pop("slug") or template.name, exclude_id=template.id)
    for key in ("name", "description", "is_active", "sort_order"):
        if key in fields:
            setattr(template, key, fields[key].strip() if key == "name" else fields[key])
    template.save()
    if slots is not None:
        _replace_slots(template, _validate_slots(slots, box_variant))
    logger.info("hamper_template_updated", template_id=str(template.id))
    return get_template(template_id=template.id)


@transaction.atomic
def delete_template(*, template: HamperTemplate) -> None:
    """
    Delete a template that was never used. Once any cart holds it, it can only
    be deactivated (orders keep a snapshot, but live carts point at it).
    """
    if template.cart_hampers.exists():
        raise ValidationError(
            "This hamper is in customers' carts. Turn it off (inactive) instead of deleting it.",
        )
    template_id = str(template.id)
    template.delete()
    logger.info("hamper_template_deleted", template_id=template_id)
