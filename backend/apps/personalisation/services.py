"""
personalisation.services
~~~~~~~~~~~~~~~~~~~~~~~~

Everything that changes photo requests goes through here.

Flow: order paid → create_request_for_order (one link, a section per unit of
each photo product) → customer uploads into boxes → submit → ready_by set,
invoice rebuilt → staff approve / request changes → printed → order delivered
or collected → photos deleted.
"""

from __future__ import annotations

import re
import secrets
from datetime import datetime, time, timedelta

import structlog
from django.db import transaction
from django.utils import timezone

from .images import ImageRejected, is_low_res, process_upload
from .models import (
    EDITABLE_STATUSES,
    BookDesign,
    PhotoRequest,
    PhotoRequestEvent,
    PhotoRequestItem,
    PhotoTemplate,
    PhotoUpload,
    ProductPhotoTemplate,
    RequestStatus,
    TemplateKind,
)

logger = structlog.get_logger(__name__)


class PhotoError(Exception):
    """A user-facing refusal (bad token, wrong box, incomplete submit...)."""

    def __init__(self, message: str, status: int = 400):
        super().__init__(message)
        self.status = status


# ─────────────────────────────────────────────────────────────
#  Settings
# ─────────────────────────────────────────────────────────────

SETTING_LINK_DAYS = "personalisation_link_days"
SETTING_CUTOFF = "personalisation_ready_cutoff"
SETTING_MORNING = "personalisation_ready_morning"
SETTING_EVENING = "personalisation_ready_evening"
SETTING_REMINDER_HOURS = "personalisation_reminder_hours"


def _setting(key, default):
    try:
        from apps.features.services import get_setting

        value = get_setting(key, default=default)
        return default if value in (None, "") else value
    except Exception:
        return default


def _parse_hhmm(value, default: time) -> time:
    try:
        hh, mm = str(value).strip().split(":")[:2]
        return time(int(hh), int(mm))
    except Exception:
        return default


def link_days() -> int:
    try:
        return max(1, int(_setting(SETTING_LINK_DAYS, 7)))
    except (TypeError, ValueError):
        return 7


def frontend_base_url() -> str:
    url = str(_setting("site.frontend_url", "https://aurorablings.com") or "https://aurorablings.com")
    return url.rstrip("/")


def upload_url(req: PhotoRequest) -> str:
    return f"{frontend_base_url()}/p/{req.token}"


# ─────────────────────────────────────────────────────────────
#  Which products need photos
# ─────────────────────────────────────────────────────────────

def link_for_product(product_id) -> ProductPhotoTemplate | None:
    return (
        ProductPhotoTemplate.objects.select_related("template")
        .filter(product_id=product_id, template__is_active=True)
        .first()
    )


def page_count_for_variant(link: ProductPhotoTemplate, variant) -> int:
    pages = (link.variant_pages or {}).get(str(getattr(variant, "id", "")))
    if pages:
        try:
            return int(pages)
        except (TypeError, ValueError):
            pass
    names = []
    try:
        names.extend(av.value for av in variant.attribute_values.all())
    except Exception:
        pass
    names.append(getattr(variant, "name", "") or "")
    for name in names:
        m = re.search(r"(\d+)", str(name or ""))
        if m:
            return int(m.group(1))
    return 0


def items_need_photos(items: list[dict]) -> bool:
    """POS lines ({variant_id, quantity} or quick items): any photo product?"""
    from apps.catalog.models import ProductVariant

    import uuid as _uuid

    variant_ids = []
    for i in items:
        try:
            variant_ids.append(_uuid.UUID(str(i.get("variant_id"))))
        except (TypeError, ValueError, AttributeError):
            continue  # quick items / malformed ids: pricing rejects those itself
    if not variant_ids:
        return False
    product_ids = ProductVariant.objects.filter(id__in=variant_ids).values_list("product_id", flat=True)
    return ProductPhotoTemplate.objects.filter(product_id__in=list(product_ids), template__is_active=True).exists()


def order_photo_lines(order) -> list[tuple]:
    """[(order_item, link, page_count)] for every photo product line in the order."""
    out = []
    for oi in order.items.select_related("variant__product").prefetch_related("variant__attribute_values"):
        variant = getattr(oi, "variant", None)
        if variant is None:
            continue
        link = link_for_product(variant.product_id)
        if link is None:
            continue
        pages = page_count_for_variant(link, variant) if link.template.kind == TemplateKind.BOOK else 0
        out.append((oi, link, pages))
    return out


def product_photo_summary(product) -> dict | None:
    """For the product page: what will be asked after purchase."""
    link = link_for_product(product.id)
    if link is None:
        return None
    t = link.template
    if t.kind == TemplateKind.FIXED:
        return {"kind": "fixed", "photo_count": t.photo_count, "template": t.name}
    variants = {}
    for v in product.variants.all().prefetch_related("attribute_values"):
        variants[str(v.id)] = page_count_for_variant(link, v)
    return {"kind": "book", "book_size": t.book_size, "template": t.name, "variant_pages": variants}


# ─────────────────────────────────────────────────────────────
#  Snapshots
# ─────────────────────────────────────────────────────────────

def _fixed_snapshot(t: PhotoTemplate) -> dict:
    labels = [str(x) for x in (t.slot_labels or [])][: t.photo_count]
    return {
        "design_name": "",
        "canva_url": "",
        "instructions": t.instructions,
        "min_width": t.min_width,
        "min_height": t.min_height,
        "production_days": t.production_days,
        "pages": [{
            "title": "Photos",
            "photo_count": int(t.photo_count),
            "hint": "",
            "labels": labels,
            "preview": "",
            "is_cover": False,
        }],
    }


def _design_snapshot(t: PhotoTemplate, design: BookDesign) -> dict:
    pages = []
    for p in design.pages.all():
        pages.append({
            "title": p.title,
            "photo_count": int(p.photo_count),
            "hint": p.hint,
            "labels": [],
            "preview": p.preview.url if p.preview else "",
            "is_cover": p.is_cover,
        })
    return {
        "design_name": design.name,
        "canva_url": design.canva_url,
        "instructions": t.instructions,
        "min_width": t.min_width,
        "min_height": t.min_height,
        "production_days": t.production_days,
        "pages": pages,
    }


def designs_for_item(item: PhotoRequestItem):
    if item.kind != TemplateKind.BOOK or item.template_id is None:
        return BookDesign.objects.none()
    return BookDesign.objects.filter(
        template_id=item.template_id, page_count=item.page_count, is_active=True,
    ).prefetch_related("pages")


# ─────────────────────────────────────────────────────────────
#  Creating a request
# ─────────────────────────────────────────────────────────────

def _event(req, kind, message="", actor=None):
    PhotoRequestEvent.objects.create(request=req, kind=kind, message=message[:500], actor=actor)


def _customer_of(order) -> tuple[str, str, str]:
    ship = order.shipping_address or {}
    name = (getattr(order, "contact_name", "") or ship.get("full_name", "") or "").strip()
    phone = (getattr(order, "contact_phone", "") or ship.get("phone", "") or "").strip()
    email = ""
    if order.user_id and order.user:
        email = order.user.email or ""
        name = name or order.user.get_full_name()
    email = email or (order.guest_email or "")
    return name, phone, email


@transaction.atomic
def create_request_for_order(order, *, created_by=None, send_link: bool = True) -> PhotoRequest | None:
    """
    Idempotent. Returns the existing request if there is one, None if the order
    has no photo products.
    """
    from apps.orders.models import Order

    order = Order.objects.select_for_update().get(pk=order.pk)
    existing = PhotoRequest.objects.filter(order=order).first()
    if existing:
        return existing

    lines = order_photo_lines(order)
    if not lines:
        return None

    name, phone, email = _customer_of(order)
    req = PhotoRequest.objects.create(
        token=secrets.token_urlsafe(32),
        order=order,
        order_number=order.order_number,
        customer_name=name[:150],
        customer_phone=phone[:20],
        customer_email=email,
        expires_at=timezone.now() + timedelta(days=link_days()),
        created_by=created_by,
    )
    position = 0
    for oi, link, pages in lines:
        t = link.template
        qty = max(1, int(oi.quantity or 1))
        for unit in range(1, qty + 1):
            item = PhotoRequestItem(
                request=req,
                order_item=oi,
                position=position,
                unit_index=unit,
                unit_count=qty,
                product_name=oi.product_name,
                variant_name=oi.variant_name or "",
                template=t,
                kind=t.kind,
                book_size=t.book_size,
                page_count=pages,
            )
            if t.kind == TemplateKind.FIXED:
                item.snapshot = _fixed_snapshot(t)
            item.save()
            if t.kind == TemplateKind.BOOK:
                designs = list(designs_for_item(item))
                if len(designs) == 1:
                    # Only one design fits: nothing to choose.
                    item.design = designs[0]
                    item.snapshot = _design_snapshot(t, designs[0])
                    item.save(update_fields=["design", "snapshot"])
            position += 1
    _event(req, "created", f"{position} photo item(s)", created_by)
    logger.info("photo_request_created", order_id=str(order.id), request_id=str(req.id), sections=position)

    if send_link:
        transaction.on_commit(lambda: _send_link_email(req.id))
        # The invoice now carries the "ready N days after photos" line.
        transaction.on_commit(lambda: _regenerate_invoice(order.id))
    return req


def _send_link_email(request_id):
    try:
        from .tasks import send_photo_link_email_task

        send_photo_link_email_task.delay(str(request_id))
    except Exception:
        logger.warning("photo_link_email_queue_failed", request_id=str(request_id), exc_info=True)


def _regenerate_invoice(order_id):
    try:
        from .tasks import regenerate_invoice_task

        regenerate_invoice_task.delay(str(order_id))
    except Exception:
        logger.warning("photo_invoice_regen_queue_failed", order_id=str(order_id), exc_info=True)


# ─────────────────────────────────────────────────────────────
#  Token access
# ─────────────────────────────────────────────────────────────

def find_by_token(token: str) -> PhotoRequest:
    req = PhotoRequest.objects.filter(token=token or "").select_related("order").first()
    if req is None:
        raise PhotoError("This link is not valid. Please use the link from your email or WhatsApp.", 404)
    if req.status == RequestStatus.REVOKED:
        raise PhotoError("This link has been cancelled. Please contact us on WhatsApp for a new one.", 410)
    if req.photos_deleted_at:
        raise PhotoError("This order is complete and its photos have been deleted.", 410)
    if req.first_opened_at is None:
        PhotoRequest.objects.filter(pk=req.pk, first_opened_at__isnull=True).update(first_opened_at=timezone.now())
    return req


def is_expired(req: PhotoRequest) -> bool:
    return req.expires_at <= timezone.now()


def _require_editable(req: PhotoRequest, *, staff=None):
    if staff is not None:
        if req.status in (RequestStatus.REVOKED, RequestStatus.DONE) or req.photos_deleted_at:
            raise PhotoError("This photo request is closed.")
        return
    if req.status not in EDITABLE_STATUSES:
        raise PhotoError("Your photos have been submitted. Contact us on WhatsApp if something needs changing.", 409)
    if is_expired(req):
        raise PhotoError("This link has expired. Please contact us on WhatsApp for a new one.", 410)


def _item_of(req: PhotoRequest, item_id) -> PhotoRequestItem:
    item = req.items.filter(pk=item_id).first()
    if item is None:
        raise PhotoError("That item is not part of this order.", 404)
    return item


# ─────────────────────────────────────────────────────────────
#  Customer (or staff on their behalf) actions
# ─────────────────────────────────────────────────────────────

@transaction.atomic
def choose_design(req: PhotoRequest, item_id, design_id, *, staff=None) -> PhotoRequestItem:
    _require_editable(req, staff=staff)
    item = _item_of(req, item_id)
    if item.kind != TemplateKind.BOOK:
        raise PhotoError("This item doesn't use a book design.")
    design = designs_for_item(item).filter(pk=design_id).first()
    if design is None:
        raise PhotoError("That design isn't available for this book.")
    if item.design_id == design.id:
        return item
    if item.uploads.exists():
        raise PhotoError("Remove the photos already added to this book before changing its design.")
    item.design = design
    item.snapshot = _design_snapshot(item.template, design)
    item.save(update_fields=["design", "snapshot"])
    _event(req, "design_chosen", f"{item.product_name}: {design.name}", staff)
    return item


@transaction.atomic
def add_photo(req: PhotoRequest, item_id, page_index: int, slot_index: int, upload, *, staff=None) -> PhotoUpload:
    PhotoRequest.objects.select_for_update().filter(pk=req.pk).first()
    req.refresh_from_db()
    _require_editable(req, staff=staff)
    item = _item_of(req, item_id)
    pages = item.pages
    if not pages:
        raise PhotoError("Choose a design for this book first.")
    try:
        page_index, slot_index = int(page_index), int(slot_index)
    except (TypeError, ValueError):
        raise PhotoError("Unknown photo box.")
    if not (0 <= page_index < len(pages)) or not (0 <= slot_index < int(pages[page_index]["photo_count"])):
        raise PhotoError("Unknown photo box.")

    existing = item.uploads.filter(page_index=page_index, slot_index=slot_index).first()
    if (
        staff is None and req.status == RequestStatus.CHANGES_REQUESTED
        and existing is not None and not existing.rejected
    ):
        raise PhotoError("This photo has already been approved; only the highlighted photos can be changed.", 409)

    try:
        processed = process_upload(upload)
    except ImageRejected as exc:
        raise PhotoError(str(exc))

    if existing is not None:
        _delete_files(existing)
        existing.delete()

    snap = item.snapshot or {}
    stem = f"{item.id.hex[:8]}-p{page_index + 1:02d}-{slot_index + 1}-{secrets.token_hex(3)}"
    photo = PhotoUpload(
        item=item,
        page_index=page_index,
        slot_index=slot_index,
        width=processed.width,
        height=processed.height,
        bytes=processed.original.size,
        low_res=is_low_res(processed.width, processed.height, snap.get("min_width", 0), snap.get("min_height", 0)),
        uploaded_by_staff=staff,
    )
    photo.original.save(f"{stem}.{processed.original_ext}", processed.original, save=False)
    photo.preview.save(f"{stem}-preview.webp", processed.preview, save=False)
    photo.save()

    if req.status == RequestStatus.SENT:
        req.status = RequestStatus.IN_PROGRESS
        req.save(update_fields=["status", "updated_at"])
    return photo


@transaction.atomic
def remove_photo(req: PhotoRequest, photo_id, *, staff=None) -> None:
    _require_editable(req, staff=staff)
    photo = PhotoUpload.objects.filter(pk=photo_id, item__request=req).first()
    if photo is None:
        raise PhotoError("Photo not found.", 404)
    if staff is None and req.status == RequestStatus.CHANGES_REQUESTED and not photo.rejected:
        raise PhotoError("This photo has already been approved.", 409)
    _delete_files(photo)
    photo.delete()


def item_progress(item: PhotoRequestItem) -> dict:
    needed = item.photos_needed
    good = item.uploads.filter(rejected=False).count()
    return {"needed": needed, "uploaded": good, "complete": bool(item.pages) and good >= needed}


def missing_summary(req: PhotoRequest) -> list[str]:
    out = []
    for item in req.items.all():
        label = item_label(item)
        if not item.pages:
            out.append(f"{label}: choose a design")
            continue
        p = item_progress(item)
        if not p["complete"]:
            short = p["needed"] - p["uploaded"]
            out.append(f"{label}: {short} more photo{'s' if short != 1 else ''}")
    return out


def item_label(item: PhotoRequestItem) -> str:
    label = item.product_name
    if item.variant_name and item.variant_name not in label:
        label = f"{label} ({item.variant_name})"
    if item.unit_count > 1:
        label = f"{label} {item.unit_index} of {item.unit_count}"
    return label


def compute_ready_by(submitted_at: datetime, production_days: int) -> datetime:
    """
    Photos in before the cutoff → ready on the morning slot N days later;
    after the cutoff → the evening slot N days later. Times from settings (IST).
    """
    tz = timezone.get_current_timezone()
    local = timezone.localtime(submitted_at, tz)
    cutoff = _parse_hhmm(_setting(SETTING_CUTOFF, "12:00"), time(12, 0))
    morning = _parse_hhmm(_setting(SETTING_MORNING, "11:00"), time(11, 0))
    evening = _parse_hhmm(_setting(SETTING_EVENING, "17:00"), time(17, 0))
    day = local.date() + timedelta(days=max(0, int(production_days or 0)))
    slot = morning if local.time() < cutoff else evening
    return timezone.make_aware(datetime.combine(day, slot), tz)


def production_days_for(req: PhotoRequest) -> int:
    days = [int((i.snapshot or {}).get("production_days") or (i.template.production_days if i.template else 1)) for i in req.items.select_related("template")]
    return max(days or [1])


@transaction.atomic
def submit(req: PhotoRequest, *, staff=None) -> PhotoRequest:
    PhotoRequest.objects.select_for_update().filter(pk=req.pk).first()
    req.refresh_from_db()
    _require_editable(req, staff=staff)
    missing = missing_summary(req)
    if missing:
        raise PhotoError("Some photos are still missing: " + "; ".join(missing))
    now = timezone.now()
    resubmission = req.status == RequestStatus.CHANGES_REQUESTED
    req.status = RequestStatus.SUBMITTED
    req.submitted_at = now
    fields = ["status", "submitted_at", "updated_at"]
    if not req.ready_by_manual:
        req.ready_by = compute_ready_by(now, production_days_for(req))
        fields.append("ready_by")
    req.save(update_fields=fields)
    _event(req, "resubmitted" if resubmission else "submitted", "", staff)
    order_id = req.order_id
    transaction.on_commit(lambda: _after_submit(req.id, order_id))
    return req


def _after_submit(request_id, order_id):
    try:
        from .tasks import send_photos_received_emails_task

        send_photos_received_emails_task.delay(str(request_id))
    except Exception:
        logger.warning("photo_received_email_queue_failed", exc_info=True)
    if order_id:
        _regenerate_invoice(order_id)


# ─────────────────────────────────────────────────────────────
#  Staff actions
# ─────────────────────────────────────────────────────────────

@transaction.atomic
def approve(req: PhotoRequest, *, staff) -> PhotoRequest:
    if req.status != RequestStatus.SUBMITTED:
        raise PhotoError("Only submitted photos can be approved.")
    req.status = RequestStatus.APPROVED
    req.approved_at = timezone.now()
    req.approved_by = staff
    req.save(update_fields=["status", "approved_at", "approved_by", "updated_at"])
    _event(req, "approved", "", staff)
    return req


@transaction.atomic
def request_changes(req: PhotoRequest, photo_ids: list, reason: str, *, staff) -> PhotoRequest:
    if req.status not in (RequestStatus.SUBMITTED, RequestStatus.APPROVED):
        raise PhotoError("Changes can only be requested after the photos are submitted.")
    reason = (reason or "").strip()[:255]
    if not reason:
        raise PhotoError("Say what needs changing — the customer sees this.")
    photos = list(PhotoUpload.objects.filter(item__request=req, pk__in=photo_ids or []))
    if not photos:
        raise PhotoError("Select the photos that need replacing.")
    for p in photos:
        p.rejected = True
        p.reject_reason = reason
        p.save(update_fields=["rejected", "reject_reason"])
    req.status = RequestStatus.CHANGES_REQUESTED
    fields = ["status", "updated_at"]
    min_expiry = timezone.now() + timedelta(days=link_days())
    if req.expires_at < min_expiry:
        req.expires_at = min_expiry
        fields.append("expires_at")
    req.save(update_fields=fields)
    _event(req, "changes_requested", f"{len(photos)} photo(s): {reason}", staff)
    rid = req.id
    transaction.on_commit(lambda: _queue_changes_email(rid))
    return req


def _queue_changes_email(request_id):
    try:
        from .tasks import send_changes_requested_email_task

        send_changes_requested_email_task.delay(str(request_id))
    except Exception:
        logger.warning("photo_changes_email_queue_failed", exc_info=True)


@transaction.atomic
def mark_printed(req: PhotoRequest, *, staff) -> PhotoRequest:
    if req.status not in (RequestStatus.SUBMITTED, RequestStatus.APPROVED):
        raise PhotoError("Photos must be submitted before they are printed.")
    if req.status == RequestStatus.SUBMITTED:
        req.approved_at = timezone.now()
        req.approved_by = staff
    req.status = RequestStatus.PRINTED
    req.printed_at = timezone.now()
    req.save(update_fields=["status", "printed_at", "approved_at", "approved_by", "updated_at"])
    _event(req, "printed", "", staff)
    return req


@transaction.atomic
def set_ready_by(req: PhotoRequest, ready_by, *, staff) -> PhotoRequest:
    if ready_by is None:
        req.ready_by_manual = False
        req.ready_by = compute_ready_by(req.submitted_at, production_days_for(req)) if req.submitted_at else None
    else:
        req.ready_by_manual = True
        req.ready_by = ready_by
    req.save(update_fields=["ready_by", "ready_by_manual", "updated_at"])
    _event(req, "ready_by_changed", timezone.localtime(req.ready_by).strftime("%d %b %Y %I:%M %p") if req.ready_by else "reset", staff)
    if req.order_id:
        oid = req.order_id
        transaction.on_commit(lambda: _regenerate_invoice(oid))
    return req


@transaction.atomic
def regenerate_link(req: PhotoRequest, *, staff) -> PhotoRequest:
    if req.photos_deleted_at:
        raise PhotoError("This order is complete; its photos were deleted.")
    req.token = secrets.token_urlsafe(32)
    req.expires_at = timezone.now() + timedelta(days=link_days())
    if req.status == RequestStatus.REVOKED:
        req.status = RequestStatus.IN_PROGRESS if PhotoUpload.objects.filter(item__request=req).exists() else RequestStatus.SENT
        req.revoked_at = None
    req.save(update_fields=["token", "expires_at", "status", "revoked_at", "updated_at"])
    _event(req, "link_regenerated", "old link no longer works", staff)
    return req


@transaction.atomic
def extend(req: PhotoRequest, days: int, *, staff) -> PhotoRequest:
    days = max(1, min(60, int(days or 7)))
    base = max(req.expires_at, timezone.now())
    req.expires_at = base + timedelta(days=days)
    req.save(update_fields=["expires_at", "updated_at"])
    _event(req, "extended", f"+{days} days", staff)
    return req


@transaction.atomic
def reopen(req: PhotoRequest, *, staff) -> PhotoRequest:
    """Let the customer edit again (e.g. they asked to swap a photo before printing)."""
    if req.status not in (RequestStatus.SUBMITTED, RequestStatus.APPROVED):
        raise PhotoError("Only submitted photos can be reopened.")
    req.status = RequestStatus.IN_PROGRESS
    fields = ["status", "updated_at"]
    min_expiry = timezone.now() + timedelta(days=2)
    if req.expires_at < min_expiry:
        req.expires_at = min_expiry
        fields.append("expires_at")
    req.save(update_fields=fields)
    _event(req, "reopened", "", staff)
    return req


@transaction.atomic
def revoke(req: PhotoRequest, *, staff=None, reason: str = "") -> PhotoRequest:
    req.status = RequestStatus.REVOKED
    req.revoked_at = timezone.now()
    req.save(update_fields=["status", "revoked_at", "updated_at"])
    _event(req, "revoked", reason, staff)
    return req


# ─────────────────────────────────────────────────────────────
#  Deletion — as soon as the order is delivered / collected
# ─────────────────────────────────────────────────────────────

def _delete_files(photo: PhotoUpload) -> None:
    for f in (photo.original, photo.preview):
        try:
            if f and f.name:
                f.storage.delete(f.name)
        except Exception:
            logger.warning("photo_file_delete_failed", photo_id=str(photo.id), exc_info=True)


@transaction.atomic
def delete_photos(req: PhotoRequest, *, reason: str, final_status: str = RequestStatus.DONE, staff=None) -> int:
    if req.photos_deleted_at:
        return 0
    photos = list(PhotoUpload.objects.filter(item__request=req))
    for p in photos:
        _delete_files(p)
    PhotoUpload.objects.filter(item__request=req).delete()
    req.photos_deleted_at = timezone.now()
    req.status = final_status
    req.save(update_fields=["photos_deleted_at", "status", "updated_at"])
    _event(req, "photos_deleted", f"{len(photos)} photo(s) — {reason}", staff)
    logger.info("photo_request_photos_deleted", request_id=str(req.id), count=len(photos), reason=reason)
    # Remove the now-empty folder.
    try:
        import os
        from .storage import private_storage

        folder = private_storage.path(f"personalisation/{req.id}")
        if os.path.isdir(folder) and not os.listdir(folder):
            os.rmdir(folder)
    except Exception:
        pass
    return len(photos)


# ─────────────────────────────────────────────────────────────
#  Read models
# ─────────────────────────────────────────────────────────────

def mask_phone(phone: str) -> str:
    digits = "".join(c for c in (phone or "") if c.isdigit())
    if len(digits) < 6:
        return ""
    return f"{digits[:2]}{'X' * (len(digits) - 5)}{digits[-3:]}"


def ready_label(order) -> str:
    kind = getattr(order, "fulfilment_type", "") if order else ""
    return "Ready for pickup by" if kind == "pickup" else ("Dispatch by" if kind == "ship" else "Ready by")


def invoice_photo_info(order) -> dict | None:
    req = PhotoRequest.objects.filter(order=order).first()
    if req is None:
        return None
    lines = []
    for item in req.items.all():
        need = item.photos_needed
        extra = f" — {item.snapshot.get('design_name')}" if (item.snapshot or {}).get("design_name") else ""
        lines.append(f"{item_label(item)}{extra}: {need or '—'} photo{'s' if need != 1 else ''}")
    hint = ""
    target = req.customer_email or mask_phone(req.customer_phone)
    if target:
        hint = f"Photo upload link sent to {target}."
    return {
        "lines": lines,
        "ready_by": timezone.localtime(req.ready_by) if req.ready_by else None,
        "ready_label": ready_label(order),
        "production_days": production_days_for(req),
        "link_hint": hint,
    }


def receipt_photo_info(order) -> dict | None:
    """For the 80 mm receipt: QR to the upload page + ready line."""
    req = PhotoRequest.objects.filter(order=order).first()
    if req is None or req.photos_deleted_at or req.status == RequestStatus.REVOKED:
        return None
    url = upload_url(req)
    try:
        from apps.pos.collection_service import qr_data_uri

        qr = qr_data_uri(url)
    except Exception:
        qr = ""
    return {
        "url": url,
        "qr": qr,
        "photos_needed": sum(i.photos_needed for i in req.items.all()),
        "submitted": req.submitted_at is not None,
        "ready_by": req.ready_by,
        "ready_label": ready_label(order),
        "production_days": production_days_for(req),
        "expires_at": req.expires_at,
    }
