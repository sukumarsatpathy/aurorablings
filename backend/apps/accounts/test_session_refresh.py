"""
Staying signed in: an admin until they log out, others for the normal length.
"""

from datetime import timedelta

from django.test import TestCase
from django.utils import timezone
from rest_framework.test import APIClient
from rest_framework_simplejwt.tokens import AccessToken, RefreshToken

from apps.accounts.models import User, UserRole
from apps.accounts.services import _issue_tokens
from apps.accounts.tokens import ADMIN_REFRESH_LIFETIME

URL = "/api/v1/auth/token/refresh/"


class SessionRefreshTests(TestCase):
    def setUp(self):
        self.client = APIClient()
        self.admin = User.objects.create_user(email="a@x.com", password="pw", role=UserRole.ADMIN)
        self.staff = User.objects.create_user(email="s@x.com", password="pw", role=UserRole.STAFF)

    def renew(self, token):
        return self.client.post(URL, {"refresh": str(token)}, format="json")

    def aged(self, user, days):
        token = RefreshToken(_issue_tokens(user)["refresh"])
        token.set_iat(at_time=timezone.now() - timedelta(days=days))
        return token

    def days_left(self, raw):
        token = RefreshToken(raw)
        return round((token["exp"] - timezone.now().timestamp()) / 86400)

    def test_admin_sign_in_outlasts_staff(self):
        self.assertEqual(self.days_left(_issue_tokens(self.admin)["refresh"]), ADMIN_REFRESH_LIFETIME.days)
        self.assertEqual(self.days_left(_issue_tokens(self.staff)["refresh"]), 7)

    def test_renewal_gives_a_working_access_token_and_keeps_the_refresh_token(self):
        raw = _issue_tokens(self.staff)["refresh"]
        for _ in range(2):   # the same token again: a reply that got lost
            data = self.renew(raw).data
            self.assertNotIn("refresh", data)
        self.assertEqual(AccessToken(data["access"])["role"], "staff")
        self.client.credentials(HTTP_AUTHORIZATION=f"Bearer {data['access']}")
        self.assertEqual(self.client.get("/api/v1/pos/held-bills/").status_code, 200)

    def test_a_day_old_token_is_swapped_and_the_length_starts_again(self):
        old = self.aged(self.admin, 2)
        data = self.renew(old).data
        self.assertEqual(self.days_left(data["refresh"]), ADMIN_REFRESH_LIFETIME.days)
        self.assertEqual(RefreshToken(data["refresh"])["role"], "admin")
        self.assertEqual(self.renew(old).status_code, 401)
        self.assertEqual(self.renew(data["refresh"]).status_code, 200)

    def test_logged_out_or_disabled_accounts_cannot_renew(self):
        tokens = _issue_tokens(self.admin)
        self.client.credentials(HTTP_AUTHORIZATION=f"Bearer {tokens['access']}")
        self.assertEqual(self.client.post("/api/v1/auth/logout/", {"refresh": tokens["refresh"]}).status_code, 200)
        self.client.credentials()
        self.assertEqual(self.renew(tokens["refresh"]).status_code, 401)

        raw = _issue_tokens(self.staff)["refresh"]
        User.objects.filter(pk=self.staff.pk).update(is_active=False)
        self.assertEqual(self.renew(raw).status_code, 401)
        self.assertEqual(self.renew("nonsense").status_code, 401)
