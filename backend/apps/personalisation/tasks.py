"""Background jobs for photo personalisation (all emails go through here)."""

from __future__ import annotations

from datetime import datetime, timedelta

import structlog
from celery import shared_task
from django.utils import timezone

logger = structlog.get_logger(__name__)


@shared_task(name="personalisation.send_branded_email")
def send_branded_email_task(*, template_name: str, subject: str, recipient: str, context: dict, email_type: str = "generic"):
    from apps.notifications.email_service import _resolve_public_logo_url, send_email

    logo = ""
    try:
        logo = _resolve_public_logo_url()
    except Exception:
        pass
    ctx = {"logo_url": logo, "branding_logo_url": logo, "year": datetime.now().year, **(context or {})}
    return send_email(
        template_name=template_name, subject=subject, context=ctx,
        recipient=recipient, email_type=email_type,
    )


def _summary_lines(req):
    from .services import item_label

    lines = []
    for item in req.items.all():
        need = item.photos_needed
        if need:
            lines.append(f"{item_label(item)}: {need} photo{'s' if need != 1 else ''}")
        else:
            lines.append(f"{item_label(item)}: choose a design, then add your photos")
    return lines


def _fmt(dt):
    return timezone.localtime(dt).strftime("%a, %d %b %Y, %I:%M %p").replace(" 0", " ") if dt else ""


@shared_task(name="personalisation.send_photo_link_email")
def send_photo_link_email_task(request_id: str):
    from .models import PhotoRequest
    from .services import upload_url

    req = PhotoRequest.objects.filter(pk=request_id).first()
    if req is None or not req.customer_email or req.photos_deleted_at:
        return False
    ok = send_branded_email_task(
        template_name="emails/photo_upload_link.html",
        subject="Upload your photos for your Aurora Blings order",
        recipient=req.customer_email,
        email_type="photo_upload_link",
        context={
            "customer_name": req.customer_name or "there",
            "order_number": req.order_number,
            "upload_url": upload_url(req),
            "lines": _summary_lines(req),
            "expires_at": _fmt(req.expires_at),
        },
    )
    if ok:
        PhotoRequest.objects.filter(pk=req.pk).update(link_emailed_at=timezone.now())
    return ok


@shared_task(name="personalisation.send_photos_received_emails")
def send_photos_received_emails_task(request_id: str):
    from apps.features.services import get_setting

    from .models import PhotoRequest
    from .services import ready_label

    req = PhotoRequest.objects.filter(pk=request_id).select_related("order").first()
    if req is None:
        return False
    if req.customer_email:
        send_branded_email_task(
            template_name="emails/photo_received.html",
            subject="We've received your photos",
            recipient=req.customer_email,
            email_type="photo_received",
            context={
                "customer_name": req.customer_name or "there",
                "order_number": req.order_number,
                "ready_label": ready_label(req.order),
                "ready_by": _fmt(req.ready_by),
            },
        )
    # Shop alert.
    shop = ""
    try:
        shop = (get_setting("email.smtp", default={}) or {}).get("reply_to", "") or "connect@aurorablings.com"
    except Exception:
        shop = "connect@aurorablings.com"
    send_branded_email_task(
        template_name="emails/photo_received_admin.html",
        subject=f"Photos received — order {req.order_number[:8]}",
        recipient=shop,
        email_type="photo_received_admin",
        context={
            "customer_name": req.customer_name,
            "order_number": req.order_number,
            "ready_by": _fmt(req.ready_by),
            "lines": _summary_lines(req),
        },
    )
    return True


@shared_task(name="personalisation.send_changes_requested_email")
def send_changes_requested_email_task(request_id: str):
    from .models import PhotoRequest, PhotoUpload
    from .services import item_label, upload_url

    req = PhotoRequest.objects.filter(pk=request_id).first()
    if req is None or not req.customer_email:
        return False
    rejected = PhotoUpload.objects.filter(item__request=req, rejected=True).select_related("item")
    lines = []
    for p in rejected:
        page = (p.item.pages[p.page_index]["title"] if p.page_index < len(p.item.pages) else "")
        lines.append(f"{item_label(p.item)} — {page}, photo {p.slot_index + 1}: {p.reject_reason}")
    return send_branded_email_task(
        template_name="emails/photo_changes_requested.html",
        subject="Please replace a few photos for your order",
        recipient=req.customer_email,
        email_type="photo_changes_requested",
        context={
            "customer_name": req.customer_name or "there",
            "order_number": req.order_number,
            "upload_url": upload_url(req),
            "lines": lines,
        },
    )


@shared_task(name="personalisation.regenerate_invoice")
def regenerate_invoice_task(order_id: str):
    from apps.orders.models import Order
    from apps.invoices.services.invoice_service import InvoiceService

    order = Order.objects.filter(pk=order_id).first()
    if order is None:
        return False
    try:
        InvoiceService.get_or_generate_invoice(order=order, regenerate=True)
        return True
    except Exception:
        logger.warning("photo_invoice_regen_failed", order_id=str(order_id), exc_info=True)
        return False


@shared_task(name="personalisation.daily_sweep")
def daily_sweep_task():
    """
    Safety net + reminders:
      * delete photos for orders already delivered/collected/cancelled (if a hook was missed);
      * one reminder email when nothing was submitted after N hours.
    """
    from apps.features.services import get_setting

    from . import services
    from .models import PhotoRequest, RequestStatus

    deleted = 0
    for req in PhotoRequest.objects.filter(photos_deleted_at__isnull=True, order__status__in=["delivered", "completed"])[:200]:
        deleted += services.delete_photos(req, reason="sweep: order delivered") or 0
    for req in PhotoRequest.objects.filter(photos_deleted_at__isnull=True, order__status__in=["cancelled", "refunded"])[:200]:
        services.delete_photos(req, reason="sweep: order cancelled", final_status=RequestStatus.REVOKED)

    try:
        hours = int(get_setting(services.SETTING_REMINDER_HOURS, default=48) or 48)
    except (TypeError, ValueError):
        hours = 48
    reminded = 0
    if hours > 0:
        due = PhotoRequest.objects.filter(
            status__in=[RequestStatus.SENT, RequestStatus.IN_PROGRESS],
            reminder_sent_at__isnull=True,
            created_at__lte=timezone.now() - timedelta(hours=hours),
            expires_at__gt=timezone.now(),
        ).exclude(customer_email="")[:200]
        for req in due:
            if send_reminder_email(req):
                reminded += 1
    logger.info("personalisation_sweep", deleted=deleted, reminded=reminded)
    return {"deleted": deleted, "reminded": reminded}


def send_reminder_email(req) -> bool:
    from .models import PhotoRequest
    from .services import missing_summary, upload_url

    ok = send_branded_email_task(
        template_name="emails/photo_upload_reminder.html",
        subject="Reminder: upload your photos so we can make your order",
        recipient=req.customer_email,
        email_type="photo_upload_reminder",
        context={
            "customer_name": req.customer_name or "there",
            "order_number": req.order_number,
            "upload_url": upload_url(req),
            "lines": missing_summary(req),
            "expires_at": _fmt(req.expires_at),
        },
    )
    if ok:
        PhotoRequest.objects.filter(pk=req.pk).update(reminder_sent_at=timezone.now())
    return ok
