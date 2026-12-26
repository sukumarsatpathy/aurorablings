"""
pos.services
~~~~~~~~~~~~

Shift lifecycle and the cash tender.

The one rule worth stating plainly: cash at the counter is only ever recorded
through :func:`take_cash_tender`, which writes into the payments tender ledger
*and* attaches the tender to the open shift.  Anything that records cash without
a shift is money that cannot be reconciled at close, which is the whole failure
mode a POS exists to prevent.
"""

from __future__ import annotations

from decimal import Decimal

import structlog
from django.db import transaction
from django.db.models import Count, Q, Sum
from django.utils import timezone

from apps.orders.models import Order, PaymentStatus, SalesChannel
from apps.payments import tender_service
from apps.payments.models import TenderMethod, TenderStatus
from apps.pos.models import (
    CashMovementType,
    POSCashMovement,
    POSShift,
    POSTerminal,
    ShiftStatus,
)

logger = structlog.get_logger(__name__)

ZERO = Decimal("0.00")


class ShiftError(Exception):
    """Raised when a shift operation would leave the drawer unaccountable."""


# ─────────────────────────────────────────────────────────────
#  Shift lifecycle
# ─────────────────────────────────────────────────────────────

@transaction.atomic
def open_shift(*, terminal: POSTerminal, staff, opening_float: Decimal = ZERO) -> POSShift:
    """Start trading on a terminal with a counted float."""
    if opening_float < ZERO:
        raise ShiftError("Opening float cannot be negative.")

    if POSShift.objects.filter(terminal=terminal, status=ShiftStatus.OPEN).exists():
        raise ShiftError(
            f"Terminal {terminal.code} already has an open shift. Close it before opening another."
        )

    shift = POSShift.objects.create(
        terminal=terminal,
        opened_by=staff,
        opening_float=Decimal(opening_float).quantize(Decimal("0.01")),
    )
    logger.info("pos_shift_opened", shift_id=str(shift.id), terminal=terminal.code,
                staff=getattr(staff, "id", None), opening_float=str(opening_float))
    return shift


def cash_taken(shift: POSShift) -> Decimal:
    """Cash collected during this shift: sales, and open advances. Voided ones don't count."""
    from apps.pos.advances import cash_on_shift

    total = shift.tenders.filter(
        method=TenderMethod.CASH, status=TenderStatus.CAPTURED,
    ).aggregate(total=Sum("amount_applied"))["total"]
    return ((total or ZERO) + cash_on_shift(shift)).quantize(Decimal("0.01"))


def cash_movements_net(shift: POSShift) -> Decimal:
    """Pay-ins minus pay-outs and cash refunds."""
    net = ZERO
    for movement in shift.cash_movements.all():
        net += movement.signed_amount
    return net.quantize(Decimal("0.01"))


def expected_cash(shift: POSShift) -> Decimal:
    """
    What should physically be in the drawer right now.

    Derived from the ledger every time it is asked for, never stored as a running
    total — a counter that drifts is worse than no counter.
    """
    return (shift.opening_float + cash_taken(shift) + cash_movements_net(shift)).quantize(Decimal("0.01"))


def open_part_paid_orders(shift: POSShift):
    """
    Sales on this shift that hold real cash but were never completed.

    These are the reason a shift close can be wrong while every individual number
    looks right, so the close surfaces them rather than silently absorbing them.
    """
    # Booked sales are part-paid on purpose (advance now, balance later) and are
    # tracked on the bookings list instead — including cancelled bookings, whose
    # forfeited advance stays captured on a cancelled order.
    return Order.objects.filter(
        Q(pos_shift=shift) & Q(payment_status=PaymentStatus.PARTIALLY_PAID)
    ).filter(pos_booking__isnull=True)


@transaction.atomic
def close_shift(
    *,
    shift: POSShift,
    staff,
    counted_cash: Decimal,
    note: str = "",
    force: bool = False,
) -> POSShift:
    """
    Count the drawer and close.

    Refuses while part-paid orders are open unless ``force`` is passed, because
    that is exactly when unmatched cash hides.  Forcing is allowed — a stall has
    to be able to pack up — but it is recorded in the close note.
    """
    # Locked, so an advance can't be taken between the count and the close.
    POSShift.objects.select_for_update().filter(pk=shift.pk).first()
    if not shift.is_open:
        raise ShiftError("This shift is already closed.")

    outstanding = list(open_part_paid_orders(shift))
    if outstanding and not force:
        numbers = ", ".join(o.order_number for o in outstanding[:5])
        raise ShiftError(
            f"{len(outstanding)} part-paid order(s) still open on this shift ({numbers}). "
            "Settle or void them, or close with force=true to record it as-is."
        )

    expected = expected_cash(shift)
    counted = Decimal(counted_cash).quantize(Decimal("0.01"))

    shift.status = ShiftStatus.CLOSED
    shift.closed_by = staff
    shift.closed_at = timezone.now()
    shift.counted_cash = counted
    shift.expected_cash = expected
    shift.variance = (counted - expected).quantize(Decimal("0.01"))
    shift.close_note = note or (
        f"Forced close with {len(outstanding)} part-paid order(s) open." if outstanding else ""
    )
    shift.save(update_fields=[
        "status", "closed_by", "closed_at", "counted_cash",
        "expected_cash", "variance", "close_note",
    ])

    logger.info(
        "pos_shift_closed",
        shift_id=str(shift.id), terminal=shift.terminal.code,
        expected=str(expected), counted=str(counted), variance=str(shift.variance),
        part_paid_open=len(outstanding),
    )
    return shift


@transaction.atomic
def record_cash_movement(
    *,
    shift: POSShift,
    movement_type: str,
    amount: Decimal,
    reason: str,
    staff=None,
    order=None,
) -> POSCashMovement:
    """Money in or out of the drawer for a reason that is not a sale."""
    if not shift.is_open:
        raise ShiftError("Cannot move cash on a closed shift.")

    amount = Decimal(amount).quantize(Decimal("0.01"))
    if amount <= ZERO:
        raise ShiftError("Cash movement amount must be positive; the type carries the direction.")
    if not reason:
        raise ShiftError("A cash movement needs a reason — an unexplained drawer change is the thing being prevented.")

    movement = POSCashMovement.objects.create(
        shift=shift, movement_type=movement_type, amount=amount,
        reason=reason, created_by=staff, order=order,
    )
    logger.info("pos_cash_movement", shift_id=str(shift.id), type=movement_type,
                amount=str(amount), reason=reason)
    return movement


# ─────────────────────────────────────────────────────────────
#  Cash tender
# ─────────────────────────────────────────────────────────────

def attach_to_counter(*, order: Order, shift: POSShift, staff=None) -> Order:
    """
    Stamp an order as a counter sale.

    Everything that reports on POS activity — the part-paid list, the shift close
    guard, the online/POS split in reporting — reads ``channel``, ``pos_shift``
    and ``pos_terminal``. Nothing was writing them, which meant a counter sale was
    invisible to all of it. Any order taking money at a till gets stamped here, on
    the first tender, before it can go missing.

    Never re-stamps an order onto a different shift: if a sale was started
    yesterday and finished today, the cash it already holds belongs to yesterday's
    drawer and moving it would unbalance both.
    """
    fields = []

    if order.channel != SalesChannel.POS:
        order.channel = SalesChannel.POS
        fields.append("channel")
    if order.pos_shift_id is None:
        order.pos_shift = shift
        fields.append("pos_shift")
    if order.pos_terminal_id is None:
        order.pos_terminal = shift.terminal
        fields.append("pos_terminal")
    if staff is not None and order.created_by_staff_id is None:
        order.created_by_staff = staff
        fields.append("created_by_staff")

    if fields:
        order.save(update_fields=fields)
        logger.info("pos_order_attached", order_id=str(order.id), shift_id=str(shift.id),
                    fields=fields)
    return order


@transaction.atomic
def take_cash_tender(
    *,
    order: Order,
    shift: POSShift,
    staff,
    amount_applied: Decimal,
    cash_received: Decimal | None = None,
):
    """
    Take cash at the counter for one leg of a sale.

    ``amount_applied`` is what the sale is credited with; ``cash_received`` is
    what the customer physically handed over.  The difference is change — a
    drawer movement, never revenue.  Both are stored, because a shift that only
    knows the applied figure cannot be counted.
    """
    if not shift.is_open:
        raise ShiftError("Cannot take cash against a closed shift.")

    attach_to_counter(order=order, shift=shift, staff=staff)

    tender = tender_service.record_tender(
        order=order,
        method=TenderMethod.CASH,
        amount_applied=amount_applied,
        cash_received=cash_received,
        collected_by=staff,
        shift=shift,
        payment_method="cash",
    )
    return tender


#: A full UPI reference (RRN/UTR) is 12 digits. Anything shorter is the last few
#: digits staff read off the Paytm app — fine for matching, not unique enough to
#: refuse a second sale over.
FULL_UPI_REFERENCE_LENGTH = 12
MIN_UPI_REFERENCE_LENGTH = 4

#: UPI taken on the shop's own merchant devices, with no callback into this
#: system: the Paytm Soundbox / device and the PhonePe QR standee. Staff confirm
#: each one with the UPI reference. Key = tender provider, value = display name.
MANUAL_UPI_PROVIDERS = {"paytm": "Paytm", "phonepe": "PhonePe"}


def resolve_partial_amount(outstanding: Decimal, amount) -> Decimal:
    """The amount to collect: `amount` if given (0 < amount <= outstanding), else the balance."""
    if amount in (None, ""):
        return outstanding
    try:
        value = Decimal(str(amount)).quantize(Decimal("0.01"))
    except Exception:
        raise ShiftError("Enter a valid amount.")
    if value <= ZERO:
        raise ShiftError("The amount must be more than zero.")
    if value > outstanding:
        raise ShiftError(f"The amount can't be more than the balance of {outstanding}.")
    return value


def normalise_upi_reference(reference: str) -> str:
    return "".join(ch for ch in str(reference or "") if ch.isalnum()).upper()


def check_upi_reference(*, provider: str, reference: str) -> str:
    """The tidied reference; refused when too short, or a full one already used."""
    from apps.payments.models import OrderTender
    from apps.pos.models import POSAdvance

    label = MANUAL_UPI_PROVIDERS[provider]
    ref = normalise_upi_reference(reference)
    if len(ref) < MIN_UPI_REFERENCE_LENGTH:
        raise ShiftError(
            f"Enter the UPI reference from the {label} app (at least the last "
            f"{MIN_UPI_REFERENCE_LENGTH} characters)."
        )

    if len(ref) >= FULL_UPI_REFERENCE_LENGTH:
        clash = (
            OrderTender.objects
            .filter(provider=provider, status=TenderStatus.CAPTURED, raw__upi_reference=ref)
            .select_related("order")
            .first()
        )
        if clash is not None:
            raise ShiftError(
                f"UPI reference {ref} is already recorded on order {clash.order.order_number}."
            )
        advance = POSAdvance.objects.filter(
            method=provider, voided_at__isnull=True, upi_reference=ref,
        ).first()
        if advance is not None:
            raise ShiftError(f"UPI reference {ref} is already recorded on advance {advance.number}.")
    return ref


@transaction.atomic
def take_upi_tender(
    *, order: Order, shift: POSShift, staff, reference: str, provider: str = "paytm",
    amount: Decimal | None = None,
):
    """
    Record a UPI payment the customer made on one of the shop's own merchant
    UPI rails — the Paytm device (``provider="paytm"``, the default) or the
    PhonePe QR (``provider="phonepe"``).

    Paytm's Soundbox and standee have no callback into this system, so a person
    confirms it: they heard the Soundbox (or saw it in the Paytm app) and type
    the UPI reference. The reference is mandatory — it is the only thing that
    lets the day's counter UPI be matched against the Paytm settlement.

    The amount is always the outstanding balance, read from the ledger here. The
    counter does not send one: on a split sale the cash leg is already in, and a
    figure from the tablet is a figure that can be wrong.

    The reference is kept in ``raw``/``notes`` rather than ``provider_ref``.
    ``provider_ref`` is unique per provider and a duplicate silently returns the
    existing tender — right for webhook redelivery, wrong for staff typing the
    last four digits, which can legitimately repeat. A full 12-digit reference
    *is* unique, so a repeat of one is refused instead.
    """
    if not shift.is_open:
        raise ShiftError("Cannot take a payment against a closed shift.")

    provider = str(provider or "paytm").strip().lower()
    if provider not in MANUAL_UPI_PROVIDERS:
        raise ShiftError(f"Unknown UPI provider '{provider}'.")
    label = MANUAL_UPI_PROVIDERS[provider]

    ref = check_upi_reference(provider=provider, reference=reference)

    outstanding = tender_service.balance_due(order)
    if outstanding <= ZERO:
        raise ShiftError("This order is already fully paid.")
    # An advance may be less than the balance; by default the whole balance,
    # exactly as before.
    amount = resolve_partial_amount(outstanding, amount)

    attach_to_counter(order=order, shift=shift, staff=staff)

    tender = tender_service.record_tender(
        order=order,
        method=TenderMethod.UPI,
        amount_applied=amount,
        provider=provider,
        collected_by=staff,
        shift=shift,
        payment_method="upi",
        notes=f"{label} UPI ref {ref}",
        raw={"upi_reference": ref, "confirmed_manually": True},
    )

    # The ledger has no provider_ref to hand mark_paid, so the order would be
    # "paid" with no reference on it. Give it the one staff typed.
    order.refresh_from_db()
    if not order.payment_reference:
        order.payment_reference = f"{provider.upper()}-UPI-{ref}"
        order.save(update_fields=["payment_reference"])

    logger.info(
        "pos_manual_upi_confirmed", provider=provider, order_id=str(order.id),
        amount=str(amount), reference=ref, staff=getattr(staff, "id", None),
    )
    return tender


@transaction.atomic
def void_cash_tender(*, tender, staff, reason: str = "sale voided"):
    """
    Take a cash leg back out: the ledger entry is voided and the physical refund
    is recorded against the shift, so the drawer still counts.
    """
    if tender.method != TenderMethod.CASH:
        raise ShiftError("Only cash tenders are voided this way; gateway legs are refunded.")
    if tender.status != TenderStatus.CAPTURED:
        raise ShiftError("This tender is not captured.")

    shift = tender.shift
    tender_service.void_tender(tender=tender, reason=reason, changed_by=staff)

    # No POSCashMovement row is written here on purpose. Voiding already removes
    # the tender from cash_taken(), which lowers expected_cash by exactly the
    # refunded amount; adding a movement as well would deduct it twice and leave
    # every forced close looking long.
    if shift:
        logger.info("pos_cash_tender_voided", tender_id=str(tender.id), shift_id=str(shift.id))
    return tender


# ─────────────────────────────────────────────────────────────
#  Voiding a part-paid sale
# ─────────────────────────────────────────────────────────────

@transaction.atomic
def void_sale(*, order: Order, staff, reason: str) -> Order:
    """
    Abandon a counter sale that already holds money.

    The scenario is ordinary: cash was taken, the customer changed their mind or
    walked off before the QR was paid, and the sale has to go away. What must not
    happen is the money going away quietly with it — so every cash leg is voided
    explicitly, which is what pulls it back out of the shift's expected drawer
    total, and the stock is released by the existing cancel path.

    Gateway legs are deliberately *not* voided here. Money that reached Razorpay
    comes back through the refund API, not by editing a row; a captured gateway
    tender makes this refuse and points at the refund flow instead.
    """
    if not reason:
        raise ShiftError("A void needs a reason. An unexplained reversal is what this prevents.")

    captured = order.tenders.filter(status=TenderStatus.CAPTURED)
    # A staff-confirmed Paytm UPI leg is not a gateway payment this system can
    # refund through an API — it is a ledger entry a person made. Voiding takes
    # it back out; the money itself is refunded from the Paytm for Business app.
    manual_upi_legs = captured.filter(method=TenderMethod.UPI, provider__in=list(MANUAL_UPI_PROVIDERS))
    gateway_legs = (
        captured.exclude(method__in=[TenderMethod.CASH, TenderMethod.ADVANCE])
        .exclude(pk__in=manual_upi_legs.values("pk"))
    )
    if gateway_legs.exists():
        raise ShiftError(
            "This sale has a settled gateway payment. Refund it through the refund "
            "flow rather than voiding — the money is with Razorpay, not in the drawer."
        )

    refunded = ZERO
    for tender in captured.filter(method=TenderMethod.CASH):
        tender_service.void_tender(tender=tender, reason=f"sale voided: {reason}", changed_by=staff)
        refunded += tender.amount_applied

    # An open advance used on this sale goes back to the customer's advance —
    # no money moves, it was never in this sale's drawer.
    advance_returned = ZERO
    for tender in list(captured.filter(method=TenderMethod.ADVANCE)):
        tender_service.void_tender(tender=tender, reason=f"sale voided: {reason}", changed_by=staff)
        advance_returned += tender.amount_applied

    upi_to_refund = ZERO
    to_refund_by_provider = {key: ZERO for key in MANUAL_UPI_PROVIDERS}
    for tender in list(manual_upi_legs):
        name = MANUAL_UPI_PROVIDERS.get(tender.provider, tender.provider)
        tender_service.void_tender(
            tender=tender, reason=f"sale voided: {reason} (refund via {name} app)", changed_by=staff,
        )
        upi_to_refund += tender.amount_applied
        to_refund_by_provider[tender.provider] = to_refund_by_provider.get(tender.provider, ZERO) + tender.amount_applied

    order.refresh_from_db()

    from apps.orders.services import cancel_order
    cancel_order(order=order, changed_by=staff, reason=f"POS void: {reason}")

    order.refresh_from_db()
    logger.info(
        "pos_sale_voided",
        order_id=str(order.id), order_number=order.order_number,
        cash_refunded=str(refunded), paytm_upi_to_refund=str(upi_to_refund), reason=reason,
        staff=getattr(staff, "id", None),
    )
    # Not fields — read by the view so staff are told to refund the UPI part,
    # and from which app.
    order.paytm_upi_to_refund = to_refund_by_provider.get("paytm", ZERO)
    order.advance_returned = advance_returned
    order.phonepe_upi_to_refund = to_refund_by_provider.get("phonepe", ZERO)
    return order


def part_paid_orders(*, terminal=None, shift=None):
    """
    Every counter sale holding money that was never completed.

    This is the list that belongs on the counter screen permanently. An order with
    cash against it and no second leg is the one thing that must not be forgotten
    at closing time, and nothing else in the system will raise its hand about it.
    """
    qs = Order.objects.filter(
        payment_status=PaymentStatus.PARTIALLY_PAID,
        channel=SalesChannel.POS,
        pos_booking__isnull=True,   # bookings have their own list
    ).select_related("pos_terminal", "pos_shift").order_by("-created_at")

    if shift is not None:
        qs = qs.filter(pos_shift=shift)
    elif terminal is not None:
        qs = qs.filter(pos_terminal=terminal)
    return qs



def shift_summary(shift: POSShift) -> dict:
    """
    What was traded on this shift, by tender.

    The number staff care about at close is not the order count — it is how much
    of the day was cash, because that is the only part they have to physically
    hand over and be right about. Gateway takings reconcile against Razorpay on
    their own schedule and are shown here only so the total makes sense.
    """
    from apps.payments.models import OrderTender
    from apps.pos import advances

    tenders = OrderTender.objects.filter(shift=shift, status=TenderStatus.CAPTURED)

    def money(value) -> str:
        """Always two places. An aggregate can come back as 2000, and a receipt
        that reads Rs 2000 next to Rs 2798.00 looks like a bug to the person
        holding it."""
        return str((value or ZERO).quantize(Decimal("0.01")))

    by_method: dict[str, dict] = {}
    for row in tenders.values("method").annotate(total=Sum("amount_applied")):
        by_method[row["method"]] = {"total": money(row["total"])}
    for row in tenders.values("method").annotate(count=Count("id")):
        by_method.setdefault(row["method"], {"total": "0.00"})["count"] = row["count"]

    orders = Order.objects.filter(pos_shift=shift)
    discounts = orders.aggregate(
        manual=Sum("manual_discount_amount"), coupon=Sum("discount_amount"),
    )

    return {
        "shift_id": str(shift.id),
        "terminal": shift.terminal.code,
        "opened_at": shift.opened_at,
        "closed_at": shift.closed_at,
        "orders": orders.count(),
        "by_tender": by_method,
        "cash_taken": str(cash_taken(shift)),
        "cash_movements_net": str(cash_movements_net(shift)),
        "opening_float": str(shift.opening_float),
        "expected_cash": str(expected_cash(shift) if shift.is_open else (shift.expected_cash or ZERO)),
        "counted_cash": str(shift.counted_cash) if shift.counted_cash is not None else None,
        "variance": str(shift.variance) if shift.variance is not None else None,
        "manual_discounts": money(discounts["manual"]),
        "coupon_discounts": money(discounts["coupon"]),
        "part_paid_open": open_part_paid_orders(shift).count(),
        # Advance bookings: booked on this shift, and booking money taken on it.
        "bookings": _shift_bookings(shift),
        # Open advances taken on this shift (products chosen later). Not sales,
        # so not in by_tender; the cash ones are in cash_taken / expected_cash.
        "advances": advances.shift_summary(shift),
        # Money spent during the shift. Cash expenses are already inside
        # cash_movements_net (each is a pay_out); UPI ones are listed for the
        # books and do not touch the drawer.
        "expenses": _shift_expenses(shift, money),
        # Every staff-confirmed Paytm UPI payment, to tick off against the
        # Paytm for Business transaction list at close. Paytm never told this
        # system about these, so this list is the only bridge between the two.
        "paytm_upi": [
            {
                "order_number": t.order.order_number,
                "amount": money(t.amount_applied),
                "reference": (t.raw or {}).get("upi_reference", ""),
                "at": t.created_at,
                "by": getattr(t.collected_by, "email", "") if t.collected_by_id else "",
            }
            for t in tenders.filter(provider="paytm").select_related("order", "collected_by").order_by("created_at")
        ] + advances.upi_rows(shift, "paytm"),
        # The same, for the PhonePe QR — tick off against the PhonePe Business app.
        "phonepe_upi": [
            {
                "order_number": t.order.order_number,
                "amount": money(t.amount_applied),
                "reference": (t.raw or {}).get("upi_reference", ""),
                "at": t.created_at,
                "by": getattr(t.collected_by, "email", "") if t.collected_by_id else "",
            }
            for t in tenders.filter(provider="phonepe").select_related("order", "collected_by").order_by("created_at")
        ] + advances.upi_rows(shift, "phonepe"),
    }


def _shift_bookings(shift: POSShift) -> dict:
    from apps.pos.bookings import shift_booking_summary
    return shift_booking_summary(shift)


def _shift_expenses(shift: POSShift, money) -> dict:
    from apps.pos.expenses import expense_totals

    qs = shift.expenses.select_related("created_by").order_by("created_at")
    totals = expense_totals(qs)
    return {
        **totals,
        "items": [
            {
                "id": str(e.id),
                "payment_mode": e.payment_mode,
                "amount": money(e.amount),
                "remarks": e.remarks,
                "upi_reference": e.upi_reference,
                "has_bill": bool(e.bill_image),
                "voided": e.is_voided,
                "at": e.created_at,
                "by": getattr(e.created_by, "email", "") if e.created_by_id else "",
            }
            for e in qs
        ],
    }
