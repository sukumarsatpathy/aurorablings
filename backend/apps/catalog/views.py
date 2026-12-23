"""
catalog.views
~~~~~~~~~~~~~
Thin viewsets — validate → service → respond.

Public endpoints (list, detail) are open.
Write endpoints require IsAuthenticated + IsStaffOrAdmin.
"""
from django_filters.rest_framework import DjangoFilterBackend
from rest_framework import filters, status
from rest_framework.decorators import action
from rest_framework.parsers import MultiPartParser, FormParser
from rest_framework.permissions import AllowAny, IsAuthenticated

from apps.accounts.permissions import IsStaffOrAdmin
from core.response import success_response, error_response
from core.viewsets import BaseViewSet, ReadOnlyViewSet, FullCRUDViewSet
from core.exceptions import NotFoundError, PermissionDeniedError
from core.media import build_media_url
from core.logging import get_logger
from audit.models import ActorType, AuditAction
from audit.services.activity_logger import log_activity

from . import services, selectors
from .filters import ProductFilter
from .media import photo_for_variant
from .models import (
    Category, Brand, Product, ProductVariant,
    Attribute, AttributeValue, ProductMedia, GlobalAttribute, ProductInfoItem,
)
from .serializers import (
    CategorySerializer, CategoryTreeSerializer,
    BrandSerializer,
    ProductListSerializer, AdminProductListSerializer,
    ProductDetailSerializer, ProductWriteSerializer,
    ProductVariantSerializer, ProductVariantWriteSerializer,
    AttributeSerializer, AttributeValueSerializer,
    ProductAttributeWriteSerializer,
    AttributeAdminSerializer, AttributeAdminWriteSerializer,
    ProductMediaSerializer, DealProductSerializer,
    ProductInfoItemSerializer, ProductInfoItemWriteSerializer, ProductInfoItemReorderSerializer,
    ProductStockNotifyRequestSerializer, ProductStockNotifyRequestWriteSerializer,
    ProductBulkStatusSerializer,
    ProductBulkDeleteSerializer,
    ProductRestoreSerializer,
)

logger = get_logger(__name__)


def _is_catalog_staff(user) -> bool:
    return bool(
        user
        and getattr(user, "is_authenticated", False)
        and getattr(user, "role", "") in {"admin", "staff"}
    )


def _wants_drafts(request) -> bool:
    """
    Drafts are served only when a staff caller *asks* for them.

    Being logged in as an admin is not the ask. The storefront and the admin
    screens share these endpoints, so keying visibility off the session alone
    meant that browsing your own shop while signed in showed inactive products
    on the home page and the listing — visible to the one person least likely
    to notice, and to nobody who could report it.
    """
    if not _is_catalog_staff(request.user):
        return False
    raw = request.query_params.get("include_drafts", "")
    return str(raw).lower() in ("1", "true", "yes")


def _wants_deleted(request) -> bool:
    """
    Soft-deleted products, for the admin's Deleted view.

    Same rule as drafts, and staff-only for the same reason: a deleted product
    is not merely unpublished, it is one nobody outside the admin should be able
    to reach by any route.
    """
    if not _is_catalog_staff(request.user):
        return False
    raw = request.query_params.get("include_deleted", "")
    return str(raw).lower() in ("1", "true", "yes")


# ─────────────────────────────────────────────────────────────
#  Category
# ─────────────────────────────────────────────────────────────

class CategoryViewSet(BaseViewSet):
    """
    GET    /categories/         → flat list
    GET    /categories/tree/    → nested tree
    GET    /categories/{id}/    → detail
    POST   /categories/         → create         [staff+]
    PATCH  /categories/{id}/    → partial update [staff+]
    DELETE /categories/{id}/    → destroy        [staff+]
    """
    queryset = Category.all_objects.all()
    parser_classes = [MultiPartParser, FormParser]

    def get_permissions(self):
        if self.action in ("list", "retrieve", "tree"):
            return [AllowAny()]
        return [IsAuthenticated(), IsStaffOrAdmin()]

    def list(self, request):
        latest = str(request.query_params.get("latest", "")).strip().lower() in {"1", "true", "yes", "on"}
        qs = selectors.get_all_categories(
            active_only=not _is_catalog_staff(request.user),
            latest_first=latest,
        )
        return self.paginate(qs, CategorySerializer)

    def retrieve(self, request, pk=None):
        cat = selectors.get_category_by_id(pk)
        hidden = cat and Category.hidden_from_website().filter(id=cat.id).exists()
        if not cat or (hidden and not _is_catalog_staff(request.user)):
            raise NotFoundError("Category not found.")
        return self.ok(data=CategorySerializer(cat).data)

    @action(detail=False, methods=["get"])
    def tree(self, request):
        roots = selectors.get_all_categories().filter(parent__isnull=True)
        return self.ok(data=CategoryTreeSerializer(roots, many=True).data)

    def create(self, request):
        s = CategorySerializer(data=request.data)
        s.is_valid(raise_exception=True)
        category = services.create_category(**s.validated_data)
        return self.created(data=CategorySerializer(category).data)

    def partial_update(self, request, pk=None):
        category = selectors.get_category_by_id(pk)
        if not category:
            raise NotFoundError("Category not found.")
        s = CategorySerializer(data=request.data, partial=True)
        s.is_valid(raise_exception=True)
        category = services.update_category(category=category, **s.validated_data)
        return self.ok(data=CategorySerializer(category).data)

    def destroy(self, request, pk=None):
        category = selectors.get_category_by_id(pk)
        if not category:
            raise NotFoundError("Category not found.")
        services.delete_category(category=category)
        return self.ok(message="Category deleted.")


# ─────────────────────────────────────────────────────────────
#  Brand
# ─────────────────────────────────────────────────────────────

class BrandViewSet(BaseViewSet):
    queryset = Brand.objects.all()

    def get_permissions(self):
        if self.action in ("list", "retrieve"):
            return [AllowAny()]
        return [IsAuthenticated(), IsStaffOrAdmin()]

    def list(self, request):
        qs = selectors.get_all_brands()
        return self.paginate(qs, BrandSerializer)

    def retrieve(self, request, pk=None):
        brand = selectors.get_brand_by_id(pk)
        if not brand:
            raise NotFoundError("Brand not found.")
        return self.ok(data=BrandSerializer(brand).data)

    def create(self, request):
        s = BrandSerializer(data=request.data)
        s.is_valid(raise_exception=True)
        brand = services.create_brand(**s.validated_data)
        return self.created(data=BrandSerializer(brand).data)


# ─────────────────────────────────────────────────────────────
#  Product
# ─────────────────────────────────────────────────────────────

class ProductViewSet(BaseViewSet):
    """
    GET    /products/           → paginated list (public, filtered)
    GET    /products/{id}/      → full detail   (public)
    GET    /products/slug/{slug}/ → by slug     (public)
    POST   /products/           → create        [staff+]
    PATCH  /products/{id}/      → update        [staff+]
    DELETE /products/{id}/      → soft delete   [staff+]
    GET    /products/{id}/variants/   → variant list
    POST   /products/{id}/variants/   → add variant
    POST   /products/{id}/media/      → upload image
    """

    queryset = Product.all_objects.all()
    filter_backends  = [DjangoFilterBackend, filters.SearchFilter, filters.OrderingFilter]
    filterset_class  = ProductFilter
    search_fields    = ["name", "description", "variants__sku"]
    ordering_fields  = ["created_at", "name"]
    ordering         = ["-created_at"]

    def get_permissions(self):
        if self.action in ("list", "retrieve", "by_slug", "variants", "deals", "info_items", "notify_me", "gallery"):
            return [AllowAny()]
        return [IsAuthenticated(), IsStaffOrAdmin()]

    # ── List ──────────────────────────────────────────────────
    def list(self, request):
        is_staff = _is_catalog_staff(request.user)
        include_drafts = _wants_drafts(request)
        include_deleted = _wants_deleted(request)
        qs = selectors.get_product_list(
            # The published manager filters deleted rows out on its own, so
            # asking for deleted products necessarily means the unfiltered one.
            published_only=not (include_drafts or include_deleted),
            include_deleted=include_deleted,
        )
        qs = self.filter_queryset(qs)
        # Staff get the extra stock_summary column; anonymous shoppers do not.
        # Besides saving a WarehouseStock query per row on the storefront's
        # hottest endpoint, this stops per-SKU inventory levels being served
        # to unauthenticated visitors.
        serializer_class = AdminProductListSerializer if is_staff else ProductListSerializer
        return self.paginate(qs, serializer_class)

    @action(detail=False, methods=["get"])
    def deals(self, request):
        """
        GET /products/deals/ -> returns products with active offers.
        """
        qs = selectors.get_deal_products(limit=10)
        # Use DealProductSerializer which includes variant offer data for the countdown timer
        serializer = DealProductSerializer(qs, many=True, context={"request": request})
        return self.ok(data=serializer.data)

    # ── Detail ────────────────────────────────────────────────
    def retrieve(self, request, pk=None):
        product = selectors.get_product_by_id(pk, published_only=not _wants_drafts(request))
        if not product:
            raise NotFoundError("Product not found.")
        return self.ok(data=ProductDetailSerializer(product, context={"request": request}).data)

    @action(detail=False, methods=["get"], url_path="slug/(?P<slug>[^/.]+)")
    def by_slug(self, request, slug=None):
        product = selectors.get_product_by_slug(slug, published_only=not _wants_drafts(request))
        if not product:
            raise NotFoundError("Product not found.")
        return self.ok(data=ProductDetailSerializer(product, context={"request": request}).data)

    # ── Create ────────────────────────────────────────────────
    def create(self, request):
        s = ProductWriteSerializer(data=request.data)
        s.is_valid(raise_exception=True)
        product = services.create_product(**s.validated_data)
        log_activity(
            user=request.user,
            actor_type=ActorType.ADMIN if request.user.role == "admin" else ActorType.STAFF,
            action=AuditAction.CREATE,
            entity_type="product",
            entity_id=str(product.id),
            description=f"Created product '{product.name}'",
            metadata={
                "name": product.name,
                "category_id": str(product.category_id),
                "brand_id": str(product.brand_id) if product.brand_id else None,
            },
            request=request,
        )
        return self.created(data=ProductDetailSerializer(product, context={"request": request}).data)

    # ── Update ────────────────────────────────────────────────
    def partial_update(self, request, pk=None):
        product = selectors.get_product_by_id(pk, published_only=False)
        if not product:
            raise NotFoundError("Product not found.")
        old_values = {
            "name": product.name,
            "description": product.description,
            "short_description": product.short_description,
            "stock_id": product.stock_id,
            "is_active": product.is_active,
            "is_featured": product.is_featured,
            "no_counter_discount": product.no_counter_discount,
            "meta_title": product.meta_title,
            "meta_description": product.meta_description,
        }
        # The product goes in the context so the stock-ID uniqueness check can
        # exclude the row being edited — otherwise saving a product without
        # changing its number reports a clash with itself.
        s = ProductWriteSerializer(
            data=request.data, partial=True, context={"product": product},
        )
        s.is_valid(raise_exception=True)
        blocked = s.validated_data.get("no_counter_discount", product.no_counter_discount)
        if blocked != product.no_counter_discount and request.user.role != "admin":
            raise PermissionDeniedError("Only an admin can change the counter discount setting.")
        product = services.update_product(product=product, **s.validated_data)
        new_values = {
            "name": product.name,
            "description": product.description,
            "short_description": product.short_description,
            "stock_id": product.stock_id,
            "is_active": product.is_active,
            "is_featured": product.is_featured,
            "no_counter_discount": product.no_counter_discount,
            "meta_title": product.meta_title,
            "meta_description": product.meta_description,
        }
        log_activity(
            user=request.user,
            actor_type=ActorType.ADMIN if request.user.role == "admin" else ActorType.STAFF,
            action=AuditAction.UPDATE,
            entity_type="product",
            entity_id=str(product.id),
            description=f"Updated product '{product.name}'",
            metadata={"old_value": old_values, "new_value": new_values},
            request=request,
        )
        return self.ok(data=ProductDetailSerializer(product, context={"request": request}).data)

    # ── Bulk status ───────────────────────────────────────────
    @action(detail=False, methods=["post"], url_path="bulk-status")
    def bulk_status(self, request):
        """
        POST /products/bulk-status/  {"ids": [...], "is_active": true|false}

        Publishing and unpublishing in one call. Soft-deleted products are left
        alone: reactivating one would put a product the shop believes is gone
        back on the storefront.
        """
        s = ProductBulkStatusSerializer(data=request.data)
        s.is_valid(raise_exception=True)
        ids = s.validated_data["ids"]
        is_active = s.validated_data["is_active"]

        products = list(
            Product.all_objects.filter(id__in=ids, deleted_at__isnull=True)
        )
        found_ids = {str(p.id) for p in products}
        skipped = [str(i) for i in ids if str(i) not in found_ids]

        changed = [p for p in products if p.is_active != is_active]
        if changed:
            Product.all_objects.filter(id__in=[p.id for p in changed]).update(
                is_active=is_active
            )

        for product in changed:
            log_activity(
                user=request.user,
                actor_type=ActorType.ADMIN if request.user.role == "admin" else ActorType.STAFF,
                action=AuditAction.UPDATE,
                entity_type="product",
                entity_id=str(product.id),
                description=(
                    f"{'Activated' if is_active else 'Set to draft'} product '{product.name}' "
                    f"(bulk status change)"
                ),
                metadata={
                    "old_value": {"is_active": product.is_active},
                    "new_value": {"is_active": is_active},
                    "bulk": True,
                },
                request=request,
            )

        return self.ok(
            data={
                "updated": len(changed),
                "unchanged": len(products) - len(changed),
                "skipped": skipped,
                "is_active": is_active,
            },
            message=(
                f"{len(changed)} product{'' if len(changed) == 1 else 's'} "
                f"{'activated' if is_active else 'moved to draft'}."
            ),
        )

    # ── Bulk delete ───────────────────────────────────────────
    @action(detail=False, methods=["post"], url_path="bulk-delete")
    def bulk_delete(self, request):
        """
        POST /products/bulk-delete/  {"ids": [...]}

        Soft delete, the same as deleting one at a time: each product is taken
        off sale and stamped, never removed. Already-deleted ids come back as
        `skipped` rather than being deleted twice.
        """
        s = ProductBulkDeleteSerializer(data=request.data)
        s.is_valid(raise_exception=True)
        ids = s.validated_data["ids"]

        products = list(Product.all_objects.filter(id__in=ids))
        found = {str(p.id) for p in products}
        deletable = [p for p in products if p.deleted_at is None]
        skipped = [str(i) for i in ids if str(i) not in found] + [
            str(p.id) for p in products if p.deleted_at is not None
        ]

        for product in deletable:
            services.soft_delete_product(product=product)
            log_activity(
                user=request.user,
                actor_type=ActorType.ADMIN if request.user.role == "admin" else ActorType.STAFF,
                action=AuditAction.DELETE,
                entity_type="product",
                entity_id=str(product.id),
                description=f"Deleted product '{product.name}' (bulk delete)",
                metadata={"name": product.name, "bulk": True},
                request=request,
            )

        return self.ok(
            data={"deleted": len(deletable), "skipped": skipped},
            message=(
                f"{len(deletable)} product{'' if len(deletable) == 1 else 's'} deleted."
            ),
        )

    # ── Soft Delete ───────────────────────────────────────────
    def destroy(self, request, pk=None):
        product = selectors.get_product_by_id(pk, published_only=False)
        if not product:
            raise NotFoundError("Product not found.")
        product_name = product.name
        services.soft_delete_product(product=product)
        log_activity(
            user=request.user,
            actor_type=ActorType.ADMIN if request.user.role == "admin" else ActorType.STAFF,
            action=AuditAction.DELETE,
            entity_type="product",
            entity_id=str(product.id),
            description=f"Deleted product '{product_name}'",
            metadata={"name": product_name},
            request=request,
        )
        return self.ok(message="Product deleted.")

    # ── Restore ───────────────────────────────────────────────
    @action(detail=True, methods=["post"], url_path="restore")
    def restore(self, request, pk=None):
        """
        POST /products/{id}/restore/  {"is_active": true|false} — undo a soft
        delete. [staff+]

        Draft unless the caller explicitly asks for it back on the storefront.
        """
        product = Product.all_objects.filter(pk=pk).first()
        if not product:
            raise NotFoundError("Product not found.")
        if product.deleted_at is None:
            return error_response(
                message="That product is not deleted.",
                status_code=status.HTTP_409_CONFLICT,
                request_id=self.request_id,
            )

        payload = ProductRestoreSerializer(data=request.data or {})
        payload.is_valid(raise_exception=True)
        is_active = payload.validated_data["is_active"]

        services.restore_product(product=product, is_active=is_active)
        state = "active" if is_active else "a draft"
        log_activity(
            user=request.user,
            actor_type=ActorType.ADMIN if request.user.role == "admin" else ActorType.STAFF,
            action=AuditAction.UPDATE,
            entity_type="product",
            entity_id=str(product.id),
            description=f"Restored product '{product.name}' as {state}",
            metadata={"name": product.name, "is_active": is_active},
            request=request,
        )
        return self.ok(
            data=ProductDetailSerializer(product, context={"request": request}).data,
            message=f"Product restored as {state}.",
        )

    # ── Variants sub-resource ─────────────────────────────────
    @action(detail=True, methods=["get", "post"], url_path="variants")
    def variants(self, request, pk=None):
        product = selectors.get_product_by_id(pk, published_only=False)
        if not product:
            raise NotFoundError("Product not found.")

        if request.method == "GET":
            qs = selectors.get_variants_for_product(product)
            return self.ok(data=ProductVariantSerializer(qs, many=True, context={"request": request}).data)

        # POST — staff only
        if not (request.user.is_authenticated and request.user.role in ("admin", "staff")):
            return error_response(message="Permission denied.", error_code="forbidden", status_code=403)

        s = ProductVariantWriteSerializer(data=request.data)
        s.is_valid(raise_exception=True)
        variant = services.create_variant(product=product, **s.validated_data)
        return self.created(data=ProductVariantSerializer(variant, context={"request": request}).data)

    # ── Gallery (public) ──────────────────────────────────────
    @action(detail=True, methods=["get"], url_path="gallery")
    def gallery(self, request, pk=None):
        """
        GET /products/{id}/gallery/ — just the pictures.

        The storefront's hover swap used to pull the whole product detail to get
        at `media`: variants, attributes, info items and global attribute
        configs serialised so a card could show a second photograph, once per
        hovered card, on a box where Postgres and Django share one core. This
        returns the media rows and nothing else.

        Published products only — a draft or deleted product has no pictures to
        show a shopper.
        """
        product = (
            Product.storefront
            .filter(pk=pk)
            .prefetch_related("media__attribute_values")
            .first()
        )
        if not product:
            raise NotFoundError("Product not found.")

        media = sorted(product.media.all(), key=lambda m: (not m.is_primary, m.sort_order))
        return self.ok(
            data=ProductMediaSerializer(media, many=True, context={"request": request}).data
        )

    # ── Media upload ──────────────────────────────────────────
    @action(
        detail=True,
        methods=["post"],
        url_path="media",
        parser_classes=[MultiPartParser, FormParser],
        permission_classes=[IsAuthenticated, IsStaffOrAdmin],
    )
    def media(self, request, pk=None):
        product = selectors.get_product_by_id(pk, published_only=False)
        if not product:
            raise NotFoundError("Product not found.")

        image      = request.FILES.get("image")
        alt_text   = request.data.get("alt_text", "")
        is_primary = request.data.get("is_primary", "false").lower() == "true"
        sort_order = int(request.data.get("sort_order", 0))

        if not image:
            return self.bad_request(message="No image file provided.")

        media = services.add_product_media(
            product=product,
            image=image,
            alt_text=alt_text,
            is_primary=is_primary,
            sort_order=sort_order,
            attribute_value_ids=services.media_tag_ids_from_payload(request.data),
        )
        return self.created(data=ProductMediaSerializer(media).data)

    # ── Video (one per product) ───────────────────────────────
    @action(
        detail=True,
        methods=["post", "delete"],
        url_path="video",
        parser_classes=[MultiPartParser, FormParser],
        permission_classes=[IsAuthenticated, IsStaffOrAdmin],
    )
    def video(self, request, pk=None):
        product = selectors.get_product_by_id(pk, published_only=False)
        if not product:
            raise NotFoundError("Product not found.")

        if request.method == "DELETE":
            services.remove_product_video(product=product)
            return self.ok(data={"video": None}, message="Product video removed.")

        upload = request.FILES.get("video")
        if not upload:
            return self.bad_request(message="No video file provided.")
        services.set_product_video(product=product, video=upload)
        return self.ok(
            data={"video": build_media_url(product.video, request=request)},
            message="Product video saved.",
        )

    @action(
        detail=True,
        methods=["patch", "delete"],
        url_path=r"media/(?P<media_id>[^/.]+)",
        permission_classes=[IsAuthenticated, IsStaffOrAdmin],
    )
    def media_detail(self, request, pk=None, media_id=None):
        product = selectors.get_product_by_id(pk, published_only=False)
        if not product:
            raise NotFoundError("Product not found.")

        try:
            media = ProductMedia.objects.get(id=media_id, product=product)
        except ProductMedia.DoesNotExist:
            raise NotFoundError("Product media not found.")

        if request.method == "DELETE":
            services.delete_product_media(media=media)
            return self.ok(message="Product media deleted.")

        # PATCH
        if "alt_text" in request.data:
            media.alt_text = request.data.get("alt_text", "")
        if "sort_order" in request.data:
            media.sort_order = int(request.data.get("sort_order") or 0)
        if "is_primary" in request.data:
            raw = request.data.get("is_primary")
            if isinstance(raw, bool):
                media.is_primary = raw
            else:
                media.is_primary = str(raw).lower() == "true"
        tag_ids = services.media_tag_ids_from_payload(request.data)
        # Check the tags before saving anything, so a bad id changes nothing.
        tags = (
            services.resolve_media_attribute_values(product=product, value_ids=tag_ids)
            if tag_ids is not None else None
        )
        media.save()
        if tags is not None:
            media.attribute_values.set(tags)
        return self.ok(data=ProductMediaSerializer(media).data, message="Product media updated.")

    @action(
        detail=True,
        methods=["get", "post"],
        url_path="attributes",
    )
    def attributes(self, request, pk=None):
        product = selectors.get_product_by_id(pk, published_only=False)
        if not product:
            raise NotFoundError("Product not found.")

        if request.method == "GET":
            qs = selectors.get_attributes_for_product(product)
            return self.ok(data=AttributeSerializer(qs, many=True).data)

        if not (request.user.is_authenticated and request.user.role in ("admin", "staff")):
            return error_response(message="Permission denied.", error_code="forbidden", status_code=403)

        s = ProductAttributeWriteSerializer(data=request.data)
        s.is_valid(raise_exception=True)
        global_attribute = None
        global_attribute_id = s.validated_data.get("global_attribute_id")
        options = s.validated_data.get("options", [])

        # `options` = the options THIS product comes in. They never replace the
        # global list (other products use it); new ones are only added to it.
        if global_attribute_id:
            global_attribute = selectors.get_global_attribute_by_id(global_attribute_id)
            if not global_attribute:
                raise NotFoundError("Global attribute not found.")
        else:
            name = (s.validated_data.get("name") or "").strip()
            if not name:
                return self.bad_request(message="Attribute name is required.")
            global_attribute = GlobalAttribute.objects.filter(name__iexact=name).first()
            if not global_attribute:
                global_attribute = services.create_global_attribute(
                    name=name,
                    options=options,
                    sort_order=0,
                )
        if options:
            services.add_global_attribute_options(attribute=global_attribute, options=options)

        services.assign_global_attribute_to_product(
            product=product,
            global_attribute=global_attribute,
            sort_order=0,
            selected=options or None,
        )

        legacy = (
            Attribute.objects
            .filter(product=product, name__iexact=global_attribute.name)
            .prefetch_related("values")
            .first()
        )
        if not legacy:
            raise NotFoundError("Attribute mapping could not be created.")
        return self.created(data=AttributeSerializer(legacy).data)

    @action(
        detail=True,
        methods=["patch", "delete"],
        url_path=r"attributes/(?P<attribute_id>[^/.]+)",
        permission_classes=[IsAuthenticated, IsStaffOrAdmin],
    )
    def attribute_detail(self, request, pk=None, attribute_id=None):
        product = selectors.get_product_by_id(pk, published_only=False)
        if not product:
            raise NotFoundError("Product not found.")

        try:
            attribute = Attribute.objects.get(id=attribute_id, product=product)
        except Attribute.DoesNotExist:
            raise NotFoundError("Attribute not found.")

        if request.method == "DELETE":
            global_attribute = GlobalAttribute.objects.filter(name__iexact=attribute.name).first()
            if global_attribute:
                services.unassign_global_attribute_from_product(
                    product=product,
                    global_attribute=global_attribute,
                )
            else:
                attribute.delete()
            return self.ok(message="Attribute deleted.")

        s = ProductAttributeWriteSerializer(data=request.data, partial=True)
        s.is_valid(raise_exception=True)

        global_attribute = GlobalAttribute.objects.filter(name__iexact=attribute.name).first()
        if global_attribute:
            # Choosing options for this product. Renaming the attribute or
            # editing its full option list happens on the Attributes page.
            options = s.validated_data.get("options") if "options" in s.validated_data else None
            if options:
                services.add_global_attribute_options(attribute=global_attribute, options=options)
            services.assign_global_attribute_to_product(
                product=product,
                global_attribute=global_attribute,
                sort_order=attribute.sort_order,
                selected=options or None,
            )
            updated = (
                Attribute.objects
                .filter(product=product, name__iexact=global_attribute.name)
                .prefetch_related("values")
                .first()
            )
            return self.ok(data=AttributeSerializer(updated).data, message="Attribute updated.")

        if "name" in s.validated_data:
            attribute.name = s.validated_data["name"].strip()
            attribute.full_clean()
            attribute.save(update_fields=["name", "updated_at"])

        if "options" in s.validated_data:
            AttributeValue.objects.filter(attribute=attribute).delete()
            options = []
            seen = set()
            for raw in s.validated_data.get("options", []):
                value = raw.strip()
                if not value:
                    continue
                norm = value.lower()
                if norm in seen:
                    continue
                seen.add(norm)
                options.append(value)
            for idx, value in enumerate(options):
                services.create_attribute_value(attribute=attribute, value=value, sort_order=idx)

        attribute = selectors.get_attribute_by_id(attribute.id)
        return self.ok(data=AttributeSerializer(attribute).data, message="Attribute updated.")

    @action(
        detail=True,
        methods=["get", "post"],
        url_path="info-items",
    )
    def info_items(self, request, pk=None):
        product = selectors.get_product_by_id(pk, published_only=False)
        if not product:
            raise NotFoundError("Product not found.")

        if request.method == "GET":
            qs = selectors.get_info_items_for_product(product, active_only=not _is_catalog_staff(request.user))
            return self.ok(data=ProductInfoItemSerializer(qs, many=True).data)

        if not (request.user.is_authenticated and request.user.role in ("admin", "staff")):
            return error_response(message="Permission denied.", error_code="forbidden", status_code=403)

        serializer = ProductInfoItemWriteSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        item = services.create_product_info_item(
            product=product,
            **serializer.validated_data,
        )
        return self.created(data=ProductInfoItemSerializer(item).data)

    @action(
        detail=True,
        methods=["patch", "delete"],
        url_path=r"info-items/(?P<item_id>[0-9a-fA-F-]{36})",
        permission_classes=[IsAuthenticated, IsStaffOrAdmin],
    )
    def info_item_detail(self, request, pk=None, item_id=None):
        product = selectors.get_product_by_id(pk, published_only=False)
        if not product:
            raise NotFoundError("Product not found.")
        try:
            item = ProductInfoItem.objects.get(id=item_id, product=product)
        except ProductInfoItem.DoesNotExist:
            raise NotFoundError("Product info item not found.")

        if request.method == "DELETE":
            services.delete_product_info_item(item=item)
            return self.ok(message="Product info item deleted.")

        serializer = ProductInfoItemWriteSerializer(data=request.data, partial=True)
        serializer.is_valid(raise_exception=True)
        updated = services.update_product_info_item(item=item, **serializer.validated_data)
        return self.ok(data=ProductInfoItemSerializer(updated).data, message="Product info item updated.")

    @action(
        detail=True,
        methods=["post"],
        url_path="info-items/reorder",
        permission_classes=[IsAuthenticated, IsStaffOrAdmin],
    )
    def info_items_reorder(self, request, pk=None):
        product = selectors.get_product_by_id(pk, published_only=False)
        if not product:
            raise NotFoundError("Product not found.")

        serializer = ProductInfoItemReorderSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        services.reorder_product_info_items(product=product, items=serializer.validated_data["items"])
        return self.ok(message="Product info items reordered.")

    @action(
        detail=True,
        methods=["post"],
        url_path="notify-me",
        permission_classes=[AllowAny],
    )
    def notify_me(self, request, pk=None):
        product = selectors.get_product_by_id(pk, published_only=not _is_catalog_staff(request.user))
        if not product:
            raise NotFoundError("Product not found.")

        serializer = ProductStockNotifyRequestWriteSerializer(data=request.data, context={"request": request})
        serializer.is_valid(raise_exception=True)

        variant = None
        variant_id = serializer.validated_data.get("variant_id")
        if variant_id:
            variant = selectors.get_variant_by_id(variant_id)
            if not variant or str(variant.product_id) != str(product.id):
                raise NotFoundError("Variant not found for this product.")

        record, created = services.create_product_stock_notify_request(
            product=product,
            variant=variant,
            user=request.user if request.user.is_authenticated else None,
            name=serializer.validated_data.get("name", ""),
            email=serializer.validated_data.get("email", ""),
            phone=serializer.validated_data.get("phone", ""),
            quantity=serializer.validated_data.get("quantity", 1),
            notes=serializer.validated_data.get("notes", ""),
        )

        if created:
            try:
                from apps.notifications.tasks import trigger_event_task
                from apps.notifications.events import NotificationEvent

                recipient_email = record.email or (record.user.email if record.user_id and record.user else "")
                if recipient_email:
                    media = (
                        photo_for_variant(variant) if variant is not None
                        else product.media.filter(is_primary=True).first() or product.media.first()
                    )
                    product_image_url = ""
                    if media and getattr(media, "image", None):
                        image_url = str(media.image.url or "")
                        from django.conf import settings

                        backend_url = str(getattr(settings, "BACKEND_URL", "") or "").rstrip("/")
                        product_image_url = image_url if image_url.startswith("http") else f"{backend_url}{image_url}" if backend_url else image_url

                    customer_name = (
                        record.name
                        or (record.user.get_full_name() if record.user_id and record.user else "")
                        or "Customer"
                    )
                    trigger_event_task.delay(
                        event=NotificationEvent.PRODUCT_NOTIFY_ME,
                        context={
                            "product_name": product.name,
                            "product": {
                                "name": product.name,
                                "image_url": product_image_url,
                                "price": str(getattr(variant, "offer_price", "") or getattr(variant, "price", "") or ""),
                            },
                            "product_url": f"/products/{product.slug}/",
                            "customer_name": customer_name,
                            "user_name": customer_name,
                        },
                        user_id=str(record.user_id) if record.user_id else None,
                        recipient_email=recipient_email,
                    )
            except Exception:
                logger.exception("notify_me_email_queue_failed", product_id=str(product.id), notify_request_id=str(record.id))

        payload = ProductStockNotifyRequestSerializer(record).data
        if created:
            return self.created(data=payload, message="Notify request submitted.")
        return self.ok(data=payload, message="Notify request already exists and was updated.")


# ─────────────────────────────────────────────────────────────
#  Variant (direct access)
# ─────────────────────────────────────────────────────────────

class ProductVariantViewSet(BaseViewSet):
    """
    PATCH  /variants/{id}/    → update variant [staff+]
    DELETE /variants/{id}/    → delete variant [staff+]
    """
    permission_classes = [IsAuthenticated, IsStaffOrAdmin]
    queryset = ProductVariant.objects.all()

    def retrieve(self, request, pk=None):
        variant = selectors.get_variant_by_id(pk)
        if not variant:
            raise NotFoundError("Variant not found.")
        return self.ok(data=ProductVariantSerializer(variant, context={"request": request}).data)

    def partial_update(self, request, pk=None):
        variant = selectors.get_variant_by_id(pk)
        if not variant:
            raise NotFoundError("Variant not found.")
        old_price = variant.price
        old_offer_price = variant.offer_price
        old_stock = variant.stock_quantity
        s = ProductVariantWriteSerializer(data=request.data, partial=True)
        s.is_valid(raise_exception=True)
        variant = services.update_variant(variant=variant, **s.validated_data)
        if old_price != variant.price or old_offer_price != variant.offer_price:
            log_activity(
                user=request.user,
                actor_type=ActorType.ADMIN if request.user.role == "admin" else ActorType.STAFF,
                action=AuditAction.UPDATE,
                entity_type="product_price",
                entity_id=str(variant.id),
                description=f"Updated price for SKU {variant.sku}",
                metadata={
                    "sku": variant.sku,
                    "old_price": old_price,
                    "new_price": variant.price,
                    "old_offer_price": old_offer_price,
                    "new_offer_price": variant.offer_price,
                },
                request=request,
            )
        if old_stock != variant.stock_quantity:
            log_activity(
                user=request.user,
                actor_type=ActorType.ADMIN if request.user.role == "admin" else ActorType.STAFF,
                action=AuditAction.UPDATE,
                entity_type="inventory",
                entity_id=str(variant.id),
                description=f"Updated stock for SKU {variant.sku}",
                metadata={"sku": variant.sku, "old_stock": old_stock, "new_stock": variant.stock_quantity},
                request=request,
            )
            if old_stock <= 0 < variant.stock_quantity:
                try:
                    from apps.notifications.tasks import notify_back_in_stock_task
                    notify_back_in_stock_task.delay(str(variant.product_id))
                except Exception:
                    logger.exception("failed_to_queue_back_in_stock_notification", product_id=str(variant.product_id))
        return self.ok(data=ProductVariantSerializer(variant, context={"request": request}).data)

    def destroy(self, request, pk=None):
        variant = selectors.get_variant_by_id(pk)
        if not variant:
            raise NotFoundError("Variant not found.")
        services.delete_variant(variant=variant)
        return self.ok(message="Variant deleted.")


class AttributeViewSet(BaseViewSet):
    """
    Admin CRUD for global catalog attributes.
    """
    permission_classes = [IsAuthenticated, IsStaffOrAdmin]
    queryset = GlobalAttribute.objects.prefetch_related("options", "product_configs")

    def list(self, request):
        qs = selectors.get_all_global_attributes(
            search=request.query_params.get("search"),
        )
        return self.ok(data=AttributeAdminSerializer(qs, many=True).data)

    def retrieve(self, request, pk=None):
        attribute = selectors.get_global_attribute_by_id(pk)
        if not attribute:
            raise NotFoundError("Attribute not found.")
        return self.ok(data=AttributeAdminSerializer(attribute).data)

    def create(self, request):
        s = AttributeAdminWriteSerializer(data=request.data)
        s.is_valid(raise_exception=True)

        attribute = services.create_global_attribute(
            name=s.validated_data["name"].strip(),
            options=s.validated_data.get("options", []),
            sort_order=s.validated_data.get("sort_order", 0),
            is_active=s.validated_data.get("is_active", True),
            show_swatches=s.validated_data.get("show_swatches"),
            option_colors=s.validated_data.get("option_colors"),
        )
        attribute = selectors.get_global_attribute_by_id(attribute.id)
        return self.created(data=AttributeAdminSerializer(attribute).data)

    def partial_update(self, request, pk=None):
        attribute = selectors.get_global_attribute_by_id(pk)
        if not attribute:
            raise NotFoundError("Attribute not found.")

        s = AttributeAdminWriteSerializer(data=request.data, partial=True)
        s.is_valid(raise_exception=True)

        attribute = services.update_global_attribute(
            attribute=attribute,
            name=s.validated_data.get("name"),
            options=s.validated_data.get("options") if "options" in s.validated_data else None,
            sort_order=s.validated_data.get("sort_order"),
            is_active=s.validated_data.get("is_active"),
            show_swatches=s.validated_data.get("show_swatches"),
            option_colors=s.validated_data.get("option_colors"),
        )
        attribute = selectors.get_global_attribute_by_id(attribute.id)
        return self.ok(data=AttributeAdminSerializer(attribute).data, message="Attribute updated.")

    def destroy(self, request, pk=None):
        attribute = selectors.get_global_attribute_by_id(pk)
        if not attribute:
            raise NotFoundError("Attribute not found.")
        services.delete_global_attribute(attribute=attribute)
        return self.ok(message="Attribute deleted.")
