"""
Phone photo handoff: laptop shows a QR, the phone uploads into that slot.

What must hold:
  * only staff can open a slot, poll it, or fetch its images;
  * the phone needs no login — the token alone lets it add photos;
  * an expired or unknown token is refused; a slot takes a limited number;
  * a non-image is refused;
  * a stale Authorization header on the phone does not break the upload.
"""

from datetime import timedelta
from io import BytesIO

from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase, override_settings
from django.utils import timezone
from PIL import Image
from rest_framework.test import APIClient

from apps.accounts.models import User, UserRole
from apps.pos import photo_handoff
from apps.pos.models import POSPhotoHandoff


def jpeg(name="p.jpg"):
    buf = BytesIO()
    Image.new("RGB", (120, 90), (200, 160, 40)).save(buf, format="JPEG")
    return SimpleUploadedFile(name, buf.getvalue(), content_type="image/jpeg")


@override_settings(MEDIA_ROOT="/tmp/ab-test-media")
class PhotoHandoffTests(TestCase):
    def setUp(self):
        self.staff = User.objects.create_user(
            email="s@aurorablings.com", password="x", first_name="S", last_name="T", role=UserRole.STAFF,
        )
        self.laptop = APIClient()
        self.laptop.force_authenticate(self.staff)
        self.phone = APIClient()

    def _open(self):
        resp = self.laptop.post("/api/v1/pos/photo-handoff/", {}, format="json")
        self.assertEqual(resp.status_code, 201, resp.content)
        return resp.data

    def test_round_trip(self):
        slot = self._open()
        self.assertEqual(self.phone.get(f"/api/v1/pos/snap/{slot['token']}/").status_code, 200)
        up = self.phone.post(f"/api/v1/pos/snap/{slot['token']}/", {"image": jpeg()}, format="multipart")
        self.assertEqual(up.status_code, 201, up.content)
        poll = self.laptop.get(f"/api/v1/pos/photo-handoff/{slot['id']}/")
        self.assertEqual(len(poll.data["photos"]), 1)
        photo_id = poll.data["photos"][0]["id"]
        file_resp = self.laptop.get(f"/api/v1/pos/photo-handoff/{slot['id']}/photos/{photo_id}/")
        self.assertEqual(file_resp.status_code, 200)
        self.assertTrue(b"".join(file_resp.streaming_content))

    def test_staff_only_on_laptop_side(self):
        self.assertEqual(self.phone.post("/api/v1/pos/photo-handoff/").status_code, 401)
        slot = self._open()
        self.assertEqual(self.phone.get(f"/api/v1/pos/photo-handoff/{slot['id']}/").status_code, 401)

    def test_stale_token_header_on_phone_is_ignored(self):
        slot = self._open()
        self.phone.credentials(HTTP_AUTHORIZATION="Bearer not-a-real-token")
        up = self.phone.post(f"/api/v1/pos/snap/{slot['token']}/", {"image": jpeg()}, format="multipart")
        self.assertEqual(up.status_code, 201, up.content)

    def test_unknown_and_expired_tokens(self):
        self.assertEqual(self.phone.get("/api/v1/pos/snap/nope/").status_code, 410)
        slot = self._open()
        POSPhotoHandoff.objects.filter(pk=slot["id"]).update(expires_at=timezone.now() - timedelta(seconds=1))
        self.assertEqual(self.phone.get(f"/api/v1/pos/snap/{slot['token']}/").status_code, 410)
        up = self.phone.post(f"/api/v1/pos/snap/{slot['token']}/", {"image": jpeg()}, format="multipart")
        self.assertEqual(up.status_code, 400)

    def test_limit_and_non_image(self):
        slot = self._open()
        bad = SimpleUploadedFile("x.jpg", b"not an image", content_type="image/jpeg")
        self.assertEqual(
            self.phone.post(f"/api/v1/pos/snap/{slot['token']}/", {"image": bad}, format="multipart").status_code,
            400,
        )
        for _ in range(photo_handoff.MAX_PHOTOS):
            self.phone.post(f"/api/v1/pos/snap/{slot['token']}/", {"image": jpeg()}, format="multipart")
        over = self.phone.post(f"/api/v1/pos/snap/{slot['token']}/", {"image": jpeg()}, format="multipart")
        self.assertEqual(over.status_code, 400)
