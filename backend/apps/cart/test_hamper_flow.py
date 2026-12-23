"""
Hampers in carts, checkout, returns and the POS (phase 2).

Rules under test (decided 2026-12-21): box capacity is a maximum (partly packed
is fine, empty is not), items fit a slot of their category or a parent
category, extras stay loose, several hampers per cart, hampers not returnable,
same pipeline for website and counter.
"""

from __future__ import annotations

from decimal import Decimal

from django.core.cache import cache
from django.test import TestCase
from rest_framework.test import APIClient

from apps.accounts.models import User, UserRole
from apps.cart import hampers, services
from apps.cart.models import Cart, CartHamper, CartItem
from apps.catalog.models import Category, HamperSlot, HamperTemplate, Product, ProductVariant
from apps.features.models import AppSetting
from apps.inventory.models import ReservationStatus, StockReservation, Warehouse, WarehouseStock
from apps.orders import services as order_services
from apps.orders.models import OrderHamper, OrderStatus
from core.exceptions import ValidationError

ADDRESS = {
    "full_name": "Asha Rao", "phone": "9876543210", "line1": "1 Janpath",
    "city": "Puri", "state": "Odisha", "state_code": "OD", "pincode": "752002",
}


class HamperFixture(TestCase):
    def setUp(self):
        cache.clear()
        AppSetting.objects.update_or_create(
            key="hampers_enabled", defaults={"value": "true", "value_type": "boolean"},
        )
        self.warehouse = Warehouse.objects.create(name="Puri", code="puri", is_active=True, is_default=True)

        self.boxes = Category.all_objects.create(name="Hamper Boxes", slug="hamper-boxes", is_active=True)
        self.earrings = Category.all_objects.create(name="Earrings", slug="earrings", is_active=True)
        self.studs = Category.all_objects.create(name="Studs", slug="studs", parent=self.earrings, is_active=True)
        self.clutchers = Category.all_objects.create(name="Clutcher", slug="clutcher", is_active=True)
        self.bangles = Category.all_objects.create(name="Bangles", slug="bangles", is_active=True)

        self.box_s = self._variant(self.boxes, "Small Hamper Box", "BOX-S", "199")
        self.box_m = self._variant(self.boxes, "Medium Hamper Box", "BOX-M", "299")
        self.earring = self._variant(self.earrings, "Pearl Drop", "EAR-1", "300")
        self.stud = self._variant(self.studs, "Gold Stud", "STD-1", "250")
        self.clutcher = self._variant(self.clutchers, "Claw Clip", "CLU-1", "150")
        self.bangle = self._variant(self.bangles, "Kada", "BAN-1", "400")

        self.small = HamperTemplate.objects.create(box_variant=self.box_s, name="Small Hamper", slug="small")
        HamperSlot.objects.create(template=self.small, category=self.earrings, quantity=1)
        HamperSlot.objects.create(template=self.small, category=self.clutchers, quantity=1)
        self.medium = HamperTemplate.objects.create(box_variant=self.box_m, name="Medium Hamper", slug="medium")
        HamperSlot.objects.create(template=self.medium, category=self.earrings, quantity=2)
        HamperSlot.objects.create(template=self.medium, category=self.clutchers, quantity=2)

        self.cart = Cart.objects.create(session_key="guest-hamper")

    def _variant(self, category, name, sku, price, stock=10):
        product = Product.all_objects.create(name=name, slug=sku.lower(), category=category, is_active=True)
        variant = ProductVariant.objects.create(
            product=product, sku=sku, price=Decimal(price), stock_quantity=0, is_active=True, is_default=True,
        )
        WarehouseStock.objects.create(
            variant=variant, warehouse=self.warehouse, on_hand=stock, reserved=0, available=stock,
        )
        return variant

    def _set_stock(self, variant, qty):
        WarehouseStock.objects.filter(variant=variant).update(on_hand=qty, reserved=0, available=qty)

    def loose(self, variant):
        return CartItem.objects.get(cart=self.cart, variant=variant, hamper__isnull=True)

    def packed(self, hamper):
        return {(i.variant.sku, i.quantity) for i in hamper.items.filter(hamper_slot__isnull=False)}


# ─────────────────────────────────────────────────────────────
class FitTests(HamperFixture):
    def test_partly_packed_box_fits(self):
        result = hampers.fit(self.small, [(self.earring, 1)])
        self.assertEqual(result.status, "fits")
        self.assertEqual([r["remaining"] for r in result.room_left], [1])

    def test_empty(self):
        self.assertEqual(hampers.fit(self.small, []).status, "empty")

    def test_too_many_of_a_category(self):
        result = hampers.fit(self.small, [(self.earring, 2)])
        self.assertEqual(result.status, "too_many")
        self.assertEqual(result.overflow[0]["reason"], "slot_full")
        self.assertEqual(result.overflow[0]["quantity"], 1)

    def test_category_with_no_slot(self):
        result = hampers.fit(self.small, [(self.bangle, 1)])
        self.assertEqual(result.overflow[0]["reason"], "no_slot")

    def test_sub_category_fills_parent_slot(self):
        self.assertEqual(hampers.fit(self.small, [(self.stud, 1)]).status, "fits")

    def test_suggests_smallest_box_that_holds_everything(self):
        suggestion = hampers.suggest_template([(self.earring, 2), (self.clutcher, 1)], exclude_id=self.small.id)
        self.assertEqual(suggestion, self.medium)
        self.assertIsNone(hampers.suggest_template([(self.bangle, 1)]))


# ─────────────────────────────────────────────────────────────
class CartHamperTests(HamperFixture):
    def test_add_box_and_pack_whole_lines(self):
        services.add_item(cart=self.cart, variant_id=self.earring.id, quantity=1)
        services.add_item(cart=self.cart, variant_id=self.clutcher.id, quantity=1)
        ids = [str(self.loose(self.earring).id), str(self.loose(self.clutcher).id)]

        hamper = hampers.add_hamper(
            cart=self.cart, template_id=self.small.id, gift_message="Happy birthday!",
            pack=[{"item_id": i} for i in ids],
        )

        self.assertEqual(self.packed(hamper), {("EAR-1", 1), ("CLU-1", 1)})
        self.assertFalse(self.cart.items.filter(hamper__isnull=True).exists())
        self.assertEqual(hamper.items.filter(hamper_slot__isnull=True).get().variant, self.box_s)
        self.assertEqual(self.cart.subtotal, Decimal("649.00"))   # 199 box + 300 + 150

    def test_packing_part_of_a_line_splits_it(self):
        services.add_item(cart=self.cart, variant_id=self.earring.id, quantity=2)
        hamper = hampers.add_hamper(
            cart=self.cart, template_id=self.small.id,
            pack=[{"item_id": str(self.loose(self.earring).id), "quantity": 1}],
        )
        self.assertEqual(self.loose(self.earring).quantity, 1)
        self.assertEqual(self.packed(hamper), {("EAR-1", 1)})

    def test_overflow_is_refused_with_a_bigger_box_suggested_and_nothing_changes(self):
        services.add_item(cart=self.cart, variant_id=self.earring.id, quantity=2)
        with self.assertRaises(ValidationError) as ctx:
            hampers.add_hamper(
                cart=self.cart, template_id=self.small.id,
                pack=[{"item_id": str(self.loose(self.earring).id)}],
            )
        self.assertEqual(ctx.exception.extra["suggested_template"]["slug"], "medium")
        self.assertEqual(ctx.exception.extra["fit"]["status"], "too_many")
        self.assertFalse(CartHamper.objects.exists())
        self.assertEqual(self.loose(self.earring).quantity, 2)

    def test_items_that_fit_no_box_stay_loose(self):
        services.add_item(cart=self.cart, variant_id=self.bangle.id, quantity=1)
        hampers.add_hamper(cart=self.cart, template_id=self.small.id)
        self.assertEqual(self.loose(self.bangle).quantity, 1)

    def test_stock_counts_packed_and_loose_together(self):
        self._set_stock(self.earring, 2)
        services.add_item(cart=self.cart, variant_id=self.earring.id, quantity=1)
        hampers.add_hamper(cart=self.cart, template_id=self.small.id,
                           pack=[{"item_id": str(self.loose(self.earring).id)}])
        services.add_item(cart=self.cart, variant_id=self.earring.id, quantity=1)   # 1 packed + 1 loose = 2
        with self.assertRaises(ValidationError):
            services.add_item(cart=self.cart, variant_id=self.earring.id, quantity=1)

    def test_packed_lines_cannot_be_edited_as_loose_items(self):
        services.add_item(cart=self.cart, variant_id=self.earring.id, quantity=1)
        hamper = hampers.add_hamper(cart=self.cart, template_id=self.small.id,
                                    pack=[{"item_id": str(self.loose(self.earring).id)}])
        line = hamper.items.get(hamper_slot__isnull=False)
        with self.assertRaises(ValidationError):
            services.update_item(cart=self.cart, item_id=line.id, quantity=2)
        with self.assertRaises(ValidationError):
            services.remove_item(cart=self.cart, item_id=line.id)

    def test_unpack_merges_back_into_the_loose_line(self):
        services.add_item(cart=self.cart, variant_id=self.earring.id, quantity=2)
        hamper = hampers.add_hamper(cart=self.cart, template_id=self.small.id,
                                    pack=[{"item_id": str(self.loose(self.earring).id), "quantity": 1}])
        hampers.unpack_items(cart=self.cart, hamper_id=hamper.id)
        self.assertEqual(self.loose(self.earring).quantity, 2)
        self.assertEqual(self.packed(hamper), set())

    def test_remove_hamper_returns_items_and_drops_the_box(self):
        services.add_item(cart=self.cart, variant_id=self.earring.id, quantity=1)
        hamper = hampers.add_hamper(cart=self.cart, template_id=self.small.id,
                                    pack=[{"item_id": str(self.loose(self.earring).id)}])
        hampers.remove_hamper(cart=self.cart, hamper_id=hamper.id)
        self.assertEqual(self.loose(self.earring).quantity, 1)
        self.assertFalse(self.cart.items.filter(variant=self.box_s).exists())
        self.assertFalse(CartHamper.objects.exists())

    def test_upgrade_box_then_pack_more(self):
        services.add_item(cart=self.cart, variant_id=self.earring.id, quantity=2)
        hamper = hampers.add_hamper(cart=self.cart, template_id=self.small.id,
                                    pack=[{"item_id": str(self.loose(self.earring).id), "quantity": 1}])
        hampers.swap_box(cart=self.cart, hamper_id=hamper.id, template_id=self.medium.id)
        hampers.pack_items(cart=self.cart, hamper_id=hamper.id,
                           lines=[{"item_id": str(self.loose(self.earring).id)}])
        hamper.refresh_from_db()
        self.assertEqual(hamper.template, self.medium)
        self.assertEqual(self.packed(hamper), {("EAR-1", 2)})
        self.assertEqual(hamper.items.get(hamper_slot__isnull=True).variant, self.box_m)

    def test_downgrade_refused_when_contents_would_overflow(self):
        services.add_item(cart=self.cart, variant_id=self.earring.id, quantity=2)
        hamper = hampers.add_hamper(cart=self.cart, template_id=self.medium.id,
                                    pack=[{"item_id": str(self.loose(self.earring).id)}])
        with self.assertRaises(ValidationError):
            hampers.swap_box(cart=self.cart, hamper_id=hamper.id, template_id=self.small.id)
        hamper.refresh_from_db()
        self.assertEqual(hamper.template, self.medium)

    def test_two_hampers_with_the_same_earring(self):
        services.add_item(cart=self.cart, variant_id=self.earring.id, quantity=2)
        first = hampers.add_hamper(cart=self.cart, template_id=self.small.id, gift_message="For Mum",
                                   pack=[{"item_id": str(self.loose(self.earring).id), "quantity": 1}])
        second = hampers.add_hamper(cart=self.cart, template_id=self.small.id, gift_message="For Didi",
                                    pack=[{"item_id": str(self.loose(self.earring).id)}])
        self.assertEqual(self.packed(first), {("EAR-1", 1)})
        self.assertEqual(self.packed(second), {("EAR-1", 1)})
        self.assertEqual(services.validate_cart(cart=self.cart), [])

    def test_empty_hamper_blocks_checkout_partly_packed_does_not(self):
        hamper = hampers.add_hamper(cart=self.cart, template_id=self.small.id)
        issues = [e["issue"] for e in services.validate_cart(cart=self.cart)]
        self.assertEqual(issues, ["hamper_empty"])
        services.add_item(cart=self.cart, variant_id=self.clutcher.id, quantity=1)
        hampers.pack_items(cart=self.cart, hamper_id=hamper.id,
                           lines=[{"item_id": str(self.loose(self.clutcher).id)}])
        self.assertEqual(services.validate_cart(cart=self.cart), [])

    def test_deactivated_box_blocks_checkout(self):
        services.add_item(cart=self.cart, variant_id=self.earring.id, quantity=1)
        hampers.add_hamper(cart=self.cart, template_id=self.small.id,
                           pack=[{"item_id": str(self.loose(self.earring).id)}])
        HamperTemplate.objects.filter(id=self.small.id).update(is_active=False)
        self.assertIn("hamper_unavailable", [e["issue"] for e in services.validate_cart(cart=self.cart)])

    def test_validate_checks_stock_across_loose_and_packed(self):
        services.add_item(cart=self.cart, variant_id=self.earring.id, quantity=2)
        hampers.add_hamper(cart=self.cart, template_id=self.small.id,
                           pack=[{"item_id": str(self.loose(self.earring).id), "quantity": 1}])
        self._set_stock(self.earring, 1)
        errors = services.validate_cart(cart=self.cart)
        stock = [e for e in errors if e["issue"] == "insufficient_stock"]
        self.assertEqual(len(stock), 1)
        self.assertEqual(stock[0]["requested"], 2)

    def test_guest_hampers_survive_login(self):
        services.add_item(cart=self.cart, variant_id=self.earring.id, quantity=1)
        hampers.add_hamper(cart=self.cart, template_id=self.small.id, gift_message="Hi",
                           pack=[{"item_id": str(self.loose(self.earring).id)}])
        user = User.objects.create_user(email="asha@example.com", password="x", role="customer")
        user_cart = services.merge_guest_cart(user=user, session_key="guest-hamper")
        hamper = user_cart.hampers.get()
        self.assertEqual(hamper.gift_message, "Hi")
        self.assertEqual(self.packed(hamper), {("EAR-1", 1)})
        self.assertEqual(user_cart.items.count(), 2)

    def test_clear_cart_removes_hampers(self):
        hampers.add_hamper(cart=self.cart, template_id=self.small.id)
        services.clear_cart(cart=self.cart)
        self.assertFalse(CartHamper.objects.filter(cart=self.cart).exists())


# ─────────────────────────────────────────────────────────────
class CheckoutTests(HamperFixture):
    def _hamper_cart(self):
        services.add_item(cart=self.cart, variant_id=self.earring.id, quantity=2)
        services.add_item(cart=self.cart, variant_id=self.clutcher.id, quantity=1)
        hampers.add_hamper(
            cart=self.cart, template_id=self.small.id, gift_message="Happy birthday!",
            pack=[{"item_id": str(self.loose(self.earring).id), "quantity": 1},
                  {"item_id": str(self.loose(self.clutcher).id)}],
        )

    def test_order_keeps_hamper_and_reserves_once_per_variant(self):
        self._hamper_cart()
        order = order_services.place_order(cart=self.cart, shipping_address=ADDRESS)

        hamper = OrderHamper.objects.get(order=order)
        self.assertEqual(hamper.gift_message, "Happy birthday!")
        self.assertEqual(hamper.template_snapshot["name"], "Small Hamper")
        self.assertEqual(hamper.template_snapshot["box_sku"], "BOX-S")
        labels = {i.sku: i.hamper_slot_label for i in hamper.items.all()}
        self.assertEqual(labels, {"BOX-S": "", "EAR-1": "Earrings", "CLU-1": "Clutcher"})
        self.assertEqual(order.items.filter(hamper__isnull=True).get().sku, "EAR-1")   # the loose earring
        self.assertEqual(order.subtotal, Decimal("949.00"))   # 199 + 2×300 + 150

        earring_res = StockReservation.objects.get(
            reference_id=str(order.id), stock_record__variant=self.earring, status=ReservationStatus.ACTIVE,
        )
        self.assertEqual(earring_res.quantity, 2)
        self.assertEqual(
            StockReservation.objects.filter(reference_id=str(order.id), status=ReservationStatus.ACTIVE).count(), 3,
        )

    def test_cancel_releases_everything_including_the_box(self):
        self._hamper_cart()
        order = order_services.place_order(cart=self.cart, shipping_address=ADDRESS)
        order_services.cancel_order(order=order, reason="test")
        for variant in (self.box_s, self.earring, self.clutcher):
            stock = WarehouseStock.objects.get(variant=variant)
            self.assertEqual(stock.reserved, 0, variant.sku)

    def test_empty_hamper_cannot_be_ordered(self):
        services.add_item(cart=self.cart, variant_id=self.earring.id, quantity=1)
        hampers.add_hamper(cart=self.cart, template_id=self.small.id)
        with self.assertRaises(ValidationError):
            order_services.place_order(cart=self.cart, shipping_address=ADDRESS)

    def test_hamper_items_are_not_returnable(self):
        from apps.returns.services import validate_return_eligibility

        self._hamper_cart()
        order = order_services.place_order(cart=self.cart, shipping_address=ADDRESS)
        packed = order.items.filter(hamper__isnull=False).first()
        with self.assertRaises(ValidationError) as ctx:
            validate_return_eligibility(order, [str(packed.id)])
        self.assertEqual(ctx.exception.code, "hamper_not_returnable")


# ─────────────────────────────────────────────────────────────
class CartApiTests(HamperFixture):
    def setUp(self):
        super().setUp()
        self.client = APIClient()
        self.client.credentials(HTTP_X_CART_TOKEN="guest-hamper")

    def _data(self, response):
        return response.data.get("data", response.data)

    def test_cart_response_lists_loose_items_and_hampers_separately(self):
        services.add_item(cart=self.cart, variant_id=self.earring.id, quantity=2)
        response = self.client.post("/api/v1/cart/hampers/", {
            "template_id": str(self.small.id), "gift_message": "Hi",
            "pack": [{"item_id": str(self.loose(self.earring).id), "quantity": 1}],
        }, format="json")
        self.assertEqual(response.status_code, 200, response.data)
        data = self._data(response)
        self.assertEqual([(i["sku"], i["quantity"]) for i in data["items"]], [("EAR-1", 1)])
        hamper = data["hampers"][0]
        self.assertEqual(hamper["template"]["name"], "Small Hamper")
        self.assertEqual(hamper["box"]["sku"], "BOX-S")
        self.assertEqual([(i["sku"], i["hamper_slot_label"]) for i in hamper["items"]], [("EAR-1", "Earrings")])
        self.assertEqual(hamper["packed_count"], 1)
        self.assertEqual(hamper["capacity"], 2)
        self.assertEqual(data["subtotal"], "799.00")   # 199 + 300 packed + 300 loose

    def test_fit_endpoint_reports_overflow_and_suggestion(self):
        services.add_item(cart=self.cart, variant_id=self.earring.id, quantity=2)
        services.add_item(cart=self.cart, variant_id=self.bangle.id, quantity=1)
        response = self.client.post("/api/v1/cart/hampers/fit/", {
            "template_id": str(self.small.id),
            "lines": [{"item_id": str(self.loose(self.earring).id)}],
        }, format="json")
        data = self._data(response)
        self.assertEqual(data["status"], "too_many")
        self.assertEqual(data["suggested_template"]["slug"], "medium")

    def test_overflow_error_carries_fit_for_the_popup(self):
        services.add_item(cart=self.cart, variant_id=self.earring.id, quantity=2)
        response = self.client.post("/api/v1/cart/hampers/", {
            "template_id": str(self.small.id),
            "pack": [{"item_id": str(self.loose(self.earring).id)}],
        }, format="json")
        self.assertEqual(response.status_code, 400)
        self.assertEqual(response.data["errors"]["suggested_template"]["slug"], "medium")

    def test_switched_off_blocks_adding_but_not_removing(self):
        hamper = hampers.add_hamper(cart=self.cart, template_id=self.small.id)
        AppSetting.objects.filter(key="hampers_enabled").update(value="false")
        cache.clear()
        response = self.client.post("/api/v1/cart/hampers/", {"template_id": str(self.small.id)}, format="json")
        self.assertEqual(response.status_code, 400)
        response = self.client.delete(f"/api/v1/cart/hampers/{hamper.id}/")
        self.assertEqual(response.status_code, 200, response.data)

    def test_pack_unpack_gift_message_and_box_endpoints(self):
        services.add_item(cart=self.cart, variant_id=self.earring.id, quantity=2)
        hamper = hampers.add_hamper(cart=self.cart, template_id=self.small.id)
        base = f"/api/v1/cart/hampers/{hamper.id}/"
        r = self.client.post(base + "box/", {"template_id": str(self.medium.id)}, format="json")
        self.assertEqual(r.status_code, 200, r.data)
        r = self.client.post(base + "pack/", {"lines": [{"item_id": str(self.loose(self.earring).id)}]}, format="json")
        self.assertEqual(r.status_code, 200, r.data)
        self.assertEqual(self._data(r)["hampers"][0]["packed_count"], 2)
        r = self.client.patch(base, {"gift_message": "With love"}, format="json")
        self.assertEqual(self._data(r)["hampers"][0]["gift_message"], "With love")
        r = self.client.post(base + "unpack/", {}, format="json")
        self.assertEqual(self._data(r)["hampers"][0]["packed_count"], 0)


# ─────────────────────────────────────────────────────────────
class PosHamperTests(HamperFixture):
    def setUp(self):
        super().setUp()
        from apps.pos import services as pos_services
        from apps.pos.models import POSTerminal

        self.staff = User.objects.create_user(
            email="priya@aurorablings.com", password="x", first_name="P", last_name="S", role=UserRole.STAFF,
        )
        terminal = POSTerminal.objects.create(code="SHOP-01", name="Shop")
        self.shift = pos_services.open_shift(terminal=terminal, staff=self.staff, opening_float=Decimal("0"))

    def _hamper(self):
        return [{
            "template_id": str(self.small.id), "gift_message": "Shubho Bijoya",
            "items": [{"variant_id": str(self.earring.id), "quantity": 1},
                      {"variant_id": str(self.clutcher.id), "quantity": 1}],
        }]

    def test_counter_sale_with_hamper_and_same_earring_loose(self):
        from apps.pos import order_service
        from apps.pos.receipts import build_receipt

        loose = [{"variant_id": str(self.earring.id), "quantity": 1}]
        quoted = order_service.quote(items=loose, hampers=self._hamper())
        order = order_service.create_pos_order(
            items=loose, hampers=self._hamper(), shift=self.shift, staff=self.staff,
        )
        self.assertEqual(order.subtotal, Decimal("949.00"))
        self.assertEqual(Decimal(str(quoted["grand_total"])), order.grand_total)
        self.assertEqual(order.hampers.get().gift_message, "Shubho Bijoya")
        self.assertEqual(order.items.filter(variant=self.earring).count(), 2)   # not merged
        self.assertEqual(
            StockReservation.objects.get(reference_id=str(order.id), stock_record__variant=self.earring).quantity, 2,
        )

        receipt = build_receipt(order)
        names = [line["name"] for line in receipt["lines"]]
        self.assertTrue(names[0].startswith("Pearl Drop"))
        self.assertTrue(names[1].startswith("Hamper: Small Hamper - Small Hamper Box"))
        self.assertTrue(all(n.startswith("  + ") for n in names[2:]))
        self.assertEqual(receipt["hampers"], [{"name": "Small Hamper", "gift_message": "Shubho Bijoya"}])

    def test_hamper_only_sale(self):
        from apps.pos import order_service

        order = order_service.create_pos_order(items=[], hampers=self._hamper(), shift=self.shift, staff=self.staff)
        self.assertEqual(order.items.count(), 3)

    def test_overflowing_counter_hamper_refused(self):
        from apps.pos import order_service

        bad = [{"template_id": str(self.small.id), "items": [{"variant_id": str(self.bangle.id), "quantity": 1}]}]
        with self.assertRaises(ValidationError):
            order_service.create_pos_order(items=[], hampers=bad, shift=self.shift, staff=self.staff)

    def test_pos_api_refuses_hampers_while_switched_off(self):
        AppSetting.objects.filter(key="hampers_enabled").update(value="false")
        cache.clear()
        client = APIClient()
        client.force_authenticate(self.staff)
        r = client.post("/api/v1/pos/quote/", {"items": [], "hampers": self._hamper()}, format="json")
        self.assertEqual(r.status_code, 400)


class WebsiteCheckoutRulesTests(HamperFixture):
    """Website orders: online payment only; hampers need a preferred delivery date."""

    def _checkout(self, **kw):
        from datetime import timedelta
        from unittest.mock import patch

        from django.utils import timezone

        args = dict(
            cart=self.cart, shipping_address=dict(ADDRESS), payment_method="razorpay", guest_checkout=True,
            delivery_date=timezone.localdate() + timedelta(days=3),
        )
        args.update(kw)
        with patch("apps.invoices.tasks.generate_invoice_task.delay"):
            return order_services.checkout_place_order(**args)

    def _hamper_cart(self):
        services.add_item(cart=self.cart, variant_id=self.earring.id, quantity=1)
        hampers.add_hamper(cart=self.cart, template_id=self.small.id,
                           pack=[{"item_id": str(self.loose(self.earring).id)}])

    def test_cash_on_delivery_refused(self):
        services.add_item(cart=self.cart, variant_id=self.earring.id, quantity=1)
        with self.assertRaises(ValidationError):
            self._checkout(payment_method="cod")

    def test_hamper_order_keeps_the_delivery_date(self):
        from datetime import timedelta
        from django.utils import timezone

        self._hamper_cart()
        order, _ = self._checkout()
        self.assertEqual(order.requested_delivery_date, timezone.localdate() + timedelta(days=3))

    def test_hamper_needs_a_date_not_too_soon(self):
        from datetime import timedelta
        from django.utils import timezone

        self._hamper_cart()
        with self.assertRaises(ValidationError):
            self._checkout(delivery_date=None)
        with self.assertRaises(ValidationError):
            self._checkout(delivery_date=timezone.localdate() + timedelta(days=1))   # default lead time is 2

    def test_ordinary_order_ignores_the_date(self):
        services.add_item(cart=self.cart, variant_id=self.earring.id, quantity=1)
        order, _ = self._checkout(delivery_date=None)
        self.assertIsNone(order.requested_delivery_date)


# ─────────────────────────────────────────────────────────────
class GiftPackagingTests(HamperFixture):
    """The cart page's "Pack my order as a gift hamper" (decided 2026-12-23)."""

    def setUp(self):
        super().setUp()
        self.client = APIClient()
        self.client.credentials(HTTP_X_CART_TOKEN="guest-hamper")

    def add(self, *pairs):
        for variant, qty in pairs:
            services.add_item(cart=self.cart, variant_id=variant.id, quantity=qty)

    def options(self, hamper=None):
        params = {"hamper_id": str(hamper.id)} if hamper else {}
        response = self.client.get("/api/v1/cart/hampers/options/", params)
        self.assertEqual(response.status_code, 200, response.data)
        return response.data["data"]

    def quantities(self):
        return {
            (i.variant.sku, bool(i.hamper_id)): i.quantity
            for i in CartItem.objects.filter(cart=self.cart).select_related("variant")
        }

    def test_offers_every_box_that_holds_it_all_smallest_first(self):
        self.add((self.earring, 1), (self.clutcher, 1))
        rows = self.options()
        self.assertEqual([r["name"] for r in rows], ["Small Hamper", "Medium Hamper"])
        self.assertTrue(all(r["fits_all"] for r in rows))
        self.assertEqual(rows[1]["room_left"][0]["remaining"], 1)

    def test_leaves_out_boxes_that_are_too_small_or_sold_out(self):
        self.add((self.earring, 2))
        self.assertEqual([r["name"] for r in self.options()], ["Medium Hamper"])
        self._set_stock(self.box_m, 0)
        rows = self.options()
        self.assertEqual([r["name"] for r in rows], ["Small Hamper"])
        self.assertFalse(rows[0]["fits_all"])
        self.assertEqual(rows[0]["outside"][0]["quantity"], 1)

    def test_nothing_offered_when_no_box_takes_any_item_or_cart_is_empty_or_switched_off(self):
        self.assertEqual(self.options(), [])
        self.add((self.bangle, 2))
        self.assertEqual(self.options(), [])
        self.add((self.earring, 1))
        self.assertTrue(self.options())
        AppSetting.objects.filter(key="hampers_enabled").update(value="false")
        cache.clear()
        self.assertEqual(self.options(), [])

    def test_box_details_come_from_its_product(self):
        product = self.box_s.product
        product.description = "<p>- Chocolates<br>- Fairy Lights &amp; card</p>"
        product.save(update_fields=["description"])
        product.info_items.create(title="Dimensions", value="8 x 8 x 2 inches")
        self.add((self.earring, 1))
        row = self.options()[0]
        self.assertEqual(row["included"], ["Chocolates", "Fairy Lights & card"])
        self.assertEqual(row["info"], [{"title": "Dimensions", "value": "8 x 8 x 2 inches"}])

    def test_choosing_a_box_packs_the_cart_and_changing_it_keeps_the_message(self):
        self.add((self.earring, 1), (self.clutcher, 1))
        r = self.client.post("/api/v1/cart/hampers/gift/", {"template_id": str(self.small.id)}, format="json")
        self.assertEqual(r.status_code, 200, r.data)
        self.assertEqual(r.data["data"]["items"], [])
        hamper = CartHamper.objects.get(cart=self.cart)
        hampers.set_gift_message(cart=self.cart, hamper_id=hamper.id, message="With love")
        self.add((self.earring, 1))

        self.assertEqual([(o["name"], o["is_current"], o["fits_all"]) for o in self.options(hamper)],
                         [("Small Hamper", True, False), ("Medium Hamper", False, True)])
        r = self.client.post("/api/v1/cart/hampers/gift/", {
            "template_id": str(self.medium.id), "hamper_id": str(hamper.id),
        }, format="json")
        self.assertEqual(r.status_code, 200, r.data)
        hamper.refresh_from_db()
        self.assertEqual((hamper.template, hamper.gift_message), (self.medium, "With love"))
        self.assertEqual(self.quantities(), {("BOX-M", True): 1, ("EAR-1", True): 2, ("CLU-1", True): 1})
        self.assertEqual(self.cart.subtotal, Decimal("1049.00"))   # 299 + 600 + 150

        hampers.remove_hamper(cart=self.cart, hamper_id=hamper.id)
        self.assertEqual(self.quantities(), {("EAR-1", False): 2, ("CLU-1", False): 1})

    def test_what_does_not_fit_stays_outside(self):
        self.add((self.earring, 3), (self.bangle, 1))
        hampers.gift_wrap(cart=self.cart, template_id=self.medium.id)
        self.assertEqual(self.quantities(), {
            ("BOX-M", True): 1, ("EAR-1", True): 2, ("EAR-1", False): 1, ("BAN-1", False): 1,
        })

    def test_a_box_that_takes_nothing_changes_nothing(self):
        self.add((self.bangle, 1))
        with self.assertRaises(ValidationError):
            hampers.gift_wrap(cart=self.cart, template_id=self.small.id)
        self.assertEqual(self.quantities(), {("BAN-1", False): 1})
        self.assertFalse(CartHamper.objects.filter(cart=self.cart).exists())

    def test_quantity_of_a_packed_item(self):
        self.add((self.earring, 1), (self.clutcher, 1))
        hamper = hampers.gift_wrap(cart=self.cart, template_id=self.medium.id)
        item = hamper.items.get(variant=self.earring)
        url = f"/api/v1/cart/hampers/{hamper.id}/items/{item.id}/"

        self.assertEqual(self.client.patch(url, {"quantity": 2}, format="json").status_code, 200)
        self.assertEqual(self.quantities()[("EAR-1", True)], 2)
        # No room for a third: it is still bought, outside the box.
        self.client.patch(url, {"quantity": 3}, format="json")
        self.assertEqual((self.quantities()[("EAR-1", True)], self.quantities()[("EAR-1", False)]), (2, 1))
        self.client.patch(url, {"quantity": 1}, format="json")
        self.assertEqual(self.quantities()[("EAR-1", True)], 1)
        self.assertEqual(self.client.patch(url, {"quantity": 0}, format="json").status_code, 400)
        # Stock counts packed and loose units together: 1 packed + 1 loose + 9 more > 10.
        self.assertEqual(self.client.patch(url, {"quantity": 10}, format="json").status_code, 400)

    def test_another_shoppers_hamper_is_not_reachable(self):
        self.add((self.earring, 1))
        hamper = hampers.gift_wrap(cart=self.cart, template_id=self.small.id)
        item = hamper.items.get(variant=self.earring)
        other = APIClient()
        other.credentials(HTTP_X_CART_TOKEN="someone-else")
        services_cart = Cart.objects.create(session_key="someone-else")
        services.add_item(cart=services_cart, variant_id=self.clutcher.id, quantity=1)
        self.assertEqual(
            other.get("/api/v1/cart/hampers/options/", {"hamper_id": str(hamper.id)}).status_code, 404)
        self.assertEqual(
            other.patch(f"/api/v1/cart/hampers/{hamper.id}/items/{item.id}/", {"quantity": 2}, format="json").status_code, 404)
