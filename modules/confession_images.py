# path: modules/confession_images.py

"""
Confession pictures: the rules and the cleaning, no Discord and no database.

Free servers: 1 picture per confession. 💎 Premium servers: up to 5. Pictures are for confessions in your own server only
(never the network, where other servers can't vet them). Every picture is re-encoded before it is stored, which drops the
camera data (GPS position, device, time) hidden in photos, so a picture can't give the writer away. The cleaned picture is
kept in the bot's storage channel and fetched back whenever a confession needs it.
"""

from __future__ import annotations

import io
from typing import Optional, Tuple

FREE_IMAGES = 1
PREMIUM_IMAGES = 5
MAX_BYTES = 8 * 1024 * 1024          # what a single upload may weigh (the storage channel's safe ceiling)
MAX_SIDE = 8000                      # longest side in pixels, a guard against decompression bombs
ALLOWED_EXT = ("png", "jpg", "jpeg", "webp")
_JPEG_QUALITY = 90


def image_limit(premium: bool) -> int:
    return PREMIUM_IMAGES if premium else FREE_IMAGES


def check_upload(filename: Optional[str], content_type: Optional[str], size: int) -> Optional[str]:
    """A plain-words problem with an upload, or None when it can be accepted."""
    name = (filename or "").lower()
    ext = name.rsplit(".", 1)[-1] if "." in name else ""
    if ext not in ALLOWED_EXT or (content_type and not content_type.lower().startswith("image/")):
        return f"“{(filename or 'that file')[:40]}” isn't a supported picture (use PNG, JPG or WEBP)."
    if size > MAX_BYTES:
        return f"“{(filename or 'that picture')[:40]}” is bigger than {MAX_BYTES // (1024 * 1024)} MB."
    return None


def clean_image(data: bytes) -> Tuple[bytes, str]:
    """Re-encodes a picture without its metadata. Returns (bytes, extension). Raises ValueError for anything that isn't a
    readable picture of a sane size. Animated pictures keep only their first frame."""
    from PIL import Image, ImageOps, UnidentifiedImageError
    try:
        with Image.open(io.BytesIO(data)) as im:
            if max(im.size) > MAX_SIDE:
                raise ValueError("picture is too large")
            im.load()
            im = ImageOps.exif_transpose(im)            # apply the rotation before the metadata is dropped
            out = io.BytesIO()
            if im.mode in ("RGBA", "LA", "P") and (im.mode != "P" or "transparency" in im.info):
                im.convert("RGBA").save(out, "PNG", optimize=True)
                return out.getvalue(), "png"
            im.convert("RGB").save(out, "JPEG", quality=_JPEG_QUALITY, optimize=True)
            return out.getvalue(), "jpg"
    except (UnidentifiedImageError, OSError, SyntaxError) as e:
        raise ValueError("couldn't read that picture") from e


def file_name(conf_id: int, index: int, ext: str) -> str:
    """A generic name, so the original file name (which can carry a person's name) is never kept."""
    return f"confession_{int(conf_id)}_{int(index) + 1}.{ext}"
