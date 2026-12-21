#!/usr/bin/env python3
"""Generate illustrated Steampunk IA SVG sources, 2x transparent PNGs, and manifest.json.

All assets use sepia ink contours, multi-stop brushed metallic/wood gradients, rivets,
engraved hatching, and warm glass highlights inspired by the Steampunk Mechanical Lab
diorama reference. PNGs are rasterized at 2x logical resolution using ``rsvg-convert``.
"""

from __future__ import annotations

import argparse
import json
import math
import os
import shutil
import subprocess
import sys
import tempfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable

# ---------------------------------------------------------------------------
# Palette & ink constants (sepia-inked Victorian workshop)
# ---------------------------------------------------------------------------
INK_DARK = "#1b120d"
INK_MID = "#241711"
INK_SOFT = "#3e281b"
INK_HATCH = "#23150e"
SPEC_IVORY = "#fff3cf"
SPEC_AMBER = "#f7d27e"

PROJECT_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_OUT_DIR = PROJECT_ROOT / "assets" / "steampunk"


@dataclass(frozen=True)
class AssetSpec:
    """Metadata and SVG builder for one steampunk asset."""

    name: str
    width: int  # Output PNG width at 2x logical resolution
    height: int  # Output PNG height at 2x logical resolution
    category: str  # gear | prop | effect | hud
    builder: Callable[[int, int], str]
    metadata: dict[str, Any] = field(default_factory=dict)


# ---------------------------------------------------------------------------
# Low-level formatting & atomic IO helpers
# ---------------------------------------------------------------------------
def _f(value: float) -> str:
    """Format a float compactly for SVG attributes."""
    text = f"{value:.2f}".rstrip("0").rstrip(".")
    return "0" if text == "-0" else text


def _write_text_atomic(path: Path, content: str) -> None:
    """Write UTF-8 text atomically in the target directory."""
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix=f".{path.name}.", dir=path.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(content)
        os.chmod(tmp_name, 0o644)
        os.replace(tmp_name, path)
    except Exception:
        if os.path.exists(tmp_name):
            os.unlink(tmp_name)
        raise


def _svg_doc(width: int, height: int, defs: str, body: str) -> str:
    """Wrap defs and body in a clean transparent SVG document (2x viewBox)."""
    if width <= 0 or height <= 0:
        raise ValueError(f"Invalid SVG dimensions: {width}x{height}")
    logical_w = width / 2
    logical_h = height / 2
    return (
        f'<svg xmlns="http://www.w3.org/2000/svg" '
        f'width="{_f(logical_w)}" height="{_f(logical_h)}" '
        f'viewBox="0 0 {width} {height}" '
        f'stroke-linejoin="round" stroke-linecap="round">\n'
        f"<defs>\n{defs}\n</defs>\n"
        f"{body}\n"
        f"</svg>\n"
    )


def _shared_defs() -> str:
    """Return shared multi-stop gradients for metals, woods, glass, and glows."""
    return """
    <!-- Brushed brass -->
    <linearGradient id="brass-lin" x1="0%" y1="0%" x2="100%" y2="100%">
      <stop offset="0%" stop-color="#f7dc96"/>
      <stop offset="28%" stop-color="#e3b65e"/>
      <stop offset="56%" stop-color="#b98133"/>
      <stop offset="82%" stop-color="#7c4e1f"/>
      <stop offset="100%" stop-color="#4f2f12"/>
    </linearGradient>
    <linearGradient id="brass-vert" x1="0%" y1="0%" x2="100%" y2="0%">
      <stop offset="0%" stop-color="#663e18"/>
      <stop offset="18%" stop-color="#c9933f"/>
      <stop offset="34%" stop-color="#f4d88c"/>
      <stop offset="48%" stop-color="#fff0bc"/>
      <stop offset="64%" stop-color="#c8913c"/>
      <stop offset="86%" stop-color="#7a4c1d"/>
      <stop offset="100%" stop-color="#472a0f"/>
    </linearGradient>
    <linearGradient id="brass-horiz" x1="0%" y1="0%" x2="0%" y2="100%">
      <stop offset="0%" stop-color="#6d441b"/>
      <stop offset="20%" stop-color="#dfa952"/>
      <stop offset="36%" stop-color="#fae29e"/>
      <stop offset="52%" stop-color="#c8913b"/>
      <stop offset="80%" stop-color="#73481c"/>
      <stop offset="100%" stop-color="#44270d"/>
    </linearGradient>
    <radialGradient id="brass-rad" cx="38%" cy="34%" r="72%">
      <stop offset="0%" stop-color="#ffefb5"/>
      <stop offset="26%" stop-color="#ecc267"/>
      <stop offset="58%" stop-color="#bc8332"/>
      <stop offset="84%" stop-color="#7a4c1d"/>
      <stop offset="100%" stop-color="#4a2b10"/>
    </radialGradient>
    <radialGradient id="brass-gear-rad" cx="50%" cy="50%" r="54%">
      <stop offset="0%" stop-color="#f6da8f"/>
      <stop offset="34%" stop-color="#d49e47"/>
      <stop offset="60%" stop-color="#9e6b27"/>
      <stop offset="78%" stop-color="#e5b861"/>
      <stop offset="92%" stop-color="#b47d30"/>
      <stop offset="100%" stop-color="#6f451a"/>
    </radialGradient>
    <radialGradient id="brass-gold-rad" cx="35%" cy="30%" r="74%">
      <stop offset="0%" stop-color="#fff6cf"/>
      <stop offset="22%" stop-color="#f4cf74"/>
      <stop offset="54%" stop-color="#cc9138"/>
      <stop offset="84%" stop-color="#80501b"/>
      <stop offset="100%" stop-color="#4b2c0d"/>
    </radialGradient>

    <!-- Burnished copper -->
    <linearGradient id="copper-lin" x1="0%" y1="0%" x2="100%" y2="100%">
      <stop offset="0%" stop-color="#f2b580"/>
      <stop offset="30%" stop-color="#cf7b46"/>
      <stop offset="62%" stop-color="#964924"/>
      <stop offset="88%" stop-color="#5d2a13"/>
      <stop offset="100%" stop-color="#3a190a"/>
    </linearGradient>
    <linearGradient id="copper-vert" x1="0%" y1="0%" x2="100%" y2="0%">
      <stop offset="0%" stop-color="#47200f"/>
      <stop offset="18%" stop-color="#b06033"/>
      <stop offset="36%" stop-color="#efa974"/>
      <stop offset="48%" stop-color="#f9cba0"/>
      <stop offset="64%" stop-color="#b66436"/>
      <stop offset="85%" stop-color="#683117"/>
      <stop offset="100%" stop-color="#38180a"/>
    </linearGradient>
    <linearGradient id="copper-horiz" x1="0%" y1="0%" x2="0%" y2="100%">
      <stop offset="0%" stop-color="#4c2210"/>
      <stop offset="16%" stop-color="#b86637"/>
      <stop offset="32%" stop-color="#f1b07b"/>
      <stop offset="44%" stop-color="#fad0a8"/>
      <stop offset="62%" stop-color="#ac5c30"/>
      <stop offset="86%" stop-color="#5f2c14"/>
      <stop offset="100%" stop-color="#331509"/>
    </linearGradient>
    <radialGradient id="copper-rad" cx="38%" cy="35%" r="72%">
      <stop offset="0%" stop-color="#facda3"/>
      <stop offset="30%" stop-color="#dc8851"/>
      <stop offset="64%" stop-color="#994b25"/>
      <stop offset="100%" stop-color="#4b2210"/>
    </radialGradient>
    <radialGradient id="copper-gear-rad" cx="50%" cy="50%" r="54%">
      <stop offset="0%" stop-color="#f2b882"/>
      <stop offset="36%" stop-color="#c97440"/>
      <stop offset="64%" stop-color="#8b4220"/>
      <stop offset="84%" stop-color="#d8864e"/>
      <stop offset="100%" stop-color="#5b2812"/>
    </radialGradient>

    <!-- Forged dark iron / steel -->
    <linearGradient id="iron-lin" x1="0%" y1="0%" x2="100%" y2="100%">
      <stop offset="0%" stop-color="#7c726b"/>
      <stop offset="32%" stop-color="#524943"/>
      <stop offset="68%" stop-color="#302a26"/>
      <stop offset="100%" stop-color="#191513"/>
    </linearGradient>
    <linearGradient id="iron-vert" x1="0%" y1="0%" x2="100%" y2="0%">
      <stop offset="0%" stop-color="#1b1715"/>
      <stop offset="22%" stop-color="#4e4640"/>
      <stop offset="40%" stop-color="#786e66"/>
      <stop offset="56%" stop-color="#47403b"/>
      <stop offset="84%" stop-color="#26211e"/>
      <stop offset="100%" stop-color="#141110"/>
    </linearGradient>
    <linearGradient id="iron-horiz" x1="0%" y1="0%" x2="0%" y2="100%">
      <stop offset="0%" stop-color="#211d1a"/>
      <stop offset="24%" stop-color="#6b625c"/>
      <stop offset="42%" stop-color="#857b73"/>
      <stop offset="62%" stop-color="#3d3631"/>
      <stop offset="100%" stop-color="#181412"/>
    </linearGradient>
    <radialGradient id="iron-gear-rad" cx="50%" cy="50%" r="54%">
      <stop offset="0%" stop-color="#7b7066"/>
      <stop offset="36%" stop-color="#4f4640"/>
      <stop offset="64%" stop-color="#2a2421"/>
      <stop offset="82%" stop-color="#615750"/>
      <stop offset="100%" stop-color="#241f1c"/>
    </radialGradient>

    <!-- Mahogany & oak wood -->
    <linearGradient id="mahog-lin" x1="0%" y1="0%" x2="100%" y2="100%">
      <stop offset="0%" stop-color="#9a603a"/>
      <stop offset="36%" stop-color="#714023"/>
      <stop offset="72%" stop-color="#4a2815"/>
      <stop offset="100%" stop-color="#2d170b"/>
    </linearGradient>
    <linearGradient id="mahog-vert" x1="0%" y1="0%" x2="100%" y2="0%">
      <stop offset="0%" stop-color="#331a0d"/>
      <stop offset="26%" stop-color="#7e4a2a"/>
      <stop offset="46%" stop-color="#9d633b"/>
      <stop offset="68%" stop-color="#5d341c"/>
      <stop offset="100%" stop-color="#2b160b"/>
    </linearGradient>
    <linearGradient id="oak-lin" x1="0%" y1="0%" x2="100%" y2="100%">
      <stop offset="0%" stop-color="#c9935b"/>
      <stop offset="40%" stop-color="#9d6838"/>
      <stop offset="76%" stop-color="#6d4320"/>
      <stop offset="100%" stop-color="#422611"/>
    </linearGradient>
    <linearGradient id="oak-top" x1="0%" y1="0%" x2="100%" y2="100%">
      <stop offset="0%" stop-color="#d5a16a"/>
      <stop offset="55%" stop-color="#ab7440"/>
      <stop offset="100%" stop-color="#7b4d26"/>
    </linearGradient>

    <!-- Parchment, dial ivory, porcelain, blueprint -->
    <radialGradient id="dial-face" cx="44%" cy="38%" r="64%">
      <stop offset="0%" stop-color="#fff9e8"/>
      <stop offset="58%" stop-color="#f0dfba"/>
      <stop offset="86%" stop-color="#cfb280"/>
      <stop offset="100%" stop-color="#a28050"/>
    </radialGradient>
    <linearGradient id="parchment-lin" x1="0%" y1="0%" x2="100%" y2="100%">
      <stop offset="0%" stop-color="#fbf0d1"/>
      <stop offset="58%" stop-color="#e5cb99"/>
      <stop offset="100%" stop-color="#b89660"/>
    </linearGradient>
    <linearGradient id="porcelain-grad" x1="0%" y1="0%" x2="100%" y2="100%">
      <stop offset="0%" stop-color="#fffaf0"/>
      <stop offset="52%" stop-color="#ece0ca"/>
      <stop offset="100%" stop-color="#b8a184"/>
    </linearGradient>
    <linearGradient id="blueprint-grad" x1="0%" y1="0%" x2="100%" y2="100%">
      <stop offset="0%" stop-color="#4e9bc2"/>
      <stop offset="48%" stop-color="#2c698c"/>
      <stop offset="100%" stop-color="#19415c"/>
    </linearGradient>
    <radialGradient id="globe-teal" cx="38%" cy="34%" r="68%">
      <stop offset="0%" stop-color="#6fa5a4"/>
      <stop offset="44%" stop-color="#3c6d71"/>
      <stop offset="82%" stop-color="#213f44"/>
      <stop offset="100%" stop-color="#14272b"/>
    </radialGradient>

    <!-- Red painted valve / ruby -->
    <radialGradient id="valve-red" cx="36%" cy="32%" r="70%">
      <stop offset="0%" stop-color="#eb6d50"/>
      <stop offset="45%" stop-color="#b23523"/>
      <stop offset="100%" stop-color="#5e170e"/>
    </radialGradient>

    <!-- Translucent glass -->
    <linearGradient id="glass-vert" x1="0%" y1="0%" x2="100%" y2="0%">
      <stop offset="0%" stop-color="#2a1f16" stop-opacity="0.34"/>
      <stop offset="18%" stop-color="#fff4d8" stop-opacity="0.34"/>
      <stop offset="30%" stop-color="#fffbf0" stop-opacity="0.10"/>
      <stop offset="68%" stop-color="#d8e8e6" stop-opacity="0.14"/>
      <stop offset="88%" stop-color="#fff0cb" stop-opacity="0.28"/>
      <stop offset="100%" stop-color="#1e1510" stop-opacity="0.38"/>
    </linearGradient>
    <linearGradient id="glass-horiz" x1="0%" y1="0%" x2="0%" y2="100%">
      <stop offset="0%" stop-color="#1b120d" stop-opacity="0.50"/>
      <stop offset="22%" stop-color="#fff5db" stop-opacity="0.36"/>
      <stop offset="45%" stop-color="#e5caa0" stop-opacity="0.10"/>
      <stop offset="82%" stop-color="#2e1e12" stop-opacity="0.25"/>
      <stop offset="100%" stop-color="#150d09" stop-opacity="0.52"/>
    </linearGradient>

    <!-- Warm glowing lights & liquids -->
    <radialGradient id="fire-core" cx="50%" cy="62%" r="58%">
      <stop offset="0%" stop-color="#fffbe0"/>
      <stop offset="28%" stop-color="#ffd15e"/>
      <stop offset="56%" stop-color="#eb781e"/>
      <stop offset="84%" stop-color="#9e2a0c"/>
      <stop offset="100%" stop-color="#451208"/>
    </radialGradient>
    <radialGradient id="glow-amber" cx="50%" cy="50%" r="50%">
      <stop offset="0%" stop-color="#fff4c4" stop-opacity="0.95"/>
      <stop offset="32%" stop-color="#ffc34d" stop-opacity="0.62"/>
      <stop offset="68%" stop-color="#e07419" stop-opacity="0.24"/>
      <stop offset="100%" stop-color="#c44e0c" stop-opacity="0"/>
    </radialGradient>
    <radialGradient id="glow-amber-soft" cx="50%" cy="50%" r="50%">
      <stop offset="0%" stop-color="#ffeaa8" stop-opacity="0.55"/>
      <stop offset="48%" stop-color="#e89a38" stop-opacity="0.24"/>
      <stop offset="100%" stop-color="#b85c14" stop-opacity="0"/>
    </radialGradient>
    <radialGradient id="liquid-amber" cx="40%" cy="35%" r="68%">
      <stop offset="0%" stop-color="#fff0a6"/>
      <stop offset="38%" stop-color="#f2a230"/>
      <stop offset="78%" stop-color="#b35614"/>
      <stop offset="100%" stop-color="#692a0a"/>
    </radialGradient>
    <radialGradient id="liquid-emerald" cx="40%" cy="35%" r="68%">
      <stop offset="0%" stop-color="#d2ffcf"/>
      <stop offset="36%" stop-color="#58cf7a"/>
      <stop offset="78%" stop-color="#207d4b"/>
      <stop offset="100%" stop-color="#104229"/>
    </radialGradient>
    <radialGradient id="liquid-violet" cx="40%" cy="35%" r="68%">
      <stop offset="0%" stop-color="#f4d4ff"/>
      <stop offset="36%" stop-color="#bc68e6"/>
      <stop offset="78%" stop-color="#6f2f96"/>
      <stop offset="100%" stop-color="#3c1657"/>
    </radialGradient>
    <radialGradient id="glow-emerald" cx="50%" cy="50%" r="50%">
      <stop offset="0%" stop-color="#d9ffdc" stop-opacity="0.90"/>
      <stop offset="42%" stop-color="#48c973" stop-opacity="0.40"/>
      <stop offset="100%" stop-color="#1c7840" stop-opacity="0"/>
    </radialGradient>
    <radialGradient id="glow-violet" cx="50%" cy="50%" r="50%">
      <stop offset="0%" stop-color="#f7dcff" stop-opacity="0.88"/>
      <stop offset="42%" stop-color="#b862e3" stop-opacity="0.38"/>
      <stop offset="100%" stop-color="#5d2480" stop-opacity="0"/>
    </radialGradient>
    <radialGradient id="glow-ruby" cx="50%" cy="50%" r="50%">
      <stop offset="0%" stop-color="#ffd9cc" stop-opacity="0.95"/>
      <stop offset="42%" stop-color="#e34d36" stop-opacity="0.50"/>
      <stop offset="100%" stop-color="#7d160e" stop-opacity="0"/>
    </radialGradient>
    <radialGradient id="shadow-ground" cx="50%" cy="50%" r="50%">
      <stop offset="0%" stop-color="#120905" stop-opacity="0.52"/>
      <stop offset="65%" stop-color="#120905" stop-opacity="0.22"/>
      <stop offset="100%" stop-color="#120905" stop-opacity="0"/>
    </radialGradient>
    <radialGradient id="steam-grad" cx="42%" cy="34%" r="64%">
      <stop offset="0%" stop-color="#fffaf0" stop-opacity="0.96"/>
      <stop offset="46%" stop-color="#eedec1" stop-opacity="0.86"/>
      <stop offset="78%" stop-color="#ccb089" stop-opacity="0.58"/>
      <stop offset="100%" stop-color="#9e7f5d" stop-opacity="0"/>
    </radialGradient>
    <radialGradient id="steam-shade" cx="55%" cy="62%" r="58%">
      <stop offset="0%" stop-color="#c4a67f" stop-opacity="0.62"/>
      <stop offset="60%" stop-color="#a88862" stop-opacity="0.30"/>
      <stop offset="100%" stop-color="#8f704e" stop-opacity="0"/>
    </radialGradient>
    """


# ---------------------------------------------------------------------------
# Reusable hand-inked drawing primitives
# ---------------------------------------------------------------------------
def _iso(x: float, y: float, z: float, ox: float, oy: float) -> tuple[float, float]:
    """Project 3D workshop coords into 2:1 isometric SVG pixels."""
    return (ox + (x - y), oy + (x + y) * 0.5 - z)


def _pts(points: list[tuple[float, float]]) -> str:
    return " ".join(f"{_f(x)},{_f(y)}" for x, y in points)


def _ground_shadow(cx: float, cy: float, rx: float, ry: float, opacity: float = 0.72) -> str:
    return (
        f'<ellipse cx="{_f(cx)}" cy="{_f(cy)}" rx="{_f(rx)}" ry="{_f(ry)}" '
        f'fill="url(#shadow-ground)" opacity="{_f(opacity)}"/>'
    )


def _rivet(x: float, y: float, r: float = 2.6, mat: str = "brass") -> str:
    fill_map = {"brass": "url(#brass-rad)", "copper": "url(#copper-rad)", "iron": "#5b534d"}
    fill = fill_map.get(mat, "url(#brass-rad)")
    spec_r = max(0.7, r * 0.34)
    return (
        f'<g>'
        f'<circle cx="{_f(x + r * 0.25)}" cy="{_f(y + r * 0.32)}" r="{_f(r * 1.05)}" '
        f'fill="#120905" opacity="0.45"/>'
        f'<circle cx="{_f(x)}" cy="{_f(y)}" r="{_f(r)}" fill="{fill}" '
        f'stroke="{INK_DARK}" stroke-width="{_f(max(0.8, r * 0.34))}"/>'
        f'<circle cx="{_f(x - r * 0.32)}" cy="{_f(y - r * 0.32)}" r="{_f(spec_r)}" '
        f'fill="{SPEC_IVORY}" opacity="0.82"/>'
        f'</g>'
    )


def _rivet_ring(
    cx: float, cy: float, radius: float, count: int, r: float = 2.4, mat: str = "brass", phase: float = 0.0
) -> str:
    out = []
    for i in range(count):
        ang = phase + (2.0 * math.pi * i) / count
        out.append(_rivet(cx + math.cos(ang) * radius, cy + math.sin(ang) * radius, r=r, mat=mat))
    return "\n".join(out)


def _bolt_hex(cx: float, cy: float, radius: float, mat: str = "brass", angle: float = 0.0) -> str:
    pts = [
        (cx + math.cos(angle + i * math.pi / 3) * radius, cy + math.sin(angle + i * math.pi / 3) * radius)
        for i in range(6)
    ]
    fill = {"brass": "url(#brass-rad)", "copper": "url(#copper-rad)", "iron": "url(#iron-lin)"}.get(
        mat, "url(#brass-rad)"
    )
    return (
        f'<g>'
        f'<polygon points="{_pts([(x + 0.8, y + 1.0) for x, y in pts])}" fill="#120905" opacity="0.42"/>'
        f'<polygon points="{_pts(pts)}" fill="{fill}" stroke="{INK_DARK}" stroke-width="1.3"/>'
        f'<circle cx="{_f(cx)}" cy="{_f(cy)}" r="{_f(radius * 0.44)}" fill="none" '
        f'stroke="{INK_SOFT}" stroke-width="0.9" opacity="0.7"/>'
        f'<circle cx="{_f(cx - radius * 0.25)}" cy="{_f(cy - radius * 0.25)}" r="{_f(radius * 0.22)}" '
        f'fill="{SPEC_IVORY}" opacity="0.72"/>'
        f'</g>'
    )


def _hatch_lines(
    x0: float,
    y0: float,
    x1: float,
    y1: float,
    step: float = 6.0,
    slope: float = -0.75,
    opacity: float = 0.24,
    stroke_w: float = 0.9,
) -> str:
    """Return parallel diagonal hatching lines inside a bounding box."""
    lines = []
    span_y = y1 - y0
    start_x = x0 - abs(span_y * slope) - step
    x = start_x
    while x <= x1 + abs(span_y * slope) + step:
        px1 = x
        py1 = y0
        px2 = x + span_y * slope
        py2 = y1
        lines.append(
            f'<line x1="{_f(px1)}" y1="{_f(py1)}" x2="{_f(px2)}" y2="{_f(py2)}" '
            f'stroke="{INK_HATCH}" stroke-width="{_f(stroke_w)}" opacity="{_f(opacity)}"/>'
        )
        x += step
    return "\n".join(lines)


def _analog_dial(
    cx: float,
    cy: float,
    outer_r: float,
    inner_r: float,
    *,
    draw_hands: bool = True,
    hand_angle_deg: float = -42.0,
    red_zone: bool = True,
    green_zone: bool = False,
    rivets: int = 8,
    rivet_r: float = 2.0,
    crown: bool = False,
    empty_socket: bool = False,
    stroke_w: float = 2.2,
) -> str:
    """Draw an ornate brass-bezeled analog gauge dial."""
    parts = []
    if crown == "ring":
        # Top hanging lug / ring (for wall clock)
        parts.append(
            f'<rect x="{_f(cx - outer_r * 0.14)}" y="{_f(cy - outer_r - 8)}" '
            f'width="{_f(outer_r * 0.28)}" height="10" rx="2.5" '
            f'fill="url(#brass-vert)" stroke="{INK_DARK}" stroke-width="1.8"/>'
        )
        parts.append(
            f'<circle cx="{_f(cx)}" cy="{_f(cy - outer_r - 10)}" r="{_f(max(4.5, outer_r * 0.13))}" '
            f'fill="none" stroke="url(#brass-rad)" stroke-width="3.2"/>'
        )
        parts.append(
            f'<circle cx="{_f(cx)}" cy="{_f(cy - outer_r - 10)}" r="{_f(max(4.5, outer_r * 0.13))}" '
            f'fill="none" stroke="{INK_DARK}" stroke-width="1.4"/>'
        )
    elif crown:
        # Compact industrial bolted pressure-gauge crown boss (fits cleanly inside HUD frame)
        parts.append(
            f'<rect x="{_f(cx - 9)}" y="{_f(cy - outer_r - 7)}" width="18" height="9" rx="2.5" '
            f'fill="url(#brass-vert)" stroke="{INK_DARK}" stroke-width="1.9"/>'
        )
        parts.append(
            f'<rect x="{_f(cx - 5.5)}" y="{_f(cy - outer_r - 11.5)}" width="11" height="5.5" rx="1.8" '
            f'fill="url(#copper-vert)" stroke="{INK_DARK}" stroke-width="1.6"/>'
        )
        parts.append(
            f'<line x1="{_f(cx - 2)}" y1="{_f(cy - outer_r - 10)}" x2="{_f(cx - 2)}" y2="{_f(cy - outer_r - 7)}" '
            f'stroke="{SPEC_IVORY}" stroke-width="1.1" opacity="0.72"/>'
        )

    # Outer bezel shadow + flange
    parts.append(
        f'<circle cx="{_f(cx + 1.5)}" cy="{_f(cy + 2.2)}" r="{_f(outer_r + 1)}" '
        f'fill="#120905" opacity="0.45"/>'
    )
    parts.append(
        f'<circle cx="{_f(cx)}" cy="{_f(cy)}" r="{_f(outer_r)}" '
        f'fill="url(#brass-rad)" stroke="{INK_DARK}" stroke-width="{_f(stroke_w)}"/>'
    )
    # Recessed stepped bezel groove
    mid_r = outer_r * 0.87
    parts.append(
        f'<circle cx="{_f(cx)}" cy="{_f(cy)}" r="{_f(mid_r)}" '
        f'fill="none" stroke="{INK_DARK}" stroke-width="1.2" opacity="0.65"/>'
    )
    parts.append(
        f'<circle cx="{_f(cx)}" cy="{_f(cy)}" r="{_f(inner_r + 2.6)}" '
        f'fill="url(#iron-lin)" stroke="{INK_DARK}" stroke-width="1.5"/>'
    )
    # Ivory face
    parts.append(
        f'<circle cx="{_f(cx)}" cy="{_f(cy)}" r="{_f(inner_r)}" '
        f'fill="url(#dial-face)" stroke="{INK_DARK}" stroke-width="1.4"/>'
    )
    # Concave inner rim shadow along top-left
    parts.append(
        f'<path d="M {_f(cx - inner_r * 0.86)} {_f(cy + inner_r * 0.35)} '
        f'A {_f(inner_r)} {_f(inner_r)} 0 0 1 {_f(cx + inner_r * 0.65)} {_f(cy - inner_r * 0.72)}" '
        f'fill="none" stroke="#422a16" stroke-width="{_f(max(1.8, inner_r * 0.08))}" opacity="0.28"/>'
    )

    if rivets > 0:
        rr = (outer_r + inner_r + 3.0) * 0.505
        parts.append(_rivet_ring(cx, cy, rr, rivets, r=rivet_r, mat="brass", phase=-math.pi / 2))

    # Colored warning/safe arcs
    arc_r = inner_r * 0.80
    if green_zone:
        parts.append(_arc_stroke(cx, cy, arc_r, 145, 225, "#3f9959", max(2.0, inner_r * 0.09), 0.72))
    if red_zone:
        parts.append(_arc_stroke(cx, cy, arc_r, -30, 38, "#c23b26", max(2.2, inner_r * 0.10), 0.78))

    # Graduated scale ticks (-225 deg to +45 deg clockwise -> classic pressure dial)
    tick_start = -225.0
    tick_end = 45.0
    n_ticks = 16 if inner_r >= 24 else 10
    for i in range(n_ticks + 1):
        frac = i / n_ticks
        ang = math.radians(tick_start + frac * (tick_end - tick_start))
        major = (i % 4 == 0) if n_ticks == 16 else (i % 2 == 0)
        r_out = inner_r * 0.88
        r_in = inner_r * (0.69 if major else 0.77)
        sw = (1.7 if major else 1.0) if inner_r >= 24 else (1.3 if major else 0.8)
        col = "#9e2919" if (red_zone and frac >= 0.75) else INK_DARK
        parts.append(
            f'<line x1="{_f(cx + math.cos(ang) * r_in)}" y1="{_f(cy + math.sin(ang) * r_in)}" '
            f'x2="{_f(cx + math.cos(ang) * r_out)}" y2="{_f(cy + math.sin(ang) * r_out)}" '
            f'stroke="{col}" stroke-width="{_f(sw)}"/>'
        )

    # Fine decorative inner hairline ring
    parts.append(
        f'<circle cx="{_f(cx)}" cy="{_f(cy)}" r="{_f(inner_r * 0.56)}" '
        f'fill="none" stroke="{INK_SOFT}" stroke-width="0.8" opacity="0.45"/>'
    )

    if draw_hands and not empty_socket:
        ang = math.radians(hand_angle_deg)
        tip_x = cx + math.cos(ang) * inner_r * 0.74
        tip_y = cy + math.sin(ang) * inner_r * 0.74
        tail_x = cx - math.cos(ang) * inner_r * 0.24
        tail_y = cy - math.sin(ang) * inner_r * 0.24
        perp_x = -math.sin(ang) * max(1.6, inner_r * 0.08)
        perp_y = math.cos(ang) * max(1.6, inner_r * 0.08)
        parts.append(
            f'<polygon points="{_pts([(tip_x, tip_y), (cx + perp_x, cy + perp_y), (tail_x, tail_y), (cx - perp_x, cy - perp_y)])}" '
            f'fill="{INK_DARK}" stroke="{INK_DARK}" stroke-width="0.8"/>'
        )
        parts.append(
            f'<circle cx="{_f(cx)}" cy="{_f(cy)}" r="{_f(max(2.6, inner_r * 0.13))}" '
            f'fill="url(#brass-rad)" stroke="{INK_DARK}" stroke-width="1.2"/>'
        )
    elif empty_socket:
        # Subtle pin boss waiting for animated needle overlay in openspace_scene.py
        parts.append(
            f'<circle cx="{_f(cx)}" cy="{_f(cy)}" r="{_f(max(2.6, inner_r * 0.09))}" '
            f'fill="#8c6334" stroke="{INK_DARK}" stroke-width="1.0" opacity="0.42"/>'
        )

    # Glass dome reflection arc (upper-left)
    gx0 = cx - inner_r * 0.62
    gy0 = cy - inner_r * 0.22
    gx1 = cx - inner_r * 0.12
    gy1 = cy - inner_r * 0.66
    parts.append(
        f'<path d="M {_f(gx0)} {_f(gy0)} Q {_f(cx - inner_r * 0.56)} {_f(cy - inner_r * 0.66)} '
        f'{_f(gx1)} {_f(gy1)}" fill="none" stroke="#ffffff" '
        f'stroke-width="{_f(max(1.8, inner_r * 0.11))}" opacity="0.52"/>'
    )
    parts.append(
        f'<circle cx="{_f(cx + inner_r * 0.36)}" cy="{_f(cy + inner_r * 0.42)}" '
        f'r="{_f(max(1.2, inner_r * 0.07))}" fill="#fff6de" opacity="0.38"/>'
    )
    return "\n".join(parts)


def _arc_stroke(
    cx: float, cy: float, r: float, start_deg: float, end_deg: float, color: str, width: float, opacity: float = 1.0
) -> str:
    a0 = math.radians(start_deg)
    a1 = math.radians(end_deg)
    x0, y0 = cx + math.cos(a0) * r, cy + math.sin(a0) * r
    x1, y1 = cx + math.cos(a1) * r, cy + math.sin(a1) * r
    large = 1 if abs(end_deg - start_deg) > 180 else 0
    sweep = 1 if end_deg > start_deg else 0
    return (
        f'<path d="M {_f(x0)} {_f(y0)} A {_f(r)} {_f(r)} 0 {large} {sweep} {_f(x1)} {_f(y1)}" '
        f'fill="none" stroke="{color}" stroke-width="{_f(width)}" opacity="{_f(opacity)}"/>'
    )


def _gear_outline_path(
    cx: float, cy: float, teeth: int, r_outer: float, r_root: float, tooth_frac: float = 0.25, tip_frac: float = 0.15
) -> str:
    """Build a closed SVG path for beveled Victorian gear teeth."""
    step = (2.0 * math.pi) / teeth
    cmds: list[str] = []
    for i in range(teeth):
        a = i * step - math.pi / 2
        a_r0 = a - step * (0.5 - tooth_frac)
        a_r1 = a - step * tooth_frac
        a_t0 = a - step * tip_frac
        a_t1 = a + step * tip_frac
        a_r2 = a + step * tooth_frac

        p_r0 = (cx + math.cos(a_r0) * r_root, cy + math.sin(a_r0) * r_root)
        p_r1 = (cx + math.cos(a_r1) * r_root, cy + math.sin(a_r1) * r_root)
        p_t0 = (cx + math.cos(a_t0) * r_outer, cy + math.sin(a_t0) * r_outer)
        p_t1 = (cx + math.cos(a_t1) * r_outer, cy + math.sin(a_t1) * r_outer)
        p_r2 = (cx + math.cos(a_r2) * r_root, cy + math.sin(a_r2) * r_root)

        if i == 0:
            cmds.append(f"M {_f(p_r0[0])} {_f(p_r0[1])}")
        else:
            cmds.append(f"A {_f(r_root)} {_f(r_root)} 0 0 1 {_f(p_r0[0])} {_f(p_r0[1])}")
        cmds.append(f"L {_f(p_r1[0])} {_f(p_r1[1])}")
        cmds.append(f"L {_f(p_t0[0])} {_f(p_t0[1])}")
        cmds.append(f"A {_f(r_outer)} {_f(r_outer)} 0 0 1 {_f(p_t1[0])} {_f(p_t1[1])}")
        cmds.append(f"L {_f(p_r2[0])} {_f(p_r2[1])}")
    cmds.append("Z")
    return " ".join(cmds)


def _sector_cutout_path(
    cx: float, cy: float, r_in: float, r_out: float, a_start: float, a_end: float, pad_angle: float = 0.08
) -> str:
    """Create a rounded trapezoidal Victorian spoke cutout path."""
    a0 = a_start + pad_angle
    a1 = a_end - pad_angle
    ai0 = a_start + pad_angle * 1.45
    ai1 = a_end - pad_angle * 1.45
    # Slight fillet offset inward from arcs
    ro = r_out - 3.5
    ri = r_in + 3.5
    p_o0 = (cx + math.cos(a0) * ro, cy + math.sin(a0) * ro)
    p_o1 = (cx + math.cos(a1) * ro, cy + math.sin(a1) * ro)
    p_i1 = (cx + math.cos(ai1) * ri, cy + math.sin(ai1) * ri)
    p_i0 = (cx + math.cos(ai0) * ri, cy + math.sin(ai0) * ri)
    return (
        f"M {_f(p_o0[0])} {_f(p_o0[1])} "
        f"A {_f(ro)} {_f(ro)} 0 0 1 {_f(p_o1[0])} {_f(p_o1[1])} "
        f"Q {_f(cx + math.cos(a1 + 0.03) * (ro + 2.5))} {_f(cy + math.sin(a1 + 0.03) * (ro + 2.5))} "
        f"{_f(cx + math.cos(a1 + 0.04) * (ro - 7))} {_f(cy + math.sin(a1 + 0.04) * (ro - 7))} "
        f"L {_f(p_i1[0])} {_f(p_i1[1])} "
        f"A {_f(ri)} {_f(ri)} 0 0 0 {_f(p_i0[0])} {_f(p_i0[1])} "
        f"L {_f(cx + math.cos(a0 - 0.04) * (ro - 7))} {_f(cy + math.sin(a0 - 0.04) * (ro - 7))} "
        f"Q {_f(cx + math.cos(a0 - 0.03) * (ro + 2.5))} {_f(cy + math.sin(a0 - 0.03) * (ro + 2.5))} "
        f"{_f(p_o0[0])} {_f(p_o0[1])} Z"
    )


def _gear_sheen_wedges(cx: float, cy: float, r_in: float, r_out: float) -> str:
    """Subtle conical brushed-metal sheen wedges that look natural while rotating."""
    parts = []
    for base_deg, opacity, color in [
        (-135, 0.24, SPEC_IVORY),
        (45, 0.20, SPEC_IVORY),
        (-45, 0.16, "#2c190a"),
        (135, 0.16, "#2c190a"),
    ]:
        a0 = math.radians(base_deg - 24)
        a1 = math.radians(base_deg + 24)
        d = (
            f"M {_f(cx + math.cos(a0) * r_in)} {_f(cy + math.sin(a0) * r_in)} "
            f"L {_f(cx + math.cos(a0) * r_out)} {_f(cy + math.sin(a0) * r_out)} "
            f"A {_f(r_out)} {_f(r_out)} 0 0 1 {_f(cx + math.cos(a1) * r_out)} {_f(cy + math.sin(a1) * r_out)} "
            f"L {_f(cx + math.cos(a1) * r_in)} {_f(cy + math.sin(a1) * r_in)} "
            f"A {_f(r_in)} {_f(r_in)} 0 0 0 {_f(cx + math.cos(a0) * r_in)} {_f(cy + math.sin(a0) * r_in)} Z"
        )
        parts.append(f'<path d="{d}" fill="{color}" opacity="{_f(opacity)}"/>')
    return "\n".join(parts)


# ---------------------------------------------------------------------------
# Category 1: Centered gears (exact pivot at W/2, H/2)
# ---------------------------------------------------------------------------
def _build_spoked_gear(
    w: int,
    h: int,
    *,
    teeth: int,
    spokes: int,
    r_outer: float,
    r_root: float,
    r_rim_in: float,
    r_hub_out: float,
    r_bore: float,
    material: str,
    hub_mat: str = "brass",
    keyway: bool = True,
    rib_detail: bool = True,
    stroke_w: float = 2.6,
) -> str:
    cx, cy = w / 2, h / 2
    grad = {
        "brass": "url(#brass-gear-rad)",
        "copper": "url(#copper-gear-rad)",
        "iron": "url(#iron-gear-rad)",
    }[material]
    tooth_tip_col = {"brass": "#fae29f", "copper": "#f5c290", "iron": "#918579"}[material]
    recess_col = {"brass": "#6e431a", "copper": "#522512", "iron": "#221d1a"}[material]
    outer_path = _gear_outline_path(cx, cy, teeth, r_outer, r_root, tooth_frac=0.26, tip_frac=0.145)
    cutouts = []
    spoke_step = (2.0 * math.pi) / spokes
    for i in range(spokes):
        a0 = i * spoke_step - math.pi / 2 + 0.14
        a1 = (i + 1) * spoke_step - math.pi / 2 - 0.14
        cutouts.append(_sector_cutout_path(cx, cy, r_hub_out + 6, r_rim_in - 3, a0, a1, pad_angle=0.055))

    combined = outer_path + " " + " ".join(cutouts)
    clip_id = f"clip-gear-{material}-{teeth}-{w}"
    defs = _shared_defs() + f'<clipPath id="{clip_id}"><path d="{combined}" clip-rule="evenodd"/></clipPath>'

    # Tooth bevel facets
    tooth_bevels = []
    step = (2.0 * math.pi) / teeth
    for i in range(teeth):
        a = i * step - math.pi / 2
        a_l = a - step * 0.15
        a_r = a + step * 0.15
        p0 = (cx + math.cos(a_l) * (r_root + 2.5), cy + math.sin(a_l) * (r_root + 2.5))
        p1 = (cx + math.cos(a_l + 0.025) * (r_outer - 2.2), cy + math.sin(a_l + 0.025) * (r_outer - 2.2))
        p2 = (cx + math.cos(a_r - 0.025) * (r_outer - 2.2), cy + math.sin(a_r - 0.025) * (r_outer - 2.2))
        p3 = (cx + math.cos(a_r) * (r_root + 2.5), cy + math.sin(a_r) * (r_root + 2.5))
        # Lit crown ridge line
        tooth_bevels.append(
            f'<line x1="{_f(p1[0])}" y1="{_f(p1[1])}" x2="{_f(p2[0])}" y2="{_f(p2[1])}" '
            f'stroke="{tooth_tip_col}" stroke-width="2.1" opacity="0.72"/>'
        )
        # Side chamfer highlight
        tooth_bevels.append(
            f'<line x1="{_f(p0[0])}" y1="{_f(p0[1])}" x2="{_f(p1[0])}" y2="{_f(p1[1])}" '
            f'stroke="{SPEC_IVORY}" stroke-width="1.2" opacity="0.34"/>'
        )
        # Opposite dark flank shadow
        tooth_bevels.append(
            f'<line x1="{_f(p2[0])}" y1="{_f(p2[1])}" x2="{_f(p3[0])}" y2="{_f(p3[1])}" '
            f'stroke="{INK_DARK}" stroke-width="1.6" opacity="0.45"/>'
        )

    # Raised spine ribs along each spoke
    spoke_ribs = []
    if rib_detail:
        for i in range(spokes):
            ang = i * spoke_step - math.pi / 2
            sx0, sy0 = cx + math.cos(ang) * (r_hub_out + 4), cy + math.sin(ang) * (r_hub_out + 4)
            sx1, sy1 = cx + math.cos(ang) * (r_rim_in - 2), cy + math.sin(ang) * (r_rim_in - 2)
            px, py = -math.sin(ang) * 2.2, math.cos(ang) * 2.2
            spoke_ribs.append(
                f'<line x1="{_f(sx0)}" y1="{_f(sy0)}" x2="{_f(sx1)}" y2="{_f(sy1)}" '
                f'stroke="{recess_col}" stroke-width="5.6" opacity="0.52"/>'
            )
            spoke_ribs.append(
                f'<line x1="{_f(sx0 + px * 0.4)}" y1="{_f(sy0 + py * 0.4)}" '
                f'x2="{_f(sx1 + px * 0.4)}" y2="{_f(sy1 + py * 0.4)}" '
                f'stroke="{tooth_tip_col}" stroke-width="1.7" opacity="0.72"/>'
            )
            spoke_ribs.append(
                f'<circle cx="{_f(cx + math.cos(ang) * ((r_hub_out + r_rim_in) * 0.5))}" '
                f'cy="{_f(cy + math.sin(ang) * ((r_hub_out + r_rim_in) * 0.5))}" '
                f'r="{_f(max(1.8, r_outer * 0.022))}" fill="{recess_col}" opacity="0.35"/>'
            )

    # Concentric lathe grooves & recessed channel
    r_mid_rim = (r_root + r_rim_in) * 0.5
    rim_ring_w = max(5.0, (r_root - r_rim_in) * 0.42)
    inner_rivets = _rivet_ring(
        cx,
        cy,
        r_mid_rim,
        teeth,
        r=max(2.0, r_outer * 0.025),
        mat="brass" if material != "iron" else "iron",
        phase=-math.pi / 2,
    )
    hub_rivets = _rivet_ring(
        cx, cy, r_hub_out * 0.78, spokes, r=max(1.8, r_outer * 0.022), mat=hub_mat, phase=-math.pi / 2
    )

    cutout_outlines = "\n".join(
        f'<path d="{c}" fill="none" stroke="{INK_DARK}" stroke-width="{_f(max(1.7, stroke_w * 0.78))}"/>'
        for c in cutouts
    )

    # Keyway bore notch
    if keyway:
        kw_w = max(3.6, r_bore * 0.58)
        kw_h = max(3.4, r_bore * 0.50)
        bore_el = (
            f'<circle cx="{_f(cx)}" cy="{_f(cy)}" r="{_f(r_bore + 2.8)}" fill="{recess_col}" '
            f'stroke="{INK_DARK}" stroke-width="1.3"/>'
            f'<circle cx="{_f(cx)}" cy="{_f(cy)}" r="{_f(r_bore)}" fill="#160f0b" '
            f'stroke="{INK_DARK}" stroke-width="1.6"/>'
            f'<rect x="{_f(cx - kw_w / 2)}" y="{_f(cy - r_bore - kw_h * 0.65)}" '
            f'width="{_f(kw_w)}" height="{_f(kw_h)}" fill="#160f0b" '
            f'stroke="{INK_DARK}" stroke-width="1.2"/>'
        )
    else:
        bore_el = (
            f'<circle cx="{_f(cx)}" cy="{_f(cy)}" r="{_f(r_bore)}" fill="#160f0b" '
            f'stroke="{INK_DARK}" stroke-width="1.8"/>'
        )

    hub_fill = "url(#brass-rad)" if hub_mat == "brass" else "url(#copper-rad)"
    hub_hex = _bolt_hex(cx, cy, r_hub_out * 0.62, mat=hub_mat, angle=math.pi / 6)

    body = f"""
    <!-- Soft depth ring behind outer rim -->
    <path d="{combined}" fill-rule="evenodd" fill="#120905" opacity="0.28" transform="translate(0, 2.5)"/>
    <!-- Base metal fill -->
    <path d="{combined}" fill-rule="evenodd" fill="{grad}" stroke="none"/>
    <!-- Clipped surface sheen, recessed rim & lathe turns -->
    <g clip-path="url(#{clip_id})">
      {_gear_sheen_wedges(cx, cy, r_hub_out, r_outer)}
      <circle cx="{_f(cx)}" cy="{_f(cy)}" r="{_f(r_mid_rim)}" fill="none"
              stroke="{recess_col}" stroke-width="{_f(rim_ring_w)}" opacity="0.46"/>
      <circle cx="{_f(cx)}" cy="{_f(cy)}" r="{_f(r_root - 1.5)}" fill="none"
              stroke="{INK_DARK}" stroke-width="1.5" opacity="0.52"/>
      <circle cx="{_f(cx)}" cy="{_f(cy)}" r="{_f(r_rim_in + 2.5)}" fill="none"
              stroke="{tooth_tip_col}" stroke-width="1.4" opacity="0.58"/>
      <circle cx="{_f(cx)}" cy="{_f(cy)}" r="{_f(r_mid_rim + rim_ring_w * 0.48)}" fill="none"
              stroke="{INK_DARK}" stroke-width="1.1" opacity="0.48"/>
      <circle cx="{_f(cx)}" cy="{_f(cy)}" r="{_f(r_mid_rim - rim_ring_w * 0.48)}" fill="none"
              stroke="{tooth_tip_col}" stroke-width="1.0" opacity="0.42"/>
      {''.join(tooth_bevels)}
      {''.join(spoke_ribs)}
    </g>
    <!-- Crisp sepia ink contours -->
    <path d="{outer_path}" fill="none" stroke="{INK_DARK}" stroke-width="{_f(stroke_w)}"/>
    {cutout_outlines}
    <!-- Riveted flange rings -->
    {inner_rivets}
    <!-- Raised central hub collar -->
    <circle cx="{_f(cx)}" cy="{_f(cy)}" r="{_f(r_hub_out + 1.5)}" fill="#120905" opacity="0.34"/>
    <circle cx="{_f(cx)}" cy="{_f(cy)}" r="{_f(r_hub_out)}" fill="{hub_fill}"
            stroke="{INK_DARK}" stroke-width="{_f(max(1.8, stroke_w * 0.85))}"/>
    <circle cx="{_f(cx)}" cy="{_f(cy)}" r="{_f(r_hub_out - 3.6)}" fill="none"
            stroke="{tooth_tip_col}" stroke-width="1.1" opacity="0.55"/>
    {hub_rivets}
    {hub_hex}
    {bore_el}
    """
    return _svg_doc(w, h, defs, body)


def build_gear_brass_lg(w: int, h: int) -> str:
    return _build_spoked_gear(
        w,
        h,
        teeth=12,
        spokes=6,
        r_outer=116,
        r_root=91,
        r_rim_in=72,
        r_hub_out=32,
        r_bore=10.5,
        material="brass",
        hub_mat="brass",
        stroke_w=2.8,
    )


def build_gear_brass_md(w: int, h: int) -> str:
    return _build_spoked_gear(
        w,
        h,
        teeth=10,
        spokes=5,
        r_outer=86,
        r_root=66,
        r_rim_in=49,
        r_hub_out=24,
        r_bore=8.0,
        material="brass",
        hub_mat="brass",
        stroke_w=2.4,
    )


def build_gear_iron_dark(w: int, h: int) -> str:
    return _build_spoked_gear(
        w,
        h,
        teeth=12,
        spokes=6,
        r_outer=86,
        r_root=65,
        r_rim_in=49,
        r_hub_out=24,
        r_bore=8.5,
        material="iron",
        hub_mat="brass",
        stroke_w=2.5,
    )


def build_gear_copper_sm(w: int, h: int) -> str:
    """Small 8-tooth copper pinion with 4 round lightening holes and rivets."""
    cx, cy = w / 2, h / 2
    r_outer, r_root, r_hub, r_bore = 56.0, 41.0, 17.5, 6.2
    outer_path = _gear_outline_path(cx, cy, 8, r_outer, r_root, tooth_frac=0.25, tip_frac=0.145)
    holes = []
    hole_centers = []
    for i in range(4):
        ang = i * math.pi / 2 + math.pi / 4
        hx = cx + math.cos(ang) * 28.5
        hy = cy + math.sin(ang) * 28.5
        hr = 7.4
        hole_centers.append((hx, hy, hr))
        holes.append(
            f"M {_f(hx - hr)} {_f(hy)} A {_f(hr)} {_f(hr)} 0 1 0 {_f(hx + hr)} {_f(hy)} "
            f"A {_f(hr)} {_f(hr)} 0 1 0 {_f(hx - hr)} {_f(hy)} Z"
        )
    combined = outer_path + " " + " ".join(holes)
    clip_id = "clip-copper-sm"
    defs = _shared_defs() + f'<clipPath id="{clip_id}"><path d="{combined}" clip-rule="evenodd"/></clipPath>'

    tooth_bevels = []
    step = (2.0 * math.pi) / 8
    for i in range(8):
        a = i * step - math.pi / 2
        a_l, a_r = a - step * 0.14, a + step * 0.14
        x0, y0 = cx + math.cos(a_l) * (r_outer - 1.8), cy + math.sin(a_l) * (r_outer - 1.8)
        x1, y1 = cx + math.cos(a_r) * (r_outer - 1.8), cy + math.sin(a_r) * (r_outer - 1.8)
        tooth_bevels.append(
            f'<line x1="{_f(x0)}" y1="{_f(y0)}" x2="{_f(x1)}" y2="{_f(y1)}" '
            f'stroke="#f7d39c" stroke-width="1.9" opacity="0.72"/>'
        )

    hole_rings = "\n".join(
        f'<circle cx="{_f(hx)}" cy="{_f(hy)}" r="{_f(hr + 2.0)}" fill="none" stroke="#522512" stroke-width="2.1" opacity="0.55"/>'
        f'<circle cx="{_f(hx)}" cy="{_f(hy)}" r="{_f(hr)}" fill="none" stroke="{INK_DARK}" stroke-width="1.9"/>'
        for hx, hy, hr in hole_centers
    )
    rivets = _rivet_ring(cx, cy, 29.0, 4, r=2.0, mat="brass", phase=0.0)
    rim_rivets = _rivet_ring(cx, cy, 38.2, 8, r=1.55, mat="copper", phase=-math.pi / 2)

    body = f"""
    <path d="{combined}" fill-rule="evenodd" fill="#120905" opacity="0.28" transform="translate(0, 1.8)"/>
    <path d="{combined}" fill-rule="evenodd" fill="url(#copper-gear-rad)"/>
    <g clip-path="url(#{clip_id})">
      {_gear_sheen_wedges(cx, cy, r_hub, r_outer)}
      <circle cx="{_f(cx)}" cy="{_f(cy)}" r="{_f(r_root - 1.8)}" fill="none"
              stroke="#522512" stroke-width="1.8" opacity="0.48"/>
      <circle cx="{_f(cx)}" cy="{_f(cy)}" r="28.5" fill="none"
              stroke="#f0b37e" stroke-width="1.0" opacity="0.32"/>
      {''.join(tooth_bevels)}
    </g>
    <path d="{outer_path}" fill="none" stroke="{INK_DARK}" stroke-width="2.3"/>
    {hole_rings}
    {rim_rivets}
    {rivets}
    <circle cx="{_f(cx)}" cy="{_f(cy)}" r="{_f(r_hub)}" fill="url(#brass-rad)" stroke="{INK_DARK}" stroke-width="1.9"/>
    {_bolt_hex(cx, cy, 11.0, mat="copper", angle=math.pi / 6)}
    <circle cx="{_f(cx)}" cy="{_f(cy)}" r="{_f(r_bore)}" fill="#160f0b" stroke="{INK_DARK}" stroke-width="1.5"/>
    <rect x="{_f(cx - 2.0)}" y="{_f(cy - r_bore - 2.2)}" width="4.0" height="3.2" fill="#160f0b"/>
    """
    return _svg_doc(w, h, defs, body)


# ---------------------------------------------------------------------------
# Category 2: Isometric room props (2:1 perspective)
# ---------------------------------------------------------------------------
def build_boiler_furnace(w: int, h: int) -> str:
    """Tall riveted copper/brass boiler with glowing firebox grate, sight glass, dial & red valve."""
    defs = _shared_defs() + """
    <clipPath id="clip-boiler-body">
      <path d="M 60 112 C 60 66 160 66 160 112 L 160 226 C 160 245 60 245 60 226 Z"/>
    </clipPath>
    <clipPath id="clip-firebox">
      <path d="M 79 224 L 79 194 C 79 175 117 175 117 194 L 117 224 Z"/>
    </clipPath>
    """
    body = f"""
    {_ground_shadow(112, 250, 74, 21, 0.85)}

    <!-- Chimney flue pipe rising back-right -->
    <g>
      <path d="M 131 92 L 131 28 C 131 21 159 21 159 28 L 159 94 Z"
            fill="url(#iron-vert)" stroke="{INK_DARK}" stroke-width="2.5"/>
      {_hatch_lines(146, 30, 158, 92, step=5.5, slope=0.0, opacity=0.22, stroke_w=0.9)}
      <!-- Flanged chimney rings -->
      <ellipse cx="145" cy="56" rx="17" ry="6.2" fill="url(#brass-horiz)" stroke="{INK_DARK}" stroke-width="2.0"/>
      {_rivet(136, 57, 1.5, "brass")}
      {_rivet(145, 59, 1.5, "brass")}
      {_rivet(154, 57, 1.5, "brass")}
      <ellipse cx="145" cy="28" rx="16.5" ry="6.2" fill="url(#iron-horiz)" stroke="{INK_DARK}" stroke-width="2.0"/>
      <ellipse cx="145" cy="28" rx="11.5" ry="3.8" fill="#17100c" stroke="{INK_DARK}" stroke-width="1.2"/>
      <!-- Chimney flared lip -->
      <ellipse cx="145" cy="79" rx="16" ry="5.5" fill="url(#copper-horiz)" stroke="{INK_DARK}" stroke-width="1.8"/>
      <!-- Soft steam wisp leaving flue -->
      <ellipse cx="145" cy="18" rx="10" ry="6" fill="url(#steam-grad)" opacity="0.58"/>
      <ellipse cx="151" cy="12" rx="7" ry="5" fill="url(#steam-grad)" opacity="0.38"/>
    </g>

    <!-- Rear brass pipe feed to left valve -->
    <path d="M 64 166 L 34 166 L 34 188 L 46 188 L 46 178 L 64 178 Z"
          fill="url(#brass-horiz)" stroke="{INK_DARK}" stroke-width="2.2"/>
    <ellipse cx="59" cy="172" rx="4.5" ry="9" fill="url(#copper-vert)" stroke="{INK_DARK}" stroke-width="1.8"/>

    <!-- Red spoked hand valve on left flank -->
    <g transform="translate(34, 186)">
      <ellipse cx="0" cy="4" rx="14" ry="11" fill="#120905" opacity="0.36"/>
      <circle cx="0" cy="0" r="14.5" fill="none" stroke="url(#valve-red)" stroke-width="5.2"/>
      <circle cx="0" cy="0" r="16.8" fill="none" stroke="{INK_DARK}" stroke-width="1.8"/>
      <circle cx="0" cy="0" r="11.8" fill="none" stroke="{INK_DARK}" stroke-width="1.4"/>
      <line x1="-12" y1="0" x2="12" y2="0" stroke="url(#valve-red)" stroke-width="3.2"/>
      <line x1="0" y1="-12" x2="0" y2="12" stroke="url(#valve-red)" stroke-width="3.2"/>
      <circle cx="0" cy="0" r="4.6" fill="url(#brass-rad)" stroke="{INK_DARK}" stroke-width="1.6"/>
    </g>

    <!-- Heavy cast-iron plinth base -->
    <path d="M 48 228 C 48 254 172 254 172 228 L 172 241 C 172 266 48 266 48 241 Z"
          fill="url(#iron-vert)" stroke="{INK_DARK}" stroke-width="2.6"/>
    <ellipse cx="110" cy="228" rx="62" ry="20" fill="url(#iron-horiz)" stroke="{INK_DARK}" stroke-width="2.6"/>
    <ellipse cx="110" cy="227" rx="54" ry="16.5" fill="none" stroke="#857b73" stroke-width="1.1" opacity="0.5"/>
    {_rivet(60, 240, 2.5, "iron")}
    {_rivet(82, 249, 2.5, "iron")}
    {_rivet(110, 253, 2.5, "iron")}
    {_rivet(138, 249, 2.5, "iron")}
    {_rivet(160, 240, 2.5, "iron")}

    <!-- Main vertical riveted copper boiler shell -->
    <path d="M 60 112 C 60 66 160 66 160 112 L 160 226 C 160 245 60 245 60 226 Z"
          fill="url(#copper-vert)" stroke="none"/>
    <g clip-path="url(#clip-boiler-body)">
      <!-- Specular vertical brushed stripe -->
      <rect x="78" y="65" width="16" height="184" fill="#ffe6c2" opacity="0.22"/>
      <!-- Shaded right-side cross hatching -->
      {_hatch_lines(124, 80, 162, 245, step=6.5, slope=-0.45, opacity=0.22, stroke_w=0.9)}
      {_hatch_lines(134, 100, 162, 245, step=8.0, slope=0.45, opacity=0.14, stroke_w=0.8)}
      <!-- Vertical riveted seam strap -->
      <rect x="125" y="72" width="11" height="174" fill="url(#copper-lin)" stroke="{INK_DARK}" stroke-width="1.5"/>
      <!-- Horizontal brass belly bands -->
      <path d="M 57 115 C 57 132 163 132 163 115 L 163 128 C 163 145 57 145 57 128 Z"
            fill="url(#brass-vert)" stroke="{INK_DARK}" stroke-width="2.0"/>
      <path d="M 57 162 C 57 179 163 179 163 162 L 163 174 C 163 191 57 191 57 174 Z"
            fill="url(#brass-vert)" stroke="{INK_DARK}" stroke-width="2.0"/>
      <path d="M 57 214 C 57 230 163 230 163 214 L 163 226 C 163 242 57 242 57 226 Z"
            fill="url(#brass-vert)" stroke="{INK_DARK}" stroke-width="2.0"/>
      <!-- Domed top highlight -->
      <ellipse cx="94" cy="86" rx="22" ry="12" fill="#ffe2b5" opacity="0.34"/>
      <!-- Warm fire spill light on lower shell -->
      <ellipse cx="98" cy="214" rx="44" ry="30" fill="url(#glow-amber-soft)"/>
    </g>
    <!-- Crisp outer boiler silhouette -->
    <path d="M 60 112 C 60 66 160 66 160 112 L 160 226 C 160 245 60 245 60 226 Z"
          fill="none" stroke="{INK_DARK}" stroke-width="2.9"/>

    <!-- Brass band rivets -->
    {''.join(_rivet(x, y, 2.2, "brass") for x, y in [
        (68, 127), (84, 132), (102, 134), (120, 133), (138, 130), (153, 125),
        (68, 174), (84, 179), (102, 181), (120, 180), (138, 177), (153, 172),
        (68, 226), (138, 229), (153, 224),
        (130.5, 92), (130.5, 108), (130.5, 152), (130.5, 198),
    ])}

    <!-- Top dome brass collar & safety relief valve -->
    <ellipse cx="105" cy="74" rx="18" ry="6.8" fill="url(#brass-horiz)" stroke="{INK_DARK}" stroke-width="2.1"/>
    <path d="M 97 72 L 99 54 L 111 54 L 113 72 Z" fill="url(#brass-vert)" stroke="{INK_DARK}" stroke-width="2.0"/>
    <path d="M 94 54 C 94 46 116 46 116 54 Z" fill="url(#copper-rad)" stroke="{INK_DARK}" stroke-width="2.0"/>
    <circle cx="105" cy="45" r="4.0" fill="url(#brass-rad)" stroke="{INK_DARK}" stroke-width="1.5"/>

    <!-- Arched firebox frame & molten grate -->
    <ellipse cx="98" cy="206" rx="34" ry="28" fill="url(#glow-amber)" opacity="0.45"/>
    <path d="M 72 229 L 72 193 C 72 167 124 167 124 193 L 124 229 Z"
          fill="url(#iron-lin)" stroke="{INK_DARK}" stroke-width="2.7"/>
    <path d="M 79 224 L 79 194 C 79 175 117 175 117 194 L 117 224 Z"
          fill="url(#fire-core)" stroke="{INK_DARK}" stroke-width="1.8"/>
    <g clip-path="url(#clip-firebox)">
      <ellipse cx="98" cy="212" rx="18" ry="15" fill="#fff3b0" opacity="0.7"/>
      <path d="M 83 224 Q 90 198 96 212 Q 103 190 112 224 Z" fill="#fff8d4" opacity="0.65"/>
      <!-- Iron grate bars -->
      <line x1="87" y1="176" x2="87" y2="226" stroke="{INK_DARK}" stroke-width="3.0"/>
      <line x1="98" y1="174" x2="98" y2="226" stroke="{INK_DARK}" stroke-width="3.0"/>
      <line x1="109" y1="176" x2="109" y2="226" stroke="{INK_DARK}" stroke-width="3.0"/>
      <line x1="78" y1="204" x2="118" y2="204" stroke="{INK_DARK}" stroke-width="2.4"/>
    </g>
    <!-- Firebox ash apron plate -->
    <path d="M 69 227 L 127 227 L 131 235 L 65 235 Z"
          fill="url(#iron-horiz)" stroke="{INK_DARK}" stroke-width="2.0"/>
    {_rivet(76, 189, 1.9, "iron")}
    {_rivet(120, 189, 1.9, "iron")}
    {_rivet(75, 222, 1.9, "iron")}
    {_rivet(121, 222, 1.9, "iron")}

    <!-- Analog pressure dial mounted upper-front -->
    <path d="M 99 124 L 99 138" stroke="url(#brass-vert)" stroke-width="8"/>
    <path d="M 95 124 L 95 138 M 103 124 L 103 138" stroke="{INK_DARK}" stroke-width="1.8"/>
    {_analog_dial(99, 113, 21.5, 15.2, draw_hands=True, hand_angle_deg=-35, rivets=6, rivet_r=1.6)}

    <!-- Glass water sight-level gauge on right flank -->
    <g>
      <path d="M 157 140 L 178 140" stroke="url(#brass-horiz)" stroke-width="7"/>
      <path d="M 157 136.5 L 178 136.5 M 157 143.5 L 178 143.5" stroke="{INK_DARK}" stroke-width="1.7"/>
      <path d="M 157 198 L 178 198" stroke="url(#brass-horiz)" stroke-width="7"/>
      <path d="M 157 194.5 L 178 194.5 M 157 201.5 L 178 201.5" stroke="{INK_DARK}" stroke-width="1.7"/>
      <!-- Brass valve caps -->
      <rect x="171" y="135" width="13" height="9" rx="2" fill="url(#brass-vert)" stroke="{INK_DARK}" stroke-width="1.8"/>
      <rect x="171" y="193" width="13" height="9" rx="2" fill="url(#brass-vert)" stroke="{INK_DARK}" stroke-width="1.8"/>
      <!-- Glass tube -->
      <rect x="172.5" y="144" width="10" height="49" fill="url(#glass-vert)" stroke="{INK_DARK}" stroke-width="1.8"/>
      <!-- Bubbling amber water column -->
      <rect x="173.8" y="162" width="7.4" height="30" fill="url(#liquid-amber)" opacity="0.88"/>
      <ellipse cx="177.5" cy="162" rx="3.7" ry="1.4" fill="#fff0b0" opacity="0.9"/>
      <circle cx="176.2" cy="175" r="1.2" fill="#fff6d0" opacity="0.8"/>
      <circle cx="178.4" cy="184" r="0.9" fill="#fff6d0" opacity="0.75"/>
      <!-- Glass highlight streak -->
      <line x1="175" y1="147" x2="175" y2="190" stroke="#ffffff" stroke-width="1.6" opacity="0.65"/>
      <!-- Thin brass guard rod -->
      <line x1="185" y1="141" x2="185" y2="197" stroke="url(#brass-vert)" stroke-width="2.6"/>
      <line x1="185" y1="141" x2="185" y2="197" stroke="{INK_DARK}" stroke-width="1.0" opacity="0.7"/>
    </g>
    """
    return _svg_doc(w, h, defs, body)


def build_alembic_cluster(w: int, h: int) -> str:
    """Isometric rack of blown-glass alembics with amber, emerald & violet glowing reagents."""
    defs = _shared_defs() + """
    <clipPath id="clip-flask-amber">
      <circle cx="67" cy="109" r="24"/>
    </clipPath>
    <clipPath id="clip-flask-emerald">
      <circle cx="136" cy="96" r="22"/>
    </clipPath>
    <clipPath id="clip-flask-violet">
      <path d="M 183 145 L 194 114 L 207 114 L 218 145 C 221 154 214 159 200.5 159 C 187 159 180 154 183 145 Z"/>
    </clipPath>
    """
    # Isometric mahogany lab bench top
    bench_top = [(30, 148), (132, 102), (242, 146), (140, 191)]
    bench_left = [(30, 148), (140, 191), (140, 199), (30, 156)]
    bench_right = [(140, 191), (242, 146), (242, 154), (140, 199)]

    # Coiled copper condenser tube behind flasks
    coil_d = (
        "M 67 62 C 67 24 106 20 112 46 C 117 66 96 66 99 48 "
        "C 103 28 128 24 134 54 L 136 66"
    )
    coil_d2 = "M 156 89 C 178 86 196 86 200 104"

    body = f"""
    <g transform="translate(0, -8)">
    {_ground_shadow(136, 173, 108, 25, 0.72)}

    <!-- Mahogany lab bench base -->
    <polygon points="{_pts([(34, 154), (140, 196), (238, 152), (132, 110)])}" fill="#1a0e08" opacity="0.35"/>
    <!-- Back brass support legs -->
    <rect x="44" y="150" width="9" height="24" rx="2" fill="url(#mahog-vert)" stroke="{INK_DARK}" stroke-width="2.0"/>
    <rect x="218" y="147" width="9" height="24" rx="2" fill="url(#mahog-vert)" stroke="{INK_DARK}" stroke-width="2.0"/>
    <!-- Bench tabletop -->
    <polygon points="{_pts(bench_top)}" fill="url(#mahog-lin)" stroke="{INK_DARK}" stroke-width="2.5"/>
    <!-- Bench bevel trim -->
    <polygon points="{_pts(bench_left)}" fill="#522c17" stroke="{INK_DARK}" stroke-width="2.2"/>
    <polygon points="{_pts(bench_right)}" fill="#3a1e0e" stroke="{INK_DARK}" stroke-width="2.2"/>
    <!-- Wood plank grain lines -->
    <line x1="56" y1="158" x2="156" y2="113" stroke="{INK_DARK}" stroke-width="1.0" opacity="0.32"/>
    <line x1="88" y1="170" x2="188" y2="125" stroke="{INK_DARK}" stroke-width="1.0" opacity="0.32"/>
    <line x1="114" y1="181" x2="214" y2="136" stroke="{INK_DARK}" stroke-width="1.0" opacity="0.32"/>
    <!-- Corner brass brackets -->
    {_rivet(40, 149, 2.1, "brass")}
    {_rivet(140, 188, 2.1, "brass")}
    {_rivet(231, 146, 2.1, "brass")}
    {_rivet(132, 108, 2.0, "brass")}

    <!-- Ambient luminous potion halos on bench -->
    <ellipse cx="67" cy="146" rx="34" ry="13" fill="url(#glow-amber-soft)" opacity="0.88"/>
    <ellipse cx="136" cy="134" rx="30" ry="12" fill="url(#glow-emerald)" opacity="0.45"/>
    <ellipse cx="200" cy="156" rx="28" ry="11" fill="url(#glow-violet)" opacity="0.46"/>

    <!-- Vertical brass lab stand rod & cross-clamps -->
    <rect x="108" y="34" width="6.5" height="106" fill="url(#brass-vert)" stroke="{INK_DARK}" stroke-width="1.8"/>
    <circle cx="111.2" cy="34" r="5" fill="url(#brass-rad)" stroke="{INK_DARK}" stroke-width="1.6"/>
    <!-- Horizontal brass clamps -->
    <path d="M 114 78 L 136 78" stroke="url(#brass-horiz)" stroke-width="5"/>
    <path d="M 114 75.5 L 136 75.5 M 114 80.5 L 136 80.5" stroke="{INK_DARK}" stroke-width="1.4"/>
    <rect x="106" y="72" width="11" height="11" rx="2" fill="url(#copper-lin)" stroke="{INK_DARK}" stroke-width="1.6"/>

    <!-- Winding copper condenser coil -->
    <path d="{coil_d}" fill="none" stroke="{INK_DARK}" stroke-width="9.5"/>
    <path d="{coil_d}" fill="none" stroke="url(#copper-lin)" stroke-width="5.6"/>
    <path d="{coil_d}" fill="none" stroke="#fbd2a8" stroke-width="1.6" opacity="0.65"/>
    <!-- Right secondary bridge tube -->
    <path d="{coil_d2}" fill="none" stroke="{INK_DARK}" stroke-width="7.0"/>
    <path d="{coil_d2}" fill="none" stroke="url(#brass-horiz)" stroke-width="3.6"/>
    <path d="{coil_d2}" fill="none" stroke="#fff3cf" stroke-width="1.1" opacity="0.6"/>

    <!-- 1. Left tall amber alembic over burner tripod -->
    <g>
      <circle cx="67" cy="109" r="38" fill="url(#glow-amber-soft)"/>
      <!-- Iron tripod stand -->
      <line x1="48" y1="126" x2="43" y2="152" stroke="{INK_DARK}" stroke-width="4.2"/>
      <line x1="48" y1="126" x2="43" y2="152" stroke="#5d524a" stroke-width="1.8"/>
      <line x1="86" y1="126" x2="91" y2="152" stroke="{INK_DARK}" stroke-width="4.2"/>
      <line x1="86" y1="126" x2="91" y2="152" stroke="#5d524a" stroke-width="1.8"/>
      <line x1="67" y1="130" x2="67" y2="156" stroke="{INK_DARK}" stroke-width="3.8"/>
      <!-- Spirit burner + glowing flame -->
      <ellipse cx="67" cy="149" rx="11" ry="4.5" fill="url(#brass-horiz)" stroke="{INK_DARK}" stroke-width="1.6"/>
      <path d="M 62 146 C 62 135 67 132 67 128 C 67 132 72 135 72 146 Z" fill="#ffb838" stroke="#c95414" stroke-width="1.0"/>
      <path d="M 64.5 146 C 64.5 139 67 136 67 134 C 67 136 69.5 139 69.5 146 Z" fill="#fffbe0"/>
      <!-- Tripod ring -->
      <ellipse cx="67" cy="126" rx="22" ry="7.2" fill="none" stroke="{INK_DARK}" stroke-width="4.8"/>
      <ellipse cx="67" cy="126" rx="22" ry="7.2" fill="none" stroke="url(#brass-horiz)" stroke-width="2.4"/>
      <!-- Flask glass bulb -->
      <circle cx="67" cy="109" r="24" fill="url(#glass-vert)" stroke="{INK_DARK}" stroke-width="2.4"/>
      <g clip-path="url(#clip-flask-amber)">
        <rect x="40" y="102" width="54" height="35" fill="url(#liquid-amber)"/>
        <ellipse cx="67" cy="102" rx="23" ry="6.2" fill="#ffe694" opacity="0.88"/>
        <circle cx="58" cy="116" r="2.8" fill="#fff4bf" opacity="0.72"/>
        <circle cx="71" cy="111" r="1.9" fill="#fff4bf" opacity="0.75"/>
        <circle cx="64" cy="123" r="1.5" fill="#fff4bf" opacity="0.65"/>
      </g>
      <circle cx="67" cy="109" r="24" fill="none" stroke="{INK_DARK}" stroke-width="2.4"/>
      <!-- Glass neck & copper alembic dome -->
      <path d="M 59 87 L 59 71 L 75 71 L 75 87" fill="url(#glass-vert)" stroke="{INK_DARK}" stroke-width="2.1"/>
      <path d="M 56 72 C 56 54 78 54 78 72 Z" fill="url(#copper-rad)" stroke="{INK_DARK}" stroke-width="2.2"/>
      <ellipse cx="67" cy="72" rx="11.5" ry="3.8" fill="url(#brass-horiz)" stroke="{INK_DARK}" stroke-width="1.6"/>
      <!-- Curved glass specular glint -->
      <path d="M 49 114 C 46 101 52 93 60 90" fill="none" stroke="#ffffff" stroke-width="3.0" opacity="0.68"/>
      <circle cx="82" cy="116" r="2.1" fill="#fff3cf" opacity="0.52"/>
    </g>

    <!-- 2. Center elevated emerald round-bottom flask -->
    <g>
      <circle cx="136" cy="96" r="35" fill="url(#glow-emerald)" opacity="0.55"/>
      <!-- Ring stand base plate -->
      <ellipse cx="136" cy="130" rx="18" ry="7.2" fill="url(#iron-horiz)" stroke="{INK_DARK}" stroke-width="2.0"/>
      <rect x="133" y="114" width="6" height="17" fill="url(#brass-vert)" stroke="{INK_DARK}" stroke-width="1.4"/>
      <!-- Emerald flask -->
      <circle cx="136" cy="96" r="22" fill="url(#glass-vert)" stroke="{INK_DARK}" stroke-width="2.4"/>
      <g clip-path="url(#clip-flask-emerald)">
        <rect x="110" y="92" width="52" height="32" fill="url(#liquid-emerald)"/>
        <ellipse cx="136" cy="92" rx="20.5" ry="5.5" fill="#baffb8" opacity="0.88"/>
        <circle cx="129" cy="105" r="2.4" fill="#e6ffe4" opacity="0.72"/>
        <circle cx="143" cy="100" r="1.8" fill="#e6ffe4" opacity="0.72"/>
      </g>
      <circle cx="136" cy="96" r="22" fill="none" stroke="{INK_DARK}" stroke-width="2.4"/>
      <!-- Corked brass collar neck -->
      <rect x="129" y="64" width="14" height="14" fill="url(#glass-vert)" stroke="{INK_DARK}" stroke-width="2.0"/>
      <ellipse cx="136" cy="64" rx="8.5" ry="3.4" fill="url(#brass-horiz)" stroke="{INK_DARK}" stroke-width="1.7"/>
      <ellipse cx="136" cy="76" rx="9" ry="3.3" fill="url(#brass-horiz)" stroke="{INK_DARK}" stroke-width="1.6"/>
      <!-- Specular highlights -->
      <path d="M 119 100 C 117 89 122 81 129 79" fill="none" stroke="#ffffff" stroke-width="2.8" opacity="0.68"/>
      <circle cx="150" cy="104" r="1.8" fill="#eaffea" opacity="0.5"/>
    </g>

    <!-- 3. Right conical Erlenmeyer flask with mystic violet elixir -->
    <g>
      <circle cx="200.5" cy="138" r="30" fill="url(#glow-violet)" opacity="0.52"/>
      <path d="M 183 145 L 194 114 L 207 114 L 218 145 C 221 154 214 159 200.5 159 C 187 159 180 154 183 145 Z"
            fill="url(#glass-vert)" stroke="{INK_DARK}" stroke-width="2.4"/>
      <g clip-path="url(#clip-flask-violet)">
        <rect x="178" y="131" width="46" height="32" fill="url(#liquid-violet)"/>
        <ellipse cx="200.5" cy="131" rx="14.5" ry="4.4" fill="#f0c7ff" opacity="0.9"/>
        <circle cx="195" cy="144" r="2.2" fill="#f9e6ff" opacity="0.72"/>
        <circle cx="207" cy="149" r="1.6" fill="#f9e6ff" opacity="0.68"/>
      </g>
      <path d="M 183 145 L 194 114 L 207 114 L 218 145 C 221 154 214 159 200.5 159 C 187 159 180 154 183 145 Z"
            fill="none" stroke="{INK_DARK}" stroke-width="2.4"/>
      <!-- Flared neck & brass stopper -->
      <rect x="194" y="103" width="13" height="12" fill="url(#glass-vert)" stroke="{INK_DARK}" stroke-width="2.0"/>
      <ellipse cx="200.5" cy="103" rx="8.2" ry="3.2" fill="url(#brass-horiz)" stroke="{INK_DARK}" stroke-width="1.6"/>
      <path d="M 188 144 L 196 121" stroke="#ffffff" stroke-width="2.5" opacity="0.66"/>
    </g>

    <!-- Front mini test-tube rack (2 glowing sample vials) -->
    <g>
      <rect x="135" y="150" width="32" height="18" rx="3" fill="url(#oak-lin)" stroke="{INK_DARK}" stroke-width="1.8"/>
      <!-- Tube 1 (amber) -->
      <rect x="141" y="133" width="7.5" height="25" rx="3.7" fill="url(#glass-vert)" stroke="{INK_DARK}" stroke-width="1.5"/>
      <rect x="142" y="144" width="5.5" height="13" rx="2.5" fill="url(#liquid-amber)"/>
      <rect x="140.5" y="130.5" width="8.5" height="4" rx="1.5" fill="#8b5a36" stroke="{INK_DARK}" stroke-width="1.1"/>
      <!-- Tube 2 (emerald) -->
      <rect x="153" y="131" width="7.5" height="27" rx="3.7" fill="url(#glass-vert)" stroke="{INK_DARK}" stroke-width="1.5"/>
      <rect x="154" y="141" width="5.5" height="16" rx="2.5" fill="url(#liquid-emerald)"/>
      <rect x="152.5" y="128.5" width="8.5" height="4" rx="1.5" fill="#8b5a36" stroke="{INK_DARK}" stroke-width="1.1"/>
      <!-- Front brass rail -->
      <rect x="134" y="153" width="34" height="5" rx="2" fill="url(#brass-horiz)" stroke="{INK_DARK}" stroke-width="1.4"/>
      <line x1="143" y1="136" x2="143" y2="152" stroke="#ffffff" stroke-width="1.1" opacity="0.62"/>
      <line x1="155" y1="134" x2="155" y2="152" stroke="#ffffff" stroke-width="1.1" opacity="0.62"/>
    </g>

    <!-- Soft escaping steam curl above main still -->
    <ellipse cx="70" cy="40" rx="11" ry="7" fill="url(#steam-grad)" opacity="0.54"/>
    <ellipse cx="79" cy="30" rx="8.5" ry="6" fill="url(#steam-grad)" opacity="0.34"/>
    </g>
    """
    return _svg_doc(w, h, defs, body)


def build_armillary_sphere(w: int, h: int) -> str:
    """Golden brass celestial armillary sphere on turned mahogany pedestal."""
    defs = _shared_defs()
    cx, cy = 80.0, 68.0
    # Back halves of rings drawn behind globe, front halves in front
    body = f"""
    {_ground_shadow(80, 179, 44, 13, 0.8)}

    <!-- Turned mahogany pedestal base -->
    <g>
      <ellipse cx="80" cy="176" rx="34" ry="11" fill="url(#mahog-lin)" stroke="{INK_DARK}" stroke-width="2.4"/>
      <path d="M 46 168 L 46 176 C 46 183 114 183 114 176 L 114 168 Z"
            fill="url(#mahog-vert)" stroke="{INK_DARK}" stroke-width="2.4"/>
      <ellipse cx="80" cy="168" rx="34" ry="10.5" fill="url(#mahog-lin)" stroke="{INK_DARK}" stroke-width="2.2"/>
      <!-- Stepped brass trim ring -->
      <ellipse cx="80" cy="165" rx="26" ry="8.0" fill="url(#brass-horiz)" stroke="{INK_DARK}" stroke-width="1.9"/>
      <!-- Turned column waist -->
      <path d="M 65 164 C 68 152 72 145 66 136 C 63 131 66 125 72 123 L 88 123 C 94 125 97 131 94 136 C 88 145 92 152 95 164 Z"
            fill="url(#mahog-vert)" stroke="{INK_DARK}" stroke-width="2.3"/>
      <!-- Turned brass collar rings -->
      <ellipse cx="80" cy="147" rx="12" ry="4.2" fill="url(#brass-horiz)" stroke="{INK_DARK}" stroke-width="1.6"/>
      <ellipse cx="80" cy="123" rx="15" ry="5.2" fill="url(#brass-horiz)" stroke="{INK_DARK}" stroke-width="1.9"/>
      <!-- Highlight stripe on mahogany waist -->
      <path d="M 73 160 C 75 151 76 144 73 134" fill="none" stroke="#c88d5d" stroke-width="2.0" opacity="0.45"/>
    </g>

    <!-- Brass cradle yoke supporting meridian -->
    <path d="M 48 92 C 50 116 64 124 80 124 C 96 124 110 116 112 92"
          fill="none" stroke="{INK_DARK}" stroke-width="8.5"/>
    <path d="M 48 92 C 50 116 64 124 80 124 C 96 124 110 116 112 92"
          fill="none" stroke="url(#brass-gold-rad)" stroke-width="4.4"/>

    <!-- Back hemisphere rings -->
    <g>
      <!-- Outer meridian ring (back rim shadow) -->
      <circle cx="{_f(cx)}" cy="{_f(cy)}" r="48" fill="none" stroke="{INK_DARK}" stroke-width="9.0"/>
      <circle cx="{_f(cx)}" cy="{_f(cy)}" r="48" fill="none" stroke="url(#brass-gold-rad)" stroke-width="5.0"/>
      <!-- Back equatorial ellipse -->
      <path d="M 33 68 A 47 16 0 0 1 127 68" fill="none" stroke="{INK_DARK}" stroke-width="6.5"/>
      <path d="M 33 68 A 47 16 0 0 1 127 68" fill="none" stroke="#9e6d29" stroke-width="3.2"/>
      <!-- Back inclined ecliptic band -->
      <g transform="rotate(-24 80 68)">
        <path d="M 36 68 A 44 17 0 0 1 124 68" fill="none" stroke="{INK_DARK}" stroke-width="9.2"/>
        <path d="M 36 68 A 44 17 0 0 1 124 68" fill="none" stroke="#8a5a1f" stroke-width="5.4"/>
      </g>
      <!-- Polar colure tilted back-half -->
      <ellipse cx="{_f(cx)}" cy="{_f(cy)}" rx="22" ry="46" fill="none" stroke="{INK_DARK}" stroke-width="5.2" opacity="0.82"/>
      <ellipse cx="{_f(cx)}" cy="{_f(cy)}" rx="22" ry="46" fill="none" stroke="#b98334" stroke-width="2.4"/>
    </g>

    <!-- Polar axis shaft (lower back half) -->
    <line x1="63" y1="111" x2="98" y2="23" stroke="{INK_DARK}" stroke-width="5.2"/>
    <line x1="63" y1="111" x2="98" y2="23" stroke="url(#brass-horiz)" stroke-width="2.4"/>
    <!-- Decorative finial spear tip -->
    <polygon points="103,11 94,25 100,26" fill="url(#brass-gold-rad)" stroke="{INK_DARK}" stroke-width="1.6"/>
    <circle cx="98" cy="23" r="3.4" fill="url(#brass-rad)" stroke="{INK_DARK}" stroke-width="1.3"/>
    <circle cx="62" cy="113" r="3.8" fill="url(#brass-rad)" stroke="{INK_DARK}" stroke-width="1.4"/>

    <!-- Central engraved celestial globe -->
    <g>
      <circle cx="{_f(cx)}" cy="{_f(cy)}" r="17.5" fill="url(#globe-teal)" stroke="{INK_DARK}" stroke-width="2.3"/>
      <!-- Engraved latitude & longitude gold arcs -->
      <ellipse cx="{_f(cx)}" cy="{_f(cy)}" rx="17.2" ry="5.6" fill="none" stroke="#e5c070" stroke-width="1.0" opacity="0.72"/>
      <ellipse cx="{_f(cx)}" cy="{_f(cy)}" rx="7.6" ry="17.2" fill="none" stroke="#e5c070" stroke-width="1.0" opacity="0.72"/>
      <!-- Stylized gold constellation / continent flecks -->
      <path d="M 71 63 Q 75 59 79 62 Q 82 65 76 68 Q 71 69 71 63 Z" fill="#dfc078" opacity="0.58"/>
      <path d="M 83 71 Q 88 68 91 73 Q 88 79 82 77 Z" fill="#dfc078" opacity="0.52"/>
      <circle cx="74" cy="60" r="3.4" fill="#d9fffc" opacity="0.34"/>
    </g>

    <!-- Front hemisphere rings -->
    <g>
      <!-- Degree ticks on outer meridian ring -->
      {''.join(
          f'<line x1="{_f(cx + math.cos(math.radians(a)) * 45.6)}" y1="{_f(cy + math.sin(math.radians(a)) * 45.6)}" '
          f'x2="{_f(cx + math.cos(math.radians(a)) * 50.4)}" y2="{_f(cy + math.sin(math.radians(a)) * 50.4)}" '
          f'stroke="{INK_DARK}" stroke-width="1.0" opacity="0.65"/>'
          for a in range(0, 360, 15)
      )}
      <!-- Front equatorial ring -->
      <path d="M 33 68 A 47 16 0 0 0 127 68" fill="none" stroke="{INK_DARK}" stroke-width="6.8"/>
      <path d="M 33 68 A 47 16 0 0 0 127 68" fill="none" stroke="url(#brass-gold-rad)" stroke-width="3.6"/>
      <path d="M 40 75 A 46 15 0 0 0 92 83" fill="none" stroke="{SPEC_IVORY}" stroke-width="1.2" opacity="0.65"/>
      <!-- Front wide ecliptic zodiac band -->
      <g transform="rotate(-24 80 68)">
        <path d="M 36 68 A 44 17 0 0 0 124 68" fill="none" stroke="{INK_DARK}" stroke-width="10.2"/>
        <path d="M 36 68 A 44 17 0 0 0 124 68" fill="none" stroke="url(#brass-horiz)" stroke-width="6.4"/>
        <path d="M 42 74 A 42 15 0 0 0 116 74" fill="none" stroke="{SPEC_IVORY}" stroke-width="1.3" opacity="0.58"/>
        <!-- Tiny engraved zodiac dots/marks -->
        <circle cx="54" cy="79" r="1.4" fill="{INK_DARK}" opacity="0.65"/>
        <circle cx="67" cy="83" r="1.4" fill="{INK_DARK}" opacity="0.65"/>
        <circle cx="80" cy="85" r="1.4" fill="{INK_DARK}" opacity="0.65"/>
        <circle cx="94" cy="83" r="1.4" fill="{INK_DARK}" opacity="0.65"/>
        <circle cx="107" cy="79" r="1.4" fill="{INK_DARK}" opacity="0.65"/>
      </g>
      <!-- Outer bezel pivot pins -->
      {_rivet(32.5, 68, 2.7, "brass")}
      {_rivet(127.5, 68, 2.7, "brass")}
      {_rivet(80, 20, 2.4, "brass")}
      {_rivet(80, 116, 2.4, "brass")}
      <!-- Upper-left meridian highlight -->
      {_arc_stroke(cx, cy, 48, 198, 258, SPEC_IVORY, 1.5, 0.72)}
    </g>
    """
    return _svg_doc(w, h, defs, body)


def build_drafting_easel(w: int, h: int) -> str:
    """Isometric oak/brass tilted drafting easel with cyan blueprint, gear schematic & scrolls."""
    defs = _shared_defs()
    board = [(30, 74), (118, 26), (178, 56), (90, 106)]
    board_edge_l = [(30, 74), (90, 106), (90, 113), (30, 81)]
    board_edge_r = [(90, 106), (178, 56), (178, 63), (90, 113)]
    bp = [(40, 74), (117, 32), (168, 57), (91, 99)]

    body = f"""
    {_ground_shadow(104, 152, 78, 19, 0.76)}

    <!-- Back oak A-frame legs -->
    <polygon points="104,76 112,78 122,138 113,140" fill="#59351b" stroke="{INK_DARK}" stroke-width="2.1"/>
    <polygon points="146,66 154,68 164,132 155,134" fill="#4f2f17" stroke="{INK_DARK}" stroke-width="2.1"/>

    <!-- Cross-brace shelf between legs -->
    <polygon points="48,130 132,96 152,107 68,141" fill="url(#oak-lin)" stroke="{INK_DARK}" stroke-width="2.1"/>
    <!-- Front oak A-frame legs -->
    <polygon points="48,79 58,83 45,156 35,153" fill="url(#oak-lin)" stroke="{INK_DARK}" stroke-width="2.3"/>
    <polygon points="88,104 98,107 88,162 78,159" fill="url(#oak-lin)" stroke="{INK_DARK}" stroke-width="2.3"/>
    <!-- Right side leg brace -->
    <polygon points="130,86 138,83 145,148 136,151" fill="url(#oak-lin)" stroke="{INK_DARK}" stroke-width="2.3"/>
    <!-- Lower stretcher bar -->
    <polygon points="42,140 84,151 84,157 42,146" fill="#6d4320" stroke="{INK_DARK}" stroke-width="1.8"/>
    <polygon points="84,151 140,136 140,142 84,157" fill="#59351b" stroke="{INK_DARK}" stroke-width="1.8"/>

    <!-- Brass hinge quadrant plates -->
    <circle cx="53" cy="96" r="5.5" fill="url(#brass-rad)" stroke="{INK_DARK}" stroke-width="1.5"/>
    <circle cx="94" cy="117" r="5.5" fill="url(#brass-rad)" stroke="{INK_DARK}" stroke-width="1.5"/>
    {_rivet(53, 96, 1.8, "brass")}
    {_rivet(94, 117, 1.8, "brass")}

    <!-- Rolled parchment scrolls resting on lower shelf -->
    <g transform="translate(88, 114) rotate(-20)">
      <rect x="0" y="0" width="44" height="10" rx="5" fill="url(#parchment-lin)" stroke="{INK_DARK}" stroke-width="1.7"/>
      <ellipse cx="42" cy="5" rx="3" ry="4.5" fill="#d3b581" stroke="{INK_DARK}" stroke-width="1.3"/>
      <ellipse cx="42" cy="5" rx="1.4" ry="2.2" fill="#7c5d37"/>
      <!-- Crimson tie ribbon -->
      <rect x="19" y="0" width="4.5" height="10" fill="#a83226" stroke="{INK_DARK}" stroke-width="1.0"/>
    </g>
    <g transform="translate(102, 123) rotate(-18)">
      <rect x="0" y="0" width="42" height="9" rx="4.5" fill="url(#parchment-lin)" stroke="{INK_DARK}" stroke-width="1.6"/>
      <ellipse cx="40" cy="4.5" rx="2.8" ry="4.2" fill="#cfb07c" stroke="{INK_DARK}" stroke-width="1.2"/>
      <rect x="17" y="0" width="4.2" height="9" fill="#a83226" stroke="{INK_DARK}" stroke-width="1.0"/>
    </g>

    <!-- Tilted oak drafting board -->
    <polygon points="{_pts(board)}" fill="url(#oak-top)" stroke="{INK_DARK}" stroke-width="2.6"/>
    <polygon points="{_pts(board_edge_l)}" fill="#7c4e26" stroke="{INK_DARK}" stroke-width="2.1"/>
    <polygon points="{_pts(board_edge_r)}" fill="#5c3719" stroke="{INK_DARK}" stroke-width="2.1"/>
    <!-- Brass corner edge guard -->
    <polygon points="{_pts([(30, 74), (44, 66), (48, 68), (34, 76)])}" fill="url(#brass-horiz)" stroke="{INK_DARK}" stroke-width="1.3"/>
    <polygon points="{_pts([(166, 50), (178, 56), (174, 59), (162, 53)])}" fill="url(#brass-horiz)" stroke="{INK_DARK}" stroke-width="1.3"/>

    <!-- Luminous cyan blueprint sheet pinned flat on board -->
    <polygon points="{_pts(bp)}" fill="url(#blueprint-grad)" stroke="{INK_DARK}" stroke-width="1.8"/>
    <!-- Slight glowing rim inside blueprint -->
    <polygon points="{_pts([(45, 74), (117, 35), (163, 57), (91, 95)])}"
             fill="none" stroke="#a6e6ff" stroke-width="1.1" opacity="0.65"/>

    <!-- Perspective blueprint grid & interlocking gear schematic -->
    <g opacity="0.45" stroke="#b8eeff" stroke-width="0.7">
      <line x1="59" y1="64" x2="110" y2="88"/>
      <line x1="78" y1="53" x2="129" y2="77"/>
      <line x1="97" y1="43" x2="148" y2="67"/>
      <line x1="57" y1="81" x2="134" y2="41"/>
      <line x1="74" y1="89" x2="151" y2="49"/>
    </g>
    <!-- Schematic gears in isometric plane -->
    <g stroke="#d9f5ff" fill="none">
      <ellipse cx="98" cy="63" rx="18" ry="10" stroke-width="1.5"/>
      <ellipse cx="98" cy="63" rx="13" ry="7.2" stroke-width="0.9" stroke-dasharray="3,2"/>
      <ellipse cx="98" cy="63" rx="4.5" ry="2.5" stroke-width="1.2"/>
      <ellipse cx="127" cy="59" rx="11" ry="6.2" stroke-width="1.3"/>
      <ellipse cx="127" cy="59" rx="3.4" ry="1.9" stroke-width="1.0"/>
      <!-- Dimension lines & ticks -->
      <line x1="62" y1="73" x2="86" y2="84" stroke-width="0.9" stroke-dasharray="2,2"/>
      <line x1="74" y1="58" x2="122" y2="70" stroke-width="0.9"/>
      <circle cx="98" cy="63" r="1.4" fill="#e6f9ff"/>
    </g>
    <!-- Corner brass thumbtacks -->
    {_rivet(45, 73, 1.8, "brass")}
    {_rivet(116, 36, 1.8, "brass")}
    {_rivet(161, 57, 1.8, "brass")}
    {_rivet(91, 94, 1.8, "brass")}

    <!-- Brass drafting set-square resting across lower blueprint edge -->
    <g>
      <polygon points="88,78 134,80 112,56" fill="url(#brass-lin)" fill-opacity="0.72"
               stroke="{INK_DARK}" stroke-width="1.7"/>
      <polygon points="101,75 123,76 112,64" fill="url(#blueprint-grad)" stroke="{INK_DARK}" stroke-width="1.2"/>
      <line x1="92" y1="77" x2="112" y2="59" stroke="{SPEC_IVORY}" stroke-width="1.0" opacity="0.75"/>
    </g>

    <!-- Bottom ledge pencil lip -->
    <polygon points="28,80 92,112 96,108 32,76" fill="url(#brass-horiz)" stroke="{INK_DARK}" stroke-width="1.6"/>
    """
    return _svg_doc(w, h, defs, body)


def build_samovar_set(w: int, h: int) -> str:
    """Victorian golden brass samovar with crown teapot, engraved tray & two porcelain cups."""
    defs = _shared_defs()
    body = f"""
    {_ground_shadow(80, 152, 66, 18, 0.72)}

    <!-- Chiseled circular brass serving tray (iso ellipse) -->
    <g>
      <ellipse cx="80" cy="148" rx="64" ry="20.5" fill="url(#brass-horiz)" stroke="{INK_DARK}" stroke-width="2.5"/>
      <ellipse cx="80" cy="143" rx="64" ry="20.5" fill="url(#brass-gold-rad)" stroke="{INK_DARK}" stroke-width="2.3"/>
      <ellipse cx="80" cy="143" rx="57" ry="17.2" fill="none" stroke="#85561f" stroke-width="1.3" opacity="0.7"/>
      <ellipse cx="80" cy="143" rx="48" ry="14.0" fill="none" stroke="#fff0b8" stroke-width="1.0" opacity="0.65"/>
      <!-- Beaded engraved dots along tray rim -->
      {''.join(
          f'<circle cx="{_f(80 + math.cos(math.radians(a)) * 60.5)}" '
          f'cy="{_f(143 + math.sin(math.radians(a)) * 18.8)}" r="1.4" fill="#fff0b8" opacity="0.75"/>'
          for a in range(0, 360, 20)
      )}
    </g>

    <!-- Victorian brass samovar centerpiece -->
    <g>
      <!-- Shadow pool on tray -->
      <ellipse cx="80" cy="136" rx="24" ry="7.2" fill="#4f2d0d" opacity="0.45"/>
      <!-- Stepped square/bell foot base -->
      <polygon points="61,134 99,134 103,140 57,140" fill="url(#brass-horiz)" stroke="{INK_DARK}" stroke-width="2.1"/>
      <path d="M 65 134 C 67 126 71 120 69 114 L 91 114 C 89 120 93 126 95 134 Z"
            fill="url(#brass-vert)" stroke="{INK_DARK}" stroke-width="2.2"/>
      <ellipse cx="80" cy="114" rx="12" ry="3.8" fill="url(#brass-horiz)" stroke="{INK_DARK}" stroke-width="1.6"/>
      <!-- Ornate scrolled mahogany-insulated side handles -->
      <path d="M 52 72 C 33 69 32 95 52 96" fill="none" stroke="{INK_DARK}" stroke-width="7.2"/>
      <path d="M 52 72 C 33 69 32 95 52 96" fill="none" stroke="url(#brass-gold-rad)" stroke-width="3.6"/>
      <path d="M 41 78 C 38 82 38 86 41 90" fill="none" stroke="#5b3119" stroke-width="4.4"/>

      <path d="M 108 72 C 127 69 128 95 108 96" fill="none" stroke="{INK_DARK}" stroke-width="7.2"/>
      <path d="M 108 72 C 127 69 128 95 108 96" fill="none" stroke="url(#brass-gold-rad)" stroke-width="3.6"/>
      <path d="M 119 78 C 122 82 122 86 119 90" fill="none" stroke="#5b3119" stroke-width="4.4"/>

      <!-- Main curved golden urn body -->
      <path d="M 55 60 C 46 78 51 108 67 115 L 93 115 C 109 108 114 78 105 60 Z"
            fill="url(#brass-vert)" stroke="{INK_DARK}" stroke-width="2.5"/>
      <!-- Specular curved highlight reflection -->
      <path d="M 65 65 C 58 80 61 100 69 109" fill="none" stroke="#fff8d6" stroke-width="4.8" opacity="0.65"/>
      <path d="M 74 64 C 70 79 71 98 76 110" fill="none" stroke="#ffffff" stroke-width="1.8" opacity="0.58"/>
      <!-- Fluted engraved belly ribs -->
      <ellipse cx="80" cy="61" rx="25" ry="7.2" fill="url(#brass-horiz)" stroke="{INK_DARK}" stroke-width="2.0"/>
      <path d="M 53 74 Q 80 83 107 74" fill="none" stroke="#7d4f1a" stroke-width="1.3" opacity="0.6"/>
      <path d="M 55 96 Q 80 105 105 96" fill="none" stroke="#7d4f1a" stroke-width="1.3" opacity="0.6"/>

      <!-- Front brass spigot tap -->
      <rect x="76" y="99" width="8" height="10" rx="2" fill="url(#brass-gold-rad)" stroke="{INK_DARK}" stroke-width="1.6"/>
      <path d="M 80 109 L 80 120 C 80 123 77 124 76 124" fill="none" stroke="{INK_DARK}" stroke-width="4.8"/>
      <path d="M 80 109 L 80 120 C 80 123 77 124 76 124" fill="none" stroke="url(#brass-gold-rad)" stroke-width="2.2"/>
      <!-- Little cross-key tap handle -->
      <line x1="74" y1="103" x2="86" y2="103" stroke="{INK_DARK}" stroke-width="3.0"/>
      <line x1="74" y1="103" x2="86" y2="103" stroke="#f7dc96" stroke-width="1.4"/>

      <!-- Crowned flue chimney & lid -->
      <path d="M 60 59 C 62 49 69 47 80 47 C 91 47 98 49 100 59" fill="url(#brass-gold-rad)" stroke="{INK_DARK}" stroke-width="2.1"/>
      <rect x="69" y="34" width="22" height="15" fill="url(#brass-vert)" stroke="{INK_DARK}" stroke-width="2.1"/>
      <ellipse cx="80" cy="34" rx="13.5" ry="4.4" fill="url(#brass-horiz)" stroke="{INK_DARK}" stroke-width="1.9"/>
      <!-- Miniature crown vents -->
      <line x1="74" y1="38" x2="74" y2="44" stroke="{INK_DARK}" stroke-width="1.7"/>
      <line x1="80" y1="38" x2="80" y2="44" stroke="{INK_DARK}" stroke-width="1.7"/>
      <line x1="86" y1="38" x2="86" y2="44" stroke="{INK_DARK}" stroke-width="1.7"/>

      <!-- Tiny porcelain warming teapot perched on crown -->
      <ellipse cx="80" cy="25" rx="12" ry="9.5" fill="url(#porcelain-grad)" stroke="{INK_DARK}" stroke-width="1.8"/>
      <path d="M 69 24 C 63 22 62 29 68 29" fill="none" stroke="{INK_DARK}" stroke-width="2.8"/>
      <path d="M 69 24 C 63 22 62 29 68 29" fill="none" stroke="url(#porcelain-grad)" stroke-width="1.3"/>
      <path d="M 91 25 C 97 22 97 29 91 29" fill="none" stroke="{INK_DARK}" stroke-width="2.8"/>
      <path d="M 91 25 C 97 22 97 29 91 29" fill="none" stroke="url(#porcelain-grad)" stroke-width="1.3"/>
      <ellipse cx="80" cy="17.5" rx="6.5" ry="2.5" fill="url(#porcelain-grad)" stroke="{INK_DARK}" stroke-width="1.4"/>
      <circle cx="80" cy="13.5" r="2.6" fill="url(#brass-gold-rad)" stroke="{INK_DARK}" stroke-width="1.2"/>
      <!-- Delicate cobalt stripe on teapot -->
      <path d="M 70 27 Q 80 31 90 27" fill="none" stroke="#3c6282" stroke-width="1.2" opacity="0.8"/>
      <!-- Soft rising tea steam -->
      <ellipse cx="63" cy="13" rx="6" ry="4.5" fill="url(#steam-grad)" opacity="0.48"/>
    </g>

    <!-- Front-left porcelain teacup & saucer -->
    <g transform="translate(46, 134)">
      <ellipse cx="0" cy="11" rx="14.5" ry="5.5" fill="url(#porcelain-grad)" stroke="{INK_DARK}" stroke-width="1.8"/>
      <ellipse cx="0" cy="10.2" rx="9" ry="3.2" fill="none" stroke="#3c6282" stroke-width="0.9" opacity="0.7"/>
      <path d="M -9 1 C -9 10 9 10 9 1 Z" fill="url(#porcelain-grad)" stroke="{INK_DARK}" stroke-width="1.7"/>
      <path d="M 9 2 C 14 2 14 8 8 8" fill="none" stroke="{INK_DARK}" stroke-width="2.2"/>
      <path d="M 9 2 C 14 2 14 8 8 8" fill="none" stroke="#f5ecda" stroke-width="1.0"/>
      <ellipse cx="0" cy="1" rx="9" ry="3.3" fill="#6b3b19" stroke="{INK_DARK}" stroke-width="1.4"/>
      <ellipse cx="-2.5" cy="0.5" rx="3.2" ry="1.0" fill="#d9a05b" opacity="0.5"/>
      <ellipse cx="0" cy="-7" rx="4.5" ry="3.2" fill="url(#steam-grad)" opacity="0.45"/>
    </g>

    <!-- Front-right porcelain teacup & saucer -->
    <g transform="translate(115, 136)">
      <ellipse cx="0" cy="10" rx="13.5" ry="5.1" fill="url(#porcelain-grad)" stroke="{INK_DARK}" stroke-width="1.8"/>
      <ellipse cx="0" cy="9.2" rx="8.5" ry="3.0" fill="none" stroke="#3c6282" stroke-width="0.9" opacity="0.7"/>
      <path d="M -8.5 1 C -8.5 9.5 8.5 9.5 8.5 1 Z" fill="url(#porcelain-grad)" stroke="{INK_DARK}" stroke-width="1.7"/>
      <path d="M 8.5 2 C 13 2 13 7.5 7.5 7.5" fill="none" stroke="{INK_DARK}" stroke-width="2.2"/>
      <path d="M 8.5 2 C 13 2 13 7.5 7.5 7.5" fill="none" stroke="#f5ecda" stroke-width="1.0"/>
      <ellipse cx="0" cy="1" rx="8.5" ry="3.1" fill="#6b3b19" stroke="{INK_DARK}" stroke-width="1.4"/>
      <ellipse cx="-2" cy="0.5" rx="3.0" ry="0.9" fill="#d9a05b" opacity="0.5"/>
    </g>
    """
    return _svg_doc(w, h, defs, body)


def _draw_bell_vacuum_tube(cx: float, base_y: float, radius: float, height: float, lit: float = 1.0) -> str:
    """Draw a tall Victorian glass bell-jar vacuum tube with filament glow & mesh grid."""
    top_y = base_y - height
    stem_top = top_y + radius
    parts = [
        # Outer warm radial glow aura
        f'<ellipse cx="{_f(cx)}" cy="{_f(base_y - height * 0.48)}" rx="{_f(radius * 2.15)}" '
        f'ry="{_f(height * 0.62)}" fill="url(#glow-amber)" opacity="{_f(0.45 * lit)}"/>',
        # Brass flanged base ring
        f'<ellipse cx="{_f(cx)}" cy="{_f(base_y + 4)}" rx="{_f(radius + 5.5)}" ry="8.5" '
        f'fill="url(#brass-horiz)" stroke="{INK_DARK}" stroke-width="2.2"/>',
        f'<rect x="{_f(cx - radius - 3)}" y="{_f(base_y - 10)}" width="{_f((radius + 3) * 2)}" '
        f'height="13" fill="url(#brass-vert)" stroke="{INK_DARK}" stroke-width="2.1"/>',
        f'<ellipse cx="{_f(cx)}" cy="{_f(base_y - 10)}" rx="{_f(radius + 3)}" ry="6.2" '
        f'fill="url(#brass-horiz)" stroke="{INK_DARK}" stroke-width="1.9"/>',
        # Dark interior backing inside glass
        f'<path d="M {_f(cx - radius)} {_f(base_y - 10)} L {_f(cx - radius)} {_f(stem_top)} '
        f'A {_f(radius)} {_f(radius)} 0 0 1 {_f(cx + radius)} {_f(stem_top)} '
        f'L {_f(cx + radius)} {_f(base_y - 10)} Z" fill="#2e1e12" opacity="0.72"/>',
        # Glowing core inside tube
        f'<ellipse cx="{_f(cx)}" cy="{_f(base_y - height * 0.46)}" rx="{_f(radius * 0.72)}" '
        f'ry="{_f(height * 0.34)}" fill="url(#glow-amber)" opacity="{_f(0.95 * lit)}"/>',
        # Internal metal anode mesh cage
        f'<rect x="{_f(cx - radius * 0.56)}" y="{_f(top_y + radius * 0.85)}" '
        f'width="{_f(radius * 1.12)}" height="{_f(height * 0.58)}" rx="3" '
        f'fill="none" stroke="#423226" stroke-width="1.6" opacity="0.75"/>',
        # Horizontal ceramic spacer discs
        f'<ellipse cx="{_f(cx)}" cy="{_f(top_y + radius * 0.92)}" rx="{_f(radius * 0.58)}" ry="3.2" '
        f'fill="#6b5c4d" stroke="{INK_DARK}" stroke-width="1.1"/>',
        # Mesh cross lines
        f'<line x1="{_f(cx - radius * 0.28)}" y1="{_f(top_y + radius * 0.92)}" '
        f'x2="{_f(cx - radius * 0.28)}" y2="{_f(base_y - 14)}" stroke="#38281c" stroke-width="1.0" opacity="0.65"/>',
        f'<line x1="{_f(cx + radius * 0.28)}" y1="{_f(top_y + radius * 0.92)}" '
        f'x2="{_f(cx + radius * 0.28)}" y2="{_f(base_y - 14)}" stroke="#38281c" stroke-width="1.0" opacity="0.65"/>',
        # Incandescent glowing filament spiral
        f'<path d="M {_f(cx - 5)} {_f(base_y - 13)} L {_f(cx - 5)} {_f(base_y - height * 0.30)} '
        f'C {_f(cx - 9)} {_f(base_y - height * 0.42)} {_f(cx + 9)} {_f(base_y - height * 0.46)} '
        f'{_f(cx)} {_f(base_y - height * 0.56)} '
        f'C {_f(cx - 8)} {_f(base_y - height * 0.64)} {_f(cx + 8)} {_f(base_y - height * 0.68)} '
        f'{_f(cx + 5)} {_f(base_y - height * 0.30)} L {_f(cx + 5)} {_f(base_y - 13)}" '
        f'fill="none" stroke="#ff9d24" stroke-width="3.4" opacity="{_f(0.88 * lit)}"/>',
        f'<path d="M {_f(cx - 3.5)} {_f(base_y - height * 0.32)} '
        f'C {_f(cx - 7)} {_f(base_y - height * 0.43)} {_f(cx + 7)} {_f(base_y - height * 0.47)} '
        f'{_f(cx)} {_f(base_y - height * 0.57)} '
        f'C {_f(cx - 6)} {_f(base_y - height * 0.64)} {_f(cx + 6)} {_f(base_y - height * 0.67)} '
        f'{_f(cx + 3.5)} {_f(base_y - height * 0.32)}" '
        f'fill="none" stroke="#fff9d6" stroke-width="1.8" opacity="{_f(0.95 * lit)}"/>',
        # Translucent glass dome envelope
        f'<path d="M {_f(cx - radius)} {_f(base_y - 10)} L {_f(cx - radius)} {_f(stem_top)} '
        f'A {_f(radius)} {_f(radius)} 0 0 1 {_f(cx + radius)} {_f(stem_top)} '
        f'L {_f(cx + radius)} {_f(base_y - 10)} Z" fill="url(#glass-vert)" stroke="{INK_DARK}" stroke-width="2.4"/>',
        # Brass top exhaust pip cap
        f'<path d="M {_f(cx - 6)} {_f(top_y + 1)} L {_f(cx - 3)} {_f(top_y - 7)} '
        f'L {_f(cx + 3)} {_f(top_y - 7)} L {_f(cx + 6)} {_f(top_y + 1)} Z" '
        f'fill="url(#brass-vert)" stroke="{INK_DARK}" stroke-width="1.6"/>',
        # Bright curved glass highlight
        f'<path d="M {_f(cx - radius + 5.5)} {_f(base_y - 20)} L {_f(cx - radius + 5.5)} {_f(stem_top + 2)} '
        f'A {_f(radius - 5.5)} {_f(radius - 5.5)} 0 0 1 {_f(cx - 4)} {_f(top_y + 8)}" '
        f'fill="none" stroke="#ffffff" stroke-width="3.0" opacity="0.62"/>',
        # Tiny base rivets
        _rivet(cx - radius + 2, base_y - 2, 1.8, "brass"),
        _rivet(cx, base_y + 1, 1.8, "brass"),
        _rivet(cx + radius - 2, base_y - 2, 1.8, "brass"),
    ]
    return "\n".join(parts)


def build_vacuum_tube_rack(w: int, h: int) -> str:
    """Trio of glowing incandescent vacuum tubes on riveted isometric brass & mahogany rack."""
    defs = _shared_defs()
    top = [(22, 128), (120, 82), (218, 128), (120, 174)]
    left = [(22, 128), (120, 174), (120, 200), (22, 154)]
    right = [(120, 174), (218, 128), (218, 154), (120, 200)]

    body = f"""
    {_ground_shadow(120, 177, 98, 25, 0.8)}

    <!-- Isometric riveted iron & mahogany rack console -->
    <polygon points="{_pts(left)}" fill="url(#mahog-lin)" stroke="{INK_DARK}" stroke-width="2.6"/>
    <polygon points="{_pts(right)}" fill="#3d2213" stroke="{INK_DARK}" stroke-width="2.6"/>
    <polygon points="{_pts(top)}" fill="url(#iron-horiz)" stroke="{INK_DARK}" stroke-width="2.5"/>
    <!-- Inner brass deck trim -->
    <polygon points="{_pts([(32, 128), (120, 88), (208, 128), (120, 167)])}"
             fill="none" stroke="url(#brass-horiz)" stroke-width="2.0"/>

    <!-- Front-left panel switches, vent louvers & copper jumper wire -->
    <polygon points="34,142 108,176 108,189 34,155" fill="url(#iron-lin)" stroke="{INK_DARK}" stroke-width="1.8"/>
    <!-- Pilot jewel lamps (emerald, amber, ruby) -->
    <circle cx="48" cy="153" r="4.2" fill="url(#glow-emerald)" stroke="{INK_DARK}" stroke-width="1.3"/>
    <circle cx="62" cy="159.5" r="4.2" fill="#ffc44d" stroke="{INK_DARK}" stroke-width="1.3"/>
    <circle cx="76" cy="166" r="4.2" fill="#e6533c" stroke="{INK_DARK}" stroke-width="1.3"/>
    <!-- Knife toggle switches -->
    <line x1="90" y1="176" x2="94" y2="165" stroke="{INK_DARK}" stroke-width="3.6"/>
    <line x1="90" y1="176" x2="94" y2="165" stroke="url(#brass-horiz)" stroke-width="1.8"/>
    <circle cx="94" cy="165" r="2.6" fill="url(#brass-rad)" stroke="{INK_DARK}" stroke-width="1.0"/>
    <!-- Side vent louvers on right face -->
    {''.join(
        f'<line x1="138" y1="{_f(172 + i * 5)}" x2="202" y2="{_f(142 + i * 5)}" '
        f'stroke="{INK_DARK}" stroke-width="2.2" opacity="0.65"/>'
        for i in range(4)
    )}
    <!-- Corner rivets -->
    {_rivet(29, 134, 2.0, "brass")}
    {_rivet(114, 174, 2.0, "brass")}
    {_rivet(211, 134, 2.0, "brass")}
    {_rivet(120, 92, 2.0, "brass")}

    <!-- Coiled copper jumper wire along front-left deck -->
    <path d="M 50 137 C 56 149 78 158 96 156 C 110 154 114 146 122 148"
          fill="none" stroke="{INK_DARK}" stroke-width="4.4"/>
    <path d="M 50 137 C 56 149 78 158 96 156 C 110 154 114 146 122 148"
          fill="none" stroke="url(#copper-horiz)" stroke-width="2.2"/>
    <!-- Three glowing bell vacuum tubes staggered in iso depth -->
    {_draw_bell_vacuum_tube(120, 114, 21.5, 92, lit=1.0)}
    {_draw_bell_vacuum_tube(74, 134, 19.5, 80, lit=0.92)}
    {_draw_bell_vacuum_tube(166, 134, 19.5, 82, lit=0.96)}
    """
    return _svg_doc(w, h, defs, body)


def build_gauge_console(w: int, h: int) -> str:
    """Isometric mahogany & brass control console with 3 dials, pilot lamps, levers & telegraph."""
    defs = _shared_defs() + """
    <clipPath id="clip-console-rskirt">
      <polygon points="132,150 236,104 236,126 132,172"/>
    </clipPath>
    """
    body = f"""
    {_ground_shadow(130, 154, 110, 24, 0.8)}

    <!-- Main cabinet back & sides -->
    <polygon points="36,54 128,12 224,54 224,96 132,138 36,96" fill="url(#mahog-lin)" stroke="{INK_DARK}" stroke-width="2.6"/>
    <!-- Back crest brass rail -->
    <polyline points="36,54 128,12 224,54" fill="none" stroke="url(#brass-horiz)" stroke-width="3.8"/>
    <polyline points="36,54 128,12 224,54" fill="none" stroke="{INK_DARK}" stroke-width="1.4"/>
    <!-- Upper fascia sloping back-right -->
    <polygon points="44,54 128,17 216,54 132,91" fill="#4f2d19" stroke="{INK_DARK}" stroke-width="2.1"/>
    <!-- Control desk lower step deck -->
    <polygon points="24,104 128,58 236,104 132,150" fill="url(#oak-top)" stroke="{INK_DARK}" stroke-width="2.5"/>
    <!-- Front-left cabinet skirt -->
    <polygon points="24,104 132,150 132,172 24,126" fill="url(#mahog-lin)" stroke="{INK_DARK}" stroke-width="2.5"/>
    <!-- Front-right cabinet skirt (with clipped hatching!) -->
    <polygon points="132,150 236,104 236,126 132,172" fill="#3a1e0e" stroke="{INK_DARK}" stroke-width="2.5"/>
    <g clip-path="url(#clip-console-rskirt)">
      {_hatch_lines(130, 102, 238, 174, step=6.5, slope=0.55, opacity=0.28, stroke_w=0.9)}
    </g>
    <!-- Framed maintenance cabinet doors & brass pull knobs -->
    <polygon points="42,119 112,149 112,160 42,130" fill="#522c17" stroke="{INK_DARK}" stroke-width="1.5"/>
    <circle cx="77" cy="141" r="2.2" fill="url(#brass-rad)" stroke="{INK_DARK}" stroke-width="0.9"/>
    <polygon points="150,150 218,120 218,130 150,160" fill="#2c160b" stroke="{INK_DARK}" stroke-width="1.5"/>
    <circle cx="184" cy="142" r="2.2" fill="url(#brass-rad)" stroke="{INK_DARK}" stroke-width="0.9"/>

    <!-- Upper instrument vertical dark iron backing plate -->
    <polygon points="46,56 128,22 212,56 212,92 132,126 46,92" fill="url(#iron-lin)" stroke="{INK_DARK}" stroke-width="2.2"/>
    <!-- Brass seam brackets -->
    {_rivet(32, 113, 2.0, "brass")}
    {_rivet(124, 154, 2.0, "brass")}
    {_rivet(140, 154, 2.0, "brass")}
    {_rivet(228, 113, 2.0, "brass")}

    <!-- Three ornate analog dials along upper fascia -->
    {_analog_dial(84, 62, 18.0, 12.6, draw_hands=True, hand_angle_deg=-118, green_zone=True, rivets=6, rivet_r=1.5)}
    {_analog_dial(129, 44, 19.5, 13.8, draw_hands=True, hand_angle_deg=-32, red_zone=True, rivets=6, rivet_r=1.5)}
    {_analog_dial(175, 62, 18.0, 12.6, draw_hands=True, hand_angle_deg=24, red_zone=True, rivets=6, rivet_r=1.5)}

    <!-- Pilot lamps (emerald, amber, ruby) under dials -->
    <circle cx="96" cy="84" r="5.5" fill="url(#glow-emerald)" opacity="0.72"/>
    <circle cx="96" cy="84" r="3.6" fill="#5ce082" stroke="{INK_DARK}" stroke-width="1.4"/>
    <circle cx="129" cy="72" r="5.5" fill="url(#glow-amber)" opacity="0.72"/>
    <circle cx="129" cy="72" r="3.6" fill="#ffbe47" stroke="{INK_DARK}" stroke-width="1.4"/>
    <circle cx="163" cy="84" r="5.5" fill="url(#glow-ruby)" opacity="0.72"/>
    <circle cx="163" cy="84" r="3.6" fill="#eb563d" stroke="{INK_DARK}" stroke-width="1.4"/>

    <!-- Three copper/brass throttle levers on flat deck -->
    <g>
      <polygon points="62,108 118,132 132,126 76,102" fill="url(#brass-horiz)" stroke="{INK_DARK}" stroke-width="1.6"/>
      <line x1="78" y1="108" x2="72" y2="92" stroke="{INK_DARK}" stroke-width="4.6"/>
      <line x1="78" y1="108" x2="72" y2="92" stroke="url(#copper-vert)" stroke-width="2.2"/>
      <circle cx="71" cy="90" r="4.6" fill="url(#valve-red)" stroke="{INK_DARK}" stroke-width="1.4"/>

      <line x1="97" y1="116" x2="99" y2="97" stroke="{INK_DARK}" stroke-width="4.6"/>
      <line x1="97" y1="116" x2="99" y2="97" stroke="url(#copper-vert)" stroke-width="2.2"/>
      <circle cx="99.5" cy="95" r="4.6" fill="url(#brass-rad)" stroke="{INK_DARK}" stroke-width="1.4"/>

      <line x1="116" y1="124" x2="122" y2="108" stroke="{INK_DARK}" stroke-width="4.6"/>
      <line x1="116" y1="124" x2="122" y2="108" stroke="url(#copper-vert)" stroke-width="2.2"/>
      <circle cx="123" cy="106" r="4.6" fill="url(#iron-lin)" stroke="{INK_DARK}" stroke-width="1.4"/>
    </g>

    <!-- Telegraph paper roll dispenser grounded on right iso deck -->
    <g>
      <ellipse cx="174" cy="116" rx="20" ry="7.5" fill="#2c170b" opacity="0.45"/>
      <polygon points="154,113 176,103 194,111 172,121" fill="url(#brass-horiz)" stroke="{INK_DARK}" stroke-width="1.8"/>
      <rect x="163" y="96" width="22" height="15" rx="2.5" fill="url(#brass-vert)" stroke="{INK_DARK}" stroke-width="1.8"/>
      <circle cx="174" cy="96" r="9.5" fill="url(#parchment-lin)" stroke="{INK_DARK}" stroke-width="1.8"/>
      <circle cx="174" cy="96" r="3.4" fill="url(#brass-rad)" stroke="{INK_DARK}" stroke-width="1.2"/>
      <!-- Curled parchment ticker tape draping over desk lip -->
      <path d="M 167 104 C 158 112 150 119 156 128 L 166 124 C 162 118 168 112 176 105 Z"
            fill="url(#parchment-lin)" stroke="{INK_DARK}" stroke-width="1.4"/>
      <circle cx="161" cy="118" r="1.0" fill="{INK_DARK}"/>
      <line x1="158" y1="122" x2="162" y2="120.5" stroke="{INK_DARK}" stroke-width="1.2"/>
    </g>
    """
    return _svg_doc(w, h, defs, body)


def build_clockwork_bot(w: int, h: int) -> str:
    """Charming domed brass clockwork automaton with amber optic eyes, chest dial & wind-up key."""
    defs = _shared_defs()
    body = f"""
    {_ground_shadow(55, 117, 29, 9.5, 0.8)}

    <!-- Brass wind-up key peeking behind right shoulder -->
    <g transform="translate(83, 72) rotate(12)">
      <rect x="-6" y="-2.5" width="10" height="5" rx="1.5" fill="url(#brass-horiz)" stroke="{INK_DARK}" stroke-width="1.6"/>
      <circle cx="8" cy="-6" r="6.0" fill="none" stroke="url(#brass-gold-rad)" stroke-width="3.6"/>
      <circle cx="8" cy="-6" r="7.5" fill="none" stroke="{INK_DARK}" stroke-width="1.5"/>
      <circle cx="8" cy="6" r="6.0" fill="none" stroke="url(#brass-gold-rad)" stroke-width="3.6"/>
      <circle cx="8" cy="6" r="7.5" fill="none" stroke="{INK_DARK}" stroke-width="1.5"/>
      <circle cx="5.5" cy="0" r="3.4" fill="url(#brass-rad)" stroke="{INK_DARK}" stroke-width="1.3"/>
    </g>

    <!-- Tesla coil antenna on top of dome -->
    <g>
      <path d="M 55 24 L 55 11" stroke="{INK_DARK}" stroke-width="4.4"/>
      <path d="M 55 24 L 55 11" stroke="url(#brass-vert)" stroke-width="2.0"/>
      <ellipse cx="55" cy="21" rx="6.5" ry="2.2" fill="url(#copper-horiz)" stroke="{INK_DARK}" stroke-width="1.2"/>
      <ellipse cx="55" cy="17" rx="5.2" ry="1.9" fill="url(#copper-horiz)" stroke="{INK_DARK}" stroke-width="1.2"/>
      <circle cx="55" cy="10" r="4.6" fill="url(#brass-gold-rad)" stroke="{INK_DARK}" stroke-width="1.6"/>
      <circle cx="53.6" cy="8.6" r="1.4" fill="{SPEC_IVORY}"/>
    </g>

    <!-- Stubby articulated legs & arched iron feet -->
    <g>
      <rect x="41" y="96" width="10" height="17" rx="3" fill="url(#iron-vert)" stroke="{INK_DARK}" stroke-width="2.0"/>
      <rect x="59" y="96" width="10" height="17" rx="3" fill="url(#iron-vert)" stroke="{INK_DARK}" stroke-width="2.0"/>
      <!-- Knee brass bolts -->
      {_rivet(46, 103, 2.2, "brass")}
      {_rivet(64, 103, 2.2, "brass")}
      <!-- Feet -->
      <path d="M 35 116 C 35 109 52 109 52 116 Z" fill="url(#copper-lin)" stroke="{INK_DARK}" stroke-width="2.0"/>
      <path d="M 57 116 C 57 109 75 109 75 116 Z" fill="url(#copper-lin)" stroke="{INK_DARK}" stroke-width="2.0"/>
    </g>

    <!-- Left articulated arm & pincer -->
    <g>
      <circle cx="29" cy="67" r="6.5" fill="url(#copper-rad)" stroke="{INK_DARK}" stroke-width="1.9"/>
      <path d="M 27 71 L 19 86" stroke="{INK_DARK}" stroke-width="7.2"/>
      <path d="M 27 71 L 19 86" stroke="url(#brass-vert)" stroke-width="3.6"/>
      <circle cx="19" cy="87" r="4.2" fill="url(#copper-rad)" stroke="{INK_DARK}" stroke-width="1.5"/>
      <path d="M 16 89 C 11 94 14 100 18 99" fill="none" stroke="{INK_DARK}" stroke-width="3.2"/>
      <path d="M 22 89 C 25 94 23 100 19 99" fill="none" stroke="{INK_DARK}" stroke-width="3.2"/>
    </g>

    <!-- Right articulated arm & pincer -->
    <g>
      <circle cx="80" cy="67" r="6.5" fill="url(#copper-rad)" stroke="{INK_DARK}" stroke-width="1.9"/>
      <path d="M 82 71 L 88 86" stroke="{INK_DARK}" stroke-width="7.2"/>
      <path d="M 82 71 L 88 86" stroke="url(#brass-vert)" stroke-width="3.6"/>
      <circle cx="88" cy="87" r="4.2" fill="url(#copper-rad)" stroke="{INK_DARK}" stroke-width="1.5"/>
      <path d="M 85 89 C 82 94 84 100 88 99" fill="none" stroke="{INK_DARK}" stroke-width="3.2"/>
      <path d="M 91 89 C 95 94 92 100 89 99" fill="none" stroke="{INK_DARK}" stroke-width="3.2"/>
    </g>

    <!-- Boxy riveted brass torso -->
    <g>
      <rect x="33" y="60" width="44" height="39" rx="8" fill="url(#brass-lin)" stroke="{INK_DARK}" stroke-width="2.5"/>
      <!-- Beveled front face plate -->
      <rect x="37" y="64" width="36" height="31" rx="5" fill="url(#brass-vert)" stroke="{INK_DARK}" stroke-width="1.4" opacity="0.88"/>
      <!-- Miniature chest dial -->
      {_analog_dial(55, 78, 10.5, 7.2, draw_hands=True, hand_angle_deg=-38, rivets=0, red_zone=True, stroke_w=1.6)}
      <!-- Tiny emerald belly lamp & rivets -->
      <circle cx="43" cy="91" r="2.2" fill="#5ce082" stroke="{INK_DARK}" stroke-width="0.9"/>
      <circle cx="67" cy="91" r="2.2" fill="#f58b38" stroke="{INK_DARK}" stroke-width="0.9"/>
      {_rivet(41, 68, 1.5, "copper")}
      {_rivet(69, 68, 1.5, "copper")}
    </g>

    <!-- Copper neck collar -->
    <rect x="40" y="54" width="30" height="7.5" rx="3" fill="url(#copper-horiz)" stroke="{INK_DARK}" stroke-width="2.0"/>

    <!-- Domed Victorian brass head -->
    <g>
      <path d="M 32 54 C 32 23 78 23 78 54 Z" fill="url(#brass-rad)" stroke="{INK_DARK}" stroke-width="2.6"/>
      <!-- Center vertical seam strip with rivets -->
      <line x1="55" y1="26" x2="55" y2="39" stroke="{INK_DARK}" stroke-width="1.6" opacity="0.6"/>
      {_rivet(55, 31, 1.4, "copper")}
      {_rivet(37, 50, 1.4, "copper")}
      {_rivet(73, 50, 1.4, "copper")}
      <!-- Head lower visor rim & cute riveted speaker grill mouth -->
      <rect x="30" y="51" width="50" height="5.5" rx="2.7" fill="url(#copper-horiz)" stroke="{INK_DARK}" stroke-width="1.9"/>
      <rect x="47" y="56.5" width="16" height="4.8" rx="2" fill="#2c1d14" stroke="{INK_DARK}" stroke-width="1.2"/>
      <line x1="51" y1="57" x2="51" y2="61" stroke="url(#brass-vert)" stroke-width="1.1"/>
      <line x1="55" y1="57" x2="55" y2="61" stroke="url(#brass-vert)" stroke-width="1.1"/>
      <line x1="59" y1="57" x2="59" y2="61" stroke="url(#brass-vert)" stroke-width="1.1"/>
      <!-- Warm specular dome highlight -->
      <path d="M 39 40 C 40 31 46 28 52 28" fill="none" stroke="{SPEC_IVORY}" stroke-width="2.6" opacity="0.68"/>
      <!-- Two warm glowing amber optic eyes -->
      <circle cx="45" cy="44" r="9.5" fill="url(#glow-amber)" opacity="0.52"/>
      <circle cx="65" cy="44" r="9.5" fill="url(#glow-amber)" opacity="0.52"/>
      <circle cx="45" cy="44" r="6.8" fill="url(#iron-lin)" stroke="{INK_DARK}" stroke-width="1.8"/>
      <circle cx="65" cy="44" r="6.8" fill="url(#iron-lin)" stroke="{INK_DARK}" stroke-width="1.8"/>
      <circle cx="45" cy="44" r="4.6" fill="#ffcf54" stroke="#a65214" stroke-width="0.9"/>
      <circle cx="65" cy="44" r="4.6" fill="#ffcf54" stroke="#a65214" stroke-width="0.9"/>
      <circle cx="43.3" cy="42.4" r="1.6" fill="#fffdf0"/>
      <circle cx="63.3" cy="42.4" r="1.6" fill="#fffdf0"/>
    </g>
    """
    return _svg_doc(w, h, defs, body)


def build_wall_clock_brass(w: int, h: int, *, draw_hands: bool = False) -> str:
    """Round ornate Victorian brass wall clock with Roman numerals (no static hands by default)."""
    defs = _shared_defs()
    cx, cy = 70.0, 74.0
    outer_r = 55.0
    inner_r = 42.0
    numerals = ["XII", "I", "II", "III", "IV", "V", "VI", "VII", "VIII", "IX", "X", "XI"]

    roman_els = []
    for idx, label in enumerate(numerals):
        ang = math.radians(idx * 30 - 90)
        nx = cx + math.cos(ang) * 29.8
        ny = cy + math.sin(ang) * 29.8 + 2.8
        roman_els.append(
            f'<text x="{_f(nx)}" y="{_f(ny)}" text-anchor="middle" '
            f'font-family="DejaVu Serif, Liberation Serif, serif" font-size="8.6" '
            f'font-weight="bold" fill="{INK_DARK}">{label}</text>'
        )

    ticks = []
    for i in range(60):
        ang = math.radians(i * 6 - 90)
        major = i % 5 == 0
        r_out = inner_r - 1.5
        r_in = r_out - (4.0 if major else 2.0)
        ticks.append(
            f'<line x1="{_f(cx + math.cos(ang) * r_in)}" y1="{_f(cy + math.sin(ang) * r_in)}" '
            f'x2="{_f(cx + math.cos(ang) * r_out)}" y2="{_f(cy + math.sin(ang) * r_out)}" '
            f'stroke="{INK_DARK}" stroke-width="{_f(1.5 if major else 0.7)}"/>'
        )

    hands_svg = ""
    if draw_hands:
        hands_svg = f"""
    <!-- Forged wrought-iron Breguet hands (10:10) -->
    <!-- Hour hand -->
    <g transform="rotate(-55 {_f(cx)} {_f(cy)})">
      <polygon points="68,80 72,80 71.5,54 70,47 68.5,54" fill="{INK_DARK}"/>
      <circle cx="70" cy="56" r="3.1" fill="none" stroke="{INK_DARK}" stroke-width="1.4"/>
    </g>
    <!-- Minute hand -->
    <g transform="rotate(60 {_f(cx)} {_f(cy)})">
      <polygon points="68.2,82 71.8,82 71.2,42 70,35 68.8,42" fill="{INK_DARK}"/>
      <circle cx="70" cy="45" r="2.6" fill="none" stroke="{INK_DARK}" stroke-width="1.3"/>
    </g>
    <!-- Delicate brass second hand -->
    <line x1="70" y1="86" x2="70" y2="36" stroke="#a64f21" stroke-width="1.1" transform="rotate(148 70 74)"/>"""

    body = f"""
    <!-- Mounting wall shadow -->
    <circle cx="{_f(cx + 2.5)}" cy="{_f(cy + 3.5)}" r="{_f(outer_r + 1.5)}" fill="#120905" opacity="0.45"/>

    <!-- Top hanging crown ring (comfortable margin inside 140x140) -->
    <rect x="64.5" y="13" width="11" height="9" rx="2.2" fill="url(#brass-vert)" stroke="{INK_DARK}" stroke-width="1.8"/>
    <circle cx="70" cy="11" r="4.8" fill="none" stroke="url(#brass-gold-rad)" stroke-width="2.8"/>
    <circle cx="70" cy="11" r="6.2" fill="none" stroke="{INK_DARK}" stroke-width="1.3"/>

    <!-- Stepped molded brass bezel -->
    <circle cx="{_f(cx)}" cy="{_f(cy)}" r="{_f(outer_r)}" fill="url(#brass-rad)" stroke="{INK_DARK}" stroke-width="2.7"/>
    <circle cx="{_f(cx)}" cy="{_f(cy)}" r="{_f(outer_r - 6.0)}" fill="none" stroke="{INK_DARK}" stroke-width="1.2" opacity="0.65"/>
    <circle cx="{_f(cx)}" cy="{_f(cy)}" r="{_f(inner_r + 2.5)}" fill="url(#iron-lin)" stroke="{INK_DARK}" stroke-width="1.6"/>
    {_rivet_ring(cx, cy, outer_r - 3.0, 12, r=1.9, mat="brass", phase=-math.pi / 2)}

    <!-- Aged ivory face & railroad minute track -->
    <circle cx="{_f(cx)}" cy="{_f(cy)}" r="{_f(inner_r)}" fill="url(#dial-face)" stroke="{INK_DARK}" stroke-width="1.4"/>
    <circle cx="{_f(cx)}" cy="{_f(cy)}" r="{_f(inner_r - 1.5)}" fill="none" stroke="{INK_DARK}" stroke-width="0.9"/>
    <circle cx="{_f(cx)}" cy="{_f(cy)}" r="{_f(inner_r - 5.5)}" fill="none" stroke="{INK_DARK}" stroke-width="0.7" opacity="0.65"/>
    <circle cx="{_f(cx)}" cy="{_f(cy)}" r="21.5" fill="none" stroke="{INK_SOFT}" stroke-width="0.8" opacity="0.45"/>
    {''.join(ticks)}
    {''.join(roman_els)}
    {hands_svg}
    <!-- Clean brass center rosette & pivot cap (live hands drawn by openspace_iso.py) -->
    <circle cx="{_f(cx)}" cy="{_f(cy)}" r="6.2" fill="none" stroke="#8a5a1f" stroke-width="1.0" opacity="0.55"/>
    <circle cx="{_f(cx)}" cy="{_f(cy)}" r="4.0" fill="url(#brass-rad)" stroke="{INK_DARK}" stroke-width="1.4"/>
    <circle cx="{_f(cx - 1.0)}" cy="{_f(cy - 1.0)}" r="1.2" fill="{SPEC_IVORY}"/>

    <!-- Curved glass cover reflection -->
    <path d="M 41 64 C 41 44 55 34 70 34" fill="none" stroke="#ffffff" stroke-width="3.4" opacity="0.42"/>
    <circle cx="94" cy="96" r="2.5" fill="#fff3cf" opacity="0.34"/>
    """
    return _svg_doc(w, h, defs, body)


# ---------------------------------------------------------------------------
# Category 3: Illustrated engraved steam puffs
# ---------------------------------------------------------------------------
def build_steam_puff_a(w: int, h: int) -> str:
    """Compact rising S-curl steam puff with feathered ivory-sepia shading & engraving arcs."""
    defs = _shared_defs()
    body = """
    <g>
      <!-- Base soft billow cloud (no hard bounding box) -->
      <circle cx="48" cy="94" r="20" fill="url(#steam-shade)" opacity="0.72"/>
      <circle cx="64" cy="70" r="28" fill="url(#steam-grad)" opacity="0.92"/>
      <circle cx="44" cy="64" r="21" fill="url(#steam-grad)" opacity="0.84"/>
      <circle cx="80" cy="52" r="26" fill="url(#steam-grad)" opacity="0.88"/>
      <circle cx="62" cy="38" r="24" fill="url(#steam-grad)" opacity="0.82"/>
      <!-- Soft trailing wisp -->
      <circle cx="52" cy="108" r="11" fill="url(#steam-grad)" opacity="0.62"/>
      <!-- Subtle warm sepia engraving contour arcs -->
      <path d="M 38 78 C 30 68 32 52 44 47" fill="none" stroke="#664b34" stroke-width="1.8" opacity="0.34"/>
      <path d="M 45 47 C 46 31 62 21 76 26" fill="none" stroke="#664b34" stroke-width="1.7" opacity="0.32"/>
      <path d="M 88 38 C 99 45 98 64 84 72" fill="none" stroke="#664b34" stroke-width="1.9" opacity="0.38"/>
      <path d="M 76 74 C 74 88 64 96 54 96" fill="none" stroke="#664b34" stroke-width="1.6" opacity="0.32"/>
      <!-- Inner wispy curl flourish -->
      <path d="M 55 72 C 56 61 68 58 72 65" fill="none" stroke="#856549" stroke-width="1.4" opacity="0.32"/>
      <path d="M 58 46 C 65 40 76 44 74 52" fill="none" stroke="#fffaf0" stroke-width="2.2" opacity="0.55"/>
    </g>
    """
    return _svg_doc(w, h, defs, body)


def build_steam_puff_b(w: int, h: int) -> str:
    """Broader drifting 5-lobe billowing steam cluster with engraved inner swirls."""
    defs = _shared_defs()
    body = """
    <g>
      <circle cx="34" cy="76" r="22" fill="url(#steam-shade)" opacity="0.68"/>
      <circle cx="58" cy="80" r="25" fill="url(#steam-shade)" opacity="0.72"/>
      <circle cx="48" cy="56" r="25" fill="url(#steam-grad)" opacity="0.90"/>
      <circle cx="76" cy="48" r="29" fill="url(#steam-grad)" opacity="0.92"/>
      <circle cx="96" cy="64" r="23" fill="url(#steam-grad)" opacity="0.80"/>
      <circle cx="74" cy="76" r="24" fill="url(#steam-grad)" opacity="0.84"/>
      <circle cx="28" cy="64" r="15" fill="url(#steam-grad)" opacity="0.64"/>
      <!-- Engraving contour highlights & broken sepia strokes -->
      <path d="M 24 72 C 20 58 31 44 45 43" fill="none" stroke="#664b34" stroke-width="1.7" opacity="0.32"/>
      <path d="M 52 38 C 64 22 86 24 95 40" fill="none" stroke="#664b34" stroke-width="1.8" opacity="0.34"/>
      <path d="M 103 52 C 115 62 110 79 94 82" fill="none" stroke="#664b34" stroke-width="1.9" opacity="0.36"/>
      <path d="M 86 87 C 74 96 54 96 42 86" fill="none" stroke="#664b34" stroke-width="1.6" opacity="0.32"/>
      <!-- Inner soft engraving curls -->
      <path d="M 46 65 C 50 56 62 56 65 64" fill="none" stroke="#856549" stroke-width="1.3" opacity="0.30"/>
      <path d="M 72 56 C 78 48 89 52 88 60" fill="none" stroke="#fffaf0" stroke-width="2.4" opacity="0.54"/>
    </g>
    """
    return _svg_doc(w, h, defs, body)


# ---------------------------------------------------------------------------
# Category 4: Bottom HUD mechanical bars (900x136) with exact live anchors
# ---------------------------------------------------------------------------
def build_hud_boiler_bar(w: int, h: int) -> str:
    """Horizontal riveted copper boiler HUD bar with empty left dial socket & sight window."""
    defs = _shared_defs() + """
    <clipPath id="clip-hud-drum">
      <rect x="166" y="30" width="598" height="76" rx="22"/>
    </clipPath>
    <clipPath id="clip-hud-sight">
      <rect x="240" y="52" width="470" height="32" rx="12"/>
    </clipPath>
    """
    dial_cx, dial_cy = 94.0, 68.0
    sight_x, sight_y, sight_w, sight_h = 240.0, 52.0, 470.0, 32.0

    # Brass collar straps along drum
    strap_xs = [212, 344, 476, 608, 728]
    straps_svg = []
    for sx in strap_xs:
        straps_svg.append(
            f'<rect x="{sx}" y="27" width="16" height="82" rx="3" '
            f'fill="url(#brass-horiz)" stroke="{INK_DARK}" stroke-width="2.2"/>'
        )
        for ry in (35, 48, 88, 101):
            straps_svg.append(_rivet(sx + 8, ry, 2.2, "brass"))

    # Sight glass vertical brass guard bars (bright enough to read over espresso cavity)
    guards = []
    for frac in (0.16, 0.33, 0.50, 0.67, 0.84):
        gx = sight_x + sight_w * frac
        guards.append(
            f'<line x1="{_f(gx)}" y1="{_f(sight_y + 1)}" x2="{_f(gx)}" y2="{_f(sight_y + sight_h - 1)}" '
            f'stroke="#1b120d" stroke-width="4.2" opacity="0.75"/>'
            f'<line x1="{_f(gx)}" y1="{_f(sight_y + 1)}" x2="{_f(gx)}" y2="{_f(sight_y + sight_h - 1)}" '
            f'stroke="url(#brass-vert)" stroke-width="2.6"/>'
        )

    body = f"""
    <!-- Soft bottom drop shadow under boiler assembly -->
    {_ground_shadow(468, 121, 396, 12, 0.55)}

    <!-- Cast-iron cradle support feet under boiler -->
    <g>
      <path d="M 244 103 L 236 121 L 284 121 L 276 103 Z" fill="url(#iron-vert)" stroke="{INK_DARK}" stroke-width="2.3"/>
      <path d="M 456 103 L 448 121 L 496 121 L 488 103 Z" fill="url(#iron-vert)" stroke="{INK_DARK}" stroke-width="2.3"/>
      <path d="M 664 103 L 656 121 L 704 121 L 696 103 Z" fill="url(#iron-vert)" stroke="{INK_DARK}" stroke-width="2.3"/>
      <rect x="230" y="117" width="60" height="7" rx="2" fill="url(#iron-horiz)" stroke="{INK_DARK}" stroke-width="1.8"/>
      <rect x="442" y="117" width="60" height="7" rx="2" fill="url(#iron-horiz)" stroke="{INK_DARK}" stroke-width="1.8"/>
      <rect x="650" y="117" width="60" height="7" rx="2" fill="url(#iron-horiz)" stroke="{INK_DARK}" stroke-width="1.8"/>
    </g>

    <!-- Upper pressure-relief steam domes on top of boiler -->
    <g>
      <path d="M 380 32 C 380 12 426 12 426 32 Z" fill="url(#copper-rad)" stroke="{INK_DARK}" stroke-width="2.3"/>
      <rect x="374" y="27" width="58" height="8" rx="2.5" fill="url(#brass-horiz)" stroke="{INK_DARK}" stroke-width="1.9"/>
      <rect x="398" y="8" width="10" height="10" rx="2" fill="url(#brass-vert)" stroke="{INK_DARK}" stroke-width="1.7"/>
      <circle cx="403" cy="8" r="3.4" fill="url(#brass-gold-rad)" stroke="{INK_DARK}" stroke-width="1.3"/>
      <!-- Secondary copper vent knob -->
      <rect x="628" y="19" width="18" height="13" rx="3" fill="url(#brass-vert)" stroke="{INK_DARK}" stroke-width="1.9"/>
      <ellipse cx="637" cy="18" rx="12" ry="4" fill="url(#copper-horiz)" stroke="{INK_DARK}" stroke-width="1.7"/>
    </g>

    <!-- Right-side tapered exhaust pipe, red valve & bolted end flange -->
    <g>
      <rect x="758" y="54" width="102" height="28" rx="3" fill="url(#copper-horiz)" stroke="{INK_DARK}" stroke-width="2.4"/>
      <rect x="756" y="47" width="14" height="42" rx="3" fill="url(#brass-horiz)" stroke="{INK_DARK}" stroke-width="2.1"/>
      <rect x="852" y="48" width="14" height="40" rx="3" fill="url(#brass-horiz)" stroke="{INK_DARK}" stroke-width="2.2"/>
      {_rivet(859, 55, 1.9, "brass")}
      {_rivet(859, 68, 1.9, "brass")}
      {_rivet(859, 81, 1.9, "brass")}
      <!-- Small red valve wheel above exhaust pipe -->
      <rect x="811" y="41" width="8" height="14" fill="url(#brass-vert)" stroke="{INK_DARK}" stroke-width="1.6"/>
      <ellipse cx="815" cy="39" rx="14" ry="6.2" fill="none" stroke="url(#valve-red)" stroke-width="4.6"/>
      <ellipse cx="815" cy="39" rx="16.2" ry="8.0" fill="none" stroke="{INK_DARK}" stroke-width="1.6"/>
      <ellipse cx="815" cy="39" rx="11.6" ry="4.4" fill="none" stroke="{INK_DARK}" stroke-width="1.2"/>
      <circle cx="815" cy="39" r="3.4" fill="url(#brass-rad)" stroke="{INK_DARK}" stroke-width="1.3"/>
    </g>

    <!-- Pipe collar joining left dial bezel into copper drum -->
    <rect x="135" y="53" width="38" height="30" rx="2" fill="url(#copper-horiz)" stroke="{INK_DARK}" stroke-width="2.4"/>
    <rect x="155" y="47" width="14" height="42" rx="3" fill="url(#brass-horiz)" stroke="{INK_DARK}" stroke-width="2.2"/>
    {_rivet(162, 55, 1.9, "brass")}
    {_rivet(162, 81, 1.9, "brass")}

    <!-- Main horizontal riveted copper boiler drum -->
    <rect x="166" y="30" width="598" height="76" rx="22" fill="url(#copper-horiz)"/>
    <g clip-path="url(#clip-hud-drum)">
      <!-- Upper brushed highlight sheen -->
      <rect x="164" y="39" width="602" height="12" fill="#ffdfb8" opacity="0.22"/>
      <!-- Engraved underside shading hatching -->
      {_hatch_lines(170, 86, 764, 108, step=9.0, slope=-0.55, opacity=0.22, stroke_w=1.0)}
      <!-- Domed endcap seam arcs -->
      <path d="M 192 28 C 204 54 204 82 192 108" fill="none" stroke="{INK_DARK}" stroke-width="2.0" opacity="0.7"/>
      <path d="M 738 28 C 726 54 726 82 738 108" fill="none" stroke="{INK_DARK}" stroke-width="2.0" opacity="0.7"/>
    </g>
    <rect x="166" y="30" width="598" height="76" rx="22" fill="none" stroke="{INK_DARK}" stroke-width="2.9"/>

    <!-- Brass collar straps -->
    {''.join(straps_svg)}

    <!-- Inset horizontal sight-glass level window (ready for animated fill in openspace_scene.py) -->
    <g>
      <rect x="{_f(sight_x - 7)}" y="{_f(sight_y - 7)}" width="{_f(sight_w + 14)}" height="{_f(sight_h + 14)}"
            rx="15" fill="url(#brass-horiz)" stroke="{INK_DARK}" stroke-width="2.5"/>
      <rect x="{_f(sight_x)}" y="{_f(sight_y)}" width="{_f(sight_w)}" height="{_f(sight_h)}"
            rx="10" fill="#1d120b" stroke="{INK_DARK}" stroke-width="2.0"/>
      <g clip-path="url(#clip-hud-sight)">
        <!-- Subtle warm resting amber ambient glow inside cavity -->
        <rect x="{_f(sight_x)}" y="{_f(sight_y)}" width="{_f(sight_w)}" height="{_f(sight_h)}"
              fill="url(#glow-amber-soft)" opacity="0.48"/>
        <rect x="{_f(sight_x)}" y="{_f(sight_y)}" width="{_f(sight_w)}" height="{_f(sight_h)}"
              fill="url(#glass-horiz)"/>
        <!-- Subtle curved glass reflection bar -->
        <rect x="{_f(sight_x + 12)}" y="{_f(sight_y + 5)}" width="{_f(sight_w - 24)}" height="5.5"
              rx="2.5" fill="#fff5d9" opacity="0.34"/>
      </g>
      {''.join(guards)}
      <!-- Frame corner rivets -->
      {_rivet(sight_x - 2, sight_y - 2, 1.7, "brass")}
      {_rivet(sight_x + sight_w + 2, sight_y - 2, 1.7, "brass")}
      {_rivet(sight_x - 2, sight_y + sight_h + 2, 1.7, "brass")}
      {_rivet(sight_x + sight_w + 2, sight_y + sight_h + 2, 1.7, "brass")}
    </g>

    <!-- Left ornate analog dial bezel (NO static needle -> animated live by openspace_scene.py) -->
    {_analog_dial(dial_cx, dial_cy, 50.0, 38.0, draw_hands=False, empty_socket=True, red_zone=True, rivets=12, rivet_r=2.1, crown=True, stroke_w=2.8)}
    """
    return _svg_doc(w, h, defs, body)


def build_hud_tube_bank(w: int, h: int) -> str:
    """Horizontal brass manifold with left empty dial socket & 5 vertical glass vacuum tubes."""
    defs = _shared_defs()
    dial_cx, dial_cy = 94.0, 68.0
    tube_xs = [265, 395, 525, 655, 785]
    tube_top = 18.0
    tube_bot = 86.0
    tube_r = 25.5

    tubes_svg = []
    for idx, tx in enumerate(tube_xs):
        stem_top = tube_top + tube_r
        tubes_svg.append(
            f"""
            <g id="hud-tube-{idx}">
              <!-- Soft neutral-warm ambient glow hint -->
              <ellipse cx="{tx}" cy="54" rx="42" ry="38" fill="url(#glow-amber-soft)" opacity="0.34"/>
              <!-- Brass jumper feed pipe between sockets -->
              <path d="M {tx - 36} 97 L {tx - 28} 97" stroke="{INK_DARK}" stroke-width="2.0" opacity="0.65"/>
              <!-- Dark tube cavity backing -->
              <path d="M {tx - tube_r} {tube_bot} L {tx - tube_r} {stem_top}
                       A {tube_r} {tube_r} 0 0 1 {tx + tube_r} {stem_top}
                       L {tx + tube_r} {tube_bot} Z"
                    fill="#261a12" opacity="0.78"/>
              <!-- Internal anode mesh cage -->
              <rect x="{tx - 14}" y="38" width="28" height="44" rx="3"
                    fill="none" stroke="#47372a" stroke-width="1.6" opacity="0.78"/>
              <line x1="{tx - 6}" y1="38" x2="{tx - 6}" y2="82" stroke="#36281e" stroke-width="1.0" opacity="0.65"/>
              <line x1="{tx + 6}" y1="38" x2="{tx + 6}" y2="82" stroke="#36281e" stroke-width="1.0" opacity="0.65"/>
              <ellipse cx="{tx}" cy="40" rx="14.5" ry="3.0" fill="#5e4e3f" stroke="{INK_DARK}" stroke-width="1.0"/>
              <!-- Unlit/low warm coiled filament wireframe (ready for live Cairo glow!) -->
              <path d="M {tx - 5} 82 L {tx - 5} 62
                       C {tx - 9} 52 {tx + 9} 49 {tx} 43
                       C {tx - 8} 48 {tx + 8} 54 {tx + 5} 62 L {tx + 5} 82"
                    fill="none" stroke="#a87032" stroke-width="2.5" opacity="0.78"/>
              <path d="M {tx - 3} 62 C {tx - 6} 53 {tx + 6} 50 {tx} 44"
                    fill="none" stroke="#f5d593" stroke-width="1.2" opacity="0.65"/>
              <!-- Glass bell dome envelope -->
              <path d="M {tx - tube_r} {tube_bot} L {tx - tube_r} {stem_top}
                       A {tube_r} {tube_r} 0 0 1 {tx + tube_r} {stem_top}
                       L {tx + tube_r} {tube_bot} Z"
                    fill="url(#glass-vert)" stroke="{INK_DARK}" stroke-width="2.5"/>
              <!-- Glass exhaust pip & tiny brass tip -->
              <path d="M {tx - 6.5} {tube_top + 1} L {tx - 3.2} {tube_top - 6.5}
                       L {tx + 3.2} {tube_top - 6.5} L {tx + 6.5} {tube_top + 1} Z"
                    fill="url(#brass-vert)" stroke="{INK_DARK}" stroke-width="1.6"/>
              <!-- Curved glass specular reflection -->
              <path d="M {tx - tube_r + 6} {tube_bot - 9} L {tx - tube_r + 6} {stem_top + 2}
                       A {tube_r - 6} {tube_r - 6} 0 0 1 {tx - 5} {tube_top + 7}"
                    fill="none" stroke="#ffffff" stroke-width="3.0" opacity="0.58"/>
              <circle cx="{tx + tube_r - 7.5}" cy="70" r="2.1" fill="#fff3cf" opacity="0.40"/>
              <!-- Tiered riveted brass socket base -->
              <rect x="{tx - tube_r - 4}" y="{tube_bot - 2}" width="{(tube_r + 4) * 2}" height="11" rx="3"
                    fill="url(#brass-horiz)" stroke="{INK_DARK}" stroke-width="2.1"/>
              <rect x="{tx - tube_r - 8}" y="{tube_bot + 7}" width="{(tube_r + 8) * 2}" height="10" rx="3"
                    fill="url(#copper-horiz)" stroke="{INK_DARK}" stroke-width="2.1"/>
              {_rivet(tx - tube_r + 1, tube_bot + 3.5, 1.8, "brass")}
              {_rivet(tx, tube_bot + 3.5, 1.8, "brass")}
              {_rivet(tx + tube_r - 1, tube_bot + 3.5, 1.8, "brass")}
              <!-- Small engraved brass badge plate on manifold -->
              <rect x="{tx - 16}" y="106" width="32" height="10" rx="2"
                    fill="url(#brass-horiz)" stroke="{INK_DARK}" stroke-width="1.4"/>
              {_rivet(tx - 12, 111, 1.2, "brass")}
              {_rivet(tx + 12, 111, 1.2, "brass")}
            </g>
            """
        )

    # Copper interconnect manifold pipes between adjacent sockets
    interconnects = []
    for a, b in zip(tube_xs, tube_xs[1:]):
        interconnects.append(
            f'<rect x="{a + 32}" y="91" width="{b - a - 64}" height="8" rx="2" '
            f'fill="url(#copper-horiz)" stroke="{INK_DARK}" stroke-width="1.8"/>'
        )
        mid = (a + b) / 2
        interconnects.append(
            f'<circle cx="{_f(mid)}" cy="111" r="4.0" fill="url(#brass-rad)" stroke="{INK_DARK}" stroke-width="1.4"/>'
        )

    body = f"""
    <!-- Soft bottom drop shadow under manifold bar -->
    {_ground_shadow(470, 125, 398, 10, 0.55)}

    <!-- Conduit coupling joining left dial to horizontal manifold -->
    <rect x="135" y="84" width="44" height="26" rx="2" fill="url(#copper-horiz)" stroke="{INK_DARK}" stroke-width="2.4"/>
    <rect x="148" y="80" width="12" height="34" rx="3" fill="url(#brass-horiz)" stroke="{INK_DARK}" stroke-width="2.0"/>
    {_rivet(154, 87, 1.5, "brass")}
    {_rivet(154, 107, 1.5, "brass")}

    <!-- Horizontal dark-iron & riveted brass manifold deck -->
    <rect x="164" y="96" width="698" height="28" rx="6" fill="url(#iron-horiz)" stroke="{INK_DARK}" stroke-width="2.7"/>
    <rect x="164" y="96" width="698" height="7.5" rx="3" fill="url(#brass-horiz)" stroke="{INK_DARK}" stroke-width="1.9"/>
    {_hatch_lines(170, 106, 858, 124, step=10.0, slope=-0.5, opacity=0.22, stroke_w=0.9)}
    <!-- End flange cap -->
    <rect x="854" y="90" width="14" height="39" rx="3" fill="url(#brass-horiz)" stroke="{INK_DARK}" stroke-width="2.2"/>
    {_rivet(861, 98, 1.8, "brass")}
    {_rivet(861, 110, 1.8, "brass")}
    {_rivet(861, 121, 1.8, "brass")}
    <!-- Left end flange rivets -->
    {_rivet(173, 111, 2.0, "iron")}
    {_rivet(186, 111, 2.0, "iron")}
    {_rivet(840, 111, 2.0, "iron")}

    <!-- Copper pipes connecting tube sockets -->
    {''.join(interconnects)}

    <!-- Bank of 5 vertical glass vacuum tubes -->
    {''.join(tubes_svg)}

    <!-- Left ornate analog dial bezel (NO static needle -> animated live by openspace_scene.py) -->
    {_analog_dial(dial_cx, dial_cy, 50.0, 38.0, draw_hands=False, empty_socket=True, red_zone=True, green_zone=True, rivets=12, rivet_r=2.1, crown=True, stroke_w=2.8)}
    """
    return _svg_doc(w, h, defs, body)


# ---------------------------------------------------------------------------
# Asset catalog & manifest metadata
# ---------------------------------------------------------------------------
ASSET_SPECS: list[AssetSpec] = [
    AssetSpec(
        "gear_brass_lg",
        256,
        256,
        "gear",
        build_gear_brass_lg,
        {
            "pivot": {"x": 128.0, "y": 128.0},
            "teeth": 12,
            "spokes": 6,
            "outer_radius": 116.0,
            "root_radius": 91.0,
            "bore_radius": 10.5,
            "material": "brass",
        },
    ),
    AssetSpec(
        "gear_brass_md",
        192,
        192,
        "gear",
        build_gear_brass_md,
        {
            "pivot": {"x": 96.0, "y": 96.0},
            "teeth": 10,
            "spokes": 5,
            "outer_radius": 86.0,
            "root_radius": 66.0,
            "bore_radius": 8.0,
            "material": "brass",
        },
    ),
    AssetSpec(
        "gear_copper_sm",
        128,
        128,
        "gear",
        build_gear_copper_sm,
        {
            "pivot": {"x": 64.0, "y": 64.0},
            "teeth": 8,
            "holes": 4,
            "outer_radius": 56.0,
            "root_radius": 41.0,
            "bore_radius": 6.2,
            "material": "copper",
        },
    ),
    AssetSpec(
        "gear_iron_dark",
        192,
        192,
        "gear",
        build_gear_iron_dark,
        {
            "pivot": {"x": 96.0, "y": 96.0},
            "teeth": 12,
            "spokes": 6,
            "outer_radius": 86.0,
            "root_radius": 65.0,
            "bore_radius": 8.5,
            "material": "iron",
        },
    ),
    AssetSpec(
        "boiler_furnace",
        220,
        280,
        "prop",
        build_boiler_furnace,
        {"anchor": {"x": 110.0, "y": 250.0}, "room_hints": ["dev_core", "context_ops"]},
    ),
    AssetSpec(
        "alembic_cluster",
        260,
        200,
        "prop",
        build_alembic_cluster,
        {"anchor": {"x": 136.0, "y": 165.0}, "room_hints": ["research_lab"]},
    ),
    AssetSpec(
        "armillary_sphere",
        160,
        200,
        "prop",
        build_armillary_sphere,
        {"anchor": {"x": 80.0, "y": 179.0}, "room_hints": ["ceo_office", "prompt_lab"]},
    ),
    AssetSpec(
        "drafting_easel",
        200,
        180,
        "prop",
        build_drafting_easel,
        {"anchor": {"x": 104.0, "y": 152.0}, "room_hints": ["prompt_lab"]},
    ),
    AssetSpec(
        "samovar_set",
        160,
        180,
        "prop",
        build_samovar_set,
        {"anchor": {"x": 80.0, "y": 152.0}, "room_hints": ["tea_terrace"]},
    ),
    AssetSpec(
        "vacuum_tube_rack",
        240,
        220,
        "prop",
        build_vacuum_tube_rack,
        {"anchor": {"x": 120.0, "y": 177.0}, "room_hints": ["review_arena"]},
    ),
    AssetSpec(
        "gauge_console",
        260,
        180,
        "prop",
        build_gauge_console,
        {"anchor": {"x": 130.0, "y": 152.0}, "room_hints": ["review_arena", "usage_obs"]},
    ),
    AssetSpec(
        "clockwork_bot",
        110,
        130,
        "prop",
        build_clockwork_bot,
        {"anchor": {"x": 55.0, "y": 117.0}, "room_hints": ["dev_core", "review_arena", "usage_obs"]},
    ),
    AssetSpec(
        "wall_clock_brass",
        140,
        140,
        "prop",
        build_wall_clock_brass,
        {
            "anchor": {"x": 70.0, "y": 74.0},
            "dial_center": {"x": 70.0, "y": 74.0},
            "dial_radius": 42.0,
            "room_hints": ["ceo_office"],
        },
    ),
    AssetSpec(
        "steam_puff_a",
        128,
        128,
        "effect",
        build_steam_puff_a,
        {"anchor": {"x": 52.0, "y": 108.0}},
    ),
    AssetSpec(
        "steam_puff_b",
        128,
        128,
        "effect",
        build_steam_puff_b,
        {"anchor": {"x": 64.0, "y": 82.0}},
    ),
    AssetSpec(
        "hud_boiler_bar",
        900,
        136,
        "hud",
        build_hud_boiler_bar,
        {
            "dial_center": {"x": 94.0, "y": 68.0},
            "dial_outer_radius": 50.0,
            "dial_inner_radius": 38.0,
            "dial_sweep_deg": {"start": -225.0, "end": 45.0},
            "sight_glass_rect": {"x": 240.0, "y": 52.0, "w": 470.0, "h": 32.0},
        },
    ),
    AssetSpec(
        "hud_tube_bank",
        900,
        136,
        "hud",
        build_hud_tube_bank,
        {
            "dial_center": {"x": 94.0, "y": 68.0},
            "dial_outer_radius": 50.0,
            "dial_inner_radius": 38.0,
            "dial_sweep_deg": {"start": -225.0, "end": 45.0},
            "tubes": [
                {
                    "index": i,
                    "role": role,
                    "center_x": float(tx),
                    "center_y": 52.0,
                    "bulb_top_y": 18.0,
                    "bulb_bottom_y": 86.0,
                    "bulb_radius": 25.5,
                    "glow_rx": 34.0,
                    "glow_ry": 38.0,
                    "base_y": 86.0,
                }
                for i, (tx, role) in enumerate(
                    zip(
                        [265, 395, 525, 655, 785],
                        ["gemini_5h", "gemini_7d", "third_party_5h", "third_party_7d", "cache_pct"],
                    )
                )
            ],
        },
    ),
]


# ---------------------------------------------------------------------------
# Rendering & CLI
# ---------------------------------------------------------------------------
def _render_svg_to_png(svg_path: Path, png_path: Path, width: int, height: int, rsvg_bin: str) -> None:
    """Rasterize an SVG file to an exact RGBA PNG atomically via rsvg-convert."""
    png_path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix=f".{png_path.name}.", suffix=".png", dir=png_path.parent)
    os.close(fd)
    try:
        subprocess.run(
            [
                rsvg_bin,
                "--width",
                str(width),
                "--height",
                str(height),
                "--format",
                "png",
                "--output",
                tmp_name,
                str(svg_path),
            ],
            check=True,
            timeout=30,
            capture_output=True,
            text=True,
        )
        os.chmod(tmp_name, 0o644)
        os.replace(tmp_name, png_path)
    except subprocess.CalledProcessError as exc:
        if os.path.exists(tmp_name):
            os.unlink(tmp_name)
        stderr = (exc.stderr or "").strip()
        raise RuntimeError(f"rsvg-convert failed for {svg_path.name}: {stderr}") from exc
    except Exception:
        if os.path.exists(tmp_name):
            os.unlink(tmp_name)
        raise


def _build_manifest(specs: list[AssetSpec], out_dir: Path, include_sizes: bool = True) -> dict[str, Any]:
    assets_map: dict[str, Any] = {}
    for spec in specs:
        png_path = out_dir / f"{spec.name}.png"
        entry: dict[str, Any] = {
            "file": f"{spec.name}.png",
            "svg": f"svg/{spec.name}.svg",
            "category": spec.category,
            "width": spec.width,
            "height": spec.height,
            "logical_width": spec.width / 2,
            "logical_height": spec.height / 2,
            "scale": 2,
            "coord_space": "png_px",
        }
        if include_sizes and png_path.exists():
            entry["bytes"] = png_path.stat().st_size
        entry.update(spec.metadata)
        assets_map[spec.name] = entry
    return {
        "schema_version": 1,
        "theme": "steampunk-mechanical-lab",
        "scale": 2,
        "coord_space": "png_px",
        "assets": assets_map,
    }


def _parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Build Steampunk IA SVG & 2x PNG assets.")
    parser.add_argument(
        "--output-dir",
        type=Path,
        default=DEFAULT_OUT_DIR,
        help=f"Target directory (default: {DEFAULT_OUT_DIR})",
    )
    parser.add_argument(
        "--only",
        nargs="+",
        metavar="NAME",
        help="Generate only the specified asset name(s).",
    )
    parser.add_argument(
        "--skip-render",
        action="store_true",
        help="Write SVG sources and manifest.json without calling rsvg-convert.",
    )
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = _parse_args(argv)
    out_dir: Path = args.output_dir.resolve()
    svg_dir = out_dir / "svg"

    selected = ASSET_SPECS
    if args.only:
        known = {spec.name: spec for spec in ASSET_SPECS}
        unknown = [name for name in args.only if name not in known]
        if unknown:
            print(f"Error: unknown asset(s): {', '.join(unknown)}", file=sys.stderr)
            return 2
        selected = [known[name] for name in args.only]

    rsvg_bin: str | None = None
    if not args.skip_render:
        rsvg_bin = shutil.which("rsvg-convert")
        if not rsvg_bin:
            print("Error: rsvg-convert not found in PATH.", file=sys.stderr)
            return 1

    out_dir.mkdir(parents=True, exist_ok=True)
    svg_dir.mkdir(parents=True, exist_ok=True)

    for spec in selected:
        svg_path = svg_dir / f"{spec.name}.svg"
        png_path = out_dir / f"{spec.name}.png"
        svg_content = spec.builder(spec.width, spec.height)
        _write_text_atomic(svg_path, svg_content)
        if rsvg_bin is not None:
            _render_svg_to_png(svg_path, png_path, spec.width, spec.height, rsvg_bin)
            size_kb = png_path.stat().st_size / 1024.0
            print(f"OK  {spec.name:20s}  {spec.width:3d}x{spec.height:<3d}  {size_kb:6.1f} KB")
        else:
            print(f"SVG {spec.name:20s}  {spec.width:3d}x{spec.height:<3d}")

    manifest_path = out_dir / "manifest.json"
    if args.only and manifest_path.exists():
        existing = json.loads(manifest_path.read_text(encoding="utf-8"))
        updated = _build_manifest(selected, out_dir, include_sizes=True)
        merged_assets = dict(existing.get("assets", {}))
        merged_assets.update(updated["assets"])
        existing["assets"] = merged_assets
        manifest = existing
    else:
        manifest = _build_manifest(ASSET_SPECS, out_dir, include_sizes=True)
    _write_text_atomic(manifest_path, json.dumps(manifest, indent=2, ensure_ascii=False) + "\n")
    print(f"Manifest written: {manifest_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
