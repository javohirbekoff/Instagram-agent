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


def _photo() -> bytes:
    import io as _io

    from PIL import Image as _Image

    out = _io.BytesIO()
    _Image.new("RGB", (1024, 1536), "#7799bb").save(out, "PNG")
    return out.getvalue()


def test_photo_card_fills_feed_and_story_sizes() -> None:
    import io as _io

    from PIL import Image as _Image

    card = mr.CardText("Ertalab 5 daqiqada samaradorlikni oshiradigan odat", ("Telefonni oching",),
                       "Maslahat", "@brand")
    feed = _Image.open(_io.BytesIO(mr.render_photo_card(_photo(), card, seed="s")))
    story = _Image.open(_io.BytesIO(mr.render_photo_card(_photo(), card, seed="s", story=True)))
    assert (feed.format, feed.size, story.size) == ("JPEG", (1080, 1350), (1080, 1920))
    # the bottom is shaded for the text, the top keeps the photo's colour
    assert sum(feed.getpixel((540, 40))) > sum(feed.getpixel((40, 1340)))
    with pytest.raises(mr.RenderError):
        mr.render_photo_card(b"not an image", card, seed="s")


@pytest.mark.skipif(mr.ffmpeg_path() is None, reason="ffmpeg not installed")
async def test_clip_reel_with_and_without_audio(tmp_path) -> None:  # type: ignore[no-untyped-def]
    import subprocess

    card = mr.CardText("Hook matni", (), "Maslahat")
    exe = mr.ffmpeg_path()
    silent, sound = tmp_path / "a.mp4", tmp_path / "b.mp4"
    subprocess.run([exe, "-loglevel", "error", "-y", "-f", "lavfi", "-i",
                    "testsrc=s=720x1280:d=5:r=24", "-pix_fmt", "yuv420p", str(silent)], check=True)
    subprocess.run([exe, "-loglevel", "error", "-y", "-f", "lavfi", "-i",
                    "testsrc=s=1280x720:d=5:r=24", "-f", "lavfi", "-i", "sine=d=5",
                    "-pix_fmt", "yuv420p", "-shortest", str(sound)], check=True)
    for clip in (silent, sound):
        v = await mr.render_clip_reel(clip.read_bytes(), card, seed="s")
        assert (v.width, v.height) == (1080, 1920) and 4000 <= v.duration_ms <= 6000
        assert v.data[4:8] == b"ftyp"


def _loudness(video: bytes, tmp_path) -> float:  # type: ignore[no-untyped-def]
    import re
    import subprocess

    path = tmp_path / "check.mp4"
    path.write_bytes(video)
    err = subprocess.run([mr.ffmpeg_path(), "-hide_banner", "-i", str(path), "-map", "0:a",
                          "-af", "volumedetect", "-f", "null", "-"],
                         capture_output=True, text=True, check=True).stderr
    return float(re.search(r"mean_volume: (-?[\d.]+) dB", err).group(1))  # type: ignore[union-attr]


@pytest.mark.skipif(mr.ffmpeg_path() is None, reason="ffmpeg not installed")
async def test_reels_have_real_music_not_silence(tmp_path) -> None:  # type: ignore[no-untyped-def]
    import subprocess

    scenes = [mr.CardText("Birinchi sahna", ("Bir",)), mr.CardText("Ikkinchi sahna", ("Ikki",))]
    reel = await mr.render_reel(scenes, seed="music")
    assert _loudness(reel.data, tmp_path) > -35  # silence would be about -91 dB

    silent = tmp_path / "s.mp4"
    subprocess.run([mr.ffmpeg_path(), "-loglevel", "error", "-y", "-f", "lavfi", "-i",
                    "testsrc=s=720x1280:d=5:r=24", "-pix_fmt", "yuv420p", str(silent)], check=True)
    clip = await mr.render_clip_reel(silent.read_bytes(), mr.CardText("Hook"), seed="s")
    assert _loudness(clip.data, tmp_path) > -35


def test_music_is_seeded_and_sized() -> None:
    import io as _io
    import wave as _wave

    from app.services.music import RATE, compose

    a, b = compose(3, "x"), compose(3, "y")
    assert a == compose(3, "x") and a != b
    with _wave.open(_io.BytesIO(a)) as w:
        assert w.getframerate() == RATE and abs(w.getnframes() - 3 * RATE) <= 1


@pytest.mark.skipif(mr.ffmpeg_path() is None, reason="ffmpeg not installed")
async def test_narrated_reel_waits_for_the_voice(tmp_path) -> None:  # type: ignore[no-untyped-def]
    from tests.unit.test_tts import _wav

    scenes = [mr.CardText("Bir", ()), mr.CardText("Ikki", ())]
    plain = await mr.render_reel(scenes, seed="v")
    voiced = await mr.render_reel(scenes, seed="v", voices=[_wav(4.0), None])
    # the first scene stays up until its 4 s line ends (+ lead-in and a short pause)
    assert voiced.duration_ms >= plain.duration_ms + 2000
    assert _loudness(voiced.data, tmp_path) > -35
    assert mr.voice_track([b"not a wav"], [3.0]) is None
