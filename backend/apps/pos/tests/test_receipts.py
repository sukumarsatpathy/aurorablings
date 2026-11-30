"""
80 mm receipts: counter sales and online orders.

What must hold:
  * the paper adds up: subtotal, discounts, shipping and the total;
  * every tender is printed — a split shows cash and UPI with the UPI ref;
  * counter sales say "handed over"; shipped orders show courier + AWB only
    once one is assigned, otherwise "to be shipped"; never "delivered";
  * not GST-registered: heading is RECEIPT, no tax wording;
  * the first print is the original, later prints are duplicates;
  * drafts and cancelled orders have no receipt;
  * staff only; reading a receipt changes nothing on the order.
"""

from decimal import Decimal

from django.test import TestCase
from django.utils import timezone
from rest_framework.test import APIClient

from apps.accounts.models import User, UserRole
from apps.orders.models import (
    FulfilmentType, Order, OrderItem, OrderStatus, PaymentStatus, SalesChannel,
)
from apps.payments.models import OrderTender, TenderMethod
from apps.pos import receipts
from apps.pos.models import POSReceiptPrint, POSTerminal
from apps.shipping.models import Shipment


def _order(**kw):
    defaults = dict(
        status=OrderStatus.PAID, payment_status=PaymentStatus.PAID,
        subtotal=Decimal("2396.00"), grand_total=Decimal("2276.20"),
        placed_at=timezone.now(), paid_at=timezone.now(),
    )
    defaults.update(kw)
    order = Order.objects.create(**defaults)
    OrderItem.objects.create(order=order, sku="KC-1", product_name="Kundan Choker Set",
                             quantity=1, unit_price=Decimal("1499.00"), line_total=Decimal("1499.00"))
    OrderItem.objects.create(order=order, sku="OJ-2", product_name="Oxidised Jhumka",
                             variant_name="Silver Finish",
                             quantity=2, unit_price=Decimal("349.00"), line_total=Decimal("698.00"))
    OrderItem.objects.create(order=order, sku="PH-3", product_name="Pearl Hair Clip",
                             quantity=1, unit_price=Decimal("199.00"), line_total=Decimal("199.00"))
    return order


class CounterReceiptTests(TestCase):
    def setUp(self):
        self.staff = User.objects.create_user(
            email="anindita@aurorablings.com", password="x", first_name="Anindita", last_name="D",
            role=UserRole.STAFF,
        )
        self.terminal = POSTerminal.objects.create(code="SHOP-01", name="Shop")
        self.order = _order(
            channel=SalesChannel.POS, fulfilment_type=FulfilmentType.CARRY_AWAY,
            pos_terminal=self.terminal, created_by_staff=self.staff,
            manual_discount_amount=Decimal("119.80"), manual_discount_reason="repeat_customer",
            contact_name="Priya S.", contact_phone="9876543321",
        )
        OrderTender.objects.create(order=self.order, method=TenderMethod.CASH,
                                   amount_applied=Decimal("1000.00"),
                                   cash_received=Decimal("1000.00"), change_given=Decimal("0"))
        OrderTender.objects.create(order=self.order, method=TenderMethod.UPI, provider="paytm",
                                   amount_applied=Decimal("1276.20"),
                                   raw={"upi_reference": "T26112713"})

    def test_counter_receipt_content(self):
        r = receipts.build_receipt(self.order)
        self.assertEqual(r["title"], "RECEIPT")
        self.assertEqual(r["number_label"], "Bill No")
        self.assertEqual(r["cashier"], "Anindita")
        self.assertEqual(r["counter"], "Shop")
        self.assertEqual(r["customer"], {"name": "Priya S.", "phone": "+91 98XXX XX321"})
        self.assertEqual(r["item_count"], 3)
        self.assertEqual(r["quantity_total"], 4)
        self.assertEqual(r["lines"][1]["name"], "Oxidised Jhumka - Silver Finish")
        self.assertEqual(r["lines"][1]["amount"], "698.00")
        self.assertEqual(r["subtotal"], "2,396.00")
        self.assertEqual(r["adjustments"], [{"label": "Discount (Repeat customer)", "amount": "-119.80"}])
        self.assertEqual(r["total"], "2,276.20")
        self.assertEqual([p["label"] for p in r["payments"]], ["Paid by Cash", "Paid by UPI (Paytm)"])
        self.assertEqual(r["payments"][0]["cash_received"], "1,000.00")
        self.assertEqual(r["payments"][1]["reference"], "T26112713")
        self.assertEqual(r["balance_due"], "")
        self.assertEqual(r["fulfilment"]["kind"], "handed_over")
        self.assertTrue(r["fulfilment"]["at"])
        self.assertFalse(r["is_duplicate"])

    def test_no_gst_wording(self):
        text = str(receipts.build_receipt(self.order)).lower()
        self.assertNotIn("gst", text)
        self.assertNotIn("tax invoice", text)

    def test_unexplained_difference_is_shown_as_round_off(self):
        self.order.grand_total = Decimal("2276.00")
        self.order.save(update_fields=["grand_total"])
        r = receipts.build_receipt(self.order)
        self.assertIn({"label": "Round off", "amount": "-0.20"}, r["adjustments"])

    def test_first_print_original_then_duplicates(self):
        client = APIClient()
        client.force_authenticate(self.staff)
        url = f"/api/v1/pos/orders/{self.order.id}/receipt/"
        first = client.post(url)
        second = client.post(url)
        self.assertEqual(first.status_code, 200, first.content)
        self.assertEqual(first.data["copy_number"], 1)
        self.assertFalse(first.data["is_duplicate"])
        self.assertEqual(second.data["copy_number"], 2)
        self.assertTrue(second.data["is_duplicate"])
        self.assertEqual(POSReceiptPrint.objects.filter(order=self.order).count(), 2)
        # A preview logs nothing.
        self.assertEqual(client.get(url).status_code, 200)
        self.assertEqual(POSReceiptPrint.objects.filter(order=self.order).count(), 2)

    def test_reading_receipt_does_not_change_order(self):
        before = Order.objects.filter(pk=self.order.pk).values().first()
        receipts.build_receipt(self.order)
        after = Order.objects.filter(pk=self.order.pk).values().first()
        self.assertEqual(before, after)

    def test_customers_cannot_read_receipts(self):
        customer = User.objects.create_user(email="c@x.com", password="x", first_name="C", last_name="X")
        client = APIClient()
        client.force_authenticate(customer)
        self.assertEqual(client.get(f"/api/v1/pos/orders/{self.order.id}/receipt/").status_code, 403)
        self.assertEqual(APIClient().get(f"/api/v1/pos/orders/{self.order.id}/receipt/").status_code, 401)

    def test_cancelled_and_draft_have_no_receipt(self):
        for st in (OrderStatus.CANCELLED, OrderStatus.DRAFT):
            self.order.status = st
            self.order.save(update_fields=["status"])
            with self.assertRaises(receipts.ReceiptError):
                receipts.build_receipt(self.order)
        client = APIClient()
        client.force_authenticate(self.staff)
        resp = client.post(f"/api/v1/pos/orders/{self.order.id}/receipt/")
        self.assertEqual(resp.status_code, 400)
        self.assertEqual(POSReceiptPrint.objects.count(), 0)


class OnlineReceiptTests(TestCase):
    def setUp(self):
        self.order = _order(
            channel=SalesChannel.ONLINE, fulfilment_type=FulfilmentType.SHIP,
            subtotal=Decimal("2396.00"), discount_amount=Decimal("119.80"), coupon_code="INSTA5",
            shipping_cost=Decimal("60.00"), grand_total=Decimal("2336.20"),
            payment_method="razorpay",
            shipping_address={"full_name": "Asha Rao", "phone": "9876543210", "line1": "12 Temple Rd",
                              "city": "Bhubaneswar", "state": "Odisha", "pincode": "751001"},
        )
        OrderTender.objects.create(order=self.order, method=TenderMethod.ONLINE, provider="razorpay",
                                   provider_ref="pay_Pq8abc", amount_applied=Decimal("2336.20"))

    def test_before_courier_assigned(self):
        r = receipts.build_receipt(self.order)
        self.assertEqual(r["title"], "ORDER RECEIPT")
        self.assertEqual(r["number_label"], "Order No")
        self.assertEqual(r["cashier"], "")
        self.assertEqual(r["customer"]["name"], "Asha Rao")
        self.assertEqual(r["fulfilment"], {"kind": "to_be_shipped", "ship_to": "Bhubaneswar, Odisha 751001"})
        self.assertNotIn("12 Temple", str(r))  # only city/state/PIN goes in the parcel
        self.assertEqual(
            r["adjustments"],
            [{"label": "Discount (coupon INSTA5)", "amount": "-119.80"},
             {"label": "Shipping", "amount": "60.00"}],
        )
        self.assertEqual(r["payments"], [{"label": "Paid Online (Razorpay)", "amount": "2,336.20",
                                          "reference": "pay_Pq8abc"}])

    def test_after_courier_assigned(self):
        Shipment.objects.create(order=self.order, provider="nimbuspost", awb_code="1234567890123",
                                courier_name="Delhivery", tracking_url="https://track.example/1234")
        self.order.refresh_from_db()
        f = receipts.build_receipt(self.order)["fulfilment"]
        self.assertEqual(f["kind"], "shipped")
        self.assertEqual(f["courier"], "Delhivery")
        self.assertEqual(f["aggregator"], "NimbusPost")
        self.assertEqual(f["awb"], "1234567890123")
        self.assertNotIn("delivered", str(f).lower())

    def test_shipment_without_awb_is_still_to_be_shipped(self):
        Shipment.objects.create(order=self.order, provider="nimbuspost")
        self.order.refresh_from_db()
        self.assertEqual(receipts.build_receipt(self.order)["fulfilment"]["kind"], "to_be_shipped")

    def test_legacy_order_without_tenders(self):
        OrderTender.objects.filter(order=self.order).delete()
        self.order.payment_reference = "pay_old"
        self.order.save(update_fields=["payment_reference"])
        r = receipts.build_receipt(self.order)
        self.assertEqual(r["payments"][0]["label"], "Paid Online (Razorpay)")
        self.assertEqual(r["payments"][0]["reference"], "pay_old")
        self.assertEqual(r["balance_due"], "")


class MaskPhoneTests(TestCase):
    def test_masks(self):
        self.assertEqual(receipts.mask_phone("+91 98765 43321"), "+91 98XXX XX321")
        self.assertEqual(receipts.mask_phone("12345"), "")
        self.assertEqual(receipts.mask_phone(""), "")


class InvoiceLinkTests(TestCase):
    """The till's A4 / WhatsApp / copy-link buttons need a *signed* invoice link."""

    def test_payment_state_carries_a_working_signed_link(self):
        from apps.pos.collection_service import payment_state

        order = _order(channel=SalesChannel.POS, fulfilment_type=FulfilmentType.CARRY_AWAY)
        url = payment_state(order=order)["invoice_url"]
        self.assertIn(f"/orders/{order.id}/invoice/public/?token=", url)

        from apps.invoices.services.invoice_service import InvoiceService

        token = url.split("token=", 1)[1]
        self.assertTrue(InvoiceService.is_valid_public_download_token(order_id=str(order.id), token=token))
        # The old unsigned URL is exactly what the server refuses.
        self.assertEqual(APIClient().get(f"/api/v1/orders/{order.id}/invoice/public/").status_code, 404)
