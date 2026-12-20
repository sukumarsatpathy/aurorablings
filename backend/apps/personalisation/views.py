"""
HTTP endpoints.

Public (no login; the upload token is the whole credential and only reaches its
own order's photos):
    GET    personalise/<token>/
    POST   personalise/<token>/items/<item_id>/design/          {design_id}
    POST   personalise/<token>/items/<item_id>/photos/          multipart {page, slot, image}
    DELETE personalise/<token>/photos/<photo_id>/
    GET    personalise/<token>/photos/<photo_id>/preview/
    POST   personalise/<token>/submit/
    GET    personalise/product/<product_id>/                    what the product page says

Staff: everything under personalise/admin/.
"""

from __future__ import annotations

import mimetypes
import os
import tempfile
import zipfile

from django.db import transaction
from django.db.models import Q
from django.http import FileResponse
from django.utils import timezone
from django.utils.dateparse import parse_datetime
from rest_framework import status
from rest_framework.parsers import FormParser, JSONParser, MultiPartParser
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.accounts.permissions import IsStaffOrAdmin

from . import presenters, services
from .models import (
    BookDesign, BookDesignPage, PhotoRequest, PhotoRequestItem, PhotoTemplate, PhotoUpload,
    ProductPhotoTemplate, RequestStatus, TemplateKind,
)
from .services import PhotoError


def _err(exc, code=None):
    status_code = code or getattr(exc, "status", 400) or 400
    return Response({"ok": False, "detail": str(exc), "message": str(exc)}, status=status_code)


def _stream(field, *, download_name=None):
    if not field or not field.name:
        return Response({"detail": "Not found."}, status=404)
    try:
        fh = field.storage.open(field.name, "rb")
    except Exception:
        return Response({"detail": "Not found."}, status=404)
    content_type = mimetypes.guess_type(field.name)[0] or "application/octet-stream"
    resp = FileResponse(fh, content_type=content_type, as_attachment=bool(download_name), filename=download_name)
    resp["Cache-Control"] = "private, no-store"
    resp["X-Robots-Tag"] = "noindex"
    return resp


# ─────────────────────────────────────────────────────────────
#  Public
# ─────────────────────────────────────────────────────────────

class _PublicView(APIView):
    authentication_classes = []
    permission_classes = []
    throttle_scope = "personalisation_upload"

    def _req(self, token):
        return services.find_by_token(token)


class PublicRequestView(_PublicView):
    def get(self, request, token):
        try:
            req = self._req(token)
        except PhotoError as exc:
            return _err(exc)
        resp = Response(presenters.public_request(req))
        resp["X-Robots-Tag"] = "noindex"
        resp["Cache-Control"] = "no-store"
        return resp


class PublicChooseDesignView(_PublicView):
    def post(self, request, token, item_id):
        try:
            req = self._req(token)
            services.choose_design(req, item_id, request.data.get("design_id"))
        except PhotoError as exc:
            return _err(exc)
        return Response(presenters.public_request(req))


class PublicPhotoUploadView(_PublicView):
    parser_classes = [MultiPartParser, FormParser]

    def post(self, request, token, item_id):
        try:
            req = self._req(token)
            photo = services.add_photo(
                req, item_id, request.data.get("page"), request.data.get("slot"), request.FILES.get("image"),
            )
        except PhotoError as exc:
            return _err(exc)
        req.refresh_from_db()
        return Response({
            "ok": True,
            "photo": {
                "id": str(photo.id), "low_res": photo.low_res, "width": photo.width, "height": photo.height,
                "preview_url": f"/api/v1/personalise/{req.token}/photos/{photo.id}/preview/",
            },
            "status": req.status,
        }, status=status.HTTP_201_CREATED)


class PublicPhotoView(_PublicView):
    def delete(self, request, token, photo_id):
        try:
            req = self._req(token)
            services.remove_photo(req, photo_id)
        except PhotoError as exc:
            return _err(exc)
        return Response({"ok": True})


class PublicPhotoPreviewView(_PublicView):
    throttle_scope = None
    throttle_classes = []

    def get(self, request, token, photo_id):
        try:
            req = self._req(token)
        except PhotoError as exc:
            return _err(exc)
        photo = PhotoUpload.objects.filter(pk=photo_id, item__request=req).first()
        if photo is None:
            return Response({"detail": "Not found."}, status=404)
        return _stream(photo.preview)


class PublicSubmitView(_PublicView):
    def post(self, request, token):
        try:
            req = self._req(token)
            services.submit(req)
        except PhotoError as exc:
            return _err(exc)
        req.refresh_from_db()
        return Response(presenters.public_request(req))


class ProductPhotoSummaryView(APIView):
    authentication_classes = []
    permission_classes = []

    def get(self, request, product_id):
        from apps.catalog.models import Product

        product = Product.objects.filter(pk=product_id).first()
        if product is None:
            return Response({"photo": None})
        resp = Response({"photo": services.product_photo_summary(product)})
        resp["Cache-Control"] = "public, max-age=300"
        return resp


# ─────────────────────────────────────────────────────────────
#  Staff — templates
# ─────────────────────────────────────────────────────────────

class _StaffView(APIView):
    permission_classes = [IsAuthenticated, IsStaffOrAdmin]


def _int(value, default=0, lo=0, hi=10_000):
    try:
        return max(lo, min(hi, int(value)))
    except (TypeError, ValueError):
        return default


def _apply_template(t: PhotoTemplate, data) -> PhotoTemplate:
    if "name" in data:
        t.name = str(data.get("name") or "").strip()[:120]
    if "kind" in data:
        kind = str(data.get("kind") or "fixed")
        if kind not in TemplateKind.values:
            raise PhotoError("Unknown template type.")
        t.kind = kind
    if "photo_count" in data:
        t.photo_count = _int(data.get("photo_count"), 1, 1, 200)
    if "slot_labels" in data:
        labels = data.get("slot_labels") or []
        if not isinstance(labels, list):
            raise PhotoError("slot_labels must be a list.")
        t.slot_labels = [str(x)[:40] for x in labels][:200]
    if "book_size" in data:
        t.book_size = str(data.get("book_size") or "").strip()[:10]
    for key in ("instructions",):
        if key in data:
            setattr(t, key, str(data.get(key) or ""))
    for key, lo, hi in (("min_width", 0, 20000), ("min_height", 0, 20000), ("production_days", 0, 60)):
        if key in data:
            setattr(t, key, _int(data.get(key), getattr(t, key), lo, hi))
    if "is_active" in data:
        t.is_active = bool(data.get("is_active"))
    if not t.name:
        raise PhotoError("Give the template a name.")
    if t.kind == TemplateKind.BOOK and not t.book_size:
        raise PhotoError("Set the book size (e.g. A5 or A4).")
    t.save()
    return t


class TemplateListView(_StaffView):
    def get(self, request):
        return Response([presenters.template_dict(t) for t in PhotoTemplate.objects.all()])

    def post(self, request):
        try:
            t = _apply_template(PhotoTemplate(), request.data)
        except PhotoError as exc:
            return _err(exc)
        return Response(presenters.template_dict(t), status=201)


class TemplateDetailView(_StaffView):
    def _get(self, pk):
        return PhotoTemplate.objects.filter(pk=pk).first()

    def get(self, request, pk):
        t = self._get(pk)
        return Response(presenters.template_dict(t)) if t else Response({"detail": "Not found."}, status=404)

    def patch(self, request, pk):
        t = self._get(pk)
        if t is None:
            return Response({"detail": "Not found."}, status=404)
        try:
            t = _apply_template(t, request.data)
        except PhotoError as exc:
            return _err(exc)
        return Response(presenters.template_dict(t))

    def delete(self, request, pk):
        t = self._get(pk)
        if t is None:
            return Response({"detail": "Not found."}, status=404)
        if t.product_links.exists() or t.designs.exists() or PhotoRequestItem.objects.filter(template=t).exists():
            return _err(PhotoError("This template is in use. Turn it off instead (untick Active)."), 409)
        t.delete()
        return Response(status=204)


# ─────────────────────────────────────────────────────────────
#  Staff — book designs
# ─────────────────────────────────────────────────────────────

def _save_design(d: BookDesign, data) -> BookDesign:
    if "template_id" in data:
        t = PhotoTemplate.objects.filter(pk=data.get("template_id"), kind=TemplateKind.BOOK).first()
        if t is None:
            raise PhotoError("Pick a photo-book template (A5 / A4).")
        d.template = t
    if not d.template_id:
        raise PhotoError("Pick a photo-book template (A5 / A4).")
    if "name" in data:
        d.name = str(data.get("name") or "").strip()[:120]
    if not d.name:
        raise PhotoError("Give the design a name.")
    if "canva_url" in data:
        url = str(data.get("canva_url") or "").strip()
        if url and not url.startswith(("https://", "http://")):
            raise PhotoError("The Canva link should start with https://")
        d.canva_url = url[:500]
    if "sort_order" in data:
        d.sort_order = _int(data.get("sort_order"), 0, -10000, 10000)
    if "is_active" in data:
        d.is_active = bool(data.get("is_active"))

    pages = data.get("pages") if "pages" in data else None
    if pages is not None:
        if not isinstance(pages, list) or not pages:
            raise PhotoError("Add at least one page.")
        inside = [p for p in pages if not p.get("is_cover")]
        if not inside:
            raise PhotoError("Add at least one inside page.")
        for p in pages:
            if _int(p.get("photo_count"), 0, 0, 50) < 1:
                raise PhotoError(f"\"{p.get('title') or 'A page'}\" needs at least 1 photo.")
        d.page_count = len(inside)
    elif not d.page_count:
        raise PhotoError("Add at least one page.")
    d.save()

    if pages is not None:
        keep = []
        for pos, p in enumerate(pages):
            page = None
            if p.get("id"):
                page = BookDesignPage.objects.filter(pk=p["id"], design=d).first()
            page = page or BookDesignPage(design=d)
            page.position = pos
            page.is_cover = bool(p.get("is_cover"))
            page.title = (str(p.get("title") or "").strip() or ("Cover" if page.is_cover else f"Page {pos}"))[:60]
            page.photo_count = _int(p.get("photo_count"), 1, 1, 50)
            page.hint = str(p.get("hint") or "")[:200]
            page.save()
            keep.append(page.id)
        for gone in d.pages.exclude(id__in=keep):
            if gone.preview:
                gone.preview.delete(save=False)
            gone.delete()
    return d


class DesignListView(_StaffView):
    def get(self, request):
        qs = BookDesign.objects.select_related("template").prefetch_related("pages")
        if request.query_params.get("template_id"):
            qs = qs.filter(template_id=request.query_params["template_id"])
        return Response([presenters.design_dict(d) for d in qs])

    @transaction.atomic
    def post(self, request):
        try:
            d = _save_design(BookDesign(), request.data)
        except PhotoError as exc:
            transaction.set_rollback(True)
            return _err(exc)
        return Response(presenters.design_dict(d), status=201)


class DesignDetailView(_StaffView):
    def _get(self, pk):
        return BookDesign.objects.select_related("template").filter(pk=pk).first()

    def get(self, request, pk):
        d = self._get(pk)
        return Response(presenters.design_dict(d)) if d else Response({"detail": "Not found."}, status=404)

    @transaction.atomic
    def patch(self, request, pk):
        d = self._get(pk)
        if d is None:
            return Response({"detail": "Not found."}, status=404)
        try:
            d = _save_design(d, request.data)
        except PhotoError as exc:
            transaction.set_rollback(True)
            return _err(exc)
        return Response(presenters.design_dict(d))

    def delete(self, request, pk):
        d = self._get(pk)
        if d is None:
            return Response({"detail": "Not found."}, status=404)
        if PhotoRequestItem.objects.filter(design=d).exists():
            return _err(PhotoError("Orders have used this design, so it can't be deleted. Hide it instead."), 409)
        for p in d.pages.all():
            if p.preview:
                p.preview.delete(save=False)
        d.delete()
        return Response(status=204)


class DesignPagePreviewView(_StaffView):
    parser_classes = [MultiPartParser, FormParser]

    def post(self, request, pk, page_id):
        page = BookDesignPage.objects.filter(pk=page_id, design_id=pk).first()
        if page is None:
            return Response({"detail": "Not found."}, status=404)
        upload = request.FILES.get("image")
        if upload is None:
            return _err(PhotoError("Choose an image."))
        try:
            from core.image_optimization import compress_image

            filename, content = compress_image(upload, output_dir="", max_width=1200, quality=82, file_stem=f"design-{page.id.hex[:12]}")
        except Exception:
            return _err(PhotoError("That file is not an image we can read."))
        if page.preview:
            page.preview.delete(save=False)
        page.preview.save(filename.lstrip("/"), content, save=True)
        return Response(presenters.design_dict(page.design))

    def delete(self, request, pk, page_id):
        page = BookDesignPage.objects.filter(pk=page_id, design_id=pk).first()
        if page is None:
            return Response({"detail": "Not found."}, status=404)
        if page.preview:
            page.preview.delete(save=True)
        return Response(presenters.design_dict(page.design))


# ─────────────────────────────────────────────────────────────
#  Staff — product link
# ─────────────────────────────────────────────────────────────

class ProductTemplateView(_StaffView):
    def get(self, request, product_id):
        link = ProductPhotoTemplate.objects.filter(product_id=product_id).select_related("template").first()
        return Response({
            "template_id": str(link.template_id) if link else None,
            "template_name": link.template.name if link else "",
            "kind": link.template.kind if link else "",
            "variant_pages": link.variant_pages if link else {},
        })

    def put(self, request, product_id):
        from apps.catalog.models import Product

        if not Product.objects.filter(pk=product_id).exists():
            return Response({"detail": "Product not found."}, status=404)
        template_id = request.data.get("template_id")
        if not template_id:
            ProductPhotoTemplate.objects.filter(product_id=product_id).delete()
            return Response({"template_id": None, "template_name": "", "kind": "", "variant_pages": {}})
        t = PhotoTemplate.objects.filter(pk=template_id).first()
        if t is None:
            return _err(PhotoError("Template not found."), 404)
        pages = request.data.get("variant_pages") or {}
        if not isinstance(pages, dict):
            return _err(PhotoError("variant_pages must be an object."))
        clean = {}
        for k, v in pages.items():
            n = _int(v, 0, 0, 1000)
            if n:
                clean[str(k)] = n
        link, _ = ProductPhotoTemplate.objects.update_or_create(
            product_id=product_id, defaults={"template": t, "variant_pages": clean},
        )
        return Response({
            "template_id": str(t.id), "template_name": t.name, "kind": t.kind, "variant_pages": link.variant_pages,
        })


# ─────────────────────────────────────────────────────────────
#  Staff — requests
# ─────────────────────────────────────────────────────────────

class RequestListView(_StaffView):
    """
    GET ?status=&q=&view=to_print|waiting|done|all&order_ids=a,b&limit=&offset=
    order_ids returns compact rows for order-list badges.
    """

    def get(self, request):
        qs = PhotoRequest.objects.select_related("order").prefetch_related("items")
        params = request.query_params
        order_ids = [x for x in (params.get("order_ids") or "").split(",") if x.strip()]
        if order_ids:
            rows = qs.filter(order_id__in=order_ids[:200])
            return Response({"results": [presenters.admin_request(r, full=False) for r in rows]})

        view = params.get("view") or "active"
        if view == "to_print":
            qs = qs.filter(status__in=[RequestStatus.SUBMITTED, RequestStatus.APPROVED]).order_by("ready_by", "submitted_at")
        elif view == "waiting":
            qs = qs.filter(status__in=[RequestStatus.SENT, RequestStatus.IN_PROGRESS, RequestStatus.CHANGES_REQUESTED])
        elif view == "printed":
            qs = qs.filter(status=RequestStatus.PRINTED).order_by("ready_by")
        elif view == "done":
            qs = qs.filter(status__in=[RequestStatus.DONE, RequestStatus.REVOKED])
        elif view == "active":
            qs = qs.exclude(status__in=[RequestStatus.DONE, RequestStatus.REVOKED])
        if params.get("status"):
            qs = qs.filter(status=params["status"])
        q = (params.get("q") or "").strip()
        if q:
            qs = qs.filter(
                Q(order_number__icontains=q) | Q(customer_name__icontains=q)
                | Q(customer_phone__icontains=q) | Q(customer_email__icontains=q)
            )
        limit = _int(params.get("limit"), 50, 1, 200)
        offset = _int(params.get("offset"), 0, 0, 1_000_000)
        total = qs.count()
        counts = {
            "to_print": PhotoRequest.objects.filter(status__in=[RequestStatus.SUBMITTED, RequestStatus.APPROVED]).count(),
            "waiting": PhotoRequest.objects.filter(status__in=[RequestStatus.SENT, RequestStatus.IN_PROGRESS, RequestStatus.CHANGES_REQUESTED]).count(),
            "printed": PhotoRequest.objects.filter(status=RequestStatus.PRINTED).count(),
        }
        return Response({
            "count": total,
            "counts": counts,
            "results": [presenters.admin_request(r, full=False) for r in qs[offset: offset + limit]],
        })


class OrderRequestView(_StaffView):
    """GET: the order's request (or null + whether it could have one). POST: create it."""

    def get(self, request, order_id):
        from apps.orders.models import Order

        order = Order.objects.filter(pk=order_id).first()
        if order is None:
            return Response({"detail": "Not found."}, status=404)
        req = PhotoRequest.objects.filter(order=order).first()
        return Response({
            "request": presenters.admin_request(req) if req else None,
            "eligible": bool(services.order_photo_lines(order)) if req is None else True,
        })

    def post(self, request, order_id):
        from apps.orders.models import Order

        order = Order.objects.filter(pk=order_id).first()
        if order is None:
            return Response({"detail": "Not found."}, status=404)
        if order.status in ("cancelled", "refunded"):
            return _err(PhotoError("This order is cancelled."))
        req = services.create_request_for_order(
            order, created_by=request.user, send_link=bool(request.data.get("send_email", True)),
        )
        if req is None:
            return _err(PhotoError("No product in this order has a photo template. Set one on the product first."))
        return Response(presenters.admin_request(req), status=201)


def _staff_req(pk) -> PhotoRequest | None:
    return PhotoRequest.objects.select_related("order").filter(pk=pk).first()


class RequestDetailView(_StaffView):
    def get(self, request, pk):
        req = _staff_req(pk)
        return Response(presenters.admin_request(req)) if req else Response({"detail": "Not found."}, status=404)

    def patch(self, request, pk):
        req = _staff_req(pk)
        if req is None:
            return Response({"detail": "Not found."}, status=404)
        if "admin_notes" in request.data:
            req.admin_notes = str(request.data.get("admin_notes") or "")
            req.save(update_fields=["admin_notes", "updated_at"])
        return Response(presenters.admin_request(req))


class RequestActionView(_StaffView):
    ACTIONS = {
        "approve", "request-changes", "printed", "ready-by", "regenerate-link", "extend",
        "reopen", "revoke", "resend-email", "submit", "choose-design",
    }

    def post(self, request, pk, action):
        if action not in self.ACTIONS:
            return Response({"detail": "Unknown action."}, status=404)
        req = _staff_req(pk)
        if req is None:
            return Response({"detail": "Not found."}, status=404)
        user = request.user
        data = request.data
        try:
            if action == "approve":
                services.approve(req, staff=user)
            elif action == "request-changes":
                services.request_changes(req, list(data.get("photo_ids") or []), str(data.get("reason") or ""), staff=user)
            elif action == "printed":
                services.mark_printed(req, staff=user)
            elif action == "ready-by":
                raw = data.get("ready_by")
                if raw in (None, ""):
                    services.set_ready_by(req, None, staff=user)
                else:
                    dt = parse_datetime(str(raw))
                    if dt is None:
                        raise PhotoError("Invalid date/time.")
                    if timezone.is_naive(dt):
                        dt = timezone.make_aware(dt, timezone.get_current_timezone())
                    services.set_ready_by(req, dt, staff=user)
            elif action == "regenerate-link":
                services.regenerate_link(req, staff=user)
            elif action == "extend":
                services.extend(req, _int(data.get("days"), 7, 1, 60), staff=user)
            elif action == "reopen":
                services.reopen(req, staff=user)
            elif action == "revoke":
                services.revoke(req, staff=user, reason=str(data.get("reason") or ""))
            elif action == "resend-email":
                if not req.customer_email:
                    raise PhotoError("This customer has no email address. Send the link on WhatsApp instead.")
                from .tasks import send_photo_link_email_task

                send_photo_link_email_task.delay(str(req.id))
            elif action == "submit":
                services.submit(req, staff=user)
            elif action == "choose-design":
                services.choose_design(req, data.get("item_id"), data.get("design_id"), staff=user)
        except PhotoError as exc:
            return _err(exc)
        req.refresh_from_db()
        return Response(presenters.admin_request(req))


class StaffPhotoUploadView(_StaffView):
    parser_classes = [MultiPartParser, FormParser]

    def post(self, request, pk):
        req = _staff_req(pk)
        if req is None:
            return Response({"detail": "Not found."}, status=404)
        try:
            services.add_photo(
                req, request.data.get("item_id"), request.data.get("page"), request.data.get("slot"),
                request.FILES.get("image"), staff=request.user,
            )
        except PhotoError as exc:
            return _err(exc)
        req.refresh_from_db()
        return Response(presenters.admin_request(req), status=201)


class StaffPhotoView(_StaffView):
    def get(self, request, pk, photo_id, kind):
        photo = PhotoUpload.objects.select_related("item").filter(pk=photo_id, item__request_id=pk).first()
        if photo is None:
            return Response({"detail": "Not found."}, status=404)
        if kind == "preview":
            return _stream(photo.preview)
        return _stream(photo.original, download_name=_zip_name(photo))

    def delete(self, request, pk, photo_id, kind=None):
        req = _staff_req(pk)
        if req is None:
            return Response({"detail": "Not found."}, status=404)
        try:
            services.remove_photo(req, photo_id, staff=request.user)
        except PhotoError as exc:
            return _err(exc)
        return Response(presenters.admin_request(req))


def _slug(text: str) -> str:
    import re

    return re.sub(r"[^A-Za-z0-9]+", "-", text or "").strip("-")[:40] or "item"


def _zip_name(photo: PhotoUpload) -> str:
    item = photo.item
    order_short = (item.request.order_number or str(item.request_id))[:8].upper()
    unit = f"-{item.unit_index}of{item.unit_count}" if item.unit_count > 1 else ""
    pages = item.pages
    page = pages[photo.page_index] if photo.page_index < len(pages) else {}
    if item.kind == TemplateKind.BOOK:
        page_part = "cover" if page.get("is_cover") else f"p{photo.page_index:02d}" if any(p.get("is_cover") for p in pages) else f"p{photo.page_index + 1:02d}"
        box = f"{page_part}_{photo.slot_index + 1}"
    else:
        box = f"{photo.slot_index + 1}"
    ext = os.path.splitext(photo.original.name)[1] or ".jpg"
    return f"{order_short}_{_slug(item.product_name)}{unit}_{box}{ext}"


class RequestZipView(_StaffView):
    """All photos (or one item's) as a ZIP, named so each lands in the right frame."""

    def get(self, request, pk):
        req = _staff_req(pk)
        if req is None:
            return Response({"detail": "Not found."}, status=404)
        photos = PhotoUpload.objects.filter(item__request=req).select_related("item__request")
        item_id = request.query_params.get("item_id")
        if item_id:
            photos = photos.filter(item_id=item_id)
        photos = list(photos.order_by("item__position", "page_index", "slot_index"))
        if not photos:
            return _err(PhotoError("There are no photos to download."), 404)
        spool = tempfile.SpooledTemporaryFile(max_size=50 * 1024 * 1024)
        with zipfile.ZipFile(spool, "w", compression=zipfile.ZIP_STORED) as zf:
            used = set()
            for p in photos:
                name = _zip_name(p)
                if name in used:
                    base, ext = os.path.splitext(name)
                    name = f"{base}-{str(p.id)[:4]}{ext}"
                used.add(name)
                try:
                    with p.original.storage.open(p.original.name, "rb") as fh:
                        zf.writestr(name, fh.read())
                except Exception:
                    continue
        spool.seek(0)
        filename = f"photos-{(req.order_number or str(req.id))[:8].upper()}.zip"
        resp = FileResponse(spool, content_type="application/zip", as_attachment=True, filename=filename)
        resp["Cache-Control"] = "private, no-store"
        return resp
