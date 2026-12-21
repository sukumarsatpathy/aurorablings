"""
pos.bookings
~~~~~~~~~~~~
Advance bookings: take part of the money now, the balance on a due date.

A booking is an ordinary counter order that is part-paid *on purpose*. Its
money is in the tender ledger like any sale's; ``POSBooking`` only marks the
intent, so that

* the shift close no longer treats it as an abandoned part-paid sale,
* the counter can list what is due and reopen it to collect the balance,
* the advance can be forfeited (order cancelled, stock released, tenders kept).

Cash taken for the balance on a later day lands in *that* day's shift (the
tender carries the shift it was taken on; ``attach_to_counter`` never moves the
order), so every drawer still counts.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal

from django.db import transaction
from django.utils import timezone

from apps.orders.models import Order, OrderStatus, PaymentStatus, SalesChannel
from apps.payments import tender_service
from core.logging import get_logger

from .models import POSBooking, POSShift

logger = get_logger(__name__)

ZERO = Decimal("0.00")


class BookingError(Exception):
    """A booking request the counter must be told about in plain words."""


# ─────────────────────────────────────────────────────────────
#  Reading
# ─────────────────────────────────────────────────────────────

def booking_state(booking: POSBooking, *, today: date | None = None) -> str:
    """cancelled | settled | overdue | open"""
    if booking.is_cancelled:
        return "cancelled"
    if tender_service.balance_due(booking.order) <= ZERO:
        return "settled"
    today = today or timezone.localdate()
    return "overdue" if booking.due_date < today else "open"


def serialise(booking: POSBooking) -> dict:
    order = booking.order
    paid = tender_service.amount_paid(order)
    balance = tender_service.balance_due(order)
    return {
        "id": str(booking.id),
        "order_id": str(order.id),
        "order_number": order.order_number,
        "state": booking_state(booking),
        "due_date": booking.due_date.isoformat(),
        "note": booking.note,
        "advance_amount": str(booking.advance_amount),
        "grand_total": str(order.grand_total),
        "amount_paid": str(paid),
        "balance_due": str(balance),
        "contact_name": order.contact_name or "",
        "contact_phone": order.contact_phone or "",
        "fulfilment_type": order.fulfilment_type,
        "hamper_count": order.hampers.count(),
        "created_at": booking.created_at.isoformat(),
        "created_by": getattr(booking.created_by, "email", "") if booking.created_by_id else "",
        "cancelled_at": booking.cancelled_at.isoformat() if booking.cancelled_at else None,
        "cancel_reason": booking.cancel_reason,
    }


def list_bookings(*, state: str = "open") -> list[POSBooking]:
    """
    state: open (not cancelled, balance due — overdue included), overdue,
    settled, cancelled, all.
    """
    qs = (
        POSBooking.objects
        .select_related("order", "created_by")
        .order_by("due_date", "created_at")
    )
    if state == "cancelled":
        return list(qs.filter(cancelled_at__isnull=False).order_by("-cancelled_at")[:200])
    if state == "all":
        return list(qs.order_by("-created_at")[:200])
    live = qs.filter(cancelled_at__isnull=True)
    if state == "settled":
        return [b for b in live.order_by("-created_at")[:300] if booking_state(b) == "settled"][:200]
    # open / overdue: only ones still owing — PARTIALLY_PAID, or nothing paid yet.
    owing = live.exclude(order__payment_status=PaymentStatus.PAID).exclude(order__status=OrderStatus.CANCELLED)
    rows = [b for b in owing if booking_state(b) in ("open", "overdue")]
    if state == "overdue":
        rows = [b for b in rows if booking_state(b) == "overdue"]
    return rows


# ─────────────────────────────────────────────────────────────
#  Writing
# ─────────────────────────────────────────────────────────────

@transaction.atomic
def book_order(*, order: Order, shift: POSShift | None, staff, due_date: date, note: str = "") -> POSBooking:
    """
    Turn a counter sale holding an advance into a booking.

    Needs money already taken (any amount, even the whole total) and a due date
    that is not in the past.
    """
    order = Order.objects.select_for_update().get(pk=order.pk)
    if hasattr(order, "pos_booking"):
        raise BookingError(f"Order {order.order_number} is already booked.")
    if order.status in (OrderStatus.CANCELLED, OrderStatus.DRAFT):
        raise BookingError("This sale can't be booked in its current state.")
    if order.channel != SalesChannel.POS:
        raise BookingError("Only counter sales can be booked.")
    if due_date is None:
        raise BookingError("Choose the date the balance is due.")
    if due_date < timezone.localdate():
        raise BookingError("The due date can't be in the past.")

    paid = tender_service.amount_paid(order)
    if paid <= ZERO:
        raise BookingError("Take the advance first — a booking needs some money paid.")

    booking = POSBooking.objects.create(
        order=order,
        due_date=due_date,
        note=(note or "").strip()[:255],
        advance_amount=paid,
        shift=shift,
        created_by=staff,
    )
    logger.info(
        "pos_booking_created", order_id=str(order.id), order_number=order.order_number,
        advance=str(paid), balance=str(tender_service.balance_due(order)),
        due_date=due_date.isoformat(), staff=getattr(staff, "id", None),
    )
    return booking


@transaction.atomic
def cancel_booking(*, booking: POSBooking, staff, reason: str) -> POSBooking:
    """
    Cancel a booking. The advance is forfeited — not refunded.

    The order is cancelled through the normal path (stock released, quick items
    restocked) but its tenders stay captured: no void, no drawer movement, so
    no closed shift changes.
    """
    if not (reason or "").strip():
        raise BookingError("Give a reason for cancelling the booking.")
    booking = POSBooking.objects.select_for_update().select_related("order").get(pk=booking.pk)
    if booking.is_cancelled:
        raise BookingError("This booking is already cancelled.")
    order = booking.order
    if order.payment_status == PaymentStatus.PAID:
        raise BookingError("This booking is fully paid — it can't be cancelled here.")

    from apps.orders.services import cancel_order

    forfeited = tender_service.amount_paid(order)
    cancel_order(order=order, changed_by=staff, reason=f"Booking cancelled — advance kept. {reason.strip()}")

    booking.cancelled_at = timezone.now()
    booking.cancelled_by = staff
    booking.cancel_reason = reason.strip()[:255]
    booking.save(update_fields=["cancelled_at", "cancelled_by", "cancel_reason"])
    logger.info(
        "pos_booking_cancelled", order_id=str(order.id), order_number=order.order_number,
        forfeited=str(forfeited), staff=getattr(staff, "id", None),
    )
    return booking


def shift_booking_summary(shift: POSShift) -> dict:
    """For the close-out: advances booked on this shift, and booking money taken on it."""
    from django.db.models import Sum

    from apps.payments.models import OrderTender, TenderStatus

    booked = shift.bookings.all()
    taken = OrderTender.objects.filter(
        shift=shift, status=TenderStatus.CAPTURED, order__pos_booking__isnull=False,
    )
    total = taken.aggregate(total=Sum("amount_applied"))["total"] or ZERO
    return {
        "booked_count": booked.count(),
        "advances_booked": str(sum((b.advance_amount for b in booked), ZERO).quantize(Decimal("0.01"))),
        # Everything collected on this shift for bookings — advances and balances.
        "booking_payments": str(Decimal(total).quantize(Decimal("0.01"))),
    }
