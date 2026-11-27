"""
pos.photo_handoff
~~~~~~~~~~~~~~~~~

Take a product photo with a phone while the form is open on the laptop.

The laptop asks for a handoff and shows its token as a QR code. The phone opens
``/pos/snap/<token>`` — no login — and uploads pictures into that slot. The
laptop, signed in as staff, polls the slot and pulls the pictures into the form.

What a token can do, and nothing more:
  * add up to ``MAX_PHOTOS`` images of at most ``MAX_BYTES`` each;
  * for ``TTL_MINUTES`` after it was created.
It cannot read any photo back, see any order, or reach any other endpoint.
"""

from __future__ import annotations

import secrets
from datetime import timedelta

import structlog
from django.db import transaction
from django.utils import timezone

from apps.pos.models import POSHandoffPhoto, POSPhotoHandoff

logger = structlog.get_logger(__name__)

TTL_MINUTES = 10
MAX_PHOTOS = 6
MAX_BYTES = 15 * 1024 * 1024
#: Slots (and their files) are removed this long after they expire.
KEEP_HOURS = 24


class HandoffError(Exception):
    pass


def _purge_old() -> None:
    """Housekeeping on the way in — no beat task needed for something this small."""
    cutoff = timezone.now() - timedelta(hours=KEEP_HOURS)
    for handoff in POSPhotoHandoff.objects.filter(expires_at__lt=cutoff)[:50]:
        for photo in handoff.photos.all():
            try:
                photo.image.delete(save=False)
            except Exception:
                logger.warning("pos_handoff_file_delete_failed", photo_id=str(photo.id), exc_info=True)
        handoff.delete()


def create_handoff(*, staff, purpose: str = "quick_item") -> POSPhotoHandoff:
    try:
        _purge_old()
    except Exception:
        logger.warning("pos_handoff_purge_failed", exc_info=True)
    return POSPhotoHandoff.objects.create(
        token=secrets.token_urlsafe(24),
        created_by=staff,
        purpose=(purpose or "quick_item")[:40],
        expires_at=timezone.now() + timedelta(minutes=TTL_MINUTES),
    )


def find_open(token: str) -> POSPhotoHandoff:
    handoff = POSPhotoHandoff.objects.filter(token=token or "").first()
    if handoff is None:
        raise HandoffError("This QR code is not valid. Scan the code on the laptop again.")
    if handoff.expires_at <= timezone.now():
        raise HandoffError("This QR code has expired. Show a new one on the laptop.")
    return handoff


def _validate_image(upload) -> None:
    if upload is None:
        raise HandoffError("No photo was received.")
    if getattr(upload, "size", 0) > MAX_BYTES:
        raise HandoffError("That photo is too large.")
    try:
        from PIL import Image

        upload.seek(0)
        Image.open(upload).verify()
    except Exception:
        raise HandoffError("That file is not a photo.")
    finally:
        upload.seek(0)


@transaction.atomic
def add_photo(*, token: str, upload) -> POSHandoffPhoto:
    handoff = find_open(token)
    POSPhotoHandoff.objects.select_for_update().filter(pk=handoff.pk).first()
    if handoff.photos.count() >= MAX_PHOTOS:
        raise HandoffError(f"Only {MAX_PHOTOS} photos can be sent from one QR code.")
    _validate_image(upload)

    photo = POSHandoffPhoto(handoff=handoff)
    try:
        from core.image_optimization import compress_image

        filename, content = compress_image(
            upload, output_dir="", max_width=1600, quality=85,
            file_stem=f"handoff-{handoff.id.hex[:10]}-{secrets.token_hex(3)}",
        )
        photo.image.save(filename.lstrip("/"), content, save=False)
    except Exception:
        logger.warning("pos_handoff_compress_failed", handoff_id=str(handoff.id), exc_info=True)
        upload.seek(0)
        photo.image.save(getattr(upload, "name", "photo.jpg"), upload, save=False)
    photo.save()
    return photo


def describe(handoff: POSPhotoHandoff) -> dict:
    """What the laptop sees. Photos are fetched through the staff file endpoint."""
    now = timezone.now()
    return {
        "id": str(handoff.id),
        "token": handoff.token,
        "expires_at": handoff.expires_at,
        "expired": handoff.expires_at <= now,
        "photos": [
            {"id": str(p.id), "created_at": p.created_at}
            for p in handoff.photos.all()
        ],
    }
