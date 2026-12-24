"""
pos.order_service
~~~~~~~~~~~~~~~~~

Ringing up a sale.

This deliberately does not reimplement ordering. `orders.services` already turns a
list of items into a real order with stock reserved, coupons validated and pricing
run — the counter uses that same path, so a POS sale and a website sale cannot
drift apart in what they cost or what they reserve.

What is POS-specific is added around it: counter attribution, the manual discount
with its ceiling, and the fulfilment branch that keeps a carried-away sale out of
the courier pipeline.

The rule the whole module exists to enforce: **the tablet never sends a price.**
It sends variant ids and quantities and, at most, a requested discount. Every
figure is computed here. A counter device is shared, unlocked, and handled by
whoever is standing at the stall.
"""

from __future__ import annotations

from decimal import Decimal

import structlog
from django.conf import settings
from django.db import transaction

from apps.orders import services as order_services
from apps.orders.models import (
    FulfilmentType, FulfillmentMethod, Order, PaymentMethod, PaymentStatus,
    ShippingApprovalStatus,
)
from apps.pos.models import POSShift
from apps.pos.services import attach_to_counter

logger = structlog.get_logger(__name__)

ZERO = Decimal("0.00")

#: Percent a sales staff member may discount without a manager. Tunable; the
#: control is that the ceiling is enforced here rather than in the UI.
DEFAULT_DISCOUNT_CEILING_PCT = Decimal("10")

#: Free text is not reportable. A short fixed list is.
DISCOUNT_REASONS = (
    "display_piece",
    "minor_defect",
    "bulk_purchase",
    "repeat_customer",
    "price_match",
)


class POSOrderError(Exception):
    """Raised when a counter sale cannot be created or altered as asked."""


def discount_ceiling_pct() -> Decimal:
    return Decimal(str(getattr(settings, "POS_DISCOUNT_CEILING_PCT", DEFAULT_DISCOUNT_CEILING_PCT)))


# ─────────────────────────────────────────────────────────────
#  Price for this sale only (per line)
#
#  Staff can set a line's price on the bill — e.g. a display piece, a small
#  defect, or the tag says something else. The catalogue price is unchanged.
#  Same safeguard as the manual discount: a cut past the staff ceiling needs an
#  admin logged in at the till, and a reason from the list is required. Not
#  combined with a coupon (the coupon was priced against the list price).
# ─────────────────────────────────────────────────────────────

PRICE_OVERRIDE_REASONS = DISCOUNT_REASONS + ("price_correction",)


QUICK_KEY = "quick:"


def _line_key(row) -> str:
    """One key per bill line: a variant id, or "quick:<id>" for a quick item."""
    if row.get("quick_item_id"):
        return f"{QUICK_KEY}{row['quick_item_id']}"
    return str(row.get("variant_id") or "")


def _item_key(item) -> str:
    """The same key for a line already on an order."""
    if item.variant_id:
        return str(item.variant_id)
    return _line_key({"quick_item_id": (item.product_snapshot or {}).get("quick_item_id")})


def price_cut(item) -> Decimal:
    """How much was taken off each piece of this order line; zero if nothing was."""
    override = (item.product_snapshot or {}).get("price_override") or {}
    try:
        cut = Decimal(str(override["list_price"])) - Decimal(str(override["price"]))
    except (KeyError, ArithmeticError):
        return ZERO
    return max(ZERO, cut)


def item_savings(order: Order) -> Decimal:
    """Total the customer saved through item discounts. A corrected price is not a saving."""
    return sum(
        (
            price_cut(i) * i.quantity for i in order.items.all()
            if ((i.product_snapshot or {}).get("price_override") or {}).get("reason") != "price_correction"
        ),
        ZERO,
    )


def manual_discount_scope(order: Order) -> tuple[Decimal, list[dict]]:
    """
    What a whole-bill discount may be taken from, and the lines left out of it.

    Left out: lines that already have their own lower price (so the two never
    stack), and products marked "No discount at the counter".
    """
    excluded, left_out = [], ZERO
    for item in order.items.select_related("variant__product"):
        product = item.variant.product if item.variant_id else None
        if price_cut(item) > ZERO:
            why = "already_discounted"
        elif product is not None and product.no_counter_discount:
            why = "no_discount"
        else:
            continue
        excluded.append({"name": item.product_name or item.sku, "why": why})
        left_out += item.line_total
    base = (order.subtotal or ZERO) - (order.discount_amount or ZERO) - left_out
    return max(ZERO, base), excluded


def _extract_overrides(items: list[dict]) -> tuple[list[dict], dict]:
    clean, overrides = [], {}
    for row in items or []:
        row = dict(row)
        price = row.pop("price", None)
        reason = row.pop("price_reason", "")
        if price not in (None, "") and _line_key(row):
            overrides[_line_key(row)] = {
                "price": Decimal(str(price)).quantize(Decimal("0.01")),
                "reason": str(reason or "").strip(),
            }
        clean.append(row)
    return clean, overrides


def _check_overrides(overrides: dict, *, staff, coupon_code: str = "") -> dict:
    if not overrides:
        return {}
    from apps.catalog.models import ProductVariant
    from apps.pos.models import POSQuickItem

    quick_ids = [key[len(QUICK_KEY):] for key in overrides if key.startswith(QUICK_KEY)]
    quick = {f"{QUICK_KEY}{i.id}": i for i in POSQuickItem.objects.filter(pk__in=quick_ids)}
    variants = ProductVariant.objects.select_related("product").in_bulk(
        [key for key in overrides if not key.startswith(QUICK_KEY)]
    )
    checked = {}
    ceiling = discount_ceiling_pct()
    is_admin = getattr(staff, "role", "") == "admin"
    for vid, data in overrides.items():
        blocked = False
        if vid in quick:
            name, list_price = quick[vid].name, quick[vid].price
        else:
            variant = variants.get(vid) or next((v for k, v in variants.items() if str(k) == vid), None)
            if variant is None:
                continue   # the order pipeline refuses unknown lines itself
            name, list_price = variant.sku, variant.effective_price
            blocked = variant.product.no_counter_discount
        price = data["price"]
        if price <= 0:
            raise POSOrderError("A price must be more than zero.")
        if price == list_price:
            continue
        if data["reason"] not in PRICE_OVERRIDE_REASONS:
            raise POSOrderError(
                f"Choose a reason for changing the price of {name}: {', '.join(PRICE_OVERRIDE_REASONS)}."
            )
        if price < list_price:
            if blocked and not is_admin:
                raise POSOrderError(f"{name} is marked No discount. Only an admin can lower its price.")
            pct = ((list_price - price) / list_price * Decimal("100")).quantize(Decimal("0.01"))
            if pct > ceiling and not is_admin:
                raise POSOrderError(
                    f"{name}: {pct}% off is over the {ceiling}% staff limit. A manager must approve it."
                )
        checked[vid] = {**data, "list_price": list_price}
    if checked and (coupon_code or "").strip():
        raise POSOrderError("A coupon can't be combined with a changed price. Remove one of them.")
    return checked


def _apply_overrides_to_order(order: Order, overrides: dict, *, staff, approved_by=None) -> None:
    """Set the overridden lines' prices, note them on the line, and re-total the sale."""
    from apps.pos import quick_items

    changed = False
    for item in order.items.filter(hamper__isnull=True):
        data = overrides.get(_item_key(item))
        if not data:
            continue
        item.unit_price = data["price"]
        item.line_total = (data["price"] * item.quantity).quantize(Decimal("0.01"))
        snapshot = dict(item.product_snapshot or {})
        snapshot["unit_price"] = str(data["price"])
        snapshot["price_override"] = {
            "list_price": str(data["list_price"]),
            "price": str(data["price"]),
            "reason": data["reason"],
            "by": getattr(staff, "email", "") or "",
        }
        if approved_by is not None and approved_by != staff:
            snapshot["price_override"]["approved_by"] = approved_by.email
        item.product_snapshot = snapshot
        item.save(update_fields=["unit_price", "line_total", "product_snapshot"])
        changed = True
    if changed:
        quick_items.reprice_order(order, payment_method=order.payment_method or PaymentMethod.UPI)
        logger.info("pos_price_override_applied", order_id=str(order.id), lines=len(overrides),
                    staff=getattr(staff, "id", None))


def _apply_overrides_to_quote(priced: dict, overrides: dict, *, fulfilment_type: str) -> dict:
    """Re-total a quote with the overridden prices, the way the sale will be."""
    from apps.surcharge.services import SurchargeContext, calculate_surcharges

    rows = []
    for row in priced.get("items", []):
        row = dict(row)
        data = overrides.get(_line_key(row))
        if data and not row.get("hamper_id"):
            row["list_price"] = row.get("unit_price")
            row["unit_price"] = data["price"]
            row["line_total"] = (data["price"] * int(row.get("quantity") or 0)).quantize(Decimal("0.01"))
            row["price_override"] = True
        rows.append(row)
    subtotal = sum((Decimal(str(r.get("line_total") or 0)) for r in rows), ZERO)
    result = calculate_surcharges(SurchargeContext(subtotal=subtotal, payment_method=PaymentMethod.UPI))
    shipping = result.shipping_total
    grand_total = max(ZERO, result.grand_total)
    if fulfilment_type != FulfilmentType.SHIP and shipping:
        grand_total -= shipping
        shipping = ZERO
    return {
        **priced,
        "items": rows,
        "subtotal": subtotal.quantize(Decimal("0.01")),
        "discount_amount": result.discount_total,
        "tax_amount": result.tax_total,
        "shipping_cost": Decimal(shipping).quantize(Decimal("0.01")),
        "grand_total": Decimal(grand_total).quantize(Decimal("0.01")),
        "coupon": None,
        "breakdown": result.as_dict().get("breakdown", []),
    }


def quote(
    *,
    items: list[dict],
    hampers: list[dict] | None = None,
    coupon_code: str = "",
    fulfilment_type: str = FulfilmentType.CARRY_AWAY,
    staff=None,
) -> dict:
    """Price a cart, applying any per-line price set for this sale (see price overrides)."""
    items, overrides = _extract_overrides(items)
    overrides = _check_overrides(overrides, staff=staff, coupon_code=coupon_code)
    priced = _quote(items=items, hampers=hampers, coupon_code=coupon_code, fulfilment_type=fulfilment_type)
    if overrides:
        priced = _apply_overrides_to_quote(priced, overrides, fulfilment_type=fulfilment_type)
    return priced


def _quote(
    *,
    items: list[dict],
    hampers: list[dict] | None = None,
    coupon_code: str = "",
    fulfilment_type: str = FulfilmentType.CARRY_AWAY,
) -> dict:
    """
    Price a cart without persisting anything — what the counter shows while the
    customer is still deciding. Same pricing engine as checkout.

    Carry-away drops the shipping line the same way create_pos_order does. A
    quote that disagrees with the sale it turns into is worse than no quote:
    staff read the figure out loud before the order exists.
    """
    from apps.pos import quick_items

    variant_items, quick_lines = quick_items.split_lines(items)
    if quick_lines:
        return _quote_with_quick_items(
            variant_items=variant_items, quick_lines=quick_lines,
            coupon_code=coupon_code, fulfilment_type=fulfilment_type,
            hampers=hampers,
        )

    priced = order_services.calculate_admin_order_pricing(
        items=items, hampers=hampers, coupon_code=(coupon_code or "").strip(),
    )

    if fulfilment_type != FulfilmentType.SHIP:
        shipping = Decimal(str(priced.get("shipping_cost") or 0))
        if shipping:
            total = Decimal(str(priced.get("grand_total") or 0)) - shipping
            # Decimal in, Decimal out — the caller serialises. Handing back a
            # string for one key and a Decimal for the rest is how arithmetic
            # further up quietly becomes string concatenation.
            priced["grand_total"] = total.quantize(Decimal("0.01"))
            priced["shipping_cost"] = Decimal("0.00")

    return priced


def _quote_with_quick_items(
    *, variant_items: list[dict], quick_lines: list[dict], coupon_code: str, fulfilment_type: str,
    hampers: list[dict] | None = None,
) -> dict:
    """
    Price a cart that has quick items in it, the way create_pos_order will.

    Catalogue lines are still validated and priced by the shared engine; the
    quick lines are priced from their server-side records; tax and charges are
    then run once over the whole subtotal, as place_order does.
    """
    from apps.pos import quick_items
    from apps.surcharge.services import SurchargeContext, calculate_surcharges

    if (coupon_code or "").strip():
        raise POSOrderError("Coupons can't be used on a sale with quick items. Use a manual discount.")

    rows: list[dict] = []
    hamper_rows: list[dict] = []
    subtotal = ZERO
    if variant_items or hampers:
        priced = order_services.calculate_admin_order_pricing(items=variant_items, hampers=hampers)
        subtotal += Decimal(str(priced["subtotal"]))
        rows.extend(priced["items"])
        hamper_rows = priced.get("hampers", [])
    quick_total, quick_rows = quick_items.quick_subtotal(quick_lines)
    subtotal += quick_total
    rows.extend(quick_rows)

    result = calculate_surcharges(SurchargeContext(subtotal=subtotal, payment_method=PaymentMethod.UPI))
    shipping = result.shipping_total
    grand_total = max(ZERO, result.grand_total)
    if fulfilment_type != FulfilmentType.SHIP and shipping:
        grand_total = grand_total - shipping
        shipping = ZERO

    return {
        "subtotal": subtotal,
        "discount_amount": result.discount_total,
        "shipping_cost": Decimal(shipping).quantize(Decimal("0.01")),
        "tax_amount": result.tax_total,
        "grand_total": Decimal(grand_total).quantize(Decimal("0.01")),
        "coupon": None,
        "breakdown": result.as_dict().get("breakdown", []),
        "items": rows,
        "hampers": hamper_rows,
    }


def _create_order_with_quick_items(
    *,
    variant_items: list[dict],
    quick_lines: list[dict],
    hampers: list[dict] | None = None,
    contact_email: str,
    shipping_address: dict,
    notes: str,
    staff,
) -> Order:
    """
    Build a counter sale that includes quick items.

    With catalogue lines too, the shared pipeline creates the order for them
    exactly as it always has, then the quick lines are added and the totals run
    once over everything. With quick items only there is no cart for the pipeline
    to place, so the order is created here and given the same DRAFT → PLACED
    transition, invoice and confirmation the pipeline would have.
    """
    from apps.inventory.selectors import get_default_warehouse
    from apps.orders.models import OrderStatus
    from apps.pos import quick_items

    if variant_items or hampers:
        order = order_services.create_admin_order_from_items(
            items=variant_items,
            hampers=hampers,
            guest_email=contact_email or "",
            shipping_address=shipping_address or {},
            payment_method=PaymentMethod.UPI,
            notes=notes,
            changed_by=staff,
        )
        quick_items.add_quick_lines(order=order, quick_lines=quick_lines)
        quick_items.reprice_order(order, payment_method=PaymentMethod.UPI)
        return order

    warehouse = get_default_warehouse()
    if not warehouse:
        raise POSOrderError("No active default warehouse is configured.")

    order = Order.objects.create(
        guest_email=contact_email or "",
        status=OrderStatus.DRAFT,
        payment_method=PaymentMethod.UPI,
        payment_status=PaymentStatus.PENDING,
        shipping_address=shipping_address or {},
        billing_address=shipping_address or {},
        notes=notes,
        warehouse=warehouse,
    )
    quick_items.add_quick_lines(order=order, quick_lines=quick_lines)
    quick_items.reprice_order(order, payment_method=PaymentMethod.UPI)
    order_services._apply_transition(
        order=order, new_status=OrderStatus.PLACED, changed_by=staff,
        notes="Order placed at the counter.",
    )

    # Same follow-up as place_order. No confirmation email here: a counter sale
    # is created with PaymentMethod.UPI, which place_order treats as an online
    # method and confirms only on payment — this path does the same.
    order_id = str(order.id)

    def _queue_invoice():
        # Runs after the commit, outside the try above — so it needs its own.
        # A broker or import failure here must never turn a saved sale into an
        # error on the till (the order exists; the invoice is made on demand).
        try:
            from apps.invoices.tasks import generate_invoice_task

            generate_invoice_task.delay(order_id)
        except Exception:
            logger.warning("pos_invoice_task_queue_failed", order_id=order_id, exc_info=True)

    transaction.on_commit(_queue_invoice)
    return order


def clean_courier_address(address: dict | None) -> dict:
    """
    Validate and tidy a delivery address taken at the counter.

    Everything the courier (NimbusPost) needs to book and deliver the parcel is
    required here, so a sale can't be rung up as "courier" and then sit in the
    shipping queue with nowhere to send it. Stored with both key spellings the
    rest of the system reads (line1/address_line1, pincode/postal_code).
    """
    raw = {k: str(v or "").strip() for k, v in dict(address or {}).items()}
    # Keep anything else the caller sent (state_code drives GST/surcharge
    # pricing), then overwrite the fields this function owns.
    cleaned = dict(raw)
    cleaned.update({
        "full_name": raw.get("full_name", ""),
        "phone": "".join(ch for ch in raw.get("phone", "") if ch.isdigit())[-10:],
        "line1": raw.get("line1") or raw.get("address_line1", ""),
        "line2": raw.get("line2") or raw.get("address_line2", ""),
        "city": raw.get("city", ""),
        "state": raw.get("state", ""),
        "pincode": "".join(ch for ch in (raw.get("pincode") or raw.get("postal_code", "")) if ch.isdigit()),
        "country": raw.get("country") or "India",
    })

    missing = [
        label for key, label in (
            ("full_name", "recipient name"), ("line1", "address line 1"),
            ("city", "city"),
        ) if not cleaned[key]
    ]
    if not (cleaned["state"] or cleaned.get("state_code")):
        missing.append("state")
    if len(cleaned["phone"]) != 10:
        missing.append("10-digit phone")
    if len(cleaned["pincode"]) != 6:
        missing.append("6-digit pincode")
    if missing:
        raise POSOrderError("A courier sale needs a complete delivery address: " + ", ".join(missing) + ".")

    cleaned["address_line1"] = cleaned["line1"]
    cleaned["address_line2"] = cleaned["line2"]
    cleaned["postal_code"] = cleaned["pincode"]
    return cleaned


@transaction.atomic
def create_pos_order(
    *,
    items: list[dict],
    shift: POSShift,
    hampers: list[dict] | None = None,
    staff,
    approved_by=None,
    contact_name: str = "",
    contact_phone: str = "",
    contact_email: str = "",
    contact_date_of_birth=None,
    contact_anniversary_date=None,
    create_account: bool = True,
    coupon_code: str = "",
    fulfilment_type: str = FulfilmentType.CARRY_AWAY,
    shipping_address: dict | None = None,
    notes: str = "",
) -> Order:
    """
    Create a counter sale, unpaid, ready to take money against.

    Carry-away is the default because that is what a stall does. A ship-to
    customer order needs an address, and is refused without one rather than
    silently becoming a sale nobody can deliver.
    """
    if not shift.is_open:
        raise POSOrderError("Cannot ring up a sale on a closed shift.")
    hampers = hampers or []
    if not items and not hampers:
        raise POSOrderError("A sale needs at least one item.")
    items, overrides = _extract_overrides(items)
    # A manager who approved at the till counts as the admin for these prices.
    overrides = _check_overrides(overrides, staff=approved_by or staff, coupon_code=coupon_code)

    if fulfilment_type not in (FulfilmentType.CARRY_AWAY, FulfilmentType.SHIP, FulfilmentType.PICKUP):
        raise POSOrderError("Choose carried away, ship, or collect later.")

    if fulfilment_type == FulfilmentType.PICKUP:
        if not order_services.store_pickup_enabled():
            raise POSOrderError("Collect later is switched off in settings.")
        if not (contact_name or "").strip() or len("".join(c for c in (contact_phone or "") if c.isdigit())) < 10:
            raise POSOrderError("Collect later needs the customer's name and 10-digit phone number.")

    if fulfilment_type == FulfilmentType.CARRY_AWAY:
        # Photo pieces are printed after the sale, so nobody can walk out with one.
        from apps.personalisation import services as personalisation_services
        hamper_lines = [line for h in hampers for line in h.get("items") or []]
        if personalisation_services.items_need_photos([*items, *hamper_lines]):
            raise POSOrderError(
                "This sale has a photo item, which is printed later. Choose Ship or Collect later."
            )

    if fulfilment_type == FulfilmentType.SHIP:
        shipping_address = clean_courier_address(shipping_address)
        # The parcel is addressed to whoever is on the label; if staff didn't
        # type a separate customer name/number, the label's are the customer's.
        contact_name = (contact_name or "").strip() or shipping_address["full_name"]
        contact_phone = (contact_phone or "").strip() or shipping_address["phone"]

    from apps.pos import quick_items

    variant_items, quick_lines = quick_items.split_lines(items)
    if quick_lines:
        # Only sales with a photographed, barcode-less piece take this branch.
        if (coupon_code or "").strip():
            raise POSOrderError("Coupons can't be used on a sale with quick items. Use a manual discount.")
        try:
            order = _create_order_with_quick_items(
                variant_items=variant_items,
                quick_lines=quick_lines,
                hampers=hampers,
                contact_email=contact_email,
                shipping_address=shipping_address or {},
                notes=notes,
                staff=staff,
            )
        except quick_items.QuickItemError as exc:
            raise POSOrderError(str(exc)) from exc
    else:
        order = order_services.create_admin_order_from_items(
            items=items,
            hampers=hampers,
            guest_email=contact_email or "",
            shipping_address=shipping_address or {},
            payment_method=PaymentMethod.UPI,
            coupon_code=(coupon_code or "").strip(),
            notes=notes,
            changed_by=staff,
        )

    if overrides:
        _apply_overrides_to_order(order, overrides, staff=staff, approved_by=approved_by)

    order.contact_name = (contact_name or "").strip()
    order.contact_phone = (contact_phone or "").strip()
    order.fulfilment_type = fulfilment_type
    # The email is on the order either way — a receipt is transactional and needs
    # somewhere to go. This flag is the separate question of whether they wanted
    # an account, and it is what the post-settlement task honours.
    order.contact_wants_account = bool(create_account and (contact_email or "").strip())
    # Parked here until the post-settlement task knows whose sale this is.
    order.contact_date_of_birth = contact_date_of_birth
    order.contact_anniversary_date = contact_anniversary_date

    fields = [
        "contact_name", "contact_phone", "fulfilment_type", "contact_wants_account",
        "contact_date_of_birth", "contact_anniversary_date",
    ]

    if fulfilment_type == FulfilmentType.CARRY_AWAY:
        # The customer is walking out with it. Leaving this pending would park
        # every stall sale in the shipping-approval queue forever, and the queue
        # is only useful if everything in it actually needs a decision.
        order.shipping_approval_status = ShippingApprovalStatus.NOT_REQUIRED
        order.shipping_approval_notes = "Carried away from the counter — no shipment required."
        order.fulfillment_method = FulfillmentMethod.COUNTER
        fields += [
            "shipping_approval_status", "shipping_approval_notes", "fulfillment_method",
        ]

        if order.shipping_cost:
            # And nobody is shipping it, so nobody may be charged for shipping.
            #
            # The surcharge engine prices every order as a delivery, because until
            # now every order was one. Its free-above-threshold rule lands a flat
            # rate on any sale under the threshold — which at a stall is most of
            # them. The customer is standing at the counter watching the screen,
            # so this is not a rounding error they will forgive.
            #
            # Only shipping is removed. Tax still applies to a counter sale.
            order.grand_total = (order.grand_total - order.shipping_cost).quantize(Decimal("0.01"))
            order.shipping_cost = Decimal("0.00")
            fields += ["shipping_cost", "grand_total"]

    if fulfilment_type == FulfilmentType.PICKUP:
        # Paid now, collected later: no courier, no shipping charge, and it stays
        # open (not auto-completed) until staff mark it collected.
        order.shipping_approval_status = ShippingApprovalStatus.NOT_REQUIRED
        order.shipping_approval_notes = "Collect later from the store — no shipment required."
        fields += ["shipping_approval_status", "shipping_approval_notes"]
        if order.shipping_cost:
            order.grand_total = (order.grand_total - order.shipping_cost).quantize(Decimal("0.01"))
            order.shipping_cost = Decimal("0.00")
            fields += ["shipping_cost", "grand_total"]

    order.save(update_fields=fields)
    attach_to_counter(order=order, shift=shift, staff=staff)

    logger.info(
        "pos_order_created",
        order_id=str(order.id), order_number=order.order_number,
        terminal=shift.terminal.code, staff=getattr(staff, "id", None),
        fulfilment=fulfilment_type, total=str(order.grand_total),
    )
    return order


@transaction.atomic
def apply_manual_discount(
    *,
    order: Order,
    amount: Decimal | None = None,
    percent: Decimal | None = None,
    reason: str,
    staff,
    approved_by=None,
) -> Order:
    """
    Take money off a sale, on a staff member's say-so, with a paper trail.

    Three guards, in order of how expensive they are to have missed:

    1. **Not after money has arrived.** Discounting a part-paid sale would change
       the total under a tender that has already settled against it, and the
       ledger would be right while the order was wrong.
    2. **Ceiling enforced here.** The UI asks for a manager PIN past 10%, but the
       UI runs on a shared tablet at a stall. This is the copy that counts.
    3. **A reason from a fixed list.** Free text cannot be reported on, and the
       report is the entire point of recording it.
    """
    if order.payment_status not in (PaymentStatus.PENDING, PaymentStatus.FAILED):
        raise POSOrderError(
            "This sale already has money against it. Void it and start again rather "
            "than changing the price under a settled payment."
        )
    if order.tenders.exists():
        raise POSOrderError("This sale already has tenders recorded.")
    if reason not in DISCOUNT_REASONS:
        raise POSOrderError(f"Reason must be one of: {', '.join(DISCOUNT_REASONS)}.")

    base, excluded = manual_discount_scope(order)
    if base <= ZERO:
        raise POSOrderError(
            "Every item on this sale already has a discount or is marked No discount."
            if excluded else "Nothing left to discount on this sale."
        )

    if percent is not None:
        pct = Decimal(str(percent))
        off = (base * pct / Decimal("100")).quantize(Decimal("0.01"))
    elif amount is not None:
        off = Decimal(str(amount)).quantize(Decimal("0.01"))
        pct = (off / base * Decimal("100")).quantize(Decimal("0.01"))
    else:
        raise POSOrderError("Give either a percent or an amount.")

    if off <= ZERO:
        raise POSOrderError("A discount must be positive.")
    if off > base:
        raise POSOrderError("A discount cannot exceed the value of the items it applies to.")

    ceiling = discount_ceiling_pct()
    if pct > ceiling and approved_by is None:
        raise POSOrderError(
            f"{pct}% is over the {ceiling}% staff ceiling. A manager must approve it."
        )

    previous = order.manual_discount_amount or ZERO
    order.manual_discount_amount = off
    order.manual_discount_reason = reason
    order.manual_discount_approved_by = approved_by
    order.grand_total = (order.grand_total + previous - off).quantize(Decimal("0.01"))
    order.save(update_fields=[
        "manual_discount_amount", "manual_discount_reason",
        "manual_discount_approved_by", "grand_total",
    ])

    logger.info(
        "pos_manual_discount_applied",
        order_id=str(order.id), amount=str(off), percent=str(pct), reason=reason,
        staff=getattr(staff, "id", None), approved_by=getattr(approved_by, "id", None),
        over_ceiling=pct > ceiling,
    )
    return order


def authenticate_approver(*, email: str, password: str):
    """
    Verify a manager standing at the counter.

    Reuses the real login check rather than inventing a PIN store: a PIN is
    another credential to leak, and a manager already has an account. Staff
    accounts cannot approve their own overrides — only admins.
    """
    from django.contrib.auth import authenticate

    from apps.accounts.models import UserRole

    user = authenticate(username=email, password=password)
    if user is None or not user.is_active:
        return None
    if user.role != UserRole.ADMIN:
        return None
    return user
