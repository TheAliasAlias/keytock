#!/usr/bin/env python3
"""Synthesize KeyTock's built-in keyboard sounds.

The built-in packs are original, procedurally generated recordings: short
noise bursts shaped by resonant filters, layered with damped modes that stand
in for the keycap, switch housing and stabilizer.  No audio is sampled from
third-party sound packs.

Usage:
    python3 tools/generate_sounds.py
"""

from __future__ import annotations

import math
import random
import struct
import wave
from pathlib import Path

SR = 44100
ROOT = Path(__file__).resolve().parent.parent
OUT_DIR = ROOT / "sounds"


def _bandpass(samples: list[float], f0: float, q: float) -> list[float]:
    """RBJ band-pass biquad (0 dB peak gain)."""
    w0 = 2.0 * math.pi * f0 / SR
    alpha = math.sin(w0) / (2.0 * q)
    b0, b1, b2 = alpha, 0.0, -alpha
    a0, a1, a2 = 1.0 + alpha, -2.0 * math.cos(w0), 1.0 - alpha
    b0, b1, b2, a1, a2 = b0 / a0, b1 / a0, b2 / a0, a1 / a0, a2 / a0
    x1 = x2 = y1 = y2 = 0.0
    out = []
    for x in samples:
        y = b0 * x + b1 * x1 + b2 * x2 - a1 * y1 - a2 * y2
        x2, x1 = x1, x
        y2, y1 = y1, y
        out.append(y)
    return out


def _noise(out: list[float], *, start_ms: float, dur_ms: float, amp: float,
           tau_ms: float, center: float, q: float, seed: int,
           attack_ms: float = 0.18) -> None:
    rng = random.Random(seed)
    count = max(1, int(dur_ms * SR / 1000.0))
    raw = [rng.uniform(-1.0, 1.0) for _ in range(count)]
    filtered = _bandpass(raw, center, q)
    start = int(start_ms * SR / 1000.0)
    tau = tau_ms / 1000.0
    attack = max(1e-5, attack_ms / 1000.0)
    for i, value in enumerate(filtered):
        idx = start + i
        if idx >= len(out):
            break
        t = i / SR
        env = (1.0 - math.exp(-t / attack)) * math.exp(-t / tau)
        out[idx] += amp * value * env


def _tone(out: list[float], *, freq: float, amp: float, tau_ms: float,
          start_ms: float = 0.0, attack_ms: float = 0.25,
          phase: float = 0.0, glide: float = 0.0,
          glide_tau_ms: float = 14.0) -> None:
    """Damped sine mode; ``glide`` bends the pitch down slightly as it decays."""
    start = int(start_ms * SR / 1000.0)
    tau = tau_ms / 1000.0
    attack = max(1e-5, attack_ms / 1000.0)
    glide_tau = glide_tau_ms / 1000.0
    ph = phase
    for idx in range(start, len(out)):
        t = (idx - start) / SR
        inst_freq = freq * (1.0 + glide * math.exp(-t / glide_tau))
        ph += 2.0 * math.pi * inst_freq / SR
        env = (1.0 - math.exp(-t / attack)) * math.exp(-t / tau)
        out[idx] += amp * math.sin(ph) * env


def _render(spec: dict, *, peak: float, seed: int) -> list[float]:
    n = int(spec["duration_ms"] * SR / 1000.0)
    out = [0.0] * n
    for i, noise in enumerate(spec.get("noise", [])):
        params = dict(noise)
        params.setdefault("start_ms", 0.0)
        _noise(out, seed=seed * 31 + i * 7 + 1, **params)
    for i, tone in enumerate(spec.get("tones", [])):
        params = dict(tone)
        params.setdefault("phase", (i * 1.91) % (2.0 * math.pi))
        _tone(out, **params)

    # Remove any DC offset before shaping the edges.
    mean = sum(out) / len(out)
    out = [v - mean for v in out]

    # Soft saturation adds a little harmonic richness and keeps peaks tame.
    drive = 1.15
    out = [math.tanh(v * drive) for v in out]

    # Short fade-in to avoid a click, longer cosine fade-out to end cleanly.
    fade_in = int(0.0004 * SR)
    for i in range(min(fade_in, n)):
        out[i] *= i / fade_in
    fade_out = min(int(0.014 * SR), n // 3)
    for i in range(fade_out):
        idx = n - fade_out + i
        out[idx] *= 0.5 * (1.0 + math.cos(math.pi * i / fade_out))

    max_abs = max((abs(v) for v in out), default=1.0) or 1.0
    scale = (peak * 32767.0) / max_abs
    return [v * scale for v in out]


def _write_wav(path: Path, samples: list[float]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    frames = b"".join(struct.pack("<h", max(-32767, min(32767, int(round(v))))) for v in samples)
    with wave.open(str(path), "wb") as handle:
        handle.setnchannels(1)
        handle.setsampwidth(2)
        handle.setframerate(SR)
        handle.writeframes(frames)


# ---------------------------------------------------------------------------
# Sound specs
# ---------------------------------------------------------------------------

MECHANICAL = {
    "peak": 0.86,
    "normal": {
        "duration_ms": 100,
        "noise": [
            {"center": 4300, "q": 0.8, "amp": 0.58, "tau_ms": 1.6, "dur_ms": 24},
            {"center": 1600, "q": 0.9, "amp": 0.26, "tau_ms": 4.0, "dur_ms": 30},
        ],
        "tones": [
            {"freq": 232, "amp": 0.44, "tau_ms": 18, "glide": 0.035},
            {"freq": 478, "amp": 0.31, "tau_ms": 12},
            {"freq": 1140, "amp": 0.24, "tau_ms": 7},
            {"freq": 2680, "amp": 0.28, "tau_ms": 4.5},
            {"freq": 4210, "amp": 0.18, "tau_ms": 2.8},
            {"freq": 150, "amp": 0.30, "tau_ms": 13, "start_ms": 7.0, "glide": 0.05},
            {"freq": 760, "amp": 0.13, "tau_ms": 6, "start_ms": 7.0},
        ],
    },
    "space": {
        "duration_ms": 195,
        "noise": [
            {"center": 900, "q": 0.6, "amp": 0.30, "tau_ms": 5.0, "dur_ms": 40},
            {"center": 2800, "q": 0.9, "amp": 0.15, "tau_ms": 2.0, "dur_ms": 25, "start_ms": 1.0},
            {"center": 700, "q": 1.2, "amp": 0.10, "tau_ms": 3.0, "dur_ms": 25, "start_ms": 13.0},
        ],
        "tones": [
            {"freq": 116, "amp": 0.68, "tau_ms": 44, "glide": 0.06},
            {"freq": 204, "amp": 0.48, "tau_ms": 31, "glide": 0.03},
            {"freq": 335, "amp": 0.30, "tau_ms": 20},
            {"freq": 690, "amp": 0.17, "tau_ms": 12},
            {"freq": 1500, "amp": 0.09, "tau_ms": 7},
            {"freq": 92, "amp": 0.42, "tau_ms": 28, "start_ms": 6.0, "glide": 0.05},
            {"freq": 260, "amp": 0.22, "tau_ms": 15, "start_ms": 6.0},
        ],
    },
    "enter": {
        "duration_ms": 160,
        "noise": [
            {"center": 3300, "q": 0.8, "amp": 0.38, "tau_ms": 2.0, "dur_ms": 25},
            {"center": 1100, "q": 0.8, "amp": 0.24, "tau_ms": 4.0, "dur_ms": 32},
            {"center": 5200, "q": 1.0, "amp": 0.17, "tau_ms": 1.4, "dur_ms": 18, "start_ms": 5.0},
        ],
        "tones": [
            {"freq": 165, "amp": 0.58, "tau_ms": 30, "glide": 0.05},
            {"freq": 284, "amp": 0.40, "tau_ms": 21, "glide": 0.03},
            {"freq": 612, "amp": 0.26, "tau_ms": 12},
            {"freq": 1450, "amp": 0.25, "tau_ms": 7},
            {"freq": 2900, "amp": 0.20, "tau_ms": 4},
            {"freq": 120, "amp": 0.40, "tau_ms": 18, "start_ms": 8.0, "glide": 0.05},
            {"freq": 410, "amp": 0.19, "tau_ms": 11, "start_ms": 8.0},
        ],
    },
    "escape": {
        "duration_ms": 90,
        "noise": [
            {"center": 5200, "q": 0.9, "amp": 0.52, "tau_ms": 1.25, "dur_ms": 20},
            {"center": 2400, "q": 0.8, "amp": 0.22, "tau_ms": 3.0, "dur_ms": 24},
        ],
        "tones": [
            {"freq": 312, "amp": 0.28, "tau_ms": 11, "glide": 0.04},
            {"freq": 760, "amp": 0.34, "tau_ms": 7},
            {"freq": 1620, "amp": 0.37, "tau_ms": 5},
            {"freq": 3150, "amp": 0.30, "tau_ms": 3.2},
            {"freq": 4700, "amp": 0.20, "tau_ms": 2.0},
        ],
    },
}

TYPEWRITER = {
    "peak": 0.82,
    "normal": {
        "duration_ms": 120,
        "noise": [
            {"center": 3600, "q": 1.2, "amp": 0.42, "tau_ms": 2.2, "dur_ms": 26},
            {"center": 7000, "q": 1.0, "amp": 0.17, "tau_ms": 1.0, "dur_ms": 16},
            {"center": 4800, "q": 1.3, "amp": 0.22, "tau_ms": 1.3, "dur_ms": 18, "start_ms": 17.0},
        ],
        "tones": [
            {"freq": 328, "amp": 0.38, "tau_ms": 15, "glide": 0.03},
            {"freq": 920, "amp": 0.24, "tau_ms": 9},
            {"freq": 2350, "amp": 0.28, "tau_ms": 13},
            {"freq": 3820, "amp": 0.22, "tau_ms": 9},
            {"freq": 5200, "amp": 0.12, "tau_ms": 4},
            {"freq": 2700, "amp": 0.15, "tau_ms": 3, "start_ms": 17.0},
            {"freq": 1200, "amp": 0.11, "tau_ms": 4, "start_ms": 17.0},
        ],
    },
    "space": {
        "duration_ms": 215,
        "noise": [
            {"center": 1300, "q": 0.7, "amp": 0.32, "tau_ms": 5.0, "dur_ms": 36},
            {"center": 300, "q": 0.7, "amp": 0.24, "tau_ms": 8.0, "dur_ms": 45},
        ],
        "tones": [
            {"freq": 104, "amp": 0.62, "tau_ms": 46, "glide": 0.055},
            {"freq": 174, "amp": 0.44, "tau_ms": 34, "glide": 0.03},
            {"freq": 290, "amp": 0.28, "tau_ms": 20},
            {"freq": 1520, "amp": 0.12, "tau_ms": 28},
            {"freq": 2230, "amp": 0.07, "tau_ms": 20},
            {"freq": 82, "amp": 0.38, "tau_ms": 30, "start_ms": 8.0, "glide": 0.05},
        ],
    },
    "enter": {
        "duration_ms": 250,
        "noise": [
            {"center": 3000, "q": 1.1, "amp": 0.35, "tau_ms": 2.5, "dur_ms": 26},
            {"center": 900, "q": 0.8, "amp": 0.20, "tau_ms": 5.0, "dur_ms": 36},
            {"center": 6000, "q": 1.5, "amp": 0.17, "tau_ms": 1.2, "dur_ms": 16, "start_ms": 6.0},
        ],
        "tones": [
            {"freq": 150, "amp": 0.45, "tau_ms": 26, "glide": 0.04},
            {"freq": 310, "amp": 0.32, "tau_ms": 18},
            {"freq": 1250, "amp": 0.20, "tau_ms": 8},
            {"freq": 2600, "amp": 0.16, "tau_ms": 5},
            {"freq": 1568, "amp": 0.23, "tau_ms": 72, "start_ms": 11.0, "attack_ms": 0.6},
            {"freq": 3136, "amp": 0.08, "tau_ms": 38, "start_ms": 11.0, "attack_ms": 0.6},
        ],
    },
    "escape": {
        "duration_ms": 155,
        "noise": [
            {"center": 5000, "q": 1.3, "amp": 0.38, "tau_ms": 1.5, "dur_ms": 20},
            {"center": 1600, "q": 1.0, "amp": 0.16, "tau_ms": 3.0, "dur_ms": 24},
        ],
        "tones": [
            {"freq": 380, "amp": 0.24, "tau_ms": 10},
            {"freq": 1100, "amp": 0.22, "tau_ms": 8},
            {"freq": 2080, "amp": 0.30, "tau_ms": 45, "attack_ms": 0.4},
            {"freq": 3320, "amp": 0.23, "tau_ms": 28, "attack_ms": 0.4},
            {"freq": 4250, "amp": 0.17, "tau_ms": 12},
        ],
    },
}

SOFT = {
    "peak": 0.72,
    "normal": {
        "duration_ms": 80,
        "noise": [
            {"center": 500, "q": 0.5, "amp": 0.28, "tau_ms": 4.0, "dur_ms": 28},
            {"center": 1400, "q": 0.7, "amp": 0.10, "tau_ms": 2.0, "dur_ms": 18},
        ],
        "tones": [
            {"freq": 205, "amp": 0.55, "tau_ms": 14, "glide": 0.035},
            {"freq": 392, "amp": 0.30, "tau_ms": 9},
            {"freq": 820, "amp": 0.16, "tau_ms": 5},
        ],
    },
    "space": {
        "duration_ms": 140,
        "noise": [
            {"center": 420, "q": 0.5, "amp": 0.26, "tau_ms": 6.0, "dur_ms": 38},
        ],
        "tones": [
            {"freq": 104, "amp": 0.66, "tau_ms": 32, "glide": 0.05},
            {"freq": 176, "amp": 0.42, "tau_ms": 21},
            {"freq": 320, "amp": 0.20, "tau_ms": 11},
        ],
    },
    "enter": {
        "duration_ms": 110,
        "noise": [
            {"center": 650, "q": 0.6, "amp": 0.24, "tau_ms": 4.0, "dur_ms": 30},
        ],
        "tones": [
            {"freq": 142, "amp": 0.55, "tau_ms": 21, "glide": 0.045},
            {"freq": 255, "amp": 0.32, "tau_ms": 13},
            {"freq": 540, "amp": 0.16, "tau_ms": 7},
        ],
    },
    "escape": {
        "duration_ms": 70,
        "noise": [
            {"center": 1800, "q": 0.8, "amp": 0.22, "tau_ms": 1.6, "dur_ms": 20},
            {"center": 600, "q": 0.7, "amp": 0.16, "tau_ms": 3.0, "dur_ms": 24},
        ],
        "tones": [
            {"freq": 300, "amp": 0.36, "tau_ms": 10},
            {"freq": 710, "amp": 0.28, "tau_ms": 6},
            {"freq": 1420, "amp": 0.16, "tau_ms": 4},
        ],
    },
}

PACKS = {
    "mechanical": MECHANICAL,
    "typewriter": TYPEWRITER,
    "soft": SOFT,
}


def main() -> None:
    for pack_index, (pack_name, pack) in enumerate(PACKS.items(), start=1):
        for kind_index, kind in enumerate(("normal", "space", "enter", "escape"), start=1):
            seed = pack_index * 100 + kind_index
            samples = _render(pack[kind], peak=pack["peak"], seed=seed)
            path = OUT_DIR / pack_name / f"{kind}.wav"
            _write_wav(path, samples)
            print(f"wrote {path.relative_to(ROOT)} ({len(samples) / SR * 1000:.0f} ms)")


if __name__ == "__main__":
    main()
