"""
Advance bookings: an advance now, the balance on a due date (decided 2026-12-21).

Pinned here: any advance up to the total, a due date that isn't past, the shift
close no longer blocked by bookings (but still by ordinary part-paid sales),
the balance landing in the drawer of the shift it was taken on, forfeiting on
cancel (no refund, stock released, closed shifts untouched), and nothing
handed to a courier while a balance is owed.
"""

from datetime import timedelta
from decimal import Decimal

from django.core.cache import cache
from django.test import TestCase
from django.utils import timezone
from rest_framework.test import APIClient

from apps.accounts.models import User, UserRole
from apps.catalog.models import Category, Product, ProductVariant
from apps.features.models import AppSetting
from apps.inventory.models import Warehouse, WarehouseStock
from apps.orders.models import FulfilmentType, OrderStatus, PaymentStatus
from apps.payments import tender_service
from apps.payments.models import TenderStatus
from apps.pos import bookings, collection_service, order_service, services
from apps.pos.models import POSBooking, POSTerminal


class BookingFixture(TestCase):
    def setUp(self):
        cache.clear()
        self.staff = User.objects.create_user(
            email="priya@aurorablings.com", password="x", first_name="P", last_name="S", role=UserRole.STAFF,
        )
        self.terminal = POSTerminal.objects.create(code="SHOP-01", name="Shop")
        self.shift = services.open_shift(terminal=self.terminal, staff=self.staff, opening_float=Decimal("0"))
        warehouse = Warehouse.objects.create(name="Puri", code="puri", is_active=True, is_default=True)
        category = Category.objects.create(name="Earrings", slug="earrings")
        product = Product.objects.create(name="Pearl Drop", slug="pearl-drop", category=category, is_active=True)
        self.variant = ProductVariant.objects.create(
            product=product, sku="EAR-1", price=Decimal("1000.00"), stock_quantity=0, is_active=True, is_default=True,
        )
        WarehouseStock.objects.create(variant=self.variant, warehouse=warehouse, on_hand=10, reserved=0, available=10)
        self.tomorrow = timezone.localdate() + timedelta(days=1)

    def sale(self, quantity=1, fulfilment=FulfilmentType.CARRY_AWAY, **extra):
        return order_service.create_pos_order(
            items=[{"variant_id": str(self.variant.id), "quantity": quantity}],
            shift=self.shift, staff=self.staff, fulfilment_type=fulfilment, **extra,
        )

    def advance(self, order, amount="300.00", shift=None):
        services.take_cash_tender(
            order=order, shift=shift or self.shift, staff=self.staff, amount_applied=Decimal(amount),
        )
        order.refresh_from_db()
        return order

    def book(self, order, due=None, note=""):
        return bookings.book_order(
            order=order, shift=self.shift, staff=self.staff, due_date=due or self.tomorrow, note=note,
        )

    def reserved(self):
        return WarehouseStock.objects.get(variant=self.variant).reserved


class BookOrderTests(BookingFixture):
    def test_advance_then_book(self):
        order = self.advance(self.sale())
        booking = self.book(order, note="Pickup Saturday")
        self.assertEqual(order.payment_status, PaymentStatus.PARTIALLY_PAID)
        self.assertEqual(booking.advance_amount, Decimal("300.00"))
        data = bookings.serialise(booking)
        self.assertEqual(data["state"], "open")
        self.assertEqual(data["balance_due"], "700.00")

    def test_full_amount_as_advance_still_books(self):
        order = self.advance(self.sale(), amount="1000.00")
        booking = self.book(order)
        self.assertEqual(bookings.booking_state(booking), "settled")

    def test_needs_money_paid_and_a_future_date(self):
        order = self.sale()
        with self.assertRaises(bookings.BookingError):
            self.book(order)
        self.advance(order)
        with self.assertRaises(bookings.BookingError):
            self.book(order, due=timezone.localdate() - timedelta(days=1))
        self.book(order, due=timezone.localdate())   # today is fine
        with self.assertRaises(bookings.BookingError):
            self.book(order)                          # only once

    def test_list_open_and_overdue(self):
        open_one = self.book(self.advance(self.sale()))
        late = self.book(self.advance(self.sale()))
        POSBooking.objects.filter(pk=late.pk).update(due_date=timezone.localdate() - timedelta(days=2))
        self.assertEqual({b.pk for b in bookings.list_bookings(state="open")}, {open_one.pk, late.pk})
        self.assertEqual([b.pk for b in bookings.list_bookings(state="overdue")], [late.pk])


class ShiftTests(BookingFixture):
    def test_bookings_do_not_block_close_but_ordinary_part_paid_does(self):
        self.book(self.advance(self.sale()))
        self.assertEqual(list(services.open_part_paid_orders(self.shift)), [])
        abandoned = self.advance(self.sale(), amount="100.00")
        self.assertEqual(list(services.open_part_paid_orders(self.shift)), [abandoned])
        with self.assertRaises(services.ShiftError):
            services.close_shift(shift=self.shift, staff=self.staff, counted_cash=Decimal("400"))

    def test_balance_lands_in_the_shift_it_was_taken_on(self):
        order = self.advance(self.sale())
        self.book(order)
        services.close_shift(shift=self.shift, staff=self.staff, counted_cash=Decimal("300"))
        self.shift.refresh_from_db()
        self.assertEqual(self.shift.variance, Decimal("0.00"))

        day_two = services.open_shift(terminal=self.terminal, staff=self.staff, opening_float=Decimal("0"))
        services.take_cash_tender(order=order, shift=day_two, staff=self.staff, amount_applied=Decimal("700.00"))
        order.refresh_from_db()
        self.assertEqual(order.payment_status, PaymentStatus.PAID)
        self.assertEqual(services.cash_taken(day_two), Decimal("700.00"))
        self.assertEqual(services.cash_taken(self.shift), Decimal("300.00"))
        self.assertEqual(order.pos_shift_id, self.shift.id)   # never re-stamped
        self.assertEqual(bookings.booking_state(order.pos_booking), "settled")

    def test_shift_summary_reports_bookings(self):
        self.book(self.advance(self.sale(), amount="250.00"))
        summary = services.shift_summary(self.shift)
        self.assertEqual(summary["bookings"]["booked_count"], 1)
        self.assertEqual(summary["bookings"]["advances_booked"], "250.00")
        self.assertEqual(summary["bookings"]["booking_payments"], "250.00")


class CancelTests(BookingFixture):
    def test_cancel_forfeits_advance_and_releases_stock(self):
        order = self.advance(self.sale(quantity=2))
        booking = self.book(order)
        self.assertEqual(self.reserved(), 2)
        booking = bookings.cancel_booking(booking=booking, staff=self.staff, reason="Customer did not return")
        order.refresh_from_db()
        self.assertEqual(order.status, OrderStatus.CANCELLED)
        self.assertEqual(self.reserved(), 0)
        self.assertEqual(order.tenders.filter(status=TenderStatus.CAPTURED).count(), 1)   # not refunded
        self.assertEqual(services.cash_taken(self.shift), Decimal("300.00"))               # drawer unchanged
        self.assertEqual(list(services.open_part_paid_orders(self.shift)), [])             # doesn't block close
        self.assertEqual(bookings.booking_state(booking), "cancelled")

    def test_cancel_needs_reason_and_not_when_fully_paid(self):
        booking = self.book(self.advance(self.sale()))
        with self.assertRaises(bookings.BookingError):
            bookings.cancel_booking(booking=booking, staff=self.staff, reason=" ")
        services.take_cash_tender(order=booking.order, shift=self.shift, staff=self.staff,
                                  amount_applied=Decimal("700.00"))
        with self.assertRaises(bookings.BookingError):
            bookings.cancel_booking(booking=booking, staff=self.staff, reason="changed mind")


class PartialAmountTests(BookingFixture):
    def test_manual_upi_advance_less_than_balance(self):
        order = self.sale()
        tender = services.take_upi_tender(order=order, shift=self.shift, staff=self.staff,
                                          reference="1234", provider="paytm", amount=Decimal("400"))
        self.assertEqual(tender.amount_applied, Decimal("400.00"))
        self.assertEqual(tender_service.balance_due(order), Decimal("600.00"))
        with self.assertRaises(services.ShiftError):
            services.take_upi_tender(order=order, shift=self.shift, staff=self.staff,
                                     reference="5678", provider="paytm", amount=Decimal("601"))
        tender = services.take_upi_tender(order=order, shift=self.shift, staff=self.staff,
                                          reference="9999", provider="phonepe")   # default: the whole balance
        self.assertEqual(tender.amount_applied, Decimal("600.00"))

    def test_qr_for_an_advance(self):
        AppSetting.objects.update_or_create(key="pos_upi_provider", defaults={"value": "paytm", "value_type": "string"})
        cache.clear()
        order = self.sale()
        payload = collection_service.create_upi_collection(order=order, staff=self.staff, shift=self.shift,
                                                           amount="250")
        self.assertEqual(payload["amount"], "250.00")
        with self.assertRaises(collection_service.CollectionError):
            collection_service.create_upi_collection(order=order, staff=self.staff, shift=self.shift, amount="5000")


class HandoverTests(BookingFixture):
    def test_courier_refused_while_balance_due(self):
        from apps.shipping.services import approve_order_shipping
        from core.exceptions import ValidationError

        order = self.sale(fulfilment=FulfilmentType.SHIP, shipping_address={
            "full_name": "Asha Rao", "phone": "9876543210", "line1": "1 Janpath",
            "city": "Puri", "state": "Odisha", "state_code": "OD", "pincode": "752002",
        })
        self.book(self.advance(order))
        with self.assertRaises(ValidationError):
            approve_order_shipping(order_id=str(order.id), fulfillment_method="local_delivery")

    def test_receipt_shows_the_booking(self):
        from apps.pos.receipts import build_receipt

        order = self.advance(self.sale())
        self.book(order)
        receipt = build_receipt(order)
        self.assertEqual(receipt["booking"]["advance"], "300.00")
        self.assertEqual(receipt["booking"]["balance"], "700.00")
        self.assertEqual(receipt["balance_due"], "700.00")


class BookingApiTests(BookingFixture):
    def setUp(self):
        super().setUp()
        self.client = APIClient()
        self.client.force_authenticate(self.staff)

    def test_book_list_cancel(self):
        order = self.advance(self.sale())
        r = self.client.post(f"/api/v1/pos/orders/{order.id}/book/", {
            "shift": str(self.shift.id), "due_date": self.tomorrow.isoformat(), "note": "Hamper for Diwali",
        }, format="json")
        self.assertEqual(r.status_code, 201, r.data)
        booking_id = r.data["id"]

        state = self.client.get(f"/api/v1/pos/orders/{order.id}/payment-state/").data
        self.assertEqual(state["booking"]["note"], "Hamper for Diwali")

        rows = self.client.get("/api/v1/pos/bookings/?state=open").data
        self.assertEqual([row["order_number"] for row in rows], [order.order_number])

        r = self.client.post(f"/api/v1/pos/bookings/{booking_id}/cancel/", {"reason": "no show"}, format="json")
        self.assertEqual(r.status_code, 200, r.data)
        self.assertEqual(r.data["state"], "cancelled")

    def test_admin_order_list_filters_bookings(self):
        admin = User.objects.create_user(email="owner@aurorablings.com", password="x", role="admin")
        self.client.force_authenticate(admin)
        booked = self.advance(self.sale())
        self.book(booked)
        self.sale()   # an ordinary order
        r = self.client.get("/api/v1/orders/admin/", {"booking": "open"})
        rows = r.data.get("data", r.data)
        self.assertEqual([row["order_number"] for row in rows], [booked.order_number])
        self.assertEqual(rows[0]["booking"]["balance_due"], "700.00")


class ReminderTests(BookingFixture):
    def _booking(self, due_in_days, email="asha@example.com"):
        order = self.advance(self.sale(contact_email=email, contact_name="Asha"))
        booking = self.book(order, due=timezone.localdate() + timedelta(days=max(due_in_days, 0)))
        if due_in_days < 0:
            POSBooking.objects.filter(pk=booking.pk).update(due_date=timezone.localdate() + timedelta(days=due_in_days))
        booking.refresh_from_db()
        return booking

    def _run(self, today=None):
        from unittest.mock import patch
        from apps.pos import reminders

        with patch("apps.personalisation.tasks.send_branded_email_task", return_value=True) as send:
            result = reminders.send_booking_reminders(today=today)
        return result, send

    def test_before_due_and_overdue_each_sent_once(self):
        booking = self._booking(2)
        result, send = self._run()
        self.assertEqual(result["sent"], 1)
        self.assertEqual(send.call_args.kwargs["context"]["stage"], "before")
        self.assertEqual(send.call_args.kwargs["context"]["balance_due"], "700.00")
        self.assertEqual(send.call_args.kwargs["recipient"], "asha@example.com")
        self.assertEqual(self._run()[0]["sent"], 0)                                   # not again

        due_day = booking.due_date
        self.assertEqual(self._run(today=due_day)[1].call_args.kwargs["context"]["stage"], "due")
        late = self._run(today=due_day + timedelta(days=1))[1]
        self.assertEqual(late.call_args.kwargs["context"]["stage"], "overdue")
        self.assertEqual(self._run(today=due_day + timedelta(days=5))[0]["sent"], 0)   # once only

    def test_one_email_per_run_marks_earlier_stages(self):
        booking = self._booking(0)
        result, send = self._run()
        self.assertEqual(result["sent"], 1)
        self.assertEqual(send.call_args.kwargs["context"]["stage"], "due")
        booking.refresh_from_db()
        self.assertIsNotNone(booking.reminder_before_sent_at)

    def test_no_email_paid_or_cancelled_are_skipped(self):
        self._booking(1, email="")
        paid = self._booking(1)
        services.take_cash_tender(order=paid.order, shift=self.shift, staff=self.staff, amount_applied=Decimal("700"))
        cancelled = self._booking(1)
        bookings.cancel_booking(booking=cancelled, staff=self.staff, reason="no show")
        result, send = self._run()
        self.assertEqual(result["sent"], 0)
        self.assertEqual(result["skipped_no_email"], 1)
        send.assert_not_called()

    def test_switch_off(self):
        self._booking(1)
        AppSetting.objects.update_or_create(
            key="booking_reminders_enabled", defaults={"value": "false", "value_type": "boolean"},
        )
        cache.clear()
        result, send = self._run()
        self.assertTrue(result.get("disabled"))
        send.assert_not_called()

    def test_email_renders(self):
        from django.template.loader import render_to_string

        html = render_to_string("emails/booking_balance_reminder.html", {
            # The shared base template expects branding (send_branded_email_task supplies it).
            "branding_logo_url": "https://aurorablings.com/logo.png", "logo_url": "https://aurorablings.com/logo.png",
            "customer_name": "Asha", "order_number": "AB-1", "stage": "due", "due_date": "21 Dec 2026",
            "grand_total": "1000.00", "amount_paid": "300.00", "balance_due": "700.00", "hamper_count": 1,
        })
        self.assertIn("Rs 700.00", html)
        self.assertIn("due today", html)
