"""
The till's category filter and variant photos, and a whole-bill discount chosen
in the cart (applied in the same step that creates the sale).
"""

from decimal import Decimal

from django.core.cache import cache
from rest_framework.test import APIClient

from apps.catalog.models import Attribute, AttributeValue, Category, Product, ProductMedia, ProductVariant
from apps.inventory.models import WarehouseStock
from apps.orders.models import Order

from .test_cart_edit import CartEditFixture

CATALOGUE = "/api/v1/pos/catalogue/"


class TillFixture(CartEditFixture):
    def setUp(self):
        super().setUp()
        cache.clear()
        self.client = APIClient()
        self.client.force_authenticate(self.staff)


class CategoryAndPhotoTests(TillFixture):
    def setUp(self):
        super().setUp()
        self.parent = Category.objects.create(name="Bangles", slug="bangles", sort_order=1)
        self.child = Category.objects.create(name="Kada", slug="kada", parent=self.parent, sort_order=2)
        Category.objects.create(name="Rings", slug="rings")
        self.kada = Product.objects.create(name="Kada", slug="kada-1", category=self.child, is_active=True)
        self.colour = Attribute.objects.create(product=self.kada, name="Color")

    def kada_variant(self, colour):
        v = ProductVariant.objects.create(product=self.kada, sku=f"K-{colour}", name=colour,
                                          price=Decimal("399"), stock_quantity=0, is_active=True)
        WarehouseStock.objects.create(variant=v, warehouse=self.warehouse, on_hand=5, reserved=0, available=5)
        value = AttributeValue.objects.create(attribute=self.colour, value=colour)
        v.attribute_values.add(value)
        return v, value

    def skus(self, **params):
        return [r["sku"] for r in self.client.get(CATALOGUE, params).data]

    def test_filter_includes_sub_categories_and_works_with_search(self):
        self.kada_variant("Violet")
        for category in (self.parent, self.child):
            self.assertEqual(self.skus(category=str(category.id)), ["K-Violet"])
        self.assertEqual(self.skus(category=str(self.parent.id), q="pearl"), [])
        self.assertEqual(len(self.skus()), 3)
        self.assertEqual(self.client.get(CATALOGUE, {"category": "nope"}).status_code, 400)

    def test_only_categories_with_something_to_sell(self):
        self.kada_variant("Violet")
        names = [c["name"] for c in self.client.get("/api/v1/pos/categories/").data]
        self.assertEqual(names, ["Earrings", "Bangles", "Kada"])

    def test_show_more_covers_everything_once(self):
        for c in ("Violet", "Rust", "Green"):
            self.kada_variant(c)
        pages = [self.skus(limit=2, offset=o) for o in (0, 2, 4)]
        self.assertEqual([len(p) for p in pages], [2, 2, 1])
        self.assertEqual(sorted(sum(pages, [])), sorted(self.skus()))

    def test_each_variant_shows_its_own_photo(self):
        _, violet = self.kada_variant("Violet")
        _, rust = self.kada_variant("Rust")
        self.kada_variant("Green")
        for name, value, primary in (("main", None, True), ("violet", violet, False), ("rust", rust, False)):
            [media] = ProductMedia.objects.bulk_create([
                ProductMedia(product=self.kada, image=f"products/{name}.webp", is_primary=primary),
            ])
            if value:
                media.attribute_values.add(value)
        rows = {r["variant_name"]: r["image"] for r in self.client.get(CATALOGUE, {"q": "kada"}).data}
        self.assertIn("violet.webp", rows["Violet"])
        self.assertIn("rust.webp", rows["Rust"])
        self.assertIn("main.webp", rows["Green"])   # none of its own

    def test_photos_do_not_cost_a_query_each(self):
        for c in ("Violet", "Rust", "Green", "Blue"):
            self.kada_variant(c)
        with self.assertNumQueries(self._queries_for_one()):
            self.client.get(CATALOGUE, {"q": "K-"})

    def _queries_for_one(self):
        from django.db import connection
        from django.test.utils import CaptureQueriesContext
        with CaptureQueriesContext(connection, ) as ctx:
            self.client.get(CATALOGUE, {"q": "K-Violet"})
        return len(ctx)


class BillDiscountTests(TillFixture):
    def create(self, lines, **extra):
        return self.client.post("/api/v1/pos/orders/", {
            "items": lines, "shift": str(self.shift.id), "fulfilment_type": "carry_away", **extra,
        }, format="json")

    def test_discount_is_applied_with_the_sale(self):
        r = self.create([self.line(), self.line(self.silver)], bill_discount={"percent": "10", "reason": "bulk_purchase"})
        self.assertEqual(r.status_code, 201, r.data)
        order = Order.objects.get(pk=r.data["order_id"])
        self.assertEqual((order.manual_discount_amount, order.grand_total), (Decimal("190.00"), Decimal("1710.00")))
        self.assertEqual(Decimal(r.data["grand_total"]), Decimal("1710.00"))

    def test_skips_items_with_their_own_discount(self):
        r = self.create([self.line(price="900"), self.line(self.silver)],
                        bill_discount={"amount": "50", "reason": "bulk_purchase"})
        self.assertEqual(Decimal(r.data["grand_total"]), Decimal("1750.00"))

    def test_refused_discount_leaves_no_sale_and_no_reserved_stock(self):
        r = self.create([self.line()], bill_discount={"percent": "30", "reason": "bulk_purchase"})
        self.assertEqual(r.status_code, 409)
        self.assertFalse(Order.objects.exists())
        self.assertEqual(WarehouseStock.objects.get(variant=self.gold).reserved, 0)

    def test_manager_login_or_a_signed_in_admin_allows_more(self):
        manager = {"approver_email": self.admin.email, "approver_password": "x"}
        big = {"percent": "30", "reason": "bulk_purchase"}
        r = self.create([self.line()], bill_discount=big, **manager)
        self.assertEqual(r.status_code, 201, r.data)
        self.assertEqual(Order.objects.get(pk=r.data["order_id"]).manual_discount_approved_by, self.admin)
        # The same login covers an item discount past the limit.
        r = self.create([self.line(price="700")], **manager)
        item = Order.objects.get(pk=r.data["order_id"]).items.get()
        self.assertEqual(item.product_snapshot["price_override"]["approved_by"], self.admin.email)
        self.assertEqual(self.create([self.line()], bill_discount=big, **{**manager, "approver_password": "no"}).status_code, 409)
        self.client.force_authenticate(self.admin)
        self.assertEqual(self.create([self.line()], bill_discount=big).status_code, 201)

    def test_bad_discounts_are_refused(self):
        for bad in ({"reason": "bulk_purchase"}, {"percent": "5", "amount": "5", "reason": "bulk_purchase"},
                    {"percent": "-5", "reason": "bulk_purchase"}):
            self.assertEqual(self.create([self.line()], bill_discount=bad).status_code, 400)
        self.assertEqual(self.create([self.line()], bill_discount={"percent": "5", "reason": "mood"}).status_code, 409)

    def test_approval_check_says_yes_or_no_and_stops_guessing(self):
        url = "/api/v1/pos/discount-approval/"
        ok = {"approver_email": self.admin.email, "approver_password": "x"}
        self.assertEqual(self.client.post(url, ok, format="json").status_code, 200)
        self.assertEqual(self.client.post(url, {**ok, "approver_email": self.staff.email}, format="json").status_code, 403)
        for _ in range(10):
            self.client.post(url, {**ok, "approver_password": "no"}, format="json")
        self.assertEqual(self.client.post(url, ok, format="json").status_code, 429)

    def test_held_bill_remembers_the_bill_discount(self):
        import uuid
        r = self.client.post("/api/v1/pos/held-bills/", {"id": str(uuid.uuid4()), "data": {
            "lines": [self.line()], "hampers": [], "bill_discount": {"percent": "10", "reason": "bulk_purchase"},
        }}, format="json")
        self.assertEqual(r.status_code, 201, r.data)
        self.assertEqual(r.data["data"]["bill_discount"]["percent"], "10.00")
