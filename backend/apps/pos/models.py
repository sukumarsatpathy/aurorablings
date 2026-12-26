"""
pos.models
~~~~~~~~~~

Terminals, shifts and cash movements.

The shift is the piece people skip and then regret.  Without it, "we took about
forty thousand at the Bhubaneswar exhibition" is a feeling; with it, it is a
number with an opening float, a counted close and a recorded variance, per
terminal, per day, per person.
"""

import uuid

from django.db import models
from django.utils.translation import gettext_lazy as _


class POSTerminal(models.Model):
    """A counter. A stall table, a shop till, a staff member's phone."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    code = models.CharField(
        max_length=32, unique=True,
        help_text="Short identifier printed on receipts, e.g. STALL-01.",
    )
    name = models.CharField(max_length=100)
    location = models.CharField(max_length=150, blank=True)
    is_active = models.BooleanField(default=True, db_index=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name = _("POS terminal")
        verbose_name_plural = _("POS terminals")
        ordering = ["code"]

    def __str__(self):
        return f"{self.code} — {self.name}"


class ShiftStatus(models.TextChoices):
    OPEN   = "open",   _("Open")
    CLOSED = "closed", _("Closed")


class POSShift(models.Model):
    """
    One person, one terminal, one stretch of trading, one drawer.

    ``expected_cash`` is not stored as a running total — it is derived from the
    cash tenders and cash movements attached to the shift, so it cannot drift
    away from the ledger.  It is snapshotted onto the row only at close, as the
    record of what was expected at that moment.
    """

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    terminal = models.ForeignKey(POSTerminal, on_delete=models.PROTECT, related_name="shifts")
    status = models.CharField(
        max_length=10, choices=ShiftStatus.choices,
        default=ShiftStatus.OPEN, db_index=True,
    )

    opened_by = models.ForeignKey(
        "accounts.User", on_delete=models.PROTECT, related_name="pos_shifts_opened",
    )
    opened_at = models.DateTimeField(auto_now_add=True, db_index=True)
    opening_float = models.DecimalField(
        max_digits=12, decimal_places=2, default=0,
        help_text="Cash counted into the drawer at open.",
    )

    closed_by = models.ForeignKey(
        "accounts.User", null=True, blank=True,
        on_delete=models.SET_NULL, related_name="pos_shifts_closed",
    )
    closed_at = models.DateTimeField(null=True, blank=True)
    counted_cash = models.DecimalField(max_digits=12, decimal_places=2, null=True, blank=True)
    expected_cash = models.DecimalField(max_digits=12, decimal_places=2, null=True, blank=True)
    variance = models.DecimalField(
        max_digits=12, decimal_places=2, null=True, blank=True,
        help_text="counted - expected. Negative is short.",
    )
    close_note = models.CharField(max_length=255, blank=True)

    class Meta:
        verbose_name = _("POS shift")
        verbose_name_plural = _("POS shifts")
        ordering = ["-opened_at"]
        constraints = [
            # Two open shifts on one terminal means two people counting the same
            # drawer. The database refuses rather than trusting the UI.
            models.UniqueConstraint(
                fields=["terminal"],
                condition=models.Q(status="open"),
                name="uniq_open_shift_per_terminal",
            ),
        ]

    def __str__(self):
        return f"Shift {self.terminal.code} {self.opened_at:%Y-%m-%d %H:%M} ({self.status})"

    @property
    def is_open(self) -> bool:
        return self.status == ShiftStatus.OPEN


class CashMovementType(models.TextChoices):
    PAY_IN  = "pay_in",  _("Pay in")
    PAY_OUT = "pay_out", _("Pay out")
    REFUND  = "refund",  _("Cash refund to customer")


class POSCashMovement(models.Model):
    """
    Cash entering or leaving the drawer for a reason that is not a sale.

    A cash refund on a voided part-paid sale is the case that matters: the money
    physically leaves, and without a row here the shift closes short and nobody
    can say why.  ``amount`` is always positive; the type carries the direction.
    """

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    shift = models.ForeignKey(POSShift, on_delete=models.CASCADE, related_name="cash_movements")
    movement_type = models.CharField(max_length=20, choices=CashMovementType.choices)
    amount = models.DecimalField(max_digits=12, decimal_places=2)
    reason = models.CharField(max_length=255)
    order = models.ForeignKey(
        "orders.Order", null=True, blank=True,
        on_delete=models.SET_NULL, related_name="pos_cash_movements",
    )
    created_by = models.ForeignKey(
        "accounts.User", null=True, blank=True,
        on_delete=models.SET_NULL, related_name="pos_cash_movements",
    )
    created_at = models.DateTimeField(auto_now_add=True, db_index=True)

    class Meta:
        verbose_name = _("POS cash movement")
        verbose_name_plural = _("POS cash movements")
        ordering = ["created_at"]
        constraints = [
            models.CheckConstraint(check=models.Q(amount__gt=0), name="cash_movement_amount_positive"),
        ]

    def __str__(self):
        return f"{self.movement_type} {self.amount} ({self.reason})"

    @property
    def signed_amount(self):
        """Positive if it adds to the drawer, negative if it takes from it."""
        return self.amount if self.movement_type == CashMovementType.PAY_IN else -self.amount


# ─────────────────────────────────────────────────────────────
#  Quick items — pieces sold at the counter without a catalogue entry
# ─────────────────────────────────────────────────────────────

class POSQuickItem(models.Model):
    """
    A piece with no barcode and no product page, photographed at the counter.

    Deliberately *not* a catalogue Product: these never reach the website, the
    product admin, the sitemap or the label printer. They exist only so the till
    can sell them with a picture on the bill and a stock count that goes down.

    The price lives here, on the server. A sale line names the quick item and a
    quantity — the tablet still never sends a price.
    """

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    name = models.CharField(max_length=150)
    image = models.ImageField(upload_to="pos/quick-items/%Y/%m/", blank=True)
    price = models.DecimalField(max_digits=12, decimal_places=2)
    #: Pieces on hand. Goes down when a sale is rung up, back up when it is voided.
    quantity = models.PositiveIntegerField(default=1)
    is_active = models.BooleanField(default=True, db_index=True)
    created_by = models.ForeignKey(
        "accounts.User", null=True, blank=True,
        on_delete=models.SET_NULL, related_name="pos_quick_items",
    )
    created_at = models.DateTimeField(auto_now_add=True, db_index=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = _("POS quick item")
        verbose_name_plural = _("POS quick items")
        ordering = ["-created_at"]
        constraints = [
            models.CheckConstraint(check=models.Q(price__gt=0), name="pos_quick_item_price_positive"),
        ]

    def __str__(self):
        return f"{self.name} — ₹{self.price} ({self.quantity} left)"


class POSQuickSaleLine(models.Model):
    """
    Which order line was a quick item, and whether its stock has been put back.

    Kept here rather than as a column on OrderItem so the orders app is untouched:
    the order line itself is an ordinary OrderItem with no variant, which every
    order, invoice and email path already handles (it is the same shape as a
    line whose product was later deleted).
    """

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    order = models.ForeignKey(
        "orders.Order", on_delete=models.CASCADE, related_name="pos_quick_lines",
    )
    order_item = models.OneToOneField(
        "orders.OrderItem", on_delete=models.CASCADE, related_name="pos_quick_line",
    )
    quick_item = models.ForeignKey(
        POSQuickItem, on_delete=models.PROTECT, related_name="sale_lines",
    )
    quantity = models.PositiveIntegerField()
    #: Set once the pieces have gone back on the shelf — makes restocking idempotent.
    restocked_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name = _("POS quick sale line")
        verbose_name_plural = _("POS quick sale lines")
        ordering = ["created_at"]

    def __str__(self):
        return f"{self.quick_item.name} × {self.quantity}"


# ─────────────────────────────────────────────────────────────
#  Expenses
# ─────────────────────────────────────────────────────────────

class ExpensePaymentMode(models.TextChoices):
    CASH = "cash", _("Cash")
    UPI  = "upi",  _("UPI")


class POSExpense(models.Model):
    """
    Money spent on running the shop or stall — tea, transport, packing, rent.

    Cash expenses come out of the drawer, so each writes a ``pay_out`` cash
    movement on the open shift and the close still balances. UPI expenses are
    recorded for the books and leave the drawer alone.

    Never edited or deleted: a mistake is voided, which (for cash) puts the money
    back into the drawer total with a matching ``pay_in``.
    """

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    payment_mode = models.CharField(max_length=10, choices=ExpensePaymentMode.choices)
    amount = models.DecimalField(max_digits=12, decimal_places=2)
    remarks = models.CharField(max_length=500)
    bill_image = models.ImageField(upload_to="pos/expense-bills/%Y/%m/", blank=True)
    upi_reference = models.CharField(max_length=64, blank=True)
    shift = models.ForeignKey(
        POSShift, null=True, blank=True,
        on_delete=models.PROTECT, related_name="expenses",
    )
    cash_movement = models.OneToOneField(
        POSCashMovement, null=True, blank=True,
        on_delete=models.PROTECT, related_name="expense",
    )
    created_by = models.ForeignKey(
        "accounts.User", null=True, blank=True,
        on_delete=models.SET_NULL, related_name="pos_expenses",
    )
    created_at = models.DateTimeField(auto_now_add=True, db_index=True)

    voided_at = models.DateTimeField(null=True, blank=True)
    voided_by = models.ForeignKey(
        "accounts.User", null=True, blank=True,
        on_delete=models.SET_NULL, related_name="pos_expenses_voided",
    )
    void_reason = models.CharField(max_length=255, blank=True)
    void_movement = models.OneToOneField(
        POSCashMovement, null=True, blank=True,
        on_delete=models.PROTECT, related_name="voided_expense",
    )

    class Meta:
        verbose_name = _("POS expense")
        verbose_name_plural = _("POS expenses")
        ordering = ["-created_at"]
        constraints = [
            models.CheckConstraint(check=models.Q(amount__gt=0), name="pos_expense_amount_positive"),
        ]

    def __str__(self):
        return f"{self.get_payment_mode_display()} ₹{self.amount} — {self.remarks[:40]}"

    @property
    def is_voided(self) -> bool:
        return self.voided_at is not None


# ─────────────────────────────────────────────────────────────
#  Receipts — every paper copy that left the thermal printer
# ─────────────────────────────────────────────────────────────

class POSReceiptPrint(models.Model):
    """
    One row per receipt printed, for counter sales and online orders alike.

    The first print of an order is the original; every later one is stamped
    DUPLICATE COPY. Counting on the server rather than on the laptop means a
    reprint from the admin page after a browser refresh is still a duplicate.
    """

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    order = models.ForeignKey(
        "orders.Order", on_delete=models.CASCADE, related_name="receipt_prints",
    )
    copy_number = models.PositiveIntegerField()
    printed_by = models.ForeignKey(
        "accounts.User", null=True, blank=True,
        on_delete=models.SET_NULL, related_name="pos_receipt_prints",
    )
    created_at = models.DateTimeField(auto_now_add=True, db_index=True)

    class Meta:
        verbose_name = _("receipt print")
        verbose_name_plural = _("receipt prints")
        ordering = ["created_at"]

    def __str__(self):
        return f"{self.order_id} copy {self.copy_number}"


# ─────────────────────────────────────────────────────────────
#  Phone photo handoff — laptop shows a QR, phone takes the picture
# ─────────────────────────────────────────────────────────────

class POSPhotoHandoff(models.Model):
    """
    A short-lived, upload-only slot that a phone can post photos into.

    The laptop creates it and shows its token as a QR. Whoever holds the token
    can add a few images until it expires — nothing else: no read of any other
    record, no login. The laptop (signed in as staff) collects the images.
    """

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    token = models.CharField(max_length=64, unique=True)
    created_by = models.ForeignKey(
        "accounts.User", null=True, blank=True,
        on_delete=models.SET_NULL, related_name="pos_photo_handoffs",
    )
    purpose = models.CharField(max_length=40, default="quick_item", blank=True)
    expires_at = models.DateTimeField(db_index=True)
    created_at = models.DateTimeField(auto_now_add=True, db_index=True)

    class Meta:
        verbose_name = _("phone photo handoff")
        verbose_name_plural = _("phone photo handoffs")
        ordering = ["-created_at"]

    def __str__(self):
        return f"handoff {self.id} ({self.photos.count()} photos)"


class POSHandoffPhoto(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    handoff = models.ForeignKey(POSPhotoHandoff, on_delete=models.CASCADE, related_name="photos")
    image = models.ImageField(upload_to="pos/handoff/%Y/%m/")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["created_at"]


# ─────────────────────────────────────────────────────────────
#  Advance bookings
# ─────────────────────────────────────────────────────────────

class POSBooking(models.Model):
    """
    A counter sale that is part-paid on purpose: an advance now, the balance on
    a due date (typically a hamper made to order).

    The order itself is an ordinary POS order and its money lives in the tender
    ledger as always — this row only says "this part-payment is intended", so
    the shift close stops treating it as an abandoned sale, and carries the due
    date and note.

    Rules (decided 2026-12-21):
      * any advance up to the total; the due date is required;
      * the goods are handed over / shipped only once the balance is paid;
      * cancelling forfeits the advance — no refund. The order is cancelled and
        its stock released, but the tenders stay captured.
    """

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    order = models.OneToOneField(
        "orders.Order", on_delete=models.CASCADE, related_name="pos_booking",
    )
    due_date = models.DateField(db_index=True)
    note = models.CharField(max_length=255, blank=True)
    # What had been paid when the booking was made — the advance on the receipt.
    advance_amount = models.DecimalField(max_digits=12, decimal_places=2)
    shift = models.ForeignKey(
        POSShift, null=True, blank=True, on_delete=models.SET_NULL, related_name="bookings",
    )
    created_by = models.ForeignKey(
        "accounts.User", null=True, blank=True, on_delete=models.SET_NULL, related_name="+",
    )
    created_at = models.DateTimeField(auto_now_add=True, db_index=True)
    cancelled_at = models.DateTimeField(null=True, blank=True, db_index=True)
    cancelled_by = models.ForeignKey(
        "accounts.User", null=True, blank=True, on_delete=models.SET_NULL, related_name="+",
    )
    cancel_reason = models.CharField(max_length=255, blank=True)

    # Balance-due reminder emails already sent (one of each, ever).
    reminder_before_sent_at = models.DateTimeField(null=True, blank=True)
    reminder_due_sent_at = models.DateTimeField(null=True, blank=True)
    reminder_overdue_sent_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        verbose_name = _("POS booking")
        verbose_name_plural = _("POS bookings")
        ordering = ["due_date", "created_at"]

    @property
    def is_cancelled(self) -> bool:
        return self.cancelled_at is not None

    def __str__(self):
        return f"Booking {self.order.order_number} — due {self.due_date}"


# ─────────────────────────────────────────────────────────────
#  Held bills
# ─────────────────────────────────────────────────────────────

class POSHeldBill(models.Model):
    """
    A cart put aside while the customer keeps shopping, so the till can serve
    someone else.

    Not an order: nothing is reserved, priced or numbered. ``data`` is the cart
    as the till had it (ids, quantities, delivery choice, customer); opening it
    re-reads today's prices and stock, and the sale is checked and priced by the
    server when it is created, exactly like any other cart.

    Kept on the server so a bill held on the phone can be opened on the laptop.
    The id comes from the till, so a retried request can't hold a bill twice.
    """

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    label = models.CharField(max_length=80, blank=True)
    data = models.JSONField(default=dict)
    item_count = models.PositiveIntegerField(default=0)
    # What the till showed when it was held. For the list only, never charged.
    subtotal = models.DecimalField(max_digits=12, decimal_places=2, default=0)
    terminal = models.ForeignKey(
        POSTerminal, null=True, blank=True, on_delete=models.SET_NULL, related_name="held_bills",
    )
    created_by = models.ForeignKey(
        "accounts.User", null=True, blank=True, on_delete=models.SET_NULL, related_name="+",
    )
    created_at = models.DateTimeField(auto_now_add=True, db_index=True)

    # Opened again, or thrown away. Either way it leaves the list.
    closed_at = models.DateTimeField(null=True, blank=True, db_index=True)
    closed_by = models.ForeignKey(
        "accounts.User", null=True, blank=True, on_delete=models.SET_NULL, related_name="+",
    )
    was_discarded = models.BooleanField(default=False)
    # Which open request took it, so a retry by the same till succeeds.
    claim_key = models.UUIDField(null=True, blank=True)

    class Meta:
        verbose_name = _("POS held bill")
        verbose_name_plural = _("POS held bills")
        ordering = ["created_at"]

    def __str__(self):
        return f"Held bill {self.label or self.id}"


# ─────────────────────────────────────────────────────────────
#  Open advances — money now, products chosen later
# ─────────────────────────────────────────────────────────────

class POSAdvance(models.Model):
    """
    Money a customer leaves before choosing anything ("₹500 for a hamper, we'll
    pick the pieces next week").

    Not an order: nothing is reserved, priced or numbered as a sale. When the
    customer comes back an ordinary cart is rung up and the advance is put on
    that order as an ADVANCE tender (see ``pos.advances``). What is left over
    stays here for their next bill.

    How much is used is never stored — it is the sum of the uses whose tender is
    still captured, so voiding a sale gives the money back by itself.
    """

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    contact_name = models.CharField(max_length=150)
    contact_phone = models.CharField(max_length=20, db_index=True)
    contact_email = models.EmailField(blank=True)
    amount = models.DecimalField(max_digits=12, decimal_places=2)
    method = models.CharField(
        max_length=10, choices=[("cash", _("Cash")), ("paytm", _("Paytm")), ("phonepe", _("PhonePe"))],
    )
    upi_reference = models.CharField(max_length=64, blank=True, db_index=True)
    expected_date = models.DateField(db_index=True, help_text="When the customer plans to choose the products.")
    note = models.CharField(max_length=255, blank=True)
    # The drawer (or UPI day) the money belongs to.
    shift = models.ForeignKey(POSShift, on_delete=models.PROTECT, related_name="advances")
    created_by = models.ForeignKey(
        "accounts.User", null=True, blank=True, on_delete=models.SET_NULL, related_name="+",
    )
    created_at = models.DateTimeField(auto_now_add=True, db_index=True)

    # Cancelled: the unused part is kept by the shop, never refunded.
    kept_amount = models.DecimalField(max_digits=12, decimal_places=2, default=0)
    cancelled_at = models.DateTimeField(null=True, blank=True)
    cancelled_by = models.ForeignKey(
        "accounts.User", null=True, blank=True, on_delete=models.SET_NULL, related_name="+",
    )
    cancel_reason = models.CharField(max_length=255, blank=True)
    # Entered by mistake: as if it was never taken. Same shift only.
    voided_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        verbose_name = _("POS open advance")
        verbose_name_plural = _("POS open advances")
        ordering = ["expected_date", "created_at"]
        constraints = [
            models.CheckConstraint(check=models.Q(amount__gt=0), name="pos_advance_amount_positive"),
        ]

    @property
    def number(self) -> str:
        return f"ADV-{str(self.id)[:8].upper()}"

    def __str__(self):
        return f"{self.number} {self.contact_name} ₹{self.amount}"


class POSAdvanceUse(models.Model):
    """One bill an advance was used on. Counts only while its tender is captured."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    advance = models.ForeignKey(POSAdvance, on_delete=models.PROTECT, related_name="uses")
    tender = models.OneToOneField(
        "payments.OrderTender", on_delete=models.CASCADE, related_name="advance_use",
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name = _("POS advance use")
        verbose_name_plural = _("POS advance uses")
        ordering = ["created_at"]
