"""Hamper box templates: admin CRUD, the on/off switch, and the cart/order schema."""

from __future__ import annotations

from decimal import Decimal

from django.contrib.auth import get_user_model
from django.db import IntegrityError, transaction
from rest_framework.test import APITestCase

from apps.cart.models import Cart, CartHamper, CartItem
from apps.catalog.models import Category, HamperTemplate, Product, ProductVariant
from apps.features.models import AppSetting

User = get_user_model()
URL = "/api/v1/catalog/hamper-templates/"


def _data(response):
    payload = response.data
    return payload.get("data", payload) if isinstance(payload, dict) else payload


def _rows(response):
    data = _data(response)
    if isinstance(data, dict):
        return data.get("results", data.get("data", []))
    return data


def _variant(category, name, sku, price="100.00"):
    product = Product.all_objects.create(
        name=name, slug=sku.lower(), category=category, is_active=True,
    )
    return ProductVariant.objects.create(
        product=product, sku=sku, price=Decimal(price), stock_quantity=10,
    )


class HamperTemplateTests(APITestCase):
    def setUp(self):
        self.admin = User.objects.create_user(
            email="owner@aurorablings.com", password="password123", role="admin",
        )
        self.boxes = Category.all_objects.create(name="Hamper Boxes", slug="hamper-boxes", is_active=True)
        self.earrings = Category.all_objects.create(name="Earrings", slug="earrings", is_active=True)
        self.clutchers = Category.all_objects.create(name="Clutcher", slug="clutcher", is_active=True)
        self.box = _variant(self.boxes, "Small Hamper Box", "BOX-S", "199.00")
        self.box_m = _variant(self.boxes, "Medium Hamper Box", "BOX-M", "299.00")
        self.earring = _variant(self.earrings, "Pearl earring", "EAR-1")

    def _set_enabled(self, on: bool):
        from django.core.cache import cache
        AppSetting.objects.update_or_create(
            key="hampers_enabled",
            defaults={"value": "true" if on else "false", "value_type": "boolean"},
        )
        cache.clear()

    def _create(self, **overrides):
        payload = {
            "box_variant_id": str(self.box.id),
            "name": "Small Hamper",
            "slots": [
                {"category_id": str(self.earrings.id), "quantity": 1},
                {"category_id": str(self.clutchers.id), "quantity": 1, "label": "Hair clutcher"},
            ],
        }
        payload.update(overrides)
        self.client.force_authenticate(self.admin)
        return self.client.post(URL, payload, format="json")

    # ── admin CRUD ───────────────────────────────────────────
    def test_staff_creates_a_template_with_slots(self):
        response = self._create()
        self.assertEqual(response.status_code, 201, response.data)
        data = _data(response)
        self.assertEqual(data["slug"], "small-hamper")
        self.assertEqual(data["capacity"], 2)
        self.assertEqual(data["box"]["sku"], "BOX-S")
        self.assertEqual(data["box"]["price"], "199.00")
        self.assertEqual(data["holds_text"], "Holds 1 earrings, 1 hair clutcher")

    def test_duplicate_category_rejected(self):
        response = self._create(slots=[
            {"category_id": str(self.earrings.id)},
            {"category_id": str(self.earrings.id)},
        ])
        self.assertEqual(response.status_code, 400)

    def test_template_needs_a_slot(self):
        self.assertEqual(self._create(slots=[]).status_code, 400)

    def test_box_product_can_back_only_one_template(self):
        self.assertEqual(self._create().status_code, 201)
        self.assertEqual(self._create(name="Another").status_code, 400)

    def test_slot_cannot_use_the_box_category(self):
        response = self._create(slots=[{"category_id": str(self.boxes.id)}])
        self.assertEqual(response.status_code, 400)

    def test_update_replaces_slots(self):
        template_id = _data(self._create())["id"]
        response = self.client.patch(
            f"{URL}{template_id}/",
            {"slots": [{"category_id": str(self.earrings.id), "quantity": 2}]},
            format="json",
        )
        self.assertEqual(response.status_code, 200, response.data)
        data = _data(response)
        self.assertEqual(len(data["slots"]), 1)
        self.assertEqual(data["capacity"], 2)

    def test_customer_cannot_create(self):
        shopper = User.objects.create_user(email="s@example.com", password="password123", role="customer")
        self.client.force_authenticate(shopper)
        response = self.client.post(URL, {}, format="json")
        self.assertIn(response.status_code, (401, 403))

    def test_box_options_lists_category_variants_and_marks_used(self):
        self._create()
        response = self.client.get(f"{URL}box-options/", {"category": str(self.boxes.id)})
        self.assertEqual(response.status_code, 200, response.data)
        rows = {row["sku"]: row for row in _data(response)}
        self.assertEqual(set(rows), {"BOX-S", "BOX-M"})
        self.assertEqual(rows["BOX-S"]["used_by"]["name"], "Small Hamper")
        self.assertIsNone(rows["BOX-M"]["used_by"])

    # ── on/off switch ────────────────────────────────────────
    def test_public_list_is_empty_while_switched_off(self):
        self._create()
        self._set_enabled(False)
        self.client.force_authenticate(None)
        self.assertEqual(_rows(self.client.get(URL)), [])

    def test_public_list_shows_active_boxes_when_switched_on(self):
        self._create()
        self._create(box_variant_id=str(self.box_m.id), name="Medium Hamper", is_active=False)
        self._set_enabled(True)
        self.client.force_authenticate(None)
        names = [row["name"] for row in _rows(self.client.get(URL))]
        self.assertEqual(names, ["Small Hamper"])
        self.assertEqual(self.client.get(f"{URL}small-hamper/").status_code, 200)

    # ── delete ───────────────────────────────────────────────
    def test_delete_unused_template(self):
        template_id = _data(self._create())["id"]
        self.assertEqual(self.client.delete(f"{URL}{template_id}/").status_code, 200)
        self.assertFalse(HamperTemplate.objects.filter(id=template_id).exists())

    def test_delete_refused_once_in_a_cart(self):
        template_id = _data(self._create())["id"]
        cart = Cart.objects.create(session_key="guest-1")
        CartHamper.objects.create(cart=cart, template_id=template_id)
        self.assertEqual(self.client.delete(f"{URL}{template_id}/").status_code, 400)


class CartHamperSchemaTests(APITestCase):
    """The relaxed CartItem uniqueness: loose lines stay unique, packed lines may repeat."""

    def setUp(self):
        boxes = Category.all_objects.create(name="Hamper Boxes", slug="hamper-boxes", is_active=True)
        earrings = Category.all_objects.create(name="Earrings", slug="earrings", is_active=True)
        self.box = _variant(boxes, "Small Hamper Box", "BOX-S")
        self.earring = _variant(earrings, "Pearl earring", "EAR-1")
        self.template = HamperTemplate.objects.create(box_variant=self.box, name="Small", slug="small")
        self.cart = Cart.objects.create(session_key="guest-2")

    def _line(self, hamper=None):
        return CartItem.objects.create(
            cart=self.cart, variant=self.earring, quantity=1, unit_price=Decimal("100"), hamper=hamper,
        )

    def test_same_variant_loose_and_in_two_hampers(self):
        self._line()
        self._line(CartHamper.objects.create(cart=self.cart, template=self.template))
        self._line(CartHamper.objects.create(cart=self.cart, template=self.template))
        self.assertEqual(self.cart.items.count(), 3)

    def test_two_loose_lines_for_one_variant_still_rejected(self):
        self._line()
        with self.assertRaises(IntegrityError), transaction.atomic():
            self._line()
