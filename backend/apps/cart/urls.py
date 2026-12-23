from django.urls import path
from . import views

app_name = "cart"

urlpatterns = [
    # ── Cart ──────────────────────────────────────────────────
    path("",           views.CartView.as_view(),      name="cart"),

    # ── Items ─────────────────────────────────────────────────
    path("items/",                       views.CartItemAddView.as_view(),    name="item-add"),
    path("items/<uuid:item_id>/",        views.CartItemDetailView.as_view(), name="item-detail"),

    # ── Hampers ───────────────────────────────────────────────
    path("hampers/",                              views.CartHamperListView.as_view(),   name="hamper-add"),
    path("hampers/fit/",                          views.CartHamperFitView.as_view(),    name="hamper-fit"),
    path("hampers/options/",                      views.CartHamperOptionsView.as_view(), name="hamper-options"),
    path("hampers/gift/",                         views.CartHamperGiftWrapView.as_view(), name="hamper-gift"),
    path("hampers/<uuid:hamper_id>/items/<uuid:item_id>/", views.CartHamperItemView.as_view(), name="hamper-item"),
    path("hampers/<uuid:hamper_id>/",             views.CartHamperDetailView.as_view(), name="hamper-detail"),
    path("hampers/<uuid:hamper_id>/pack/",        views.CartHamperPackView.as_view(),   name="hamper-pack"),
    path("hampers/<uuid:hamper_id>/unpack/",      views.CartHamperUnpackView.as_view(), name="hamper-unpack"),
    path("hampers/<uuid:hamper_id>/box/",         views.CartHamperBoxView.as_view(),    name="hamper-box"),

    # ── Merge + Validate ──────────────────────────────────────
    path("merge/",    views.CartMergeView.as_view(),    name="merge"),
    path("validate/", views.CartValidateView.as_view(), name="validate"),
    path("apply-coupon/", views.CartApplyCouponView.as_view(), name="apply-coupon"),
    path("remove-coupon/", views.CartRemoveCouponView.as_view(), name="remove-coupon"),
    path("coupons/", views.CartCouponListView.as_view(), name="coupon-list"),
]
