import io

import pytest

PIL = pytest.importorskip("PIL")
from PIL import Image  # noqa: E402

from app.core.errors import ValidationFailed  # noqa: E402
from app.services.media_validation import prepare_instagram_image  # noqa: E402


def _img(w: int, h: int, fmt: str = "PNG", mode: str = "RGB") -> bytes:
    buf = io.BytesIO()
    Image.new(mode, (w, h), (10, 20, 30) if mode == "RGB" else (10, 20, 30, 128)).save(buf, format=fmt)
    return buf.getvalue()


def _open(data: bytes) -> Image.Image:
    return Image.open(io.BytesIO(data))


def test_png_converted_to_jpeg_and_resized() -> None:
    out = prepare_instagram_image(_img(2000, 2000))
    im = _open(out.data)
    assert im.format == "JPEG" and im.size == (1440, 1440) and not out.cropped


def test_transparent_png_flattened() -> None:
    out = prepare_instagram_image(_img(800, 800, mode="RGBA"))
    assert _open(out.data).mode == "RGB"


def test_too_tall_cropped_to_4_5() -> None:
    out = prepare_instagram_image(_img(800, 2000))
    w, h = _open(out.data).size
    assert out.cropped and abs(w / h - 0.8) < 0.01


def test_too_wide_cropped_to_191() -> None:
    out = prepare_instagram_image(_img(3000, 1000, fmt="JPEG"))
    w, h = _open(out.data).size
    assert out.cropped and abs(w / h - 1.91) < 0.01


@pytest.mark.parametrize("data", [b"", b"not an image at all", b"%PDF-1.4 fake"])
def test_rejects_non_images(data: bytes) -> None:
    with pytest.raises(ValidationFailed):
        prepare_instagram_image(data)


def test_rejects_gif_and_tiny() -> None:
    with pytest.raises(ValidationFailed):
        prepare_instagram_image(_img(800, 800, fmt="GIF"))
    with pytest.raises(ValidationFailed):
        prepare_instagram_image(_img(100, 100))


def test_rejects_oversize() -> None:
    with pytest.raises(ValidationFailed):
        prepare_instagram_image(b"\xff" * (8 * 1024 * 1024 + 1))
