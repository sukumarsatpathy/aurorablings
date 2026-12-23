"""
pos.held_bills
~~~~~~~~~~~~~~

Put a cart aside, serve someone else, open it again (on any till).

A held bill reserves no stock and is not an order. See ``POSHeldBill``.
"""

from __future__ import annotations

from datetime import timedelta

from django.db import transaction
from django.utils import timezone

from core.logging import get_logger

from .models import POSHeldBill

logger = get_logger(__name__)

#: Opened or discarded bills carry a customer's details and have no further use.
KEEP_CLOSED_DAYS = 30


class HeldBillError(Exception):
    pass


def open_bills():
    return POSHeldBill.objects.filter(closed_at__isnull=True).select_related("terminal", "created_by")


def hold(*, bill_id, staff, data: dict, label: str = "", subtotal=0, terminal=None) -> POSHeldBill:
    count = sum(line["quantity"] for line in data["lines"]) + sum(
        1 + sum(i["quantity"] for i in h["items"]) for h in data["hampers"]
    )
    if not count:
        raise HeldBillError("There is nothing on this bill to hold.")
    POSHeldBill.objects.filter(
        closed_at__lt=timezone.now() - timedelta(days=KEEP_CLOSED_DAYS),
    ).delete()
    bill, created = POSHeldBill.objects.get_or_create(
        id=bill_id,
        defaults={
            "label": label.strip(), "data": data, "item_count": count, "subtotal": subtotal,
            "terminal": terminal, "created_by": staff,
        },
    )
    if created:
        logger.info("pos_bill_held", bill_id=str(bill.id), items=count)
    return bill


@transaction.atomic
def close(*, bill_id, staff, claim_key=None, discard: bool = False) -> POSHeldBill:
    """
    Take a bill off the list: opened on a till, or discarded.

    Only one till can open a bill; the row lock decides which. The same request
    sent twice (a dropped connection) succeeds both times.
    """
    bill = POSHeldBill.objects.select_for_update().filter(pk=bill_id).first()
    if bill is None:
        raise HeldBillError("That held bill no longer exists.")
    if bill.closed_at is not None:
        same = bill.was_discarded if discard else (claim_key is not None and bill.claim_key == claim_key)
        if same:
            return bill
        raise HeldBillError(
            "That held bill was discarded." if bill.was_discarded
            else "That held bill was already opened on another till."
        )
    bill.closed_at = timezone.now()
    bill.closed_by = staff
    bill.was_discarded = discard
    bill.claim_key = None if discard else claim_key
    bill.save(update_fields=["closed_at", "closed_by", "was_discarded", "claim_key"])
    logger.info("pos_held_bill_closed", bill_id=str(bill.id), discarded=discard)
    return bill


def serialise(bill: POSHeldBill) -> dict:
    staff = bill.created_by
    return {
        "id": str(bill.id),
        "label": bill.label,
        "data": bill.data,
        "item_count": bill.item_count,
        "subtotal": str(bill.subtotal),
        "terminal": bill.terminal.code if bill.terminal_id else "",
        "held_by": (staff.first_name or staff.email.split("@")[0]) if staff else "",
        "created_at": bill.created_at,
    }
