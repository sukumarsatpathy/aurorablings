"""
Photo personalisation, end to end.

What must hold:
  * paying for an order with photo products creates ONE private link with a
    section per unit; orders without them get nothing; it happens once;
  * a book's photo count comes from its page-count variant + the chosen design;
  * the token reaches only its own order's photos; staff endpoints need login;
  * uploads are checked, EXIF (incl. GPS) dropped, low-res flagged;
  * submit only when every box is filled; ready time follows the cutoff rule;
  * staff can request changes to specific photos; only those can be replaced;
  * delivered / collected → every photo file deleted; cancelled → link dead too;
  * designs used by orders can be hidden but not deleted, and editing a design
    never changes an order that already chose it.
"""

import os
import shutil
import tempfile
from datetime import datetime
from unittest.mock import patch

from django.test import TestCase, override_settings
from django.utils import timezone
from PIL import Image
from rest_framework.test import APIClient

from apps.accounts.models import User, UserRole
from apps.orders import services as order_services
from apps.orders.models import OrderStatus
from apps.personalisation import services
from apps.personalisation.models import (
    BookDesign, PhotoRequest, PhotoUpload, RequestStatus,
)
from apps.personalisation.services import PhotoError

from .helpers import book_template, design, jpeg, keychain_template, link, order_with, product

TMP = tempfile.mkdtemp(prefix="ab-private-")


def pay(order):
    order.status = OrderStatus.PAID
    order.payment_status = "paid"
    order.save()
    order.refresh_from_db()
    return PhotoRequest.objects.filter(order=order).first()


@override_settings(PRIVATE_MEDIA_ROOT=TMP, CELERY_TASK_ALWAYS_EAGER=True)
class PhotoFlowTests(TestCase):
    @classmethod
    def tearDownClass(cls):
        super().tearDownClass()
        shutil.rmtree(TMP, ignore_errors=True)

    def setUp(self):
        p = patch("apps.personalisation.tasks.send_branded_email_task", return_value=True)
        self.sent = p.start()
        self.addCleanup(p.stop)
        r = patch("apps.personalisation.tasks.regenerate_invoice_task.delay")
        r.start()
        self.addCleanup(r.stop)
        self.kc_product, (self.kc,) = product("Photo Keychain")
        link(self.kc_product, keychain_template(6))
        self.book_product, (self.b4, self.b8) = product("A5 Photo Book", variants=("4 Pages", "8 Pages"))
        self.a5 = book_template("A5")
        link(self.book_product, self.a5)
        self.plain_product, (self.plain,) = product("Jhumka")
        self.staff = User.objects.create_user(email="s@ab.com", password="x", role=UserRole.STAFF)

    # ── creation ──────────────────────────────────────────────
    def test_paid_order_gets_one_link_with_a_section_per_unit(self):
        o = order_with([(self.kc, 1), (self.b8, 2), (self.plain, 1)])
        self.assertFalse(PhotoRequest.objects.filter(order=o).exists())  # not before payment
        with self.captureOnCommitCallbacks(execute=True):
            req = pay(o)
        req = PhotoRequest.objects.get(order=o)
        self.assertEqual(req.items.count(), 3)  # keychain + 2 books
        labels = [services.item_label(i) for i in req.items.all()]
        self.assertIn("A5 Photo Book (8 Pages) 2 of 2", labels)
        self.assertEqual(req.items.first().photos_needed, 6)
        book = req.items.filter(kind="book").first()
        self.assertEqual(book.page_count, 8)
        self.assertEqual(book.photos_needed, 0)  # no design yet
        # Paying again / later saves don't create a second link.
        with self.captureOnCommitCallbacks(execute=True):
            o.status = OrderStatus.PROCESSING
            o.save()
        self.assertEqual(PhotoRequest.objects.filter(order=o).count(), 1)
        # The link email went out once.
        templates = [c.kwargs.get("template_name") for c in self.sent.call_args_list]
        self.assertEqual(templates.count("emails/photo_upload_link.html"), 1)

    def test_order_without_photo_products_gets_nothing(self):
        o = order_with([(self.plain, 2)])
        with self.captureOnCommitCallbacks(execute=True):
            pay(o)
        self.assertFalse(PhotoRequest.objects.filter(order=o).exists())

    def test_single_matching_design_is_chosen_automatically(self):
        design(self.a5, pages=4, name="Only one")
        design(self.a5, pages=8, name="Eight A")
        design(self.a5, pages=8, name="Eight B")
        o = order_with([(self.b4, 1), (self.b8, 1)])
        req = services.create_request_for_order(o, send_link=False)
        four, eight = list(req.items.all())
        self.assertEqual(four.snapshot["design_name"], "Only one")
        self.assertEqual(eight.photos_needed, 0)
        self.assertEqual(len(services.designs_for_item(eight)), 2)

    def test_variant_page_override(self):
        p, (v,) = product("A4 Book", variants=("Large",))
        t = book_template("A4")
        link(p, t, variant_pages={str(v.id): 16})
        req = services.create_request_for_order(order_with([(v, 1)]), send_link=False)
        self.assertEqual(req.items.first().page_count, 16)

    # ── public token ──────────────────────────────────────────
    def _req(self, lines=None):
        o = order_with(lines or [(self.kc, 1)])
        return services.create_request_for_order(o, send_link=False)

    def test_public_upload_submit_and_ready_time(self):
        req = self._req()
        item = req.items.first()
        c = APIClient()
        url = f"/api/v1/personalise/{req.token}/"
        r = c.get(url)
        self.assertEqual(r.status_code, 200)
        self.assertEqual(len(r.data["items"][0]["pages"][0]["slots"]), 6)
        # Submit too early.
        r = c.post(url + "submit/")
        self.assertEqual(r.status_code, 400)
        self.assertIn("6 more photos", r.data["detail"])
        for slot in range(6):
            r = c.post(f"{url}items/{item.id}/photos/", {"page": 0, "slot": slot, "image": jpeg()}, format="multipart")
            self.assertEqual(r.status_code, 201, r.data)
        # Wrong box.
        r = c.post(f"{url}items/{item.id}/photos/", {"page": 0, "slot": 6, "image": jpeg()}, format="multipart")
        self.assertEqual(r.status_code, 400)
        submitted_at = timezone.make_aware(datetime(2026, 12, 20, 10, 30))
        with patch("apps.personalisation.services.timezone.now", return_value=submitted_at):
            r = c.post(url + "submit/")
        self.assertEqual(r.status_code, 200, r.data)
        req.refresh_from_db()
        self.assertEqual(req.status, RequestStatus.SUBMITTED)
        self.assertEqual(timezone.localtime(req.ready_by).strftime("%Y-%m-%d %H:%M"), "2026-12-21 11:00")
        # Locked after submit.
        r = c.post(f"{url}items/{item.id}/photos/", {"page": 0, "slot": 0, "image": jpeg()}, format="multipart")
        self.assertEqual(r.status_code, 409)

    def test_ready_time_rule(self):
        tz = timezone.get_current_timezone()
        morning = services.compute_ready_by(timezone.make_aware(datetime(2026, 12, 20, 11, 59), tz), 1)
        evening = services.compute_ready_by(timezone.make_aware(datetime(2026, 12, 20, 12, 0), tz), 1)
        two_days = services.compute_ready_by(timezone.make_aware(datetime(2026, 12, 20, 18, 0), tz), 2)
        self.assertEqual(timezone.localtime(morning).strftime("%d %H:%M"), "21 11:00")
        self.assertEqual(timezone.localtime(evening).strftime("%d %H:%M"), "21 17:00")
        self.assertEqual(timezone.localtime(two_days).strftime("%d %H:%M"), "22 17:00")

    def test_exif_location_is_dropped_and_low_res_flagged(self):
        req = self._req()
        item = req.items.first()
        photo = services.add_photo(req, item.id, 0, 0, jpeg(400, 300, exif_gps=True))
        self.assertTrue(photo.low_res)
        with photo.original.open("rb") as fh:
            img = Image.open(fh)
            self.assertEqual(dict(img.getexif()), {})
        big = services.add_photo(req, item.id, 0, 1, jpeg(1600, 1200))
        self.assertFalse(big.low_res)

    def test_not_a_photo_is_refused(self):
        from django.core.files.uploadedfile import SimpleUploadedFile

        req = self._req()
        with self.assertRaises(PhotoError):
            services.add_photo(req, req.items.first().id, 0, 0, SimpleUploadedFile("x.jpg", b"not an image"))

    def test_token_only_reaches_its_own_photos(self):
        a, b = self._req(), self._req()
        pa = services.add_photo(a, a.items.first().id, 0, 0, jpeg())
        c = APIClient()
        self.assertEqual(c.get(f"/api/v1/personalise/{a.token}/photos/{pa.id}/preview/").status_code, 200)
        self.assertEqual(c.get(f"/api/v1/personalise/{b.token}/photos/{pa.id}/preview/").status_code, 404)
        self.assertEqual(c.delete(f"/api/v1/personalise/{b.token}/photos/{pa.id}/").status_code, 404)
        self.assertEqual(c.get("/api/v1/personalise/not-a-token/").status_code, 404)
        # Staff endpoints need a login.
        self.assertIn(c.get(f"/api/v1/personalise/admin/requests/{a.id}/").status_code, (401, 403))
        self.assertIn(c.get(f"/api/v1/personalise/admin/requests/{a.id}/photos/{pa.id}/original/").status_code, (401, 403))

    def test_expired_and_revoked_links(self):
        req = self._req()
        req.expires_at = timezone.now() - timezone.timedelta(minutes=1)
        req.save()
        with self.assertRaises(PhotoError) as ctx:
            services.add_photo(req, req.items.first().id, 0, 0, jpeg())
        self.assertEqual(ctx.exception.status, 410)
        services.revoke(req)
        self.assertEqual(APIClient().get(f"/api/v1/personalise/{req.token}/").status_code, 410)

    # ── book design ───────────────────────────────────────────
    def test_book_flow_with_design_choice(self):
        d = design(self.a5, pages=4, per_page=(3, 5), name="Wedding")
        design(self.a5, pages=4, name="Other")
        req = self._req([(self.b4, 1)])
        item = req.items.first()
        with self.assertRaises(PhotoError):
            services.add_photo(req, item.id, 0, 0, jpeg())  # no design yet
        services.choose_design(req, item.id, d.id)
        item.refresh_from_db()
        self.assertEqual(item.photos_needed, 1 + 3 + 5 + 3 + 5)
        self.assertEqual(item.pages[2]["photo_count"], 5)
        # Editing the design later doesn't change this order.
        d.pages.filter(title="Page 1").update(photo_count=9)
        item.refresh_from_db()
        self.assertEqual(item.pages[1]["photo_count"], 3)
        # A design used by an order can't be deleted (only hidden).
        staff = APIClient()
        staff.force_authenticate(self.staff)
        self.assertEqual(staff.delete(f"/api/v1/personalise/admin/designs/{d.id}/").status_code, 409)
        self.assertEqual(staff.patch(f"/api/v1/personalise/admin/designs/{d.id}/", {"is_active": False}, format="json").status_code, 200)
        self.assertTrue(BookDesign.objects.filter(pk=d.id).exists())

    # ── staff review ──────────────────────────────────────────
    def _filled(self):
        req = self._req()
        item = req.items.first()
        for s in range(6):
            services.add_photo(req, item.id, 0, s, jpeg())
        services.submit(req)
        req.refresh_from_db()
        return req

    def test_request_changes_reopens_only_chosen_photos(self):
        req = self._filled()
        bad = PhotoUpload.objects.filter(item__request=req, slot_index=2).first()
        good = PhotoUpload.objects.filter(item__request=req, slot_index=3).first()
        with self.captureOnCommitCallbacks(execute=True):
            services.request_changes(req, [bad.id], "Too dark", staff=self.staff)
        req.refresh_from_db()
        self.assertEqual(req.status, RequestStatus.CHANGES_REQUESTED)
        with self.assertRaises(PhotoError):
            services.add_photo(req, bad.item_id, 0, 3, jpeg())  # approved box
        with self.assertRaises(PhotoError):
            services.submit(req)  # rejected photo not replaced
        services.add_photo(req, bad.item_id, 0, 2, jpeg())
        services.submit(req)
        req.refresh_from_db()
        self.assertEqual(req.status, RequestStatus.SUBMITTED)
        self.assertTrue(PhotoUpload.objects.filter(pk=good.pk).exists())

    def test_staff_zip_and_original(self):
        req = self._filled()
        c = APIClient()
        c.force_authenticate(self.staff)
        r = c.get(f"/api/v1/personalise/admin/requests/{req.id}/zip/")
        self.assertEqual(r.status_code, 200)
        import io
        import zipfile

        names = zipfile.ZipFile(io.BytesIO(b"".join(r.streaming_content))).namelist()
        self.assertEqual(len(names), 6)
        self.assertTrue(all("Photo-Keychain" in n for n in names))
        r = c.post(f"/api/v1/personalise/admin/requests/{req.id}/approve/")
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.data["status"], "approved")

    # ── deletion ──────────────────────────────────────────────
    def test_photos_deleted_when_order_delivered(self):
        req = self._filled()
        paths = [p.original.path for p in PhotoUpload.objects.filter(item__request=req)]
        self.assertTrue(all(os.path.exists(p) for p in paths))
        order = req.order
        with self.captureOnCommitCallbacks(execute=True):
            order.status = OrderStatus.DELIVERED
            order.save()
        req.refresh_from_db()
        self.assertIsNotNone(req.photos_deleted_at)
        self.assertEqual(req.status, RequestStatus.DONE)
        self.assertFalse(PhotoUpload.objects.filter(item__request=req).exists())
        self.assertFalse(any(os.path.exists(p) for p in paths))
        self.assertEqual(APIClient().get(f"/api/v1/personalise/{req.token}/").status_code, 410)

    def test_cancelled_order_revokes_and_deletes(self):
        req = self._filled()
        order = req.order
        with self.captureOnCommitCallbacks(execute=True):
            order.status = OrderStatus.CANCELLED
            order.save()
        req.refresh_from_db()
        self.assertEqual(req.status, RequestStatus.REVOKED)
        self.assertFalse(PhotoUpload.objects.filter(item__request=req).exists())

    def test_invoice_block(self):
        req = self._filled()
        info = services.invoice_photo_info(req.order)
        self.assertEqual(info["ready_label"], "Dispatch by")
        self.assertIsNotNone(info["ready_by"])
        self.assertIn("6 photos", info["lines"][0])
        from apps.invoices.services.invoice_service import InvoiceService

        ctx = InvoiceService.build_invoice_context(order=req.order)
        self.assertEqual(ctx["photo_info"]["lines"], info["lines"])


class POSPhotoRuleTests(TestCase):
    def test_items_need_photos(self):
        p, (v,) = product("Photo Pendant")
        link(p, keychain_template(2))
        _, (plain,) = product("Studs")
        self.assertTrue(services.items_need_photos([{"variant_id": str(v.id), "quantity": 1}]))
        self.assertFalse(services.items_need_photos([{"variant_id": str(plain.id), "quantity": 1}]))
        self.assertFalse(services.items_need_photos([{"quick_item_id": "x", "quantity": 1}]))
