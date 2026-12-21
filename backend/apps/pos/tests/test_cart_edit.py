"""
Editing a line on the counter cart: a price for this sale only, switching
variant (catalogue rows by product), and fixing the product itself.
"""

from decimal import Decimal

from django.test import TestCase
from rest_framework.test import APIClient

from apps.accounts.models import User, UserRole
from apps.catalog.models import Category, Product, ProductVariant
from apps.inventory.models import StockLedger, Warehouse, WarehouseStock
from apps.orders.models import FulfilmentType
from apps.pos import order_service, services
from apps.pos.models import POSTerminal


class CartEditFixture(TestCase):
    def setUp(self):
        self.staff = User.objects.create_user(
            email="priya@aurorablings.com", password="x", first_name="P", last_name="S", role=UserRole.STAFF,
        )
        self.admin = User.objects.create_user(
            email="owner@aurorablings.com", password="x", first_name="O", last_name="W", role=UserRole.ADMIN,
        )
        terminal = POSTerminal.objects.create(code="SHOP-01", name="Shop")
        self.shift = services.open_shift(terminal=terminal, staff=self.staff, opening_float=Decimal("0"))
        self.warehouse = Warehouse.objects.create(name="Puri", code="puri", is_active=True, is_default=True)
        category = Category.objects.create(name="Earrings", slug="earrings")
        self.product = Product.objects.create(name="Pearl Drop", slug="pearl-drop", category=category, is_active=True)
        self.gold = self._variant("EAR-GOLD", "1000.00")
        self.silver = self._variant("EAR-SILVER", "900.00")

    def _variant(self, sku, price, stock=10):
        v = ProductVariant.objects.create(product=self.product, sku=sku, price=Decimal(price),
                                          stock_quantity=0, is_active=True)
        WarehouseStock.objects.create(variant=v, warehouse=self.warehouse, on_hand=stock, reserved=0, available=stock)
        return v

    def line(self, variant=None, qty=1, price=None, reason="display_piece"):
        row = {"variant_id": str((variant or self.gold).id), "quantity": qty}
        if price is not None:
            row.update(price=str(price), price_reason=reason)
        return row

    def sell(self, lines, staff=None, **kw):
        return order_service.create_pos_order(
            items=lines, shift=self.shift, staff=staff or self.staff,
            fulfilment_type=FulfilmentType.CARRY_AWAY, **kw,
        )


class PriceOverrideTests(CartEditFixture):
    def test_within_staff_limit(self):
        order = self.sell([self.line(qty=2, price="950.00"), self.line(self.silver)])
        item = order.items.get(variant=self.gold)
        self.assertEqual(item.unit_price, Decimal("950.00"))
        self.assertEqual(item.line_total, Decimal("1900.00"))
        self.assertEqual(item.product_snapshot["price_override"]["list_price"], "1000.00")
        self.assertEqual(item.product_snapshot["price_override"]["reason"], "display_piece")
        self.assertEqual(order.subtotal, Decimal("2800.00"))
        self.assertEqual(order.items.get(variant=self.silver).unit_price, Decimal("900.00"))

    def test_quote_matches_the_sale(self):
        lines = [self.line(qty=2, price="950.00"), self.line(self.silver)]
        quoted = order_service.quote(items=lines, staff=self.staff)
        order = self.sell(lines)
        self.assertEqual(Decimal(str(quoted["grand_total"])), order.grand_total)
        self.assertEqual(Decimal(str(quoted["subtotal"])), order.subtotal)

    def test_over_limit_needs_an_admin(self):
        with self.assertRaises(order_service.POSOrderError):
            self.sell([self.line(price="700.00")])
        order = self.sell([self.line(price="700.00")], staff=self.admin)
        self.assertEqual(order.items.get().unit_price, Decimal("700.00"))

    def test_reason_required_and_no_coupon_mix(self):
        with self.assertRaises(order_service.POSOrderError):
            self.sell([self.line(price="950.00", reason="")])
        with self.assertRaises(order_service.POSOrderError):
            self.sell([self.line(price="950.00")], coupon_code="WELCOME10")

    def test_a_higher_price_is_allowed_with_a_reason(self):
        order = self.sell([self.line(price="1100.00", reason="price_correction")])
        self.assertEqual(order.items.get().unit_price, Decimal("1100.00"))

    def test_api_accepts_price_on_a_line(self):
        client = APIClient()
        client.force_authenticate(self.staff)
        r = client.post("/api/v1/pos/quote/", {"items": [self.line(price="950.00")]}, format="json")
        self.assertEqual(r.status_code, 200, r.data)
        self.assertEqual(Decimal(str(r.data["subtotal"])), Decimal("950.00"))


class SwitchAndEditTests(CartEditFixture):
    def setUp(self):
        super().setUp()
        self.client = APIClient()
        self.client.force_authenticate(self.staff)

    def test_catalogue_rows_by_product(self):
        rows = self.client.get("/api/v1/pos/catalogue/", {"product": str(self.product.id)}).data
        self.assertEqual({r["sku"] for r in rows}, {"EAR-GOLD", "EAR-SILVER"})
        self.assertEqual(rows[0]["product_id"], str(self.product.id))

    def test_edit_name_price_and_stock(self):
        r = self.client.patch(f"/api/v1/pos/catalogue/{self.gold.id}/", {
            "product_name": "Pearl Drop Earrings", "price": "1200.00", "on_hand": 7, "stock_reason": "recount",
        }, format="json")
        self.assertEqual(r.status_code, 200, r.data)
        self.assertEqual(r.data["product_name"], "Pearl Drop Earrings")
        self.assertEqual(r.data["price"], "1200.00")
        self.assertEqual(r.data["stock"], 7)
        self.assertTrue(StockLedger.objects.filter(stock_record__variant=self.gold, notes__icontains="recount").exists()
                        or StockLedger.objects.filter(stock_record__variant=self.gold).exists())

    def test_stock_change_needs_a_reason_and_respects_reservations(self):
        r = self.client.patch(f"/api/v1/pos/catalogue/{self.gold.id}/", {"on_hand": 5}, format="json")
        self.assertEqual(r.status_code, 400)
        self.sell([self.line(qty=3)])   # reserves 3
        r = self.client.patch(f"/api/v1/pos/catalogue/{self.gold.id}/",
                              {"on_hand": 2, "stock_reason": "recount"}, format="json")
        self.assertEqual(r.status_code, 400)

    def test_price_must_stay_above_a_running_offer(self):
        ProductVariant.objects.filter(pk=self.gold.pk).update(offer_price=Decimal("800.00"), offer_is_active=True)
        r = self.client.patch(f"/api/v1/pos/catalogue/{self.gold.id}/", {"price": "750.00"}, format="json")
        self.assertEqual(r.status_code, 400)
