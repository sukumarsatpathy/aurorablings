"""
The counter's Orders list: find a sale, reprint it, open its invoice.

Read-only. Defaults to today's counter sales; filters by channel, date and a
search; never lists drafts; staff only; counts are not inflated by joins.
"""

from datetime import timedelta
from decimal import Decimal

from django.test import TestCase
from django.utils import timezone
from rest_framework.test import APIClient

from apps.accounts.models import User, UserRole
from apps.orders.models import FulfilmentType, Order, OrderItem, OrderStatus, PaymentStatus, SalesChannel
from apps.payments.models import OrderTender, TenderMethod
from apps.pos.models import POSReceiptPrint

URL = "/api/v1/pos/sales/"


def make(channel=SalesChannel.POS, status=OrderStatus.PAID, total="500.00", **kw):
    o = Order.objects.create(
        channel=channel, status=status, payment_status=PaymentStatus.PAID,
        fulfilment_type=FulfilmentType.CARRY_AWAY if channel == SalesChannel.POS else FulfilmentType.SHIP,
        subtotal=Decimal(total), grand_total=Decimal(total), placed_at=timezone.now(), **kw,
    )
    OrderItem.objects.create(order=o, sku="A", product_name="Jhumka", quantity=2,
                             unit_price=Decimal(total) / 2, line_total=Decimal(total))
    return o


class SalesListTests(TestCase):
    def setUp(self):
        self.staff = User.objects.create_user(email="s@x.com", password="x", first_name="Anu",
                                              last_name="D", role=UserRole.STAFF)
        self.client = APIClient()
        self.client.force_authenticate(self.staff)

    def test_defaults_to_todays_counter_sales(self):
        today = make(contact_name="Priya")
        make(channel=SalesChannel.ONLINE)
        make(status=OrderStatus.DRAFT)
        old = make()
        Order.objects.filter(pk=old.pk).update(created_at=timezone.now() - timedelta(days=3))

        data = self.client.get(URL).data
        self.assertEqual([r["id"] for r in data["results"]], [str(today.id)])
        self.assertEqual(data["count"], 1)
        self.assertEqual(data["paid_total"], "500.00")
        row = data["results"][0]
        self.assertEqual(row["customer_name"], "Priya")
        self.assertIn("token=", row["invoice_url"])

    def test_channel_all_and_online(self):
        make()
        make(channel=SalesChannel.ONLINE)
        self.assertEqual(len(self.client.get(URL, {"channel": "all"}).data["results"]), 2)
        self.assertEqual(self.client.get(URL, {"channel": "online"}).data["results"][0]["channel"], "online")

    def test_search_spans_all_days(self):
        o = make(contact_phone="9876543210")
        Order.objects.filter(pk=o.pk).update(created_at=timezone.now() - timedelta(days=10))
        self.assertEqual(len(self.client.get(URL, {"q": "98765"}).data["results"]), 1)
        self.assertEqual(len(self.client.get(URL, {"q": "nobody"}).data["results"]), 0)

    def test_specific_date_and_bad_date(self):
        o = make()
        Order.objects.filter(pk=o.pk).update(created_at=timezone.now() - timedelta(days=1))
        day = timezone.localdate() - timedelta(days=1)
        self.assertEqual(len(self.client.get(URL, {"date": day.isoformat()}).data["results"]), 1)
        self.assertEqual(self.client.get(URL, {"date": "1-2-3"}).status_code, 400)

    def test_counts_not_multiplied(self):
        o = make()
        for n in (1, 2, 3):
            POSReceiptPrint.objects.create(order=o, copy_number=n)
        OrderTender.objects.create(order=o, method=TenderMethod.CASH, amount_applied=Decimal("500"))
        row = self.client.get(URL).data["results"][0]
        self.assertEqual(row["item_qty"], 2)
        self.assertEqual(row["print_count"], 3)
        self.assertEqual(row["tenders"], [{"label": "Cash", "amount": "500.00"}])

    def test_cancelled_listed_but_not_printable_or_counted(self):
        make(status=OrderStatus.CANCELLED)
        data = self.client.get(URL).data
        self.assertFalse(data["results"][0]["printable"])
        self.assertEqual(data["count"], 0)

    def test_staff_only(self):
        self.assertEqual(APIClient().get(URL).status_code, 401)
        cust = User.objects.create_user(email="c@x.com", password="x", first_name="C", last_name="X")
        c = APIClient()
        c.force_authenticate(cust)
        self.assertEqual(c.get(URL).status_code, 403)
