from django.contrib import admin

from .models import BookDesign, BookDesignPage, PhotoRequest, PhotoTemplate, ProductPhotoTemplate


class BookDesignPageInline(admin.TabularInline):
    model = BookDesignPage
    extra = 0


@admin.register(PhotoTemplate)
class PhotoTemplateAdmin(admin.ModelAdmin):
    list_display = ("name", "kind", "photo_count", "book_size", "production_days", "is_active")


@admin.register(BookDesign)
class BookDesignAdmin(admin.ModelAdmin):
    list_display = ("name", "template", "page_count", "is_active", "sort_order")
    inlines = [BookDesignPageInline]


@admin.register(ProductPhotoTemplate)
class ProductPhotoTemplateAdmin(admin.ModelAdmin):
    list_display = ("product", "template")


@admin.register(PhotoRequest)
class PhotoRequestAdmin(admin.ModelAdmin):
    list_display = ("order_number", "customer_name", "status", "ready_by", "created_at")
    list_filter = ("status",)
    readonly_fields = ("token",)
