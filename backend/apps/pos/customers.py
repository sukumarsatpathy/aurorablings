"""
pos.customers
~~~~~~~~~~~~~

Who has bought here before, and what.

Most counter customers give a phone number and no email, so they never get an
account: their name and number live on the orders. Looking only at accounts
therefore calls a regular a stranger. This looks at both.

A person is named by a key: ``p:<10 digits>`` whenever a phone number is known
(accounts and orders with that number belong together), else ``u:<account id>``,
``e:<email>``, or ``n:<name>`` for a sale that has nothing but a name.
Read-only.
"""

from __future__ import annotations

import re
import uuid

from django.db.models import Count, Q, Sum, Value
from django.db.models.functions import Concat

from apps.accounts.customer_linking import phone_digits
from apps.accounts.models import User, UserRole
from apps.orders.models import Order, OrderStatus, PaymentStatus

MIN_QUERY = 3
MAX_PEOPLE = 12
#: How many matching orders are read to find those people.
SCAN_ORDERS = 300

PAID = [PaymentStatus.PAID, PaymentStatus.PARTIALLY_REFUNDED]


class UnknownCustomer(Exception):
    pass


def _phone_pattern(digits: str, *, whole: bool) -> str:
    """Digits in order, whatever spaces, dashes or prefix they were typed with."""
    return r"\D*".join(digits) + (r"\D*$" if whole else "")


def _full_phone(raw) -> str:
    digits = phone_digits(raw)
    return digits if len(digits) == 10 else ""


def _orders():
    return Order.objects.exclude(status=OrderStatus.DRAFT)


def _accounts():
    return User.objects.filter(role=UserRole.CUSTOMER)


def _accounts_with(phone: str):
    return _accounts().filter(phone__regex=_phone_pattern(phone, whole=True))


def phone_key(phone: str) -> str:
    return f"p:{phone_digits(phone)}"


def _account_key(user) -> str:
    phone = _full_phone(user.phone)
    return f"p:{phone}" if phone else f"u:{user.pk}"


def _order_key(order) -> str:
    ship = order.shipping_address or {}
    user = order.user if order.user_id else None
    phones = [user.phone if user else "", order.contact_phone, ship.get("phone")]
    for raw in phones:
        phone = _full_phone(raw)
        if phone:
            return f"p:{phone}"
    if user:
        return f"u:{user.pk}"
    if order.guest_email:
        return f"e:{order.guest_email.strip().lower()}"
    name = (order.contact_name or ship.get("full_name") or "").strip()
    return f"n:{name.lower()}" if name else ""


def orders_for(key: str):
    """Every order that belongs to this person, on any channel."""
    kind, _, value = (key or "").partition(":")
    value = value.strip()
    if kind == "p" and len(phone_digits(value)) == 10:
        pattern = _phone_pattern(phone_digits(value), whole=True)
        return _orders().filter(
            Q(user__in=_accounts_with(phone_digits(value)))
            | Q(contact_phone__regex=pattern)
            | Q(shipping_address__phone__regex=pattern)
        )
    if kind == "u":
        try:
            return _orders().filter(user_id=uuid.UUID(value))
        except ValueError:
            raise UnknownCustomer("Unknown customer.")
    if kind == "e" and value:
        return _orders().filter(Q(guest_email__iexact=value) | Q(user__email__iexact=value))
    if kind == "n" and value:
        return _orders().filter(user__isnull=True, guest_email="", contact_phone="").filter(
            Q(contact_name__iexact=value) | Q(contact_name="", shipping_address__full_name__iexact=value)
        )
    raise UnknownCustomer("Unknown customer.")


def _same_name(a, b) -> bool:
    return " ".join((a or "").split()).casefold() == " ".join((b or "").split()).casefold()


def _name_on(order) -> str:
    return (order.contact_name or (order.user.get_full_name() if order.user_id else "")
            or (order.shipping_address or {}).get("full_name") or "").strip()


def occasion_dates(orders, name: str) -> dict:
    """
    The birthday and anniversary this person gave on past sales.

    ``orders`` newest first; the latest date given wins. Only sales in the same
    name count, because a family often shares one phone number.
    """
    found = {"date_of_birth": None, "anniversary_date": None}
    if not (name or "").strip():
        return found
    for order in orders:
        if _same_name(_name_on(order), name):
            found["date_of_birth"] = found["date_of_birth"] or order.contact_date_of_birth
            found["anniversary_date"] = found["anniversary_date"] or order.contact_anniversary_date
    return found


def earlier_occasion_dates(*, order, name: str) -> dict:
    """Dates given on sales before this one that have no account of their own."""
    phone = _full_phone(order.contact_phone)
    who = Q()
    if phone:
        who |= Q(contact_phone__regex=_phone_pattern(phone, whole=True))
    if order.guest_email:
        who |= Q(guest_email__iexact=order.guest_email)
    if not who:
        return occasion_dates([], name)
    earlier = (
        _orders().filter(who, user__isnull=True).exclude(pk=order.pk)
        .filter(Q(contact_date_of_birth__isnull=False) | Q(contact_anniversary_date__isnull=False))
        .order_by("-created_at")[:50]
    )
    return occasion_dates(earlier, name)


def summary(key: str) -> dict:
    kind, _, value = key.partition(":")
    orders = orders_for(key)
    totals = orders.exclude(status=OrderStatus.CANCELLED).aggregate(
        count=Count("id"), spent=Sum("grand_total", filter=Q(payment_status__in=PAID)),
    )
    recent = list(orders.select_related("user").order_by("-created_at")[:50])

    if kind == "p":
        users = list(_accounts_with(phone_digits(value))[:3])
        if not users:
            # An account that never saved its number, only typed it at checkout.
            users = list({o.user_id: o.user for o in recent if o.user_id and o.user.role == UserRole.CUSTOMER}.values())
    elif kind == "u":
        users = list(_accounts().filter(pk=value))
    else:
        users = []
    user = users[0] if len(users) == 1 else None

    names: dict[str, str] = {}
    if user and user.get_full_name().strip():
        names[user.get_full_name().strip().lower()] = user.get_full_name().strip()
    for o in recent:
        name = _name_on(o)
        if name:
            names.setdefault(name.lower(), name)
    names_list = list(names.values())
    email = user.email if user else next((o.guest_email for o in recent if o.guest_email), "")

    # The account's own dates always win; past sales only fill what it lacks.
    dates = occasion_dates(recent, names_list[0] if names_list else "")
    for field in dates:
        dates[field] = getattr(user, field, None) or dates[field]

    return {
        "key": key,
        "name": names_list[0] if names_list else (email or "No name"),
        # More than one name on a number: a family, or a shared phone.
        "other_names": names_list[1:4],
        "phone": phone_digits(value) if kind == "p" else (user.phone if user else ""),
        "email": email,
        "account_id": str(user.pk) if user else None,
        **{field: value.isoformat() if value else None for field, value in dates.items()},
        "orders": totals["count"] or 0,
        "spent": str(totals["spent"] or 0),
        "last_order": recent[0].created_at if recent else None,
    }


def search(query: str) -> dict:
    """People matching a phone number (any part), a name or an email."""
    query = " ".join((query or "").split())
    if len(query) < MIN_QUERY:
        return {"results": [], "has_more": False}

    digits = re.sub(r"\D", "", query)
    by_phone = bool(digits) and not re.search(r"[^\d\s+()\-]", query)
    if by_phone:
        # 0 98765…, +91 98765… : the last ten digits are the number.
        digits = digits[-10:] if len(digits) > 10 else digits
        if len(digits) < MIN_QUERY:
            return {"results": [], "has_more": False}
        pattern = _phone_pattern(digits, whole=False)
        orders = Q(contact_phone__regex=pattern) | Q(user__phone__regex=pattern) | Q(
            shipping_address__phone__regex=pattern)
        accounts = Q(phone__regex=pattern)
    else:
        orders = (
            Q(contact_name__icontains=query) | Q(guest_email__icontains=query)
            | Q(user__email__icontains=query) | Q(user_full_name__icontains=query)
            | Q(shipping_address__full_name__icontains=query)
        )
        accounts = Q(email__icontains=query) | Q(whole_name__icontains=query)

    keys: dict[str, None] = {}
    matching = (
        _orders()
        .annotate(user_full_name=Concat("user__first_name", Value(" "), "user__last_name"))
        .filter(orders).select_related("user").order_by("-created_at")[:SCAN_ORDERS]
    )
    for order in matching:
        key = _order_key(order)
        if key:
            keys.setdefault(key)
    for user in (
        _accounts().annotate(whole_name=Concat("first_name", Value(" "), "last_name"))
        .filter(accounts).order_by("-date_joined")[:SCAN_ORDERS if by_phone else MAX_PEOPLE + 1]
    ):
        keys.setdefault(_account_key(user))

    found = list(keys)
    if by_phone:
        # Typing a number starts at its beginning, so those come first.
        found.sort(key=lambda key: not key.startswith(f"p:{digits}"))
    return {
        "results": [summary(key) for key in found[:MAX_PEOPLE]],
        "has_more": len(found) > MAX_PEOPLE,
    }
