"""
How long a sign-in lasts.

The access token is short (30 minutes) and the app renews it with the refresh
token while someone is using it. An admin's refresh token lasts longer, so an
admin stays signed in until they log out; everyone else keeps the normal length.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone as dt_timezone

from rest_framework import serializers
from rest_framework_simplejwt.exceptions import AuthenticationFailed
from rest_framework_simplejwt.settings import api_settings
from rest_framework_simplejwt.tokens import RefreshToken

from .models import User, UserRole

#: Counted from the last renewal, so an admin who opens the app monthly stays in.
ADMIN_REFRESH_LIFETIME = timedelta(days=30)

#: Swap the refresh token at most once a day. Swapping on every renewal would
#: sign someone out whenever a reply got lost on a weak connection, because the
#: old token is cancelled the moment the new one is made.
ROTATE_AFTER = timedelta(days=1)


def refresh_lifetime(user) -> timedelta:
    if getattr(user, "role", "") == UserRole.ADMIN:
        return max(ADMIN_REFRESH_LIFETIME, api_settings.REFRESH_TOKEN_LIFETIME)
    return api_settings.REFRESH_TOKEN_LIFETIME


def new_refresh_token(user) -> RefreshToken:
    refresh = RefreshToken.for_user(user)
    refresh.set_exp(lifetime=refresh_lifetime(user))
    refresh["email"] = user.email
    refresh["role"] = user.role
    return refresh


class SessionRefreshSerializer(serializers.Serializer):
    refresh = serializers.CharField()
    access = serializers.CharField(read_only=True)

    def validate(self, attrs):
        refresh = RefreshToken(attrs["refresh"])   # refuses expired and logged-out tokens
        user = User.objects.filter(
            **{api_settings.USER_ID_FIELD: refresh.get(api_settings.USER_ID_CLAIM)}
        ).first()
        if user is None or not user.is_active:
            raise AuthenticationFailed("This account can no longer sign in.")

        data = {"access": str(refresh.access_token)}
        issued = datetime.fromtimestamp(refresh.get("iat", 0), tz=dt_timezone.utc)
        if datetime.now(tz=dt_timezone.utc) - issued >= ROTATE_AFTER:
            refresh.blacklist()
            data["refresh"] = str(new_refresh_token(user))
        return data
