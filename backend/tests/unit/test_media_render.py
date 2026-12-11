"""Rendered media matches Instagram specs (sizes, formats, video codecs)."""

from __future__ import annotations

import io
import json
import shutil
import subprocess

import pytest

PIL = pytest.importorskip("PIL")
from PIL import Image  # noqa: E402

from app.services import media_render as mr  # noqa: E402


def _size(data: bytes) -> tuple[str, tuple[int, int]]:
    img = Image.open(io.BytesIO(data))
    return img.format, img.size


def test_feed_and_story_sizes() -> None:
    card = mr.CardText("Juda uzun sarlavha " * 12, ("Birinchi fikr", "Ikkinchi fikr " * 10),
                       "Maslahat", "@test")
    assert _size(mr.render_feed_image(card, seed="a")) == ("JPEG", (1080, 1350))
    assert _size(mr.render_story_image(card, seed="b")) == ("JPEG", (1080, 1920))


def test_clean_text_unifies_apostrophes() -> None:
    assert mr.clean_text("oʻzbek  g‘oya\n") == "o’zbek g’oya"


def test_palette_is_deterministic() -> None:
    assert mr.palette_for("x") == mr.palette_for("x")


def test_scene_durations_bounded() -> None:
    d = mr.scene_durations([mr.CardText("a"), mr.CardText("so'z " * 40)])
    assert d == [2.5, 6.0]


@pytest.mark.skipif(shutil.which("ffmpeg") is None or shutil.which("ffprobe") is None,
                    reason="ffmpeg not installed")
async def test_reel_is_instagram_compatible_mp4(tmp_path) -> None:  # type: ignore[no-untyped-def]
    scenes = [mr.CardText("Hook"), mr.CardText("Bir"), mr.CardText("Saqlang", footer="@t")]
    video = await mr.render_reel(scenes, seed="s")
    path = str(tmp_path / "reel.mp4")
    (tmp_path / "reel.mp4").write_bytes(video.data)
    probe = json.loads(subprocess.run(  # noqa: S603
        ["ffprobe", "-v", "error", "-show_streams", "-show_format", "-of", "json", path],  # noqa: S607
        capture_output=True, check=True, text=True).stdout)
    v = next(s for s in probe["streams"] if s["codec_type"] == "video")
    a = next(s for s in probe["streams"] if s["codec_type"] == "audio")
    assert (v["codec_name"], v["width"], v["height"], v["pix_fmt"]) == ("h264", 1080, 1920,
                                                                        "yuv420p")
    assert a["codec_name"] == "aac"
    assert 5 <= float(probe["format"]["duration"]) <= 90


async def test_reel_needs_scenes() -> None:
    with pytest.raises(mr.RenderError):
        await mr.render_reel([mr.CardText("only one")], seed="s")
