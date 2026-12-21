"""
Balance-due reminder emails for POS advance bookings.

Runs once a day (see CELERY_BEAT_SCHEDULE "pos-booking-reminders"). For every
live booking that still owes money and has an email address:

  * "before"  — 2 days before the due date (or the next run after, if missed),
  * "due"     — on the due date,
  * "overdue" — the day after, if still unpaid.

Each is sent at most once (timestamps on the booking). A run sends one email
per booking — the latest stage that applies — and marks earlier stages as
done, so a booking created the day before it falls due doesn't get two emails
in one morning. WhatsApp comes later; email only for now.
"""

from __future__ import annotations

from datetime import date

from django.utils import timezone

from apps.orders.models import OrderStatus, PaymentStatus
from apps.payments import tender_service
from core.logging import get_logger

from .models import POSBooking

logger = get_logger(__name__)

BEFORE_DAYS = 2
STAGES = ("before", "due", "overdue")
SUBJECTS = {
    "before": "Reminder: balance for your Aurora Blings order {number} is due on {due}",
    "due": "Today: balance for your Aurora Blings order {number} is due",
    "overdue": "Your Aurora Blings order {number} is waiting — balance overdue",
}


def booking_reminders_enabled() -> bool:
    from apps.features.services import get_setting

    value = get_setting("booking_reminders_enabled", default=True)
    if isinstance(value, str):
        return value.strip().lower() in {"1", "true", "yes", "on"}
    return bool(value)


def recipient_for(booking: POSBooking) -> tuple[str, str]:
    order = booking.order
    email = (order.guest_email or "").strip()
    name = (order.contact_name or "").strip()
    if not email and order.user_id:
        email = (order.user.email or "").strip()
        name = name or (order.user.get_full_name() or "").strip()
    return email, name or "there"


def stage_for(booking: POSBooking, today: date) -> str | None:
    """The latest reminder stage due today that hasn't been sent."""
    days_left = (booking.due_date - today).days
    if days_left < 0 and booking.reminder_overdue_sent_at is None:
        return "overdue"
    if days_left == 0 and booking.reminder_due_sent_at is None:
        return "due"
    if 0 < days_left <= BEFORE_DAYS and booking.reminder_before_sent_at is None:
        return "before"
    return None


def _mark(booking: POSBooking, stage: str, now) -> None:
    fields = []
    for s in STAGES[: STAGES.index(stage) + 1]:
        attr = f"reminder_{s}_sent_at"
        if getattr(booking, attr) is None:
            setattr(booking, attr, now)
            fields.append(attr)
    if fields:
        booking.save(update_fields=fields)


def send_booking_reminders(*, today: date | None = None, dry_run: bool = False) -> dict:
    today = today or timezone.localdate()
    result = {"sent": 0, "skipped_no_email": 0, "failed": 0, "dry_run": dry_run}
    if not booking_reminders_enabled():
        result["disabled"] = True
        return result

    from apps.personalisation.tasks import send_branded_email_task
    from apps.pos.receipts import _store

    store = _store()

    live = (
        POSBooking.objects
        .select_related("order", "order__user")
        .filter(cancelled_at__isnull=True)
        .exclude(order__status=OrderStatus.CANCELLED)
        .exclude(order__payment_status=PaymentStatus.PAID)
    )
    now = timezone.now()
    for booking in live:
        stage = stage_for(booking, today)
        if stage is None:
            continue
        balance = tender_service.balance_due(booking.order)
        if balance <= 0:
            continue
        email, name = recipient_for(booking)
        if not email:
            result["skipped_no_email"] += 1
            if not dry_run:
                _mark(booking, stage, now)   # nothing to send to; don't retry daily
            continue
        if dry_run:
            result["sent"] += 1
            continue

        order = booking.order
        due_text = booking.due_date.strftime("%d %b %Y")
        try:
            ok = send_branded_email_task(
                template_name="emails/booking_balance_reminder.html",
                subject=SUBJECTS[stage].format(number=order.order_number, due=due_text),
                recipient=email,
                email_type="booking_balance_reminder",
                context={
                    "customer_name": name,
                    "order_number": order.order_number,
                    "stage": stage,
                    "due_date": due_text,
                    "grand_total": f"{order.grand_total:.2f}",
                    "amount_paid": f"{tender_service.amount_paid(order):.2f}",
                    "balance_due": f"{balance:.2f}",
                    "note": booking.note,
                    "hamper_count": order.hampers.count(),
                    "store_phone": store.get("phone", ""),
                    "store_address": ", ".join(store.get("address_lines") or []),
                },
            )
        except Exception:
            ok = False
            logger.warning("booking_reminder_failed", booking_id=str(booking.id), exc_info=True)
        if ok:
            _mark(booking, stage, now)
            result["sent"] += 1
        else:
            result["failed"] += 1   # retried on tomorrow's run
    logger.info("booking_reminders_run", **result)
    return result
