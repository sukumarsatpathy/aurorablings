import re
from decimal import Decimal

from rest_framework import serializers

from apps.accounts.serializers import OccasionDateValidationMixin
from apps.pos.models import POSCashMovement, POSExpense, POSQuickItem, POSShift, POSTerminal


class POSTerminalSerializer(serializers.ModelSerializer):
    """
    Read shape. The counter only needs the first five fields; the settings screen
    needs to know whether a terminal is in use before anyone deactivates or
    deletes it, so those counts are derived here rather than guessed in the UI.
    """

    has_open_shift = serializers.SerializerMethodField()
    shift_count = serializers.SerializerMethodField()
    order_count = serializers.SerializerMethodField()

    class Meta:
        model = POSTerminal
        fields = [
            "id", "code", "name", "location", "is_active", "created_at",
            "has_open_shift", "shift_count", "order_count",
        ]
        read_only_fields = ["id", "created_at"]

    def get_has_open_shift(self, terminal) -> bool:
        return terminal.shifts.filter(status="open").exists()

    def get_shift_count(self, terminal) -> int:
        return terminal.shifts.count()

    def get_order_count(self, terminal) -> int:
        return terminal.orders.count()


class POSTerminalWriteSerializer(serializers.ModelSerializer):
    """
    Write shape. ``code`` is printed on receipts and used by staff to tell one
    till from another, so it is normalised to upper case here — otherwise
    "stall-01" and "STALL-01" are two terminals and the uniqueness constraint
    never notices.
    """

    class Meta:
        model = POSTerminal
        fields = ["code", "name", "location", "is_active"]

    def validate_code(self, value):
        code = (value or "").strip().upper()
        if not code:
            raise serializers.ValidationError("A code is required.")
        if not re.fullmatch(r"[A-Z0-9][A-Z0-9._-]*", code):
            raise serializers.ValidationError(
                "Use letters, digits, dot, dash or underscore only, e.g. STALL-01."
            )
        clash = POSTerminal.objects.filter(code=code)
        if self.instance is not None:
            clash = clash.exclude(pk=self.instance.pk)
        if clash.exists():
            raise serializers.ValidationError("A terminal with this code already exists.")
        return code

    def validate_name(self, value):
        name = (value or "").strip()
        if not name:
            raise serializers.ValidationError("A name is required.")
        return name


class POSCashMovementSerializer(serializers.ModelSerializer):
    class Meta:
        model = POSCashMovement
        fields = ["id", "movement_type", "amount", "reason", "order", "created_at"]


class POSShiftSerializer(serializers.ModelSerializer):
    terminal_code = serializers.CharField(source="terminal.code", read_only=True)
    opened_by_name = serializers.CharField(source="opened_by.email", read_only=True)
    cash_movements = POSCashMovementSerializer(many=True, read_only=True)

    # Live figures, derived rather than stored, so the counter always sees the
    # ledger's answer rather than a cached one.
    cash_taken = serializers.SerializerMethodField()
    expected_cash_now = serializers.SerializerMethodField()
    part_paid_orders = serializers.SerializerMethodField()

    class Meta:
        model = POSShift
        fields = [
            "id", "terminal", "terminal_code", "status",
            "opened_by", "opened_by_name", "opened_at", "opening_float",
            "closed_by", "closed_at", "counted_cash", "expected_cash", "variance",
            "close_note", "cash_taken", "expected_cash_now", "part_paid_orders",
            "cash_movements",
        ]

    def get_cash_taken(self, shift):
        from apps.pos import services
        return str(services.cash_taken(shift))

    def get_expected_cash_now(self, shift):
        from apps.pos import services
        return str(services.expected_cash(shift))

    def get_part_paid_orders(self, shift):
        from apps.pos import services
        return [
            {"id": str(o.id), "order_number": o.order_number, "grand_total": str(o.grand_total)}
            for o in services.open_part_paid_orders(shift)
        ]


class OpenShiftSerializer(serializers.Serializer):
    terminal = serializers.UUIDField()
    opening_float = serializers.DecimalField(max_digits=12, decimal_places=2, default=0)


class CloseShiftSerializer(serializers.Serializer):
    counted_cash = serializers.DecimalField(max_digits=12, decimal_places=2)
    note = serializers.CharField(required=False, allow_blank=True, max_length=255)
    force = serializers.BooleanField(default=False)


class CashMovementCreateSerializer(serializers.Serializer):
    movement_type = serializers.ChoiceField(choices=["pay_in", "pay_out", "refund"])
    amount = serializers.DecimalField(max_digits=12, decimal_places=2)
    reason = serializers.CharField(max_length=255)
    order = serializers.UUIDField(required=False, allow_null=True)


class CashTenderSerializer(serializers.Serializer):
    """
    Note what is *not* here: the order total, or any price. The counter tells us
    how much cash it took; what the sale is worth is the server's business.
    """
    order = serializers.UUIDField()
    amount_applied = serializers.DecimalField(max_digits=12, decimal_places=2)
    cash_received = serializers.DecimalField(max_digits=12, decimal_places=2, required=False)


class UpiTenderSerializer(serializers.Serializer):
    """
    Staff confirming a Paytm UPI payment they heard on the Soundbox.

    No amount: the server credits the outstanding balance, exactly as the QR
    was drawn for it. The reference is the reconciliation key and is required.
    """
    order = serializers.UUIDField()
    reference = serializers.CharField(max_length=40, trim_whitespace=True)
    # Which merchant device took it. Optional so older tills (Paytm only) keep working.
    provider = serializers.ChoiceField(choices=["paytm", "phonepe"], required=False, default="paytm")
    # Only for an advance: less than the balance. Omitted = the whole balance.
    amount = serializers.DecimalField(max_digits=12, decimal_places=2, required=False, allow_null=True)


class VoidSaleSerializer(serializers.Serializer):
    reason = serializers.CharField(max_length=255)


class POSLineItemSerializer(serializers.Serializer):
    """
    What the counter is allowed to say about a line: which variant, how many.
    Notably absent: price. That is the server's to decide.
    """
    variant_id = serializers.UUIDField(required=False)
    # A photographed piece with no barcode (POSQuickItem). Exactly one of the
    # two ids is given per line; the price comes from the server either way.
    quick_item_id = serializers.UUIDField(required=False)
    quantity = serializers.IntegerField(min_value=1, max_value=999)
    # Optional price for THIS sale only. The server checks it
    # against the staff discount ceiling; a reason is required.
    price = serializers.DecimalField(max_digits=12, decimal_places=2, min_value=Decimal("0.01"),
                                     required=False, allow_null=True)
    price_reason = serializers.CharField(max_length=40, required=False, allow_blank=True)

    def validate(self, attrs):
        if bool(attrs.get("variant_id")) == bool(attrs.get("quick_item_id")):
            raise serializers.ValidationError("Each line needs either variant_id or quick_item_id.")
        return attrs


class POSHamperItemSerializer(serializers.Serializer):
    variant_id = serializers.UUIDField()
    quantity = serializers.IntegerField(min_value=1, max_value=50)


class POSHamperSerializer(serializers.Serializer):
    """A hamper rung up at the counter: which box, and what was packed in it."""
    template_id = serializers.UUIDField()
    gift_message = serializers.CharField(required=False, allow_blank=True, max_length=300, default="")
    items = POSHamperItemSerializer(many=True)


class POSQuoteSerializer(serializers.Serializer):
    # May be empty when the sale is only hampers.
    items = POSLineItemSerializer(many=True, required=False, default=list)
    # Optional; an existing caller that never sends it behaves exactly as before.
    hampers = POSHamperSerializer(many=True, required=False, default=list)
    coupon_code = serializers.CharField(required=False, allow_blank=True, max_length=50)
    # A quote has to know how the goods are leaving, because that decides whether
    # shipping is charged. Defaulted, so an existing caller keeps working.
    fulfilment_type = serializers.ChoiceField(choices=["carry_away", "ship", "pickup"], default="carry_away")

    def validate(self, attrs):
        attrs = super().validate(attrs)
        if not attrs.get("items") and not attrs.get("hampers"):
            raise serializers.ValidationError({"items": ["A sale needs at least one item."]})
        return attrs


class BillDiscountSerializer(serializers.Serializer):
    """A discount on the whole bill, chosen in the cart: a percent or an amount."""
    percent = serializers.DecimalField(max_digits=5, decimal_places=2, min_value=Decimal("0.01"), required=False)
    amount = serializers.DecimalField(max_digits=12, decimal_places=2, min_value=Decimal("0.01"), required=False)
    reason = serializers.CharField(max_length=50)

    def validate(self, attrs):
        if (attrs.get("percent") is None) == (attrs.get("amount") is None):
            raise serializers.ValidationError("Give either a percent or an amount.")
        return attrs


class POSOrderCreateSerializer(OccasionDateValidationMixin, POSQuoteSerializer):
    bill_discount = BillDiscountSerializer(required=False, allow_null=True)
    # A manager's login, only when a discount on this sale is past the staff limit.
    approver_email = serializers.EmailField(required=False, allow_blank=True)
    approver_password = serializers.CharField(required=False, allow_blank=True, trim_whitespace=False)
    shift = serializers.UUIDField()
    contact_name = serializers.CharField(required=False, allow_blank=True, max_length=150)
    contact_phone = serializers.CharField(required=False, allow_blank=True, max_length=20)
    contact_email = serializers.EmailField(required=False, allow_blank=True)
    # Optional occasion dates taken at the counter, validated by exactly the
    # rules the storefront and admin use — the till is not a way around the
    # age floor or the no-future-dates rule.
    #
    # The mixin's validators are named for the User fields, so these are too;
    # the view maps them onto the order's contact_* columns.
    date_of_birth = serializers.DateField(
        required=False, allow_null=True, source="contact_date_of_birth",
    )
    anniversary_date = serializers.DateField(
        required=False, allow_null=True, source="contact_anniversary_date",
    )
    # Separate from the address itself: staff may take an email purely to send
    # the receipt, without the customer wanting a login.
    create_account = serializers.BooleanField(default=True)
    shipping_address = serializers.DictField(required=False)
    # An open advance to put on this sale.
    advance = serializers.UUIDField(required=False, allow_null=True)
    notes = serializers.CharField(required=False, allow_blank=True, max_length=500)


class ManualDiscountSerializer(serializers.Serializer):
    percent = serializers.DecimalField(max_digits=5, decimal_places=2, required=False)
    amount = serializers.DecimalField(max_digits=12, decimal_places=2, required=False)
    reason = serializers.CharField(max_length=50)
    # Present only when the discount exceeds the staff ceiling. A manager types
    # their own credentials at the counter; there is no separate PIN to leak.
    approver_email = serializers.EmailField(required=False, allow_blank=True)
    approver_password = serializers.CharField(required=False, allow_blank=True)


# ─────────────────────────────────────────────────────────────
#  Quick items
# ─────────────────────────────────────────────────────────────

class QuickItemWriteSerializer(serializers.Serializer):
    name = serializers.CharField(max_length=150)
    price = serializers.DecimalField(max_digits=12, decimal_places=2, min_value=Decimal("0.01"))
    quantity = serializers.IntegerField(min_value=0, max_value=99999, default=1)
    image = serializers.ImageField(required=False, allow_null=True)
    is_active = serializers.BooleanField(required=False)


def _media_url(field, request):
    if not field:
        return None
    from core.media import build_media_url

    try:
        return build_media_url(field, request=request)
    except Exception:
        return None


class QuickItemSerializer(serializers.ModelSerializer):
    image = serializers.SerializerMethodField()
    created_by = serializers.SerializerMethodField()

    class Meta:
        model = POSQuickItem
        fields = ["id", "name", "price", "quantity", "image", "is_active", "created_by", "created_at"]

    def get_image(self, obj):
        return _media_url(obj.image, self.context.get("request"))

    def get_created_by(self, obj):
        return getattr(obj.created_by, "email", "") if obj.created_by_id else ""


class QuickItemManageSerializer(QuickItemSerializer):
    """Admin list: adds how many were sold (0 = can be deleted)."""
    sold_units = serializers.SerializerMethodField()
    can_delete = serializers.SerializerMethodField()

    class Meta(QuickItemSerializer.Meta):
        fields = QuickItemSerializer.Meta.fields + ["sold_units", "can_delete"]

    def get_sold_units(self, obj):
        return int(getattr(obj, "sold_units", 0) or 0)

    def get_can_delete(self, obj):
        return int(getattr(obj, "sold_lines", 0) or 0) == 0


# ─────────────────────────────────────────────────────────────
#  Expenses
# ─────────────────────────────────────────────────────────────

class ExpenseCreateSerializer(serializers.Serializer):
    payment_mode = serializers.ChoiceField(choices=["cash", "upi"])
    amount = serializers.DecimalField(max_digits=12, decimal_places=2, min_value=Decimal("0.01"))
    remarks = serializers.CharField(max_length=500)
    bill_image = serializers.ImageField(required=False, allow_null=True)
    upi_reference = serializers.CharField(required=False, allow_blank=True, max_length=64)
    shift = serializers.UUIDField(required=False, allow_null=True)


class ExpenseVoidSerializer(serializers.Serializer):
    reason = serializers.CharField(max_length=255)


class ExpenseSerializer(serializers.ModelSerializer):
    bill_image = serializers.SerializerMethodField()
    created_by = serializers.SerializerMethodField()
    voided_by = serializers.SerializerMethodField()
    terminal = serializers.SerializerMethodField()
    is_voided = serializers.BooleanField(read_only=True)

    class Meta:
        model = POSExpense
        fields = [
            "id", "payment_mode", "amount", "remarks", "bill_image", "upi_reference",
            "shift", "terminal", "created_by", "created_at",
            "is_voided", "voided_at", "voided_by", "void_reason",
        ]

    def get_bill_image(self, obj):
        return _media_url(obj.bill_image, self.context.get("request"))

    def get_created_by(self, obj):
        return getattr(obj.created_by, "email", "") if obj.created_by_id else ""

    def get_voided_by(self, obj):
        return getattr(obj.voided_by, "email", "") if obj.voided_by_id else ""

    def get_terminal(self, obj):
        return obj.shift.terminal.code if obj.shift_id else ""


class BookOrderSerializer(serializers.Serializer):
    shift = serializers.UUIDField(required=False, allow_null=True)
    due_date = serializers.DateField()
    note = serializers.CharField(max_length=255, required=False, allow_blank=True, default="")


class CancelBookingSerializer(serializers.Serializer):
    reason = serializers.CharField(max_length=255)


class TakeAdvanceSerializer(serializers.Serializer):
    id = serializers.UUIDField()
    shift = serializers.UUIDField()
    contact_name = serializers.CharField(max_length=150)
    contact_phone = serializers.CharField(max_length=20)
    contact_email = serializers.EmailField(required=False, allow_blank=True, default="")
    amount = serializers.DecimalField(max_digits=12, decimal_places=2, min_value=Decimal("0.01"))
    method = serializers.ChoiceField(choices=["cash", "paytm", "phonepe"])
    upi_reference = serializers.CharField(max_length=64, required=False, allow_blank=True, default="")
    expected_date = serializers.DateField()
    note = serializers.CharField(max_length=255, required=False, allow_blank=True, default="")


class CancelAdvanceSerializer(serializers.Serializer):
    reason = serializers.CharField(max_length=255)
    mistake = serializers.BooleanField(default=False)


class CatalogueEditSerializer(serializers.Serializer):
    product_name = serializers.CharField(max_length=255, required=False)
    price = serializers.DecimalField(max_digits=12, decimal_places=2, min_value=Decimal("0.01"), required=False)
    on_hand = serializers.IntegerField(min_value=0, max_value=99999, required=False)
    stock_reason = serializers.CharField(max_length=200, required=False, allow_blank=True, default="")


# ── Held bills ───────────────────────────────────────────────
# The cart as the till had it. Shape only: products, prices and stock are
# checked when the sale is created, like any other cart.

class HeldLineSerializer(serializers.Serializer):
    variant_id = serializers.UUIDField(required=False)
    quick_item_id = serializers.UUIDField(required=False)
    quantity = serializers.IntegerField(min_value=1, max_value=99999)
    price = serializers.DecimalField(max_digits=12, decimal_places=2, min_value=Decimal("0"), required=False)
    price_reason = serializers.CharField(max_length=40, required=False, allow_blank=True)

    def validate(self, attrs):
        if bool(attrs.get("variant_id")) == bool(attrs.get("quick_item_id")):
            raise serializers.ValidationError("Each line is one product or one quick item.")
        return attrs


class HeldHamperItemSerializer(serializers.Serializer):
    variant_id = serializers.UUIDField()
    quantity = serializers.IntegerField(min_value=1, max_value=99999)


class HeldHamperSerializer(serializers.Serializer):
    template_id = serializers.UUIDField()
    gift_message = serializers.CharField(max_length=1000, required=False, allow_blank=True, default="")
    items = HeldHamperItemSerializer(many=True, max_length=200)


class HeldCustomerSerializer(serializers.Serializer):
    id = serializers.CharField(max_length=64, required=False, allow_null=True, allow_blank=True)
    name = serializers.CharField(max_length=255, required=False, allow_null=True, allow_blank=True, default="")
    phone = serializers.CharField(max_length=30, required=False, allow_null=True, allow_blank=True, default="")
    email = serializers.CharField(max_length=254, required=False, allow_null=True, allow_blank=True, default="")
    createAccount = serializers.BooleanField(required=False, allow_null=True, default=False)
    existing = serializers.BooleanField(required=False, allow_null=True)
    orders = serializers.IntegerField(required=False, allow_null=True)
    dateOfBirth = serializers.CharField(max_length=10, required=False, allow_null=True, allow_blank=True)
    anniversaryDate = serializers.CharField(max_length=10, required=False, allow_null=True, allow_blank=True)


class HeldAddressSerializer(serializers.Serializer):
    full_name = serializers.CharField(max_length=255, required=False, allow_blank=True, default="")
    phone = serializers.CharField(max_length=30, required=False, allow_blank=True, default="")
    line1 = serializers.CharField(max_length=255, required=False, allow_blank=True, default="")
    line2 = serializers.CharField(max_length=255, required=False, allow_blank=True, default="")
    city = serializers.CharField(max_length=100, required=False, allow_blank=True, default="")
    state = serializers.CharField(max_length=100, required=False, allow_blank=True, default="")
    pincode = serializers.CharField(max_length=20, required=False, allow_blank=True, default="")


class HeldDataSerializer(serializers.Serializer):
    lines = HeldLineSerializer(many=True, max_length=200)
    hampers = HeldHamperSerializer(many=True, max_length=50)
    customer = HeldCustomerSerializer(required=False, allow_null=True, default=None)
    fulfilment = serializers.ChoiceField(choices=["carry_away", "ship", "pickup"], default="carry_away")
    address = HeldAddressSerializer(required=False, allow_null=True, default=None)
    bill_discount = BillDiscountSerializer(required=False, allow_null=True, default=None)


class HoldBillSerializer(serializers.Serializer):
    id = serializers.UUIDField()
    label = serializers.CharField(max_length=80, required=False, allow_blank=True, default="")
    subtotal = serializers.DecimalField(max_digits=12, decimal_places=2, min_value=Decimal("0"), default=Decimal("0"))
    terminal = serializers.UUIDField(required=False, allow_null=True)
    data = HeldDataSerializer()
