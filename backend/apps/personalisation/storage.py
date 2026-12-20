"""
Customer photos live outside MEDIA_ROOT on purpose: nginx serves /media/
publicly, and these are people's family pictures. They are only ever streamed
through views that check either staff login or the order's own upload token.
"""

from django.conf import settings
from django.core.files.storage import FileSystemStorage


class PrivateStorage(FileSystemStorage):
    """Reads PRIVATE_MEDIA_ROOT on every use (so settings overrides apply), never has a URL."""

    def __init__(self, **kwargs):
        super().__init__(base_url=None, **kwargs)

    @property
    def base_location(self):
        return str(settings.PRIVATE_MEDIA_ROOT)

    @property
    def location(self):
        import os

        return os.path.abspath(self.base_location)

    def url(self, name):  # pragma: no cover - never public
        raise ValueError("Private photos have no public URL.")


private_storage = PrivateStorage()


def get_private_storage():
    return private_storage
