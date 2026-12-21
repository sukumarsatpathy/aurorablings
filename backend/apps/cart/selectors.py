"""
cart.selectors
~~~~~~~~~~~~~~
Read-only queries for the cart system.
"""

from __future__ import annotations

from decimal import Decimal
from django.db.models import Sum, F, ExpressionWrapper, DecimalField
from core.logging import get_logger
from core.media import build_media_url

from .models import Cart, CartItem, CartStatus

logger = get_logger(__name__)

# ─────────────────────────────────────────────────────────────
#  Cart retrieval
# ─────────────────────────────────────────────────────────────

def get_cart_for_user(user) -> Cart | None:
    """Return the active cart for an authenticated user."""
    qs = (
        Cart.objects
        .prefetch_related(
            "items__variant__attribute_values__attribute",
            "items__variant__product__media__attribute_values",
        )
        .filter(user=user, status=CartStatus.ACTIVE)
        .order_by("-updated_at", "-created_at")
    )
    try:
        return qs.get()
    except Cart.DoesNotExist:
        return None
    except Cart.MultipleObjectsReturned:
        chosen = qs.first()
        logger.warning(
            "multiple_active_user_carts_detected",
            user_id=str(getattr(user, "id", "")),
            chosen_cart_id=str(chosen.id) if chosen else "",
            active_count=qs.count(),
        )
        return chosen


def get_cart_by_session(session_key: str) -> Cart | None:
    """Return an active, non-expired guest cart by session key."""
    from django.utils import timezone
    qs = (
        Cart.objects
        .prefetch_related(
            "items__variant__attribute_values__attribute",
            "items__variant__product__media__attribute_values",
        )
        .filter(session_key=session_key, status=CartStatus.ACTIVE)
        .order_by("-updated_at", "-created_at")
    )
    try:
        cart = qs.get()
    except Cart.DoesNotExist:
        return None
    except Cart.MultipleObjectsReturned:
        cart = qs.first()
        logger.warning(
            "multiple_active_session_carts_detected",
            session_key=(session_key or "")[:12],
            chosen_cart_id=str(cart.id) if cart else "",
            active_count=qs.count(),
        )

    if not cart:
        return None

    if cart.is_expired:
        cart.status = CartStatus.ABANDONED
        cart.save(update_fields=["status"])
        return None
    return cart


def get_cart_by_id(cart_id) -> Cart | None:
    try:
        return Cart.objects.get(id=cart_id)
    except Cart.DoesNotExist:
        return None


# ─────────────────────────────────────────────────────────────
#  Cart totals
# ─────────────────────────────────────────────────────────────

def calculate_cart_totals(cart: Cart, *, request=None) -> dict:
    """
    Compute all cart totals in one DB round-trip.

    Returns:
        {
            "item_count":        int,    total units
            "line_count":        int,    distinct variants
            "subtotal":          Decimal,
            "original_subtotal": Decimal,  (based on compare_at_price)
            "savings":           Decimal,
            "items": [
                {
                    "id", "variant_id", "sku", "product_name", "product_slug",
                    "variant_name", "quantity", "unit_price",
                    "compare_at_price", "line_total", "is_price_stale",
                    "thumbnail"
                }
            ]
        }
    """
    items = list(
        cart.items
        .select_related(
            "variant__product__category",
            "hamper_slot__category",
        )
        .prefetch_related(
            "variant__attribute_values__attribute",
            "variant__product__media__attribute_values",
        )
    )

    item_count        = sum(i.quantity for i in items)
    subtotal          = sum(i.line_total for i in items)
    original_subtotal = sum(
        (i.compare_at_price or i.unit_price) * i.quantity for i in items
    )
    savings = max(Decimal("0"), original_subtotal - subtotal)

    return {
        "item_count":        item_count,
        "line_count":        len(items),
        "subtotal":          subtotal,
        "original_subtotal": original_subtotal,
        "savings":           savings,
        "items":             [_serialise_item(i, request=request) for i in items],
    }


def _serialise_item(item: CartItem, *, request=None) -> dict:
    """Build a lightweight dict for a CartItem — avoids circular import with serializers."""
    variant = item.variant
    product = variant.product

    # Primary image
    media_qs = product.media.all()
    primary  = next((m for m in media_qs if m.is_primary), None) or (media_qs[0] if media_qs else None)
    thumbnail_url = build_media_url(primary.image, request=request) if primary and primary.image else None

    # Attribute label (e.g. "Red / M")
    av_labels = " / ".join(
        av.value for av in variant.attribute_values.all()
    )

    return {
        "id":              str(item.id),
        "variant_id":      str(variant.id),
        "sku":             variant.sku,
        "product_name":    product.name,
        "product_slug":    product.slug,
        "variant_name":    av_labels or variant.name or product.name,
        "quantity":        item.quantity,
        "unit_price":      item.unit_price,
        "compare_at_price": item.compare_at_price,
        "line_total":      item.line_total,
        "is_price_stale":  item.is_price_stale,
        "thumbnail":       thumbnail_url,
        # Hamper grouping: null for a loose line. A hamper's box line has
        # hamper_id set and hamper_slot_id null.
        "hamper_id":       str(item.hamper_id) if item.hamper_id else None,
        "hamper_slot_id":  str(item.hamper_slot_id) if item.hamper_slot_id else None,
        "hamper_slot_label": (
            (item.hamper_slot.label or item.hamper_slot.category.name) if item.hamper_slot_id else ""
        ),
    }


def serialise_hampers(cart: Cart, item_rows: list[dict]) -> list[dict]:
    """
    Group serialised cart lines (from calculate_cart_totals) into hampers.

    Each hamper: its box line, packed lines, how full it is and what room is
    left — enough for the cart page to draw the block without more requests.
    """
    from .hampers import _as_contents, _contents, fit

    hampers = list(
        cart.hampers
        .select_related("template")
        .prefetch_related("template__slots__category")
        .order_by("created_at")
    )
    if not hampers:
        return []

    rows_by_hamper: dict = {}
    for row in item_rows:
        if row.get("hamper_id"):
            rows_by_hamper.setdefault(row["hamper_id"], []).append(row)

    out = []
    for hamper in hampers:
        template = hamper.template
        rows = rows_by_hamper.get(str(hamper.id), [])
        box = next((r for r in rows if not r["hamper_slot_id"]), None)
        contents = [r for r in rows if r["hamper_slot_id"]]
        slots = list(template.slots.all())
        capacity = sum(slot.quantity for slot in slots)
        packed = sum(r["quantity"] for r in contents)
        result = fit(template, _as_contents(_contents(hamper)))
        out.append({
            "id": str(hamper.id),
            "template": {
                "id": str(template.id),
                "name": template.name,
                "slug": template.slug,
                "is_active": template.is_active,
                "slots": [
                    {
                        "slot_id": str(slot.id),
                        "category_id": str(slot.category_id),
                        "label": slot.label or slot.category.name,
                        "capacity": slot.quantity,
                    }
                    for slot in slots
                ],
            },
            "gift_message": hamper.gift_message,
            "box": box,
            "items": contents,
            "capacity": capacity,
            "packed_count": packed,
            "is_empty": packed == 0,
            "is_over_capacity": result.status == "too_many",
            "room_left": result.as_dict()["room_left"],
            "total": sum((Decimal(str(r["line_total"])) for r in rows), Decimal("0")),
        })
    return out
