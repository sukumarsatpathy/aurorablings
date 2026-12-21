"""
Removing quick items: delete the never-sold ones (photo too), hide the sold
ones, bulk-delete unsold leftovers — and the admin list that drives it.
"""

from datetime import timedelta
from decimal import Decimal
from io import BytesIO

from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase
from django.utils import timezone
from PIL import Image
from rest_framework.test import APIClient

from apps.accounts.models import User, UserRole
from apps.inventory.models import Warehouse
from apps.orders.models import FulfilmentType
from apps.pos import order_service, quick_items, services
from apps.pos.models import POSQuickItem, POSTerminal


def photo():
    buf = BytesIO()
    Image.new("RGB", (40, 30), (200, 150, 50)).save(buf, format="JPEG")
    return SimpleUploadedFile("piece.jpg", buf.getvalue(), content_type="image/jpeg")


class QuickItemCleanupTests(TestCase):
    def setUp(self):
        self.staff = User.objects.create_user(
            email="priya@aurorablings.com", password="x", first_name="P", last_name="S", role=UserRole.STAFF,
        )
        terminal = POSTerminal.objects.create(code="SHOP-01", name="Shop")
        self.shift = services.open_shift(terminal=terminal, staff=self.staff, opening_float=Decimal("0"))
        Warehouse.objects.create(name="Puri", code="puri", is_active=True, is_default=True)
        self.unsold = quick_items.create_quick_item(name="Blue jhumka", price="300", quantity=2, image=photo())
        self.sold = quick_items.create_quick_item(name="Red jhumka", price="450", quantity=3)
        order_service.create_pos_order(
            items=[{"quick_item_id": str(self.sold.id), "quantity": 1}],
            shift=self.shift, staff=self.staff, fulfilment_type=FulfilmentType.CARRY_AWAY,
        )
        self.client = APIClient()
        self.client.force_authenticate(self.staff)

    def test_never_sold_is_deleted_with_its_photo(self):
        storage, name = self.unsold.image.storage, self.unsold.image.name
        self.assertTrue(storage.exists(name))
        quick_items.delete_quick_item(item=self.unsold, staff=self.staff)
        self.assertFalse(POSQuickItem.objects.filter(pk=self.unsold.pk).exists())
        self.assertFalse(storage.exists(name))

    def test_sold_cannot_be_deleted_only_hidden(self):
        r = self.client.delete(f"/api/v1/pos/quick-items/{self.sold.id}/")
        self.assertEqual(r.status_code, 409)
        self.assertTrue(POSQuickItem.objects.filter(pk=self.sold.pk).exists())
        r = self.client.patch(f"/api/v1/pos/quick-items/{self.sold.id}/", {"is_active": False}, format="json")
        self.assertEqual(r.status_code, 200, r.data)
        names = [row["name"] for row in self.client.get("/api/v1/pos/quick-items/", {"q": "jhumka"}).data]
        self.assertNotIn("Red jhumka", names)   # gone from the till search
        self.assertIn("Blue jhumka", names)

    def test_delete_endpoint(self):
        r = self.client.delete(f"/api/v1/pos/quick-items/{self.unsold.id}/")
        self.assertEqual(r.status_code, 204)

    def test_manage_list(self):
        rows = {row["name"]: row for row in self.client.get("/api/v1/pos/quick-items/manage/", {"status": "all"}).data}
        self.assertEqual(rows["Red jhumka"]["sold_units"], 1)
        self.assertFalse(rows["Red jhumka"]["can_delete"])
        self.assertEqual(rows["Blue jhumka"]["sold_units"], 0)
        self.assertTrue(rows["Blue jhumka"]["can_delete"])
        quick_items.update_quick_item(item=self.sold, is_active=False)
        hidden = [row["name"] for row in self.client.get("/api/v1/pos/quick-items/manage/", {"status": "hidden"}).data]
        self.assertEqual(hidden, ["Red jhumka"])

    def test_cleanup_deletes_only_old_unsold(self):
        old = timezone.now() - timedelta(days=40)
        POSQuickItem.objects.filter(pk__in=[self.unsold.pk, self.sold.pk]).update(created_at=old)
        fresh = quick_items.create_quick_item(name="New ring", price="200", quantity=1)
        r = self.client.post("/api/v1/pos/quick-items/cleanup/", {"older_than_days": 30, "dry_run": True}, format="json")
        self.assertEqual(r.data["count"], 1)
        self.assertTrue(POSQuickItem.objects.filter(pk=self.unsold.pk).exists())   # dry run changed nothing
        r = self.client.post("/api/v1/pos/quick-items/cleanup/", {"older_than_days": 30}, format="json")
        self.assertEqual(r.data["count"], 1)
        remaining = set(POSQuickItem.objects.values_list("name", flat=True))
        self.assertEqual(remaining, {"Red jhumka", "New ring"})
        self.assertTrue(POSQuickItem.objects.filter(pk=fresh.pk).exists())

    def test_customers_cannot_manage(self):
        customer = User.objects.create_user(email="c@example.com", password="x", role="customer")
        self.client.force_authenticate(customer)
        self.assertIn(self.client.get("/api/v1/pos/quick-items/manage/").status_code, (401, 403))
        self.assertIn(self.client.delete(f"/api/v1/pos/quick-items/{self.unsold.id}/").status_code, (401, 403))
