"""
Turning an uploaded file into what we keep.

  * verified as a real image (Pillow), decompression bombs refused;
  * iPhone HEIC/HEIF converted (pillow-heif);
  * rotated upright from EXIF, then re-encoded — which also drops EXIF, so a
    phone's GPS location never ends up on our disk;
  * original kept at print quality (JPEG q95, long edge ≤ 6000 px; PNG kept
    lossless when it has transparency);
  * a small WebP preview for screens.
"""

from __future__ import annotations

from dataclasses import dataclass
from io import BytesIO

from django.core.files.base import ContentFile

MAX_BYTES = 19 * 1024 * 1024  # under nginx client_max_body_size (20M)
MAX_LONG_EDGE = 6000
PREVIEW_EDGE = 640


class ImageRejected(Exception):
    pass


try:  # optional at import time; required in production (requirements.txt)
    import pillow_heif

    pillow_heif.register_heif_opener()
except Exception:  # pragma: no cover
    pillow_heif = None


@dataclass
class ProcessedImage:
    original: ContentFile
    original_ext: str
    preview: ContentFile
    width: int
    height: int


def process_upload(upload) -> ProcessedImage:
    from PIL import Image, ImageOps

    if upload is None:
        raise ImageRejected("No photo was received.")
    size = getattr(upload, "size", 0) or 0
    if size > MAX_BYTES:
        raise ImageRejected("That photo is too large (max 19 MB).")
    if size == 0:
        raise ImageRejected("That file is empty.")

    try:
        upload.seek(0)
        raw = upload.read()
        with Image.open(BytesIO(raw)) as probe:
            probe.verify()
        image = Image.open(BytesIO(raw))
        image.load()
    except Image.DecompressionBombError:
        raise ImageRejected("That photo is too large to process.")
    except Exception:
        raise ImageRejected("That file is not a photo we can read (use JPG, PNG or HEIC).")

    try:
        image = ImageOps.exif_transpose(image)
    except Exception:
        pass

    has_alpha = image.mode in ("RGBA", "LA") or (image.mode == "P" and "transparency" in image.info)
    if image.mode not in ("RGB", "RGBA"):
        image = image.convert("RGBA" if has_alpha else "RGB")

    long_edge = max(image.size)
    if long_edge > MAX_LONG_EDGE:
        ratio = MAX_LONG_EDGE / float(long_edge)
        image = image.resize((max(1, int(image.width * ratio)), max(1, int(image.height * ratio))), Image.Resampling.LANCZOS)

    width, height = image.size
    buf = BytesIO()
    if has_alpha:
        image.save(buf, format="PNG", optimize=True)
        ext = "png"
    else:
        image.convert("RGB").save(buf, format="JPEG", quality=95, subsampling=0, optimize=True)
        ext = "jpg"

    thumb = image.copy()
    thumb.thumbnail((PREVIEW_EDGE, PREVIEW_EDGE), Image.Resampling.LANCZOS)
    pbuf = BytesIO()
    thumb.save(pbuf, format="WEBP", quality=80)

    return ProcessedImage(
        original=ContentFile(buf.getvalue()),
        original_ext=ext,
        preview=ContentFile(pbuf.getvalue()),
        width=width,
        height=height,
    )


def is_low_res(width: int, height: int, min_width: int, min_height: int) -> bool:
    """Orientation-agnostic: a portrait photo for a landscape box is fine if big enough."""
    short_side, long_side = sorted((width, height))
    need_short, need_long = sorted((int(min_width or 0), int(min_height or 0)))
    return short_side < need_short or long_side < need_long
