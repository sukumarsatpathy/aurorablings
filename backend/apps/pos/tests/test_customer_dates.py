"""
A birthday or anniversary given at the counter comes back on the next visit,
whether or not the customer has an account.
"""

from datetime import date, timedelta

from django.test import TestCase
from django.utils import timezone
from rest_framework.test import APIClient

from apps.accounts.customer_linking import link_or_create_customer
from apps.accounts.models import User, UserRole
from apps.orders.models import Order
from apps.pos.collection_service import payment_state

from .test_sales_list import make

SEARCH = "/api/v1/pos/customers/search/"
LOOKUP = "/api/v1/pos/customers/lookup/"
PHONE = "9812345670"
BIRTHDAY, WEDDING = date(1994, 5, 17), date(2018, 2, 9)


class CustomerDatesTests(TestCase):
    def setUp(self):
        self.client = APIClient()
        self.client.force_authenticate(User.objects.create_user(email="s@x.com", password="x", role=UserRole.STAFF))

    def sale(self, days_ago=0, name="Meena Das", **kw):
        order = make(contact_name=name, contact_phone=PHONE, **kw)
        Order.objects.filter(pk=order.pk).update(created_at=timezone.now() - timedelta(days=days_ago))
        return order

    def account(self, **kw):
        kw = {"email": "meena@x.com", "first_name": "Meena", "last_name": "Das", "phone": PHONE, **kw}
        return User.objects.create_user(password="x", role=UserRole.CUSTOMER, **kw)

    def lookup(self):
        return self.client.get(LOOKUP, {"phone": PHONE}).data

    def dates(self):
        """(typing the number, finding the customer) - the two must agree."""
        data = self.lookup()
        typed = data.get("customer") or data["history"]
        [found] = self.client.get(SEARCH, {"q": PHONE}).data["results"]
        pairs = [(d["date_of_birth"], d["anniversary_date"]) for d in (typed, found)]
        self.assertEqual(pairs[0], pairs[1])
        return pairs[0]

    def test_no_account(self):
        self.sale(9, contact_date_of_birth=BIRTHDAY, contact_anniversary_date=WEDDING)
        self.sale(1)
        self.assertFalse(self.lookup()["found"])
        self.assertEqual(self.dates(), ("1994-05-17", "2018-02-09"))

    def test_latest_date_given_wins_and_each_date_stands_alone(self):
        self.sale(9, contact_date_of_birth=date(1990, 1, 1), contact_anniversary_date=WEDDING)
        self.sale(5, name=" meena  DAS ", contact_date_of_birth=BIRTHDAY)
        self.assertEqual(self.dates(), ("1994-05-17", "2018-02-09"))

    def test_account_without_dates_uses_the_order(self):
        self.sale(user=self.account(), contact_date_of_birth=BIRTHDAY)
        self.assertEqual(self.dates(), ("1994-05-17", None))

    def test_account_dates_win(self):
        self.sale(user=self.account(date_of_birth=date(1991, 3, 3)), contact_date_of_birth=BIRTHDAY)
        self.assertEqual(self.dates(), ("1991-03-03", None))

    def test_family_on_one_number_do_not_share_a_birthday(self):
        self.sale(9, name="Ravi Das", contact_date_of_birth=BIRTHDAY)
        self.sale(1)
        self.assertEqual(self.dates(), (None, None))
        self.account()
        self.assertEqual(self.dates(), (None, None))

    def test_two_accounts_on_one_number_get_no_guess(self):
        self.sale(name="Ravi Das", contact_date_of_birth=BIRTHDAY)
        self.account()
        self.account(email="b@x.com", first_name="Bina")
        data = self.lookup()
        self.assertIsNone((data.get("customer") or {}).get("date_of_birth"))

    def test_nameless_sale_gives_nothing_away(self):
        self.sale(name="", contact_date_of_birth=BIRTHDAY)
        self.assertEqual(self.dates(), (None, None))

    def test_new_account_takes_dates_from_earlier_sales(self):
        self.sale(20, name="Ravi Das", contact_anniversary_date=date(2001, 1, 1))
        self.sale(9, contact_date_of_birth=BIRTHDAY)
        order = self.sale(guest_email="meena@x.com")
        user = link_or_create_customer(order=order, name="Meena Das", phone=PHONE, email="meena@x.com").user
        user.refresh_from_db()
        self.assertEqual((user.date_of_birth, user.anniversary_date), (BIRTHDAY, None))

    def test_dates_on_this_sale_beat_earlier_ones(self):
        self.sale(9, contact_date_of_birth=date(1990, 1, 1))
        order = self.sale(contact_date_of_birth=BIRTHDAY, guest_email="meena@x.com")
        user = link_or_create_customer(order=order, name="Meena Das", phone=PHONE, email="meena@x.com").user
        self.assertEqual(user.date_of_birth, BIRTHDAY)

    def test_a_date_the_customer_removed_is_not_put_back_by_the_next_sale(self):
        user = self.account()
        self.sale(20, contact_date_of_birth=BIRTHDAY)
        self.sale(9, user=user)
        link_or_create_customer(order=self.sale(), name="Meena Das", phone=PHONE)
        user.refresh_from_db()
        self.assertIsNone(user.date_of_birth)

    def test_reopened_sale_brings_the_dates_back(self):
        state = payment_state(order=self.sale(contact_date_of_birth=BIRTHDAY))
        self.assertEqual((state["contact_date_of_birth"], state["contact_anniversary_date"]), ("1994-05-17", None))
