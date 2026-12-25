"""
A finished order holds nothing.

Its pieces come off on_hand exactly once and its reservations end COMMITTED,
whichever way the order finishes. A cancelled order gives its stock back.
"""

from decimal import Decimal
from unittest.mock import patch

from django.core.cache import cache
from django.test import TestCase

from apps.accounts.models import User, UserRole
from apps.catalog.models import Category, Product, ProductVariant
from apps.inventory.models import (
    MovementType, ReservationStatus, StockLedger, StockReservation, Warehouse, WarehouseStock,
)
from apps.orders import services as order_services
from apps.orders.models import FulfilmentType, OrderStatus
from apps.pos import order_service, services as pos_services
from apps.pos.models import POSTerminal
from apps.shipping import services as shipping_services
from apps.shipping.models import Shipment, ShipmentStatus
from core.exceptions import ConflictError


class StockCommitTests(TestCase):
    def setUp(self):
        cache.clear()
        for task in (
            "apps.invoices.tasks.generate_invoice_task.delay",
            "apps.notifications.tasks.trigger_event_task.delay",
            "apps.accounts.tasks.link_customer_for_order_task.delay",
        ):
            patcher = patch(task)
            patcher.start()
            self.addCleanup(patcher.stop)

        self.staff = User.objects.create_user(
            email="priya@aurorablings.com", password="x", first_name="P", last_name="S", role=UserRole.STAFF,
        )
        warehouse = Warehouse.objects.create(name="Puri", code="puri", is_active=True, is_default=True)
        category = Category.objects.create(name="Earrings", slug="earrings")
        product = Product.objects.create(name="Pearl Drop", slug="pearl-drop", category=category, is_active=True)
        self.variant = ProductVariant.objects.create(
            product=product, sku="EAR-1", price=Decimal("1000.00"), stock_quantity=0, is_active=True, is_default=True,
        )
        WarehouseStock.objects.create(variant=self.variant, warehouse=warehouse, on_hand=10, reserved=0, available=10)

    def online_order(self, quantity=2):
        return order_services.create_admin_order_from_items(
            items=[{"variant_id": str(self.variant.id), "quantity": quantity}],
            guest_email="asha@example.com", payment_method="razorpay", changed_by=self.staff,
        )

    def ship(self, order):
        order_services.mark_paid(order=order, changed_by=self.staff)
        order_services.transition_order(order=order, new_status=OrderStatus.PROCESSING, changed_by=self.staff)
        return order_services.mark_shipped(order=order, tracking_number="AWB1", changed_by=self.staff)

    def assertStock(self, *, on_hand, reserved):
        stock = WarehouseStock.objects.get(variant=self.variant)
        self.assertEqual(
            (stock.on_hand, stock.reserved, stock.available), (on_hand, reserved, on_hand - reserved),
        )

    def assertHolds(self, order, status):
        """Every reservation of the order has this status, and there is at least one."""
        statuses = set(
            StockReservation.objects.filter(reference_id=str(order.id)).values_list("status", flat=True)
        )
        self.assertEqual(statuses, {status})

    def commits(self, order):
        return StockLedger.objects.filter(
            reference_id=str(order.id), movement_type=MovementType.RESERVATION_COMMIT,
        )

    # ── Counter sale ──────────────────────────────────────────

    def test_a_paid_carry_away_sale_takes_its_stock_off_the_shelf(self):
        """The real till path: ring up, take cash, closed."""
        terminal = POSTerminal.objects.create(code="SHOP-01", name="Shop")
        shift = pos_services.open_shift(terminal=terminal, staff=self.staff, opening_float=Decimal("0"))
        order = order_service.create_pos_order(
            items=[{"variant_id": str(self.variant.id), "quantity": 2}],
            shift=shift, staff=self.staff, fulfilment_type=FulfilmentType.CARRY_AWAY,
        )
        self.assertStock(on_hand=10, reserved=2)

        pos_services.take_cash_tender(
            order=order, shift=shift, staff=self.staff, amount_applied=order.grand_total,
        )

        order.refresh_from_db()
        self.assertEqual(order.status, OrderStatus.COMPLETED)
        self.assertStock(on_hand=8, reserved=0)
        self.assertHolds(order, ReservationStatus.COMMITTED)
        entry = self.commits(order).get()
        self.assertEqual(entry.notes, "Handed over at the counter")
        self.assertEqual(entry.created_by, self.staff)

    # ── Shipped orders ────────────────────────────────────────

    def test_a_shipped_then_completed_order_is_deducted_once(self):
        order = self.ship(self.online_order())
        self.assertStock(on_hand=8, reserved=0)

        order_services.mark_delivered(order=order, changed_by=self.staff)
        self.assertStock(on_hand=8, reserved=0)
        order_services.mark_completed(order=order, changed_by=self.staff)

        self.assertEqual(order.status, OrderStatus.COMPLETED)
        self.assertStock(on_hand=8, reserved=0)
        self.assertHolds(order, ReservationStatus.COMMITTED)
        self.assertEqual(self.commits(order).count(), 1)

    # ── Safety net: an order that got past shipping with its hold open ──

    def shipped_without_commit(self):
        """What a plain transition to SHIPPED (no mark_shipped) leaves behind."""
        order = self.online_order()
        for status in (OrderStatus.PAID, OrderStatus.PROCESSING, OrderStatus.SHIPPED):
            order_services.transition_order(order=order, new_status=status, changed_by=self.staff)
        self.assertStock(on_hand=10, reserved=2)
        return order

    def test_delivery_commits_a_hold_shipping_left_open(self):
        order = self.shipped_without_commit()
        order_services.mark_delivered(order=order, changed_by=self.staff)
        self.assertStock(on_hand=8, reserved=0)
        self.assertHolds(order, ReservationStatus.COMMITTED)

    def test_completion_commits_a_hold_delivery_left_open(self):
        order = self.shipped_without_commit()
        order_services.transition_order(order=order, new_status=OrderStatus.DELIVERED, changed_by=self.staff)
        order_services.mark_completed(order=order, changed_by=self.staff)
        self.assertStock(on_hand=8, reserved=0)
        self.assertHolds(order, ReservationStatus.COMMITTED)

    def test_a_refused_completion_leaves_the_stock_alone(self):
        order = self.online_order()
        with self.assertRaises(ConflictError):
            order_services.mark_completed(order=order, changed_by=self.staff)
        self.assertStock(on_hand=10, reserved=2)
        self.assertHolds(order, ReservationStatus.ACTIVE)

    # ── Courier updates ───────────────────────────────────────

    def courier_update(self, order, status):
        shipment, _ = Shipment.objects.get_or_create(
            order=order, defaults={"provider": "nimbuspost", "awb_code": "AWB1", "courier_name": "BlueDart"},
        )
        shipment.status = status
        shipment.save()
        shipping_services._update_order_for_shipment_status(shipment, source="webhook")
        order.refresh_from_db()

    def paid_online_order(self):
        return order_services.mark_paid(order=self.online_order(), changed_by=self.staff)

    def test_courier_shipped_then_delivered_is_deducted_once(self):
        order = self.paid_online_order()

        self.courier_update(order, ShipmentStatus.IN_TRANSIT)
        self.assertEqual(order.status, OrderStatus.SHIPPED)
        self.assertStock(on_hand=8, reserved=0)

        self.courier_update(order, ShipmentStatus.OUT_FOR_DELIVERY)
        self.courier_update(order, ShipmentStatus.DELIVERED)
        self.assertEqual(order.status, OrderStatus.DELIVERED)
        order_services.mark_completed(order=order, changed_by=self.staff)

        self.assertStock(on_hand=8, reserved=0)
        self.assertHolds(order, ReservationStatus.COMMITTED)
        self.assertEqual(self.commits(order).count(), 1)

    def test_courier_delivered_as_the_first_update_takes_the_stock_off(self):
        order = self.paid_online_order()
        self.courier_update(order, ShipmentStatus.DELIVERED)
        self.assertEqual(order.status, OrderStatus.DELIVERED)
        self.assertStock(on_hand=8, reserved=0)
        self.assertEqual(self.commits(order).count(), 1)

    def test_a_staff_shipped_order_is_not_deducted_again_by_the_courier(self):
        order = self.ship(self.online_order())
        self.courier_update(order, ShipmentStatus.DELIVERED)
        self.assertEqual(order.status, OrderStatus.DELIVERED)
        self.assertStock(on_hand=8, reserved=0)
        self.assertEqual(self.commits(order).count(), 1)

    def test_a_wrong_stock_count_does_not_block_the_courier_status(self):
        order = self.paid_online_order()
        WarehouseStock.objects.filter(variant=self.variant).update(on_hand=1, available=-1)
        self.courier_update(order, ShipmentStatus.IN_TRANSIT)
        self.assertEqual(order.status, OrderStatus.SHIPPED)
        self.assertStock(on_hand=1, reserved=2)
        self.assertHolds(order, ReservationStatus.ACTIVE)

    def test_a_courier_cancellation_before_shipping_releases_the_stock(self):
        order = self.paid_online_order()
        self.courier_update(order, ShipmentStatus.CANCELLED)
        self.assertEqual(order.status, OrderStatus.CANCELLED)
        self.assertStock(on_hand=10, reserved=0)
        self.assertHolds(order, ReservationStatus.RELEASED)

    # ── Store pickup ──────────────────────────────────────────

    def test_a_collected_pickup_takes_its_stock_off_the_shelf(self):
        order = self.online_order()
        order.fulfilment_type = FulfilmentType.PICKUP
        order.save(update_fields=["fulfilment_type"])
        order_services.mark_paid(order=order, changed_by=self.staff)
        order_services.mark_ready_for_pickup(order=order, changed_by=self.staff)
        self.assertStock(on_hand=10, reserved=2)  # waiting in the shop

        order = order_services.mark_collected(order=order, changed_by=self.staff)
        self.assertEqual(order.status, OrderStatus.DELIVERED)
        self.assertStock(on_hand=8, reserved=0)
        order_services.mark_completed(order=order, changed_by=self.staff)

        self.assertStock(on_hand=8, reserved=0)
        self.assertHolds(order, ReservationStatus.COMMITTED)
        self.assertEqual(self.commits(order).count(), 1)

    # ── Cancelled ─────────────────────────────────────────────

    def test_a_cancelled_order_still_releases_its_stock(self):
        order = self.online_order()
        self.assertStock(on_hand=10, reserved=2)

        order_services.cancel_order(order=order, changed_by=self.staff)

        self.assertStock(on_hand=10, reserved=0)
        self.assertHolds(order, ReservationStatus.RELEASED)
        self.assertFalse(self.commits(order).exists())
