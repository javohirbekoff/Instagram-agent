"""Background music for Reels, composed here in code: no music API, no stock tracks.

Each Reel gets its own short instrumental: a chord progression chosen from the post's seed,
a soft pad, a plucked bass, a light arpeggio and a gentle beat, faded in and out. Nothing is
copyrighted, so Instagram never mutes it. Pure Python (``array`` + ``math``): a 30 s track
takes about a second.
"""

from __future__ import annotations

import hashlib
import io
import math
import random
import wave
from array import array

RATE = 22050  # FFmpeg resamples to 44.1 kHz AAC; background music needs no more

# Semitone offsets from A (A minor / C major family): calm, upbeat-ish, works for any topic.
_PROGRESSIONS: tuple[tuple[tuple[int, ...], ...], ...] = (
    ((0, 3, 7), (-4, 0, 3), (3, 7, 10), (-2, 2, 5)),      # Am F C G
    ((3, 7, 10), (-2, 2, 5), (0, 3, 7), (-4, 0, 3)),      # C G Am F
    ((0, 3, 7), (5, 8, 12), (-4, 0, 3), (-2, 2, 5)),      # Am Dm F G
    ((-4, 0, 3), (3, 7, 10), (-2, 2, 5), (0, 3, 7)),      # F C G Am
)
_A3 = 220.0


def _freq(semitone: float) -> float:
    return _A3 * 2 ** (semitone / 12)


def _add_note(buf: array, start: int, length: int, freq: float, gain: float, *,
              attack: float, decay: float, harmonics: tuple[float, ...] = (1.0,)) -> None:
    """Mix one note into ``buf``: sine partials, linear attack, exponential decay."""
    end = min(start + length, len(buf))
    if end <= start:
        return
    att = max(int(attack * RATE), 1)
    k = 2 * math.pi * freq / RATE
    rel = 1.0 / max(decay * RATE, 1.0)
    n = end - start
    tail = min(int(0.02 * RATE), n)  # short fade at the cut: no click
    for i in range(n):
        env = (i / att if i < att else 1.0) * math.exp(-i * rel)
        if i >= n - tail:
            env *= (n - i) / tail
        s = 0.0
        for h, amp in enumerate(harmonics, start=1):
            s += amp * math.sin(k * h * i)
        buf[start + i] += gain * env * s


def _add_kick(buf: array, start: int, gain: float) -> None:
    length = min(int(0.18 * RATE), len(buf) - start)
    phase = 0.0
    tail = int(0.02 * RATE)
    for i in range(max(length, 0)):
        f = 45 + 70 * math.exp(-i / (0.03 * RATE))
        phase += 2 * math.pi * f / RATE
        fade = min(1.0, (length - i) / tail)
        buf[start + i] += gain * fade * math.exp(-i / (0.06 * RATE)) * math.sin(phase)


def _add_hat(buf: array, start: int, gain: float, rnd: random.Random) -> None:
    length = min(int(0.05 * RATE), len(buf) - start)
    prev = 0.0
    for i in range(max(length, 0)):
        n = rnd.uniform(-1, 1)
        hp = n - prev  # crude high-pass: keeps the "tss", drops the rumble
        prev = n
        buf[start + i] += gain * math.exp(-i / (0.012 * RATE)) * hp


def compose(seconds: float, seed: str) -> bytes:
    """A ``seconds``-long mono 16-bit WAV, the same for the same seed."""
    seconds = max(1.0, min(float(seconds), 95.0))
    h = int(hashlib.sha256(seed.encode()).hexdigest(), 16)
    rnd = random.Random(h)
    prog = _PROGRESSIONS[h % len(_PROGRESSIONS)]
    key = rnd.choice((0, -2, 2, -5, 3))  # transpose so tracks don't all sound the same
    bpm = rnd.choice((88, 92, 96, 100, 104))
    beat = 60.0 / bpm
    bar = 4 * beat
    total = int(seconds * RATE)
    buf = array("d", bytes(8 * total))

    t, bar_i = 0.0, 0
    while t < seconds:
        chord = [c + key for c in prog[bar_i % len(prog)]]
        s0, blen = int(t * RATE), int(bar * RATE)
        for c in chord:  # warm pad held through the bar
            _add_note(buf, s0, blen + int(0.3 * RATE), _freq(c), 0.06,
                      attack=0.4, decay=bar * 1.5, harmonics=(1.0, 0.25, 0.08))
        for b in range(4):
            bs = int((t + b * beat) * RATE)
            if bs >= total:
                break
            # plucked bass: root on 1 and 3, fifth on 2 and 4
            _add_note(buf, bs, int(beat * RATE), _freq(chord[0] - 12 + (7 if b % 2 else 0)),
                      0.16, attack=0.012, decay=0.35, harmonics=(1.0, 0.4))
            if b in (0, 2):
                _add_kick(buf, bs, 0.35)
            _add_hat(buf, bs + int(beat * RATE / 2), 0.05, rnd)
            # arpeggio: eighth notes up the chord, an octave higher
            for e in range(2):
                note = chord[(b * 2 + e) % 3] + 12
                _add_note(buf, bs + int(e * beat / 2 * RATE), int(beat / 2 * RATE),
                          _freq(note), 0.045, attack=0.01, decay=0.18,
                          harmonics=(1.0, 0.3))
        t += bar
        bar_i += 1

    fade = int(min(1.0, seconds / 4) * RATE)
    peak = max(1e-9, max(abs(v) for v in buf))
    scale = 0.7 * 32767 / peak  # music sits under the visuals: leave headroom
    pcm = array("h", bytes(2 * total))
    for i in range(total):
        env = 1.0
        if i < fade:
            env = i / fade
        elif i > total - fade:
            env = (total - i) / fade
        pcm[i] = int(buf[i] * scale * env)
    out = io.BytesIO()
    with wave.open(out, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(RATE)
        w.writeframes(pcm.tobytes())
    return out.getvalue()


__all__ = ["RATE", "compose"]
