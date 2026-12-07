"""Prepare uploaded images for Instagram feed publishing.

Instagram image posts accept JPEG; feed aspect ratio must be between 4:5 (0.8) and 1.91:1.
We verify the real file type (Pillow decodes it — the filename/MIME header is not trusted),
center-crop to the allowed range, cap width at 1440 px and re-encode as JPEG (also strips
EXIF/GPS metadata).
"""

from __future__ import annotations

import io
from dataclasses import dataclass

from PIL import Image, ImageOps, UnidentifiedImageError

from app.core.errors import ValidationFailed

MAX_UPLOAD_BYTES = 8 * 1024 * 1024
MIN_RATIO, MAX_RATIO = 4 / 5, 1.91
MAX_WIDTH, MIN_WIDTH = 1440, 320
ALLOWED_FORMATS = {"JPEG", "PNG", "WEBP"}
Image.MAX_IMAGE_PIXELS = 40_000_000  # decompression-bomb guard


@dataclass(frozen=True, slots=True)
class PreparedImage:
    data: bytes
    width: int
    height: int
    cropped: bool


def prepare_instagram_image(raw: bytes) -> PreparedImage:
    if not raw:
        raise ValidationFailed("Rasm fayli bo'sh")
    if len(raw) > MAX_UPLOAD_BYTES:
        raise ValidationFailed("Rasm 8 MB dan katta")
    try:
        with Image.open(io.BytesIO(raw)) as probe:
            fmt = probe.format
            probe.verify()
        img = Image.open(io.BytesIO(raw))
        img.load()
    except (UnidentifiedImageError, OSError, Image.DecompressionBombError) as exc:
        raise ValidationFailed("Fayl rasm emas yoki buzilgan") from exc
    if fmt not in ALLOWED_FORMATS:
        raise ValidationFailed("Faqat JPEG, PNG yoki WEBP rasm qabul qilinadi")

    img = ImageOps.exif_transpose(img)
    if img.mode != "RGB":
        background = Image.new("RGB", img.size, (255, 255, 255))
        rgba = img.convert("RGBA")
        background.paste(rgba, mask=rgba.split()[-1])
        img = background

    w, h = img.size
    cropped = False
    ratio = w / h
    if ratio < MIN_RATIO:  # too tall -> crop height
        new_h = int(w / MIN_RATIO)
        top = (h - new_h) // 2
        img, cropped = img.crop((0, top, w, top + new_h)), True
    elif ratio > MAX_RATIO:  # too wide -> crop width
        new_w = int(h * MAX_RATIO)
        left = (w - new_w) // 2
        img, cropped = img.crop((left, 0, left + new_w, h)), True

    w, h = img.size
    if w < MIN_WIDTH:
        raise ValidationFailed(f"Rasm juda kichik (eni kamida {MIN_WIDTH}px bo'lishi kerak)")
    if w > MAX_WIDTH:
        img = img.resize((MAX_WIDTH, round(h * MAX_WIDTH / w)), Image.Resampling.LANCZOS)

    out = io.BytesIO()
    img.save(out, format="JPEG", quality=90, optimize=True)
    return PreparedImage(data=out.getvalue(), width=img.size[0], height=img.size[1], cropped=cropped)
