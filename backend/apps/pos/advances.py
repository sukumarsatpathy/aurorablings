"""
pos.advances
~~~~~~~~~~~~
Open advances: money taken before the customer has chosen any products.

``pos.bookings`` covers "these pieces, pay the rest later" and needs an order.
This covers "take ₹500 now, I'll choose later", where there is nothing to order
yet. The two meet at the end: a bill holding an advance can still be booked.

Money rules
  * The money counts on the shift that took it, once. Used on a bill it becomes
    an ADVANCE tender with **no shift**, so no later drawer counts it again.
  * It pays at most what the bill needs. The rest stays for the next bill.
  * Voiding the bill gives it back (its tender stops being captured).
  * Cancelling keeps the unused part — advances are not refunded.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal

from django.db import transaction
from django.db.models import Count, DecimalField, F, Q, Sum, Value
from django.db.models.functions import Coalesce
from django.utils import timezone

from apps.orders.models import Order
from apps.payments import tender_service
from apps.payments.models import OrderTender, TenderMethod, TenderStatus
from core.logging import get_logger

from .models import POSAdvance, POSAdvanceUse, POSShift

logger = get_logger(__name__)

ZERO = Decimal("0.00")
PAISE = Decimal("0.01")
STATES = ("open", "overdue", "used", "cancelled")

TERMS = (
    "Advance is non-refundable. Products are charged at the price on the day you choose them. "
    "Items are handed over once paid in full."
)


class AdvanceError(Exception):
    """An advance request the counter must be told about in plain words."""


# ─────────────────────────────────────────────────────────────
#  Reading
# ─────────────────────────────────────────────────────────────

def _with_used(qs):
    zero = Value(ZERO, output_field=DecimalField(max_digits=12, decimal_places=2))
    return qs.annotate(
        used_total=Coalesce(
            Sum("uses__tender__amount_applied", filter=Q(uses__tender__status=TenderStatus.CAPTURED)), zero,
        ),
    )


def used(advance: POSAdvance) -> Decimal:
    if hasattr(advance, "used_total"):
        return Decimal(advance.used_total).quantize(PAISE)
    total = advance.uses.filter(tender__status=TenderStatus.CAPTURED).aggregate(
        total=Sum("tender__amount_applied"),
    )["total"]
    return (total or ZERO).quantize(PAISE)


def remaining(advance: POSAdvance) -> Decimal:
    """What can still go on a bill."""
    if advance.voided_at is not None:
        return ZERO
    return max(ZERO, advance.amount - advance.kept_amount - used(advance)).quantize(PAISE)


def advance_state(advance: POSAdvance, *, today: date | None = None) -> str:
    """open | overdue | used | cancelled"""
    if advance.voided_at is None and remaining(advance) > ZERO:
        return "overdue" if advance.expected_date < (today or timezone.localdate()) else "open"
    return "cancelled" if advance.cancelled_at is not None else "used"


def serialise(advance: POSAdvance) -> dict:
    bills = [
        {"order_id": str(u.tender.order_id), "order_number": u.tender.order.order_number,
         "amount": str(u.tender.amount_applied)}
        for u in advance.uses.all() if u.tender.status == TenderStatus.CAPTURED
    ]
    return {
        "id": str(advance.id),
        "number": advance.number,
        "state": advance_state(advance),
        "contact_name": advance.contact_name,
        "contact_phone": advance.contact_phone,
        "contact_email": advance.contact_email,
        "amount": str(Decimal(advance.amount).quantize(PAISE)),
        "used": str(used(advance)),
        "remaining": str(remaining(advance)),
        "method": advance.method,
        "upi_reference": advance.upi_reference,
        "expected_date": advance.expected_date.isoformat(),
        "note": advance.note,
        "bills": bills,
        "created_at": advance.created_at.isoformat(),
        "created_by": getattr(advance.created_by, "email", "") if advance.created_by_id else "",
        # Only a fresh, unused entry can be taken back as a typing mistake.
        "can_void": (
            advance.voided_at is None and advance.cancelled_at is None
            and not bills and advance.shift.is_open
        ),
        "was_mistake": advance.voided_at is not None,
        "cancel_reason": advance.cancel_reason,
    }


def _base():
    return _with_used(
        POSAdvance.objects.select_related("created_by", "shift").prefetch_related("uses__tender__order")
    )


def get(advance_id) -> POSAdvance | None:
    return _base().filter(pk=advance_id).first()


def list_advances(*, state: str = "open") -> list[POSAdvance]:
    """``open`` includes overdue ones: both are still waiting to be used."""
    left = Q(voided_at__isnull=True, amount__gt=F("used_total") + F("kept_amount"))
    if state in ("open", "overdue"):
        qs = _base().filter(left)
        if state == "overdue":
            qs = qs.filter(expected_date__lt=timezone.localdate())
        return list(qs.order_by("expected_date", "created_at"))
    qs = _base().exclude(left).filter(cancelled_at__isnull=(state == "used"))
    return list(qs.order_by("-created_at")[:200])


def for_order(order: Order) -> dict | None:
    """The advance on this bill, for the payment screen."""
    use = (
        POSAdvanceUse.objects.filter(tender__order=order, tender__status=TenderStatus.CAPTURED)
        .select_related("tender").first()
    )
    if use is None:
        return None
    return {**serialise(get(use.advance_id)), "used_here": str(use.tender.amount_applied)}


def slip(advance: POSAdvance) -> dict:
    """The paper the customer takes home."""
    from .receipts import _money, _store, _when, mask_phone

    label = {"cash": "Cash", "paytm": "UPI (Paytm)", "phonepe": "UPI (PhonePe)"}[advance.method]
    spent = used(advance)
    return {
        "number": advance.number,
        "date": _when(advance.created_at),
        "counter": advance.shift.terminal.name,
        "customer": {"name": advance.contact_name, "phone": mask_phone(advance.contact_phone)},
        "amount": _money(advance.amount),
        "paid_by": label,
        "reference": advance.upi_reference,
        "used": _money(spent) if spent > ZERO else "",
        "remaining": _money(remaining(advance)),
        "expected_date": advance.expected_date.strftime("%d %b %Y"),
        "note": advance.note,
        "terms": TERMS,
        "store": _store(),
    }


# ─────────────────────────────────────────────────────────────
#  Writing
# ─────────────────────────────────────────────────────────────

@transaction.atomic
def take(
    *, advance_id, shift: POSShift, staff, contact_name: str, contact_phone: str, amount: Decimal,
    method: str, expected_date: date, contact_email: str = "", upi_reference: str = "", note: str = "",
) -> POSAdvance:
    """
    Record an advance. The till supplies the id, so a request repeated after a
    dropped connection can't take the money twice.
    """
    from . import services

    existing = POSAdvance.objects.filter(pk=advance_id).first()
    if existing is not None:
        return existing

    # Locked so the drawer can't be closed between the check and the entry.
    shift = POSShift.objects.select_for_update().get(pk=shift.pk)
    if not shift.is_open:
        raise AdvanceError("Open a shift before taking an advance.")
    name = " ".join((contact_name or "").split())
    digits = "".join(c for c in (contact_phone or "") if c.isdigit())
    if not name or len(digits) < 10:
        raise AdvanceError("An advance needs the customer's name and 10-digit phone number.")
    amount = Decimal(amount).quantize(PAISE)
    if amount <= ZERO:
        raise AdvanceError("The advance must be more than zero.")
    if expected_date < timezone.localdate():
        raise AdvanceError("The expected date can't be in the past.")

    reference = ""
    if method != "cash":
        try:
            reference = services.check_upi_reference(provider=method, reference=upi_reference)
        except services.ShiftError as exc:
            raise AdvanceError(str(exc)) from exc

    advance, created = POSAdvance.objects.get_or_create(
        id=advance_id,
        defaults={
            "contact_name": name[:150], "contact_phone": digits[-10:], "contact_email": (contact_email or "").strip(),
            "amount": amount, "method": method, "upi_reference": reference,
            "expected_date": expected_date, "note": (note or "").strip()[:255],
            "shift": shift, "created_by": staff,
        },
    )
    if created:
        logger.info(
            "pos_advance_taken", advance_id=str(advance.id), amount=str(amount), method=method,
            shift_id=str(shift.id), staff=getattr(staff, "id", None),
        )
    return advance


@transaction.atomic
def apply_to_order(*, advance_id, order: Order, staff) -> OrderTender:
    """Put the advance on a new bill: as much as the bill needs, no more."""
    # The row lock decides which till gets it when two ask at once.
    advance = POSAdvance.objects.select_for_update().filter(pk=advance_id).first()
    if advance is None:
        raise AdvanceError("That advance no longer exists.")
    left = remaining(advance)
    if left <= ZERO:
        raise AdvanceError(f"Advance {advance.number} of {advance.contact_name} has nothing left on it.")
    due = tender_service.balance_due(order)
    if due <= ZERO:
        raise AdvanceError("There is nothing to pay on this sale.")

    # A bill with no customer on it is this customer's.
    if not (order.contact_phone or "").strip():
        order.contact_phone = advance.contact_phone
        order.contact_name = (order.contact_name or "").strip() or advance.contact_name
        order.save(update_fields=["contact_phone", "contact_name"])

    amount = min(left, due)
    tender = tender_service.record_tender(
        order=order,
        method=TenderMethod.ADVANCE,
        amount_applied=amount,
        collected_by=staff,
        shift=None,   # counted on the day it was taken, never again
        payment_method="cash" if advance.method == "cash" else "upi",
        notes=f"Advance {advance.number}",
        raw={"advance_id": str(advance.id), "advance_number": advance.number},
    )
    POSAdvanceUse.objects.create(advance=advance, tender=tender)
    logger.info(
        "pos_advance_used", advance_id=str(advance.id), order_id=str(order.id),
        amount=str(amount), left=str(left - amount), staff=getattr(staff, "id", None),
    )
    return tender


@transaction.atomic
def cancel(*, advance: POSAdvance, staff, reason: str, mistake: bool = False) -> POSAdvance:
    """
    Close an advance. The unused part is kept by the shop.

    ``mistake`` is different: a wrong entry, taken back as if it never happened
    (cash leaves the expected drawer total). Only unused, on the same open shift.
    """
    reason = (reason or "").strip()
    if not reason:
        raise AdvanceError("Give a reason.")
    advance = POSAdvance.objects.select_for_update().get(pk=advance.pk)
    left = remaining(advance)
    if left <= ZERO:
        raise AdvanceError("This advance has nothing left on it.")
    now = timezone.now()
    if mistake:
        shift = POSShift.objects.select_for_update().get(pk=advance.shift_id)
        if not shift.is_open:
            raise AdvanceError("The shift it was taken on is closed, so it can't be removed as a mistake.")
        if left != advance.amount:
            raise AdvanceError("Part of this advance is already used, so it can't be removed as a mistake.")
        advance.voided_at = now
    else:
        # Added, not set: a voided bill can put money back after an earlier cancel.
        advance.kept_amount += left
    advance.cancelled_at = now
    advance.cancelled_by = staff
    advance.cancel_reason = reason[:255]
    advance.save(update_fields=["voided_at", "kept_amount", "cancelled_at", "cancelled_by", "cancel_reason"])
    logger.info(
        "pos_advance_cancelled", advance_id=str(advance.id), kept="0" if mistake else str(left),
        mistake=mistake, staff=getattr(staff, "id", None),
    )
    return advance


# ─────────────────────────────────────────────────────────────
#  Shift close
# ─────────────────────────────────────────────────────────────

def cash_on_shift(shift: POSShift) -> Decimal:
    total = shift.advances.filter(method="cash", voided_at__isnull=True).aggregate(total=Sum("amount"))["total"]
    return (total or ZERO).quantize(PAISE)


def shift_summary(shift: POSShift) -> dict:
    """Advances taken on this shift. Not sales, so not in the tender totals."""
    rows = {
        r["method"]: r
        for r in shift.advances.filter(voided_at__isnull=True).order_by()
        .values("method").annotate(total=Sum("amount"), n=Count("id"))
    }
    total = sum((r["total"] for r in rows.values()), ZERO)
    return {
        "count": sum(r["n"] for r in rows.values()),
        "total": str(Decimal(total).quantize(PAISE)),
        **{m: str(Decimal(rows[m]["total"] if m in rows else 0).quantize(PAISE)) for m in ("cash", "paytm", "phonepe")},
    }


def upi_rows(shift: POSShift, provider: str) -> list[dict]:
    """To tick off against the Paytm / PhonePe app, beside the sales' payments."""
    return [
        {
            "order_number": a.number, "amount": str(Decimal(a.amount).quantize(PAISE)),
            "reference": a.upi_reference, "at": a.created_at,
            "by": getattr(a.created_by, "email", "") if a.created_by_id else "",
        }
        for a in shift.advances.filter(method=provider, voided_at__isnull=True)
        .select_related("created_by").order_by("created_at")
    ]
