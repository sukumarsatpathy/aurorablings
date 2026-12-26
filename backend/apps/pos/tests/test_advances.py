"""
Open advances: money now, products chosen later (decided 2026-12-26).

Pinned here: an advance is not an order, it comes off the bill when products are
chosen, a smaller bill leaves the rest for next time, the cash counts once (on
the day it was taken), a voided bill gives it back, and it is never refunded.
"""

import uuid
from datetime import timedelta
from decimal import Decimal

from django.utils import timezone
from rest_framework.test import APIClient

from apps.accounts.models import User, UserRole
from apps.inventory.models import WarehouseStock
from apps.orders.models import Order, OrderStatus, PaymentStatus
from apps.payments import tender_service
from apps.payments.models import OrderTender
from apps.pos import advances, receipts, services
from apps.pos.models import POSAdvance

from .test_bookings import BookingFixture

URL = "/api/v1/pos/advances/"


class AdvanceFixture(BookingFixture):
    def setUp(self):
        super().setUp()
        self.client = APIClient()
        self.client.force_authenticate(self.staff)

    def body(self, **extra):
        return {
            "id": str(uuid.uuid4()), "shift": str(self.shift.id), "contact_name": "Asha Das",
            "contact_phone": "9876543210", "amount": "500.00", "method": "cash",
            "expected_date": self.tomorrow.isoformat(), "note": "Birthday hamper", **extra,
        }

    def take(self, **extra):
        response = self.client.post(URL, self.body(**extra), format="json")
        self.assertEqual(response.status_code, 201, response.data)
        return response.data

    def sell(self, advance_id=None, quantity=1, shift=None, **extra):
        return self.client.post("/api/v1/pos/orders/", {
            "items": [{"variant_id": str(self.variant.id), "quantity": quantity}],
            "shift": str((shift or self.shift).id),
            **({"advance": advance_id} if advance_id else {}), **extra,
        }, format="json")

    def sold(self, *args, **kw):
        response = self.sell(*args, **kw)
        self.assertEqual(response.status_code, 201, response.data)
        return Order.objects.get(pk=response.data["order_id"])

    def now(self, advance_id):
        return self.client.get(f"{URL}{advance_id}/").data

    def cancel(self, advance_id, **extra):
        return self.client.post(f"{URL}{advance_id}/cancel/", {"reason": "Not coming", **extra}, format="json")


class TakeAdvanceTests(AdvanceFixture):
    def test_it_is_not_an_order_and_holds_no_stock(self):
        row = self.take()
        self.assertEqual((row["state"], row["remaining"]), ("open", "500.00"))
        self.assertFalse(Order.objects.exists())
        self.assertEqual(self.reserved(), 0)

    def test_a_repeated_request_takes_the_money_once(self):
        body = self.body()
        for _ in range(2):
            self.assertEqual(self.client.post(URL, body, format="json").status_code, 201)
        self.assertEqual(POSAdvance.objects.count(), 1)
        self.assertEqual(services.cash_taken(self.shift), Decimal("500.00"))

    def test_refusals(self):
        yesterday = (timezone.localdate() - timedelta(days=1)).isoformat()
        for extra in (
            {"contact_phone": "123"}, {"contact_name": " x ", "contact_phone": ""}, {"amount": "0"},
            {"expected_date": yesterday}, {"method": "paytm", "upi_reference": "12"}, {"method": "razorpay"},
        ):
            response = self.client.post(URL, self.body(**extra), format="json")
            self.assertIn(response.status_code, (400, 409), extra)
        self.assertFalse(POSAdvance.objects.exists())

    def test_a_closed_shift_takes_nothing(self):
        services.close_shift(shift=self.shift, staff=self.staff, counted_cash=Decimal("0"))
        self.assertEqual(self.client.post(URL, self.body(), format="json").status_code, 409)

    def test_a_full_upi_reference_is_used_once_across_advances_and_sales(self):
        ref = "123456789012"
        self.take(method="paytm", upi_reference=ref)
        again = self.client.post(URL, self.body(method="paytm", upi_reference=ref), format="json")
        self.assertEqual(again.status_code, 409)
        with self.assertRaises(services.ShiftError):
            services.take_upi_tender(order=self.sale(), shift=self.shift, staff=self.staff, reference=ref)

    def test_staff_only(self):
        shopper = User.objects.create_user(
            email="c@x.com", password="x", first_name="C", last_name="D", role=UserRole.CUSTOMER,
        )
        self.client.force_authenticate(shopper)
        self.assertEqual(self.client.get(URL).status_code, 403)


class UseAdvanceTests(AdvanceFixture):
    def test_the_bill_shows_only_the_balance(self):
        advance = self.take()
        order = self.sold(advance["id"], quantity=2)
        self.assertEqual(order.grand_total, Decimal("2000.00"))
        self.assertEqual(tender_service.balance_due(order), Decimal("1500.00"))
        self.assertEqual(order.payment_status, PaymentStatus.PARTIALLY_PAID)
        self.assertEqual((order.contact_name, order.contact_phone), ("Asha Das", "9876543210"))
        state = self.client.get(f"/api/v1/pos/orders/{order.id}/payment-state/").data
        self.assertEqual((state["balance_due"], state["advance"]["used_here"]), ("1500.00", "500.00"))
        self.assertEqual(self.now(advance["id"])["state"], "used")

        services.take_cash_tender(
            order=order, shift=self.shift, staff=self.staff, amount_applied=Decimal("1500.00"),
        )
        order.refresh_from_db()
        self.assertEqual(order.status, OrderStatus.COMPLETED)

    def test_a_smaller_bill_is_paid_and_the_rest_stays(self):
        advance = self.take(amount="1300.00")
        order = self.sold(advance["id"])
        self.assertEqual((order.payment_status, order.status), (PaymentStatus.PAID, OrderStatus.COMPLETED))
        self.assertEqual(WarehouseStock.objects.get(variant=self.variant).on_hand, 9)
        row = self.now(advance["id"])
        self.assertEqual((row["state"], row["used"], row["remaining"]), ("open", "1000.00", "300.00"))
        receipt = receipts.build_receipt(order)
        self.assertEqual(receipt["advance_left"], "300.00")
        self.assertEqual(receipt["payments"][0]["label"], "Advance paid earlier")
        self.assertEqual(receipt["payments"][0]["reference"], advance["number"])

        second = self.sold(advance["id"])
        self.assertEqual(tender_service.balance_due(second), Decimal("700.00"))
        self.assertEqual(self.now(advance["id"])["remaining"], "0.00")
        self.assertEqual(self.sell(advance["id"]).status_code, 409)

    def test_a_refused_advance_leaves_no_sale_behind(self):
        response = self.sell(str(uuid.uuid4()))
        self.assertEqual(response.status_code, 409)
        self.assertFalse(Order.objects.exists())
        self.assertEqual(self.reserved(), 0)

    def test_a_discount_comes_off_before_the_advance(self):
        order = self.sold(
            self.take()["id"], bill_discount={"percent": "10", "reason": "repeat_customer"},
        )
        self.assertEqual(tender_service.balance_due(order), Decimal("400.00"))

    def test_voiding_the_bill_gives_the_advance_back(self):
        advance = self.take()
        order = self.sold(advance["id"])
        services.take_cash_tender(
            order=order, shift=self.shift, staff=self.staff, amount_applied=Decimal("100.00"),
        )
        response = self.client.post(f"/api/v1/pos/orders/{order.id}/void/", {"reason": "Changed mind"}, format="json")
        self.assertEqual(response.status_code, 200, response.data)
        self.assertEqual(response.data["advance_returned"], "500.00")
        self.assertEqual(self.now(advance["id"])["remaining"], "500.00")
        self.assertEqual(self.reserved(), 0)
        self.assertEqual(services.cash_taken(self.shift), Decimal("500.00"))
        self.sold(advance["id"])   # and it can be used again

    def test_the_balance_can_still_be_booked_and_cancelling_that_keeps_the_advance(self):
        advance = self.take()
        order = self.sold(advance["id"])
        booking = self.book(order)
        self.assertEqual(booking.advance_amount, Decimal("500.00"))
        self.assertEqual(list(services.open_part_paid_orders(self.shift)), [])
        self.client.post(f"/api/v1/pos/bookings/{booking.id}/cancel/", {"reason": "No show"}, format="json")
        self.assertEqual(self.now(advance["id"])["remaining"], "0.00")

    def test_sales_without_an_advance_are_unchanged(self):
        order = self.sold()
        self.assertFalse(OrderTender.objects.exists())
        state = self.client.get(f"/api/v1/pos/orders/{order.id}/payment-state/").data
        self.assertIsNone(state["advance"])
        self.assertEqual(receipts.build_receipt(order)["advance_left"], "")


class DrawerTests(AdvanceFixture):
    def test_the_cash_counts_once_on_the_day_it_was_taken(self):
        advance = self.take()
        services.close_shift(shift=self.shift, staff=self.staff, counted_cash=Decimal("500"))
        self.shift.refresh_from_db()
        self.assertEqual(self.shift.variance, Decimal("0.00"))

        day_two = services.open_shift(terminal=self.terminal, staff=self.staff, opening_float=Decimal("0"))
        order = self.sold(advance["id"], shift=day_two)
        services.take_cash_tender(order=order, shift=day_two, staff=self.staff, amount_applied=Decimal("500.00"))
        self.assertEqual(services.cash_taken(day_two), Decimal("500.00"))
        self.assertEqual(services.cash_taken(self.shift), Decimal("500.00"))
        self.assertNotIn("advance", services.shift_summary(day_two)["by_tender"])

    def test_the_summary_lists_advances_apart_from_sales(self):
        self.take()
        upi = self.take(method="phonepe", upi_reference="4321", amount="200.00")
        summary = services.shift_summary(self.shift)
        self.assertEqual(summary["advances"], {
            "count": 2, "total": "700.00", "cash": "500.00", "paytm": "0.00", "phonepe": "200.00",
        })
        self.assertEqual(summary["expected_cash"], "500.00")
        self.assertEqual(summary["by_tender"], {})
        self.assertEqual([r["order_number"] for r in summary["phonepe_upi"]], [upi["number"]])


class CancelAdvanceTests(AdvanceFixture):
    def test_cancelling_keeps_the_unused_part(self):
        advance = self.take(amount="1300.00")
        self.sold(advance["id"])
        self.assertEqual(self.cancel(advance["id"], reason="").status_code, 400)
        response = self.cancel(advance["id"])
        self.assertEqual((response.data["state"], response.data["remaining"]), ("cancelled", "0.00"))
        self.assertEqual(services.cash_taken(self.shift), Decimal("1300.00"))   # no refund
        self.assertEqual(self.sell(advance["id"]).status_code, 409)

    def test_a_void_after_cancelling_returns_only_what_that_bill_used(self):
        advance = self.take(amount="1300.00")
        order = self.sold(advance["id"])
        self.assertEqual(self.cancel(advance["id"]).status_code, 200)
        tender_service.void_tender(tender=order.tenders.get(), reason="test")
        self.assertEqual(self.now(advance["id"])["remaining"], "1000.00")
        self.assertEqual(self.now(advance["id"])["state"], "open")

    def test_a_wrong_entry_is_taken_out_of_the_drawer(self):
        advance = self.take(amount="5000.00")
        self.assertEqual(self.cancel(advance["id"], mistake=True).status_code, 200)
        self.assertEqual(services.cash_taken(self.shift), Decimal("0.00"))
        self.assertEqual(self.sell(advance["id"]).status_code, 409)

    def test_a_used_or_old_entry_is_not_a_mistake(self):
        used = self.take(amount="1300.00")
        self.sold(used["id"])
        self.assertEqual(self.cancel(used["id"], mistake=True).status_code, 409)
        old = self.take()
        services.close_shift(shift=self.shift, staff=self.staff, counted_cash=Decimal("0"))
        self.assertEqual(self.cancel(old["id"], mistake=True).status_code, 409)
        self.assertEqual(self.now(old["id"])["remaining"], "500.00")


class ListTests(AdvanceFixture):
    def test_the_lists(self):
        waiting, late, done, gone = (self.take()["id"] for _ in range(4))
        POSAdvance.objects.filter(pk=late).update(expected_date=timezone.localdate() - timedelta(days=2))
        self.sold(done)
        self.cancel(gone)
        ids = lambda state: [r["id"] for r in self.client.get(URL, {"state": state}).data]
        self.assertEqual(ids("open"), [late, waiting])
        self.assertEqual(ids("overdue"), [late])
        self.assertEqual(ids("used"), [done])
        self.assertEqual(ids("cancelled"), [gone])

    def test_the_slip(self):
        advance = self.take()
        slip = self.client.get(f"{URL}{advance['id']}/slip/").data
        self.assertEqual((slip["amount"], slip["paid_by"], slip["used"]), ("500.00", "Cash", ""))
        self.assertIn("non-refundable", slip["terms"])
