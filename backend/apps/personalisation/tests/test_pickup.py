"""
Store pickup ("Pick up from store" online, "Collect later" at the POS).

What must hold:
  * no shipping charge, no courier — every shipping guard refuses a pickup order;
  * name + phone required, no address needed;
  * ready-for-pickup then collected; collected counts as delivered;
  * the admin switch turns it off;
  * a POS sale with a photo item can't be "carried away".
"""

from decimal import Decimal
from unittest.mock import patch

from django.test import TestCase

from apps.accounts.models import User, UserRole
from apps.cart.services import add_item, get_or_create_guest_cart
from apps.features.models import AppSetting
from apps.orders import services as order_services
from apps.orders.models import FulfilmentType, Order, OrderStatus, ShippingApprovalStatus
from apps.pos import order_service, services as pos_services
from apps.pos.models import POSTerminal
from apps.shipping import services as shipping_services
from core.exceptions import ValidationError

from .helpers import keychain_template, link, product

PICKUP_CONTACT = {"full_name": "Asha Rao", "phone": "9876543210"}


class PickupCheckoutTests(TestCase):
    def setUp(self):
        _, (self.v,) = product("Photo Keychain", price="299.00")
        self.cart = get_or_create_guest_cart("sess-pickup")
        add_item(cart=self.cart, variant_id=self.v.id, quantity=1)

    def _place(self, **kw):
        args = dict(cart=self.cart, shipping_address=dict(PICKUP_CONTACT), payment_method="razorpay",
                    guest_checkout=True, fulfilment_type="pickup")
        args.update(kw)
        with patch("apps.invoices.tasks.generate_invoice_task.delay"):
            return order_services.checkout_place_order(**args)

    def test_pickup_order_has_no_shipping_and_no_courier(self):
        order, _ = self._place()
        self.assertEqual(order.fulfilment_type, FulfilmentType.PICKUP)
        self.assertEqual(order.shipping_cost, Decimal("0"))
        self.assertEqual(order.shipping_approval_status, ShippingApprovalStatus.NOT_REQUIRED)
        self.assertFalse(order.needs_courier)
        pre = shipping_services.preflight_validate_order(order)
        self.assertFalse(pre.ok)
        self.assertTrue(any("store" in e for e in pre.errors))

    def test_pickup_needs_name_and_phone(self):
        with self.assertRaises(ValidationError):
            self._place(shipping_address={"full_name": "Asha", "phone": "123"})

    def test_switch_off(self):
        AppSetting.objects.update_or_create(key="checkout_store_pickup_enabled",
                                            defaults={"value": "false", "value_type": "boolean"})
        from django.core.cache import cache

        cache.clear()
        with self.assertRaises(ValidationError):
            self._place()

    def test_ready_then_collected(self):
        order, _ = self._place()
        order_services.mark_paid(order=order)
        order.refresh_from_db()
        self.assertEqual(order.status, OrderStatus.PAID)  # not auto-completed like carry-away
        with self.captureOnCommitCallbacks(execute=True), patch("apps.personalisation.tasks.send_branded_email_task.delay"):
            order = order_services.mark_ready_for_pickup(order=order)
        self.assertIsNotNone(order.ready_for_pickup_at)
        self.assertEqual(order.status, OrderStatus.PROCESSING)
        order = order_services.mark_collected(order=order)
        self.assertEqual(order.status, OrderStatus.DELIVERED)
        self.assertIsNotNone(order.delivered_at)

    def test_approve_shipping_refused(self):
        order, _ = self._place()
        with self.assertRaises(ValidationError):
            shipping_services.approve_order_shipping(order_id=order.id, fulfillment_method="nimbuspost")


class POSCollectLaterTests(TestCase):
    def setUp(self):
        self.staff = User.objects.create_user(email="p@ab.com", password="x", role=UserRole.STAFF)
        self.terminal = POSTerminal.objects.create(code="SHOP-01", name="Shop")
        self.shift = pos_services.open_shift(terminal=self.terminal, staff=self.staff)
        p, (self.photo_v,) = product("Photo Keychain")
        link(p, keychain_template(6))

    def test_photo_item_cannot_be_carried_away(self):
        with self.assertRaises(order_service.POSOrderError) as ctx:
            order_service.create_pos_order(
                items=[{"variant_id": str(self.photo_v.id), "quantity": 1}], shift=self.shift, staff=self.staff,
                fulfilment_type=FulfilmentType.CARRY_AWAY,
            )
        self.assertIn("Collect later", str(ctx.exception))

    def test_collect_later_needs_contact(self):
        with self.assertRaises(order_service.POSOrderError):
            order_service.create_pos_order(
                items=[{"variant_id": str(self.photo_v.id), "quantity": 1}], shift=self.shift, staff=self.staff,
                fulfilment_type=FulfilmentType.PICKUP,
            )

    def test_collect_later_sale(self):
        with patch("apps.invoices.tasks.generate_invoice_task.delay"):
            order = order_service.create_pos_order(
                items=[{"variant_id": str(self.photo_v.id), "quantity": 1}], shift=self.shift, staff=self.staff,
                fulfilment_type=FulfilmentType.PICKUP, contact_name="Asha", contact_phone="9876543210",
            )
        order.refresh_from_db()
        self.assertEqual(order.fulfilment_type, FulfilmentType.PICKUP)
        self.assertEqual(order.shipping_cost, Decimal("0"))
        self.assertEqual(order.shipping_approval_status, ShippingApprovalStatus.NOT_REQUIRED)
