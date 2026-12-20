"""Plain-dict views of photo requests for the API (public and staff)."""

from __future__ import annotations

from django.utils import timezone

from . import services
from .models import EDITABLE_STATUSES, BookDesign, PhotoRequest, PhotoTemplate, RequestStatus, TemplateKind


def _design_card(d: BookDesign) -> dict:
    pages = list(d.pages.all())
    cover = next((p for p in pages if p.is_cover and p.preview), None) or next((p for p in pages if p.preview), None)
    return {
        "id": str(d.id),
        "name": d.name,
        "page_count": d.page_count,
        "photos_needed": sum(p.photo_count for p in pages),
        "cover_preview": cover.preview.url if cover else "",
        "pages": [
            {"title": p.title, "photo_count": p.photo_count, "preview": p.preview.url if p.preview else "", "is_cover": p.is_cover}
            for p in pages
        ],
    }


def _photo(p, photo_url) -> dict:
    return {
        "id": str(p.id),
        "preview_url": photo_url(p),
        "width": p.width,
        "height": p.height,
        "low_res": p.low_res,
        "rejected": p.rejected,
        "reject_reason": p.reject_reason,
        "by_staff": bool(p.uploaded_by_staff_id),
    }


def _items(req: PhotoRequest, photo_url, *, staff: bool) -> list[dict]:
    out = []
    for item in req.items.select_related("template", "design").prefetch_related("uploads"):
        uploads = {(u.page_index, u.slot_index): u for u in item.uploads.all()}
        snap = item.snapshot or {}
        pages = []
        for pi, page in enumerate(item.pages):
            labels = page.get("labels") or []
            slots = []
            for si in range(int(page.get("photo_count") or 0)):
                u = uploads.get((pi, si))
                slots.append({
                    "index": si,
                    "label": labels[si] if si < len(labels) else "",
                    "photo": _photo(u, photo_url) if u else None,
                })
            pages.append({
                "index": pi,
                "title": page.get("title", ""),
                "hint": page.get("hint", ""),
                "preview": page.get("preview", ""),
                "is_cover": bool(page.get("is_cover")),
                "photo_count": int(page.get("photo_count") or 0),
                "slots": slots,
            })
        row = {
            "id": str(item.id),
            "label": services.item_label(item),
            "product_name": item.product_name,
            "variant_name": item.variant_name,
            "unit_index": item.unit_index,
            "unit_count": item.unit_count,
            "kind": item.kind,
            "book_size": item.book_size,
            "page_count": item.page_count,
            "design": {"id": str(item.design_id), "name": snap.get("design_name", "")} if item.design_id or snap.get("design_name") else None,
            "needs_design": item.kind == TemplateKind.BOOK and not item.pages,
            "designs": [_design_card(d) for d in services.designs_for_item(item)] if item.kind == TemplateKind.BOOK and not item.pages else [],
            "instructions": snap.get("instructions", "") or (item.template.instructions if item.template else ""),
            "min_width": snap.get("min_width", 0),
            "min_height": snap.get("min_height", 0),
            "pages": pages,
            "progress": services.item_progress(item),
        }
        if staff:
            row["canva_url"] = snap.get("canva_url", "")
            row["order_item_id"] = str(item.order_item_id) if item.order_item_id else None
        out.append(row)
    return out


def public_request(req: PhotoRequest) -> dict:
    token = req.token

    def photo_url(p):
        return f"/api/v1/personalise/{token}/photos/{p.id}/preview/"

    expired = services.is_expired(req)
    return {
        "order_number": req.order_number,
        "order_short": (req.order_number or "")[:8].upper(),
        "customer_first_name": (req.customer_name or "").split(" ")[0],
        "status": req.status,
        "editable": req.status in EDITABLE_STATUSES and not expired,
        "expired": expired,
        "expires_at": req.expires_at,
        "submitted_at": req.submitted_at,
        "ready_by": req.ready_by,
        "ready_label": services.ready_label(req.order),
        "changes_requested": req.status == RequestStatus.CHANGES_REQUESTED,
        "items": _items(req, photo_url, staff=False),
        "missing": services.missing_summary(req),
    }


def admin_request(req: PhotoRequest, *, full: bool = True) -> dict:
    rid = req.id

    def photo_url(p):
        return f"/api/v1/personalise/admin/requests/{rid}/photos/{p.id}/preview/"

    order = req.order
    total_needed = 0
    total_uploaded = 0
    for item in req.items.all():
        prog = services.item_progress(item)
        total_needed += prog["needed"]
        total_uploaded += prog["uploaded"]
    data = {
        "id": str(req.id),
        "order_id": str(req.order_id) if req.order_id else None,
        "order_number": req.order_number,
        "order_status": getattr(order, "status", ""),
        "fulfilment_type": getattr(order, "fulfilment_type", ""),
        "channel": getattr(order, "channel", ""),
        "customer_name": req.customer_name,
        "customer_phone": req.customer_phone,
        "customer_email": req.customer_email,
        "status": req.status,
        "status_label": RequestStatus(req.status).label,
        "upload_url": services.upload_url(req),
        "expires_at": req.expires_at,
        "expired": services.is_expired(req),
        "first_opened_at": req.first_opened_at,
        "submitted_at": req.submitted_at,
        "approved_at": req.approved_at,
        "printed_at": req.printed_at,
        "ready_by": req.ready_by,
        "ready_by_manual": req.ready_by_manual,
        "ready_label": services.ready_label(order),
        "link_emailed_at": req.link_emailed_at,
        "photos_deleted_at": req.photos_deleted_at,
        "created_at": req.created_at,
        "photos_needed": total_needed,
        "photos_uploaded": total_uploaded,
        "item_count": req.items.count(),
    }
    if full:
        data["items"] = _items(req, photo_url, staff=True)
        data["missing"] = services.missing_summary(req)
        data["admin_notes"] = req.admin_notes
        data["events"] = [
            {
                "kind": e.kind, "message": e.message, "created_at": e.created_at,
                "actor": (e.actor.get_full_name() or e.actor.email) if e.actor_id and e.actor else "",
            }
            for e in req.events.select_related("actor")[:50]
        ]
    return data


def template_dict(t: PhotoTemplate) -> dict:
    return {
        "id": str(t.id),
        "name": t.name,
        "kind": t.kind,
        "photo_count": t.photo_count,
        "slot_labels": t.slot_labels or [],
        "book_size": t.book_size,
        "instructions": t.instructions,
        "min_width": t.min_width,
        "min_height": t.min_height,
        "production_days": t.production_days,
        "is_active": t.is_active,
        "product_count": t.product_links.count(),
        "design_count": t.designs.count(),
        "updated_at": t.updated_at,
    }


def design_dict(d: BookDesign) -> dict:
    from .models import PhotoRequestItem

    return {
        "id": str(d.id),
        "template_id": str(d.template_id),
        "template_name": d.template.name,
        "book_size": d.template.book_size,
        "name": d.name,
        "page_count": d.page_count,
        "canva_url": d.canva_url,
        "sort_order": d.sort_order,
        "is_active": d.is_active,
        "used_by_orders": PhotoRequestItem.objects.filter(design=d).count(),
        "photos_needed": sum(p.photo_count for p in d.pages.all()),
        "pages": [
            {
                "id": str(p.id), "position": p.position, "title": p.title, "is_cover": p.is_cover,
                "photo_count": p.photo_count, "hint": p.hint, "preview": p.preview.url if p.preview else "",
            }
            for p in d.pages.all()
        ],
        "updated_at": d.updated_at,
    }
