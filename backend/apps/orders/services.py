"""
orders.services
~~~~~~~~~~~~~~~

Core flows:
───────────

1. place_order(cart, user/guest_email, shipping_address, ...)
   ├─ validate_cart()                         check stock + price
   ├─ reserve_stock() per item               lock inventory
   ├─ build Order + OrderItems (snapshots)
   ├─ convert_cart() → CONVERTED
   └─ log DRAFT → PLACED transition

2. transition_order(order, new_status, changed_by, notes)
   ├─ guards STATE_TRANSITIONS
   ├─ updates status + timestamp fields
   └─ logs to OrderStatusHistory

3. cancel_order(order, changed_by, reason)
   ├─ guards cancellable statuses
   ├─ release_reservation() per item
   └─ transitions → CANCELLED

4. mark_paid(order, payment_reference, method, changed_by)
   ├─ validates PLACED status
   ├─ records payment fields
   ├─ transitions → PAID
   └─ carry-away only: commits stock, transitions → COMPLETED

5. mark_shipped(order, tracking_number, carrier, changed_by)
   ├─ commit_reservation()                   on_hand deducted
   └─ transitions PAID/PROCESSING → SHIPPED

6. mark_delivered / mark_completed
   ├─ commits any holds still open (nothing to do if shipping did it)
   └─ transitions with timestamp update
"""

from __future__ import annotations

import uuid
from decimal import Decimal
from urllib.parse import urlparse

from django.conf import settings
from django.db import transaction
from django.utils import timezone

from core.exceptions import ValidationError, ConflictError
from core.logging import get_logger
from audit.models import ActorType, AuditAction
from audit.services.activity_logger import log_activity

from apps.cart.services import validate_cart as cart_validate_service, convert_cart
from apps.cart.models import Cart, CartItem
from apps.catalog.media import photo_for_variant
from apps.catalog.models import ProductVariant
from apps.inventory.services import reserve_stock, release_reservation, commit_reservation
from apps.inventory.selectors import get_active_reservations_for_order, get_default_warehouse
from apps.pricing.services import PricingService
from apps.pricing.coupons.services import CouponService
from apps.surcharge.services import SurchargeContext, CartItemContext, calculate_surcharges
from apps.features import services as feature_services
from apps.accounts import services as account_services

from .models import (
    FulfilmentType, FulfillmentMethod, ShippingApprovalStatus,
    Order, OrderItem, OrderStatusHistory,
    OrderStatus, PaymentStatus, PaymentMethod,
    STATE_TRANSITIONS, CANCELLABLE_STATUSES,
)

logger = get_logger(__name__)

ONLINE_PAYMENT_METHODS = {
    PaymentMethod.CASHFREE,
    PaymentMethod.RAZORPAY,
    PaymentMethod.PHONEPE,
    PaymentMethod.STRIPE,
    PaymentMethod.UPI,
}


def _normalise_checkout_address(address: dict | None) -> dict:
    payload = dict(address or {})
    if "address_line1" not in payload and payload.get("line1"):
        payload["address_line1"] = payload["line1"]
    if "address_line2" not in payload and payload.get("line2"):
        payload["address_line2"] = payload["line2"]
    if "postal_code" not in payload and payload.get("pincode"):
        payload["postal_code"] = payload["pincode"]
    if "pincode" not in payload and payload.get("postal_code"):
        payload["pincode"] = payload["postal_code"]
    return payload


HAMPER_MIN_DELIVERY_DAYS_SETTING = "hamper_min_delivery_days"


def hamper_min_delivery_days() -> int:
    """How many days ahead the earliest hamper delivery date is (default 2)."""
    from apps.features.services import get_setting

    try:
        return max(0, int(get_setting(HAMPER_MIN_DELIVERY_DAYS_SETTING, default=2)))
    except (TypeError, ValueError):
        return 2


def _hamper_delivery_date(cart, delivery_date, fulfilment_type):
    """
    A website order with a hamper needs the customer's preferred delivery (or
    pickup) date, at least `hamper_min_delivery_days` ahead. Other orders don't
    ask for one, and any date sent with them is ignored.
    """
    from datetime import timedelta

    hampers = getattr(cart, "hampers", None)
    if hampers is None or not hampers.exists():
        return None
    word = "pickup" if str(fulfilment_type) == FulfilmentType.PICKUP else "delivery"
    if not delivery_date:
        raise ValidationError(f"Please choose a preferred {word} date for your hamper.")
    earliest = timezone.localdate() + timedelta(days=hamper_min_delivery_days())
    if delivery_date < earliest:
        raise ValidationError(
            f"The earliest {word} date for a hamper is {earliest.strftime('%d %b %Y')}."
        )
    return delivery_date


@transaction.atomic
def checkout_place_order(
    *,
    cart,
    shipping_address: dict,
    billing_address: dict | None = None,
    payment_method: str = PaymentMethod.COD,
    shipping_cost: Decimal = Decimal("0"),
    coupon_code: str = "",
    notes: str = "",
    user=None,
    guest_email: str = "",
    warehouse_id=None,
    changed_by=None,
    create_account: bool = False,
    account_data: dict | None = None,
    save_address: bool = True,
    guest_checkout: bool = False,
    fulfilment_type: str = FulfilmentType.SHIP,
    delivery_date=None,
) -> tuple[Order, object | None]:
    resolved_user = user

    # The website takes no cash on delivery — every order is paid in full
    # online before it ships (hampers included). Counter sales and admin-created
    # orders go through their own paths and are not affected.
    if payment_method not in ONLINE_PAYMENT_METHODS:
        raise ValidationError("Please pay online to place your order — cash on delivery isn't available.")

    delivery_date = _hamper_delivery_date(cart, delivery_date, fulfilment_type)
    account_payload = dict(account_data or {})
    shipping_address = _normalise_checkout_address(shipping_address)

    fulfilment_type = str(fulfilment_type or FulfilmentType.SHIP)
    if fulfilment_type not in (FulfilmentType.SHIP, FulfilmentType.PICKUP):
        raise ValidationError("Choose shipping or pick up from store.")
    is_pickup = fulfilment_type == FulfilmentType.PICKUP
    if is_pickup:
        if not store_pickup_enabled():
            raise ValidationError("Pick up from store is not available right now.")
        # Nothing travels, so no address is needed — but the shop still has to
        # know who is collecting and how to tell them it's ready.
        if not str(shipping_address.get("full_name", "") or "").strip():
            raise ValidationError("Please enter the name of the person collecting the order.")
        phone_digits = "".join(ch for ch in str(shipping_address.get("phone", "") or "") if ch.isdigit())
        if len(phone_digits) < 10:
            raise ValidationError("Please enter a 10-digit phone number so we can tell you when it's ready.")
        # A pickup has no delivery address; don't overwrite the customer's saved one.
        save_address = False
    billing_address = _normalise_checkout_address(billing_address or shipping_address)

    # An explicit guest checkout: no login, no account, email optional. Only
    # honoured for someone who is genuinely not logged in and only while the
    # admin switch is on; otherwise everything below behaves as it always did.
    from apps.orders import guest_access

    is_guest_checkout = bool(
        guest_checkout
        and resolved_user is None
        and not create_account
        and guest_access.guest_checkout_enabled()
    )

    if is_guest_checkout and not is_pickup:
        # The courier still has to find the parcel and ring the customer.
        if not str(shipping_address.get("full_name", "") or "").strip():
            raise ValidationError("Please enter the recipient's name for delivery.")
        phone_digits = "".join(ch for ch in str(shipping_address.get("phone", "") or "") if ch.isdigit())
        if len(phone_digits) < 10:
            raise ValidationError("Please enter a 10-digit phone number for delivery updates.")

    if (
        resolved_user is None
        and not create_account
        and not is_guest_checkout
        and payment_method in ONLINE_PAYMENT_METHODS
    ):
        raise ValidationError("Please login or create an account to continue with prepaid checkout.")

    if create_account and resolved_user is None:
        resolved_user = account_services.register_user(
            email=str(account_payload.get("email", "")).strip().lower(),
            password=str(account_payload.get("password", "")),
            first_name=str(account_payload.get("first_name", "")).strip(),
            last_name=str(account_payload.get("last_name", "")).strip(),
            phone=str(account_payload.get("phone", shipping_address.get("phone", ""))).strip(),
        )
        guest_email = resolved_user.email

    if resolved_user and save_address:
        account_services.save_checkout_address(
            user=resolved_user,
            address_data=shipping_address,
            address_type="shipping",
            set_default=True,
            changed_by=changed_by or resolved_user,
        )
        if billing_address:
            account_services.save_checkout_address(
                user=resolved_user,
                address_data=billing_address,
                address_type="billing",
                set_default=True,
                changed_by=changed_by or resolved_user,
            )

    order = place_order(
        cart=cart,
        shipping_address=shipping_address,
        billing_address=billing_address,
        payment_method=payment_method,
        shipping_cost=shipping_cost,
        coupon_code=coupon_code,
        notes=notes,
        user=resolved_user,
        guest_email=guest_email,
        warehouse_id=warehouse_id,
        changed_by=changed_by or resolved_user,
        fulfilment_type=fulfilment_type,
    )

    if delivery_date is not None:
        order.requested_delivery_date = delivery_date
        order.save(update_fields=["requested_delivery_date"])

    if is_guest_checkout and order.contact_wants_account:
        # They chose not to have an account. Without this the post-payment task
        # would create one from the receipt email and send a welcome mail —
        # the opposite of what "checkout as guest" promised.
        order.contact_wants_account = False
        order.save(update_fields=["contact_wants_account"])

    return order, resolved_user


def _is_private_host(url: str) -> bool:
    host = (urlparse(url).hostname or "").lower()
    return host in {"", "localhost", "127.0.0.1", "0.0.0.0", "backend", "db", "redis"}


def _get_public_base_url() -> str:
    frontend = str(feature_services.get_setting("site.frontend_url", default="https://aurorablings.com") or "https://aurorablings.com").rstrip("/")
    backend = str(feature_services.get_setting("site.backend_url", default=getattr(settings, "BACKEND_URL", "") or "")).rstrip("/")
    if backend and not _is_private_host(backend):
        return backend
    if frontend and not _is_private_host(frontend):
        return frontend
    return "https://aurorablings.com"


def _to_public_url(url_or_path: str) -> str:
    value = str(url_or_path or "").strip()
    if not value:
        return ""
    if value.startswith("http://") or value.startswith("https://"):
        return value if not _is_private_host(value) else ""
    if value.startswith("/"):
        return f"{_get_public_base_url()}{value}"
    return f"{_get_public_base_url()}/{value.lstrip('/')}"


def _build_order_items_for_email(order: Order) -> list[dict]:
    rows = []
    for item in order.items.select_related("variant__product").all():
        snapshot = item.product_snapshot or {}
        image_url = str(snapshot.get("image_url", "") or "")

        if not image_url and item.variant_id and item.variant and item.variant.product_id:
            media = photo_for_variant(item.variant)
            if media and getattr(media, "image", None):
                image_url = str(media.image.url or "")

        rows.append(
            {
                "name": item.product_name,
                "quantity": item.quantity,
                "total_price": str(item.line_total),
                "image": _to_public_url(image_url),
            }
        )
    return rows


def build_order_confirmation_email_context(*, order: Order, customer_name: str = "Customer") -> dict:
    return {
        "order_number": order.order_number,
        "order_id": order.order_number,
        "subtotal": str(order.subtotal),
        "shipping": str(order.shipping_cost),
        "shipping_cost": str(order.shipping_cost),
        "total": str(order.grand_total),
        "grand_total": str(order.grand_total),
        "currency": order.currency,
        "item_count": str(order.items.count()),
        "items": _build_order_items_for_email(order),
        "user_name": customer_name,
        "customer_name": customer_name,
        "order_url": f"/account/orders/{order.id}",
        # Website hamper orders: the date the customer asked for.
        "requested_delivery_date": (
            order.requested_delivery_date.strftime("%d %b %Y") if order.requested_delivery_date else ""
        ),
        "is_pickup": order.fulfilment_type == FulfilmentType.PICKUP,
    }


def _resolve_order_recipient(order: Order) -> tuple[str, str]:
    recipient_email = (order.user.email if order.user_id and order.user else (order.guest_email or "")).strip()
    shipping_name = ""
    if isinstance(order.shipping_address, dict):
        shipping_name = str(order.shipping_address.get("full_name", "") or "").strip()
    customer_name = (
        (order.user.get_full_name().strip() if order.user_id and order.user else "")
        or shipping_name
        or (recipient_email.split("@")[0] if recipient_email else "")
        or "Customer"
    )
    return recipient_email, customer_name


def _queue_order_confirmation_email(*, order: Order) -> None:
    recipient_email, customer_name = _resolve_order_recipient(order)
    if not recipient_email:
        return

    from apps.invoices.services.invoice_service import InvoiceService
    from apps.notifications.events import NotificationEvent
    from apps.notifications.tasks import trigger_event_task

    trigger_event_task.delay(
        event=NotificationEvent.ORDER_CREATED,
        context={
            **build_order_confirmation_email_context(
                order=order,
                customer_name=customer_name,
            ),
            "invoice_url": InvoiceService.build_public_invoice_url(order_id=str(order.id)),
            "payment_status": order.payment_status,
        },
        user_id=str(order.user.id) if order.user else None,
        recipient_email=recipient_email,
    )


@transaction.atomic
def create_admin_order(
    *,
    user=None,
    guest_email: str = "",
    status: str = OrderStatus.PLACED,
    payment_status: str = PaymentStatus.PENDING,
    payment_method: str = PaymentMethod.COD,
    shipping_address: dict | None = None,
    billing_address: dict | None = None,
    subtotal: Decimal = Decimal("0"),
    discount_amount: Decimal = Decimal("0"),
    shipping_cost: Decimal = Decimal("0"),
    tax_amount: Decimal = Decimal("0"),
    grand_total: Decimal = Decimal("0"),
    currency: str = "INR",
    notes: str = "",
    internal_notes: str = "",
    changed_by=None,
) -> Order:
    shipping_address = shipping_address or {}
    billing_address = billing_address or shipping_address
    placed_at = timezone.now() if status in {OrderStatus.PLACED, OrderStatus.PAID, OrderStatus.PROCESSING, OrderStatus.SHIPPED, OrderStatus.DELIVERED, OrderStatus.COMPLETED, OrderStatus.REFUNDED} else None
    paid_at = timezone.now() if status in {OrderStatus.PAID, OrderStatus.PROCESSING, OrderStatus.SHIPPED, OrderStatus.DELIVERED, OrderStatus.COMPLETED, OrderStatus.REFUNDED} else None
    shipped_at = timezone.now() if status in {OrderStatus.SHIPPED, OrderStatus.DELIVERED, OrderStatus.COMPLETED, OrderStatus.REFUNDED} else None
    delivered_at = timezone.now() if status in {OrderStatus.DELIVERED, OrderStatus.COMPLETED, OrderStatus.REFUNDED} else None
    cancelled_at = timezone.now() if status == OrderStatus.CANCELLED else None

    order = Order.objects.create(
        user=user,
        guest_email=guest_email,
        status=status or OrderStatus.DRAFT,
        payment_status=payment_status,
        payment_method=payment_method,
        shipping_address=shipping_address,
        billing_address=billing_address,
        subtotal=subtotal,
        discount_amount=discount_amount,
        shipping_cost=shipping_cost,
        tax_amount=tax_amount,
        grand_total=grand_total,
        currency=currency or "INR",
        notes=notes,
        internal_notes=internal_notes,
        placed_at=placed_at,
        paid_at=paid_at,
        shipped_at=shipped_at,
        delivered_at=delivered_at,
        cancelled_at=cancelled_at,
    )
    if status and status != OrderStatus.DRAFT:
        OrderStatusHistory.objects.create(
            order=order,
            from_status=OrderStatus.DRAFT,
            to_status=status,
            changed_by=changed_by,
            notes="Created from admin panel.",
        )
    return order


@transaction.atomic
def update_admin_order(
    *,
    order: Order,
    changed_by=None,
    **fields,
) -> Order:
    mutable_fields = {
        "payment_status", "payment_method", "shipping_address", "billing_address",
        "subtotal", "discount_amount", "shipping_cost", "tax_amount",
        "grand_total", "currency", "notes", "internal_notes",
        "tracking_number", "shipping_carrier",
    }
    for key, value in fields.items():
        if key in mutable_fields:
            setattr(order, key, value)
    order.save()

    new_status = fields.get("status")
    if new_status and new_status != order.status:
        _apply_transition(
            order=order,
            new_status=new_status,
            changed_by=changed_by,
            notes="Status updated from admin panel.",
        )
    return order


@transaction.atomic
def attach_customer_to_order(
    *,
    order: Order,
    user=None,
    name: str | None = None,
    phone: str | None = None,
    email: str | None = None,
    create_account: bool = False,
    save_address: bool = False,
    changed_by=None,
) -> Order:
    """
    Put a customer's full details on an order from the admin panel.

    Three cases, in order of preference:
      1. ``user`` given — staff picked an existing customer. The order is linked
         to that account.
      2. No user, but name/phone/email typed — the details go on the order. If a
         customer already exists with that phone or email they are linked (the
         same matching the counter uses, so one person never becomes two
         accounts). A new account is created only when ``create_account`` is set
         and an email is given; it gets the usual set-password welcome.
      3. Nothing given — nothing changes.

    ``None`` means "leave as is"; an empty string clears a contact field.
    With ``save_address``, the order's delivery address is also kept in the
    linked customer's address book (without replacing their default).
    """
    from apps.accounts import customer_linking

    fields: list[str] = []
    if name is not None:
        order.contact_name = name.strip()
        fields.append("contact_name")
    if phone is not None:
        order.contact_phone = "".join(ch for ch in phone if ch.isdigit())[-10:]
        fields.append("contact_phone")
    if email is not None and not (user or order.user_id):
        order.guest_email = email.strip().lower()
        fields.append("guest_email")
    if fields:
        order.save(update_fields=fields)

    created_user = None
    if user is not None:
        if order.user_id != user.id:
            order.user = user
            order.save(update_fields=["user"])
        if order.contact_phone and not user.phone:
            user.phone = order.contact_phone
            user.save(update_fields=["phone"])
    elif not order.user_id and (order.contact_phone or order.guest_email):
        result = customer_linking.link_or_create_customer(
            order=order,
            name=order.contact_name,
            phone=order.contact_phone,
            email=order.guest_email,
            create_account=create_account,
        )
        if result.created:
            created_user = result.user
        order.refresh_from_db()

    if save_address and order.user_id and order.shipping_address:
        customer_linking.save_address_to_profile(
            user=order.user, address=order.shipping_address, changed_by=changed_by,
        )

    if created_user is not None:
        try:
            customer_linking.send_welcome(user=created_user, order=order)
        except Exception:  # noqa: BLE001 - a mail failure must not undo the edit
            logger.warning("admin_customer_welcome_failed", order_id=str(order.id))

    logger.info(
        "admin_order_customer_attached",
        order_id=str(order.id), user_id=str(order.user_id) if order.user_id else None,
        created=bool(created_user), by=getattr(changed_by, "id", None),
    )
    return order


@transaction.atomic
def delete_admin_order(*, order: Order) -> None:
    if order.status in {OrderStatus.PAID, OrderStatus.SHIPPED, OrderStatus.DELIVERED, OrderStatus.COMPLETED}:
        raise ConflictError("Paid or fulfilled orders cannot be deleted.")
    order.delete()


@transaction.atomic
def calculate_admin_order_pricing(
    *,
    items: list[dict],
    hampers: list[dict] | None = None,
    payment_method: str = PaymentMethod.COD,
    shipping_address: dict | None = None,
    coupon_code: str = "",
    user=None,
) -> dict:
    """
    Calculate totals for admin-created orders using the same coupon and surcharge engines.
    Does not persist order data.
    """
    temp_cart, cart_items = _build_temp_cart_from_items(items, hampers)
    try:
        pricing = PricingService.calculate(
            cart=temp_cart,
            coupon_code=(coupon_code or "").strip() or None,
            user=user,
        )
        coupon_discount = pricing["discount"]
        subtotal = pricing["subtotal"]

        shipping_address = shipping_address or {}
        surcharge_ctx = SurchargeContext(
            subtotal=subtotal,
            items=[
                CartItemContext(
                    variant_id=str(ci.variant.id),
                    category_id=str(ci.variant.product.category_id),
                    quantity=ci.quantity,
                    unit_price=ci.unit_price,
                    weight_grams=ci.variant.weight_grams or 0,
                )
                for ci in cart_items
            ],
            payment_method=payment_method,
            state_code=shipping_address.get("state_code", ""),
            pincode=shipping_address.get("pincode", ""),
            user_role=user.role if user else "customer",
        )
        surcharge_result = calculate_surcharges(surcharge_ctx)

        tax_amount = surcharge_result.tax_total
        shipping_cost = surcharge_result.shipping_total
        surcharge_discount = surcharge_result.discount_total
        discount_total = surcharge_discount + coupon_discount
        grand_total = max(Decimal("0"), surcharge_result.grand_total - coupon_discount)

        return {
            "subtotal": subtotal,
            "discount_amount": discount_total,
            "shipping_cost": shipping_cost,
            "tax_amount": tax_amount,
            "grand_total": grand_total,
            "coupon": pricing.get("coupon"),
            "breakdown": surcharge_result.as_dict().get("breakdown", []),
            "items": [
                {
                    "variant_id": str(ci.variant.id),
                    "sku": ci.variant.sku,
                    "product_name": ci.variant.product.name,
                    "variant_name": ci.variant.name or ci.variant.sku,
                    "quantity": ci.quantity,
                    "unit_price": ci.unit_price,
                    "line_total": ci.line_total,
                    "hamper_id": str(ci.hamper_id) if ci.hamper_id else None,
                    "hamper_slot_label": (
                        (ci.hamper_slot.label or ci.hamper_slot.category.name) if ci.hamper_slot_id else ""
                    ),
                }
                for ci in cart_items
            ],
            "hampers": [
                {
                    "id": str(h.id),
                    "name": h.template.name,
                    "gift_message": h.gift_message,
                    "total": sum((ci.line_total for ci in cart_items if ci.hamper_id == h.id), Decimal("0")),
                }
                for h in temp_cart.hampers.select_related("template").order_by("created_at")
            ],
        }
    finally:
        temp_cart.delete()


@transaction.atomic
def create_admin_order_from_items(
    *,
    items: list[dict],
    hampers: list[dict] | None = None,
    user=None,
    guest_email: str = "",
    shipping_address: dict | None = None,
    billing_address: dict | None = None,
    payment_method: str = PaymentMethod.COD,
    coupon_code: str = "",
    status: str = OrderStatus.PLACED,
    notes: str = "",
    warehouse_id=None,
    changed_by=None,
) -> Order:
    """
    Persist an admin-created order by building a temporary cart and reusing place_order flow.
    """
    temp_cart, _ = _build_temp_cart_from_items(items, hampers)
    try:
        order = place_order(
            cart=temp_cart,
            shipping_address=shipping_address or {},
            billing_address=billing_address or shipping_address or {},
            payment_method=payment_method,
            coupon_code=(coupon_code or "").strip(),
            notes=notes,
            user=user,
            guest_email=guest_email,
            warehouse_id=warehouse_id,
            changed_by=changed_by,
        )
        return _advance_admin_order_status(order=order, target_status=status, changed_by=changed_by)
    finally:
        # place_order converts the cart; cleanup temporary admin cart rows afterwards.
        Cart.objects.filter(id=temp_cart.id).delete()


# ─────────────────────────────────────────────────────────────
#  1.  Place Order  (Cart → Order)
# ─────────────────────────────────────────────────────────────

@transaction.atomic
def place_order(
    *,
    cart,
    shipping_address: dict,
    billing_address: dict | None = None,
    payment_method: str = PaymentMethod.COD,
    shipping_cost: Decimal = Decimal("0"),
    coupon_code: str = "",
    notes: str = "",
    user=None,
    guest_email: str = "",
    warehouse_id=None,
    changed_by=None,
    fulfilment_type: str = FulfilmentType.SHIP,
) -> Order:
    """
    Convert a validated cart into a placed order.

    Steps:
      1. Run full cart validation (stock + price)
      2. Resolve warehouse
      3. Reserve stock for each item (SELECT FOR UPDATE)
      4. Build Order + OrderItems with snapshots
      5. Mark cart as CONVERTED
      6. Log DRAFT → PLACED transition

    Raises:
        ValidationError — if cart is empty or has validation errors
        ConflictError   — if stock reservation fails for any item
    """
    # ── 1. Validate ───────────────────────────────────────────
    if not cart.items.exists():
        raise ValidationError("Cannot place an order from an empty cart.")

    errors = cart_validate_service(cart=cart, warehouse_id=warehouse_id)
    if errors:
        raise ValidationError(
            "Cart validation failed. Resolve issues before placing the order.",
            extra={"cart_errors": errors},
        )

    # ── 2. Resolve warehouse ──────────────────────────────────
    warehouse = None
    if warehouse_id:
        from apps.inventory.selectors import get_warehouse_by_id
        warehouse = get_warehouse_by_id(warehouse_id)
        if not warehouse:
            raise ValidationError("Selected warehouse does not exist.")
    if not warehouse:
        warehouse = get_default_warehouse()
    if not warehouse:
        raise ValidationError(
            "No active default warehouse is configured. Please contact support.",
            extra={"warehouse": ["No active default warehouse found."]},
        )

    # ── 3. Build Order (DRAFT) ────────────────────────────────
    items = list(cart.items.select_related(
        "variant__product__category",
        "hamper_slot__category",
    ).prefetch_related("variant__attribute_values__attribute", "variant__product__media"))

    subtotal = sum(i.line_total for i in items)

    coupon_discount = Decimal("0")
    normalised_coupon_code = (coupon_code or getattr(cart, "coupon_code", "") or "").strip()
    if normalised_coupon_code:
        pricing = PricingService.calculate(
            cart=cart,
            coupon_code=normalised_coupon_code,
            user=user,
        )
        coupon_discount = pricing["discount"]

    # ── Run surcharge engine ──────────────────────────────────
    # Computes tax, shipping, and fee rules from the DB.
    # We pass the cart directly; item snapshots are not yet committed.
    try:
        from apps.surcharge.services import SurchargeContext, calculate_surcharges
        surcharge_ctx = SurchargeContext(
            subtotal=subtotal,
            payment_method=payment_method,
            state_code=shipping_address.get("state_code", ""),
            pincode=shipping_address.get("pincode", ""),
            user_role=user.role if user else "customer",
        )
        surcharge_result = calculate_surcharges(surcharge_ctx)
        tax_amount    = surcharge_result.tax_total
        shipping_cost = surcharge_result.shipping_total
        fee_total     = surcharge_result.fee_total
        discount_total = surcharge_result.discount_total + coupon_discount
        grand_total   = max(Decimal("0"), surcharge_result.grand_total - coupon_discount)
    except Exception as exc:
        logger.warning("surcharge_engine_error", error=str(exc))
        tax_amount     = Decimal("0")
        fee_total      = Decimal("0")
        discount_total = coupon_discount
        grand_total    = max(Decimal("0"), (subtotal + shipping_cost + tax_amount) - coupon_discount)

    billing_address = billing_address or shipping_address

    is_pickup = fulfilment_type == FulfilmentType.PICKUP
    pickup_fields = {}
    if is_pickup and shipping_cost:
        # Collected from the shop: nobody ships it, so nobody pays for shipping.
        # Same rule as a POS counter sale; tax and fees still apply.
        grand_total = max(Decimal("0"), grand_total - Decimal(str(shipping_cost)))
        shipping_cost = Decimal("0")
    if is_pickup:
        pickup_fields = {
            "fulfilment_type": FulfilmentType.PICKUP,
            "shipping_approval_status": ShippingApprovalStatus.NOT_REQUIRED,
            "shipping_approval_notes": "Pick up from store — no shipment required.",
        }

    order = Order.objects.create(
        **pickup_fields,
        user=user,
        guest_email=guest_email,
        status=OrderStatus.DRAFT,
        payment_method=payment_method,
        payment_status=PaymentStatus.PENDING,
        shipping_address=shipping_address,
        billing_address=billing_address,
        subtotal=subtotal,
        coupon_code=normalised_coupon_code,
        discount_amount=discount_total,
        shipping_cost=shipping_cost,
        tax_amount=tax_amount,
        grand_total=grand_total,
        notes=notes,
        warehouse=warehouse,
        cart_id_snapshot=cart.id,
    )

    # ── 4. Create OrderItems + reserve stock ──────────────────
    # Hampers first, so each packed line can point at its OrderHamper.
    order_hampers = _create_order_hampers(order=order, cart=cart)
    # One reservation per variant per order is all the inventory service
    # allows, and the same variant may be loose AND inside a hamper — so units
    # are summed per variant and reserved once, after the lines are written.
    units_to_reserve: dict = {}

    for cart_item in items:
        variant = cart_item.variant
        av_labels = " / ".join(av.value for av in variant.attribute_values.all())

        # Product snapshot — stable historical record
        # The photo of the options bought (e.g. the Violet one), else the primary.
        media = photo_for_variant(variant)
        image_url = str(media.image.url or "") if media and getattr(media, "image", None) else ""
        product_snapshot = {
            "product_id":   str(variant.product.id),
            "variant_id":   str(variant.id),
            "sku":          variant.sku,
            "product_name": variant.product.name,
            "variant_name": av_labels or variant.name,
            "category":     variant.product.category.name,
            "unit_price":   str(cart_item.unit_price),
            "weight_grams": variant.weight_grams,
            "image_url":    image_url,
        }
        hamper_slot_label = ""
        order_hamper = order_hampers.get(cart_item.hamper_id) if cart_item.hamper_id else None
        if order_hamper is not None:
            hamper_slot_label = (
                (cart_item.hamper_slot.label or cart_item.hamper_slot.category.name)
                if cart_item.hamper_slot_id else ""
            )
            product_snapshot["hamper"] = {
                "name": order_hamper.template_snapshot.get("name", ""),
                "role": "item" if cart_item.hamper_slot_id else "box",
                "slot": hamper_slot_label,
            }

        OrderItem.objects.create(
            order=order,
            variant=variant,
            sku=variant.sku,
            product_name=variant.product.name,
            variant_name=av_labels or variant.name or variant.sku,
            product_snapshot=product_snapshot,
            quantity=cart_item.quantity,
            unit_price=cart_item.unit_price,
            compare_at_price=cart_item.compare_at_price,
            line_total=cart_item.line_total,
            warehouse=warehouse,
            hamper=order_hamper,
            hamper_slot_label=hamper_slot_label,
        )
        units_to_reserve[variant.id] = units_to_reserve.get(variant.id, 0) + cart_item.quantity

    # Reserve stock — raises InsufficientStockError if unavailable
    for variant_id, quantity in units_to_reserve.items():
        reserve_stock(
            variant_id=variant_id,
            warehouse_id=warehouse.id if warehouse else None,
            quantity=quantity,
            order_id=str(order.id),
            created_by=changed_by or user,
        )

    # ── 5. Convert cart ───────────────────────────────────────
    convert_cart(cart=cart)

    if normalised_coupon_code and coupon_discount > 0:
        CouponService.record_usage(
            coupon_code=normalised_coupon_code,
            user=user,
            cart=cart,
            order=order,
            discount_amount=coupon_discount,
        )

    # ── 6. Transition DRAFT → PLACED ─────────────────────────
    _apply_transition(
        order=order,
        new_status=OrderStatus.PLACED,
        changed_by=changed_by or user,
        notes="Order placed from cart.",
    )

    logger.info(
        "order_placed",
        order_id=str(order.id),
        order_number=order.order_number,
        grand_total=str(grand_total),
        item_count=len(items),
        user_id=str(user.id) if user else "guest",
    )

    try:
        from apps.invoices.tasks import generate_invoice_task

        generate_invoice_task.delay(str(order.id))
    except Exception:
        pass

    # Queue order confirmation immediately only for offline flows.
    if payment_method not in ONLINE_PAYMENT_METHODS:
        try:
            _queue_order_confirmation_email(order=order)
        except Exception:
            pass   # notifications must never block order placement

    return order


# ─────────────────────────────────────────────────────────────
#  2.  Generic status transition
# ─────────────────────────────────────────────────────────────

@transaction.atomic
def transition_order(
    *,
    order: Order,
    new_status: str,
    changed_by=None,
    notes: str = "",
) -> Order:
    """
    Move an order to `new_status` if the transition is valid.
    All callers (mark_paid, mark_shipped, etc.) use this internally.
    """
    return _apply_transition(
        order=order,
        new_status=new_status,
        changed_by=changed_by,
        notes=notes,
    )


# ─────────────────────────────────────────────────────────────
#  3.  Cancel order
# ─────────────────────────────────────────────────────────────

@transaction.atomic
def cancel_order(
    *,
    order: Order,
    changed_by=None,
    reason: str = "Order cancelled.",
) -> Order:
    """
    Cancel an order and release its stock reservations.
    Only allowed from DRAFT, PLACED, PAID, PROCESSING.
    """
    if not order.is_cancellable:
        raise ConflictError(
            f"Order '{order.order_number}' cannot be cancelled from status '{order.status}'."
        )

    # Release all active stock reservations for this order
    release_reservation(
        order_id=str(order.id),
        notes=f"Reservation released — order cancelled. {reason}",
        created_by=changed_by,
    )

    _apply_transition(
        order=order,
        new_status=OrderStatus.CANCELLED,
        changed_by=changed_by,
        notes=reason,
    )
    logger.info(
        "order_cancelled",
        order_id=str(order.id),
        order_number=order.order_number,
        reason=reason,
    )
    return order


# ─────────────────────────────────────────────────────────────
#  4.  Mark paid
# ─────────────────────────────────────────────────────────────

@transaction.atomic
def mark_paid(
    *,
    order: Order,
    payment_reference: str = "",
    payment_method: str | None = None,
    changed_by=None,
) -> Order:
    """Record payment and advance order to PAID."""
    was_paid = order.payment_status == PaymentStatus.PAID
    order.payment_status    = PaymentStatus.PAID
    order.payment_reference = payment_reference
    order.paid_at           = timezone.now()
    if payment_method:
        order.payment_method = payment_method
    order.save(update_fields=["payment_status", "payment_reference", "paid_at", "payment_method"])

    _apply_transition(
        order=order,
        new_status=OrderStatus.PAID,
        changed_by=changed_by,
        notes=f"Payment received. Ref: {payment_reference}",
    )
    logger.info(
        "order_paid",
        order_id=str(order.id),
        order_number=order.order_number,
        payment_reference=payment_reference,
    )

    # A counter sale is over. The customer paid and walked out with the parcel,
    # so there is no shipment to arrange and nothing left to wait for — closing
    # it here is what keeps POS revenue out of the "still open" pile and out of
    # every queue that exists to chase unfinished orders. Guarded by
    # can_transition_to, which only permits this for carry-away.
    if (
        order.fulfilment_type == FulfilmentType.CARRY_AWAY
        and order.can_transition_to(OrderStatus.COMPLETED)
    ):
        order.delivered_at = order.delivered_at or timezone.now()
        order.save(update_fields=["delivered_at"])
        # The goods have left the shop: take them off on_hand and end the hold.
        _commit_open_reservations(
            order=order,
            notes="Handed over at the counter",
            changed_by=changed_by,
        )
        _apply_transition(
            order=order,
            new_status=OrderStatus.COMPLETED,
            changed_by=changed_by,
            notes="Handed over at the counter — no shipment required.",
        )
        logger.info(
            "counter_sale_completed",
            order_id=str(order.id), order_number=order.order_number,
        )

    # Shipping creation is explicitly admin-approved; never auto-send to courier.

    if not was_paid:
        try:
            _queue_order_confirmation_email(order=order)
        except Exception:
            pass

        # Settlement is the only safe moment to create a customer account: an
        # abandoned cart or a voided part-paid sale must never leave a stranger
        # holding a login. Queued, never inline — see the task's docstring.
        if not order.user_id and (order.contact_phone or order.guest_email):
            try:
                from apps.accounts.tasks import link_customer_for_order_task
                link_customer_for_order_task.delay(order_id=str(order.id))
            except Exception:  # noqa: BLE001
                logger.warning("customer_link_enqueue_failed", order_id=str(order.id))
    return order


# ─────────────────────────────────────────────────────────────
#  5.  Mark shipped (commits stock reservation)
# ─────────────────────────────────────────────────────────────

@transaction.atomic
def mark_shipped(
    *,
    order: Order,
    tracking_number: str = "",
    shipping_carrier: str = "",
    changed_by=None,
) -> Order:
    """
    Mark order as shipped:
      - Commits stock reservations (on_hand deducted physically)
      - Records tracking info
    """
    order.tracking_number  = tracking_number
    order.shipping_carrier = shipping_carrier
    order.shipped_at       = timezone.now()
    order.save(update_fields=["tracking_number", "shipping_carrier", "shipped_at"])

    # Commit reservations → reduces on_hand in StockLedger
    commit_reservation(
        order_id=str(order.id),
        notes=f"Order shipped. Tracking: {tracking_number}",
        created_by=changed_by,
    )

    _apply_transition(
        order=order,
        new_status=OrderStatus.SHIPPED,
        changed_by=changed_by,
        notes=f"Shipped via {shipping_carrier}. Tracking: {tracking_number}",
    )
    logger.info(
        "order_shipped",
        order_id=str(order.id),
        order_number=order.order_number,
        tracking=tracking_number,
    )

    # Fire ORDER_SHIPPED notification (async, non-blocking)
    try:
        from apps.notifications.tasks import trigger_event_task
        from apps.notifications.events import NotificationEvent
        from apps.invoices.services.invoice_service import InvoiceService
        trigger_event_task.delay(
            event=NotificationEvent.ORDER_SHIPPED,
            context={
                "order_number":    order.order_number,
                "tracking_number": tracking_number,
                "carrier":         shipping_carrier,
                "user_name":       order.user.get_full_name() if order.user else "Customer",
                "customer_name":   order.user.get_full_name() if order.user else "Customer",
                "grand_total":     str(order.grand_total),
                "currency": order.currency,
                "tracking_url": getattr(getattr(order, "shipment", None), "tracking_url", ""),
                "shipment_status": order.status,
                "invoice_url": InvoiceService.build_public_invoice_url(order_id=str(order.id)),
            },
            user_id=str(order.user.id) if order.user else None,
            recipient_email=order.guest_email or "",
        )
    except Exception:
        pass

    return order


# ─────────────────────────────────────────────────────────────
#  6.  Mark delivered / completed
# ─────────────────────────────────────────────────────────────

@transaction.atomic
def mark_delivered(*, order: Order, changed_by=None) -> Order:
    order.delivered_at = timezone.now()
    order.save(update_fields=["delivered_at"])
    _commit_open_reservations(order=order, notes="Order delivered", changed_by=changed_by)
    order = _apply_transition(
        order=order,
        new_status=OrderStatus.DELIVERED,
        changed_by=changed_by,
        notes="Delivery confirmed.",
    )
    try:
        from apps.notifications.tasks import trigger_event_task
        from apps.notifications.events import NotificationEvent
        from apps.invoices.services.invoice_service import InvoiceService

        trigger_event_task.delay(
            event=NotificationEvent.ORDER_DELIVERED,
            context={
                "order_number": order.order_number,
                "user_name": order.user.get_full_name() if order.user else "Customer",
                "customer_name": order.user.get_full_name() if order.user else "Customer",
                "grand_total": str(order.grand_total),
                "currency": order.currency,
                "invoice_url": InvoiceService.build_public_invoice_url(order_id=str(order.id)),
                "order_url": "/account/orders",
            },
            user_id=str(order.user.id) if order.user else None,
            recipient_email=order.guest_email or "",
        )
    except Exception:
        pass
    return order


@transaction.atomic
def mark_completed(*, order: Order, changed_by=None, notes: str = "") -> Order:
    _commit_open_reservations(order=order, notes="Order completed", changed_by=changed_by)
    completed_order = _apply_transition(
        order=order,
        new_status=OrderStatus.COMPLETED,
        changed_by=changed_by,
        notes=notes or "Order completed.",
    )
    # A completed order should never remain in pending payment state.
    if completed_order.payment_status == PaymentStatus.PENDING:
        completed_order.payment_status = PaymentStatus.PAID
        completed_order.paid_at = completed_order.paid_at or timezone.now()
        completed_order.save(update_fields=["payment_status", "paid_at", "updated_at"])
    return completed_order


# ─────────────────────────────────────────────────────────────
#  7.  Refund
# ─────────────────────────────────────────────────────────────

@transaction.atomic
def mark_refunded(
    *,
    order: Order,
    reason: str = "",
    changed_by=None,
) -> Order:
    order.payment_status = PaymentStatus.REFUNDED
    order.save(update_fields=["payment_status"])
    if order.status == OrderStatus.REFUNDED:
        return order
    return _apply_transition(
        order=order,
        new_status=OrderStatus.REFUNDED,
        changed_by=changed_by,
        notes=reason or "Refund issued.",
    )


@transaction.atomic
def mark_partially_refunded(
    *,
    order: Order,
    reason: str = "",
    changed_by=None,
) -> Order:
    """
    Mark an order as partially refunded without closing it as fully refunded.
    """
    order.payment_status = PaymentStatus.PARTIALLY_REFUNDED
    order.save(update_fields=["payment_status"])
    if order.status in {OrderStatus.PARTIALLY_REFUNDED, OrderStatus.REFUNDED}:
        return order
    return _apply_transition(
        order=order,
        new_status=OrderStatus.PARTIALLY_REFUNDED,
        changed_by=changed_by,
        notes=reason or "Partial refund issued.",
    )


# ─────────────────────────────────────────────────────────────
#  Private helpers
# ─────────────────────────────────────────────────────────────

def _commit_open_reservations(*, order: Order, notes: str, changed_by=None) -> None:
    """
    Commit whatever stock this order still holds; do nothing if it holds none.

    commit_reservation raises when there are no active holds. That is right for
    shipping, but a finished order often has none left: shipping already
    committed them, or the sale was quick items only and never reserved any.
    """
    if not get_active_reservations_for_order(str(order.id)).exists():
        return
    commit_reservation(order_id=str(order.id), notes=notes, created_by=changed_by)


def _create_order_hampers(*, order: Order, cart) -> dict:
    """OrderHamper per CartHamper, with a snapshot of the box design. {cart_hamper_id: OrderHamper}."""
    from .models import OrderHamper

    created = {}
    for hamper in (
        cart.hampers
        .select_related("template__box_variant")
        .prefetch_related("template__slots__category")
        .order_by("created_at")
    ):
        template = hamper.template
        created[hamper.id] = OrderHamper.objects.create(
            order=order,
            template=template,
            gift_message=hamper.gift_message,
            template_snapshot={
                "id": str(template.id),
                "name": template.name,
                "slug": template.slug,
                "box_sku": template.box_variant.sku,
                "slots": [
                    {
                        "category": slot.category.name,
                        "label": slot.label or slot.category.name,
                        "quantity": slot.quantity,
                    }
                    for slot in template.slots.all()
                ],
            },
        )
    return created


def _build_temp_cart_from_items(items: list[dict], hampers: list[dict] | None = None) -> tuple[Cart, list[CartItem]]:
    """
    A throwaway cart for admin / POS orders.

    `items` are loose lines, merged by variant exactly as before. `hampers`
    ([{template_id, gift_message, items: [{variant_id, quantity}]}]) are built
    as hamper groups and are NOT merged with loose lines — the same earring can
    be sold loose and inside a hamper on one bill.
    """
    hampers = hampers or []
    if not items and not hampers:
        raise ValidationError("At least one item is required.")

    merged: dict[str, int] = {}
    for row in items or []:
        variant_id = str(row.get("variant_id", "")).strip()
        quantity = int(row.get("quantity", 0) or 0)
        if not variant_id or quantity < 1:
            raise ValidationError("Each order item must include variant_id and quantity >= 1.")
        merged[variant_id] = merged.get(variant_id, 0) + quantity

    hamper_variant_ids: list[str] = []
    for hamper in hampers:
        for row in hamper.get("items") or []:
            variant_id = str(row.get("variant_id", "")).strip()
            quantity = int(row.get("quantity", 0) or 0)
            if not variant_id or quantity < 1:
                raise ValidationError("Each hamper item must include variant_id and quantity >= 1.")
            hamper_variant_ids.append(variant_id)

    variant_ids = list(dict.fromkeys([*merged.keys(), *hamper_variant_ids]))
    variants = {
        str(v.id): v
        for v in ProductVariant.objects.select_related("product__category__parent").filter(
            id__in=variant_ids,
            is_active=True,
            product__is_active=True,
            # A soft-deleted product must not be sellable, at the counter or
            # anywhere else. Filtering here means such a variant lands in
            # `missing` and the order is refused rather than quietly placed.
            product__deleted_at__isnull=True,
        )
    }
    missing = [vid for vid in variant_ids if vid not in variants]
    if missing:
        raise ValidationError(f"Some variants are invalid or inactive: {', '.join(missing)}")

    temp_cart = Cart.objects.create(
        user=None,
        session_key=f"admin-order-{uuid.uuid4()}",
        status="active",
    )
    created_items: list[CartItem] = []
    for vid, qty in merged.items():
        variant = variants[vid]
        created_items.append(
            CartItem.objects.create(
                cart=temp_cart,
                variant=variant,
                quantity=qty,
                unit_price=variant.effective_price,
                compare_at_price=variant.display_compare_at_price,
            )
        )

    if hampers:
        from apps.cart import hampers as hamper_services
        from apps.catalog import hampers as catalog_hampers

        for hamper in hampers:
            template = catalog_hampers.get_template(template_id=hamper.get("template_id"), active_only=True)
            if template is None:
                raise ValidationError("A hamper box on this sale is not available.")
            contents = [
                (variants[str(row["variant_id"]).strip()], int(row["quantity"]))
                for row in hamper.get("items") or []
            ]
            hamper_services.build_hamper(
                cart=temp_cart,
                template=template,
                contents=contents,
                gift_message=hamper.get("gift_message", ""),
            )
        created_items = list(
            temp_cart.items.select_related("variant__product__category", "hamper_slot__category")
            .order_by("created_at")
        )

    return temp_cart, created_items


def _advance_admin_order_status(*, order: Order, target_status: str, changed_by=None) -> Order:
    """
    Optionally advance a newly placed admin order to a later state.
    """
    target = (target_status or OrderStatus.PLACED).lower()
    if target == OrderStatus.PLACED:
        return order
    if target == OrderStatus.CANCELLED:
        return cancel_order(order=order, changed_by=changed_by, reason="Cancelled during admin create flow.")
    if target == OrderStatus.PAID:
        return mark_paid(order=order, changed_by=changed_by)
    if target == OrderStatus.PROCESSING:
        mark_paid(order=order, changed_by=changed_by)
        return _apply_transition(order=order, new_status=OrderStatus.PROCESSING, changed_by=changed_by, notes="Processing from admin create flow.")
    if target == OrderStatus.SHIPPED:
        mark_paid(order=order, changed_by=changed_by)
        _apply_transition(
            order=order,
            new_status=OrderStatus.PROCESSING,
            changed_by=changed_by,
            notes="Processing from admin create flow.",
        )
        return mark_shipped(order=order, changed_by=changed_by)
    if target == OrderStatus.DELIVERED:
        mark_paid(order=order, changed_by=changed_by)
        _apply_transition(
            order=order,
            new_status=OrderStatus.PROCESSING,
            changed_by=changed_by,
            notes="Processing from admin create flow.",
        )
        mark_shipped(order=order, changed_by=changed_by)
        return mark_delivered(order=order, changed_by=changed_by)
    if target == OrderStatus.COMPLETED:
        mark_paid(order=order, changed_by=changed_by)
        _apply_transition(
            order=order,
            new_status=OrderStatus.PROCESSING,
            changed_by=changed_by,
            notes="Processing from admin create flow.",
        )
        mark_shipped(order=order, changed_by=changed_by)
        mark_delivered(order=order, changed_by=changed_by)
        return mark_completed(order=order, changed_by=changed_by, notes="Completed from admin create flow.")
    if target == OrderStatus.REFUNDED:
        mark_paid(order=order, changed_by=changed_by)
        _apply_transition(
            order=order,
            new_status=OrderStatus.PROCESSING,
            changed_by=changed_by,
            notes="Processing from admin create flow.",
        )
        mark_shipped(order=order, changed_by=changed_by)
        mark_delivered(order=order, changed_by=changed_by)
        mark_completed(order=order, changed_by=changed_by, notes="Completed before refund in admin create flow.")
        return mark_refunded(order=order, changed_by=changed_by, reason="Refunded from admin create flow.")
    raise ValidationError(f"Unsupported target status '{target_status}' for admin item-based order create.")

def _apply_transition(
    *,
    order: Order,
    new_status: str,
    changed_by=None,
    notes: str = "",
) -> Order:
    """
    Apply a status transition after validating it against STATE_TRANSITIONS.
    Writes an immutable OrderStatusHistory entry.
    """
    # Ask the order, not the raw map: can_transition_to adds the one sanctioned
    # exception (a paid carry-away counter sale closing straight to COMPLETED).
    # Checking STATE_TRANSITIONS directly here refused that move, which rolled
    # back the final tender of every fully-paid counter sale.
    if not order.can_transition_to(new_status):
        raise ConflictError(
            f"Invalid transition: '{order.status}' → '{new_status}' "
            f"for order '{order.order_number}'."
        )

    old_status = order.status

    # Update status + event-specific timestamp
    order.status = new_status
    update_fields = ["status", "updated_at"]

    if new_status == OrderStatus.PLACED:
        order.placed_at = timezone.now()
        update_fields.append("placed_at")
    elif new_status == OrderStatus.CANCELLED:
        order.cancelled_at = timezone.now()
        update_fields.append("cancelled_at")

    order.save(update_fields=update_fields)

    # Immutable history entry
    OrderStatusHistory.objects.create(
        order=order,
        from_status=old_status,
        to_status=new_status,
        changed_by=changed_by,
        notes=notes,
    )

    logger.info(
        "order_status_changed",
        order_id=str(order.id),
        order_number=order.order_number,
        from_status=old_status,
        to_status=new_status,
        user_id=str(changed_by.id) if changed_by else "system",
    )
    log_activity(
        user=changed_by,
        actor_type=(
            ActorType.ADMIN
            if getattr(changed_by, "role", "") == "admin"
            else ActorType.STAFF
            if getattr(changed_by, "role", "") == "staff"
            else ActorType.SYSTEM
        ),
        action=AuditAction.STATUS_CHANGE,
        entity_type="order",
        entity_id=str(order.id),
        description=f"Order {order.order_number} moved from {old_status} to {new_status}",
        metadata={
            "order_number": order.order_number,
            "from_status": old_status,
            "to_status": new_status,
            "notes": notes,
        },
    )
    return order



# ─────────────────────────────────────────────────────────────
#  Store pickup
# ─────────────────────────────────────────────────────────────

STORE_PICKUP_SETTING = "checkout_store_pickup_enabled"


def store_pickup_enabled() -> bool:
    """Admin switch for "Pick up from store" (website checkout and POS)."""
    from apps.features.services import get_setting

    value = get_setting(STORE_PICKUP_SETTING, default=True)
    if isinstance(value, str):
        return value.strip().lower() in ("true", "1", "yes")
    return bool(value)


@transaction.atomic
def mark_ready_for_pickup(*, order: Order, changed_by=None) -> Order:
    """Staff: the order is ready at the shop. Tells the customer once."""
    order = Order.objects.select_for_update().get(pk=order.pk)
    if order.fulfilment_type != FulfilmentType.PICKUP:
        raise ValidationError("Only store-pickup orders can be marked ready for pickup.")
    if order.status not in (OrderStatus.PAID, OrderStatus.PROCESSING):
        raise ValidationError("Only a paid order that hasn't been collected can be marked ready.")
    first_time = order.ready_for_pickup_at is None
    order.ready_for_pickup_at = timezone.now()
    order.save(update_fields=["ready_for_pickup_at", "updated_at"])
    if order.status == OrderStatus.PAID:
        order = _apply_transition(
            order=order, new_status=OrderStatus.PROCESSING, changed_by=changed_by,
            notes="Ready for pickup at the store.",
        )
    else:
        OrderStatusHistory.objects.create(
            order=order, from_status=order.status, to_status=order.status,
            changed_by=changed_by, notes="Ready for pickup at the store.",
        )
    if first_time:
        transaction.on_commit(lambda: _queue_ready_for_pickup_email(order=order))
    return order


def _queue_ready_for_pickup_email(*, order: Order) -> None:
    recipient_email, customer_name = _resolve_order_recipient(order)
    if not recipient_email:
        return
    try:
        from apps.personalisation.tasks import send_branded_email_task

        send_branded_email_task.delay(
            template_name="emails/order_ready_for_pickup.html",
            subject="Your Aurora Blings order is ready for pickup",
            recipient=recipient_email,
            email_type="order_ready_for_pickup",
            context={
                "customer_name": customer_name,
                "order_number": order.order_number,
                "order_url": f"/account/orders/{order.id}",
            },
        )
    except Exception:
        logger.warning("ready_for_pickup_email_failed", order_id=str(order.id), exc_info=True)


@transaction.atomic
def mark_collected(*, order: Order, changed_by=None) -> Order:
    """Staff: the customer collected a store-pickup order. This is its delivery."""
    order = Order.objects.select_for_update().get(pk=order.pk)
    if order.fulfilment_type != FulfilmentType.PICKUP:
        raise ValidationError("Only store-pickup orders can be marked collected.")
    if order.status not in (OrderStatus.PAID, OrderStatus.PROCESSING):
        raise ValidationError("This order can't be marked collected in its current state.")
    order.delivered_at = timezone.now()
    order.fulfillment_method = FulfillmentMethod.COUNTER
    order.save(update_fields=["delivered_at", "fulfillment_method", "updated_at"])
    _commit_open_reservations(order=order, notes="Collected from the store", changed_by=changed_by)
    return _apply_transition(
        order=order, new_status=OrderStatus.DELIVERED, changed_by=changed_by,
        notes="Collected from the store.",
    )
