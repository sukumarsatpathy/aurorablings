"""
Held bills: a cart put aside while the till serves someone else.

Pinned here: holding touches neither stock nor orders, a bill can be opened on
one till only, a retried request does no harm, a held bill sells like any other
cart, and it never blocks the shift close.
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
from apps.pos import order_service, services
from apps.pos.models import POSHeldBill

from .test_bookings import BookingFixture

URL = "/api/v1/pos/held-bills/"


class HeldBillTests(BookingFixture):
    def setUp(self):
        super().setUp()
        self.client = APIClient()
        self.client.force_authenticate(self.staff)

    def body(self, quantity=2, **extra):
        return {
            "id": str(uuid.uuid4()), "label": "Red saree", "subtotal": "1800.00",
            "terminal": str(self.terminal.id),
            "data": {
                "lines": [{
                    "variant_id": str(self.variant.id), "quantity": quantity,
                    "price": "900.00", "price_reason": "bulk_purchase",
                }],
                "hampers": [],
                "customer": {"name": "Asha", "phone": "9999999999", "email": "", "createAccount": False,
                             "dateOfBirth": None, "id": None},
                "fulfilment": "carry_away",
            },
            **extra,
        }

    def hold(self, **kw):
        response = self.client.post(URL, self.body(**kw), format="json")
        self.assertEqual(response.status_code, 201, response.data)
        return response.data

    def open(self, bill_id, key=None):
        return self.client.post(f"{URL}{bill_id}/open/", {"claim_key": key or str(uuid.uuid4())}, format="json")

    def test_holding_reserves_nothing_and_creates_no_order(self):
        self.hold()
        stock = WarehouseStock.objects.get(variant=self.variant)
        self.assertEqual((stock.reserved, stock.available), (0, 10))
        self.assertFalse(Order.objects.exists())

    def test_the_bill_comes_back_as_it_was_held(self):
        self.hold()
        [row] = self.client.get(URL).data
        self.assertEqual((row["label"], row["item_count"], row["terminal"]), ("Red saree", 2, "SHOP-01"))
        line = row["data"]["lines"][0]
        self.assertEqual(
            (line["variant_id"], line["quantity"], line["price"], line["price_reason"]),
            (str(self.variant.id), 2, "900.00", "bulk_purchase"),
        )
        self.assertEqual(row["data"]["customer"]["phone"], "9999999999")

    def test_only_one_till_can_open_it_but_a_retry_is_fine(self):
        bill = self.hold()
        key = str(uuid.uuid4())
        self.assertEqual(self.open(bill["id"], key).status_code, 200)
        self.assertEqual(self.open(bill["id"], key).status_code, 200)
        self.assertEqual(self.open(bill["id"]).status_code, 409)
        self.assertEqual(self.client.get(URL).data, [])

    def test_holding_twice_with_one_id_makes_one_bill(self):
        body = self.body()
        for _ in range(2):
            self.assertEqual(self.client.post(URL, body, format="json").status_code, 201)
        self.assertEqual(POSHeldBill.objects.count(), 1)

    def test_discarded_bill_cannot_be_opened(self):
        bill = self.hold()
        self.assertEqual(self.client.post(f"{URL}{bill['id']}/discard/", {}, format="json").status_code, 200)
        self.assertEqual(self.open(bill["id"]).status_code, 409)

    def test_empty_or_malformed_bills_are_refused(self):
        empty = self.body()
        empty["data"]["lines"] = []
        self.assertEqual(self.client.post(URL, empty, format="json").status_code, 400)
        bad = self.body()
        bad["data"]["lines"] = [{"quantity": 1}]
        self.assertEqual(self.client.post(URL, bad, format="json").status_code, 400)

    def test_customers_and_strangers_are_kept_out(self):
        bill = self.hold()
        shopper = User.objects.create_user(email="c@example.com", password="x", role=UserRole.CUSTOMER)
        self.client.force_authenticate(shopper)
        self.assertEqual(self.client.get(URL).status_code, 403)
        self.assertEqual(self.open(bill["id"]).status_code, 403)
        self.client.force_authenticate(None)
        self.assertEqual(self.client.get(URL).status_code, 401)

    def test_two_customers_at_once(self):
        """Asha's bill is held, someone else buys, then Asha adds a piece and pays."""
        held = self.hold(quantity=1)
        other = self.sale(quantity=3)
        services.take_cash_tender(order=other, shift=self.shift, staff=self.staff, amount_applied=other.grand_total)

        data = self.open(held["id"]).data["data"]
        line = data["lines"][0]
        asha = order_service.create_pos_order(
            items=[{**line, "quantity": line["quantity"] + 1}], shift=self.shift, staff=self.staff,
            contact_name=data["customer"]["name"], contact_phone=data["customer"]["phone"],
        )
        self.assertEqual(asha.grand_total, Decimal("1800.00"))
        self.assertNotEqual(asha.order_number, other.order_number)
        self.assertEqual(WarehouseStock.objects.get(variant=self.variant).available, 5)

    def test_an_unpaid_sale_goes_back_to_a_bill_and_frees_its_stock(self):
        order = self.sale(quantity=4)
        response = self.client.post(f"/api/v1/pos/orders/{order.id}/void/", {"reason": "held for later"}, format="json")
        self.assertEqual(response.status_code, 200)
        self.hold(quantity=4)
        order.refresh_from_db()
        self.assertEqual(order.status, OrderStatus.CANCELLED)
        self.assertEqual(WarehouseStock.objects.get(variant=self.variant).available, 10)

    def test_part_paid_sale_can_be_left_and_finished_later(self):
        first = self.advance(self.sale(quantity=2), "500.00")
        other = self.sale()
        services.take_cash_tender(order=other, shift=self.shift, staff=self.staff, amount_applied=other.grand_total)

        [row] = self.client.get("/api/v1/pos/orders/part-paid/").data
        self.assertEqual((row["id"], row["balance_due"]), (str(first.id), "1500.00"))
        services.take_upi_tender(
            order=first, shift=self.shift, staff=self.staff, provider="phonepe", reference="4321",
        )
        first.refresh_from_db()
        self.assertEqual(first.payment_status, PaymentStatus.PAID)
        self.assertEqual(tender_service.balance_due(first), Decimal("0.00"))

    def test_shift_closes_with_a_bill_held(self):
        self.hold()
        closed = services.close_shift(shift=self.shift, staff=self.staff, counted_cash=Decimal("0"))
        self.assertFalse(closed.is_open)
        self.assertEqual(len(self.client.get(URL).data), 1)

    def test_old_closed_bills_are_removed_and_waiting_ones_kept(self):
        old, waiting = self.hold(), self.hold()
        self.open(old["id"])
        long_ago = timezone.now() - timedelta(days=31)
        POSHeldBill.objects.filter(pk=old["id"]).update(closed_at=long_ago)
        POSHeldBill.objects.filter(pk=waiting["id"]).update(created_at=long_ago)
        self.hold()
        self.assertFalse(POSHeldBill.objects.filter(pk=old["id"]).exists())
        self.assertTrue(POSHeldBill.objects.filter(pk=waiting["id"]).exists())
