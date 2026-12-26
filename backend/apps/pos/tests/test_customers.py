"""
Tracing a customer by phone, name or email — with or without an account.
"""

from datetime import timedelta
from decimal import Decimal

from django.test import TestCase
from django.utils import timezone
from rest_framework.test import APIClient

from apps.accounts.models import User, UserRole
from apps.orders.models import Order, OrderStatus, PaymentStatus, SalesChannel

from .test_sales_list import make

SEARCH = "/api/v1/pos/customers/search/"
HISTORY = "/api/v1/pos/customers/history/"
LOOKUP = "/api/v1/pos/customers/lookup/"


class CustomerTraceTests(TestCase):
    def setUp(self):
        self.staff = User.objects.create_user(email="s@x.com", password="x", first_name="Anu", role=UserRole.STAFF)
        self.client = APIClient()
        self.client.force_authenticate(self.staff)

    def account(self, **kw):
        kw = {"email": "anita@x.com", "first_name": "Anita", "last_name": "Sahoo", "phone": "+919876501234", **kw}
        return User.objects.create_user(password="x", role=UserRole.CUSTOMER, **kw)

    def find(self, q):
        return self.client.get(SEARCH, {"q": q}).data["results"]

    def history(self, key):
        return self.client.get(HISTORY, {"key": key}).data

    # ── the reported problem ────────────────────────────────

    def test_customer_without_email_is_known_by_phone(self):
        make(contact_name="Meena Das", contact_phone="9812345670", total="698.00")
        make(contact_name="Meena Das", contact_phone="9812345670", total="149.00")
        data = self.client.get(LOOKUP, {"phone": "9812345670"}).data
        self.assertFalse(data["found"])   # still no account, and none is invented
        self.assertEqual((data["history"]["name"], data["history"]["orders"]), ("Meena Das", 2))
        self.assertEqual(Decimal(data["history"]["spent"]), Decimal("847"))
        self.assertFalse(User.objects.filter(role=UserRole.CUSTOMER).exists())

    def test_new_number_has_no_history(self):
        data = self.client.get(LOOKUP, {"phone": "9000000000"}).data
        self.assertEqual((data["found"], data["history"]["orders"]), (False, 0))

    def test_account_lookup_still_works_and_counts_sales_never_linked(self):
        user = self.account()
        make(user=user)
        make(contact_phone="9876501234")
        data = self.client.get(LOOKUP, {"phone": "9876501234"}).data
        self.assertEqual((data["found"], data["customer"]["id"], data["customer"]["orders"]), (True, str(user.id), 1))
        self.assertEqual(data["history"]["orders"], 2)

    # ── search ──────────────────────────────────────────────

    def test_found_by_part_of_phone_name_or_email(self):
        make(contact_name="Meena Das", contact_phone="9812345670")
        user = self.account()
        make(user=user, channel=SalesChannel.ONLINE)
        for q in ("98123", "+91 98123 45670", "meena", "Meena Das"):
            self.assertEqual([p["name"] for p in self.find(q)], ["Meena Das"], q)
        for q in ("98765", "anita sahoo", "anita@x", "SAHOO"):
            self.assertEqual([p["account_id"] for p in self.find(q)], [str(user.id)], q)

    def test_numbers_starting_with_the_digits_come_first(self):
        self.account(phone="+91 98120 00001")
        make(contact_name="Starts", contact_phone="9812345670")
        for i in range(14):
            make(contact_name=f"Middle {i}", contact_phone=f"70981200{i:02d}")
        data = self.client.get(SEARCH, {"q": "9812"}).data
        self.assertEqual({p["phone"] for p in data["results"][:2]}, {"9812345670", "9812000001"})
        self.assertTrue(data["has_more"])
        [person] = self.find("98123")
        self.assertEqual(person["name"], "Starts")

    def test_one_person_not_one_row_per_order(self):
        for name in ("Meena Das", "Meena", "Rahul Das"):
            make(contact_name=name, contact_phone="9812345670")
        [person] = self.find("9812345670")
        self.assertEqual((person["orders"], len(person["other_names"])), (3, 2))

    def test_shop_and_website_orders_come_together(self):
        user = self.account()
        make(user=user, channel=SalesChannel.ONLINE)
        make(contact_name="Anita", contact_phone="9876501234")
        make(channel=SalesChannel.ONLINE, guest_email="g@x.com",
             shipping_address={"full_name": "Anita S", "phone": "098765-01234"})
        [person] = self.find("98765")
        data = self.history(person["key"])
        self.assertEqual(data["customer"]["orders"], 3)
        self.assertEqual({r["channel"] for r in data["results"]}, {"pos", "online"})
        self.assertEqual(data["results"][0]["items"][0]["name"], "Jhumka")

    def test_email_only_and_name_only_sales(self):
        make(guest_email="Ravi@x.com")
        make(contact_name="Walk In Lady")
        self.assertEqual(self.find("ravi@x")[0]["key"], "e:ravi@x.com")
        [person] = self.find("walk in")
        self.assertEqual(len(self.history(person["key"])["results"]), 1)

    def test_account_with_no_orders_yet(self):
        self.account(phone="")
        [person] = self.find("anita")
        self.assertTrue(person["key"].startswith("u:"))
        self.assertEqual((person["orders"], person["last_order"]), (0, None))

    def test_cancelled_shown_but_not_counted_and_drafts_never(self):
        make(contact_phone="9812345670", total="100.00")
        make(contact_phone="9812345670", status=OrderStatus.CANCELLED)
        make(contact_phone="9812345670", status=OrderStatus.DRAFT)
        data = self.history("p:9812345670")
        self.assertEqual((data["customer"]["orders"], Decimal(data["customer"]["spent"])), (1, Decimal("100")))
        self.assertEqual(len(data["results"]), 2)

    def test_two_accounts_on_one_number_are_not_guessed_between(self):
        self.account()
        self.account(email="b@x.com", first_name="Bina", phone="9876501234")
        [person] = self.find("9876501234")
        self.assertIsNone(person["account_id"])

    def test_history_pages(self):
        for i in range(23):
            o = make(contact_phone="9812345670")
            Order.objects.filter(pk=o.pk).update(created_at=timezone.now() - timedelta(days=i))
        first = self.history("p:9812345670")
        rest = self.client.get(HISTORY, {"key": "p:9812345670", "offset": 20}).data
        self.assertEqual((len(first["results"]), first["has_more"], len(rest["results"]), rest["has_more"]),
                         (20, True, 3, False))

    def test_short_or_bad_input(self):
        self.assertEqual(self.find("ab"), [])
        for key in ("", "u:nope", "p:12", "zz"):
            self.assertEqual(self.client.get(HISTORY, {"key": key}).status_code, 400, key)
        self.assertEqual(self.find("(98"), [])

    def test_staff_only(self):
        self.client.force_authenticate(self.account())
        for url in (SEARCH, HISTORY):
            self.assertEqual(self.client.get(url, {"q": "meena", "key": "p:9812345670"}).status_code, 403)
