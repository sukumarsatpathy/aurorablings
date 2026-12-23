"""
cart.hampers
~~~~~~~~~~~~
Packing cart items into hamper boxes.

Model recap
-----------
A CartHamper groups ordinary CartItem rows: one row for the box (hamper_slot
NULL) and one row per packed product (hamper_slot set). Because they are plain
cart lines, every existing total — subtotal, coupons, surcharges, stock checks
— already counts them.

Rules (decided 2026-12-21)
--------------------------
* A box's slots are a MAXIMUM. A hamper may be packed partly; at checkout it
  needs at least one item.
* An item fits a slot when its product's category is the slot's category or a
  sub-category of it.
* Items that fit no slot stay in the cart as normal (loose) items.
* A cart may hold several hampers, each with its own gift message.

Public API
----------
fit(template, contents)                         pure check, no writes
suggest_template(contents, exclude=...)         smallest box holding everything
add_hamper(cart, template_id, ...)              box (+ optional packing)
pack_items(cart, hamper_id, lines)              loose → hamper (splits lines)
unpack_items(cart, hamper_id, item_ids=None)    hamper → loose (merges lines)
swap_box(cart, hamper_id, template_id)          upgrade / downgrade
remove_hamper(cart, hamper_id)                  contents go back loose
set_gift_message(cart, hamper_id, message)
build_hamper(cart, template, contents, ...)     direct build (POS / admin temp carts)
gift_options(cart, hamper_id=None)              boxes to offer for this cart (no writes)
gift_wrap(cart, template_id, ...)               put the whole cart into one box
set_packed_quantity(cart, hamper_id, item_id, quantity)
hamper_errors(cart)                             checkout blockers
"""

from __future__ import annotations

from collections import OrderedDict
from dataclasses import dataclass, field

from django.core.exceptions import ValidationError as DjangoValidationError
from django.db import transaction

from core.exceptions import NotFoundError, ValidationError
from core.logging import get_logger

from .models import Cart, CartHamper, CartItem

logger = get_logger(__name__)

MAX_GIFT_MESSAGE = 300


# ─────────────────────────────────────────────────────────────
#  Fit check (pure)
# ─────────────────────────────────────────────────────────────

def _category_chain(category) -> list:
    """The category and its ancestors, nearest first (cycle-safe, depth ≤ 10)."""
    chain, seen = [], set()
    node = category
    while node is not None and node.id not in seen and len(chain) < 10:
        chain.append(node.id)
        seen.add(node.id)
        node = getattr(node, "parent", None)
    return chain


@dataclass
class FitResult:
    status: str                                    # "fits" | "too_many" | "empty"
    placed: list = field(default_factory=list)     # [{variant, slot, quantity}]
    overflow: list = field(default_factory=list)   # [{variant, quantity, reason}]
    room_left: list = field(default_factory=list)  # [{slot, remaining}]

    @property
    def fits(self) -> bool:
        return self.status == "fits"

    def as_dict(self) -> dict:
        def v(variant):
            return {
                "variant_id": str(variant.id),
                "sku": variant.sku,
                "product_name": variant.product.name,
            }

        def s(slot):
            return {
                "slot_id": str(slot.id),
                "category_id": str(slot.category_id),
                "label": slot.label or slot.category.name,
                "capacity": slot.quantity,
            }

        return {
            "status": self.status,
            "fits": self.fits,
            "placed": [{**v(p["variant"]), **s(p["slot"]), "quantity": p["quantity"]} for p in self.placed],
            "overflow": [{**v(o["variant"]), "quantity": o["quantity"], "reason": o["reason"]} for o in self.overflow],
            "room_left": [{**s(r["slot"]), "remaining": r["remaining"]} for r in self.room_left],
        }


def fit(template, contents: list[tuple], *, used: dict | None = None) -> FitResult:
    """
    Place `contents` — [(variant, quantity), …] — into `template`'s slots.

    Most specific slot wins: an item in "Earrings › Studs" goes to a "Studs"
    slot before an "Earrings" slot. `used` ({slot_id: units}) is space already
    taken by items packed earlier. Nothing is written.
    """
    used = used or {}
    slots = list(template.slots.select_related("category").all())
    remaining = {slot.id: max(0, slot.quantity - used.get(slot.id, 0)) for slot in slots}
    by_category: dict = {}
    for slot in slots:
        by_category.setdefault(slot.category_id, []).append(slot)

    placed: "OrderedDict[tuple, dict]" = OrderedDict()
    overflow: list[dict] = []
    total = 0

    for variant, quantity in contents:
        quantity = int(quantity or 0)
        if quantity < 1:
            continue
        total += quantity
        category = getattr(variant.product, "category", None)
        candidates = [slot for cid in _category_chain(category) for slot in by_category.get(cid, [])]
        if not candidates:
            overflow.append({"variant": variant, "quantity": quantity, "reason": "no_slot"})
            continue
        left = quantity
        for slot in candidates:
            if left == 0:
                break
            take = min(left, remaining[slot.id])
            if take:
                key = (variant.id, slot.id)
                entry = placed.setdefault(key, {"variant": variant, "slot": slot, "quantity": 0})
                entry["quantity"] += take
                remaining[slot.id] -= take
                left -= take
        if left:
            overflow.append({"variant": variant, "quantity": left, "reason": "slot_full"})

    if overflow:
        status = "too_many"
    elif total == 0:
        status = "empty"
    else:
        status = "fits"

    return FitResult(
        status=status,
        placed=list(placed.values()),
        overflow=overflow,
        room_left=[{"slot": slot, "remaining": remaining[slot.id]} for slot in slots if remaining[slot.id] > 0],
    )


def suggest_template(contents: list[tuple], *, exclude_id=None):
    """Smallest active box (by capacity, then box price) that holds all `contents`."""
    from apps.catalog import hampers as catalog_hampers

    candidates = list(catalog_hampers.list_templates(active_only=True))
    if exclude_id:
        candidates = [t for t in candidates if t.id != exclude_id]
    candidates.sort(key=lambda t: (sum(s.quantity for s in t.slots.all()), t.box_variant.effective_price))
    for template in candidates:
        if fit(template, contents).status in ("fits", "empty") and contents:
            return template
    return None


# ─────────────────────────────────────────────────────────────
#  Helpers
# ─────────────────────────────────────────────────────────────

def _get_template(template_id, *, require_active=True):
    from apps.catalog import hampers as catalog_hampers

    template = catalog_hampers.get_template(template_id=template_id, active_only=require_active)
    if template is None:
        raise NotFoundError("This hamper box is not available.")
    return template


def _get_hamper(cart: Cart, hamper_id) -> CartHamper:
    try:
        return (
            CartHamper.objects
            .select_for_update()
            .select_related("template__box_variant__product")
            .get(id=hamper_id, cart=cart)
        )
    except (CartHamper.DoesNotExist, ValueError, DjangoValidationError):
        raise NotFoundError("Hamper not found in this cart.")


def _contents(hamper: CartHamper) -> list[CartItem]:
    return list(
        hamper.items
        .filter(hamper_slot__isnull=False)
        .select_related("variant__product__category__parent", "hamper_slot__category")
    )


def _box_line(hamper: CartHamper) -> CartItem | None:
    return hamper.items.filter(hamper_slot__isnull=True).select_related("variant").first()


def _as_contents(lines) -> list[tuple]:
    merged: "OrderedDict" = OrderedDict()
    for line in lines:
        key = line.variant_id
        if key in merged:
            merged[key] = (merged[key][0], merged[key][1] + line.quantity)
        else:
            merged[key] = (line.variant, line.quantity)
    return list(merged.values())


def variant_quantity_in_cart(cart: Cart, variant_id, *, exclude_item_id=None) -> int:
    """Units of a variant across every line of the cart (loose + all hampers)."""
    from django.db.models import Sum

    qs = CartItem.objects.filter(cart=cart, variant_id=variant_id)
    if exclude_item_id:
        qs = qs.exclude(id=exclude_item_id)
    return int(qs.aggregate(total=Sum("quantity"))["total"] or 0)


def _check_stock(variant, total_quantity: int, warehouse_id=None) -> None:
    from .services import _validate_stock
    _validate_stock(variant, total_quantity, warehouse_id)


def _clean_message(message) -> str:
    message = (message or "").strip()
    if len(message) > MAX_GIFT_MESSAGE:
        raise ValidationError(f"Gift message can be at most {MAX_GIFT_MESSAGE} characters.")
    return message


def _overflow_error(result: FitResult, template, contents) -> ValidationError:
    suggestion = suggest_template(contents, exclude_id=template.id)
    return ValidationError(
        "These items don't fit in this hamper box.",
        extra={
            "fit": result.as_dict(),
            "suggested_template": (
                {"id": str(suggestion.id), "name": suggestion.name, "slug": suggestion.slug}
                if suggestion else None
            ),
        },
    )


def _place(hamper: CartHamper, result: FitResult, *, prices: dict) -> None:
    """Write packed lines for `result.placed` (merging with existing packed lines)."""
    for entry in result.placed:
        variant, slot, quantity = entry["variant"], entry["slot"], entry["quantity"]
        unit_price, compare_at = prices.get(variant.id, (variant.effective_price, variant.display_compare_at_price))
        line = CartItem.objects.filter(hamper=hamper, variant=variant, hamper_slot=slot).first()
        if line:
            line.quantity += quantity
            line.save(update_fields=["quantity", "updated_at"])
        else:
            CartItem.objects.create(
                cart=hamper.cart,
                hamper=hamper,
                hamper_slot=slot,
                variant=variant,
                quantity=quantity,
                unit_price=unit_price,
                compare_at_price=compare_at,
            )


def _return_loose(cart: Cart, line: CartItem) -> None:
    """Move a packed line back to the loose part of the cart, merging if needed."""
    loose = CartItem.objects.filter(cart=cart, variant_id=line.variant_id, hamper__isnull=True).first()
    if loose:
        loose.quantity += line.quantity
        loose.save(update_fields=["quantity", "updated_at"])
        line.delete()
    else:
        line.hamper = None
        line.hamper_slot = None
        line.save(update_fields=["hamper", "hamper_slot", "updated_at"])


def _repack(hamper: CartHamper, template, contents_lines: list[CartItem]) -> None:
    """Re-assign existing packed lines to `template`'s slots (after a box swap)."""
    prices = {l.variant_id: (l.unit_price, l.compare_at_price) for l in contents_lines}
    contents = _as_contents(contents_lines)
    result = fit(template, contents)
    if result.status == "too_many":
        raise _overflow_error(result, template, contents)
    CartItem.objects.filter(id__in=[l.id for l in contents_lines]).delete()
    _place(hamper, result, prices=prices)


# ─────────────────────────────────────────────────────────────
#  Mutations
# ─────────────────────────────────────────────────────────────

@transaction.atomic
def add_hamper(
    *,
    cart: Cart,
    template_id,
    gift_message: str = "",
    pack: list[dict] | None = None,
    warehouse_id=None,
    require_active: bool = True,
) -> CartHamper:
    """
    Add a hamper box to the cart; optionally pack loose lines straight away.

    `pack` is the popup's ticked list: [{"item_id": <loose CartItem>, "quantity": n}].
    Packing is all-or-nothing: if anything overflows, nothing is added and the
    error carries the fit result + a suggested bigger box.
    """
    from .services import _get_active_variant

    template = _get_template(template_id, require_active=require_active)
    box = _get_active_variant(template.box_variant_id)
    _check_stock(box, variant_quantity_in_cart(cart, box.id) + 1, warehouse_id)

    hamper = CartHamper.objects.create(cart=cart, template=template, gift_message=_clean_message(gift_message))
    CartItem.objects.create(
        cart=cart,
        hamper=hamper,
        hamper_slot=None,
        variant=box,
        quantity=1,
        unit_price=box.effective_price,
        compare_at_price=box.display_compare_at_price,
    )
    if pack:
        pack_items(cart=cart, hamper_id=hamper.id, lines=pack)

    cart.touch()
    logger.info("cart_hamper_added", cart_id=str(cart.id), hamper_id=str(hamper.id), template=template.slug)
    return hamper


@transaction.atomic
def pack_items(*, cart: Cart, hamper_id, lines: list[dict]) -> CartHamper:
    """
    Move loose cart lines (or part of their quantity) into a hamper.

    lines: [{"item_id": <loose CartItem id>, "quantity": n (default: whole line)}]
    """
    hamper = _get_hamper(cart, hamper_id)
    template = hamper.template

    wanted: "OrderedDict" = OrderedDict()
    for row in lines or []:
        item_id = str(row.get("item_id") or "").strip()
        if not item_id:
            raise ValidationError("Each line to pack needs an item_id.")
        wanted[item_id] = wanted.get(item_id, 0) + int(row.get("quantity") or 0)
    if not wanted:
        raise ValidationError("Choose at least one item to pack.")

    loose_lines = {
        str(l.id): l
        for l in CartItem.objects
        # Lock the cart lines only: category.parent is nullable, and Postgres
        # refuses FOR UPDATE on the outer-joined side.
        .select_for_update(of=("self",))
        .select_related("variant__product__category__parent")
        .filter(cart=cart, hamper__isnull=True, id__in=list(wanted))
    }
    moves = []
    for item_id, quantity in wanted.items():
        line = loose_lines.get(item_id)
        if line is None:
            raise NotFoundError("An item to pack is not a loose item in this cart.")
        quantity = quantity or line.quantity
        if quantity < 1 or quantity > line.quantity:
            raise ValidationError(f"You can pack between 1 and {line.quantity} of '{line.variant.sku}'.")
        moves.append((line, quantity))

    existing = _contents(hamper)
    new_contents = [(line.variant, qty) for line, qty in moves]
    combined = _as_contents(existing) + new_contents
    result = fit(template, combined)
    if result.status == "too_many":
        raise _overflow_error(result, template, combined)

    prices = {line.variant_id: (line.unit_price, line.compare_at_price) for line, _ in moves}
    new_result = fit(template, new_contents, used=_used_space(existing))
    if new_result.status == "too_many":
        # Fits overall, but not around the current placement (an item that
        # could go in either of two slots took the "wrong" one). Repack all.
        prices.update({l.variant_id: (l.unit_price, l.compare_at_price) for l in existing})
        CartItem.objects.filter(id__in=[l.id for l in existing]).delete()
        new_result = result
    _place(hamper, new_result, prices=prices)

    for line, qty in moves:
        if qty == line.quantity:
            line.delete()
        else:
            line.quantity -= qty
            line.save(update_fields=["quantity", "updated_at"])

    cart.touch()
    logger.info("cart_hamper_packed", cart_id=str(cart.id), hamper_id=str(hamper.id), lines=len(moves))
    return hamper


def _used_space(lines: list[CartItem]) -> dict:
    used: dict = {}
    for line in lines:
        used[line.hamper_slot_id] = used.get(line.hamper_slot_id, 0) + line.quantity
    return used


@transaction.atomic
def unpack_items(*, cart: Cart, hamper_id, item_ids: list | None = None) -> CartHamper:
    """Move packed lines back to loose. No ids = unpack everything (the box stays)."""
    hamper = _get_hamper(cart, hamper_id)
    lines = _contents(hamper)
    if item_ids is not None:
        wanted = {str(i) for i in item_ids}
        lines = [l for l in lines if str(l.id) in wanted]
        if len(lines) != len(wanted):
            raise NotFoundError("An item to unpack is not packed in this hamper.")
    for line in lines:
        _return_loose(cart, line)
    cart.touch()
    logger.info("cart_hamper_unpacked", cart_id=str(cart.id), hamper_id=str(hamper.id), lines=len(lines))
    return hamper


@transaction.atomic
def swap_box(*, cart: Cart, hamper_id, template_id, warehouse_id=None) -> CartHamper:
    """Change the hamper's box (upgrade/downgrade). Contents must fit the new box."""
    from .services import _get_active_variant

    hamper = _get_hamper(cart, hamper_id)
    new_template = _get_template(template_id)
    if new_template.id == hamper.template_id:
        return hamper

    new_box = _get_active_variant(new_template.box_variant_id)
    contents = _contents(hamper)
    _repack(hamper, new_template, contents)

    box_line = _box_line(hamper)
    if box_line is None or box_line.variant_id != new_box.id:
        _check_stock(new_box, variant_quantity_in_cart(cart, new_box.id) + 1, warehouse_id)
        if box_line is not None:
            box_line.delete()
        CartItem.objects.create(
            cart=cart, hamper=hamper, hamper_slot=None, variant=new_box, quantity=1,
            unit_price=new_box.effective_price, compare_at_price=new_box.display_compare_at_price,
        )
    hamper.template = new_template
    hamper.save(update_fields=["template", "updated_at"])
    cart.touch()
    logger.info("cart_hamper_box_swapped", cart_id=str(cart.id), hamper_id=str(hamper.id), template=new_template.slug)
    return hamper


@transaction.atomic
def remove_hamper(*, cart: Cart, hamper_id) -> None:
    """Remove the box. Packed items go back to the cart as normal items."""
    hamper = _get_hamper(cart, hamper_id)
    for line in _contents(hamper):
        _return_loose(cart, line)
    hamper.items.all().delete()   # the box line
    hamper.delete()
    cart.touch()
    logger.info("cart_hamper_removed", cart_id=str(cart.id), hamper_id=str(hamper_id))


@transaction.atomic
def set_gift_message(*, cart: Cart, hamper_id, message: str) -> CartHamper:
    hamper = _get_hamper(cart, hamper_id)
    hamper.gift_message = _clean_message(message)
    hamper.save(update_fields=["gift_message", "updated_at"])
    return hamper


@transaction.atomic
def build_hamper(*, cart: Cart, template, contents: list[tuple], gift_message: str = "") -> CartHamper:
    """
    Build a complete hamper directly from (variant, quantity) pairs — no loose
    lines involved. Used by the POS and admin temp carts. Same rules: overflow
    is refused, at least one item, box and items priced from the catalogue.
    """
    contents = [(v, int(q)) for v, q in contents if int(q or 0) > 0]
    if not contents:
        raise ValidationError(f"Pack at least one item into the {template.name}.")
    result = fit(template, _merge_pairs(contents))
    if result.status == "too_many":
        raise _overflow_error(result, template, contents)

    box = template.box_variant
    hamper = CartHamper.objects.create(cart=cart, template=template, gift_message=_clean_message(gift_message))
    CartItem.objects.create(
        cart=cart, hamper=hamper, hamper_slot=None, variant=box, quantity=1,
        unit_price=box.effective_price, compare_at_price=box.display_compare_at_price,
    )
    _place(hamper, result, prices={})
    return hamper


def _merge_pairs(pairs: list[tuple]) -> list[tuple]:
    merged: "OrderedDict" = OrderedDict()
    for variant, qty in pairs:
        if variant.id in merged:
            merged[variant.id] = (variant, merged[variant.id][1] + qty)
        else:
            merged[variant.id] = (variant, qty)
    return list(merged.values())


# ─────────────────────────────────────────────────────────────
#  Gift packaging — the cart page's "Pack my order as a gift hamper"
# ─────────────────────────────────────────────────────────────

def _loose_lines(cart: Cart) -> list[CartItem]:
    return list(
        CartItem.objects
        .select_related("variant__product__category__parent")
        .filter(cart=cart, hamper__isnull=True)
        .order_by("created_at")
    )


def gift_options(cart: Cart, *, hamper_id=None) -> list[dict]:
    """
    Boxes to offer for everything in the cart, smallest first.

    Only boxes that hold it all are offered. When none does, the box that holds
    the most is offered alone and its fit says what stays outside. The box the
    cart already uses (`hamper_id`) is always listed so the page can show it.
    Sold-out boxes are left out. Nothing is written.
    """
    from apps.catalog import hampers as catalog_hampers

    current, packed = None, []
    if hamper_id:
        try:
            current = CartHamper.objects.select_related("template").get(id=hamper_id, cart=cart)
        except (CartHamper.DoesNotExist, ValueError, DjangoValidationError):
            raise NotFoundError("Hamper not found in this cart.")
        packed = _contents(current)

    contents = _as_contents(packed + _loose_lines(cart))
    if not contents:
        return []

    rows = []
    for template in catalog_hampers.list_templates(active_only=True):
        is_current = bool(current and current.template_id == template.id)
        if not is_current:
            box = template.box_variant
            free = int(box.available_quantity) - variant_quantity_in_cart(cart, box.id)
            if free < 1:
                continue
        result = fit(template, contents)
        rows.append({
            "template": template,
            "fit": result,
            "placed": sum(p["quantity"] for p in result.placed),
            "is_current": is_current,
        })

    def size(row):
        template = row["template"]
        return (sum(s.quantity for s in template.slots.all()), template.box_variant.effective_price)

    offered = [r for r in rows if r["fit"].fits]
    if not offered:
        useful = [r for r in rows if r["placed"]]
        if useful:
            most = max(r["placed"] for r in useful)
            offered = [min((r for r in useful if r["placed"] == most), key=size)]
    offered += [r for r in rows if r["is_current"] and r not in offered]
    return sorted(offered, key=size)


@transaction.atomic
def gift_wrap(
    *, cart: Cart, template_id, hamper_id=None, gift_message: str = "", warehouse_id=None,
) -> CartHamper:
    """
    Put everything in the cart that fits into one box; the rest stays loose.

    With `hamper_id` the existing hamper is re-packed into the chosen box and
    keeps its gift message. All or nothing: a failure leaves the cart as it was.
    """
    template = _get_template(template_id)
    if hamper_id:
        hamper = _get_hamper(cart, hamper_id)
        for line in _contents(hamper):
            _return_loose(cart, line)
        swap_box(cart=cart, hamper_id=hamper.id, template_id=template.id, warehouse_id=warehouse_id)
    else:
        hamper = add_hamper(
            cart=cart, template_id=template.id, gift_message=gift_message, warehouse_id=warehouse_id,
        )

    loose = _loose_lines(cart)
    room: dict = {}
    for placed in fit(template, _as_contents(loose)).placed:
        room[placed["variant"].id] = room.get(placed["variant"].id, 0) + placed["quantity"]
    lines = [
        {"item_id": str(line.id), "quantity": room[line.variant_id]}
        for line in loose if room.get(line.variant_id)
    ]
    if not lines:
        raise ValidationError(f"None of the items in your cart fit the {template.name}.")
    return pack_items(cart=cart, hamper_id=hamper.id, lines=lines)


@transaction.atomic
def set_packed_quantity(*, cart: Cart, hamper_id, item_id, quantity: int, warehouse_id=None) -> CartHamper:
    """
    Change how many of a packed item the customer is buying.

    Units the box has no room for are added to the cart outside the hamper, so
    the customer is never blocked from buying more.
    """
    hamper = _get_hamper(cart, hamper_id)
    lines = _contents(hamper)
    line = next((l for l in lines if str(l.id) == str(item_id)), None)
    if line is None:
        raise NotFoundError("That item is not packed in this hamper.")
    quantity = int(quantity)
    if quantity < 1:
        raise ValidationError("Quantity must be at least 1. Take the item out instead.")

    extra = quantity - line.quantity
    if extra <= 0:
        if extra:
            line.quantity = quantity
            line.save(update_fields=["quantity", "updated_at"])
            cart.touch()
        return hamper

    _check_stock(line.variant, variant_quantity_in_cart(cart, line.variant_id) + extra, warehouse_id)
    result = fit(hamper.template, [(line.variant, extra)], used=_used_space(lines))
    _place(hamper, result, prices={line.variant_id: (line.unit_price, line.compare_at_price)})
    outside = sum(o["quantity"] for o in result.overflow)
    if outside:
        loose = CartItem.objects.filter(cart=cart, variant_id=line.variant_id, hamper__isnull=True).first()
        if loose:
            loose.quantity += outside
            loose.save(update_fields=["quantity", "updated_at"])
        else:
            CartItem.objects.create(
                cart=cart, variant=line.variant, quantity=outside,
                unit_price=line.unit_price, compare_at_price=line.compare_at_price,
            )
    cart.touch()
    return hamper


# ─────────────────────────────────────────────────────────────
#  Checkout blockers
# ─────────────────────────────────────────────────────────────

def hamper_errors(cart: Cart) -> list[dict]:
    """Problems that must be fixed before a cart with hampers can be ordered."""
    errors = []
    hampers = (
        CartHamper.objects
        .filter(cart=cart)
        .select_related("template__box_variant__product")
        .prefetch_related("template__slots__category")
    )
    for hamper in hampers:
        template = hamper.template
        contents = _contents(hamper)
        base = {"hamper_id": str(hamper.id), "hamper_name": template.name}
        if not template.is_active:
            errors.append({**base, "issue": "hamper_unavailable",
                           "message": f"The {template.name} box is no longer available. Remove it or choose another box."})
            continue
        if _box_line(hamper) is None:
            errors.append({**base, "issue": "hamper_box_missing",
                           "message": f"The {template.name} is missing its box. Remove the hamper and add it again."})
        if not contents:
            errors.append({**base, "issue": "hamper_empty",
                           "message": f"Pack at least one item into your {template.name}, or remove the box."})
            continue
        result = fit(template, _as_contents(contents))
        if result.status == "too_many":
            errors.append({**base, "issue": "hamper_over_capacity",
                           "message": f"Your {template.name} holds more than it has room for. Change the box or unpack some items.",
                           "fit": result.as_dict()})
    return errors
