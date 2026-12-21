"""Serializers for hamper box templates (admin CRUD + public listing)."""

from rest_framework import serializers

from core.media import build_media_url

from .media import photo_for_variant
from .models import HamperSlot, HamperTemplate


class HamperSlotReadSerializer(serializers.ModelSerializer):
    category_id = serializers.UUIDField(source="category.id", read_only=True)
    category_name = serializers.CharField(source="category.name", read_only=True)
    category_slug = serializers.CharField(source="category.slug", read_only=True)
    display_label = serializers.SerializerMethodField()

    class Meta:
        model = HamperSlot
        fields = [
            "id", "category_id", "category_name", "category_slug",
            "quantity", "label", "display_label", "sort_order",
        ]

    def get_display_label(self, obj):
        return obj.label or obj.category.name


class HamperTemplateReadSerializer(serializers.ModelSerializer):
    slots = HamperSlotReadSerializer(many=True, read_only=True)
    capacity = serializers.SerializerMethodField()
    holds_text = serializers.SerializerMethodField()
    box = serializers.SerializerMethodField()

    class Meta:
        model = HamperTemplate
        fields = [
            "id", "name", "slug", "description", "is_active", "sort_order",
            "capacity", "holds_text", "slots", "box", "created_at", "updated_at",
        ]

    def get_capacity(self, obj):
        return sum(slot.quantity for slot in obj.slots.all())

    def get_holds_text(self, obj):
        parts = [f"{slot.quantity} {(slot.label or slot.category.name).lower()}" for slot in obj.slots.all()]
        return "Holds " + ", ".join(parts) if parts else ""

    def get_box(self, obj):
        variant = obj.box_variant
        product = variant.product
        media = photo_for_variant(variant)
        image = getattr(media, "image", None) if media else None
        request = self.context.get("request")
        return {
            "variant_id": str(variant.id),
            "product_id": str(product.id),
            "product_name": product.name,
            "product_slug": product.slug,
            "sku": variant.sku,
            "price": str(variant.effective_price),
            "compare_at_price": (
                str(variant.display_compare_at_price) if variant.display_compare_at_price else None
            ),
            "available_quantity": int(variant.available_quantity),
            "is_active": bool(variant.is_active),
            "image_url": build_media_url(image, request=request) if image else None,
        }


class HamperSlotWriteSerializer(serializers.Serializer):
    category_id = serializers.UUIDField()
    quantity = serializers.IntegerField(min_value=1, max_value=50, default=1)
    label = serializers.CharField(max_length=120, required=False, allow_blank=True, default="")
    sort_order = serializers.IntegerField(min_value=0, max_value=32767, required=False)


class HamperTemplateWriteSerializer(serializers.Serializer):
    box_variant_id = serializers.UUIDField()
    name = serializers.CharField(max_length=120)
    slug = serializers.SlugField(max_length=140, required=False, allow_blank=True)
    description = serializers.CharField(required=False, allow_blank=True, default="")
    is_active = serializers.BooleanField(required=False, default=True)
    sort_order = serializers.IntegerField(min_value=0, max_value=32767, required=False, default=0)
    slots = HamperSlotWriteSerializer(many=True)
