"""
Hamper box templates API.

GET    /catalog/hamper-templates/            → active boxes (public, only while
                                               hampers are switched on); staff see all
GET    /catalog/hamper-templates/{id|slug}/  → detail
POST   /catalog/hamper-templates/            → create          [staff+]
PATCH  /catalog/hamper-templates/{id}/       → partial update  [staff+]
DELETE /catalog/hamper-templates/{id}/       → delete unused   [staff+]
GET    /catalog/hamper-templates/box-options/?category=<id>
                                             → variants that can be a box [staff+]
"""

from django.core.exceptions import ValidationError as DjangoValidationError
from rest_framework.decorators import action
from rest_framework.permissions import AllowAny, IsAuthenticated

from apps.accounts.permissions import IsStaffOrAdmin
from core.exceptions import NotFoundError
from core.viewsets import BaseViewSet

from . import hampers
from .hamper_serializers import HamperTemplateReadSerializer, HamperTemplateWriteSerializer


def _is_staff(user) -> bool:
    return bool(
        user and user.is_authenticated
        and str(getattr(user, "role", "")).lower() in {"staff", "admin"}
    )


class HamperTemplateViewSet(BaseViewSet):
    lookup_value_regex = "[^/]+"

    def get_permissions(self):
        if self.action in ("list", "retrieve"):
            return [AllowAny()]
        return [IsAuthenticated(), IsStaffOrAdmin()]

    def _public_visible(self) -> bool:
        return _is_staff(self.request.user) or hampers.hampers_enabled()

    def get_queryset(self):
        return hampers.list_templates(active_only=not _is_staff(self.request.user))

    def _get(self, pk):
        active_only = not _is_staff(self.request.user)
        template = hampers.get_template(template_id=pk, active_only=active_only)
        if template is None:
            template = hampers.get_template(slug=pk, active_only=active_only)
        if template is None or not self._public_visible():
            raise NotFoundError("Hamper not found.")
        return template

    def list(self, request):
        if not self._public_visible():
            return self.paginate(hampers.list_templates().none(), HamperTemplateReadSerializer)
        return self.paginate(self.get_queryset(), HamperTemplateReadSerializer)

    def retrieve(self, request, pk=None):
        template = self._get(pk)
        return self.ok(data=HamperTemplateReadSerializer(template, context={"request": request}).data)

    def create(self, request):
        s = HamperTemplateWriteSerializer(data=request.data)
        s.is_valid(raise_exception=True)
        template = hampers.create_template(**s.validated_data)
        return self.created(data=HamperTemplateReadSerializer(template, context={"request": request}).data)

    def partial_update(self, request, pk=None):
        template = self._get(pk)
        s = HamperTemplateWriteSerializer(data=request.data, partial=True)
        s.is_valid(raise_exception=True)
        template = hampers.update_template(template=template, **s.validated_data)
        return self.ok(data=HamperTemplateReadSerializer(template, context={"request": request}).data)

    def destroy(self, request, pk=None):
        template = self._get(pk)
        hampers.delete_template(template=template)
        return self.ok(message="Hamper deleted.")

    @action(detail=False, methods=["get"], url_path="box-options")
    def box_options(self, request):
        """Variants of products in a category, for picking a hamper's box product."""
        from .models import Category, ProductVariant

        category_id = request.query_params.get("category", "").strip()
        qs = (
            ProductVariant.objects
            .select_related("product", "hamper_template")
            .filter(product__deleted_at__isnull=True)
            .order_by("product__name", "sku")
        )
        if category_id:
            try:
                category = Category.all_objects.get(id=category_id)
            except (Category.DoesNotExist, ValueError, DjangoValidationError):
                raise NotFoundError("Category not found.")
            child_ids = list(Category.all_objects.filter(parent=category).values_list("id", flat=True))
            qs = qs.filter(product__category_id__in=[category.id, *child_ids])
        rows = []
        for variant in qs[:500]:
            template = getattr(variant, "hamper_template", None)
            rows.append({
                "variant_id": str(variant.id),
                "sku": variant.sku,
                "product_name": variant.product.name,
                "variant_name": variant.name or "",
                "price": str(variant.effective_price),
                "is_active": bool(variant.is_active and variant.product.is_active),
                "used_by": {"id": str(template.id), "name": template.name} if template else None,
            })
        return self.ok(data=rows)
