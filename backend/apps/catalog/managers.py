from django.db import models


class PublishedManager(models.Manager):
    """Only active, non-deleted products."""

    def get_queryset(self):
        return (
            super()
            .get_queryset()
            .filter(is_active=True, deleted_at__isnull=True)
        )


class StorefrontManager(PublishedManager):
    """
    Published products a shopper may see on the website.

    On top of `published`, leaves out products whose category (or its parent)
    has "Show on website" switched off. Use `published` for anything that must
    keep working with hidden categories: POS, stock, gift hamper boxes.
    """

    def get_queryset(self):
        from .models import Category

        return super().get_queryset().exclude(
            category_id__in=Category.hidden_from_website().values("id")
        )


class ActiveCategoryManager(models.Manager):
    """Only active (non-hidden) categories."""

    def get_queryset(self):
        return super().get_queryset().filter(is_active=True)
