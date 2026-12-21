from celery import shared_task


@shared_task(name="pos.send_booking_reminders")
def send_booking_reminders_task(dry_run: bool = False) -> dict:
    """Daily: email customers whose advance-booking balance is due (see pos.reminders)."""
    from .reminders import send_booking_reminders

    return send_booking_reminders(dry_run=dry_run)
