"""
personalisation.models
~~~~~~~~~~~~~~~~~~~~~~

Customer photos for made-to-order pieces (photo keychains, pendants, photo books).

  PhotoTemplate        what a product needs: a fixed set of photos (keychain = 6)
                       or a photo book (A5/A4) whose pages come from a BookDesign.
  ProductPhotoTemplate links a catalogue product to its template (+ optional
                       per-variant page counts for books).
  BookDesign / Page    a Canva layout: pages, photos per page, previews, Canva link.
  PhotoRequest         one private upload link per order.
  PhotoRequestItem     one section per unit of each photo product in the order,
                       with a frozen copy (snapshot) of what it needs.
  PhotoUpload          one customer photo in one box.
  PhotoRequestEvent    history.

The orders and catalog apps are not changed by any of this.
"""

from __future__ import annotations

import uuid

from django.db import models
from django.utils.translation import gettext_lazy as _

from .storage import get_private_storage


class TemplateKind(models.TextChoices):
    FIXED = "fixed", _("Fixed number of photos")
    BOOK = "book", _("Photo book (pages from a design)")


class PhotoTemplate(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    name = models.CharField(max_length=120)
    kind = models.CharField(max_length=10, choices=TemplateKind.choices, default=TemplateKind.FIXED)
    # FIXED: how many photos, and an optional label per box ("Front", "Back").
    photo_count = models.PositiveSmallIntegerField(default=1)
    slot_labels = models.JSONField(default=list, blank=True)
    # BOOK: designs are matched by size and page count.
    book_size = models.CharField(max_length=10, blank=True, help_text="e.g. A5 or A4 (books only).")
    instructions = models.TextField(blank=True)
    min_width = models.PositiveIntegerField(default=600, help_text="Pixels; smaller photos get a blurry-print warning.")
    min_height = models.PositiveIntegerField(default=600)
    production_days = models.PositiveSmallIntegerField(default=1)
    is_active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["name"]

    def __str__(self):
        return self.name


class ProductPhotoTemplate(models.Model):
    product = models.OneToOneField(
        "catalog.Product", on_delete=models.CASCADE, related_name="photo_template_link",
    )
    template = models.ForeignKey(PhotoTemplate, on_delete=models.PROTECT, related_name="product_links")
    # Books: {variant_id: page_count}. When a variant isn't listed, the first
    # number in its name ("8 Pages") is used.
    variant_pages = models.JSONField(default=dict, blank=True)
    updated_at = models.DateTimeField(auto_now=True)

    def __str__(self):
        return f"{self.product_id} → {self.template_id}"


class BookDesign(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    template = models.ForeignKey(PhotoTemplate, on_delete=models.PROTECT, related_name="designs")
    name = models.CharField(max_length=120)
    page_count = models.PositiveSmallIntegerField(help_text="Inside pages, not counting the cover.")
    canva_url = models.URLField(max_length=500, blank=True, help_text="Staff only.")
    sort_order = models.IntegerField(default=0)
    is_active = models.BooleanField(default=True, help_text="Hidden designs stay on existing orders.")
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["sort_order", "name"]

    def __str__(self):
        return self.name


class BookDesignPage(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    design = models.ForeignKey(BookDesign, on_delete=models.CASCADE, related_name="pages")
    position = models.PositiveSmallIntegerField(default=0)
    title = models.CharField(max_length=60, help_text='e.g. "Cover", "Page 1".')
    is_cover = models.BooleanField(default=False)
    photo_count = models.PositiveSmallIntegerField(default=1)
    hint = models.CharField(max_length=200, blank=True)
    preview = models.ImageField(upload_to="personalisation/designs/%Y/%m/", blank=True)

    class Meta:
        ordering = ["position"]


class RequestStatus(models.TextChoices):
    SENT = "sent", _("Link sent")
    IN_PROGRESS = "in_progress", _("Uploading")
    SUBMITTED = "submitted", _("Submitted")
    CHANGES_REQUESTED = "changes_requested", _("Changes requested")
    APPROVED = "approved", _("Approved")
    PRINTED = "printed", _("Printed")
    DONE = "done", _("Delivered / collected")
    REVOKED = "revoked", _("Cancelled")


#: The customer may still change photos in these states.
EDITABLE_STATUSES = {RequestStatus.SENT, RequestStatus.IN_PROGRESS, RequestStatus.CHANGES_REQUESTED}


class PhotoRequest(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    token = models.CharField(max_length=64, unique=True)
    order = models.OneToOneField(
        "orders.Order", null=True, blank=True, on_delete=models.SET_NULL, related_name="photo_request",
    )
    order_number = models.CharField(max_length=64, blank=True)
    customer_name = models.CharField(max_length=150, blank=True)
    customer_phone = models.CharField(max_length=20, blank=True)
    customer_email = models.EmailField(blank=True)
    status = models.CharField(max_length=20, choices=RequestStatus.choices, default=RequestStatus.SENT, db_index=True)
    expires_at = models.DateTimeField()
    first_opened_at = models.DateTimeField(null=True, blank=True)
    submitted_at = models.DateTimeField(null=True, blank=True)
    approved_at = models.DateTimeField(null=True, blank=True)
    approved_by = models.ForeignKey(
        "accounts.User", null=True, blank=True, on_delete=models.SET_NULL, related_name="+",
    )
    printed_at = models.DateTimeField(null=True, blank=True)
    ready_by = models.DateTimeField(null=True, blank=True, db_index=True)
    ready_by_manual = models.BooleanField(default=False)
    link_emailed_at = models.DateTimeField(null=True, blank=True)
    reminder_sent_at = models.DateTimeField(null=True, blank=True)
    revoked_at = models.DateTimeField(null=True, blank=True)
    photos_deleted_at = models.DateTimeField(null=True, blank=True)
    admin_notes = models.TextField(blank=True)
    created_by = models.ForeignKey(
        "accounts.User", null=True, blank=True, on_delete=models.SET_NULL, related_name="+",
    )
    created_at = models.DateTimeField(auto_now_add=True, db_index=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-created_at"]

    def __str__(self):
        return f"Photos for {self.order_number or self.id}"


class PhotoRequestItem(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    request = models.ForeignKey(PhotoRequest, on_delete=models.CASCADE, related_name="items")
    order_item = models.ForeignKey(
        "orders.OrderItem", null=True, blank=True, on_delete=models.SET_NULL, related_name="+",
    )
    position = models.PositiveSmallIntegerField(default=0)
    unit_index = models.PositiveSmallIntegerField(default=1)
    unit_count = models.PositiveSmallIntegerField(default=1)
    product_name = models.CharField(max_length=255)
    variant_name = models.CharField(max_length=255, blank=True)
    template = models.ForeignKey(PhotoTemplate, null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    kind = models.CharField(max_length=10, choices=TemplateKind.choices, default=TemplateKind.FIXED)
    book_size = models.CharField(max_length=10, blank=True)
    page_count = models.PositiveSmallIntegerField(default=0)
    design = models.ForeignKey(BookDesign, null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    # Frozen when the section is created (fixed) or the design is chosen (book):
    # {"design_name", "canva_url", "instructions", "min_width", "min_height",
    #  "production_days", "pages": [{"title", "photo_count", "hint", "labels", "preview"}]}
    snapshot = models.JSONField(default=dict, blank=True)

    class Meta:
        ordering = ["position"]

    @property
    def pages(self) -> list[dict]:
        return list((self.snapshot or {}).get("pages") or [])

    @property
    def photos_needed(self) -> int:
        return sum(int(p.get("photo_count") or 0) for p in self.pages)


def _upload_path(instance, filename):
    return f"personalisation/{instance.item.request_id}/{filename}"


class PhotoUpload(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    item = models.ForeignKey(PhotoRequestItem, on_delete=models.CASCADE, related_name="uploads")
    page_index = models.PositiveSmallIntegerField()
    slot_index = models.PositiveSmallIntegerField()
    original = models.FileField(storage=get_private_storage, upload_to=_upload_path, max_length=255)
    preview = models.FileField(storage=get_private_storage, upload_to=_upload_path, max_length=255, blank=True)
    width = models.PositiveIntegerField(default=0)
    height = models.PositiveIntegerField(default=0)
    bytes = models.PositiveIntegerField(default=0)
    low_res = models.BooleanField(default=False)
    rejected = models.BooleanField(default=False)
    reject_reason = models.CharField(max_length=255, blank=True)
    uploaded_by_staff = models.ForeignKey(
        "accounts.User", null=True, blank=True, on_delete=models.SET_NULL, related_name="+",
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["page_index", "slot_index"]
        constraints = [
            models.UniqueConstraint(fields=["item", "page_index", "slot_index"], name="one_photo_per_box"),
        ]


class PhotoRequestEvent(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    request = models.ForeignKey(PhotoRequest, on_delete=models.CASCADE, related_name="events")
    kind = models.CharField(max_length=40)
    message = models.CharField(max_length=500, blank=True)
    actor = models.ForeignKey("accounts.User", null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at"]
