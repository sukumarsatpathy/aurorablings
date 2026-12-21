from django.urls import path, include
from rest_framework.routers import DefaultRouter

from . import views
from .hamper_views import HamperTemplateViewSet

app_name = "catalog"

router = DefaultRouter()
router.register("categories", views.CategoryViewSet, basename="category")
router.register("brands",     views.BrandViewSet,    basename="brand")
router.register("products",   views.ProductViewSet,  basename="product")
router.register("variants",   views.ProductVariantViewSet, basename="variant")
router.register("attributes", views.AttributeViewSet, basename="attribute")
router.register("hamper-templates", HamperTemplateViewSet, basename="hamper-template")

urlpatterns = [
    path("", include(router.urls)),
]
