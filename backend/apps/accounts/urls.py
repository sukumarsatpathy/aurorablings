from django.urls import path
from rest_framework_simplejwt.views import TokenRefreshView

from . import views
from .tokens import SessionRefreshSerializer

app_name = "accounts"

urlpatterns = [
    # ── Auth ─────────────────────────────────────────────────
    path("register/",        views.RegisterView.as_view(),             name="register"),
    path("login/",           views.LoginView.as_view(),                name="login"),
    path("login/otp/request/", views.LoginOTPRequestView.as_view(),    name="login-otp-request"),
    path("login/otp/verify/",  views.LoginOTPVerifyView.as_view(),     name="login-otp-verify"),
    path("checkout/otp/request/", views.CheckoutOTPRequestView.as_view(), name="checkout-otp-request"),
    path("logout/",          views.LogoutView.as_view(),               name="logout"),
    path("token/refresh/",   TokenRefreshView.as_view(serializer_class=SessionRefreshSerializer),               name="token-refresh"),

    # ── Password ──────────────────────────────────────────────
    path("password/reset/",          views.PasswordResetRequestView.as_view(), name="password-reset-request"),
    path("password/reset/confirm/",  views.PasswordResetConfirmView.as_view(), name="password-reset-confirm"),
    path("password/change/",         views.ChangePasswordView.as_view(),       name="password-change"),

    # ── Profile ───────────────────────────────────────────────
    path("profile/",         views.ProfileView.as_view(),              name="profile"),

    # ── Addresses ─────────────────────────────────────────────
    path("addresses/",       views.AddressListCreateView.as_view(),    name="address-list"),
    path("addresses/<uuid:pk>/", views.AddressDetailView.as_view(),    name="address-detail"),

    # ── Admin Customers ───────────────────────────────────────
    path("admin/customers/", views.AdminCustomerListView.as_view(), name="admin-customer-list"),
    path("admin/customers/<uuid:pk>/", views.AdminCustomerDetailView.as_view(), name="admin-customer-detail"),
    path("admin/customers/<uuid:pk>/send-welcome-email/", views.AdminCustomerSendWelcomeEmailView.as_view(), name="admin-customer-send-welcome-email"),
    path("admin/customers/<uuid:pk>/unblock/", views.AdminCustomerUnblockView.as_view(), name="admin-customer-unblock"),
    path("admin/customers/<uuid:user_id>/addresses/", views.AdminAddressListCreateView.as_view(), name="admin-customer-address-list"),
    path("admin/customers/<uuid:user_id>/addresses/<uuid:pk>/", views.AdminAddressDetailView.as_view(), name="admin-customer-address-detail"),
]
