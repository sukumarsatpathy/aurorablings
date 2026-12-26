"""
pos.receipts
~~~~~~~~~~~~

The 80 mm thermal receipt — for counter sales and online orders.

This module only *reads* an order and describes what goes on the paper. The
laptop lays it out and sends it to the printer. Nothing here changes an order,
a tender, stock or a shipment; the one write is the print log that decides
whether a copy is the original or a duplicate.

Not GST-registered: the heading is "RECEIPT", never "Tax Invoice", and no GST
lines are printed.
"""

from __future__ import annotations

from decimal import Decimal

from django.conf import settings
from django.db import transaction
from django.utils import timezone

from apps.orders.models import FulfilmentType, Order, OrderStatus, PaymentStatus, SalesChannel
from apps.pos.order_service import item_savings, price_cut

ZERO = Decimal("0.00")

#: Printed at the top of every receipt. Override any key with settings.RECEIPT_STORE.
DEFAULT_STORE = {
    "name": "AURORA BLINGS",
    "tagline": "",
    "address_lines": [
        "Shop Room, Ground Floor, Plot No. 368/1353",
        "Khata No. 626/28, Kundheibenta Sahi",
        "Clark Road, Puri - 752001",
    ],
    "phone": "+91 78470 90866",
    "email": "connect@aurorablings.com",
    "website": "",
}

#: Printed at the bottom. Approved wording, 2026-11-27.
DEFAULT_FOOTER = {
    "policy_lines": [
        "All sales are final.",
        "No exchange or return.",
        "Please check your items before leaving.",
    ],
    "thanks_lines": [
        "Thank you for shopping with us!",
        "Follow us @aurora_blings_",
    ],
}

NOT_PRINTABLE = {OrderStatus.DRAFT, OrderStatus.CANCELLED}


class ReceiptError(Exception):
    """The order cannot be printed as a receipt (draft or cancelled)."""


# ─────────────────────────────────────────────────────────────
#  Helpers
# ─────────────────────────────────────────────────────────────

def _money(value) -> str:
    return f"{Decimal(value or 0).quantize(Decimal('0.01')):,.2f}"


def _when(dt) -> str:
    if not dt:
        return ""
    return timezone.localtime(dt).strftime("%d-%m-%Y %I:%M %p")


def mask_phone(phone: str) -> str:
    """+91 98XXX XX321 — enough for the customer to recognise, not enough to copy."""
    digits = "".join(ch for ch in (phone or "") if ch.isdigit())
    if len(digits) > 10 and digits.startswith("91"):
        digits = digits[-10:]
    if len(digits) != 10:
        return ""
    return f"+91 {digits[:2]}XXX XX{digits[-3:]}"


def _humanise(code: str) -> str:
    return (code or "").replace("_", " ").strip().capitalize()


def _store() -> dict:
    store = dict(DEFAULT_STORE)
    store.update(getattr(settings, "RECEIPT_STORE", {}) or {})
    return store


def _customer(order: Order) -> dict:
    ship = order.shipping_address or {}
    user = order.user if order.user_id else None
    name = (
        order.contact_name
        or (user.get_full_name() if user else "")
        or ship.get("full_name")
        or ship.get("name")
        or ""
    ).strip()
    phone = order.contact_phone or (getattr(user, "phone", "") if user else "") or ship.get("phone") or ""
    return {"name": name, "phone": mask_phone(phone)}


def _line(item, *, name_prefix: str = "") -> dict:
    name = (item.product_name or item.sku or "Item").strip()
    variant = (item.variant_name or "").strip()
    if variant and variant.lower() not in (name.lower(), (item.sku or "").lower()):
        name = f"{name} - {variant}"
    row = {
        "name": f"{name_prefix}{name}",
        "quantity": item.quantity,
        "rate": _money(item.unit_price),
        "amount": _money(item.line_total),
    }
    override = (item.product_snapshot or {}).get("price_override") or {}
    if price_cut(item) > ZERO and override.get("reason") != "price_correction":
        row["list_rate"] = _money(override["list_price"])
    return row


def _lines(order: Order) -> list[dict]:
    """
    Loose items first, in the order rung up; then each hamper together — its
    box line ("Hamper: Small - <box>") followed by the packed items, so the
    printed bill shows what went into which box. Without hampers the output is
    exactly as before.
    """
    items = list(order.items.all().order_by("created_at"))
    rows = [_line(item) for item in items if not item.hamper_id]
    for hamper in order.hampers.all().order_by("created_at"):
        name = (hamper.template_snapshot or {}).get("name") or "Hamper"
        packed = [i for i in items if i.hamper_id == hamper.id]
        for item in sorted(packed, key=lambda i: (bool(i.hamper_slot_label), i.created_at)):
            if item.hamper_slot_label:
                row = _line(item, name_prefix="  + ")
            else:
                row = _line(item, name_prefix=f"Hamper: {name} - ")
            row["hamper"] = name
            rows.append(row)
    return rows


def _booking(order: Order, balance) -> dict | None:
    """Advance booking block: the receipt is the customer's proof of the advance."""
    booking = getattr(order, "pos_booking", None)
    if booking is None:
        return None
    return {
        "due_date": booking.due_date.strftime("%d %b %Y"),
        "advance": _money(booking.advance_amount),
        "balance": _money(balance) if balance > ZERO else "",
        "note": booking.note,
        "cancelled": booking.is_cancelled,
        "terms": "Advance is non-refundable. Balance payable on or before the due date; "
                 "items are handed over once paid in full.",
    }


def _advance_left(order: Order) -> str:
    """What stays on the customer's open advance after this bill; empty when nothing."""
    from .advances import for_order

    advance = for_order(order)
    left = Decimal(advance["remaining"]) if advance else ZERO
    return _money(left) if left > ZERO else ""


def _hampers(order: Order) -> list[dict]:
    return [
        {
            "name": (h.template_snapshot or {}).get("name") or "Hamper",
            "gift_message": h.gift_message,
        }
        for h in order.hampers.all().order_by("created_at")
    ]


def _tender_label(method: str, provider: str) -> str:
    provider = (provider or "").lower()
    names = {"paytm": "Paytm", "razorpay": "Razorpay", "cashfree": "Cashfree", "phonepe": "PhonePe"}
    if method == "cash":
        return "Paid by Cash"
    if method == "upi":
        return f"Paid by UPI ({names[provider]})" if provider in names else "Paid by UPI"
    if method == "online":
        return f"Paid Online ({names[provider]})" if provider in names else "Paid Online"
    if method == "card":
        return "Paid by Card"
    if method == "advance":
        return "Advance paid earlier"
    if method == "bank_upi":
        return "Paid by Bank UPI"
    return f"Paid ({_humanise(method)})"


def _payments(order: Order) -> list[dict]:
    from apps.payments.models import TenderStatus

    rows = []
    for t in order.tenders.filter(status=TenderStatus.CAPTURED).order_by("created_at"):
        raw = t.raw or {}
        ref = raw.get("upi_reference") or raw.get("advance_number") or (t.provider_ref if t.method != "cash" else "")
        row = {
            "label": _tender_label(t.method, t.provider),
            "amount": _money(t.amount_applied),
            "reference": ref or "",
        }
        if t.method == "cash" and t.cash_received is not None:
            row["cash_received"] = _money(t.cash_received)
            row["change_given"] = _money(t.change_given or 0)
        rows.append(row)
    if rows:
        return rows

    # Older online orders were paid before the tender ledger existed.
    if order.payment_method == "cod" and order.payment_status != PaymentStatus.PAID:
        return [{"label": "Cash on Delivery (to pay)", "amount": _money(order.grand_total), "reference": ""}]
    if order.payment_status in (PaymentStatus.PAID, PaymentStatus.PARTIALLY_REFUNDED, PaymentStatus.REFUNDED):
        return [{
            "label": _tender_label("online", order.payment_method),
            "amount": _money(order.grand_total),
            "reference": order.payment_reference or "",
        }]
    return []


def _fulfilment(order: Order) -> dict:
    """
    How the goods reached the customer, as far as is true at print time.

    Counter: handed over. Shipped: courier + AWB once one is assigned, otherwise
    "to be shipped". Never "delivered" — the paper goes into the parcel.
    """
    if order.fulfilment_type == FulfilmentType.CARRY_AWAY:
        return {"kind": "handed_over", "at": _when(order.paid_at or order.placed_at or order.created_at)}

    if order.fulfilment_type == FulfilmentType.PICKUP:
        # Collected from the shop later. Never "handed over" until it actually is.
        if order.delivered_at:
            return {"kind": "collected", "at": _when(order.delivered_at)}
        if order.ready_for_pickup_at:
            return {"kind": "pickup_ready", "at": _when(order.ready_for_pickup_at)}
        return {"kind": "pickup"}

    ship = order.shipping_address or {}
    ship_to = ", ".join(p for p in [ship.get("city", ""), ship.get("state", "")] if p)
    pin = ship.get("pincode") or ship.get("postal_code") or ""
    if pin:
        ship_to = f"{ship_to} {pin}".strip()

    try:
        shipment = order.shipment
    except Exception:
        shipment = None

    awb = (getattr(shipment, "awb_code", "") or order.tracking_number or "").strip()
    courier = (getattr(shipment, "courier_name", "") or order.shipping_carrier or "").strip()
    provider = getattr(shipment, "provider", "") or ""

    if shipment is not None and provider == "local_delivery":
        return {
            "kind": "local_delivery",
            "ship_to": ship_to,
            "rider": (shipment.local_rider_name or "").strip(),
        }
    if awb:
        provider_name = {"nimbuspost": "NimbusPost", "shiprocket": "Shiprocket"}.get(provider, "")
        return {
            "kind": "shipped",
            "ship_to": ship_to,
            "courier": courier or provider_name or "Courier",
            "aggregator": provider_name if courier and provider_name else "",
            "awb": awb,
            "tracking_url": getattr(shipment, "tracking_url", "") or "",
        }
    return {"kind": "to_be_shipped", "ship_to": ship_to}


def _photos(order: Order) -> dict | None:
    """Photo items: QR to the upload page and the ready date/time (None otherwise)."""
    try:
        from apps.personalisation.services import receipt_photo_info

        info = receipt_photo_info(order)
    except Exception:
        return None
    if not info:
        return None
    return {
        "url": info["url"],
        "qr": info["qr"],
        "photos_needed": info["photos_needed"],
        "submitted": info["submitted"],
        "ready_label": info["ready_label"],
        "ready_by": _when(info["ready_by"]) if info["ready_by"] else "",
        "production_days": info["production_days"],
        "link_valid_until": timezone.localtime(info["expires_at"]).strftime("%d-%m-%Y"),
    }


# ─────────────────────────────────────────────────────────────
#  Public
# ─────────────────────────────────────────────────────────────

def build_receipt(order: Order, *, copy_number: int | None = None) -> dict:
    if order.status in NOT_PRINTABLE:
        raise ReceiptError(f"A {order.get_status_display().lower()} order has no receipt.")

    is_pos = order.channel == SalesChannel.POS
    subtotal = Decimal(order.subtotal or 0)
    coupon = Decimal(order.discount_amount or 0)
    manual = Decimal(order.manual_discount_amount or 0)
    shipping = Decimal(order.shipping_cost or 0)
    charges = Decimal(order.tax_amount or 0)
    total = Decimal(order.grand_total or 0)

    adjustments = []
    if coupon > ZERO:
        label = f"Discount (coupon {order.coupon_code})" if order.coupon_code else "Discount"
        adjustments.append({"label": label, "amount": f"-{_money(coupon)}"})
    if manual > ZERO:
        reason = _humanise(order.manual_discount_reason)
        adjustments.append({"label": f"Discount ({reason})" if reason else "Discount", "amount": f"-{_money(manual)}"})
    if shipping > ZERO:
        adjustments.append({"label": "Shipping", "amount": _money(shipping)})
    if charges > ZERO:
        adjustments.append({"label": "Other charges", "amount": _money(charges)})
    # Whatever the stored figures do not explain (rounding, a fee line) is shown
    # rather than hidden, so the paper always adds up.
    gap = (total - (subtotal - coupon - manual + shipping + charges)).quantize(Decimal("0.01"))
    if gap != ZERO:
        label = "Round off" if abs(gap) < 1 else "Other charges"
        adjustments.append({"label": label, "amount": f"-{_money(-gap)}" if gap < 0 else _money(gap)})

    from apps.payments import tender_service

    try:
        balance = Decimal(tender_service.balance_due(order))
    except Exception:
        balance = ZERO
    if not order.tenders.exists():
        balance = ZERO if order.payment_status == PaymentStatus.PAID else total

    lines = _lines(order)
    savings = item_savings(order)
    staff = order.created_by_staff if order.created_by_staff_id else None

    return {
        "order_id": str(order.id),
        "title": "RECEIPT" if is_pos else "ORDER RECEIPT",
        "channel": order.channel,
        "number_label": "Bill No" if is_pos else "Order No",
        "number": order.order_number,
        "date": _when(order.placed_at or order.created_at),
        "cashier": (staff.first_name or staff.email.split("@")[0]) if (is_pos and staff) else "",
        "counter": (order.pos_terminal.name if (is_pos and order.pos_terminal_id) else ""),
        "customer": _customer(order),
        "lines": lines,
        "hampers": _hampers(order),
        "booking": _booking(order, balance),
        "item_count": len(lines),
        "quantity_total": sum(r["quantity"] for r in lines),
        "subtotal": _money(subtotal),
        "adjustments": adjustments,
        "total": _money(total),
        # Only on a bill with item discounts; then it covers every discount on it.
        "savings": _money(savings + coupon + manual) if savings > ZERO else "",
        "payments": _payments(order),
        "balance_due": _money(balance) if balance > ZERO else "",
        "advance_left": _advance_left(order),
        "fulfilment": _fulfilment(order),
        "photos": _photos(order),
        "store": _store(),
        "footer": DEFAULT_FOOTER,
        "copy_number": copy_number,
        "is_duplicate": bool(copy_number and copy_number > 1),
    }


@transaction.atomic
def record_print(order: Order, *, staff=None) -> int:
    """Log a print and return its copy number (1 = original)."""
    from apps.pos.models import POSReceiptPrint

    Order.objects.select_for_update().filter(pk=order.pk).first()
    copy_number = POSReceiptPrint.objects.filter(order=order).count() + 1
    POSReceiptPrint.objects.create(order=order, copy_number=copy_number, printed_by=staff)
    return copy_number
