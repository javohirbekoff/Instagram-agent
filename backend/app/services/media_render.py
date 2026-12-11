"""Render the agent's own media: feed images, Story images and short Reels videos.

No paid image/video API is needed: the agent designs clean typographic cards with Pillow and
turns a sequence of them into an MP4 with FFmpeg. Everything here is deterministic and
offline, so it is fast and testable.

Instagram specs followed:
* Feed image: JPEG, 1080x1350 (4:5).
* Story image: JPEG, 1080x1920 (9:16); text kept inside the safe zone (top ~250 px and
  bottom ~340 px are covered by Instagram's UI).
* Reels: MP4 (H.264 High, yuv420p, 30 fps, AAC audio, ``+faststart``), 1080x1920, 5–90 s.
"""

from __future__ import annotations

import asyncio
import hashlib
import io
import os
import shutil
import tempfile
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

from app.core.errors import AppError

FEED_SIZE = (1080, 1350)
STORY_SIZE = (1080, 1920)

# (top colour, bottom colour, accent, text, muted text)
PALETTES: tuple[tuple[str, str, str, str, str], ...] = (
    ("#0f172a", "#1e293b", "#38bdf8", "#f8fafc", "#cbd5e1"),
    ("#1a1033", "#3b1d6e", "#f472b6", "#fdf4ff", "#e9d5ff"),
    ("#052e2b", "#0f4c45", "#34d399", "#ecfdf5", "#a7f3d0"),
    ("#fff7ed", "#ffedd5", "#ea580c", "#1c1917", "#57534e"),
    ("#f8fafc", "#e2e8f0", "#2563eb", "#0f172a", "#475569"),
    ("#111827", "#000000", "#facc15", "#ffffff", "#d1d5db"),
)

_BOLD = (
    "/usr/share/fonts/opentype/inter/Inter-Bold.otf",
    "/usr/share/fonts/truetype/inter/Inter-Bold.ttf",
    "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
    "/usr/share/fonts/truetype/liberation/LiberationSans-Bold.ttf",
)
_REGULAR = (
    "/usr/share/fonts/opentype/inter/Inter-Regular.otf",
    "/usr/share/fonts/truetype/inter/Inter-Regular.ttf",
    "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
    "/usr/share/fonts/truetype/liberation/LiberationSans-Regular.ttf",
)


class RenderError(AppError):
    code, status_code = "RENDER_FAILED", 500


@lru_cache(maxsize=4)
def _font_path(bold: bool) -> str | None:
    env = os.environ.get("AUTOPILOT_FONT_BOLD" if bold else "AUTOPILOT_FONT_REGULAR")
    for p in ((env,) if env else ()) + (_BOLD if bold else _REGULAR):
        if p and Path(p).is_file():
            return p
    return None


@lru_cache(maxsize=64)
def _font(size: int, bold: bool) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    path = _font_path(bold)
    if path:
        return ImageFont.truetype(path, size)
    return ImageFont.load_default(size)


def clean_text(text: str) -> str:
    """Uzbek Latin uses several apostrophe look-alikes; render them with one glyph every font has."""
    for ch in ("ʻ", "ʼ", "‘", "`", "´"):
        text = text.replace(ch, "’")
    return " ".join(text.replace("\r", " ").split())


def palette_for(seed: str) -> tuple[str, str, str, str, str]:
    idx = int(hashlib.sha256(seed.encode()).hexdigest(), 16) % len(PALETTES)
    return PALETTES[idx]


def _rgb(hex_color: str) -> tuple[int, int, int]:
    h = hex_color.lstrip("#")
    return int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16)


def _background(size: tuple[int, int], pal: tuple[str, str, str, str, str]) -> Image.Image:
    w, h = size
    top, bottom = _rgb(pal[0]), _rgb(pal[1])
    grad = Image.new("RGB", (1, h))
    for y in range(h):
        t = y / max(h - 1, 1)
        grad.putpixel((0, y), tuple(round(top[i] + (bottom[i] - top[i]) * t) for i in range(3)))
    img = grad.resize((w, h))
    # soft accent shapes give the card depth without distracting from the text
    layer = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    d = ImageDraw.Draw(layer)
    acc = _rgb(pal[2])
    d.ellipse((w * 0.55, -h * 0.12, w * 1.25, h * 0.32), fill=(*acc, 38))
    d.ellipse((-w * 0.3, h * 0.78, w * 0.35, h * 1.15), fill=(*acc, 26))
    img.paste(layer, (0, 0), layer)
    return img


def _wrap(draw: ImageDraw.ImageDraw, text: str, font: ImageFont.FreeTypeFont | ImageFont.ImageFont,
          max_width: int) -> list[str]:
    words, lines, cur = text.split(), [], ""
    for word in words:
        trial = f"{cur} {word}".strip()
        if draw.textlength(trial, font=font) <= max_width:
            cur = trial
            continue
        if cur:
            lines.append(cur)
        # a single word longer than the line: hard-split it
        while draw.textlength(word, font=font) > max_width and len(word) > 1:
            cut = len(word)
            while cut > 1 and draw.textlength(word[:cut], font=font) > max_width:
                cut -= 1
            lines.append(word[:cut])
            word = word[cut:]
        cur = word
    if cur:
        lines.append(cur)
    return lines


def _fit(draw: ImageDraw.ImageDraw, text: str, *, bold: bool, max_width: int, max_height: int,
         start: int, minimum: int, spacing: float = 1.18
         ) -> tuple[ImageFont.FreeTypeFont | ImageFont.ImageFont, list[str], int]:
    """Largest font size whose wrapped text fits the box. Returns (font, lines, line_height)."""
    size = start
    while True:
        font = _font(size, bold)
        lines = _wrap(draw, text, font, max_width)
        line_h = round(size * spacing)
        if len(lines) * line_h <= max_height or size <= minimum:
            if size <= minimum and len(lines) * line_h > max_height:
                keep = max(1, max_height // line_h)
                lines = lines[:keep]
                lines[-1] = lines[-1].rstrip(".,;: ") + "…"
            return font, lines, line_h
        size -= 4


def _draw_lines(draw: ImageDraw.ImageDraw, lines: list[str], font: ImageFont.FreeTypeFont |
                ImageFont.ImageFont, x: int, y: int, line_h: int, color: str,
                *, center_width: int | None = None) -> int:
    for line in lines:
        lx = x
        if center_width is not None:
            lx = x + round((center_width - draw.textlength(line, font=font)) / 2)
        draw.text((lx, y), line, font=font, fill=color)
        y += line_h
    return y


def _jpeg(img: Image.Image) -> bytes:
    out = io.BytesIO()
    img.save(out, format="JPEG", quality=92, optimize=True)
    return out.getvalue()


def _png(img: Image.Image) -> bytes:
    out = io.BytesIO()
    img.save(out, format="PNG")
    return out.getvalue()


def _pill(draw: ImageDraw.ImageDraw, x: int, y: int, text: str, pal: tuple[str, ...],
          size: int = 30) -> int:
    font = _font(size, True)
    tw = round(draw.textlength(text, font=font))
    h = round(size * 1.9)
    draw.rounded_rectangle((x, y, x + tw + size * 1.6, y + h), radius=h // 2, fill=pal[2])
    draw.text((x + size * 0.8, y + (h - size) / 2 - size * 0.12), text, font=font, fill=pal[0]
              if pal[0] not in ("#fff7ed", "#f8fafc") else "#ffffff")
    return y + h


@dataclass(frozen=True, slots=True)
class CardText:
    headline: str
    points: tuple[str, ...] = ()
    label: str = ""
    footer: str = ""


def render_feed_image(card: CardText, *, seed: str) -> bytes:
    """1080x1350 JPEG: label pill, big headline, up to 4 key points, footer."""
    pal = palette_for(seed)
    img = _background(FEED_SIZE, pal)
    d = ImageDraw.Draw(img)
    margin, width = 96, FEED_SIZE[0] - 192
    y = 110
    if card.label:
        y = _pill(d, margin, y, clean_text(card.label).upper()[:40], pal) + 56
    points = [clean_text(p) for p in card.points if p.strip()][:4]
    head_box = 520 if points else 900
    font, lines, lh = _fit(d, clean_text(card.headline), bold=True, max_width=width,
                           max_height=head_box, start=96, minimum=52, spacing=1.12)
    y = _draw_lines(d, lines, font, margin, y, lh, pal[3]) + 40
    if points:
        d.rectangle((margin, y, margin + 120, y + 8), fill=pal[2])
        y += 56
        avail = FEED_SIZE[1] - 190 - y
        per = max(avail // len(points), 60)
        for p in points:
            pf, plines, plh = _fit(d, p, bold=False, max_width=width - 56, max_height=per - 18,
                                   start=42, minimum=28, spacing=1.25)
            d.ellipse((margin, y + plh * 0.32, margin + 20, y + plh * 0.32 + 20), fill=pal[2])
            y = _draw_lines(d, plines, pf, margin + 56, y, plh, pal[4]) + 18
    if card.footer:
        ff = _font(32, True)
        d.text((margin, FEED_SIZE[1] - 120), clean_text(card.footer)[:60], font=ff, fill=pal[3])
    return _jpeg(img)


def render_story_image(card: CardText, *, seed: str) -> bytes:
    """1080x1920 JPEG, everything inside the Story safe zone, centred."""
    return _jpeg(_story_canvas(card, seed=seed))


def _story_canvas(card: CardText, *, seed: str, progress: tuple[int, int] | None = None
                  ) -> Image.Image:
    pal = palette_for(seed)
    img = _background(STORY_SIZE, pal)
    d = ImageDraw.Draw(img)
    margin, width = 90, STORY_SIZE[0] - 180
    safe_top, safe_bottom = 300, STORY_SIZE[1] - 380
    if progress is not None:  # Reels scene indicator
        i, n = progress
        seg = (width - (n - 1) * 12) / n
        for k in range(n):
            x0 = margin + k * (seg + 12)
            d.rounded_rectangle((x0, 210, x0 + seg, 220), radius=5,
                                fill=pal[2] if k <= i else pal[4])
    blocks: list[tuple[ImageFont.FreeTypeFont | ImageFont.ImageFont, list[str], int, str]] = []
    head = clean_text(card.headline)
    points = [clean_text(p) for p in card.points if p.strip()][:3]
    hf, hl, hlh = _fit(d, head, bold=True, max_width=width, max_height=760 if points else 1000,
                       start=104, minimum=56, spacing=1.12)
    blocks.append((hf, hl, hlh, pal[3]))
    for p in points:
        pf, pl, plh = _fit(d, p, bold=False, max_width=width, max_height=260, start=48,
                           minimum=32, spacing=1.25)
        blocks.append((pf, pl, plh, pal[4]))
    gap = 48
    total = sum(len(b[1]) * b[2] for b in blocks) + gap * (len(blocks) - 1)
    label_h = 110 if card.label else 0
    y = safe_top + max((safe_bottom - safe_top - total - label_h) // 2, 0)
    if card.label:
        font = _font(30, True)
        lw = d.textlength(clean_text(card.label).upper()[:40], font=font) + 48
        _pill(d, round((STORY_SIZE[0] - lw) / 2), y, clean_text(card.label).upper()[:40], pal)
        y += label_h
    for idx, (f, lines, lh, color) in enumerate(blocks):
        y = _draw_lines(d, lines, f, margin, y, lh, color, center_width=width)
        if idx == 0 and len(blocks) > 1:
            d.rectangle((STORY_SIZE[0] // 2 - 60, y + 14, STORY_SIZE[0] // 2 + 60, y + 22),
                        fill=pal[2])
        y += gap
    if card.footer:
        ff = _font(34, True)
        text = clean_text(card.footer)[:60]
        d.text(((STORY_SIZE[0] - d.textlength(text, font=ff)) / 2, safe_bottom + 40), text,
               font=ff, fill=pal[3])
    return img


# ---------------------------------------------------------------- Reels
@dataclass(frozen=True, slots=True)
class RenderedVideo:
    data: bytes
    width: int
    height: int
    duration_ms: int


def ffmpeg_path() -> str | None:
    return os.environ.get("FFMPEG_PATH") or shutil.which("ffmpeg")


def reel_frames(scenes: list[CardText], *, seed: str) -> list[bytes]:
    n = len(scenes)
    return [_png(_story_canvas(s, seed=seed, progress=(i, n))) for i, s in enumerate(scenes)]


def scene_durations(scenes: list[CardText]) -> list[float]:
    """Long enough to read: ~0.35 s per word, 2.5–6 s per scene."""
    out = []
    for s in scenes:
        words = len((s.headline + " " + " ".join(s.points)).split())
        out.append(round(min(max(words * 0.35, 2.5), 6.0), 2))
    return out


async def render_reel(scenes: list[CardText], *, seed: str,
                      time_limit: float = 240) -> RenderedVideo:
    """Scenes -> 1080x1920 MP4 with soft fades and a silent AAC track."""
    if not 2 <= len(scenes) <= 8:
        raise RenderError("Reels uchun 2–8 sahna kerak")
    exe = ffmpeg_path()
    if exe is None:
        raise RenderError("Serverda FFmpeg o'rnatilmagan — Reels yaratib bo'lmaydi")
    frames = await asyncio.to_thread(reel_frames, scenes, seed=seed)
    durations = scene_durations(scenes)
    total = sum(durations)
    with tempfile.TemporaryDirectory(prefix="reel-") as tmp:
        args: list[str] = [exe, "-hide_banner", "-loglevel", "error", "-y"]
        for i, (png, dur) in enumerate(zip(frames, durations, strict=True)):
            path = Path(tmp) / f"s{i}.png"
            path.write_bytes(png)
            args += ["-loop", "1", "-framerate", "30", "-t", f"{dur}", "-i", str(path)]
        args += ["-f", "lavfi", "-t", f"{total}", "-i", "anullsrc=r=44100:cl=stereo"]
        chains = []
        for i, dur in enumerate(durations):
            chains.append(
                f"[{i}:v]scale=1080:1920,setsar=1,format=yuv420p,"
                f"fade=t=in:st=0:d=0.35,fade=t=out:st={max(dur - 0.35, 0):.2f}:d=0.35[v{i}]")
        concat = "".join(f"[v{i}]" for i in range(len(durations)))
        graph = ";".join(chains) + f";{concat}concat=n={len(durations)}:v=1:a=0[outv]"
        out = Path(tmp) / "reel.mp4"
        args += ["-filter_complex", graph, "-map", "[outv]", "-map", f"{len(durations)}:a",
                 "-c:v", "libx264", "-preset", "veryfast", "-profile:v", "high", "-crf", "21",
                 "-r", "30", "-pix_fmt", "yuv420p", "-c:a", "aac", "-b:a", "128k", "-ar", "44100",
                 "-shortest", "-movflags", "+faststart", str(out)]
        proc = await asyncio.create_subprocess_exec(
            *args, stdout=asyncio.subprocess.DEVNULL, stderr=asyncio.subprocess.PIPE)
        try:
            _, err = await asyncio.wait_for(proc.communicate(), timeout=time_limit)
        except TimeoutError as exc:
            proc.kill()
            await proc.wait()
            raise RenderError("Reels videosini yaratish juda uzoq davom etdi") from exc
        if proc.returncode != 0 or not out.is_file():
            raise RenderError("FFmpeg xatosi: " + err.decode(errors="replace")[-300:])
        data = out.read_bytes()
    return RenderedVideo(data=data, width=1080, height=1920, duration_ms=round(total * 1000))


__all__ = ["CardText", "RenderError", "RenderedVideo", "ffmpeg_path", "render_feed_image",
           "render_reel", "render_story_image", "scene_durations"]
