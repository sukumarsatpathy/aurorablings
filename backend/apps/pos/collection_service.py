"""
pos.collection_service
~~~~~~~~~~~~~~~~~~~~~~

Raising a UPI collection at the counter and telling the till whether it's been
paid yet.

Two rules shape everything here:

1. **The QR is always for the balance, never the order total.** On a split sale
   the customer has already handed over cash; a QR for the full amount would
   charge them twice. ``balance_due`` is asked of the ledger at the moment the QR
   is created, never passed in by the tablet.

2. **The counter never decides a payment happened.** It polls *our* backend, and
   our backend only believes the verified webhook. The status endpoint here reads
   the tender ledger — it does not call Razorpay to find out whether a customer
   paid, because a screen that can be talked into saying "PAID" by anything other
   than a signed webhook is the whole problem.
"""

from __future__ import annotations

import time
from decimal import Decimal

import structlog
from django.db import transaction

from apps.orders.models import Order
from apps.payments import tender_service
from apps.payments.models import PaymentTransaction, TransactionStatus
from apps.payments.providers.registry import registry

logger = structlog.get_logger(__name__)

ZERO = Decimal("0.00")
PROVIDER = "razorpay"

#: Counter UPI on the shop's own Paytm merchant account (Soundbox / standee).
PAYTM_PROVIDER = "paytm"


def counter_upi_provider() -> str:
    """
    Which rail the counter uses for UPI: ``"razorpay"`` (default) or ``"paytm"``.

    Razorpay is the default: every sale gets its own single-use, fixed-amount
    dynamic QR, confirmed by the signed webhook, with the order number on it.
    The Paytm Soundbox flow is still one admin edit away (set the
    ``pos_upi_provider`` setting to ``paytm``). Anything unrecognised falls back
    to Razorpay, so a typo in the setting never leaves the till without a QR.
    """
    from apps.features.services import get_setting

    value = str(get_setting("pos_upi_provider", default=PROVIDER) or PROVIDER).strip().lower()
    return PAYTM_PROVIDER if value == PAYTM_PROVIDER else PROVIDER


def build_upi_uri(*, vpa: str, payee_name: str, amount: Decimal, note: str) -> str:
    """
    A standard UPI intent string, the same thing a printed UPI QR encodes.

    Deliberately minimal: ``pa``/``pn``/``am``/``cu``/``tn`` only. A ``tr``
    (transaction ref) on a code the merchant's PSP did not issue is rejected by
    some apps, and ``mc`` is the PSP's business. The order number goes in the
    note, where it shows up in the Paytm for Business transaction list for
    matching at close.
    """
    from urllib.parse import quote

    params = [
        ("pa", vpa.strip()),
        ("pn", (payee_name or "").strip()),
        ("am", f"{Decimal(amount).quantize(Decimal('0.01'))}"),
        ("cu", "INR"),
        ("tn", (note or "").strip()[:50]),
    ]
    query = "&".join(f"{k}={quote(v, safe='@.-_')}" for k, v in params if v)
    return f"upi://pay?{query}"


def _collection_amount(order: Order, amount) -> Decimal:
    """What this QR is for: the whole balance, or an advance no larger than it."""
    outstanding = tender_service.balance_due(order)
    if outstanding <= ZERO:
        raise CollectionError("This order is already fully paid.")
    from apps.pos.services import ShiftError, resolve_partial_amount
    try:
        return resolve_partial_amount(outstanding, amount)
    except ShiftError as exc:
        raise CollectionError(str(exc)) from exc


def create_paytm_collection(*, order: Order, staff=None, shift=None, amount=None) -> dict:
    """
    Show the customer what to pay on the shop's Paytm merchant UPI.

    Nothing is created upstream and no gateway transaction row is written: the
    money goes straight to the Paytm merchant account, the Soundbox announces it,
    and the staff member confirms it with :func:`apps.pos.services.take_upi_tender`
    using the UPI reference. Until they do, the order's balance is unchanged —
    a QR on screen is not a payment.

    With a merchant UPI ID configured, the QR carries the exact balance so the
    customer cannot mistype it. Without one, the counter tells staff to use the
    Paytm standee and confirm by hand.
    """
    from apps.features.services import get_setting

    outstanding = _collection_amount(order, amount)

    if shift is not None:
        from apps.pos.services import attach_to_counter
        attach_to_counter(order=order, shift=shift, staff=staff)

    vpa = str(get_setting("pos_upi_vpa", default="") or "").strip()
    payee = str(get_setting("pos_upi_payee_name", default="Aurora Blings") or "Aurora Blings").strip()

    base = {
        "provider": PAYTM_PROVIDER,
        "transaction_id": "",
        "qr_id": "",
        "amount": str(outstanding),
        "close_by": None,
        "requires_confirmation": True,
    }

    if not vpa:
        logger.info("pos_paytm_device_collection", order_id=str(order.id), amount=str(outstanding))
        return {
            **base,
            "kind": "device",
            "image_url": "",
            "note": "Ask the customer to scan the Paytm standee for this amount, then confirm below.",
        }

    uri = build_upi_uri(vpa=vpa, payee_name=payee, amount=outstanding, note=order.order_number)
    logger.info("pos_paytm_qr_created", order_id=str(order.id), amount=str(outstanding))
    return {
        **base,
        "kind": "upi_intent",
        "image_url": qr_data_uri(uri),
        "upi_uri": uri,
        "payee": payee,
        "vpa": vpa,
    }


class CollectionError(Exception):
    """Raised when a UPI collection cannot be raised for this order."""


def qr_data_uri(payload: str) -> str:
    """
    Render a string as a QR SVG, inline.

    SVG rather than PNG: no Pillow round-trip, a few KB instead of Razorpay's
    branded image, and it stays sharp at any size on the tablet.

    Returns "" on any failure rather than raising: a missing image is a counter
    that falls back to the link text, while an exception here would lose a
    collection that the gateway has already accepted.
    """
    if not payload:
        return ""
    try:
        import base64
        import io as _io

        import qrcode
        from qrcode.image.svg import SvgPathFillImage

        buffer = _io.BytesIO()
        qrcode.make(payload, image_factory=SvgPathFillImage, border=2).save(buffer)
        return "data:image/svg+xml;base64," + base64.b64encode(buffer.getvalue()).decode("ascii")
    except Exception as exc:  # noqa: BLE001 - never fail a sale over an image
        logger.warning("pos_qr_render_failed", error=str(exc))
        return ""


def create_upi_collection(
    *,
    order: Order,
    staff=None,
    shift=None,
    close_by_minutes: int = 15,
    amount=None,
) -> dict:
    """
    Raise a dynamic QR for whatever is still owed on this order.

    Falls back to a Razorpay payment link if the QR Codes API is unavailable on
    the account — the counter can render a link as a QR itself, so a merchant
    whose account lacks the QR product still gets a working till rather than a
    dead button. The response says which one came back so the UI can label it.
    """
    if counter_upi_provider() == PAYTM_PROVIDER:
        return create_paytm_collection(order=order, staff=staff, shift=shift, amount=amount)

    # The balance by default; a smaller amount for an advance.
    outstanding = _collection_amount(order, amount)

    try:
        provider = registry.get(PROVIDER)
    except KeyError as exc:
        raise CollectionError(str(exc)) from exc

    # Local writes only. The Razorpay calls below stay outside the transaction on
    # purpose: holding a DB transaction open across a network call ties up a
    # connection for seconds, and rolling back after Razorpay has already issued
    # a QR would leave a live, payable code with no row pointing at it.
    with transaction.atomic():
        # A UPI-only counter sale never touches take_cash_tender, so this is
        # where it gets stamped as POS. Without it the sale is invisible to the
        # part-paid list and to every POS report.
        if shift is not None:
            from apps.pos.services import attach_to_counter
            attach_to_counter(order=order, shift=shift, staff=staff)

        txn = PaymentTransaction.objects.create(
            order=order,
            provider=PROVIDER,
            status=TransactionStatus.CREATED,
            amount=outstanding,
            total_amount=outstanding,
            currency=order.currency or "INR",
            initiated_by=staff,
        )

    metadata = {
        "channel": "pos",
        "transaction_id": str(txn.id),
        "terminal": order.pos_terminal.code if order.pos_terminal_id else "",
        # Human-readable reference. The provider puts it in the QR's description
        # and notes, so the payment can be matched to the bill in the Razorpay
        # dashboard / settlement report without looking up a UUID.
        "order_number": order.order_number or "",
    }

    try:
        result = provider.create_qr_code(
            order_id=str(order.id),
            amount=outstanding,
            currency=order.currency or "INR",
            close_by_minutes=close_by_minutes,
            metadata=metadata,
        )
    except NotImplementedError:
        result = None

    if result is not None and result.success:
        txn.provider_ref = result.provider_ref
        txn.status = TransactionStatus.PENDING
        txn.raw_response = result.raw or {}
        txn.payment_url = result.image_url
        txn.save(update_fields=["provider_ref", "status", "raw_response", "payment_url", "updated_at"])

        logger.info(
            "pos_qr_created", order_id=str(order.id), qr_id=result.provider_ref,
            amount=str(outstanding),
        )
        # Draw the code here from the UPI string Razorpay returned, rather than
        # sending the tablet off to download rzp.io's image after this request
        # has already finished — that second round-trip was most of the wait.
        # Razorpay's hosted image stays as the fallback, and as the link the
        # counter offers if the drawn code ever fails to load.
        drawn = qr_data_uri(result.qr_content)
        return {
            "kind": "qr",
            "transaction_id": str(txn.id),
            "qr_id": result.provider_ref,
            "image_url": drawn or result.image_url,
            "payment_url": result.image_url,
            "amount": str(outstanding),
            "close_by": result.close_by,
        }

    qr_error = result.error if result is not None else "provider has no QR support"
    logger.warning("pos_qr_unavailable_falling_back", order_id=str(order.id), error=qr_error)

    link = provider.initiate(
        order_id=str(order.id),
        amount=outstanding,
        currency=order.currency or "INR",
        customer_email=order.guest_email or "",
        customer_name=order.contact_name or "Customer",
        customer_phone=order.contact_phone or "",
        metadata=metadata,
    )
    if not link.success:
        txn.status = TransactionStatus.FAILED
        txn.last_error = f"QR: {qr_error} | Link: {link.error}"
        txn.save(update_fields=["status", "last_error", "updated_at"])
        raise CollectionError(
            f"Could not raise a UPI collection. QR: {qr_error}. Payment link: {link.error}"
        )

    txn.provider_ref = link.provider_ref
    txn.status = TransactionStatus.PENDING
    txn.payment_url = getattr(link, "payment_url", "") or ""
    txn.save(update_fields=["provider_ref", "status", "payment_url", "updated_at"])

    return {
        "kind": "link",
        "transaction_id": str(txn.id),
        "qr_id": link.provider_ref,
        "payment_url": txn.payment_url,
        # The counter renders a code, not a URL, whichever path got us here.
        # Nobody at a stall is going to read a Razorpay link off a tablet and
        # type it into their phone, so a fallback that only returns text is a
        # fallback that doesn't work.
        "image_url": qr_data_uri(txn.payment_url),
        "amount": str(outstanding),
        "note": "QR codes unavailable on this account — this is a payment link, shown as a QR.",
        "qr_error": qr_error,
    }


def cancel_collection(*, transaction_id: str) -> bool:
    """
    Close an outstanding QR.

    Called before regenerating, so an expired QR and its replacement can never
    both be paid — which would over-collect and leave you refunding a customer
    who did nothing wrong.
    """
    if not transaction_id:
        # A Paytm collection is only a code on screen; there is nothing upstream to close.
        return False
    txn = PaymentTransaction.objects.filter(pk=transaction_id).first()
    if not txn or not txn.provider_ref:
        return False

    try:
        provider = registry.get(txn.provider)
    except KeyError:
        return False

    # An expired QR is already closed by Razorpay (close_by), so the usual
    # "Regenerate after the timer ran out" needs no upstream call at all. Only a
    # QR that could still be paid is worth waiting on Razorpay to close.
    close_by = (txn.raw_response or {}).get("close_by")
    already_expired = isinstance(close_by, (int, float)) and close_by <= time.time()

    closed = already_expired
    if not already_expired:
        try:
            closed = provider.close_qr_code(provider_ref=txn.provider_ref)
        except NotImplementedError:
            closed = False

    if txn.status in (TransactionStatus.CREATED, TransactionStatus.PENDING):
        txn.status = TransactionStatus.CANCELLED
        txn.save(update_fields=["status", "updated_at"])

    logger.info("pos_collection_cancelled", transaction_id=str(txn.id), closed_upstream=closed)
    return closed


def _public_invoice_url(order: Order) -> str:
    try:
        from apps.invoices.services.invoice_service import InvoiceService

        return InvoiceService.build_public_invoice_url(order_id=str(order.id))
    except Exception:  # a broken invoice setting must never stop the till polling
        logger.warning("pos_invoice_url_failed", order_id=str(order.id), exc_info=True)
        return ""


def _booking(order: Order) -> dict | None:
    booking = getattr(order, "pos_booking", None)
    if booking is None:
        return None
    from apps.pos.bookings import serialise
    return serialise(booking)


def _price_override(item) -> dict:
    """A line's price for this sale, as the till sends it; empty when it has none."""
    override = (getattr(item, "product_snapshot", None) or {}).get("price_override")
    if not override:
        return {}
    return {"price": override["price"], "price_reason": override.get("reason", "")}


def payment_state(*, order: Order) -> dict:
    """
    What the counter polls.

    Reads the ledger only. If this ever starts asking Razorpay directly, a slow or
    lying response becomes a "PAID" on the till, which is exactly the failure the
    webhook-is-authoritative rule exists to prevent.
    """
    from apps.pos import advances, order_service

    order.refresh_from_db()
    discount_base, discount_excluded = order_service.manual_discount_scope(order)
    return {
        "order_number": order.order_number,
        "payment_status": order.payment_status,
        # The pricing breakdown, so the counter can show what was taken off the
        # price rather than only the figure that survived it. Sent from here
        # rather than remembered by the tablet: a discount applied on the payment
        # screen, or a refresh mid-sale, must not leave the till showing stale
        # arithmetic to a customer who is watching it.
        "subtotal": str(order.subtotal),
        "discount_amount": str(order.discount_amount),
        "manual_discount_amount": str(order.manual_discount_amount),
        "manual_discount_reason": order.manual_discount_reason or "",
        # What a whole-bill discount may be taken from, and the items it skips.
        "manual_discount_base": str(discount_base),
        "manual_discount_excluded": discount_excluded,
        # Already inside the subtotal: what the item discounts took off.
        "item_savings": str(order_service.item_savings(order)),
        # Named, not lumped into a mystery "other charges" line. A staff member
        # asked what a charge was and could not answer the customer; that is the
        # bug, and an itemised name is the fix.
        "tax_amount": str(order.tax_amount),
        "shipping_cost": str(order.shipping_cost),
        "grand_total": str(order.grand_total),
        # Who it is for, and what is on it. Both exist so a counter that has been
        # refreshed — or rebuilt under the staff member's hands — can put the
        # sale back on screen instead of showing an anonymous total. The lines
        # are also what "back to cart" refills from: the tablet's own copy of the
        # basket is gone after a reload, but the order still knows.
        "contact_name": order.contact_name or "",
        "contact_phone": order.contact_phone or "",
        "contact_email": order.guest_email or "",
        "contact_date_of_birth": order.contact_date_of_birth.isoformat() if order.contact_date_of_birth else None,
        "contact_anniversary_date": (
            order.contact_anniversary_date.isoformat() if order.contact_anniversary_date else None
        ),
        # Handed over vs courier, and where it is going — so a resumed sale
        # comes back the way it was rung up.
        "fulfilment_type": order.fulfilment_type,
        "shipping_address": order.shipping_address or {},
        "items": [
            {
                "variant_id": str(i.variant_id), "quantity": i.quantity,
                # A price set for this sale comes back with the line on "back to cart".
                **_price_override(i),
            }
            for i in order.items.all()
            if i.variant_id and not i.hamper_id
        ],
        # Hampers rung up on the sale (box line left out — the template names
        # it), so "back to cart" rebuilds them as hampers, not loose pieces.
        "hampers": [
            {
                "template_id": str(h.template_id) if h.template_id else None,
                "name": (h.template_snapshot or {}).get("name") or "Hamper",
                "gift_message": h.gift_message,
                "items": [
                    {"variant_id": str(i.variant_id), "quantity": i.quantity}
                    for i in h.items.all()
                    if i.variant_id and i.hamper_slot_label
                ],
            }
            for h in order.hampers.all().order_by("created_at")
        ],
        # Quick items (no barcode, no catalogue entry) on the sale, so "back to
        # cart" can put them back too. A separate key: older tills read
        # ``items`` as variant lines only.
        "quick_items": [
            {
                "quick_item_id": str(line.quick_item_id), "quantity": line.quantity,
                **_price_override(line.order_item),
            }
            for line in order.pos_quick_lines.select_related("order_item")
        ],
        # Signed link to the A4 invoice PDF. The public invoice endpoint refuses
        # an unsigned URL, which is what the till used to build for itself.
        "invoice_url": _public_invoice_url(order),
        "amount_paid": str(tender_service.amount_paid(order)),
        "balance_due": str(tender_service.balance_due(order)),
        # Set when the sale is an advance booking (advance now, balance later).
        "booking": _booking(order),
        # An open advance used on this sale (products were chosen later).
        "advance": advances.for_order(order),
        # Lets the counter word its prompts for the rail actually in use.
        "upi_provider": counter_upi_provider(),
        "tenders": [
            {
                "method": t.method,
                "provider": t.provider or "",
                "amount": str(t.amount_applied),
                "status": t.status,
                "reference": (t.raw or {}).get("upi_reference", "") if t.raw else "",
                "at": t.created_at,
            }
            for t in order.tenders.all()
        ],
    }
