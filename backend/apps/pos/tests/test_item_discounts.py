"""
Discounting some items on a bill and not others.

Pinned here: only the chosen lines change, "No discount" products are refused
for staff, a whole-bill discount never lands on a line that already has one,
and the receipt says what was saved. Sales without item discounts are unchanged.
"""

import uuid
from decimal import Decimal

from rest_framework.test import APIClient

from apps.catalog.models import Product, ProductVariant
from apps.inventory.models import WarehouseStock
from apps.pos import collection_service, order_service, quick_items, receipts, services

from .test_cart_edit import CartEditFixture

Refused = order_service.POSOrderError


class ItemDiscountTests(CartEditFixture):
    def setUp(self):
        super().setUp()
        fixed = Product.objects.create(
            name="Fixed Price Set", slug="fixed-price-set", category=self.product.category,
            is_active=True, no_counter_discount=True,
        )
        self.fixed = ProductVariant.objects.create(
            product=fixed, sku="FIXED-1", price=Decimal("500.00"), stock_quantity=0, is_active=True,
        )
        WarehouseStock.objects.create(
            variant=self.fixed, warehouse=self.warehouse, on_hand=10, reserved=0, available=10,
        )
        self.quick = quick_items.create_quick_item(name="Loose Ring", price="200", quantity=5, staff=self.staff)

    def quick_line(self, price=None, qty=1, reason="bulk_purchase"):
        row = {"quick_item_id": str(self.quick.id), "quantity": qty}
        if price is not None:
            row.update(price=str(price), price_reason=reason)
        return row

    def off(self, order, **kw):
        kw.setdefault("staff", self.staff)
        return order_service.apply_manual_discount(order=order, reason="bulk_purchase", **kw)

    # ── item discounts ──────────────────────────────────────

    def test_only_the_chosen_items_are_discounted(self):
        lines = [self.line(price="900"), self.line(self.silver), self.quick_line(price="180", qty=2)]
        quoted = order_service.quote(items=lines, staff=self.staff)
        order = self.sell(lines)
        self.assertEqual(order.subtotal, Decimal("2160.00"))   # 900 + 900 + 2 x 180
        self.assertEqual(Decimal(str(quoted["subtotal"])), order.subtotal)
        self.assertEqual(Decimal(str(quoted["grand_total"])), order.grand_total)
        self.assertEqual(order.items.get(variant=self.silver).unit_price, Decimal("900.00"))
        self.assertEqual(order_service.item_savings(order), Decimal("140.00"))
        self.quick.refresh_from_db()
        self.assertEqual((self.quick.price, self.quick.quantity), (Decimal("200.00"), 3))

    def test_quick_item_only_sale(self):
        self.assertEqual(self.sell([self.quick_line(price="180")]).subtotal, Decimal("180.00"))

    def test_quick_items_follow_the_staff_limit_and_need_a_reason(self):
        with self.assertRaises(Refused):
            self.sell([self.quick_line(price="100")])
        with self.assertRaises(Refused):
            self.sell([self.quick_line(price="190", reason="")])
        self.assertEqual(self.sell([self.quick_line(price="100")], staff=self.admin).subtotal, Decimal("100.00"))

    def test_quick_item_price_through_the_api(self):
        client = APIClient()
        client.force_authenticate(self.staff)
        r = client.post("/api/v1/pos/quote/", {"items": [self.quick_line(price="180")]}, format="json")
        self.assertEqual(r.status_code, 200, r.data)
        self.assertEqual(Decimal(str(r.data["subtotal"])), Decimal("180"))

    # ── "No discount" products ──────────────────────────────

    def test_staff_cannot_lower_a_no_discount_product_but_an_admin_can(self):
        with self.assertRaisesRegex(Refused, "No discount"):
            self.sell([self.line(self.fixed, price="495")])
        self.assertEqual(self.sell([self.line(self.fixed, price="450")], staff=self.admin).subtotal, Decimal("450.00"))
        self.assertEqual(self.sell([self.line(self.fixed)]).subtotal, Decimal("500.00"))

    def test_the_till_is_told_which_products_are_marked(self):
        client = APIClient()
        client.force_authenticate(self.staff)
        rows = client.get("/api/v1/pos/catalogue/", {"ids": f"{self.fixed.id},{self.gold.id}"}).data
        self.assertEqual({r["sku"]: r["no_discount"] for r in rows}, {"FIXED-1": True, "EAR-GOLD": False})

    def test_only_an_admin_changes_the_setting(self):
        url = f"/api/v1/catalog/products/{self.product.id}/"
        client = APIClient()
        client.force_authenticate(self.staff)
        self.assertEqual(client.patch(url, {"no_counter_discount": True}, format="json").status_code, 403)
        self.assertEqual(client.patch(url, {"name": "Pearl Drops"}, format="json").status_code, 200)
        client.force_authenticate(self.admin)
        self.assertEqual(client.patch(url, {"no_counter_discount": True}, format="json").status_code, 200)
        # A save that doesn't mention the setting leaves it alone.
        self.assertEqual(client.patch(url, {"name": "Pearl Drop"}, format="json").status_code, 200)
        self.product.refresh_from_db()
        self.assertTrue(self.product.no_counter_discount)

    # ── whole-bill discount ─────────────────────────────────

    def test_bill_discount_skips_discounted_and_marked_items(self):
        order = self.sell([self.line(price="900"), self.line(self.silver), self.line(self.fixed)])
        before = order.grand_total
        base, excluded = order_service.manual_discount_scope(order)
        self.assertEqual(base, Decimal("900.00"))
        self.assertEqual({e["why"] for e in excluded}, {"already_discounted", "no_discount"})
        self.off(order, percent=Decimal("10"))
        self.assertEqual(order.manual_discount_amount, Decimal("90.00"))
        self.assertEqual(order.grand_total, before - Decimal("90.00"))

    def test_staff_limit_counts_only_the_items_it_covers(self):
        order = self.sell([self.line(self.silver), self.line(self.fixed)])
        with self.assertRaises(Refused):
            self.off(order, amount=Decimal("100"))   # 11% of 900, though 7% of the bill

    def test_bill_discount_refused_when_nothing_is_left(self):
        order = self.sell([self.line(price="900"), self.line(self.fixed)])
        with self.assertRaisesRegex(Refused, "already has a discount"):
            self.off(order, percent=Decimal("5"))

    def test_bill_discount_unchanged_without_item_discounts(self):
        order = self.sell([self.line(), self.line(self.silver)])
        self.off(order, percent=Decimal("10"))
        self.assertEqual(order.manual_discount_amount, Decimal("190.00"))

    def test_a_raised_price_is_not_a_discount(self):
        order = self.sell([self.line(price="1100", reason="price_correction")])
        self.assertEqual(order_service.manual_discount_scope(order), (Decimal("1100.00"), []))
        self.assertEqual(order_service.item_savings(order), Decimal("0.00"))

    # ── back to cart, held bills, receipt ───────────────────

    def test_discounts_come_back_with_the_sale(self):
        state = collection_service.payment_state(
            order=self.sell([self.line(price="900"), self.quick_line(price="180")]),
        )
        self.assertEqual((state["items"][0]["price"], state["quick_items"][0]["price"]), ("900.00", "180.00"))
        self.assertEqual(state["quick_items"][0]["price_reason"], "bulk_purchase")
        self.assertEqual(Decimal(state["item_savings"]), Decimal("120"))
        self.assertEqual(Decimal(state["manual_discount_base"]), Decimal("0"))

    def test_a_held_bill_keeps_a_quick_item_discount(self):
        client = APIClient()
        client.force_authenticate(self.staff)
        r = client.post("/api/v1/pos/held-bills/", {
            "id": str(uuid.uuid4()), "data": {"lines": [self.quick_line(price="180")], "hampers": []},
        }, format="json")
        self.assertEqual(r.status_code, 201, r.data)
        self.assertEqual(r.data["data"]["lines"][0]["price"], "180.00")

    def receipt(self, order):
        services.take_cash_tender(order=order, shift=self.shift, staff=self.staff, amount_applied=order.grand_total)
        order.refresh_from_db()
        return receipts.build_receipt(order)

    def test_receipt_shows_old_price_and_total_saved(self):
        order = self.sell([self.line(price="900"), self.line(self.silver, qty=2)])
        self.off(order, percent=Decimal("5"))   # 90 off the silver pair
        r = self.receipt(order)
        self.assertEqual([line.get("list_rate") for line in r["lines"]], ["1,000.00", None])
        self.assertEqual(r["savings"], "190.00")

    def test_ordinary_receipt_is_unchanged(self):
        r = self.receipt(self.sell([self.line(), self.quick_line()]))
        self.assertEqual(r["savings"], "")
        self.assertTrue(all("list_rate" not in line for line in r["lines"]))

    def test_price_correction_is_not_called_a_saving(self):
        r = self.receipt(self.sell([self.line(price="950", reason="price_correction")]))
        self.assertEqual((r["savings"], "list_rate" in r["lines"][0]), ("", False))

    def test_admin_order_screen_gets_the_manual_discount_and_saving_keeps_it(self):
        order = self.sell([self.line(), self.line(self.silver)])
        self.off(order, percent=Decimal("10"))
        client = APIClient()
        client.force_authenticate(self.admin)
        url = f"/api/v1/orders/admin/{order.id}/"
        data = client.get(url).data["data"]
        self.assertEqual(Decimal(data["manual_discount_amount"]), Decimal("190"))
        self.assertEqual(data["manual_discount_reason"], "bulk_purchase")
        total = order.grand_total
        # What the screen sends back when staff save the order.
        r = client.patch(url, {
            "subtotal": data["subtotal"], "discount_amount": data["discount_amount"],
            "shipping_cost": data["shipping_cost"], "tax_amount": data["tax_amount"],
            "grand_total": data["grand_total"], "notes": "checked",
        }, format="json")
        self.assertEqual(r.status_code, 200, r.data)
        order.refresh_from_db()
        self.assertEqual((order.manual_discount_amount, order.grand_total), (Decimal("190.00"), total))
