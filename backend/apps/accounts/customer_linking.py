"""
accounts.customer_linking
~~~~~~~~~~~~~~~~~~~~~~~~~

Turning a walk-in into a customer record.

Written as one service on purpose: the counter needs it now, and the website's
guest checkout needs exactly the same thing — given contact details and a paid
order, find or create the customer, link the order, and send the right welcome.
Writing it twice is how you end up with two customer lists that disagree.

Two decisions worth knowing before reading the code:

**Phone is the identity, email is optional.** At an Indian jewellery stall almost
every customer has a number and a meaningful minority have no email they check.
So lookup leads with phone, and an absent email is a perfectly good outcome — the
order keeps the name and number and links to no account. That is a sale, not a
failure.

**No password is ever emailed.** The account is created with an unusable password
and the welcome carries a one-time set-password link. Clicking it is also what
proves the address belongs to the customer — and staff *will* mistype an address
at a busy counter. With a link, a typo is a bounce; with a password in the mail,
a typo is working credentials to a stranger's purchase history.
"""

from __future__ import annotations

import re
import secrets
from datetime import timedelta

import structlog
from django.db import transaction
from django.db.models import Q
from django.utils import timezone

from apps.accounts.models import User, UserRole
from apps.accounts.services import _hash_token

logger = structlog.get_logger(__name__)

#: Longer than a password reset: a welcome is often read the next morning, or
#: after a weekend, and an expired link on first contact is a bad introduction.
WELCOME_TOKEN_EXPIRY_DAYS = 7


class CustomerLinkResult:
    """What happened, in terms the caller can act on."""

    def __init__(self, user=None, created=False, conflict=False, reason=""):
        self.user = user
        self.created = created
        self.conflict = conflict
        self.reason = reason

    def __repr__(self):  # pragma: no cover - debugging aid
        return f"<CustomerLinkResult created={self.created} conflict={self.conflict} {self.reason}>"


def phone_digits(raw: str) -> str:
    """Last ten digits — the part that actually identifies an Indian number."""
    digits = re.sub(r"\D", "", str(raw or ""))
    return digits[-10:] if len(digits) >= 10 else digits


def phone_query(raw: str) -> Q:
    """
    Match a number against however it happens to be stored.

    ``User.phone`` is a free-text CharField with no normalisation anywhere in the
    codebase, so the same customer may be on file as ``9876543210``,
    ``+91 98765 43210``, ``09876543210`` or ``+919876543210``. An exact match
    finds one of those and misses the rest, which at a counter looks exactly like
    "the customer isn't in the system" — so staff create a duplicate.

    This matches the common shapes directly and falls back to a suffix match,
    which catches anything with a prefix but no internal spacing. Numbers stored
    with spaces or dashes *inside* them still need the normalisation command to
    be found; see ``normalize_customer_phones``.
    """
    digits = phone_digits(raw)
    if not digits:
        return Q(pk__isnull=True)  # matches nothing

    return (
        Q(phone=raw.strip())
        | Q(phone=digits)
        | Q(phone=f"0{digits}")
        | Q(phone=f"91{digits}")
        | Q(phone=f"+91{digits}")
        | Q(phone=f"+91 {digits}")
        | Q(phone__endswith=digits)
    )


def find_customer(*, phone: str = "", email: str = "") -> CustomerLinkResult:
    """
    Match a walk-in against existing accounts.

    Order matters: phone, then email. `User.phone` carries no uniqueness
    constraint in this schema, so a phone lookup can legitimately return several
    people — a shared family number, or a number typed into two accounts over the
    years. Rather than guess, more than one match is treated as a conflict and
    left for a human.
    """
    phone = (phone or "").strip()
    email = (email or "").strip().lower()

    if phone:
        by_phone = list(User.objects.filter(phone_query(phone), role=UserRole.CUSTOMER)[:2])

        if not by_phone:
            # Most customers never fill in User.phone — they type a number into
            # checkout, which stores it on the Address. Searching only the user
            # record makes a regular look like a stranger at the counter, so the
            # saved addresses are the second place to look.
            from apps.accounts.models import Address

            address_users = list(
                User.objects.filter(
                    pk__in=Address.objects.filter(phone_query(phone)).values("user_id"),
                    role=UserRole.CUSTOMER,
                )[:2]
            )
            if len(address_users) > 1:
                return CustomerLinkResult(
                    conflict=True, reason="several accounts have this number on an address"
                )
            if address_users:
                user = address_users[0]
                if not user.phone:
                    # Promote it onto the account so the next lookup is direct.
                    user.phone = phone_digits(phone)
                    user.save(update_fields=["phone"])
                return CustomerLinkResult(user=user, reason="matched on a saved address")
        if len(by_phone) > 1:
            return CustomerLinkResult(conflict=True, reason="multiple accounts share this phone number")
        if by_phone:
            user = by_phone[0]
            if email and user.email.lower() != email:
                # The phone says one person, the typed email says another. Never
                # merge automatically — that is how one customer ends up reading
                # another's order history.
                if User.objects.filter(email__iexact=email).exclude(pk=user.pk).exists():
                    return CustomerLinkResult(
                        user=user, conflict=True,
                        reason="phone and email belong to different accounts",
                    )
            return CustomerLinkResult(user=user, reason="matched on phone")

    if email:
        by_email = User.objects.filter(email__iexact=email).first()
        if by_email:
            return CustomerLinkResult(user=by_email, reason="matched on email")

    return CustomerLinkResult(reason="no existing account")


def issue_welcome_token(user: User) -> str:
    """
    A one-time link that sets a password and verifies the address in one click.

    Reuses the password-reset token fields and the existing confirm endpoint, so
    there is no second token system to keep secure, and an expired welcome link
    falls back to the ordinary "forgot password" flow with no support call.
    """
    token = secrets.token_urlsafe(32)
    user.password_reset_token = _hash_token(token)
    user.password_reset_expires = timezone.now() + timedelta(days=WELCOME_TOKEN_EXPIRY_DAYS)
    user.save(update_fields=["password_reset_token", "password_reset_expires"])
    return token


@transaction.atomic
def link_or_create_customer(
    *,
    order,
    name: str = "",
    phone: str = "",
    email: str = "",
    create_account: bool = True,
) -> CustomerLinkResult:
    """
    Attach a paid order to a customer, creating the account if there isn't one.

    Called *after* settlement, never before: an abandoned cart or a voided
    part-paid sale must not leave a stranger holding a login.
    """
    phone = (phone or "").strip()
    email = (email or "").strip().lower()

    match = find_customer(phone=phone, email=email)

    if match.conflict:
        logger.warning(
            "customer_link_conflict",
            order_id=str(order.id), reason=match.reason, phone_given=bool(phone),
        )
        if match.user is not None and order.user_id is None:
            order.user = match.user
            order.save(update_fields=["user"])
        return match

    if match.user is not None:
        if order.user_id is None:
            order.user = match.user
            order.save(update_fields=["user"])
        if phone and not match.user.phone:
            match.user.phone = phone
            match.user.save(update_fields=["phone"])
        _apply_occasion_dates(user=match.user, order=order)
        _keep_delivery_address(user=match.user, order=order)
        logger.info("customer_linked", order_id=str(order.id), user_id=str(match.user.id))
        # Deliberately no welcome email: they already have an account, and being
        # welcomed to a shop you've used for a year reads as a mistake.
        return match

    if not create_account or not email:
        # No email means no account, and that is fine — the order keeps the name
        # and number, which is what a stall customer usually wants anyway.
        return CustomerLinkResult(reason="no email; contact kept on the order only")

    first, _, last = (name or "").strip().partition(" ")
    user = User.objects.create_user(
        email=email,
        password=None,
        first_name=first or "Customer",
        last_name=last or "",
        phone=phone,
        role=UserRole.CUSTOMER,
    )
    # No usable password exists until they click the link in the welcome.
    user.set_unusable_password()
    user.save(update_fields=["password"])

    order.user = user
    order.save(update_fields=["user"])
    _apply_occasion_dates(user=user, order=order)
    _keep_delivery_address(user=user, order=order)

    logger.info("customer_created_from_counter", order_id=str(order.id), user_id=str(user.id))
    return CustomerLinkResult(user=user, created=True, reason="account created")


#: The address-book columns an order address may fill. Anything else on the
#: order's snapshot (state_code, landmark, email…) stays on the order only.
_ADDRESS_FIELDS = ("full_name", "line1", "line2", "city", "state", "postal_code", "country", "phone")


def _clean_order_address(address: dict | None) -> dict:
    raw = dict(address or {})
    cleaned = {
        "full_name": raw.get("full_name") or raw.get("name") or "",
        "line1": raw.get("line1") or raw.get("address_line1") or "",
        "line2": raw.get("line2") or raw.get("address_line2") or "",
        "city": raw.get("city") or "",
        "state": raw.get("state") or "",
        "postal_code": raw.get("postal_code") or raw.get("pincode") or "",
        "country": raw.get("country") or "India",
        "phone": raw.get("phone") or "",
    }
    return {k: str(v or "").strip() for k, v in cleaned.items()}


def save_address_to_profile(*, user: User, address: dict | None, changed_by=None):
    """
    Keep a delivery address in the customer's address book (accounts.Address).

    Careful with what is already there:
      - an identical address (same first line and pincode) is not duplicated
      - it becomes the default shipping address only if they have none yet —
        a one-off gift parcel to a cousin must not replace the customer's own
        default for every future order

    Returns the Address, or None when there is nothing usable to save. Never
    raises into the caller: a paid order must not fail over its address book.
    """
    from apps.accounts.models import Address, AddressType
    from apps.accounts.services import create_address

    data = _clean_order_address(address)
    if not (data["full_name"] and data["line1"] and data["city"] and data["postal_code"]):
        return None

    try:
        existing = Address.objects.filter(
            user=user,
            address_type=AddressType.SHIPPING,
            line1__iexact=data["line1"],
            postal_code=data["postal_code"],
        ).first()
        if existing is not None:
            return existing

        has_default = Address.objects.filter(
            user=user, address_type=AddressType.SHIPPING, is_default=True,
        ).exists()
        created = create_address(
            user=user,
            data={**data, "address_type": AddressType.SHIPPING, "is_default": not has_default},
        )
        logger.info("order_address_saved_to_profile", user_id=str(user.id), address_id=str(created.id))
        return created
    except Exception as exc:  # noqa: BLE001
        logger.warning("order_address_save_failed", user_id=str(user.id), error=str(exc))
        return None


def _keep_delivery_address(*, user: User, order) -> None:
    """A courier sale's address belongs in the customer's address book too."""
    from apps.orders.models import FulfilmentType

    if getattr(order, "fulfilment_type", "") == FulfilmentType.SHIP and order.shipping_address:
        save_address_to_profile(user=user, address=order.shipping_address)


def _apply_occasion_dates(*, user: User, order) -> None:
    """
    Copy any occasion dates taken at the counter onto the customer.

    Only fills blanks. A date the customer set on their own profile is theirs,
    and a busy counter typing a rough guess must never overwrite it — the till
    is the lower-trust source here. Staff who need to *correct* a date do it
    through the occasions endpoint, which is explicit about overwriting.

    The first time an account gets a sale, dates given on that person's earlier
    sales are used for whatever this one lacks. Only the first time: afterwards
    a blank may be the customer's own choice, and must stay blank.
    """
    from apps.orders.models import Order

    earlier = {}
    if not Order.objects.filter(user=user).exclude(pk=order.pk).exists():
        from apps.pos.customers import earlier_occasion_dates
        earlier = earlier_occasion_dates(order=order, name=user.get_full_name())

    updates = {}
    for order_field, user_field in (
        ("contact_date_of_birth", "date_of_birth"),
        ("contact_anniversary_date", "anniversary_date"),
    ):
        value = getattr(order, order_field, None) or earlier.get(user_field)
        if value and getattr(user, user_field, None) is None:
            updates[user_field] = value

    if not updates:
        return

    for field, value in updates.items():
        setattr(user, field, value)
    user.save(update_fields=list(updates.keys()))
    logger.info(
        "customer_occasion_dates_set",
        user_id=str(user.id), order_id=str(order.id), fields=list(updates.keys()),
    )


def send_welcome(*, user: User, order=None) -> bool:
    """Queue the welcome with its set-password link."""
    from apps.features import services as feature_services
    from apps.notifications.events import NotificationEvent
    from apps.notifications.tasks import trigger_event_task

    token = issue_welcome_token(user)
    base = str(
        feature_services.get_setting("site.frontend_url", default="https://aurorablings.com")
        or "https://aurorablings.com"
    ).rstrip("/")

    try:
        trigger_event_task.delay(
            event=NotificationEvent.USER_WELCOME,
            context={
                "user_name": user.get_full_name() or user.email,
                "customer_name": user.get_full_name() or user.email,
                "set_password_url": f"{base}/reset-password?token={token}",
                "expiry_days": WELCOME_TOKEN_EXPIRY_DAYS,
                "order_number": getattr(order, "order_number", ""),
            },
            user_id=str(user.id),
            recipient_email=user.email,
        )
        return True
    except Exception as exc:  # noqa: BLE001 - a mail failure must never fail a paid sale
        logger.warning("welcome_email_queue_failed", user_id=str(user.id), error=str(exc))
        return False
