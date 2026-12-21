"""Pure PyCairo steampunk isometric mechanical diorama engine for AGY OpenSpace HQ.

Zero dependencies on GTK, GLib, Pango, or telemetry — safe for headless unit tests
and cached static surface rendering. Loads 2x PNG assets via cairo.ImageSurface with
graceful fail-open fallback.
"""

from __future__ import annotations

import json
import math
from functools import lru_cache
from pathlib import Path
from typing import Any

# Exact 2:1 isometric projection
COS_X = 1.0
SIN_Y = 0.5

CANVAS_W = 1920
CANVAS_H = 1200

# Steampunk illustrated ink & metallic palette
INK_SEPIA = "#1b120d"
INK_RGB = (0.106, 0.071, 0.051)
BRASS_HI = "#f2cf84"
BRASS_MID = "#c89643"
BRASS_DARK = "#7d5824"
COPPER_HI = "#efb780"
COPPER_MID = "#b8683a"
COPPER_DARK = "#6b381e"
IRON_DARK = "#2d2622"
IRON_MID = "#4a403a"

ASSETS_DIR = Path(__file__).resolve().parent.parent / "assets" / "steampunk"

# 7 floating architectural dioramas (U, V, H, T, D, ax, ay, badge_rect strictly preserved)
ROOMS_ISO: dict[str, dict[str, Any]] = {
    "prompt_lab": {
        "U": 236.0, "V": 200.0, "H": 58.0, "T": 9.0, "D": 18.0,
        "ax": 310.0, "ay": 152.0,
        "floor_style": "planks_oak",
        "floor_a": "#b58354", "floor_b": "#9d6e44",
        "wall_style": "wainscot_brick",
        "wall_a": "#9f6e4b", "wall_b": "#85593c", "wall_cap": "#5a3d2a",
        "slab_l": "#664933", "slab_r": "#3e2b1d", "slab_lip": "#c89643",
        "trim": "#4e3322",
        "rug_kind": "rect", "rug": "#6f4432", "rug_border": "#d4a455",
        "accent": "#f2cf84",
        "badge_rect": (101, 85, 244, 117),
        "short_label": "Cadrage & Plans",
    },
    "ceo_office": {
        "U": 248.0, "V": 224.0, "H": 68.0, "T": 10.0, "D": 20.0,
        "ax": 948.0, "ay": 152.0,
        "floor_style": "planks_mahogany",
        "floor_a": "#8d583a", "floor_b": "#77472e",
        "wall_style": "boiserie_royal",
        "wall_a": "#86573b", "wall_b": "#6d442d", "wall_cap": "#4b2e1e",
        "slab_l": "#5b3b29", "slab_r": "#382217", "slab_lip": "#deb15c",
        "trim": "#43281b",
        "rug_kind": "rect", "rug": "#7b2d34", "rug_border": "#e5be67",
        "accent": "#f2cf84",
        "badge_rect": (714, 74, 872, 108),
        "short_label": "Direction CEO",
        "hero": True,
    },
    "research_lab": {
        "U": 200.0, "V": 236.0, "H": 58.0, "T": 9.0, "D": 18.0,
        "ax": 1610.0, "ay": 152.0,
        "floor_style": "planks_cedar",
        "floor_a": "#a4744e", "floor_b": "#8f6241",
        "wall_style": "brick_copper",
        "wall_a": "#8a533c", "wall_b": "#734230", "wall_cap": "#4d2c20",
        "slab_l": "#5c3f34", "slab_r": "#3a2620", "slab_lip": "#cf9458",
        "trim": "#4a2f24",
        "rug_kind": "rect", "rug": "#38565a", "rug_border": "#c9a45f",
        "accent": "#8bd0c2",
        "badge_rect": (1365, 85, 1525, 117),
        "short_label": "Études & Alchimie",
    },
    "dev_core": {
        "U": 388.0, "V": 200.0, "H": 60.0, "T": 9.0, "D": 18.0,
        "ax": 489.0, "ay": 509.0,
        "floor_style": "tiles_bronze",
        "floor_a": "#7c7064", "floor_b": "#695e53", "floor_zone": "#966d48",
        "wall_style": "stone_brass",
        "wall_a": "#7e6e5c", "wall_b": "#685a4a", "wall_cap": "#473c31",
        "slab_l": "#52463c", "slab_r": "#332b25", "slab_lip": "#c89643",
        "trim": "#3f352c",
        "rug_kind": "rect", "rug": "#4d3c32", "rug_border": "#c89643",
        "accent": "#efb780",
        "badge_rect": (280, 440, 424, 472),
        "short_label": "Atelier Mécanique",
    },
    "review_arena": {
        "U": 316.0, "V": 228.0, "H": 60.0, "T": 9.0, "D": 18.0,
        "ax": 1315.0, "ay": 520.0,
        "floor_style": "planks_birch",
        "floor_a": "#ac7e53", "floor_b": "#956943",
        "wall_style": "brick_warm",
        "wall_a": "#955b43", "wall_b": "#7d4b37", "wall_cap": "#523225",
        "slab_l": "#5e3e34", "slab_r": "#3b2620", "slab_lip": "#c89448",
        "trim": "#492f26",
        "rug_kind": "round", "rug": "#6f2f39", "rug_border": "#d9aa5d",
        "accent": "#e89872",
        "badge_rect": (1078, 451, 1236, 483),
        "short_label": "Essais & QA",
    },
    "context_ops": {
        "U": 220.0, "V": 200.0, "H": 56.0, "T": 9.0, "D": 18.0,
        "ax": 711.0, "ay": 918.0,
        "floor_style": "tiles_slate_brass",
        "floor_a": "#6e685e", "floor_b": "#5d574e", "floor_zone": "#8e6b4a",
        "wall_style": "stone_copper",
        "wall_a": "#736355", "wall_b": "#5e5044", "wall_cap": "#40352c",
        "slab_l": "#4e443b", "slab_r": "#312924", "slab_lip": "#c69952",
        "trim": "#3d332a",
        "rug_kind": "rect", "rug": "#38524d", "rug_border": "#c9a45f",
        "accent": "#8cc8b8",
        "badge_rect": (34, 906, 486, 934),
        "short_label": "Accumulateur Contexte",
    },
    "usage_obs": {
        "U": 200.0, "V": 220.0, "H": 56.0, "T": 9.0, "D": 18.0,
        "ax": 1209.0, "ay": 918.0,
        "floor_style": "planks_honey",
        "floor_a": "#b07f4f", "floor_b": "#996a3f",
        "wall_style": "wainscot_brass",
        "wall_a": "#846449", "wall_b": "#6e523b", "wall_cap": "#4a3626",
        "slab_l": "#5b412e", "slab_r": "#3a281c", "slab_lip": "#d5a352",
        "trim": "#483121",
        "rug_kind": "round", "rug": "#7d3d32", "rug_border": "#e2b562",
        "accent": "#f0b476",
        "badge_rect": (1434, 906, 1886, 934),
        "short_label": "Observatoire Tokens",
    },
}

ROOM_DRAW_ORDER = (
    "prompt_lab",
    "ceo_office",
    "research_lab",
    "dev_core",
    "review_arena",
    "context_ops",
    "usage_obs",
)

# Exact (room_id, u, v) anchor coordinates for all 14 agents (strictly preserved)
AGENT_ISO_POS: dict[str, tuple[str, float, float]] = {
    "prompt-refiner": ("prompt_lab", 54.0, 114.0),
    "scope-guardian": ("prompt_lab", 182.0, 114.0),
    "ceo": ("ceo_office", 124.0, 116.0),
    "systems-architect": ("research_lab", 118.0, 54.0),
    "scout-researcher": ("research_lab", 118.0, 182.0),
    "dev-builder": ("dev_core", 60.0, 116.0),
    "dev-ui": ("dev_core", 184.0, 116.0),
    "dev-ops": ("dev_core", 308.0, 116.0),
    "devil-advocate": ("review_arena", 74.0, 130.0),
    "qa-verifier": ("review_arena", 240.0, 130.0),
    "context-optimizer": ("context_ops", 58.0, 116.0),
    "memory-scribe": ("context_ops", 178.0, 116.0),
    "model-router": ("usage_obs", 116.0, 58.0),
    "usage-auditor": ("usage_obs", 116.0, 178.0),
}

# Horizontal HUD elements (x1, y1, x2, y2) — strictly preserved
ROOM_BADGES: dict[str, tuple[int, int, int, int]] = {
    rid: spec["badge_rect"] for rid, spec in ROOMS_ISO.items()
}
CONSOLE_RECTS: dict[str, tuple[int, int, int, int]] = {
    "context_ops": (34, 944, 486, 1076),
    "usage_obs": (1434, 944, 1886, 1076),
}
BOILER_HUD_RECT: tuple[int, int, int, int] = (34, 1082, 486, 1150)
TUBE_BANK_HUD_RECT: tuple[int, int, int, int] = (1434, 1082, 1886, 1150)
VERDICT_LEGEND_RECT: tuple[int, int, int, int] = (1460, 456, 1636, 514)

# Two-deck Tea & Steam Lounge ("Salon de Thé & Vapeur") left of dev_core
LOUNGE_DECK_TOP: dict[str, Any] = {
    "U": 116.0, "V": 116.0, "H": 46.0, "T": 6.0, "D": 14.0,
    "ax": 148.0, "ay": 494.0,
    "floor_style": "planks_oak",
    "floor_a": "#a9774b", "floor_b": "#94643c",
    "wall_style": "boiserie_royal",
    "wall_a": "#84583c", "wall_b": "#6c462e", "wall_cap": "#492f1e",
    "slab_l": "#5b3d28", "slab_r": "#3a2518", "slab_lip": "#d19d4e",
    "trim": "#472c1c",
    "accent": "#efb780",
}
LOUNGE_DECK_BOT: dict[str, Any] = {
    "U": 116.0, "V": 116.0, "H": 0.0, "T": 6.0, "D": 14.0,
    "ax": 148.0, "ay": 710.0,
    "floor_style": "planks_birch",
    "floor_a": "#a57449", "floor_b": "#90613b",
    "wall_style": "boiserie_royal",
    "wall_a": "#84583c", "wall_b": "#6c462e", "wall_cap": "#492f1e",
    "slab_l": "#573925", "slab_r": "#362216", "slab_lip": "#d19d4e",
    "trim": "#472c1c",
    "accent": "#f2cf84",
}
LOUNGE_BADGE_RECT: tuple[int, int, int, int] = (56, 404, 240, 434)
LOUNGE_DIRTY_RECT: tuple[int, int, int, int] = (16, 398, 259, 492)
LOUNGE_AGENT_SCALE = 0.66

# 14 lounge standing/chatting spots sorted by ascending y (painter's order)
LOUNGE_AGENT_POS: dict[str, tuple[float, float]] = {
    "scout-researcher": (184.0, 534.0),
    "scope-guardian": (118.0, 536.0),
    "ceo": (154.0, 548.0),
    "prompt-refiner": (82.0, 552.0),
    "memory-scribe": (202.0, 566.0),
    "systems-architect": (118.0, 574.0),
    "devil-advocate": (148.0, 740.0),
    "dev-ui": (108.0, 752.0),
    "context-optimizer": (188.0, 752.0),
    "dev-builder": (74.0, 768.0),
    "model-router": (222.0, 768.0),
    "dev-ops": (104.0, 790.0),
    "usage-auditor": (192.0, 790.0),
    "qa-verifier": (148.0, 800.0),
}

# Relay cabinet footprint in dev_core (keeps server_led_anchors exact)
DEV_RACK_SPEC = {"u0": 344.0, "v0": 12.0, "du": 32.0, "dv": 34.0, "dz": 54.0}

# Cartouche & halo dimensions (shared by renderer, hitboxes, dirty rects, and tests)
CARTOUCHE_W = 138
CARTOUCHE_H = 34
CARTOUCHE_DY1 = 22
CARTOUCHE_DY2 = 56
HALO_RADIUS = 68

# Animated rotating gear cluster & auxiliary gears (screen space, strictly inside safe bounds)
# Central trio pitch radii: lg(74)=29.9, md(48)=19.0 -> sum=48.9; sm(32)=12.1 -> sum=42.0
_ANIMATED_GEARS: tuple[dict[str, Any], ...] = (
    # Central interlocking brass/copper clockwork cluster in the dark void (below pipe hub)
    {"name": "gear_brass_lg", "cx": 976.0, "cy": 826.0, "diam": 74.0, "speed": 0.42, "phase": 0.0, "alpha": 0.96},
    {"name": "gear_brass_md", "cx": 930.8, "cy": 807.2, "diam": 48.0, "speed": -0.504, "phase": 0.31, "alpha": 0.95},
    {"name": "gear_copper_sm", "cx": 1014.8, "cy": 842.1, "diam": 32.0, "speed": -0.63, "phase": 0.22, "alpha": 0.94},
    # Interlocking workshop wall gears on dev_core back wall (well behind agent heads)
    {"name": "gear_brass_md", "cx": 612.0, "cy": 545.0, "diam": 38.0, "speed": 0.55, "phase": 0.0, "alpha": 0.88, "skew_y": 0.48, "scale_x": 0.86},
    {"name": "gear_copper_sm", "cx": 638.0, "cy": 572.0, "diam": 26.0, "speed": -0.69, "phase": 0.4, "alpha": 0.86, "skew_y": 0.48, "scale_x": 0.86},
    # Decorative gear mounted on solid mahogany wainscoting left of CEO arched window
    {"name": "gear_copper_sm", "cx": 976.0, "cy": 124.0, "diam": 24.0, "speed": -0.35, "phase": 0.1, "alpha": 0.88, "skew_y": 0.48, "scale_x": 0.86},
)

# Animated steam puffs rising directly from PNG chimneys, alembics, tube rack & valve hub
_ANIMATED_STEAM_SPOTS: tuple[dict[str, Any], ...] = (
    {"cx": 752.0, "cy": 559.0, "scale": 0.34, "alpha": 0.48, "phase": 0.0, "variant": "a"},   # dev_core boiler chimney
    {"cx": 834.0, "cy": 920.0, "scale": 0.28, "alpha": 0.42, "phase": 1.6, "variant": "b"},   # context_ops boiler chimney
    {"cx": 1562.0, "cy": 163.0, "scale": 0.24, "alpha": 0.36, "phase": 2.9, "variant": "a"},  # research_lab alembic flask
    {"cx": 1353.0, "cy": 519.0, "scale": 0.21, "alpha": 0.26, "phase": 4.1, "variant": "b"},  # review_arena tube rack
    {"cx": 982.0, "cy": 700.0, "scale": 0.24, "alpha": 0.28, "phase": 0.9, "variant": "a"},   # central pipe valve hub
)

# CEO wall clock exact screen placement
_CEO_CLOCK_POS = (1136.0, 202.0, 0.27)

# ---------------------------------------------------------------------------
# Color & steampunk asset loading helpers (fail-open, LRU cached)
# ---------------------------------------------------------------------------


@lru_cache(maxsize=1)
def _load_steampunk_manifest() -> dict[str, Any]:
    path = ASSETS_DIR / "manifest.json"
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return data.get("assets", {}) if isinstance(data, dict) else {}
    except (OSError, ValueError, TypeError):
        return {}


def get_steampunk_asset_meta(name: str) -> dict[str, Any]:
    meta = _load_steampunk_manifest().get(name)
    return meta if isinstance(meta, dict) else {}


def _safe_float(val: Any, default: float, min_val: float | None = None) -> float:
    if isinstance(val, bool) or val is None:
        return default
    try:
        f = float(val)
    except (TypeError, ValueError):
        return default
    if not math.isfinite(f):
        return default
    if min_val is not None and f < min_val:
        return default
    return f


_SURFACE_CACHE: dict[str, Any] = {}
_SURFACE_CACHE_MAX = 32


def load_steampunk_surface(name: str) -> Any:
    """Load a 2x RGBA PNG asset from assets/steampunk/ via cairo. Caches successes only."""
    import cairo

    cached = _SURFACE_CACHE.get(name)
    if cached is not None:
        return cached
    path = ASSETS_DIR / f"{name}.png"
    if not path.is_file():
        return None
    try:
        surf = cairo.ImageSurface.create_from_png(str(path))
    except Exception:
        return None
    if len(_SURFACE_CACHE) >= _SURFACE_CACHE_MAX:
        _SURFACE_CACHE.pop(next(iter(_SURFACE_CACHE)))
    _SURFACE_CACHE[name] = surf
    return surf


def draw_steampunk_prop(
    cr: Any,
    name: str,
    sx: float,
    sy: float,
    scale: float = 1.0,
    alpha: float = 1.0,
    shadow: bool = False,
    shadow_rx: float = 24.0,
    shadow_ry: float = 10.0,
    skew_y: float = 0.0,
    scale_x: float = 1.0,
    flip_x: bool = False,
) -> bool:
    """Draw a steampunk PNG prop anchored at its manifest anchor (sx, sy).

    Returns False silently when the asset is missing (fail-open).
    """
    import cairo

    surf = load_steampunk_surface(name)
    if surf is None:
        return False
    meta = get_steampunk_asset_meta(name)
    w = _safe_float(meta.get("width"), float(surf.get_width()), min_val=1.0)
    h = _safe_float(meta.get("height"), float(surf.get_height()), min_val=1.0)
    anc = meta.get("anchor")
    if isinstance(anc, dict):
        ax = _safe_float(anc.get("x"), w * 0.5)
        ay = _safe_float(anc.get("y"), h * 0.5)
    else:
        ax, ay = w * 0.5, h * 0.5

    if shadow:
        cr.save()
        cr.set_operator(cairo.OPERATOR_OVER)
        cr.translate(sx, sy + 2.0)
        cr.scale(1.0, max(0.2, shadow_ry / max(1.0, shadow_rx)))
        cr.new_path()
        cr.arc(0.0, 0.0, shadow_rx, 0.0, math.tau)
        set_rgb(cr, INK_RGB, 0.34 * alpha)
        cr.fill()
        cr.restore()

    cr.save()
    cr.set_operator(cairo.OPERATOR_OVER)
    cr.translate(sx, sy)
    if skew_y != 0.0:
        cr.transform(cairo.Matrix(1.0, skew_y, 0.0, 1.0, 0.0, 0.0))
    sx_eff = scale * scale_x * (-1.0 if flip_x else 1.0)
    cr.scale(sx_eff, scale)
    cr.translate(-ax, -ay)
    cr.set_source_surface(surf, 0.0, 0.0)
    cr.get_source().set_filter(cairo.FILTER_BILINEAR)
    if alpha >= 0.995:
        cr.paint()
    else:
        cr.paint_with_alpha(_clamp01(alpha))
    cr.restore()
    return True


def draw_iso_rotating_gear(
    cr: Any,
    name: str,
    cx: float,
    cy: float,
    diam: float,
    angle: float,
    alpha: float = 1.0,
    shadow: bool = True,
    skew_y: float = 0.0,
    scale_x: float = 1.0,
) -> bool:
    """Draw a rotating gear PNG around its manifest pivot with OPERATOR_OVER."""
    import cairo

    surf = load_steampunk_surface(name)
    if surf is None:
        return False
    meta = get_steampunk_asset_meta(name)
    w = _safe_float(meta.get("width"), float(surf.get_width()), min_val=1.0)
    h = _safe_float(meta.get("height"), float(surf.get_height()), min_val=1.0)
    piv = meta.get("pivot")
    px = _safe_float(piv.get("x"), w * 0.5) if isinstance(piv, dict) else w * 0.5
    py = _safe_float(piv.get("y"), h * 0.5) if isinstance(piv, dict) else h * 0.5
    sc = diam / max(1.0, max(w, h))

    if shadow:
        cr.save()
        cr.set_operator(cairo.OPERATOR_OVER)
        cr.translate(cx + 2.0, cy + 3.5)
        if skew_y != 0.0:
            cr.transform(cairo.Matrix(1.0, skew_y, 0.0, 1.0, 0.0, 0.0))
        cr.scale(scale_x, 1.0)
        cr.new_path()
        cr.arc(0.0, 0.0, diam * 0.44, 0.0, math.tau)
        set_rgb(cr, INK_RGB, 0.28 * alpha)
        cr.fill()
        cr.restore()

    cr.save()
    cr.set_operator(cairo.OPERATOR_OVER)
    cr.translate(cx, cy)
    if skew_y != 0.0:
        cr.transform(cairo.Matrix(1.0, skew_y, 0.0, 1.0, 0.0, 0.0))
    cr.scale(scale_x, 1.0)
    cr.rotate(angle)
    cr.scale(sc, sc)
    cr.translate(-px, -py)
    cr.set_source_surface(surf, 0.0, 0.0)
    cr.get_source().set_filter(cairo.FILTER_BILINEAR)
    if alpha >= 0.995:
        cr.paint()
    else:
        cr.paint_with_alpha(_clamp01(alpha))
    cr.restore()
    return True


def draw_iso_steam_puff(
    cr: Any,
    cx: float,
    cy: float,
    t: float,
    phase: float = 0.0,
    scale: float = 0.36,
    alpha: float = 0.45,
    variant: str = "a",
) -> None:
    """Draw a gentle rising pair of steam puffs using steam_puff_a/b PNG assets."""
    import cairo

    name_primary = "steam_puff_a" if variant == "a" else "steam_puff_b"
    name_secondary = "steam_puff_b" if variant == "a" else "steam_puff_a"
    cr.save()
    cr.set_operator(cairo.OPERATOR_OVER)
    for k, pname in enumerate((name_primary, name_secondary)):
        cyc = (t * 0.42 + phase + k * 0.52) % 1.0
        fade = math.sin(cyc * math.pi)
        if fade <= 0.04:
            continue
        lift = cyc * 24.0
        drift = math.sin(cyc * math.tau + phase * 1.3 + k) * 4.2
        sc = scale * (0.68 + cyc * 0.52)
        alp = alpha * fade * (0.95 if k == 0 else 0.72)
        drew = draw_steampunk_prop(
            cr, pname, cx + drift, cy - lift, scale=sc, alpha=alp, flip_x=(k == 1)
        )
        if not drew:
            # Tiny clean fallback puff if PNG is absent
            cr.new_path()
            set_rgba(cr, "#efe0c8", alp * 0.65)
            cr.arc(cx + drift, cy - lift - 8.0, 9.0 * sc * 2.0, 0.0, math.tau)
            cr.fill()
    cr.restore()


@lru_cache(maxsize=128)
def hex_rgb(value: str) -> tuple[float, float, float]:
    s = value.lstrip("#")
    return (int(s[0:2], 16) / 255.0, int(s[2:4], 16) / 255.0, int(s[4:6], 16) / 255.0)


def _clamp01(v: float) -> float:
    if isinstance(v, bool) or not isinstance(v, (int, float)):
        return 0.0
    f = float(v)
    if not math.isfinite(f):
        return 0.0
    return 0.0 if f < 0.0 else (1.0 if f > 1.0 else f)


def mix_rgb(a: tuple[float, float, float], b: tuple[float, float, float], f: float) -> tuple[float, float, float]:
    t = _clamp01(f)
    return (a[0] + (b[0] - a[0]) * t, a[1] + (b[1] - a[1]) * t, a[2] + (b[2] - a[2]) * t)


def shade_rgb(hex_color: str, factor: float, cool: float = 0.0) -> tuple[float, float, float]:
    r, g, b = hex_rgb(hex_color)
    base = (_clamp01(r * factor), _clamp01(g * factor), _clamp01(b * factor))
    if cool > 0.0:
        return mix_rgb(base, (0.14, 0.09, 0.07), cool)
    if cool < 0.0:
        return mix_rgb(base, (1.0, 0.90, 0.72), -cool)
    return base


def set_rgb(cr: Any, rgb: tuple[float, float, float], alpha: float = 1.0) -> None:
    cr.set_source_rgba(rgb[0], rgb[1], rgb[2], alpha)


def set_rgba(cr: Any, hex_color: str, alpha: float = 1.0) -> None:
    r, g, b = hex_rgb(hex_color)
    cr.set_source_rgba(r, g, b, alpha)


# ---------------------------------------------------------------------------
# Projection & geometry helpers
# ---------------------------------------------------------------------------


def proj(ax: float, ay: float, u: float, v: float, z: float = 0.0) -> tuple[float, float]:
    return (ax + (u - v) * COS_X, ay + (u + v) * SIN_Y - z)


def room_screen_anchor(room_id: str, u: float, v: float, z: float = 0.0) -> tuple[float, float]:
    sp = ROOMS_ISO[room_id]
    return proj(sp["ax"], sp["ay"], u, v, z)


def agent_anchor(agent_id: str) -> tuple[float, float]:
    rid, u, v = AGENT_ISO_POS[agent_id]
    return room_screen_anchor(rid, u, v, 0.0)


def agent_cartouche_rect(agent_id: str) -> tuple[int, int, int, int]:
    dx, dy = agent_anchor(agent_id)
    half = CARTOUCHE_W // 2
    return (int(round(dx - half)), int(round(dy + CARTOUCHE_DY1)), int(round(dx + half)), int(round(dy + CARTOUCHE_DY2)))


def agent_desk_rect(agent_id: str) -> tuple[int, int, int, int]:
    """Tight bounding box (x1, y1, x2, y2) of the agent's desk, oscilloscope, mug & front legs."""
    dx, dy = agent_anchor(agent_id)
    return (int(round(dx - 42)), int(round(dy - 16)), int(round(dx + 42)), int(round(dy + 17)))


def agent_dirty_box(agent_id: str, active: bool = False) -> tuple[int, int, int, int]:
    """Return (x, y, w, h) dirty rectangle covering character, desk, bubble, halo & cartouche."""
    dx, dy = agent_anchor(agent_id)
    if active:
        x1 = int(math.floor(dx - max(CARTOUCHE_W / 2.0 + 4.0, HALO_RADIUS + 2.0)))
        x2 = int(math.ceil(dx + max(CARTOUCHE_W / 2.0 + 4.0, HALO_RADIUS + 2.0)))
        y1 = int(math.floor(dy - max(82.0, HALO_RADIUS + 20.0)))
    else:
        x1 = int(math.floor(dx - (CARTOUCHE_W / 2.0 + 4.0)))
        x2 = int(math.ceil(dx + (CARTOUCHE_W / 2.0 + 4.0)))
        y1 = int(math.floor(dy - 78.0))
    y2 = int(math.ceil(dy + CARTOUCHE_DY2 + 5.0))
    return (x1, y1, x2 - x1, y2 - y1)


def lounge_dirty_box() -> tuple[int, int, int, int]:
    """Return (x, y, w, h) dirty rectangle covering the entire coffee break lounge."""
    return LOUNGE_DIRTY_RECT


def _deck_floor_poly(sp: dict[str, Any]) -> list[tuple[float, float]]:
    ax, ay, U, V = sp["ax"], sp["ay"], sp["U"], sp["V"]
    return [
        proj(ax, ay, 0.0, 0.0, 0.0),
        proj(ax, ay, U, 0.0, 0.0),
        proj(ax, ay, U, V, 0.0),
        proj(ax, ay, 0.0, V, 0.0),
    ]


def _point_in_deck_iso(sp: dict[str, Any], x: float, y: float, margin: float = 0.0) -> bool:
    rx = x - sp["ax"]
    ry = y - sp["ay"]
    u = ry + 0.5 * rx
    v = ry - 0.5 * rx
    return margin <= u <= sp["U"] - margin and margin <= v <= sp["V"] - margin


def room_floor_poly(room_id: str) -> list[tuple[float, float]]:
    return _deck_floor_poly(ROOMS_ISO[room_id])


def point_in_room_iso(room_id: str, x: float, y: float) -> bool:
    """Inverse 2:1 projection test on floor diamond (plus small slab margin)."""
    sp = ROOMS_ISO[room_id]
    rx = x - sp["ax"]
    ry = y - sp["ay"]
    u = ry + 0.5 * rx
    v = ry - 0.5 * rx
    return -4.0 <= u <= sp["U"] + 4.0 and -4.0 <= v <= sp["V"] + 4.0


def server_led_anchors() -> list[tuple[float, float, float, float, str, str]]:
    """Return animated warm vacuum-bulb LED positions on the dev_core brass relay cabinet."""
    sp = ROOMS_ISO["dev_core"]
    ax, ay = sp["ax"], sp["ay"]
    u0 = DEV_RACK_SPEC["u0"]
    v_front = DEV_RACK_SPEC["v0"] + DEV_RACK_SPEC["dv"]
    out = []
    warm_a = ("#f2cf84", "#efb780", "#8fd3a8", "#8bd0c2", "#f2cf84")
    warm_b = ("#efb780", "#f38ba8", "#f2cf84", "#efb780", "#8fd3a8")
    for i in range(5):
        z = 11.0 + i * 8.4
        x1, y1 = proj(ax, ay, u0 + 7.0, v_front, z)
        x2, y2 = proj(ax, ay, u0 + 13.0, v_front, z)
        out.append((x1, y1, x2, y2, warm_a[i], warm_b[i]))
    return out


def _clamp_dirty_box(x: float, y: float, w: float, h: float) -> tuple[int, int, int, int]:
    x1 = max(20, int(math.floor(x)))
    y1 = max(72, int(math.floor(y)))
    x2 = min(1900, int(math.ceil(x + w)))
    y2 = min(1160, int(math.ceil(y + h)))
    return (x1, y1, max(1, x2 - x1), max(1, y2 - y1))


def _steam_dirty_bounds(sp: dict[str, Any]) -> tuple[float, float, float, float]:
    """Return (x1, y1, x2, y2) covering max scale/lift/drift from steam_puff_a/b PNG anchor."""
    sc = _safe_float(sp.get("scale"), 0.30, min_val=0.05)
    cx = _safe_float(sp.get("cx"), 0.0)
    cy = _safe_float(sp.get("cy"), 0.0)
    top = 96.0 * sc * 1.2 + 24.0
    bot = 24.0 * sc * 1.2 + 4.0
    half_x = 76.0 * sc * 1.2 + 6.0
    return (cx - half_x, cy - top, cx + half_x, cy + bot)


def small_animated_boxes_iso() -> list[tuple[int, int, int, int]]:
    """Tight dirty rects for header dot, relay LEDs, console dots, rotating gears, steam & HUD FX."""
    boxes: list[tuple[int, int, int, int]] = [(42, 46, 422, 26)]
    leds = server_led_anchors()
    if leds:
        minx = min(min(a[0], a[2]) for a in leds) - 8
        maxx = max(max(a[0], a[2]) for a in leds) + 8
        miny = min(min(a[1], a[3]) for a in leds) - 8
        maxy = max(max(a[1], a[3]) for a in leds) + 8
        boxes.append((int(minx), int(miny), int(maxx - minx), int(maxy - miny)))
    cx1, cy1, cx2, _cy2 = CONSOLE_RECTS["context_ops"]
    boxes.append((cx2 - 34, cy1 + 4, 28, 28))
    ux1, uy1, ux2, _uy2 = CONSOLE_RECTS["usage_obs"]
    boxes.append((ux2 - 34, uy1 + 4, 28, 28))

    # Central interlocking rotating gear cluster
    boxes.append(_clamp_dirty_box(902, 778, 134, 90))
    # Workshop wall gears + CEO decorative wainscoting gear + CEO clock hands
    boxes.append(_clamp_dirty_box(588, 514, 70, 80))
    boxes.append(_clamp_dirty_box(956, 104, 40, 40))
    boxes.append(_clamp_dirty_box(1114, 180, 44, 44))
    # Exact steam puff boxes matched to PNG anchor height & drift
    for sp in _ANIMATED_STEAM_SPOTS:
        sx1, sy1, sx2, sy2 = _steam_dirty_bounds(sp)
        boxes.append(_clamp_dirty_box(sx1, sy1, sx2 - sx1, sy2 - sy1))
    # Tight HUD animated sub-rects (boiler dial + sight glass; tube bank dial + 5 bell jars)
    bm = get_steampunk_asset_meta("hud_boiler_bar")
    bw = _safe_float(bm.get("width"), 900.0, min_val=1.0)
    bh = _safe_float(bm.get("height"), 136.0, min_val=1.0)
    bx1, by1, bx2, by2 = BOILER_HUD_RECT
    bsc = min((bx2 - bx1) / bw, (by2 - by1) / bh)
    box_ox = bx1 + ((bx2 - bx1) - bw * bsc) * 0.5
    box_oy = by1 + ((by2 - by1) - bh * bsc) * 0.5
    bdc = bm.get("dial_center") if isinstance(bm.get("dial_center"), dict) else {}
    bdr = _safe_float(bm.get("dial_inner_radius"), 38.0, min_val=4.0) * bsc + 4.0
    bcx = box_ox + _safe_float(bdc.get("x"), 94.0) * bsc
    bcy = box_oy + _safe_float(bdc.get("y"), 68.0) * bsc
    boxes.append(_clamp_dirty_box(bcx - bdr, bcy - bdr, bdr * 2.0, bdr * 2.0))
    bsg = bm.get("sight_glass_rect") if isinstance(bm.get("sight_glass_rect"), dict) else {}
    sgx = box_ox + _safe_float(bsg.get("x"), 240.0) * bsc - 3.0
    sgy = box_oy + _safe_float(bsg.get("y"), 52.0) * bsc - 3.0
    sgw = _safe_float(bsg.get("w"), 470.0, min_val=1.0) * bsc + 6.0
    sgh = _safe_float(bsg.get("h"), 32.0, min_val=1.0) * bsc + 6.0
    boxes.append(_clamp_dirty_box(sgx, sgy, sgw, sgh))

    tm = get_steampunk_asset_meta("hud_tube_bank")
    tw = _safe_float(tm.get("width"), 900.0, min_val=1.0)
    th = _safe_float(tm.get("height"), 136.0, min_val=1.0)
    tx1, ty1, tx2, ty2 = TUBE_BANK_HUD_RECT
    tsc = min((tx2 - tx1) / tw, (ty2 - ty1) / th)
    tox = tx1 + ((tx2 - tx1) - tw * tsc) * 0.5
    toy = ty1 + ((ty2 - ty1) - th * tsc) * 0.5
    tdc = tm.get("dial_center") if isinstance(tm.get("dial_center"), dict) else {}
    tdr = _safe_float(tm.get("dial_inner_radius"), 38.0, min_val=4.0) * tsc + 4.0
    tcx = tox + _safe_float(tdc.get("x"), 94.0) * tsc
    tcy = toy + _safe_float(tdc.get("y"), 68.0) * tsc
    boxes.append(_clamp_dirty_box(tcx - tdr, tcy - tdr, tdr * 2.0, tdr * 2.0))
    tubes = tm.get("tubes") if isinstance(tm.get("tubes"), list) else []
    if tubes:
        t_x1 = min(tox + (_safe_float(tb.get("center_x"), 265.0) - _safe_float(tb.get("glow_rx"), 34.0, min_val=1.0)) * tsc for tb in tubes[:5] if isinstance(tb, dict)) - 2.0
        t_x2 = max(tox + (_safe_float(tb.get("center_x"), 265.0) + _safe_float(tb.get("glow_rx"), 34.0, min_val=1.0)) * tsc for tb in tubes[:5] if isinstance(tb, dict)) + 2.0
        t_y1 = min(toy + (_safe_float(tb.get("center_y"), 52.0) - _safe_float(tb.get("glow_ry"), 38.0, min_val=1.0)) * tsc for tb in tubes[:5] if isinstance(tb, dict)) - 2.0
        t_y2 = max(toy + (_safe_float(tb.get("center_y"), 52.0) + _safe_float(tb.get("glow_ry"), 38.0, min_val=1.0)) * tsc for tb in tubes[:5] if isinstance(tb, dict)) + 2.0
        boxes.append(_clamp_dirty_box(t_x1, t_y1, t_x2 - t_x1, t_y2 - t_y1))
    else:
        boxes.append(_clamp_dirty_box(tox + 114.0, toy + 6.0, 302.0, 44.0))
    return boxes


# ---------------------------------------------------------------------------
# Exterior dock points & clean cable routing (strictly preserved)
# ---------------------------------------------------------------------------


def room_docks(room_id: str) -> dict[str, tuple[float, float]]:
    sp = ROOMS_ISO[room_id]
    ax, ay, U, V, D = sp["ax"], sp["ay"], sp["U"], sp["V"], sp["D"]
    z_mid = -D * 0.35
    return {
        "north": proj(ax, ay, 0.0, 0.0, sp["H"]),
        "right": proj(ax, ay, U, V * 0.45, z_mid),
        "right_hi": proj(ax, ay, U, V * 0.12, z_mid),
        "left": proj(ax, ay, U * 0.45, V, z_mid),
        "left_hi": proj(ax, ay, U * 0.14, V, z_mid),
        "front": proj(ax, ay, U, V, z_mid),
        "front_l": proj(ax, ay, U * 0.80, V, z_mid),
        "front_r": proj(ax, ay, U, V * 0.80, z_mid),
        "top_r": proj(ax, ay, U * 0.72, 0.0, sp["H"] * 0.25),
        "top_l": proj(ax, ay, 0.0, V * 0.65, sp["H"] * 0.25),
    }


# Explicit architectural bezier curves for the 12 inter-room steam pipes
_EXPLICIT_LINK_CURVES: dict[tuple[str, str], tuple[tuple[float, float], tuple[float, float], tuple[float, float], tuple[float, float]]] = {
    ("prompt-refiner", "ceo"): ((546, 279), (602, 279), (668, 274), (724, 274)),
    ("ceo", "scout-researcher"): ((1196, 286), (1254, 286), (1316, 280), (1374, 280)),
    ("ceo", "systems-architect"): ((1196, 274), (1252, 260), (1316, 258), (1374, 266)),
    ("ceo", "dev-builder"): ((906, 362), (886, 468), (866, 560), (846, 688)),
    ("ceo", "dev-ui"): ((926, 372), (916, 488), (894, 594), (864, 704)),
    ("ceo", "dev-ops"): ((944, 382), (940, 506), (918, 622), (878, 714)),
    ("dev-builder", "devil-advocate"): ((878, 708), (948, 696), (1012, 668), (1088, 646)),
    ("dev-ui", "devil-advocate"): ((856, 720), (944, 714), (1018, 688), (1104, 664)),
    ("dev-ops", "qa-verifier"): ((832, 734), (948, 744), (1036, 714), (1132, 684)),
    ("ceo", "context-optimizer"): ((958, 392), (962, 608), (962, 822), (930, 1026)),
    ("ceo", "usage-auditor"): ((990, 392), (1004, 608), (1006, 824), (990, 1026)),
    ("model-router", "ceo"): ((1004, 1020), (1024, 822), (1024, 610), (1006, 386)),
}


def link_bezier(
    src_id: str, dst_id: str, idx: int = 0
) -> tuple[tuple[float, float], tuple[float, float], tuple[float, float], tuple[float, float]] | None:
    if src_id not in AGENT_ISO_POS or dst_id not in AGENT_ISO_POS:
        return None
    s_room, _, _ = AGENT_ISO_POS[src_id]
    d_room, _, _ = AGENT_ISO_POS[dst_id]

    if s_room == d_room:
        x1, y1 = agent_anchor(src_id)
        x2, y2 = agent_anchor(dst_id)
        p0 = (x1, y1 - 8.0)
        p3 = (x2, y2 - 8.0)
        lift = -34.0 if idx % 2 == 0 else -22.0
        mx = (x1 + x2) * 0.5
        return (p0, (mx - 12.0, y1 + lift), (mx + 12.0, y2 + lift), p3)

    if (src_id, dst_id) in _EXPLICIT_LINK_CURVES:
        return _EXPLICIT_LINK_CURVES[(src_id, dst_id)]
    if (dst_id, src_id) in _EXPLICIT_LINK_CURVES:
        a, b, c, d = _EXPLICIT_LINK_CURVES[(dst_id, src_id)]
        off = 8.0 if idx % 2 == 0 else -8.0
        return (d, (c[0] + off, c[1]), (b[0] + off, b[1]), a)

    sd = room_docks(s_room)
    dd = room_docks(d_room)

    def _ok(pt: tuple[float, float]) -> bool:
        return not (pt[1] > 880 and (pt[0] < 495 or pt[0] > 1425))

    s_pts = [p for p in sd.values() if _ok(p)]
    d_pts = [p for p in dd.values() if _ok(p)]
    best = min(
        ((p, q) for p in s_pts for q in d_pts),
        key=lambda pq: (pq[0][0] - pq[1][0]) ** 2 + (pq[0][1] - pq[1][1]) ** 2,
    )
    p0, p3 = best
    row_s = 0 if s_room in ("prompt_lab", "ceo_office", "research_lab") else (1 if s_room in ("dev_core", "review_arena") else 2)
    row_d = 0 if d_room in ("prompt_lab", "ceo_office", "research_lab") else (1 if d_room in ("dev_core", "review_arena") else 2)
    corridor_x = 955.0 + float((idx * 23) % 70)

    def _curve_hits_blocked(
        c: tuple[tuple[float, float], tuple[float, float], tuple[float, float], tuple[float, float]],
    ) -> bool:
        blocked = [ROOM_BADGES["review_arena"], *CONSOLE_RECTS.values()]
        for st in range(1, 24):
            px, py = eval_bezier(c, st / 24.0)
            for x1, y1, x2, y2 in blocked:
                if (x1 - 4.0) <= px <= (x2 + 4.0) and (y1 - 4.0) <= py <= (y2 + 4.0):
                    return True
        return False

    if (
        abs(row_s - row_d) >= 2
        or ({"research_lab", "dev_core"} == {s_room, d_room})
        or ({"research_lab", "context_ops"} == {s_room, d_room})
        or ({"research_lab", "usage_obs"} == {s_room, d_room})
    ):
        cand = (p0, (corridor_x, min(430.0, p0[1] + 55.0)), (corridor_x, max(495.0, (p0[1] + p3[1]) * 0.52)), p3)
        if _curve_hits_blocked(cand):
            for c1, c2 in (
                ((corridor_x - 30.0, 360.0), (corridor_x, 515.0)),
                ((860.0, 340.0), (960.0, 540.0)),
                ((p0[0], 410.0), (960.0, 425.0)),
                ((1250.0, 395.0), (960.0, 525.0)),
            ):
                alt = (p0, c1, c2, p3)
                if not _curve_hits_blocked(alt):
                    cand = alt
                    break
        return cand

    mx = (p0[0] + p3[0]) * 0.5
    my = (p0[1] + p3[1]) * 0.5 - (24.0 if idx % 2 == 0 else 10.0)
    cand = (p0, (mx, (p0[1] + my) * 0.5), (mx, (p3[1] + my) * 0.5), p3)
    if _curve_hits_blocked(cand):
        cand = (p0, (corridor_x, (p0[1] * 2.0 + p3[1]) / 3.0), (corridor_x, (p0[1] + p3[1] * 2.0) / 3.0), p3)
    return cand


def eval_bezier(
    curve: tuple[tuple[float, float], tuple[float, float], tuple[float, float], tuple[float, float]],
    u: float,
) -> tuple[float, float]:
    (x0, y0), (x1, y1), (x2, y2), (x3, y3) = curve
    iu = 1.0 - u
    return (
        iu**3 * x0 + 3 * iu**2 * u * x1 + 3 * iu * u**2 * x2 + u**3 * x3,
        iu**3 * y0 + 3 * iu**2 * u * y1 + 3 * iu * u**2 * y2 + u**3 * y3,
    )


# ---------------------------------------------------------------------------
# PyCairo primitive builders with sepia ink outlines
# ---------------------------------------------------------------------------


def poly(cr: Any, pts: list[tuple[float, float]]) -> None:
    if not pts:
        return
    cr.new_path()
    cr.move_to(pts[0][0], pts[0][1])
    for px, py in pts[1:]:
        cr.line_to(px, py)
    cr.close_path()


def _fill_poly(cr: Any, pts: list[tuple[float, float]], rgb: tuple[float, float, float], alpha: float = 1.0) -> None:
    poly(cr, pts)
    set_rgb(cr, rgb, alpha)
    cr.fill()


def _stroke_poly(cr: Any, pts: list[tuple[float, float]], rgb: tuple[float, float, float], alpha: float = 1.0, lw: float = 1.0) -> None:
    poly(cr, pts)
    set_rgb(cr, rgb, alpha)
    cr.set_line_width(lw)
    cr.set_line_join(1)  # ROUND
    cr.stroke()


def _iso_ellipse_pts(ax: float, ay: float, cu: float, cv: float, rx_iso: float, ry_iso: float, z: float = 0.0, steps: int = 28) -> list[tuple[float, float]]:
    cx, cy = proj(ax, ay, cu, cv, z)
    return [(cx + math.cos(i * math.tau / steps) * rx_iso, cy + math.sin(i * math.tau / steps) * ry_iso) for i in range(steps)]


def _iso_box(
    cr: Any,
    ax: float, ay: float,
    u0: float, v0: float, z0: float,
    du: float, dv: float, dz: float,
    top: str | tuple[float, float, float],
    left: str | tuple[float, float, float] | None = None,
    right: str | tuple[float, float, float] | None = None,
    edge_hi: float = 0.16,
    outline_alpha: float = 0.72,
    lw: float = 0.95,
) -> None:
    top_rgb = hex_rgb(top) if isinstance(top, str) else top
    if left is None:
        left_rgb = shade_rgb(top, 0.80, cool=-0.03) if isinstance(top, str) else mix_rgb(top_rgb, INK_RGB, 0.24)
    else:
        left_rgb = hex_rgb(left) if isinstance(left, str) else left
    if right is None:
        right_rgb = shade_rgb(top, 0.62, cool=0.14) if isinstance(top, str) else mix_rgb(top_rgb, INK_RGB, 0.42)
    else:
        right_rgb = hex_rgb(right) if isinstance(right, str) else right

    u1, v1, z1 = u0 + du, v0 + dv, z0 + dz
    p_l = [proj(ax, ay, u0, v1, z0), proj(ax, ay, u1, v1, z0), proj(ax, ay, u1, v1, z1), proj(ax, ay, u0, v1, z1)]
    p_r = [proj(ax, ay, u1, v0, z0), proj(ax, ay, u1, v1, z0), proj(ax, ay, u1, v1, z1), proj(ax, ay, u1, v0, z1)]
    p_t = [proj(ax, ay, u0, v0, z1), proj(ax, ay, u1, v0, z1), proj(ax, ay, u1, v1, z1), proj(ax, ay, u0, v1, z1)]

    _fill_poly(cr, p_l, left_rgb)
    _fill_poly(cr, p_r, right_rgb)
    _fill_poly(cr, p_t, top_rgb)

    if outline_alpha > 0.0:
        _stroke_poly(cr, p_l, INK_RGB, outline_alpha, lw)
        _stroke_poly(cr, p_r, INK_RGB, outline_alpha, lw)
        _stroke_poly(cr, p_t, INK_RGB, outline_alpha * 0.90, lw)

    if edge_hi > 0.0:
        cr.save()
        cr.set_line_width(0.85)
        set_rgba(cr, "#f5dfa8", edge_hi)
        a0 = proj(ax, ay, u0, v1, z1)
        a1 = proj(ax, ay, u1, v1, z1)
        a2 = proj(ax, ay, u1, v0, z1)
        cr.move_to(a0[0], a0[1])
        cr.line_to(a1[0], a1[1])
        cr.line_to(a2[0], a2[1])
        cr.stroke()
        cr.restore()


def _iso_contact_shadow(cr: Any, ax: float, ay: float, u0: float, v0: float, du: float, dv: float, alpha: float = 0.28, expand: float = 3.0) -> None:
    pts = [
        proj(ax, ay, u0 - expand * 0.4, v0 - expand * 0.4, 0.0),
        proj(ax, ay, u0 + du + expand, v0 - expand * 0.3, 0.0),
        proj(ax, ay, u0 + du + expand * 1.1, v0 + dv + expand * 0.85, 0.0),
        proj(ax, ay, u0 - expand * 0.3, v0 + dv + expand * 0.95, 0.0),
    ]
    _fill_poly(cr, pts, INK_RGB, alpha)


def _iso_cylinder(
    cr: Any,
    ax: float, ay: float,
    cu: float, cv: float, z0: float,
    rx: float, ry: float, h: float,
    top: str, side_l: str | None = None, side_r: str | None = None,
    steps: int = 24,
) -> None:
    import cairo

    cx, cy_b = proj(ax, ay, cu, cv, z0)
    cy_t = cy_b - h
    t_rgb = hex_rgb(top)
    l_rgb = hex_rgb(side_l) if side_l else shade_rgb(top, 0.82, cool=-0.03)
    r_rgb = hex_rgb(side_r) if side_r else shade_rgb(top, 0.62, cool=0.14)

    cr.new_path()
    cr.move_to(cx - rx, cy_t)
    for i in range(steps // 2 + 1):
        ang = math.pi - i * (math.pi / (steps // 2))
        cr.line_to(cx + math.cos(ang) * rx, cy_t + math.sin(ang) * ry)
    cr.line_to(cx + rx, cy_b)
    for i in range(steps // 2 + 1):
        ang = i * (math.pi / (steps // 2))
        cr.line_to(cx + math.cos(ang) * rx, cy_b + math.sin(ang) * ry)
    cr.close_path()
    grad = cairo.LinearGradient(cx - rx, cy_t, cx + rx, cy_t)
    grad.add_color_stop_rgb(0.0, *l_rgb)
    grad.add_color_stop_rgb(0.50, *mix_rgb(l_rgb, r_rgb, 0.30))
    grad.add_color_stop_rgb(1.0, *r_rgb)
    cr.set_source(grad)
    cr.fill_preserve()
    set_rgb(cr, INK_RGB, 0.72)
    cr.set_line_width(0.85)
    cr.stroke()

    top_pts = [(cx + math.cos(i * math.tau / steps) * rx, cy_t + math.sin(i * math.tau / steps) * ry) for i in range(steps)]
    _fill_poly(cr, top_pts, t_rgb)
    _stroke_poly(cr, top_pts, INK_RGB, 0.68, 0.85)


def _rounded_rect_path(cr: Any, x: float, y: float, w: float, h: float, r: float) -> None:
    r = max(0.0, min(r, w * 0.5, h * 0.5))
    cr.new_sub_path()
    cr.arc(x + w - r, y + r, r, -math.pi / 2, 0)
    cr.arc(x + w - r, y + h - r, r, 0, math.pi / 2)
    cr.arc(x + r, y + h - r, r, math.pi / 2, math.pi)
    cr.arc(x + r, y + r, r, math.pi, 1.5 * math.pi)
    cr.close_path()


def _draw_rivet(cr: Any, x: float, y: float, r: float = 1.6) -> None:
    cr.new_path()
    set_rgb(cr, INK_RGB, 0.80)
    cr.arc(x + 0.5, y + 0.6, r * 1.1, 0.0, math.tau)
    cr.fill()
    cr.new_path()
    set_rgba(cr, BRASS_MID, 0.96)
    cr.arc(x, y, r, 0.0, math.tau)
    cr.fill()
    cr.new_path()
    set_rgba(cr, BRASS_HI, 0.85)
    cr.arc(x - r * 0.28, y - r * 0.28, r * 0.42, 0.0, math.tau)
    cr.fill()


# ---------------------------------------------------------------------------
# Steampunk studio backdrop (warm espresso radial + subtle astrolabe drafts)
# ---------------------------------------------------------------------------


def draw_iso_backdrop(cr: Any, w: int = CANVAS_W, h: int = CANVAS_H) -> None:
    import cairo

    # Warm espresso/sepia radial gradient matching reference
    bg = cairo.RadialGradient(w * 0.50, h * 0.42, 70, w * 0.50, h * 0.52, w * 0.72)
    bg.add_color_stop_rgb(0.0, *hex_rgb("#2b1e16"))
    bg.add_color_stop_rgb(0.52, *hex_rgb("#1c130e"))
    bg.add_color_stop_rgb(1.0, *hex_rgb("#100a07"))
    cr.set_source(bg)
    cr.paint()

    # Soft amber/copper/emerald/brass ambient halos behind each floating workshop
    glows = [
        (330, 260, 290, "#e5b05c", 0.085),
        (960, 250, 360, "#f0c26b", 0.115),
        (1600, 260, 290, "#8bd0c2", 0.068),
        (580, 640, 350, "#c87a42", 0.080),
        (1355, 650, 310, "#d47952", 0.072),
        (710, 1020, 285, "#8cc8b8", 0.062),
        (1200, 1020, 285, "#e5a55e", 0.072),
        (148, 660, 200, "#e5a55e", 0.065),
    ]
    for gx, gy, gr, col, alp in glows:
        rg = cairo.RadialGradient(gx, gy, 20, gx, gy, gr)
        rg.add_color_stop_rgba(0.0, *hex_rgb(col), alp)
        rg.add_color_stop_rgba(1.0, *hex_rgb(col), 0.0)
        cr.set_source(rg)
        cr.rectangle(gx - gr, gy - gr, gr * 2, gr * 2)
        cr.fill()

    # Subtle 2:1 isometric engineer's blueprint grid in muted ochre brass
    cr.save()
    cr.set_line_width(0.8)
    set_rgba(cr, "#c89c5d", 0.036)
    step = 68
    for c in range(-h, w + h, step):
        cr.move_to(c, 0)
        cr.line_to(c + h * 2, h)
        cr.move_to(c, 0)
        cr.line_to(c - h * 2, h)
    cr.stroke()
    cr.restore()

    # Subtle astronomical astrolabe rings & compass rose arcs in dark margins (low opacity)
    cr.save()
    set_rgba(cr, "#c89c5d", 0.072)
    cr.set_line_width(0.95)
    for cx, cy, rads in ((960, 620, (240, 256, 470)), (178, 220, (120, 134)), (1742, 860, (130, 144))):
        for r in rads:
            cr.new_path()
            cr.arc(cx, cy, r, 0.0, math.tau)
            cr.stroke()
        # Cardinal hairlines
        rmax = max(rads) + 18
        cr.set_line_width(0.65)
        set_rgba(cr, "#c89c5d", 0.055)
        for ang in (0.0, math.pi * 0.5, math.pi * 0.25, -math.pi * 0.25):
            cr.move_to(cx + math.cos(ang) * (rmax - 26), cy + math.sin(ang) * (rmax - 26))
            cr.line_to(cx + math.cos(ang) * rmax, cy + math.sin(ang) * rmax)
        cr.stroke()
        cr.set_line_width(0.95)
        set_rgba(cr, "#c89c5d", 0.072)
    # Fine dashed orbital sweep in background corners
    cr.set_dash([5, 9])
    set_rgba(cr, "#d5a35a", 0.055)
    cr.new_path()
    cr.arc(960, 620, 640, 0.0, math.tau)
    cr.stroke()
    cr.set_dash([])
    cr.restore()

    # Subtle warm dust motes in far margins
    cr.save()
    set_rgba(cr, "#ebd0a0", 0.065)
    for i in range(44):
        sx = (i * 227 + 91) % w
        sy = (i * 139 + 67) % h
        if 170 < sy < 1130 and 150 < sx < 1770:
            continue
        cr.new_path()
        cr.arc(sx, sy, 0.9 + (i % 3) * 0.35, 0.0, math.tau)
        cr.fill()
    cr.restore()


# ---------------------------------------------------------------------------
# Architectural shells (mechanical under-gears, riveted brass slabs, wood/stone)
# ---------------------------------------------------------------------------


def _draw_under_gears(cr: Any, rid: str, sp: dict[str, Any]) -> None:
    """Draw static iron/brass/copper gears peeking gracefully beneath each floating platform."""
    ax, ay, U, V, D = sp["ax"], sp["ay"], sp["U"], sp["V"], sp["D"]
    configs: dict[str, list[tuple[str, float, float, float, float]]] = {
        "prompt_lab": [
            ("gear_iron_dark", U * 0.36, V, -D - 1.0, 42.0),
            ("gear_brass_md", U * 0.80, V, -D - 2.0, 34.0),
            ("gear_copper_sm", U, V * 0.62, -D - 1.0, 26.0),
        ],
        "ceo_office": [
            ("gear_iron_dark", U * 0.30, V, -D - 2.0, 50.0),
            ("gear_brass_md", U * 0.72, V, -D - 5.0, 46.0),
            ("gear_copper_sm", U * 0.94, V, -D - 1.0, 32.0),
            ("gear_iron_dark", U, V * 0.56, -D - 2.0, 42.0),
        ],
        "research_lab": [
            ("gear_iron_dark", U * 0.42, V, -D - 1.0, 44.0),
            ("gear_copper_sm", U * 0.84, V, -D - 2.0, 30.0),
            ("gear_brass_md", U, V * 0.52, -D - 2.0, 36.0),
        ],
        "dev_core": [
            ("gear_iron_dark", U * 0.16, V, -D + 1.0, 50.0),
            ("gear_brass_md", U * 0.46, V, -D - 1.0, 42.0),
            ("gear_iron_dark", U * 0.74, V, -D - 1.0, 50.0),
            ("gear_copper_sm", U * 0.90, V, -D + 2.0, 28.0),
            ("gear_brass_md", U, V * 0.58, -D, 38.0),
        ],
        "review_arena": [
            ("gear_iron_dark", U * 0.28, V, -D - 1.0, 48.0),
            ("gear_brass_md", U * 0.68, V, -D - 1.0, 42.0),
            ("gear_iron_dark", U, V * 0.48, -D - 1.0, 44.0),
            ("gear_copper_sm", U, V * 0.80, -D + 1.5, 28.0),
        ],
        "context_ops": [
            ("gear_iron_dark", U * 0.34, V, -D - 1.0, 42.0),
            ("gear_brass_md", U * 0.78, V, -D - 1.0, 36.0),
            ("gear_copper_sm", U, V * 0.64, -D + 1.0, 28.0),
        ],
        "usage_obs": [
            ("gear_brass_md", U * 0.38, V, -D - 1.0, 38.0),
            ("gear_iron_dark", U * 0.82, V, -D - 1.0, 44.0),
            ("gear_copper_sm", U, V * 0.56, -D + 1.0, 28.0),
        ],
        "lounge_top": [
            ("gear_iron_dark", U * 0.28, V, -D + 1.0, 32.0),
            ("gear_copper_sm", U, V * 0.58, -D + 1.0, 26.0),
        ],
        "lounge_bot": [
            ("gear_brass_md", U * 0.32, V, -D + 1.0, 32.0),
            ("gear_iron_dark", U, V * 0.58, -D + 1.0, 34.0),
        ],
    }
    for idx, (gname, gu, gv, gz, diam) in enumerate(configs.get(rid, [])):
        gx, gy = proj(ax, ay, gu, gv, gz)
        # Tucked neatly right into the iron slab underside
        draw_iso_rotating_gear(
            cr, gname, gx, gy + diam * 0.01, diam, angle=idx * 0.45, alpha=0.92, shadow=True, skew_y=0.0, scale_x=0.96
        )


def _draw_slab_and_shadow(cr: Any, sp: dict[str, Any], rid: str = "") -> None:
    import cairo

    ax, ay, U, V, D = sp["ax"], sp["ay"], sp["U"], sp["V"], sp["D"]
    accent = sp["accent"]
    bev = 5.5

    # Warm ambient bounce pool under floating mechanical island
    cx, cy = proj(ax, ay, U * 0.5, V * 0.5, -D - 16.0)
    rx, ry = (U + V) * 0.62, (U + V) * 0.30
    cr.save()
    cr.translate(cx, cy + 8.0)
    cr.scale(1.0, ry / max(1.0, rx))
    ag = cairo.RadialGradient(0, 0, rx * 0.14, 0, 0, rx)
    ag.add_color_stop_rgba(0.0, *hex_rgb("#070403"), 0.46)
    ag.add_color_stop_rgba(0.65, *hex_rgb(accent), 0.08)
    ag.add_color_stop_rgba(1.0, *hex_rgb("#070403"), 0.0)
    cr.set_source(ag)
    cr.arc(0, 0, rx, 0, math.tau)
    cr.fill()
    cr.restore()

    # Multi-layer crisp architectural drop shadow beneath slab
    for off_y, expand, alpha in [(25.0, 14.0, 0.18), (16.0, 8.0, 0.28), (8.0, 2.0, 0.38)]:
        pts = [
            proj(ax, ay, -expand * 0.5, -expand * 0.5, -D - off_y),
            proj(ax, ay, U + expand, -expand * 0.3, -D - off_y),
            proj(ax, ay, U + expand, V + expand, -D - off_y),
            proj(ax, ay, -expand * 0.3, V + expand, -D - off_y),
        ]
        _fill_poly(cr, pts, (0.03, 0.02, 0.01), alpha)

    # Static mechanical gears peeking beneath platform edges
    if rid:
        _draw_under_gears(cr, rid, sp)

    # Iron girder cross-struts protruding slightly under slab front corner
    for strut_u in (U * 0.25, U * 0.72):
        _iso_box(cr, ax, ay, strut_u, V - 6.0, -D - 6.0, 10.0, 5.5, 6.0, IRON_MID, IRON_DARK, "#1b1411", edge_hi=0.08, outline_alpha=0.80, lw=0.8)
    for strut_v in (V * 0.30, V * 0.74):
        _iso_box(cr, ax, ay, U - 6.0, strut_v, -D - 6.0, 5.5, 10.0, 6.0, IRON_MID, IRON_DARK, "#1b1411", edge_hi=0.08, outline_alpha=0.80, lw=0.8)

    # Thick left slab face (v = V, u = 0..U)
    sl_main = [
        proj(ax, ay, 0.0, V, 0.0),
        proj(ax, ay, U, V, 0.0),
        proj(ax, ay, U, V, -D + bev),
        proj(ax, ay, 0.0, V, -D + bev),
    ]
    sl_bev = [
        proj(ax, ay, 0.0, V, -D + bev),
        proj(ax, ay, U, V, -D + bev),
        proj(ax, ay, U - 4.0, V - 4.0, -D),
        proj(ax, ay, 4.0, V - 4.0, -D),
    ]
    _fill_poly(cr, sl_main, hex_rgb(sp["slab_l"]))
    _fill_poly(cr, sl_bev, shade_rgb(sp["slab_l"], 0.70, cool=0.14))

    # Thick right slab face (u = U, v = 0..V)
    sr_main = [
        proj(ax, ay, U, 0.0, 0.0),
        proj(ax, ay, U, V, 0.0),
        proj(ax, ay, U, V, -D + bev),
        proj(ax, ay, U, 0.0, -D + bev),
    ]
    sr_bev = [
        proj(ax, ay, U, 0.0, -D + bev),
        proj(ax, ay, U, V, -D + bev),
        proj(ax, ay, U - 4.0, V - 4.0, -D),
        proj(ax, ay, U - 4.0, 4.0, -D),
    ]
    _fill_poly(cr, sr_main, hex_rgb(sp["slab_r"]))
    _fill_poly(cr, sr_bev, shade_rgb(sp["slab_r"], 0.65, cool=0.18))

    # Riveted brass upper band & lower trim rail
    lip_l = [
        proj(ax, ay, 0.0, V, 0.0),
        proj(ax, ay, U, V, 0.0),
        proj(ax, ay, U, V, -4.0),
        proj(ax, ay, 0.0, V, -4.0),
    ]
    lip_r = [
        proj(ax, ay, U, 0.0, 0.0),
        proj(ax, ay, U, V, 0.0),
        proj(ax, ay, U, V, -4.0),
        proj(ax, ay, U, 0.0, -4.0),
    ]
    _fill_poly(cr, lip_l, hex_rgb(sp["slab_lip"]))
    _fill_poly(cr, lip_r, shade_rgb(sp["slab_lip"], 0.78, cool=0.12))

    # Vertical bronze reinforcement plates & brass rivets along both slab sides
    u_step = 46.0 if U >= 180 else 36.0
    u_cur = 22.0
    while u_cur < U - 10.0:
        p0 = proj(ax, ay, u_cur, V, -4.0)
        p1 = proj(ax, ay, u_cur, V, -D + bev)
        cr.save()
        cr.set_line_width(1.6)
        set_rgb(cr, INK_RGB, 0.58)
        cr.move_to(*p0)
        cr.line_to(*p1)
        cr.stroke()
        cr.restore()
        _draw_rivet(cr, *proj(ax, ay, u_cur + 9.0, V, -8.5), r=1.25)
        u_cur += u_step

    v_step = 46.0 if V >= 180 else 36.0
    v_cur = 22.0
    while v_cur < V - 10.0:
        p0 = proj(ax, ay, U, v_cur, -4.0)
        p1 = proj(ax, ay, U, v_cur, -D + bev)
        cr.save()
        cr.set_line_width(1.6)
        set_rgb(cr, INK_RGB, 0.58)
        cr.move_to(*p0)
        cr.line_to(*p1)
        cr.stroke()
        cr.restore()
        _draw_rivet(cr, *proj(ax, ay, U, v_cur + 9.0, -8.5), r=1.15)
        v_cur += v_step

    # Sepia ink outlines defining the illustrated silhouette
    _stroke_poly(cr, sl_main, INK_RGB, 0.90, 1.25)
    _stroke_poly(cr, sr_main, INK_RGB, 0.90, 1.25)
    _stroke_poly(cr, sl_bev, INK_RGB, 0.85, 1.05)
    _stroke_poly(cr, sr_bev, INK_RGB, 0.85, 1.05)
    _stroke_poly(cr, lip_l, INK_RGB, 0.72, 0.95)
    _stroke_poly(cr, lip_r, INK_RGB, 0.72, 0.95)

    # Gold corner bracket edge highlight
    cr.save()
    cr.set_line_width(1.8 if sp.get("hero") else 1.2)
    set_rgba(cr, BRASS_HI if sp.get("hero") else BRASS_MID, 0.82 if sp.get("hero") else 0.55)
    cr.move_to(*proj(ax, ay, U, V, 0.0))
    cr.line_to(*proj(ax, ay, U, V, -D + bev))
    cr.stroke()
    cr.restore()


def _draw_floor(cr: Any, sp: dict[str, Any]) -> None:
    import cairo

    ax, ay, U, V = sp["ax"], sp["ay"], sp["U"], sp["V"]
    floor_pts = [
        proj(ax, ay, 0.0, 0.0, 0.0),
        proj(ax, ay, U, 0.0, 0.0),
        proj(ax, ay, U, V, 0.0),
        proj(ax, ay, 0.0, V, 0.0),
    ]
    _fill_poly(cr, floor_pts, hex_rgb(sp["floor_a"]))

    cr.save()
    poly(cr, floor_pts)
    cr.clip()

    style = sp["floor_style"]
    fa = hex_rgb(sp["floor_a"])
    fb = hex_rgb(sp["floor_b"])

    if style.startswith("planks_"):
        pw = 15.0
        n = int(math.ceil(V / pw)) + 1
        for i in range(n):
            v0 = i * pw
            c = mix_rgb(fa, fb, (i % 3) * 0.44)
            strip = [
                proj(ax, ay, 0.0, v0, 0.0),
                proj(ax, ay, U, v0, 0.0),
                proj(ax, ay, U, v0 + pw, 0.0),
                proj(ax, ay, 0.0, v0 + pw, 0.0),
            ]
            _fill_poly(cr, strip, c)
            # Subtle wood grain streak
            cr.set_line_width(0.65)
            set_rgb(cr, INK_RGB, 0.14)
            cr.move_to(*proj(ax, ay, 0.0, v0 + pw * 0.42, 0.0))
            cr.line_to(*proj(ax, ay, U, v0 + pw * 0.42, 0.0))
            cr.stroke()
            # Plank seam
            cr.set_line_width(0.85)
            set_rgb(cr, INK_RGB, 0.34)
            cr.move_to(*proj(ax, ay, 0.0, v0, 0.0))
            cr.line_to(*proj(ax, ay, U, v0, 0.0))
            cr.stroke()
            # Staggered butt joints
            joff = (i * 53) % 82 + 24
            while joff < U:
                cr.move_to(*proj(ax, ay, joff, v0, 0.0))
                cr.line_to(*proj(ax, ay, joff, v0 + pw, 0.0))
                joff += 82.0
            cr.stroke()
    elif style in ("tiles_bronze", "tiles_slate_brass"):
        tile = 26.0 if style == "tiles_bronze" else 24.0
        nu = int(math.ceil(U / tile)) + 1
        nv = int(math.ceil(V / tile)) + 1
        zone_u = 124.0 if style == "tiles_bronze" else U + 10.0
        zone_v = 68.0 if style == "tiles_bronze" else 142.0
        for iu in range(nu):
            for iv in range(nv):
                u0, v0 = iu * tile, iv * tile
                in_wood = (u0 < zone_u and v0 >= zone_v) if style == "tiles_bronze" else (v0 >= zone_v)
                if in_wood:
                    c = hex_rgb(sp["floor_zone"]) if (iu + iv) % 2 == 0 else shade_rgb(sp["floor_zone"], 0.90)
                else:
                    c = fa if (iu + iv) % 2 == 0 else fb
                tpts = [
                    proj(ax, ay, u0, v0, 0.0),
                    proj(ax, ay, u0 + tile, v0, 0.0),
                    proj(ax, ay, u0 + tile, v0 + tile, 0.0),
                    proj(ax, ay, u0, v0 + tile, 0.0),
                ]
                _fill_poly(cr, tpts, c)
                _stroke_poly(cr, tpts, INK_RGB, 0.34, 0.72)
                if not in_wood and (iu + iv) % 2 == 0:
                    # Corner plate rivet on riveted bronze/slate workshop floor
                    rx, ry = proj(ax, ay, u0 + 4.0, v0 + 4.0, 0.0)
                    cr.new_path()
                    set_rgba(cr, BRASS_MID, 0.42)
                    cr.arc(rx, ry, 1.0, 0.0, math.tau)
                    cr.fill()
        # Brass inlay divider strip separating stone and wood zone
        cr.set_line_width(2.0)
        set_rgba(cr, BRASS_MID, 0.85)
        if style == "tiles_bronze":
            cr.move_to(*proj(ax, ay, 124.0, 68.0, 0.0))
            cr.line_to(*proj(ax, ay, 124.0, V, 0.0))
            cr.move_to(*proj(ax, ay, 0.0, 68.0, 0.0))
            cr.line_to(*proj(ax, ay, 124.0, 68.0, 0.0))
        else:
            cr.move_to(*proj(ax, ay, 0.0, 142.0, 0.0))
            cr.line_to(*proj(ax, ay, U, 142.0, 0.0))
        cr.stroke()

    # Brass inlaid floor border inside platform perimeter
    cr.set_line_width(1.2)
    set_rgba(cr, BRASS_HI, 0.36)
    b_ins = 6.0
    bpts = [
        proj(ax, ay, b_ins, b_ins, 0.0),
        proj(ax, ay, U - b_ins, b_ins, 0.0),
        proj(ax, ay, U - b_ins, V - b_ins, 0.0),
        proj(ax, ay, b_ins, V - b_ins, 0.0),
    ]
    poly(cr, bpts)
    cr.stroke()

    # Warm directional AO along the foot of both back walls
    ao_w = 20.0
    ao_a = [
        proj(ax, ay, 0.0, 0.0, 0.0),
        proj(ax, ay, U, 0.0, 0.0),
        proj(ax, ay, U, ao_w, 0.0),
        proj(ax, ay, 0.0, ao_w, 0.0),
    ]
    ao_b = [
        proj(ax, ay, 0.0, 0.0, 0.0),
        proj(ax, ay, ao_w, 0.0, 0.0),
        proj(ax, ay, ao_w, V, 0.0),
        proj(ax, ay, 0.0, V, 0.0),
    ]
    ga = cairo.LinearGradient(*proj(ax, ay, 0.0, 0.0, 0.0), *proj(ax, ay, 0.0, ao_w, 0.0))
    ga.add_color_stop_rgba(0.0, *INK_RGB, 0.34)
    ga.add_color_stop_rgba(1.0, *INK_RGB, 0.0)
    poly(cr, ao_a)
    cr.set_source(ga)
    cr.fill()
    gb = cairo.LinearGradient(*proj(ax, ay, 0.0, 0.0, 0.0), *proj(ax, ay, ao_w, 0.0, 0.0))
    gb.add_color_stop_rgba(0.0, *INK_RGB, 0.36)
    gb.add_color_stop_rgba(1.0, *INK_RGB, 0.0)
    poly(cr, ao_b)
    cr.set_source(gb)
    cr.fill()
    cr.restore()

    # Crisp brass-tinted floor lip & sepia outer edge
    cr.save()
    cr.set_line_width(1.25)
    set_rgba(cr, BRASS_HI, 0.45)
    cr.move_to(*proj(ax, ay, 0.0, V, 0.0))
    cr.line_to(*proj(ax, ay, U, V, 0.0))
    cr.line_to(*proj(ax, ay, U, 0.0, 0.0))
    cr.stroke()
    cr.restore()


def _draw_rug(cr: Any, rid: str, sp: dict[str, Any]) -> None:
    ax, ay = sp["ax"], sp["ay"]
    rug_rgb = hex_rgb(sp["rug"])
    bdr_rgb = hex_rgb(sp["rug_border"])

    if sp["rug_kind"] == "round":
        if rid == "review_arena":
            cu, cv, rx, ry = 158.0, 114.0, 86.0, 43.0
        else:
            cu, cv, rx, ry = 104.0, 118.0, 72.0, 36.0
        _fill_poly(cr, _iso_ellipse_pts(ax, ay, cu + 1.5, cv + 1.5, rx + 2, ry + 1), INK_RGB, 0.24)
        outer = _iso_ellipse_pts(ax, ay, cu, cv, rx, ry)
        _fill_poly(cr, outer, rug_rgb, 0.94)
        _stroke_poly(cr, outer, bdr_rgb, 0.85, 2.0)
        _stroke_poly(cr, outer, INK_RGB, 0.65, 0.9)
        inner = _iso_ellipse_pts(ax, ay, cu, cv, rx - 9.0, ry - 4.5)
        _stroke_poly(cr, inner, bdr_rgb, 0.52, 1.0)
        return

    if rid == "prompt_lab":
        u0, v0, du, dv = 36.0, 56.0, 166.0, 114.0
    elif rid == "ceo_office":
        u0, v0, du, dv = 34.0, 42.0, 180.0, 146.0
    elif rid == "research_lab":
        u0, v0, du, dv = 36.0, 44.0, 132.0, 156.0
    elif rid == "dev_core":
        u0, v0, du, dv = 40.0, 78.0, 294.0, 94.0
    else:  # context_ops
        u0, v0, du, dv = 34.0, 62.0, 158.0, 106.0

    sh = [
        proj(ax, ay, u0 + 1.5, v0 + 1.5, 0.0),
        proj(ax, ay, u0 + du + 2.0, v0 + 1.5, 0.0),
        proj(ax, ay, u0 + du + 2.0, v0 + dv + 2.0, 0.0),
        proj(ax, ay, u0 + 1.5, v0 + dv + 2.0, 0.0),
    ]
    _fill_poly(cr, sh, INK_RGB, 0.22)
    pts = [
        proj(ax, ay, u0, v0, 0.0),
        proj(ax, ay, u0 + du, v0, 0.0),
        proj(ax, ay, u0 + du, v0 + dv, 0.0),
        proj(ax, ay, u0, v0 + dv, 0.0),
    ]
    _fill_poly(cr, pts, rug_rgb, 0.94)
    _stroke_poly(cr, pts, bdr_rgb, 0.90 if rid == "ceo_office" else 0.72, 2.0 if rid == "ceo_office" else 1.5)
    _stroke_poly(cr, pts, INK_RGB, 0.60, 0.85)
    ins = 8.0
    ipts = [
        proj(ax, ay, u0 + ins, v0 + ins, 0.0),
        proj(ax, ay, u0 + du - ins, v0 + ins, 0.0),
        proj(ax, ay, u0 + du - ins, v0 + dv - ins, 0.0),
        proj(ax, ay, u0 + ins, v0 + dv - ins, 0.0),
    ]
    _stroke_poly(cr, ipts, bdr_rgb, 0.62 if rid == "ceo_office" else 0.42, 1.0)
    # Ornamental corner diamond motif on hero CEO crimson rug
    if rid == "ceo_office":
        cd = [
            proj(ax, ay, u0 + du * 0.5, v0 + 26.0, 0.0),
            proj(ax, ay, u0 + du - 30.0, v0 + dv * 0.5, 0.0),
            proj(ax, ay, u0 + du * 0.5, v0 + dv - 26.0, 0.0),
            proj(ax, ay, u0 + 30.0, v0 + dv * 0.5, 0.0),
        ]
        _stroke_poly(cr, cd, bdr_rgb, 0.42, 1.0)
    cr.save()
    poly(cr, ipts)
    cr.clip()
    cr.set_line_width(0.8)
    set_rgba(cr, BRASS_HI, 0.08)
    for k in range(int(u0 + ins), int(u0 + du), 12):
        cr.move_to(*proj(ax, ay, k, v0 + ins, 0.0))
        cr.line_to(*proj(ax, ay, k, v0 + dv - ins, 0.0))
    cr.stroke()
    cr.restore()


def _draw_wall_texture(cr: Any, ax: float, ay: float, U: float, V: float, H: float, wall_style: str) -> None:
    """Draw warm brick courses, mahogany wainscoting panels, or riveted stone blocks."""
    # Back-right wall A texture (v = 0)
    wa_in = [proj(ax, ay, 0.0, 0.0, 0.0), proj(ax, ay, U, 0.0, 0.0), proj(ax, ay, U, 0.0, H), proj(ax, ay, 0.0, 0.0, H)]
    wb_in = [proj(ax, ay, 0.0, 0.0, 0.0), proj(ax, ay, 0.0, V, 0.0), proj(ax, ay, 0.0, V, H), proj(ax, ay, 0.0, 0.0, H)]

    cr.save()
    poly(cr, wa_in)
    cr.clip()
    if "brick" in wall_style:
        cr.set_line_width(0.6)
        set_rgb(cr, INK_RGB, 0.22)
        for row, z in enumerate(range(8, int(H) - 4, 8)):
            cr.move_to(*proj(ax, ay, 0.0, 0.0, z))
            cr.line_to(*proj(ax, ay, U, 0.0, z))
            u0 = 12.0 if row % 2 else 4.0
            while u0 < U:
                cr.move_to(*proj(ax, ay, u0, 0.0, z))
                cr.line_to(*proj(ax, ay, u0, 0.0, z + 8))
                u0 += 20.0
        cr.stroke()
    elif "boiserie" in wall_style or "wainscot" in wall_style:
        # Raised mahogany dado panels + upper moulding
        dado_h = 22.0
        dado = [proj(ax, ay, 0.0, 0.0, 0.0), proj(ax, ay, U, 0.0, 0.0), proj(ax, ay, U, 0.0, dado_h), proj(ax, ay, 0.0, 0.0, dado_h)]
        _fill_poly(cr, dado, INK_RGB, 0.16)
        cr.set_line_width(1.1)
        set_rgba(cr, BRASS_MID, 0.45)
        cr.move_to(*proj(ax, ay, 0.0, 0.0, dado_h))
        cr.line_to(*proj(ax, ay, U, 0.0, dado_h))
        cr.stroke()
        u0 = 14.0
        while u0 + 28.0 < U:
            pan = [proj(ax, ay, u0, 0.0, 8.0), proj(ax, ay, u0 + 28.0, 0.0, 8.0), proj(ax, ay, u0 + 28.0, 0.0, dado_h - 3.0), proj(ax, ay, u0, 0.0, dado_h - 3.0)]
            _stroke_poly(cr, pan, INK_RGB, 0.34, 0.85)
            u0 += 36.0
    else:  # stone_brass / stone_copper
        cr.set_line_width(0.7)
        set_rgb(cr, INK_RGB, 0.25)
        for z in (16.0, 32.0, 48.0):
            cr.move_to(*proj(ax, ay, 0.0, 0.0, z))
            cr.line_to(*proj(ax, ay, U, 0.0, z))
        u0 = 28.0
        while u0 < U:
            cr.move_to(*proj(ax, ay, u0, 0.0, 0.0))
            cr.line_to(*proj(ax, ay, u0, 0.0, H))
            u0 += 38.0
        cr.stroke()
    cr.restore()

    # Back-left wall B texture (u = 0)
    cr.save()
    poly(cr, wb_in)
    cr.clip()
    if "brick" in wall_style:
        cr.set_line_width(0.6)
        set_rgb(cr, INK_RGB, 0.25)
        for row, z in enumerate(range(8, int(H) - 4, 8)):
            cr.move_to(*proj(ax, ay, 0.0, 0.0, z))
            cr.line_to(*proj(ax, ay, 0.0, V, z))
            v0 = 12.0 if row % 2 else 4.0
            while v0 < V:
                cr.move_to(*proj(ax, ay, 0.0, v0, z))
                cr.line_to(*proj(ax, ay, 0.0, v0, z + 8))
                v0 += 20.0
        cr.stroke()
    elif "boiserie" in wall_style or "wainscot" in wall_style:
        dado_h = 22.0
        dado = [proj(ax, ay, 0.0, 0.0, 0.0), proj(ax, ay, 0.0, V, 0.0), proj(ax, ay, 0.0, V, dado_h), proj(ax, ay, 0.0, 0.0, dado_h)]
        _fill_poly(cr, dado, INK_RGB, 0.18)
        cr.set_line_width(1.1)
        set_rgba(cr, BRASS_MID, 0.45)
        cr.move_to(*proj(ax, ay, 0.0, 0.0, dado_h))
        cr.line_to(*proj(ax, ay, 0.0, V, dado_h))
        cr.stroke()
        v0 = 14.0
        while v0 + 28.0 < V:
            pan = [proj(ax, ay, 0.0, v0, 8.0), proj(ax, ay, 0.0, v0 + 28.0, 8.0), proj(ax, ay, 0.0, v0 + 28.0, dado_h - 3.0), proj(ax, ay, 0.0, v0, dado_h - 3.0)]
            _stroke_poly(cr, pan, INK_RGB, 0.36, 0.85)
            v0 += 36.0
    else:
        cr.set_line_width(0.7)
        set_rgb(cr, INK_RGB, 0.28)
        for z in (16.0, 32.0, 48.0):
            cr.move_to(*proj(ax, ay, 0.0, 0.0, z))
            cr.line_to(*proj(ax, ay, 0.0, V, z))
        v0 = 28.0
        while v0 < V:
            cr.move_to(*proj(ax, ay, 0.0, v0, 0.0))
            cr.line_to(*proj(ax, ay, 0.0, v0, H))
            v0 += 38.0
        cr.stroke()
    cr.restore()


def _draw_wall_pipe_a(cr: Any, ax: float, ay: float, u0: float, u1: float, z: float, col: str = COPPER_MID, hi: str = COPPER_HI) -> None:
    p0 = proj(ax, ay, u0, 1.8, z)
    p1 = proj(ax, ay, u1, 1.8, z)
    cr.save()
    cr.set_line_cap(1)
    cr.set_line_width(4.8)
    set_rgb(cr, INK_RGB, 0.78)
    cr.move_to(*p0)
    cr.line_to(*p1)
    cr.stroke()
    cr.set_line_width(3.0)
    set_rgba(cr, col, 0.96)
    cr.move_to(*p0)
    cr.line_to(*p1)
    cr.stroke()
    cr.set_line_width(0.95)
    set_rgba(cr, hi, 0.72)
    cr.move_to(p0[0], p0[1] - 0.8)
    cr.line_to(p1[0], p1[1] - 0.8)
    cr.stroke()
    # Brass mounting collars
    for uc in (u0 + (u1 - u0) * 0.25, u0 + (u1 - u0) * 0.75):
        cx, cy = proj(ax, ay, uc, 1.8, z)
        cr.set_line_width(2.0)
        set_rgba(cr, BRASS_MID, 0.92)
        cr.move_to(cx, cy - 2.6)
        cr.line_to(cx, cy + 2.6)
        cr.stroke()
    cr.restore()


def _draw_wall_pipe_b(cr: Any, ax: float, ay: float, v0: float, v1: float, z: float, col: str = COPPER_MID, hi: str = COPPER_HI) -> None:
    p0 = proj(ax, ay, 1.8, v0, z)
    p1 = proj(ax, ay, 1.8, v1, z)
    cr.save()
    cr.set_line_cap(1)
    cr.set_line_width(4.8)
    set_rgb(cr, INK_RGB, 0.78)
    cr.move_to(*p0)
    cr.line_to(*p1)
    cr.stroke()
    cr.set_line_width(3.0)
    set_rgba(cr, col, 0.96)
    cr.move_to(*p0)
    cr.line_to(*p1)
    cr.stroke()
    cr.set_line_width(0.95)
    set_rgba(cr, hi, 0.72)
    cr.move_to(p0[0], p0[1] - 0.8)
    cr.line_to(p1[0], p1[1] - 0.8)
    cr.stroke()
    for vc in (v0 + (v1 - v0) * 0.28, v0 + (v1 - v0) * 0.72):
        cx, cy = proj(ax, ay, 1.8, vc, z)
        cr.set_line_width(2.0)
        set_rgba(cr, BRASS_MID, 0.92)
        cr.move_to(cx, cy - 2.6)
        cr.line_to(cx, cy + 2.6)
        cr.stroke()
    cr.restore()


def _draw_walls(cr: Any, rid: str, sp: dict[str, Any]) -> None:
    import cairo

    ax, ay, U, V, H, T = sp["ax"], sp["ay"], sp["U"], sp["V"], sp["H"], sp["T"]
    wall_a = hex_rgb(sp["wall_a"])
    wall_b = hex_rgb(sp["wall_b"])
    wall_cap = hex_rgb(sp["wall_cap"])
    trim = hex_rgb(sp["trim"])
    wall_style = str(sp.get("wall_style", "brick_warm"))

    wa_in = [proj(ax, ay, 0.0, 0.0, 0.0), proj(ax, ay, U, 0.0, 0.0), proj(ax, ay, U, 0.0, H), proj(ax, ay, 0.0, 0.0, H)]
    wb_in = [proj(ax, ay, 0.0, 0.0, 0.0), proj(ax, ay, 0.0, V, 0.0), proj(ax, ay, 0.0, V, H), proj(ax, ay, 0.0, 0.0, H)]
    wa_end = [proj(ax, ay, U, -T, 0.0), proj(ax, ay, U, 0.0, 0.0), proj(ax, ay, U, 0.0, H), proj(ax, ay, U, -T, H)]
    wb_end = [proj(ax, ay, -T, V, 0.0), proj(ax, ay, 0.0, V, 0.0), proj(ax, ay, 0.0, V, H), proj(ax, ay, -T, V, H)]
    wa_cap = [proj(ax, ay, -T, -T, H), proj(ax, ay, U, -T, H), proj(ax, ay, U, 0.0, H), proj(ax, ay, -T, 0.0, H)]
    wb_cap = [proj(ax, ay, -T, 0.0, H), proj(ax, ay, 0.0, 0.0, H), proj(ax, ay, 0.0, V, H), proj(ax, ay, -T, V, H)]

    _fill_poly(cr, wa_in, wall_a)
    _fill_poly(cr, wb_in, wall_b)
    _draw_wall_texture(cr, ax, ay, U, V, H, wall_style)

    # Warm candle/sunlit vertical gradient shading on both walls
    ga = cairo.LinearGradient(*proj(ax, ay, 0.0, 0.0, H), *proj(ax, ay, 0.0, 0.0, 0.0))
    ga.add_color_stop_rgba(0.0, 1.0, 0.88, 0.64, 0.14)
    ga.add_color_stop_rgba(0.70, *INK_RGB, 0.02)
    ga.add_color_stop_rgba(1.0, *INK_RGB, 0.28)
    poly(cr, wa_in)
    cr.set_source(ga)
    cr.fill()

    gb = cairo.LinearGradient(*proj(ax, ay, 0.0, 0.0, H), *proj(ax, ay, 0.0, 0.0, 0.0))
    gb.add_color_stop_rgba(0.0, 1.0, 0.86, 0.62, 0.08)
    gb.add_color_stop_rgba(0.70, *INK_RGB, 0.06)
    gb.add_color_stop_rgba(1.0, *INK_RGB, 0.34)
    poly(cr, wb_in)
    cr.set_source(gb)
    cr.fill()

    # Vertical corner crease AO at (u=0, v=0)
    cr.save()
    cr.set_line_width(2.4)
    set_rgb(cr, INK_RGB, 0.36)
    cr.move_to(*proj(ax, ay, 0.0, 0.0, 0.0))
    cr.line_to(*proj(ax, ay, 0.0, 0.0, H))
    cr.stroke()
    cr.restore()

    # Brass-trimmed baseboards (plinthes)
    bh = 6.5
    pl_a = [proj(ax, ay, 0.0, 0.0, 0.0), proj(ax, ay, U, 0.0, 0.0), proj(ax, ay, U, 0.0, bh), proj(ax, ay, 0.0, 0.0, bh)]
    pl_b = [proj(ax, ay, 0.0, 0.0, 0.0), proj(ax, ay, 0.0, V, 0.0), proj(ax, ay, 0.0, V, bh), proj(ax, ay, 0.0, 0.0, bh)]
    _fill_poly(cr, pl_a, mix_rgb(trim, hex_rgb(BRASS_DARK), 0.30))
    _fill_poly(cr, pl_b, mix_rgb(trim, hex_rgb(BRASS_DARK), 0.22))
    cr.save()
    cr.set_line_width(1.1)
    set_rgba(cr, BRASS_MID, 0.65)
    cr.move_to(*proj(ax, ay, 0.0, 0.0, bh))
    cr.line_to(*proj(ax, ay, U, 0.0, bh))
    cr.move_to(*proj(ax, ay, 0.0, 0.0, bh))
    cr.line_to(*proj(ax, ay, 0.0, V, bh))
    cr.stroke()
    # Brass crown moulding near top of cutaway walls
    cr.set_line_width(1.6)
    set_rgba(cr, BRASS_HI if sp.get("hero") else BRASS_MID, 0.72 if sp.get("hero") else 0.56)
    cr.move_to(*proj(ax, ay, 0.0, 0.0, H - 2.6))
    cr.line_to(*proj(ax, ay, U, 0.0, H - 2.6))
    cr.move_to(*proj(ax, ay, 0.0, 0.0, H - 2.6))
    cr.line_to(*proj(ax, ay, 0.0, V, H - 2.6))
    cr.stroke()
    cr.restore()

    # Wall copper steam pipes running along workshop interiors
    if rid in ("dev_core", "research_lab", "context_ops", "review_arena"):
        _draw_wall_pipe_a(cr, ax, ay, 8.0, U - 10.0, H - 10.0)
        _draw_wall_pipe_b(cr, ax, ay, 8.0, V - 12.0, H - 10.0)
        if rid == "dev_core":
            _draw_wall_pipe_a(cr, ax, ay, 18.0, 220.0, 14.0, col=BRASS_MID, hi=BRASS_HI)
    elif rid == "prompt_lab":
        _draw_wall_pipe_a(cr, ax, ay, 10.0, 128.0, H - 9.0)
    elif rid == "usage_obs":
        _draw_wall_pipe_b(cr, ax, ay, 10.0, V - 18.0, H - 9.0)

    # Wall cut ends + caps + sepia ink contours
    _fill_poly(cr, wa_end, shade_rgb(sp["wall_a"], 0.60, cool=0.18))
    _fill_poly(cr, wb_end, shade_rgb(sp["wall_b"], 0.72, cool=0.06))
    _fill_poly(cr, wa_cap, wall_cap)
    _fill_poly(cr, wb_cap, wall_cap)
    _stroke_poly(cr, wa_end, INK_RGB, 0.90, 1.15)
    _stroke_poly(cr, wb_end, INK_RGB, 0.90, 1.15)
    _stroke_poly(cr, wa_cap, INK_RGB, 0.90, 1.15)
    _stroke_poly(cr, wb_cap, INK_RGB, 0.90, 1.15)

    # Subtle gold catch-line along inner wall cap corner
    cr.save()
    cr.set_line_width(0.95)
    set_rgba(cr, BRASS_HI, 0.34)
    cr.move_to(*proj(ax, ay, 0.0, V, H))
    cr.line_to(*proj(ax, ay, 0.0, 0.0, H))
    cr.line_to(*proj(ax, ay, U, 0.0, H))
    cr.stroke()
    cr.restore()

    # Arched leaded steampunk windows pouring golden sunbeams
    if rid == "prompt_lab":
        _draw_arched_window_a(cr, sp, u0=140.0, du=66.0, z0=16.0, dz=34.0, warm=True, beam_len=118.0, panes=2)
    elif rid == "ceo_office":
        _draw_arched_window_a(cr, sp, u0=54.0, du=106.0, z0=14.0, dz=44.0, warm=True, beam_len=152.0, panes=3)
    elif rid == "research_lab":
        _draw_arched_window_b(cr, sp, v0=150.0, dv=64.0, z0=16.0, dz=34.0, warm=True, beam_len=118.0)
    elif rid == "usage_obs":
        _draw_arched_window_a(cr, sp, u0=52.0, du=86.0, z0=16.0, dz=30.0, warm=True, beam_len=110.0, panes=2)
    elif rid == "context_ops":
        _draw_arched_window_a(cr, sp, u0=136.0, du=56.0, z0=18.0, dz=28.0, warm=False, beam_len=78.0, panes=2)


def _draw_arched_window_a(
    cr: Any, sp: dict[str, Any], u0: float, du: float, z0: float, dz: float,
    warm: bool = True, beam_len: float = 110.0, panes: int = 2,
) -> None:
    import cairo

    ax, ay = sp["ax"], sp["ay"]
    u1, z1 = u0 + du, z0 + dz
    z_spring = z0 + dz * 0.62
    recess = 5.0

    # Golden sunlight spill onto wood planks
    beam_pts = [
        proj(ax, ay, u0 + 2.0, 1.0, 0.0),
        proj(ax, ay, u1 - 2.0, 1.0, 0.0),
        proj(ax, ay, u1 + 26.0, beam_len, 0.0),
        proj(ax, ay, u0 + 18.0, beam_len, 0.0),
    ]
    bg = cairo.LinearGradient(*proj(ax, ay, u0 + du * 0.5, 0.0, 0.0), *proj(ax, ay, u0 + du * 0.5 + 22.0, beam_len, 0.0))
    if warm:
        bg.add_color_stop_rgba(0.0, 1.0, 0.86, 0.50, 0.25)
        bg.add_color_stop_rgba(0.55, 1.0, 0.80, 0.44, 0.10)
        bg.add_color_stop_rgba(1.0, 1.0, 0.78, 0.42, 0.0)
    else:
        bg.add_color_stop_rgba(0.0, 0.65, 0.89, 0.82, 0.18)
        bg.add_color_stop_rgba(1.0, 0.65, 0.89, 0.82, 0.0)
    poly(cr, beam_pts)
    cr.set_source(bg)
    cr.fill()

    def _arch_pts(v_depth: float) -> list[tuple[float, float]]:
        pts = [proj(ax, ay, u0, v_depth, z0), proj(ax, ay, u1, v_depth, z0), proj(ax, ay, u1, v_depth, z_spring)]
        steps = 12
        for i in range(steps + 1):
            ang = i * math.pi / steps
            uu = u0 + du * 0.5 + math.cos(ang) * (du * 0.5)
            zz = z_spring + math.sin(ang) * (z1 - z_spring)
            pts.append(proj(ax, ay, uu, v_depth, zz))
        return pts

    glass = _arch_pts(-recess)
    gg = cairo.LinearGradient(*proj(ax, ay, u0, -recess, z1), *proj(ax, ay, u1, -recess, z0))
    if warm:
        gg.add_color_stop_rgb(0.0, *hex_rgb("#fff3c2"))
        gg.add_color_stop_rgb(0.55, *hex_rgb("#ffd680"))
        gg.add_color_stop_rgb(1.0, *hex_rgb("#e59d56"))
    else:
        gg.add_color_stop_rgb(0.0, *hex_rgb("#d6f5ec"))
        gg.add_color_stop_rgb(1.0, *hex_rgb("#7bbcb2"))
    poly(cr, glass)
    cr.set_source(gg)
    cr.fill()

    # Mullions & leaded transom crossbars
    cr.save()
    poly(cr, glass)
    cr.clip()
    cr.set_line_width(1.6)
    set_rgb(cr, INK_RGB, 0.82)
    for i in range(1, panes):
        um = u0 + du * (i / panes)
        cr.move_to(*proj(ax, ay, um, -recess * 0.6, z0))
        cr.line_to(*proj(ax, ay, um, -recess * 0.6, z1))
    for frac in (0.34, 0.62):
        zm = z0 + dz * frac
        cr.move_to(*proj(ax, ay, u0, -recess * 0.6, zm))
        cr.line_to(*proj(ax, ay, u1, -recess * 0.6, zm))
    cr.stroke()
    cr.restore()

    # Brass arched frame & sepia ink outline
    frame = _arch_pts(0.0)
    _stroke_poly(cr, frame, hex_rgb(BRASS_MID), 0.92, 2.2)
    _stroke_poly(cr, frame, INK_RGB, 0.88, 1.0)
    # Protruding wood & brass sill
    _iso_box(cr, ax, ay, u0 - 3.0, -1.0, z0 - 2.6, du + 6.0, 4.5, 2.6, BRASS_MID, "#8f6132", "#593b1d", outline_alpha=0.80)


def _draw_arched_window_b(
    cr: Any, sp: dict[str, Any], v0: float, dv: float, z0: float, dz: float,
    warm: bool = True, beam_len: float = 110.0,
) -> None:
    import cairo

    ax, ay = sp["ax"], sp["ay"]
    v1, z1 = v0 + dv, z0 + dz
    z_spring = z0 + dz * 0.62
    recess = 5.0

    beam_pts = [
        proj(ax, ay, 1.0, v0 + 2.0, 0.0),
        proj(ax, ay, 1.0, v1 - 2.0, 0.0),
        proj(ax, ay, beam_len, v1 + 18.0, 0.0),
        proj(ax, ay, beam_len, v0 + 26.0, 0.0),
    ]
    bg = cairo.LinearGradient(*proj(ax, ay, 0.0, v0 + dv * 0.5, 0.0), *proj(ax, ay, beam_len, v0 + dv * 0.5 + 20.0, 0.0))
    bg.add_color_stop_rgba(0.0, 1.0, 0.86, 0.50, 0.22 if warm else 0.16)
    bg.add_color_stop_rgba(1.0, 1.0, 0.80, 0.44, 0.0)
    poly(cr, beam_pts)
    cr.set_source(bg)
    cr.fill()

    def _arch_pts(u_depth: float) -> list[tuple[float, float]]:
        pts = [proj(ax, ay, u_depth, v0, z0), proj(ax, ay, u_depth, v1, z0), proj(ax, ay, u_depth, v1, z_spring)]
        steps = 12
        for i in range(steps + 1):
            ang = i * math.pi / steps
            vv = v0 + dv * 0.5 + math.cos(ang) * (dv * 0.5)
            zz = z_spring + math.sin(ang) * (z1 - z_spring)
            pts.append(proj(ax, ay, u_depth, vv, zz))
        return pts

    glass = _arch_pts(-recess)
    gg = cairo.LinearGradient(*proj(ax, ay, -recess, v0, z1), *proj(ax, ay, -recess, v1, z0))
    gg.add_color_stop_rgb(0.0, *hex_rgb("#fff3c2"))
    gg.add_color_stop_rgb(0.55, *hex_rgb("#ffd47c"))
    gg.add_color_stop_rgb(1.0, *hex_rgb("#df9652"))
    poly(cr, glass)
    cr.set_source(gg)
    cr.fill()

    cr.save()
    poly(cr, glass)
    cr.clip()
    cr.set_line_width(1.6)
    set_rgb(cr, INK_RGB, 0.82)
    vm = v0 + dv * 0.5
    cr.move_to(*proj(ax, ay, -recess * 0.6, vm, z0))
    cr.line_to(*proj(ax, ay, -recess * 0.6, vm, z1))
    for frac in (0.34, 0.62):
        zm = z0 + dz * frac
        cr.move_to(*proj(ax, ay, -recess * 0.6, v0, zm))
        cr.line_to(*proj(ax, ay, -recess * 0.6, v1, zm))
    cr.stroke()
    cr.restore()

    frame = _arch_pts(0.0)
    _stroke_poly(cr, frame, hex_rgb(BRASS_MID), 0.92, 2.2)
    _stroke_poly(cr, frame, INK_RGB, 0.88, 1.0)
    _iso_box(cr, ax, ay, -1.0, v0 - 3.0, z0 - 2.6, 4.5, dv + 6.0, 2.6, BRASS_MID, "#8f6132", "#593b1d", outline_alpha=0.80)


# ---------------------------------------------------------------------------
# Steampunk illustrated props & furniture (integrates all 17 PNG 2x assets)
# ---------------------------------------------------------------------------


def _draw_plant(cr: Any, ax: float, ay: float, u: float, v: float, scale: float = 1.0, kind: str = "monstera") -> None:
    _iso_contact_shadow(cr, ax, ay, u - 8 * scale, v - 8 * scale, 16 * scale, 16 * scale, 0.28, 2.5 * scale)
    pot_h = 13.0 * scale
    pot_rx = 7.4 * scale
    # Riveted copper planter pot
    _iso_cylinder(cr, ax, ay, u, v, 0.0, pot_rx, pot_rx * 0.5, pot_h, "#4a2f1d", COPPER_MID, COPPER_DARK, steps=14)
    _iso_cylinder(cr, ax, ay, u, v, pot_h - 2.2 * scale, pot_rx * 1.15, pot_rx * 0.58, 2.6 * scale, BRASS_MID, COPPER_HI, COPPER_DARK, steps=14)

    cx, cy = proj(ax, ay, u, v, pot_h)
    if kind == "snake":
        blades = [(-5, 22, "#3c6c4d"), (-2, 26, "#4d875f"), (1.5, 23, "#335e43"), (4.5, 18, "#58956a"), (-3.5, 16, "#65a176")]
        for ox, h, col in blades:
            bx = cx + ox * scale
            pts = [(bx - 2.5 * scale, cy + 1.0), (bx, cy - h * scale), (bx + 2.5 * scale, cy + 1.0)]
            _fill_poly(cr, pts, hex_rgb(col))
            _stroke_poly(cr, pts, INK_RGB, 0.72, 0.75)
        return

    leaves = [
        (-11, -13, -0.7, 9.0, 5.2, "#346446"),
        (11, -12, 0.6, 8.8, 5.0, "#2b553b"),
        (-8, -21, -0.35, 9.5, 5.6, "#437d57"),
        (7, -22, 0.35, 9.2, 5.4, "#3b704e"),
        (0, -27, 0.0, 8.6, 5.5, "#539166"),
        (-2, -16, -0.1, 7.6, 4.4, "#48845c"),
    ]
    for ox, oy, ang, lr, lh, col in leaves:
        cr.save()
        cr.translate(cx + ox * scale, cy + oy * scale)
        cr.rotate(ang)
        pts = [
            (-lr * scale, 0.0),
            (-lr * 0.25 * scale, -lh * scale),
            (lr * 0.55 * scale, -lh * 0.65 * scale),
            (lr * scale, 0.0),
            (lr * 0.45 * scale, lh * 0.72 * scale),
            (-lr * 0.3 * scale, lh * 0.65 * scale),
        ]
        _fill_poly(cr, pts, hex_rgb(col))
        _stroke_poly(cr, pts, INK_RGB, 0.70, 0.75)
        cr.restore()


def _draw_brass_lamp(cr: Any, ax: float, ay: float, u: float, v: float, shade_col: str = "#f5cb75") -> None:
    import cairo

    _iso_contact_shadow(cr, ax, ay, u - 7, v - 7, 14, 14, 0.26, 1.5)
    _iso_cylinder(cr, ax, ay, u, v, 0.0, 6.5, 3.2, 2.4, BRASS_MID, BRASS_HI, BRASS_DARK, steps=14)
    bx, by = proj(ax, ay, u, v, 2.0)
    tx, ty = proj(ax, ay, u, v, 44.0)
    cr.save()
    cr.set_line_width(3.4)
    set_rgb(cr, INK_RGB, 0.85)
    cr.move_to(bx, by)
    cr.line_to(tx, ty)
    cr.stroke()
    cr.set_line_width(1.9)
    set_rgba(cr, BRASS_MID, 0.98)
    cr.move_to(bx, by)
    cr.line_to(tx, ty)
    cr.stroke()
    cr.restore()
    glow = cairo.RadialGradient(tx, ty + 14, 2, tx, ty + 18, 32)
    glow.add_color_stop_rgba(0.0, *hex_rgb("#ffd470"), 0.34)
    glow.add_color_stop_rgba(1.0, *hex_rgb("#ffd470"), 0.0)
    cr.set_source(glow)
    cr.arc(tx, ty + 18, 32, 0, math.tau)
    cr.fill()
    # Vintage green/amber banker-glass shade
    pts = [(tx - 8.5, ty + 5), (tx + 8.5, ty + 5), (tx + 5.5, ty - 8), (tx - 5.5, ty - 8)]
    _fill_poly(cr, pts, hex_rgb(shade_col))
    _stroke_poly(cr, pts, INK_RGB, 0.85, 1.0)


def _draw_wall_frame_a(cr: Any, ax: float, ay: float, u0: float, du: float, z0: float, dz: float, frame_col: str, bg_col: str) -> None:
    _iso_box(cr, ax, ay, u0, 0.0, z0, du, 2.2, dz, frame_col, shade_rgb(frame_col, 0.84), shade_rgb(frame_col, 0.62), outline_alpha=0.82)
    in_pts = [proj(ax, ay, u0 + 2.5, 2.3, z0 + 2.5), proj(ax, ay, u0 + du - 2.5, 2.3, z0 + 2.5), proj(ax, ay, u0 + du - 2.5, 2.3, z0 + dz - 2.5), proj(ax, ay, u0 + 2.5, 2.3, z0 + dz - 2.5)]
    _fill_poly(cr, in_pts, hex_rgb(bg_col))


def _draw_wall_frame_b(cr: Any, ax: float, ay: float, v0: float, dv: float, z0: float, dz: float, frame_col: str, bg_col: str) -> None:
    _iso_box(cr, ax, ay, 0.0, v0, z0, 2.2, dv, dz, frame_col, shade_rgb(frame_col, 0.84), shade_rgb(frame_col, 0.62), outline_alpha=0.82)
    in_pts = [proj(ax, ay, 2.3, v0 + 2.5, z0 + 2.5), proj(ax, ay, 2.3, v0 + dv - 2.5, z0 + 2.5), proj(ax, ay, 2.3, v0 + dv - 2.5, z0 + dz - 2.5), proj(ax, ay, 2.3, v0 + 2.5, z0 + dz - 2.5)]
    _fill_poly(cr, in_pts, hex_rgb(bg_col))


def _draw_scroll_rack(cr: Any, ax: float, ay: float, u: float, v: float) -> None:
    _iso_contact_shadow(cr, ax, ay, u - 9, v - 9, 18, 18, 0.28, 1.5)
    _iso_cylinder(cr, ax, ay, u, v, 0.0, 9.5, 4.8, 15.0, "#3a2518", COPPER_MID, COPPER_DARK, steps=14)
    for ox, h, col in [(-3.5, 9.5, "#f0ddb4"), (0.8, 11.5, "#d8f0f7"), (4.0, 8.2, "#e8cfa2")]:
        cx, cy = proj(ax, ay, u + ox, v, 15.0)
        pts = [(cx - 2.1, cy + 2.0), (cx - 1.2 + ox * 0.3, cy - h), (cx + 2.8 + ox * 0.3, cy - h), (cx + 2.1, cy + 2.0)]
        _fill_poly(cr, pts, hex_rgb(col))
        _stroke_poly(cr, pts, INK_RGB, 0.72, 0.75)


def _draw_prompt_lab_props(cr: Any, sp: dict[str, Any]) -> None:
    ax, ay = sp["ax"], sp["ay"]
    # Framed cyan blueprint board on wall B
    _draw_wall_frame_b(cr, ax, ay, 36.0, 82.0, 18.0, 30.0, BRASS_DARK, "#1e3d59")
    cr.save()
    cr.set_line_width(0.8)
    set_rgba(cr, "#8ce0f5", 0.72)
    for gv in (46, 62, 78, 94, 108):
        cr.move_to(*proj(ax, ay, 2.5, gv, 22))
        cr.line_to(*proj(ax, ay, 2.5, gv, 44))
    for gz in (26, 34, 41):
        cr.move_to(*proj(ax, ay, 2.5, 42, gz))
        cr.line_to(*proj(ax, ay, 2.5, 112, gz))
    cr.stroke()
    cr.restore()

    # Brass wall shelf with parchment rolls & ink bottles on wall A
    _iso_box(cr, ax, ay, 28.0, 0.0, 32.0, 86.0, 11.0, 3.0, "#754c2e", "#5b3922", "#3e2616")
    _iso_box(cr, ax, ay, 36.0, 2.0, 35.0, 14.0, 7.0, 4.2, "#ebd6a7", "#d3ba84", "#aa905c")
    _iso_box(cr, ax, ay, 58.0, 2.0, 35.0, 10.0, 7.0, 8.5, COPPER_MID, COPPER_HI, COPPER_DARK)
    _iso_box(cr, ax, ay, 78.0, 2.0, 35.0, 20.0, 7.0, 3.6, "#8a5a3a", "#6e462d", "#4f311e")

    # Small brass armillary sphere on wall B side (clear of Solène & badge)
    ex, ey = proj(ax, ay, 26.0, 36.0, 0.0)
    draw_steampunk_prop(cr, "armillary_sphere", ex, ey, scale=0.29, shadow=True, shadow_rx=14.0, shadow_ry=6.5)

    # Signature cyan blueprint drafting easel PNG between Solène & Théo
    dx_e, dy_e = proj(ax, ay, 116.0, 38.0, 0.0)
    draw_steampunk_prop(cr, "drafting_easel", dx_e, dy_e, scale=0.39, shadow=True, shadow_rx=28.0, shadow_ry=12.0)

    # Low oak credenza + rolled parchment barrel + brass lamp & plants
    _iso_contact_shadow(cr, ax, ay, 10.0, 146.0, 26.0, 38.0, 0.28, 2.0)
    _iso_box(cr, ax, ay, 10.0, 146.0, 0.0, 24.0, 38.0, 16.0, "#8f5e39", "#72492b", "#4e301c")
    _iso_box(cr, ax, ay, 14.0, 152.0, 16.0, 14.0, 12.0, 4.5, "#ebd6a7", "#d3ba84", "#aa905c")
    _draw_scroll_rack(cr, ax, ay, 198.0, 26.0)
    _draw_brass_lamp(cr, ax, ay, 214.0, 48.0, "#f5cf7a")
    _draw_plant(cr, ax, ay, 212.0, 174.0, 0.80, kind="monstera")


def _draw_armchair_burgundy(cr: Any, ax: float, ay: float, u: float, v: float) -> None:
    _iso_contact_shadow(cr, ax, ay, u - 2, v - 2, 26, 26, 0.30, 2.0)
    _iso_box(cr, ax, ay, u, v, 0.0, 22.0, 22.0, 9.5, "#7d2932", "#611f26", "#42141a")
    _iso_box(cr, ax, ay, u, v + 15.0, 9.5, 22.0, 7.0, 12.0, "#8c303a", "#6e242c", "#4b171d")
    _iso_box(cr, ax, ay, u, v, 9.5, 5.5, 22.0, 7.0, "#852d36", "#642028", "#44151a")
    _iso_box(cr, ax, ay, u + 16.5, v, 9.5, 5.5, 22.0, 7.0, "#852d36", "#642028", "#44151a")


def _draw_ceo_office_props(cr: Any, sp: dict[str, Any]) -> None:
    ax, ay = sp["ax"], sp["ay"]
    # Grand landscape painting on wall B in gilded brass frame
    _draw_wall_frame_b(cr, ax, ay, 56.0, 88.0, 20.0, 34.0, BRASS_MID, "#2c1e1a")
    sun_x, sun_y = proj(ax, ay, 2.6, 102.0, 42.0)
    cr.new_path()
    set_rgba(cr, "#f2b75e", 0.92)
    cr.arc(sun_x, sun_y, 6.2, 0, math.tau)
    cr.fill()
    m1 = [proj(ax, ay, 2.7, 60.0, 23.0), proj(ax, ay, 2.7, 86.0, 42.0), proj(ax, ay, 2.7, 114.0, 23.0)]
    m2 = [proj(ax, ay, 2.7, 88.0, 23.0), proj(ax, ay, 2.7, 118.0, 46.0), proj(ax, ay, 2.7, 140.0, 23.0)]
    _fill_poly(cr, m1, hex_rgb("#6d4633"))
    _fill_poly(cr, m2, hex_rgb("#43291e"))

    # Executive mahogany credenza along back-right wall (under arched window)
    _iso_contact_shadow(cr, ax, ay, 54.0, 8.0, 128.0, 22.0, 0.30, 2.5)
    _iso_box(cr, ax, ay, 54.0, 8.0, 0.0, 128.0, 20.0, 17.0, "#643a24", "#4f2d1b", "#381f13")
    for hu in (72, 108, 144):
        _iso_box(cr, ax, ay, hu, 28.0, 10.0, 11.0, 1.5, 1.8, BRASS_HI, BRASS_MID, BRASS_DARK, outline_alpha=0.55)
    _iso_box(cr, ax, ay, 66.0, 12.0, 17.0, 22.0, 12.0, 4.0, "#7b2d34", "#5e2228", "#40161b")
    _iso_box(cr, ax, ay, 96.0, 13.0, 17.0, 22.0, 10.0, 2.8, "#ebd6a7", "#cdb580", "#9c8555")

    # Hero wall clock brass PNG on back-right wall (right of arched window; live hands drawn in FX)
    draw_steampunk_prop(
        cr, "wall_clock_brass", _CEO_CLOCK_POS[0], _CEO_CLOCK_POS[1],
        scale=_CEO_CLOCK_POS[2], shadow=True, shadow_rx=18.0, shadow_ry=18.0,
        skew_y=0.48, scale_x=0.86,
    )

    # Grand brass armillary sphere standing gracefully clear of clock and armchair
    ax_s, ay_s = proj(ax, ay, 208.0, 68.0, 0.0)
    draw_steampunk_prop(cr, "armillary_sphere", ax_s, ay_s, scale=0.35, shadow=True, shadow_rx=16.0, shadow_ry=7.5)

    # Burgundy executive velvet sofa along wall B
    _iso_contact_shadow(cr, ax, ay, 10.0, 74.0, 30.0, 78.0, 0.30, 3.0)
    _iso_box(cr, ax, ay, 10.0, 74.0, 0.0, 26.0, 78.0, 11.0, "#7a2c35", "#602128", "#42151a")
    _iso_box(cr, ax, ay, 10.0, 74.0, 11.0, 8.5, 78.0, 14.0, "#8c333d", "#6e262e", "#4b181f")
    _iso_box(cr, ax, ay, 10.0, 74.0, 11.0, 26.0, 8.5, 9.0, "#842f38", "#65232b", "#45161c")
    _iso_box(cr, ax, ay, 10.0, 143.5, 11.0, 26.0, 8.5, 9.0, "#842f38", "#65232b", "#45161c")
    _iso_box(cr, ax, ay, 18.0, 86.0, 11.0, 6.5, 14.0, 10.0, BRASS_MID, "#b88435", BRASS_DARK)
    _iso_box(cr, ax, ay, 18.0, 128.0, 11.0, 6.5, 13.0, 9.5, "#3f5f5a", "#304a46", "#203330")

    # Burgundy guest armchair on front-right (leaves Aria & armillary sphere completely clear!)
    _draw_armchair_burgundy(cr, ax, ay, 198.0, 146.0)

    # Tall brass floor lamp & Victorian parlour plants
    _draw_brass_lamp(cr, ax, ay, 224.0, 24.0, "#ffdf85")
    _draw_plant(cr, ax, ay, 28.0, 24.0, 1.18, kind="monstera")
    _draw_plant(cr, ax, ay, 218.0, 196.0, 0.90, kind="monstera")


def _draw_research_lab_props(cr: Any, sp: dict[str, Any]) -> None:
    ax, ay = sp["ax"], sp["ay"]
    # Mahogany leather-bound bookcase on back-right wall
    _iso_contact_shadow(cr, ax, ay, 24.0, 4.0, 136.0, 22.0, 0.30, 2.5)
    _iso_box(cr, ax, ay, 24.0, 4.0, 0.0, 136.0, 18.0, 48.0, "#663e26", "#4f2e1c", "#351e12")
    book_cols = ["#7b2d34", "#3d6658", "#c89643", "#4c5c75", "#945238", "#6d5239", "#5c3b52", "#8e7348"]
    for sh_i, sz in enumerate((5.0, 19.0, 33.0)):
        recess = [proj(ax, ay, 28.0, 22.2, sz), proj(ax, ay, 156.0, 22.2, sz), proj(ax, ay, 156.0, 22.2, sz + 11.0), proj(ax, ay, 28.0, 22.2, sz + 11.0)]
        _fill_poly(cr, recess, hex_rgb("#26160f"))
        bu = 30.0
        bi = sh_i * 5
        while bu < 151.0:
            bw = 4.2 + (bi % 3) * 1.6
            bh = 7.2 + ((bi * 3) % 4) * 1.1
            tilt = 1.6 if (bi % 6 == 4) else 0.0
            bp = [
                proj(ax, ay, bu, 22.3, sz),
                proj(ax, ay, bu + bw, 22.3, sz),
                proj(ax, ay, bu + bw + tilt, 22.3, sz + bh),
                proj(ax, ay, bu + tilt, 22.3, sz + bh),
            ]
            _fill_poly(cr, bp, hex_rgb(book_cols[bi % len(book_cols)]), 0.96)
            _stroke_poly(cr, bp, INK_RGB, 0.55, 0.55)
            bu += bw + 1.8
            bi += 1
        _iso_box(cr, ax, ay, 26.0, 21.0, sz - 1.6, 132.0, 2.2, 1.8, "#8f5e39", "#6d4528", "#4d2f1a", outline_alpha=0.65)

    # Framed alchemical formula diagram on wall B
    _draw_wall_frame_b(cr, ax, ay, 36.0, 74.0, 22.0, 26.0, BRASS_DARK, "#243438")
    cr.save()
    cr.set_line_width(0.85)
    set_rgba(cr, "#8bd0c2", 0.78)
    for gv in (46, 62, 78, 94):
        cr.move_to(*proj(ax, ay, 2.5, gv, 26))
        cr.line_to(*proj(ax, ay, 2.5, gv, 44))
    for gz in (30, 38):
        cr.move_to(*proj(ax, ay, 2.5, 42, gz))
        cr.line_to(*proj(ax, ay, 2.5, 102, gz))
    cr.stroke()
    cr.restore()

    # Hero glowing alembic cluster PNG (amber, emerald & violet potions!) — clear of Noé & Kael
    al_x, al_y = proj(ax, ay, 42.0, 88.0, 0.0)
    draw_steampunk_prop(cr, "alembic_cluster", al_x, al_y, scale=0.41, shadow=True, shadow_rx=34.0, shadow_ry=15.0)

    # Parchment barrel, reading armchair, brass lamp & plant
    _draw_scroll_rack(cr, ax, ay, 178.0, 22.0)
    _draw_brass_lamp(cr, ax, ay, 20.0, 146.0, "#f5d380")
    _draw_plant(cr, ax, ay, 176.0, 208.0, 0.90, kind="monstera")


def _draw_dev_core_props(cr: Any, sp: dict[str, Any]) -> None:
    ax, ay = sp["ax"], sp["ay"]
    # Framed mechanical schematic board on wall A
    _draw_wall_frame_a(cr, ax, ay, 28.0, 108.0, 20.0, 30.0, BRASS_DARK, "#1b2833")
    cr.save()
    cr.set_line_width(0.85)
    set_rgba(cr, "#e8c47a", 0.65)
    for cu, blen in ((36, 36), (78, 48)):
        for rz in (40, 33, 26):
            cp = [proj(ax, ay, cu, 2.5, rz), proj(ax, ay, cu + blen, 2.5, rz), proj(ax, ay, cu + blen, 2.5, rz + 4.4), proj(ax, ay, cu, 2.5, rz + 4.4)]
            _fill_poly(cr, cp, hex_rgb("#c89643" if rz == 40 else ("#8bd0c2" if rz == 33 else "#efb780")), 0.68)
    cr.restore()

    # Large interlocking static brass gear behind dev_core boiler wall
    gx, gy = proj(ax, ay, 186.0, 2.0, 34.0)
    draw_iso_rotating_gear(cr, "gear_brass_lg", gx, gy, 54.0, angle=0.22, alpha=0.90, shadow=True, skew_y=0.48, scale_x=0.86)

    # Riveted copper pressure tank near back-left corner
    _iso_contact_shadow(cr, ax, ay, 10.0, 16.0, 18.0, 18.0, 0.28, 1.5)
    _iso_cylinder(cr, ax, ay, 19.0, 25.0, 0.0, 8.2, 4.1, 24.0, COPPER_HI, COPPER_MID, COPPER_DARK, steps=16)
    _iso_cylinder(cr, ax, ay, 19.0, 25.0, 8.0, 8.6, 4.3, 2.2, BRASS_MID, BRASS_HI, BRASS_DARK, steps=16)
    _iso_cylinder(cr, ax, ay, 19.0, 25.0, 18.0, 8.6, 4.3, 2.2, BRASS_MID, BRASS_HI, BRASS_DARK, steps=16)

    # Hero large boiler furnace PNG along wall A behind Samir (dev-ops)
    bf_x, bf_y = proj(ax, ay, 264.0, 26.0, 0.0)
    draw_steampunk_prop(cr, "boiler_furnace", bf_x, bf_y, scale=0.42, shadow=True, shadow_rx=28.0, shadow_ry=12.0)

    # Cute clockwork assistant bot standing cleanly in open upper-left pocket
    cb_x, cb_y = proj(ax, ay, 22.0, 84.0, 0.0)
    draw_steampunk_prop(cr, "clockwork_bot", cb_x, cb_y, scale=0.35, shadow=True, shadow_rx=13.0, shadow_ry=6.0)

    # Relay Vacuum-Tube Brass Cabinet at EXACT DEV_RACK_SPEC (keeps server_led_anchors!)
    rs = DEV_RACK_SPEC
    _iso_contact_shadow(cr, ax, ay, rs["u0"], rs["v0"], rs["du"], rs["dv"], 0.34, 3.0)
    _iso_box(cr, ax, ay, rs["u0"], rs["v0"], 0.0, rs["du"], rs["dv"], rs["dz"], "#4c392b", "#3a2a1f", "#271b14", edge_hi=0.34, outline_alpha=0.92, lw=1.15)
    # Brass corner caps on top
    _iso_box(cr, ax, ay, rs["u0"] - 1.0, rs["v0"] - 1.0, rs["dz"], rs["du"] + 2.0, rs["dv"] + 2.0, 2.6, BRASS_MID, BRASS_HI, BRASS_DARK, outline_alpha=0.80)
    # Front-left riveted relay bays (v = v0 + dv)
    vf = rs["v0"] + rs["dv"] + 0.3
    for i in range(5):
        z = 7.5 + i * 8.4
        bay = [proj(ax, ay, rs["u0"] + 3.0, vf, z), proj(ax, ay, rs["u0"] + rs["du"] - 3.0, vf, z), proj(ax, ay, rs["u0"] + rs["du"] - 3.0, vf, z + 6.4), proj(ax, ay, rs["u0"] + 3.0, vf, z + 6.4)]
        _fill_poly(cr, bay, hex_rgb("#261b15"))
        _stroke_poly(cr, bay, hex_rgb(BRASS_MID), 0.72, 0.75)
    # Right face copper ventilation louvers
    cr.save()
    cr.set_line_width(1.0)
    set_rgba(cr, COPPER_MID, 0.65)
    ur = rs["u0"] + rs["du"] + 0.3
    for z in range(8, 48, 5):
        cr.move_to(*proj(ax, ay, ur, rs["v0"] + 5.0, z))
        cr.line_to(*proj(ax, ay, ur, rs["v0"] + rs["dv"] - 5.0, z))
    cr.stroke()
    cr.restore()

    # Brass plants framing open workshop
    _draw_plant(cr, ax, ay, 362.0, 174.0, 0.96, kind="monstera")
    _draw_plant(cr, ax, ay, 28.0, 172.0, 0.80, kind="snake")


def _draw_review_arena_props(cr: Any, sp: dict[str, Any]) -> None:
    ax, ay = sp["ax"], sp["ay"]
    # Framed checklist parchment board on wall A
    _draw_wall_frame_a(cr, ax, ay, 32.0, 96.0, 22.0, 28.0, BRASS_DARK, "#261816")
    for idx_r, (rz, col) in enumerate(((41, "#8fd3a8"), (34, "#8fd3a8"), (27, "#f2cf84"))):
        dot_x, dot_y = proj(ax, ay, 40.0, 2.5, rz + 2.0)
        cr.new_path()
        set_rgba(cr, col, 0.95)
        cr.arc(dot_x, dot_y, 2.1, 0, math.tau)
        cr.fill()
        bp = [proj(ax, ay, 47.0, 2.5, rz), proj(ax, ay, 118.0 - idx_r * 10.0, 2.5, rz), proj(ax, ay, 118.0 - idx_r * 10.0, 2.5, rz + 3.2), proj(ax, ay, 47.0, 2.5, rz + 3.2)]
        _fill_poly(cr, bp, hex_rgb("#ebd6a7"), 0.72)

    # Compact oak & brass credenza along wall B
    _iso_contact_shadow(cr, ax, ay, 8.0, 32.0, 18.0, 62.0, 0.28, 2.0)
    _iso_box(cr, ax, ay, 8.0, 32.0, 0.0, 18.0, 62.0, 16.0, "#6b432b", "#543421", "#3b2316")
    for bv, col in [(40, "#c85252"), (48, "#4c8f68"), (56, "#d9a84e")]:
        _iso_box(cr, ax, ay, 12.0, bv, 16.0, 10.0, 5.5, 9.0, col)

    # Hero Vacuum-Tube Test Rack (3 glowing glass bell jars!)
    vr_x, vr_y = proj(ax, ay, 74.0, 36.0, 0.0)
    draw_steampunk_prop(cr, "vacuum_tube_rack", vr_x, vr_y, scale=0.40, shadow=True, shadow_rx=32.0, shadow_ry=14.0)

    # Hero 3-Dial Gauge & Telegraph Console PNG
    gc_x, gc_y = proj(ax, ay, 198.0, 38.0, 0.0)
    draw_steampunk_prop(cr, "gauge_console", gc_x, gc_y, scale=0.39, shadow=True, shadow_rx=34.0, shadow_ry=15.0)

    # Cute QA Clockwork Automaton standing right near the gauges
    cb_x, cb_y = proj(ax, ay, 286.0, 66.0, 0.0)
    draw_steampunk_prop(cr, "clockwork_bot", cb_x, cb_y, scale=0.35, shadow=True, shadow_rx=13.0, shadow_ry=6.0)

    # Compact round wooden inspection table centered on burgundy rug
    cu, cv, rx, ry = 158.0, 106.0, 26.0, 13.0
    _iso_contact_shadow(cr, ax, ay, cu - 24, cv - 24, 48, 48, 0.26, 1.5)
    _iso_cylinder(cr, ax, ay, cu, cv, 0.0, 10.0, 5.0, 3.0, BRASS_DARK, "#4f3624", "#332216", steps=14)
    _iso_cylinder(cr, ax, ay, cu, cv, 3.0, 4.2, 2.1, 13.0, BRASS_MID, BRASS_DARK, "#2e1f14", steps=12)
    _iso_cylinder(cr, ax, ay, cu, cv, 16.0, rx, ry, 3.6, "#7a4a2d", "#5c3620", "#3d2314", steps=24)
    _iso_box(cr, ax, ay, cu - 12, cv - 3, 19.6, 10.0, 7.0, 1.2, "#f0ddb4", outline_alpha=0.55)
    _iso_box(cr, ax, ay, cu + 4, cv - 4, 19.6, 9.0, 7.0, 1.2, "#8fd3a8", outline_alpha=0.55)

    _draw_plant(cr, ax, ay, 290.0, 196.0, 0.86, kind="monstera")


def _draw_context_ops_props(cr: Any, sp: dict[str, Any]) -> None:
    ax, ay = sp["ax"], sp["ay"]
    # Riveted leather & copper archive cabinets along wall B
    _iso_contact_shadow(cr, ax, ay, 8.0, 26.0, 24.0, 118.0, 0.30, 2.5)
    for cv, lbl_col in [(26.0, "#8cc8b8"), (64.0, BRASS_HI), (102.0, COPPER_HI)]:
        _iso_box(cr, ax, ay, 8.0, cv, 0.0, 22.0, 34.0, 38.0, "#5c4331", "#473224", "#302117")
        for dz in (5.0, 16.0, 27.0):
            df = [proj(ax, ay, 30.3, cv + 3.0, dz), proj(ax, ay, 30.3, cv + 31.0, dz), proj(ax, ay, 30.3, cv + 31.0, dz + 8.5), proj(ax, ay, 30.3, cv + 3.0, dz + 8.5)]
            _fill_poly(cr, df, hex_rgb("#36251a"))
            _stroke_poly(cr, df, INK_RGB, 0.72, 0.7)
            tag = [proj(ax, ay, 30.6, cv + 11.0, dz + 3.2), proj(ax, ay, 30.6, cv + 23.0, dz + 3.2), proj(ax, ay, 30.6, cv + 23.0, dz + 6.0), proj(ax, ay, 30.6, cv + 11.0, dz + 6.0)]
            _fill_poly(cr, tag, hex_rgb(lbl_col), 0.92)

    # Framed pressure-memory chart on wall A
    _draw_wall_frame_a(cr, ax, ay, 30.0, 74.0, 18.0, 26.0, BRASS_DARK, "#1a2826")
    for bu, bh, col in [(38, 13, "#8cc8b8"), (52, 18, "#8fd3a8"), (66, 10, BRASS_HI), (80, 16, COPPER_HI), (92, 9, "#8cc8b8")]:
        bp = [proj(ax, ay, bu, 2.5, 22.0), proj(ax, ay, bu + 8.0, 2.5, 22.0), proj(ax, ay, bu + 8.0, 2.5, 22.0 + bh), proj(ax, ay, bu, 2.5, 22.0 + bh)]
        _fill_poly(cr, bp, hex_rgb(col), 0.88)

    # Compact steam accumulator furnace PNG behind Victor (memory-scribe)
    bf_x, bf_y = proj(ax, ay, 128.0, 26.0, 0.0)
    draw_steampunk_prop(cr, "boiler_furnace", bf_x, bf_y, scale=0.33, shadow=True, shadow_rx=22.0, shadow_ry=10.0)

    # Decorative brass gear resting against right wall panel
    gx, gy = proj(ax, ay, 190.0, 22.0, 16.0)
    draw_iso_rotating_gear(cr, "gear_brass_md", gx, gy, 32.0, angle=0.5, alpha=0.92, shadow=True, skew_y=0.45, scale_x=0.86)

    _draw_plant(cr, ax, ay, 198.0, 178.0, 0.88, kind="snake")
    _draw_plant(cr, ax, ay, 22.0, 174.0, 0.80, kind="snake")


def _draw_usage_obs_props(cr: Any, sp: dict[str, Any]) -> None:
    ax, ay = sp["ax"], sp["ay"]
    # Framed burn-rate telegraph graph on wall B
    _draw_wall_frame_b(cr, ax, ay, 118.0, 68.0, 20.0, 25.0, BRASS_DARK, "#241913")
    cr.save()
    cr.set_line_width(1.6)
    set_rgba(cr, "#f0b476", 0.94)
    pts = [proj(ax, ay, 2.6, v, z) for v, z in [(124, 24), (138, 32), (150, 28), (164, 39), (176, 36), (182, 42)]]
    cr.move_to(*pts[0])
    for px, py in pts[1:]:
        cr.line_to(px, py)
    cr.stroke()
    cr.restore()

    # Hero Gauge & Telegraph Console PNG on left-back corner
    gc_x, gc_y = proj(ax, ay, 30.0, 56.0, 0.0)
    draw_steampunk_prop(cr, "gauge_console", gc_x, gc_y, scale=0.36, shadow=True, shadow_rx=28.0, shadow_ry=12.0)

    # Mini brass armillary trophy sphere on right side
    ar_x, ar_y = proj(ax, ay, 172.0, 32.0, 0.0)
    draw_steampunk_prop(cr, "armillary_sphere", ar_x, ar_y, scale=0.28, shadow=True, shadow_rx=13.0, shadow_ry=6.0)

    # Cute Clockwork Auditor Bot in left-front pocket (clear of Damien & Inès)
    cb_x, cb_y = proj(ax, ay, 32.0, 162.0, 0.0)
    draw_steampunk_prop(cr, "clockwork_bot", cb_x, cb_y, scale=0.34, shadow=True, shadow_rx=13.0, shadow_ry=6.0)

    # Small oak side counter along wall A right corner
    _iso_contact_shadow(cr, ax, ay, 148.0, 8.0, 42.0, 18.0, 0.26, 2.0)
    _iso_box(cr, ax, ay, 148.0, 8.0, 0.0, 42.0, 18.0, 15.0, "#8c5b37", "#6f4628", "#4e301b")
    _draw_brass_lamp(cr, ax, ay, 182.0, 194.0, "#f5cf7a")
    _draw_plant(cr, ax, ay, 24.0, 198.0, 0.80, kind="monstera")


def draw_iso_room(cr: Any, room_id: str) -> None:
    sp = ROOMS_ISO[room_id]
    _draw_slab_and_shadow(cr, sp, rid=room_id)
    _draw_floor(cr, sp)
    _draw_rug(cr, room_id, sp)
    _draw_walls(cr, room_id, sp)
    if room_id == "prompt_lab":
        _draw_prompt_lab_props(cr, sp)
    elif room_id == "ceo_office":
        _draw_ceo_office_props(cr, sp)
    elif room_id == "research_lab":
        _draw_research_lab_props(cr, sp)
    elif room_id == "dev_core":
        _draw_dev_core_props(cr, sp)
    elif room_id == "review_arena":
        _draw_review_arena_props(cr, sp)
    elif room_id == "context_ops":
        _draw_context_ops_props(cr, sp)
    elif room_id == "usage_obs":
        _draw_usage_obs_props(cr, sp)


def draw_console_arms(cr: Any) -> None:
    """Brass pressure conduits joining the bottom consoles & HUD bands to their rooms."""
    connections = [
        ("context_ops", [(486, 986, 514, 986), (486, 1034, 514, 1034)]),
        ("usage_obs", [(1406, 986, 1434, 986), (1406, 1034, 1434, 1034)]),
    ]
    for _rid, segs in connections:
        for x1, y1, x2, y2 in segs:
            cr.save()
            cr.set_line_width(6.2)
            set_rgb(cr, INK_RGB, 0.88)
            cr.move_to(x1, y1)
            cr.line_to(x2, y2)
            cr.stroke()
            cr.set_line_width(3.6)
            set_rgba(cr, COPPER_MID, 0.96)
            cr.move_to(x1, y1)
            cr.line_to(x2, y2)
            cr.stroke()
            cr.set_line_width(1.1)
            set_rgba(cr, BRASS_HI, 0.78)
            cr.move_to(x1, y1 - 0.9)
            cr.line_to(x2, y2 - 0.9)
            cr.stroke()
            for px in (x1, x2):
                _draw_rivet(cr, px, y1, r=2.8)
            cr.restore()


# ---------------------------------------------------------------------------
# Steampunk HUD bands (hud_boiler_bar.png & hud_tube_bank.png)
# ---------------------------------------------------------------------------


def draw_iso_hud_bands_static(cr: Any) -> None:
    """Blit the 2x PNG boiler bar and vacuum tube bank cleanly beneath CONSOLE_RECTS."""
    import cairo

    bx1, by1, bx2, by2 = BOILER_HUD_RECT
    tx1, ty1, tx2, ty2 = TUBE_BANK_HUD_RECT

    # Welded vertical brass connector pipes seated directly into the boiler & tube-bank collars
    for x_stub, y_end in (
        (bx1 + 66, 1101.0),
        (bx2 - 66, 1109.0),
        (tx1 + 66, 1101.0),
        (tx2 - 66, 1096.0),
    ):
        cr.save()
        cr.set_line_width(6.6)
        set_rgb(cr, INK_RGB, 0.90)
        cr.move_to(x_stub, 1074.0)
        cr.line_to(x_stub, y_end)
        cr.stroke()
        cr.set_line_width(3.8)
        set_rgba(cr, COPPER_MID, 0.98)
        cr.move_to(x_stub, 1074.0)
        cr.line_to(x_stub, y_end)
        cr.stroke()
        cr.set_line_width(1.1)
        set_rgba(cr, BRASS_HI, 0.72)
        cr.move_to(x_stub - 1.0, 1075.0)
        cr.line_to(x_stub - 1.0, y_end - 1.0)
        cr.stroke()
        # Top & bottom brass flange rings
        for fy in (1076.5, y_end - 2.0):
            _rounded_rect_path(cr, x_stub - 5.2, fy - 1.8, 10.4, 3.6, 1.2)
            set_rgba(cr, BRASS_MID, 0.98)
            cr.fill_preserve()
            set_rgb(cr, INK_RGB, 0.85)
            cr.set_line_width(0.8)
            cr.stroke()
        cr.restore()

    for name, (rx1, ry1, rx2, ry2) in (("hud_boiler_bar", BOILER_HUD_RECT), ("hud_tube_bank", TUBE_BANK_HUD_RECT)):
        surf = load_steampunk_surface(name)
        if surf is None:
            rounded_rect_pts = (rx1, ry1, rx2 - rx1, ry2 - ry1)
            _rounded_rect_path(cr, *rounded_rect_pts, 10.0)
            set_rgba(cr, "#241913", 0.92)
            cr.fill_preserve()
            set_rgba(cr, BRASS_MID, 0.65)
            cr.set_line_width(1.2)
            cr.stroke()
            continue
        meta = get_steampunk_asset_meta(name)
        w = _safe_float(meta.get("width"), float(surf.get_width()), min_val=1.0)
        h = _safe_float(meta.get("height"), float(surf.get_height()), min_val=1.0)
        sc = min((rx2 - rx1) / w, (ry2 - ry1) / h)
        dx = rx1 + ((rx2 - rx1) - w * sc) * 0.5
        dy = ry1 + ((ry2 - ry1) - h * sc) * 0.5
        cr.save()
        cr.set_operator(cairo.OPERATOR_OVER)
        cr.translate(dx, dy)
        cr.scale(sc, sc)
        cr.set_source_surface(surf, 0.0, 0.0)
        cr.get_source().set_filter(cairo.FILTER_BILINEAR)
        cr.paint()
        cr.restore()

    # Crisp micro brass legend plates beneath the 5 vacuum tubes (5h, 7j, 3P5, 3P7, CAC)
    tm = get_steampunk_asset_meta("hud_tube_bank")
    tw = _safe_float(tm.get("width"), 900.0, min_val=1.0)
    th = _safe_float(tm.get("height"), 136.0, min_val=1.0)
    tsc = min((tx2 - tx1) / tw, (ty2 - ty1) / th)
    tox = tx1 + ((tx2 - tx1) - tw * tsc) * 0.5
    toy = ty1 + ((ty2 - ty1) - th * tsc) * 0.5
    tubes = tm.get("tubes") if isinstance(tm.get("tubes"), list) else []
    labels = ("5h", "7j", "3P5", "3P7", "CAC")
    cr.save()
    cr.set_operator(cairo.OPERATOR_OVER)
    cr.select_font_face("Sans", 0, 1)  # bold
    cr.set_font_size(7.6)
    for idx, lbl in enumerate(labels):
        cx_png = _safe_float(tubes[idx].get("center_x"), 265.0 + idx * 130.0) if idx < len(tubes) and isinstance(tubes[idx], dict) else (265.0 + idx * 130.0)
        lx = tox + cx_png * tsc
        ly = toy + 109.0 * tsc
        pw, ph = 24.0, 10.5
        _rounded_rect_path(cr, lx - pw * 0.5, ly - ph * 0.5, pw, ph, 2.5)
        set_rgba(cr, "#241913", 0.94)
        cr.fill_preserve()
        set_rgba(cr, BRASS_MID, 0.85)
        cr.set_line_width(0.8)
        cr.stroke()
        ext = cr.text_extents(lbl)
        set_rgba(cr, BRASS_HI, 0.98)
        cr.move_to(lx - ext.width * 0.5 - ext.x_bearing, ly - ext.height * 0.5 - ext.y_bearing)
        cr.show_text(lbl)
    cr.restore()


def _draw_analog_needle(
    cr: Any, cx: float, cy: float, radius: float, fraction: float, start_deg: float, end_deg: float, col: str = "#d63b2f"
) -> None:
    frac = _clamp01(fraction)
    ang = math.radians(start_deg + (end_deg - start_deg) * frac)
    nx = cx + math.cos(ang) * radius
    ny = cy + math.sin(ang) * radius
    bx = cx - math.cos(ang) * (radius * 0.24)
    by = cy - math.sin(ang) * (radius * 0.24)
    cr.save()
    cr.set_line_cap(1)
    cr.set_line_width(2.6)
    set_rgb(cr, INK_RGB, 0.72)
    cr.move_to(bx + 0.6, by + 0.8)
    cr.line_to(nx + 0.6, ny + 0.8)
    cr.stroke()
    cr.set_line_width(1.65)
    set_rgba(cr, col, 0.98)
    cr.move_to(bx, by)
    cr.line_to(nx, ny)
    cr.stroke()
    cr.new_path()
    set_rgba(cr, BRASS_DARK, 1.0)
    cr.arc(cx, cy, 3.0, 0.0, math.tau)
    cr.fill()
    cr.new_path()
    set_rgba(cr, BRASS_HI, 0.95)
    cr.arc(cx - 0.5, cy - 0.5, 1.3, 0.0, math.tau)
    cr.fill()
    cr.restore()


def draw_iso_hud_bands_fx(
    cr: Any,
    sat_pct: float,
    sat_color: str,
    tube_levels: tuple[float, float, float, float, float],
    tube_colors: tuple[str, str, str, str, str],
    pressure_pct: float,
    t: float,
    draw_boiler: bool = True,
    draw_tubes: bool = True,
) -> None:
    """Draw live sight-glass liquid, analog needles, and 5 glowing vacuum tubes (OPERATOR_OVER)."""
    import cairo

    cr.save()
    cr.set_operator(cairo.OPERATOR_OVER)

    # 1. Left: Boiler bar (context saturation)
    if draw_boiler:
        meta = get_steampunk_asset_meta("hud_boiler_bar")
        w = _safe_float(meta.get("width"), 900.0, min_val=1.0)
        h = _safe_float(meta.get("height"), 136.0, min_val=1.0)
        rx1, ry1, rx2, ry2 = BOILER_HUD_RECT
        sc = min((rx2 - rx1) / w, (ry2 - ry1) / h)
        ox = rx1 + ((rx2 - rx1) - w * sc) * 0.5
        oy = ry1 + ((ry2 - ry1) - h * sc) * 0.5

        sg = meta.get("sight_glass_rect") if isinstance(meta.get("sight_glass_rect"), dict) else {}
        gx = ox + _safe_float(sg.get("x"), 240.0) * sc
        gy = oy + _safe_float(sg.get("y"), 52.0) * sc
        gw = _safe_float(sg.get("w"), 470.0, min_val=1.0) * sc
        gh = _safe_float(sg.get("h"), 32.0, min_val=1.0) * sc
        frac = _clamp01(_safe_float(sat_pct, 0.0) / 100.0)
        if frac > 0.005:
            fw = max(6.0, gw * frac)
            pulse = 0.86 + 0.14 * math.sin(t * 2.6)
            cr.save()
            _rounded_rect_path(cr, gx + 1.0, gy + 1.0, max(1.0, gw - 2.0), max(1.0, gh - 2.0), 5.0)
            cr.clip()
            lg = cairo.LinearGradient(gx, gy, gx, gy + gh)
            base_rgb = hex_rgb(sat_color)
            lg.add_color_stop_rgba(0.0, *mix_rgb(base_rgb, (1.0, 0.96, 0.80), 0.45), 0.88 * pulse)
            lg.add_color_stop_rgba(0.50, *base_rgb, 0.92 * pulse)
            lg.add_color_stop_rgba(1.0, *mix_rgb(base_rgb, INK_RGB, 0.35), 0.95 * pulse)
            cr.set_source(lg)
            cr.rectangle(gx, gy, fw, gh)
            cr.fill()
            # Bright meniscus edge
            cr.set_line_width(1.6)
            set_rgba(cr, "#fff3cf", 0.72 * pulse)
            cr.move_to(gx + fw - 1.0, gy + 1.5)
            cr.line_to(gx + fw - 1.0, gy + gh - 1.5)
            cr.stroke()
            # Gentle glass highlight shimmer across upper edge
            cr.set_line_width(1.1)
            set_rgba(cr, "#fff6de", 0.32)
            cr.move_to(gx + 4.0, gy + 3.2)
            cr.line_to(gx + gw - 4.0, gy + 3.2)
            cr.stroke()
            # Rising bubbles strictly clipped inside the liquid column (hidden when too narrow)
            if fw >= 16.0:
                cr.rectangle(gx + 1.0, gy + 1.0, fw - 2.0, max(1.0, gh - 2.0))
                cr.clip()
                span = max(8.0, fw - 10.0)
                for bi in range(4):
                    bx = gx + 5.0 + ((bi * 57.0 + t * 14.0) % span)
                    by = gy + gh * (0.28 + 0.48 * (0.5 + 0.5 * math.sin(t * 2.4 + bi * 1.9)))
                    cr.new_path()
                    set_rgba(cr, "#fff3cf", 0.48 * pulse)
                    cr.arc(bx, by, 1.5, 0.0, math.tau)
                    cr.fill()
            cr.restore()

        dc = meta.get("dial_center") if isinstance(meta.get("dial_center"), dict) else {}
        sw = meta.get("dial_sweep_deg") if isinstance(meta.get("dial_sweep_deg"), dict) else {}
        ir = _safe_float(meta.get("dial_inner_radius"), 38.0, min_val=4.0) * sc
        jitter = math.sin(t * 4.5) * 0.008 * (0.4 + frac)
        _draw_analog_needle(
            cr, ox + _safe_float(dc.get("x"), 94.0) * sc, oy + _safe_float(dc.get("y"), 68.0) * sc, ir * 0.86,
            frac + jitter, _safe_float(sw.get("start"), -225.0), _safe_float(sw.get("end"), 45.0), col="#c8372d",
        )

    # 2. Right: Vacuum Tube Bank (gemini_5h, gemini_7d, 3p_5h, 3p_7d, cache_pct)
    if draw_tubes:
        meta = get_steampunk_asset_meta("hud_tube_bank")
        w = _safe_float(meta.get("width"), 900.0, min_val=1.0)
        h = _safe_float(meta.get("height"), 136.0, min_val=1.0)
        rx1, ry1, rx2, ry2 = TUBE_BANK_HUD_RECT
        sc = min((rx2 - rx1) / w, (ry2 - ry1) / h)
        ox = rx1 + ((rx2 - rx1) - w * sc) * 0.5
        oy = ry1 + ((ry2 - ry1) - h * sc) * 0.5

        raw_tubes = meta.get("tubes")
        tubes = raw_tubes if isinstance(raw_tubes, list) and raw_tubes else [
            {"center_x": 265.0 + i * 130.0, "center_y": 52.0, "glow_rx": 34.0, "glow_ry": 38.0, "bulb_radius": 25.5}
            for i in range(5)
        ]
        for idx, tb in enumerate(tubes[:5]):
            if not isinstance(tb, dict):
                continue
            lvl = _clamp01(tube_levels[idx])
            col = tube_colors[idx]
            tcx = ox + _safe_float(tb.get("center_x"), 265.0 + idx * 130.0) * sc
            tcy = oy + _safe_float(tb.get("center_y"), 52.0) * sc
            grx = _safe_float(tb.get("glow_rx"), 34.0, min_val=2.0) * sc
            gry = _safe_float(tb.get("glow_ry"), 38.0, min_val=2.0) * sc
            pulse = 0.86 + 0.14 * math.sin(t * 2.8 + idx * 1.15)
            # Semantic glow floor keeps critical/warn tubes vibrantly legible even at 0–14%
            sem_floor = 0.58 if col == "#e07268" else (0.50 if col == "#f0c26b" else 0.36)
            intensity = max(sem_floor, 0.24 + 0.76 * lvl) * pulse
            cr.save()
            cr.translate(tcx, tcy)
            cr.scale(1.0, gry / max(1.0, grx))
            rg = cairo.RadialGradient(0.0, 0.0, 1.0, 0.0, 0.0, grx)
            rg.add_color_stop_rgba(0.0, *hex_rgb("#fff6cf"), 0.58 * intensity)
            rg.add_color_stop_rgba(0.45, *hex_rgb(col), 0.72 * intensity)
            rg.add_color_stop_rgba(1.0, *hex_rgb(col), 0.0)
            cr.set_source(rg)
            cr.arc(0.0, 0.0, grx, 0.0, math.tau)
            cr.fill()
            cr.restore()

            # Glowing vertical tungsten filament inside bell jar
            cr.save()
            cr.set_line_cap(1)
            cr.set_line_width(1.7)
            set_rgba(cr, "#fff2c2", max(sem_floor, 0.34 + 0.66 * lvl) * pulse)
            cr.move_to(tcx, tcy + gry * 0.34)
            cr.line_to(tcx, tcy - gry * (0.08 + 0.34 * max(0.35 if sem_floor >= 0.50 else 0.0, lvl)))
            cr.stroke()
            cr.restore()

        dc = meta.get("dial_center") if isinstance(meta.get("dial_center"), dict) else {}
        sw = meta.get("dial_sweep_deg") if isinstance(meta.get("dial_sweep_deg"), dict) else {}
        ir = _safe_float(meta.get("dial_inner_radius"), 38.0, min_val=4.0) * sc
        p_frac = _clamp01(_safe_float(pressure_pct, 0.0) / 100.0)
        jitter = math.sin(t * 3.9 + 1.4) * 0.009 * (0.35 + p_frac)
        _draw_analog_needle(
            cr, ox + _safe_float(dc.get("x"), 94.0) * sc, oy + _safe_float(dc.get("y"), 68.0) * sc, ir * 0.86,
            p_frac + jitter, _safe_float(sw.get("start"), -225.0), _safe_float(sw.get("end"), 45.0), col="#c8372d",
        )

    cr.restore()


# ---------------------------------------------------------------------------
# Dynamic steampunk clockwork FX (rotating gears, CEO clock hands & steam puffs)
# ---------------------------------------------------------------------------


def draw_iso_dynamic_fx(
    cr: Any,
    t: float,
    clip: tuple[float, float, float, float] | None = None,
    clip_rects: list[tuple[float, float, float, float]] | None = None,
) -> None:
    """Draw animated gears, CEO wall clock hands & rising steam puffs (OPERATOR_OVER)."""
    import cairo

    def _hit(x1: float, y1: float, x2: float, y2: float) -> bool:
        if clip_rects is not None:
            return any(not (x2 < rx1 or rx2 < x1 or y2 < ry1 or ry2 < y1) for rx1, ry1, rx2, ry2 in clip_rects)
        if clip is None:
            return True
        return not (x2 < clip[0] or clip[2] < x1 or y2 < clip[1] or clip[3] < y1)

    cr.save()
    cr.set_operator(cairo.OPERATOR_OVER)

    # 1. Central interlocking clockwork trio with dark cast-iron mounting bracket behind axles
    if _hit(900, 776, 1038, 870):
        g0, g1, g2 = _ANIMATED_GEARS[:3]
        cr.save()
        cr.set_line_cap(1)
        cr.set_line_width(12.0)
        set_rgb(cr, INK_RGB, 0.90)
        cr.move_to(g1["cx"], g1["cy"])
        cr.line_to(g0["cx"], g0["cy"])
        cr.line_to(g2["cx"], g2["cy"])
        cr.stroke()
        cr.set_line_width(8.2)
        set_rgba(cr, IRON_DARK, 0.98)
        cr.move_to(g1["cx"], g1["cy"])
        cr.line_to(g0["cx"], g0["cy"])
        cr.line_to(g2["cx"], g2["cy"])
        cr.stroke()
        cr.restore()

        for g in _ANIMATED_GEARS[:3]:
            ang = t * float(g["speed"]) + float(g["phase"])
            draw_iso_rotating_gear(
                cr, g["name"], g["cx"], g["cy"], g["diam"], ang, alpha=g["alpha"], shadow=True
            )
        for g in _ANIMATED_GEARS[:3]:
            _draw_rivet(cr, g["cx"], g["cy"], r=2.6)

    # 2. Wall rotating gears on dev_core & ceo_office
    for g in _ANIMATED_GEARS[3:]:
        r = g["diam"] * 0.62
        if _hit(g["cx"] - r, g["cy"] - r, g["cx"] + r, g["cy"] + r):
            ang = t * float(g["speed"]) + float(g["phase"])
            draw_iso_rotating_gear(
                cr, g["name"], g["cx"], g["cy"], g["diam"], ang, alpha=g["alpha"],
                shadow=True, skew_y=float(g.get("skew_y", 0.0)), scale_x=float(g.get("scale_x", 1.0)),
            )

    # 3. Live clock hands on CEO wall_clock_brass
    ccx, ccy, csc = _CEO_CLOCK_POS
    if _hit(ccx - 24, ccy - 24, ccx + 24, ccy + 24):
        cr.save()
        cr.translate(ccx, ccy)
        cr.transform(cairo.Matrix(1.0, 0.48, 0.0, 1.0, 0.0, 0.0))
        cr.scale(0.86, 1.0)
        m_ang = t * 0.08 - math.pi * 0.30
        h_ang = m_ang / 12.0 - math.pi * 0.65
        cr.set_line_cap(1)
        cr.set_line_width(1.7)
        set_rgb(cr, INK_RGB, 0.94)
        cr.move_to(0.0, 0.0)
        cr.line_to(math.cos(h_ang) * 7.2 * csc / 0.27, math.sin(h_ang) * 7.2 * csc / 0.27)
        cr.stroke()
        cr.set_line_width(1.15)
        cr.move_to(0.0, 0.0)
        cr.line_to(math.cos(m_ang) * 10.6 * csc / 0.27, math.sin(m_ang) * 10.6 * csc / 0.27)
        cr.stroke()
        cr.new_path()
        set_rgba(cr, BRASS_DARK, 1.0)
        cr.arc(0.0, 0.0, 1.6, 0.0, math.tau)
        cr.fill()
        cr.restore()

    # 4. Gentle rising steam puffs at boilers, alembic, tube rack & central valve
    for sp in _ANIMATED_STEAM_SPOTS:
        sx1, sy1, sx2, sy2 = _steam_dirty_bounds(sp)
        if _hit(sx1, sy1, sx2, sy2):
            draw_iso_steam_puff(
                cr, sp["cx"], sp["cy"], t, phase=float(sp["phase"]),
                scale=float(sp["scale"]), alpha=float(sp["alpha"]), variant=str(sp["variant"]),
            )

    cr.restore()


# ---------------------------------------------------------------------------
# Tea & Steam Lounge ("Salon de Thé & Vapeur" — two floating decks & brass bridge)
# ---------------------------------------------------------------------------


def _draw_mini_pouf(
    cr: Any, ax: float, ay: float, u: float, v: float, base_col: str, hi_col: str, sh_col: str, scale: float = 0.50
) -> None:
    cx, cy = proj(ax, ay, u, v, 0.0)
    cr.save()
    cr.translate(cx, cy)
    cr.scale(scale, scale)
    _iso_contact_shadow(cr, 0.0, 0.0, -14, -14, 28, 28, 0.26, 2.0)
    base = [(-16, -2), (-11, 7), (2, 9), (15, 5), (17, -4), (10, -12), (-5, -14)]
    top_pt = (-2, -20)
    mid_pt = (2, -11)
    _fill_poly(cr, base, hex_rgb(base_col))
    for pts, col in (
        ([base[0], base[1], mid_pt, top_pt], hi_col),
        ([base[1], base[2], base[3], mid_pt], base_col),
        ([base[3], base[4], base[5], mid_pt], sh_col),
        ([base[5], base[6], top_pt, mid_pt], base_col),
        ([base[6], base[0], top_pt], hi_col),
    ):
        _fill_poly(cr, pts, hex_rgb(col))
        _stroke_poly(cr, pts, INK_RGB, 0.65, 0.85)
    cr.restore()


def _draw_lounge_bridge(cr: Any) -> None:
    x_l, x_r = 124.0, 172.0
    y_t, y_b = 608.0, 716.0

    sh_pts = [(x_l + 6.0, y_t + 14.0), (x_r + 12.0, y_t + 14.0), (x_r + 10.0, y_b + 6.0), (x_l + 4.0, y_b + 6.0)]
    _fill_poly(cr, sh_pts, INK_RGB, 0.30)

    for bx in (x_l + 2.0, x_r - 7.0):
        beam = [(bx, y_t), (bx + 5.0, y_t), (bx + 5.0, y_b - 2.0), (bx, y_b - 2.0)]
        _fill_poly(cr, beam, hex_rgb("#3e271a"))
        _stroke_poly(cr, beam, INK_RGB, 0.82, 0.9)

    apron = [(x_l, 598.0), (148.0, 610.0), (x_r, 598.0), (x_r, y_t + 4.0), (x_l, y_t + 4.0)]
    _fill_poly(cr, apron, hex_rgb("#8e623c"))
    _stroke_poly(cr, apron, INK_RGB, 0.85, 0.95)

    plank_n = 9
    dy_step = (y_b - y_t) / plank_n
    for i in range(plank_n):
        py0 = y_t + i * dy_step + 1.0
        py1 = py0 + dy_step - 2.2
        col = "#9e7046" if i % 2 == 0 else "#8b603b"
        _fill_poly(cr, [(x_l, py1), (x_r, py1), (x_r, py1 + 4.0), (x_l, py1 + 4.0)], hex_rgb("#4c3220"))
        plank = [(x_l, py0), (x_r, py0), (x_r, py1), (x_l, py1)]
        _fill_poly(cr, plank, hex_rgb(col))
        _stroke_poly(cr, plank, INK_RGB, 0.78, 0.85)
        cr.save()
        cr.set_line_width(0.8)
        set_rgba(cr, BRASS_HI, 0.25)
        cr.move_to(x_l + 1.5, py0 + 0.6)
        cr.line_to(x_r - 1.5, py0 + 0.6)
        cr.stroke()
        cr.restore()

    # Brass handrails & turned finial posts
    posts = [(x_l + 2.0, 604.0), (x_r - 2.0, 604.0), (x_l + 2.0, y_b - 6.0), (x_r - 2.0, y_b - 6.0)]
    for side_x in (x_l + 2.0, x_r - 2.0):
        cr.save()
        cr.set_line_width(3.4)
        set_rgb(cr, INK_RGB, 0.88)
        cr.move_to(side_x, 594.0)
        cr.line_to(side_x, y_b - 18.0)
        cr.stroke()
        cr.set_line_width(1.9)
        set_rgba(cr, BRASS_MID, 0.98)
        cr.move_to(side_x, 594.0)
        cr.line_to(side_x, y_b - 18.0)
        cr.stroke()
        cr.set_line_width(1.1)
        set_rgba(cr, BRASS_HI, 0.75)
        cr.move_to(side_x, 599.5)
        cr.line_to(side_x, y_b - 12.5)
        cr.stroke()
        cr.restore()

    for px, py in posts:
        cr.new_path()
        set_rgba(cr, "#422a1c", 0.98)
        cr.rectangle(px - 2.4, py - 14.0, 4.8, 15.0)
        cr.fill_preserve()
        set_rgb(cr, INK_RGB, 0.85)
        cr.set_line_width(0.8)
        cr.stroke()
        _draw_rivet(cr, px, py - 14.5, r=2.8)


def _draw_lounge_top_props(cr: Any, sp: dict[str, Any]) -> None:
    ax, ay = sp["ax"], sp["ay"]
    cu, cv, rx, ry = 60.0, 62.0, 46.0, 23.0
    _fill_poly(cr, _iso_ellipse_pts(ax, ay, cu + 1.0, cv + 1.0, rx + 2.0, ry + 1.0), INK_RGB, 0.24)
    rug_outer = _iso_ellipse_pts(ax, ay, cu, cv, rx, ry)
    _fill_poly(cr, rug_outer, hex_rgb("#762f35"), 0.92)
    _stroke_poly(cr, rug_outer, hex_rgb(BRASS_MID), 0.85, 1.6)
    _stroke_poly(cr, rug_outer, INK_RGB, 0.60, 0.8)

    # Framed brass tea menu chalkboard on wall A
    _draw_wall_frame_a(cr, ax, ay, 24.0, 56.0, 23.0, 17.0, BRASS_DARK, "#221813")
    for z, col, ln in ((35.0, BRASS_HI, 32.0), (30.5, COPPER_HI, 24.0), (26.5, "#8fd3a8", 28.0)):
        cr.save()
        cr.set_line_width(1.2)
        set_rgba(cr, col, 0.86)
        cr.move_to(*proj(ax, ay, 30.0, 2.5, z))
        cr.line_to(*proj(ax, ay, 30.0 + ln, 2.5, z))
        cr.stroke()
        cr.restore()

    # Floating mahogany shelf on wall B with tea tins
    _iso_box(cr, ax, ay, 0.0, 24.0, 27.0, 8.0, 44.0, 2.4, "#754c2e", "#5b3922", "#3e2616")
    _iso_cylinder(cr, ax, ay, 4.2, 34.0, 29.4, 2.5, 1.3, 4.5, BRASS_MID, BRASS_HI, BRASS_DARK, steps=10)
    _iso_cylinder(cr, ax, ay, 4.2, 46.0, 29.4, 2.4, 1.2, 5.2, "#4d7d6e", "#6da694", "#36594e", steps=10)
    _iso_cylinder(cr, ax, ay, 4.2, 58.0, 29.4, 2.6, 1.3, 3.8, COPPER_MID, COPPER_HI, COPPER_DARK, steps=10)

    # Brass & marble tea counter along wall A
    _iso_contact_shadow(cr, ax, ay, 14.0, 2.0, 80.0, 16.0, 0.28, 1.8)
    _iso_box(cr, ax, ay, 14.0, 2.0, 0.0, 80.0, 14.0, 13.0, "#754c2e", "#593821", "#3c2414")
    _iso_box(cr, ax, ay, 13.0, 1.5, 13.0, 82.0, 15.5, 2.2, "#ead7b8", "#cfb892", "#a58d67")

    # Hero brass Samovar set PNG on tea counter (sits cleanly above agents!)
    sv_x, sv_y = proj(ax, ay, 54.0, 10.0, 15.2)
    draw_steampunk_prop(cr, "samovar_set", sv_x, sv_y, scale=0.28, shadow=True, shadow_rx=14.0, shadow_ry=6.0)

    # Porcelain teacups & pastry stand
    _iso_cylinder(cr, ax, ay, 24.0, 9.0, 15.2, 2.6, 1.3, 3.2, "#4e3422", "#faf0dc", "#cfbda0", steps=10)
    _iso_cylinder(cr, ax, ay, 82.0, 9.0, 15.2, 5.6, 2.8, 1.4, BRASS_MID, "#d4a652", BRASS_DARK, steps=14)
    _iso_cylinder(cr, ax, ay, 80.0, 8.2, 16.6, 2.2, 1.1, 2.0, "#e5b25d", "#d49840", "#9c6d28", steps=10)

    # Burgundy velvet sofa along wall B
    _iso_contact_shadow(cr, ax, ay, 2.0, 24.0, 18.0, 48.0, 0.28, 1.8)
    _iso_box(cr, ax, ay, 2.0, 24.0, 0.0, 16.0, 48.0, 8.5, "#7d2d35", "#612228", "#42161b")
    _iso_box(cr, ax, ay, 2.0, 24.0, 8.5, 5.5, 48.0, 9.5, "#8f353e", "#6d262d", "#49181e")
    _iso_box(cr, ax, ay, 2.0, 24.0, 8.5, 16.0, 5.5, 6.0, "#853038", "#65232a", "#45161b")
    _iso_box(cr, ax, ay, 2.0, 66.5, 8.5, 16.0, 5.5, 6.0, "#853038", "#65232a", "#45161b")

    # Small round café table between memory-scribe & systems-architect
    _iso_contact_shadow(cr, ax, ay, 76.0, 72.0, 20.0, 20.0, 0.24, 1.2)
    _iso_cylinder(cr, ax, ay, 86.0, 82.0, 0.0, 2.8, 1.4, 7.5, BRASS_DARK, "#472f1c", "#2d1d11", steps=10)
    _iso_cylinder(cr, ax, ay, 86.0, 82.0, 7.5, 10.5, 5.2, 2.2, "#9d6a3e", "#7c522f", "#56381f", steps=16)
    _iso_cylinder(cr, ax, ay, 83.0, 80.5, 9.7, 1.9, 1.0, 2.4, "#4e3422", "#faf0dc", "#cfbda0", steps=10)

    _draw_plant(cr, ax, ay, 104.0, 15.0, 0.56, kind="monstera")
    _draw_plant(cr, ax, ay, 14.0, 100.0, 0.50, kind="snake")
    _draw_mini_pouf(cr, ax, ay, 100.0, 74.0, "#6d3a46", "#874a58", "#4d2730", scale=0.44)


def _draw_lounge_bot_props(cr: Any, sp: dict[str, Any]) -> None:
    ax, ay = sp["ax"], sp["ay"]
    cu, cv, rx, ry = 58.0, 58.0, 52.0, 26.0
    _fill_poly(cr, _iso_ellipse_pts(ax, ay, cu + 1.0, cv + 1.0, rx + 2.0, ry + 1.0), INK_RGB, 0.24)
    outer = _iso_ellipse_pts(ax, ay, cu, cv, rx, ry)
    _fill_poly(cr, outer, hex_rgb("#5a2d34"), 0.92)
    _stroke_poly(cr, outer, hex_rgb(BRASS_MID), 0.85, 1.6)
    inner = _iso_ellipse_pts(ax, ay, cu, cv, rx - 8.0, ry - 4.0)
    _stroke_poly(cr, inner, hex_rgb(BRASS_HI), 0.45, 0.9)

    _draw_mini_pouf(cr, ax, ay, 18.0, 40.0, "#3b6b56", "#4d8a6f", "#284b3c", scale=0.42)
    _draw_mini_pouf(cr, ax, ay, 40.0, 18.0, "#6d3a34", "#8a4b43", "#4c2622", scale=0.42)

    # Central low round oak tea table + miniature brass samovar centerpiece
    _iso_contact_shadow(cr, ax, ay, 42.0, 42.0, 32.0, 32.0, 0.28, 1.6)
    _iso_cylinder(cr, ax, ay, 58.0, 58.0, 0.0, 4.2, 2.1, 7.5, BRASS_DARK, "#472f1c", "#2d1d11", steps=12)
    _iso_cylinder(cr, ax, ay, 58.0, 58.0, 7.5, 16.5, 8.2, 2.6, "#a67042", "#845732", "#5d3b20", steps=20)
    sv_x, sv_y = proj(ax, ay, 58.0, 58.0, 10.1)
    draw_steampunk_prop(cr, "samovar_set", sv_x, sv_y, scale=0.22, shadow=True, shadow_rx=11.0, shadow_ry=5.0)

    _draw_plant(cr, ax, ay, 10.0, 106.0, 0.40, kind="snake")
    _draw_plant(cr, ax, ay, 106.0, 10.0, 0.42, kind="monstera")


def draw_iso_lounge_static(cr: Any) -> None:
    """Draw the static architecture, brass bridge, samovars & furniture of the Tea & Steam Lounge."""
    _draw_slab_and_shadow(cr, LOUNGE_DECK_TOP, rid="lounge_top")
    _draw_floor(cr, LOUNGE_DECK_TOP)
    _draw_walls(cr, "lounge_top", LOUNGE_DECK_TOP)
    _draw_lounge_top_props(cr, LOUNGE_DECK_TOP)

    _draw_lounge_bridge(cr)

    _draw_slab_and_shadow(cr, LOUNGE_DECK_BOT, rid="lounge_bot")
    _draw_floor(cr, LOUNGE_DECK_BOT)
    _draw_lounge_bot_props(cr, LOUNGE_DECK_BOT)


def draw_iso_lounge_fx(cr: Any, t: float, active: bool) -> None:
    """Draw animated Edison amber string lights, glow pools & samovar steam puffs (pure OPERATOR_OVER)."""
    import cairo

    cr.save()
    cr.set_operator(cairo.OPERATOR_OVER)

    glow_alpha = 0.16 if active else 0.05
    for cx, cy, rx, ry in ((148.0, 550.0, 108.0, 58.0), (148.0, 768.0, 110.0, 56.0)):
        cr.save()
        cr.translate(cx, cy)
        cr.scale(1.0, ry / rx)
        rg = cairo.RadialGradient(0.0, 0.0, 10.0, 0.0, 0.0, rx)
        rg.add_color_stop_rgba(0.0, *hex_rgb("#f0b462"), glow_alpha)
        rg.add_color_stop_rgba(0.65, *hex_rgb("#f5d484"), glow_alpha * 0.42)
        rg.add_color_stop_rgba(1.0, *hex_rgb("#f5d484"), 0.0)
        cr.set_source(rg)
        cr.arc(0.0, 0.0, rx, 0.0, math.tau)
        cr.fill()
        cr.restore()

    # Edison warm string bulbs across top walls & bridge
    strands = [
        ((32.0, 506.0), (88.0, 482.0), (148.0, 450.0), 5),
        ((148.0, 450.0), (208.0, 482.0), (264.0, 506.0), 5),
        ((126.0, 594.0), (148.0, 616.0), (170.0, 594.0), 4),
    ]
    for bi, (p0, p1, p2, count) in enumerate(strands):
        cr.save()
        cr.set_line_width(1.0)
        set_rgba(cr, "#2d1f16", 0.85 if active else 0.52)
        cr.move_to(p0[0], p0[1])
        cr.curve_to(
            p0[0] + (p1[0] - p0[0]) * 0.65, p1[1] + 5.0,
            p2[0] + (p1[0] - p2[0]) * 0.65, p1[1] + 5.0,
            p2[0], p2[1],
        )
        cr.stroke()
        cr.restore()

        for i in range(1, count):
            u = i / float(count)
            iu = 1.0 - u
            bx = iu * iu * p0[0] + 2.0 * iu * u * p1[0] + u * u * p2[0]
            by = iu * iu * p0[1] + 2.0 * iu * u * (p1[1] + 4.5) + u * u * p2[1]
            twinkle = 0.78 + 0.22 * math.sin(t * 2.4 + bi * 1.9 + i * 1.3)
            if active:
                bg = cairo.RadialGradient(bx, by, 0.5, bx, by, 11.0)
                bg.add_color_stop_rgba(0.0, *hex_rgb("#fff1b8"), 0.58 * twinkle)
                bg.add_color_stop_rgba(0.5, *hex_rgb("#f0a448"), 0.20 * twinkle)
                bg.add_color_stop_rgba(1.0, *hex_rgb("#f0a448"), 0.0)
                cr.set_source(bg)
                cr.arc(bx, by, 11.0, 0.0, math.tau)
                cr.fill()
                cr.new_path()
                set_rgba(cr, "#fff6d2", 0.96 * twinkle)
                cr.arc(bx, by, 2.3, 0.0, math.tau)
                cr.fill()
            else:
                cr.new_path()
                set_rgba(cr, "#9c7a52", 0.62)
                cr.arc(bx, by, 1.8, 0.0, math.tau)
                cr.fill()

    # Soft samovar PNG steam wisps rising from both terraces (OPERATOR_OVER)
    draw_iso_steam_puff(cr, 192.0, 476.0, t, phase=0.4, scale=0.20, alpha=0.44 if active else 0.22, variant="a")
    draw_iso_steam_puff(cr, 148.0, 728.0, t, phase=1.8, scale=0.18, alpha=0.42 if active else 0.20, variant="b")

    cr.restore()


# ---------------------------------------------------------------------------
# Steampunk illustrated characters (sepia ink, vests, brass buttons & goggles)
# ---------------------------------------------------------------------------


def draw_iso_character(
    cr: Any,
    agent: dict[str, Any],
    cx: float,
    cy: float,
    t: float,
    phase: float,
    scale: float = 1.0,
    active: bool = False,
    hovered: bool = False,
    holding_cup: bool = False,
    status: str | None = None,
) -> None:
    """Draw sepia-inked steampunk character centered on (cx, cy), optionally holding tea."""
    color = agent["color"]
    skin = agent["skin"]
    hair = agent["hair"]
    acc = agent.get("accessory")
    eff_status = status if status is not None else ("working" if active else "idle")
    eff_active = active or eff_status in ("working", "thinking", "reviewing")
    bob = (
        math.sin(t * 1.85 + phase) * 0.9
        if holding_cup
        else math.sin(t * (4.8 if eff_status == "working" else 1.7) + phase) * (1.7 if eff_active else 0.7)
    )

    cr.save()
    cr.translate(cx, cy)
    if scale != 1.0:
        cr.scale(scale, scale)

    # Standing contact shadow & tailored trousers when in lounge
    if holding_cup:
        cr.save()
        cr.translate(0.0, 2.5)
        cr.scale(1.0, 0.45)
        cr.new_path()
        cr.arc(0.0, 0.0, 15.0, 0.0, math.tau)
        set_rgb(cr, INK_RGB, 0.36)
        cr.fill()
        cr.restore()
        if hovered:
            cr.save()
            cr.translate(0.0, 2.5)
            cr.scale(1.0, 0.45)
            cr.new_path()
            cr.arc(0.0, 0.0, 17.5, 0.0, math.tau)
            set_rgba(cr, BRASS_HI, 0.90)
            cr.set_line_width(2.4)
            cr.stroke()
            cr.restore()
        l_pts = [(-9.5, -13.0), (-2.0, -13.0), (-2.2, 1.0), (-9.2, 1.0)]
        r_pts = [(2.0, -13.0), (9.5, -13.0), (9.2, 1.0), (2.2, 1.0)]
        _fill_poly(cr, l_pts, hex_rgb("#3f2e24"))
        _fill_poly(cr, r_pts, hex_rgb("#2e2018"))
        _stroke_poly(cr, l_pts, INK_RGB, 0.85, 1.0)
        _stroke_poly(cr, r_pts, INK_RGB, 0.85, 1.0)
        _rounded_rect_path(cr, -10.8, 0.0, 9.2, 4.2, 2.0)
        _rounded_rect_path(cr, 1.6, 0.0, 9.2, 4.2, 2.0)
        set_rgba(cr, "#24160f", 0.98)
        cr.fill()

    ty = -33.0 + bob * 0.55
    # Tweed / leather waistcoat tinted toward agent color (keeps every agent recognizable!)
    vest_rgb = mix_rgb(hex_rgb(color), hex_rgb("#5c3d28"), 0.28)
    torso_l = [(-14.0, ty + 2.0), (0.0, ty + 5.0), (-1.0, ty + 22.0), (-13.0, ty + 20.0)]
    torso_r = [(0.0, ty + 5.0), (14.0, ty + 2.0), (13.0, ty + 20.0), (-1.0, ty + 22.0)]
    collar_top = [(-12.0, ty - 1.0), (12.0, ty - 1.0), (14.0, ty + 2.0), (0.0, ty + 5.0), (-14.0, ty + 2.0)]
    _fill_poly(cr, torso_l, vest_rgb)
    _fill_poly(cr, torso_r, mix_rgb(vest_rgb, INK_RGB, 0.28))
    _fill_poly(cr, collar_top, mix_rgb(vest_rgb, (1.0, 0.92, 0.78), 0.18))
    _stroke_poly(cr, torso_l, INK_RGB, 0.90, 1.05)
    _stroke_poly(cr, torso_r, INK_RGB, 0.90, 1.05)
    _stroke_poly(cr, collar_top, INK_RGB, 0.85, 0.95)

    # Cream Victorian shirt V-front & brass waistcoat buttons
    shirt = [(-4.8, ty + 1.0), (4.8, ty + 1.0), (0.0, ty + 9.5)]
    _fill_poly(cr, shirt, hex_rgb("#f2e4c7"), 0.96)
    _stroke_poly(cr, shirt, INK_RGB, 0.65, 0.75)
    for by_btn in (ty + 12.2, ty + 16.5):
        cr.new_path()
        set_rgba(cr, BRASS_HI, 0.95)
        cr.arc(-0.4, by_btn, 1.15, 0.0, math.tau)
        cr.fill()
    if acc == "tie":
        tie = [(0.0, ty + 3.0), (-2.6, ty + 12.0), (0.0, ty + 16.5), (2.6, ty + 12.0)]
        _fill_poly(cr, tie, hex_rgb("#5e242a"), 0.96)
        _stroke_poly(cr, tie, INK_RGB, 0.75, 0.7)

    # Neck
    cr.new_path()
    set_rgb(cr, shade_rgb(skin, 0.88))
    cr.rectangle(-3.2, ty - 5.5, 6.4, 7.0)
    cr.fill()

    # Head with crisp sepia ink outline
    hy = ty - 15.0 + bob * 0.45
    cr.new_path()
    set_rgba(cr, skin, 1.0)
    cr.arc(0.0, hy, 12.6, 0, math.tau)
    cr.fill_preserve()
    set_rgb(cr, INK_RGB, 0.90)
    cr.set_line_width(1.15)
    cr.stroke()
    cr.save()
    cr.new_path()
    cr.arc(0.0, hy, 12.1, -math.pi * 0.35, math.pi * 0.48)
    cr.close_path()
    set_rgb(cr, (0.28, 0.14, 0.08), 0.12)
    cr.fill()
    cr.restore()

    # Faceted illustrated hair cap with sepia contour
    hair_pts = [
        (-13.0, hy - 1.5),
        (-12.0, hy - 10.5),
        (-3.0, hy - 14.5),
        (8.0, hy - 12.5),
        (13.2, hy - 4.0),
        (12.2, hy - 0.5),
        (5.5, hy - 6.8),
        (-4.0, hy - 6.2),
        (-11.2, hy + 0.5),
    ]
    _fill_poly(cr, hair_pts, hex_rgb(hair))
    _stroke_poly(cr, hair_pts, INK_RGB, 0.90, 1.1)

    # Blush & tiny smile
    set_rgba(cr, "#d97875", 0.34)
    for ox in (-6.8, 6.8):
        cr.new_path()
        cr.arc(ox, hy + 4.2, 2.0, 0, math.tau)
        cr.fill()
    cr.new_path()
    cr.set_line_width(1.1)
    set_rgb(cr, INK_RGB, 0.78)
    cr.arc(0.0, hy + 4.0, 3.0 if holding_cup else 2.8, 0.18 * math.pi, 0.82 * math.pi)
    cr.stroke()

    # Blinking eyes
    blink = math.sin(t * 0.85 + phase * 3.0) > 0.985
    set_rgb(cr, INK_RGB, 0.96)
    if blink:
        cr.new_path()
        cr.set_line_width(1.5)
        cr.move_to(-6.0, hy + 1.2)
        cr.line_to(-2.4, hy + 1.2)
        cr.move_to(2.4, hy + 1.2)
        cr.line_to(6.0, hy + 1.2)
        cr.stroke()
    else:
        for ox in (-4.2, 4.2):
            cr.new_path()
            cr.arc(ox, hy + 1.2, 1.75, 0, math.tau)
            cr.fill()

    # Steampunk accessories: round brass spectacles, aviator goggles & leather caps
    if acc == "glasses":
        set_rgba(cr, BRASS_MID, 0.96)
        cr.set_line_width(1.55)
        for ox in (-4.4, 4.4):
            cr.new_path()
            cr.arc(ox, hy + 1.2, 3.7, 0, math.tau)
            cr.stroke()
        cr.new_path()
        cr.move_to(-0.7, hy + 1.2)
        cr.line_to(0.7, hy + 1.2)
        cr.stroke()
    elif acc == "headphones":
        # Brass-rimmed pilot/engineer headphones
        cr.set_line_width(2.6)
        set_rgb(cr, INK_RGB, 0.95)
        cr.new_path()
        cr.arc(0.0, hy - 0.8, 13.8, math.pi * 1.05, math.pi * 1.95)
        cr.stroke()
        cr.set_line_width(1.4)
        set_rgba(cr, BRASS_MID, 0.95)
        cr.new_path()
        cr.arc(0.0, hy - 0.8, 13.8, math.pi * 1.08, math.pi * 1.92)
        cr.stroke()
        for ex in (-16.0, 11.2):
            _rounded_rect_path(cr, ex, hy - 4.0, 4.8, 9.2, 2.2)
            set_rgba(cr, COPPER_MID, 0.96)
            cr.fill_preserve()
            set_rgb(cr, INK_RGB, 0.88)
            cr.set_line_width(0.95)
            cr.stroke()
    elif acc == "cap":
        # Tweed newsboy / aviator cap with brass goggles resting on brow!
        _rounded_rect_path(cr, -12.5, hy - 14.0, 25.0, 7.6, 3.6)
        set_rgb(cr, mix_rgb(hex_rgb(color), hex_rgb("#5e402a"), 0.35), 0.98)
        cr.fill_preserve()
        set_rgb(cr, INK_RGB, 0.90)
        cr.set_line_width(1.0)
        cr.stroke()
        visor = [(-2.0, hy - 8.2), (16.0, hy - 6.8), (11.0, hy - 4.2), (-3.0, hy - 6.2)]
        _fill_poly(cr, visor, hex_rgb("#422a1b"))
        _stroke_poly(cr, visor, INK_RGB, 0.88, 0.9)
        for ox in (-5.0, 5.0):
            cr.new_path()
            cr.arc(ox, hy - 10.2, 3.1, 0, math.tau)
            set_rgba(cr, "#8ce0f5", 0.72)
            cr.fill_preserve()
            set_rgba(cr, BRASS_MID, 0.98)
            cr.set_line_width(1.25)
            cr.stroke()
    elif acc == "beanie":
        # Retro knit cap with brass goggles band
        cr.new_path()
        cr.arc(0.0, hy - 5.8, 12.4, math.pi, math.tau)
        set_rgb(cr, mix_rgb(hex_rgb(color), hex_rgb("#5e3f28"), 0.30), 0.96)
        cr.fill_preserve()
        set_rgb(cr, INK_RGB, 0.90)
        cr.set_line_width(1.05)
        cr.stroke()
        cr.new_path()
        cr.arc(0.0, hy - 18.8, 3.4, 0, math.tau)
        set_rgba(cr, "#f2dfb5", 0.98)
        cr.fill_preserve()
        set_rgb(cr, INK_RGB, 0.85)
        cr.set_line_width(0.85)
        cr.stroke()
    elif acc == "crown_pin":
        # Ornate brass astrolabe crown pin for CEO Aria
        crown = [(-5.8, hy - 12.8), (-3.4, hy - 20.2), (0.0, hy - 15.2), (3.4, hy - 20.2), (5.8, hy - 12.8)]
        _fill_poly(cr, crown, hex_rgb(BRASS_HI))
        _stroke_poly(cr, crown, INK_RGB, 0.92, 1.0)

    # Steaming porcelain/brass teacup held in hand when on tea break
    if holding_cup:
        sip = math.sin(t * 1.4 + phase) * 1.5
        cup_x = 12.5
        cup_y = ty + 10.5 + sip
        cr.new_path()
        set_rgba(cr, skin, 0.96)
        cr.arc(-13.2, ty + 17.5, 3.2, 0.0, math.tau)
        cr.fill_preserve()
        set_rgb(cr, INK_RGB, 0.78)
        cr.set_line_width(0.8)
        cr.stroke()

        _rounded_rect_path(cr, cup_x - 3.6, cup_y - 3.2, 7.2, 7.8, 1.5)
        set_rgba(cr, "#f5ead2", 0.98)
        cr.fill_preserve()
        set_rgb(cr, INK_RGB, 0.85)
        cr.set_line_width(0.85)
        cr.stroke()
        cr.save()
        cr.set_line_width(1.2)
        set_rgba(cr, BRASS_MID, 0.98)
        cr.new_path()
        cr.arc(cup_x + 3.6, cup_y + 0.5, 2.2, -math.pi * 0.5, math.pi * 0.5)
        cr.stroke()
        cr.restore()
        cr.new_path()
        set_rgba(cr, "#6e3f24", 0.98)
        cr.arc(cup_x, cup_y - 2.6, 2.3, 0.0, math.tau)
        cr.fill()
        cr.new_path()
        set_rgba(cr, skin, 0.98)
        cr.arc(cup_x - 1.2, cup_y + 2.0, 3.0, 0.0, math.tau)
        cr.fill()
        st_off = math.sin(t * 2.8 + phase) * 1.6
        cr.save()
        cr.set_line_width(1.2)
        cr.set_line_cap(1)
        set_rgba(cr, "#fff2d4", 0.60)
        cr.move_to(cup_x, cup_y - 5.0)
        cr.curve_to(cup_x + st_off, cup_y - 9.5, cup_x - st_off, cup_y - 13.0, cup_x, cup_y - 16.5)
        cr.stroke()
        cr.restore()

    cr.restore()


def draw_iso_desk_chair(
    cr: Any,
    agent: dict[str, Any],
    status: str,
    t: float,
    phase: float,
    hovered: bool,
    room_accent: str,
    occupied: bool = True,
    _part: str = "all",
) -> None:
    """Draw the leather/brass armchair and mahogany desk with oscilloscope & telegraph."""
    dx, dy = agent_anchor(agent["id"])
    color = agent["color"]
    skin = agent["skin"]
    active = occupied and status in ("working", "thinking", "reviewing")
    bob = (
        math.sin(t * (4.8 if status == "working" else 1.7) + phase) * (1.7 if active else 0.7)
        if occupied
        else 0.0
    )

    if _part in ("all", "chair"):
        cr.save()
        cr.translate(dx, dy + 6.0)
        cr.scale(1.0, 0.48)
        cr.new_path()
        cr.arc(0, 0, 34.0, 0, math.tau)
        set_rgb(cr, INK_RGB, 0.34)
        cr.fill()
        cr.restore()

        # Brass swivel 5-leg pedestal
        cr.save()
        cr.set_line_width(2.4)
        cr.set_line_cap(1)
        set_rgba(cr, BRASS_DARK, 0.96)
        for ang in (0.4, 1.6, 2.8, 4.1, 5.3):
            cr.move_to(dx, dy + 2.0)
            cr.line_to(dx + math.cos(ang) * 14.0, dy + 2.0 + math.sin(ang) * 6.5)
        cr.stroke()
        cr.restore()
        cr.new_path()
        set_rgba(cr, BRASS_MID, 0.96)
        cr.rectangle(dx - 2.0, dy - 12.0, 4.0, 14.0)
        cr.fill()

        # Tufted leather backrest
        chair_col = mix_rgb(hex_rgb(color), hex_rgb("#4f2822"), 0.50)
        back_pts = [
            (dx - 16.0, dy - 42.0 + bob * 0.2),
            (dx + 16.0, dy - 42.0 + bob * 0.2),
            (dx + 14.0, dy - 14.0),
            (dx - 14.0, dy - 14.0),
        ]
        _fill_poly(cr, back_pts, chair_col if occupied else mix_rgb(chair_col, INK_RGB, 0.25))
        _stroke_poly(cr, back_pts, hex_rgb(BRASS_HI if hovered else BRASS_MID), 0.92 if hovered else 0.55, 1.3)
        _stroke_poly(cr, back_pts, INK_RGB, 0.88, 1.0)

        seat_pts = [(dx - 14.0, dy - 15.0), (dx + 14.0, dy - 15.0), (dx + 12.0, dy - 9.0), (dx - 12.0, dy - 9.0)]
        _fill_poly(cr, seat_pts, mix_rgb(chair_col, INK_RGB, 0.26))
        _stroke_poly(cr, seat_pts, INK_RGB, 0.80, 0.9)

    if _part not in ("all", "desk"):
        return

    # Mahogany & brass-trimmed desk (keeps face & torso completely visible!)
    top_y = dy - 1.5
    desk_h = 5.0
    cr.save()
    cr.set_line_width(2.6)
    set_rgb(cr, INK_RGB, 0.92)
    for lx in (dx - 34.0, dx + 34.0):
        cr.move_to(lx, top_y + desk_h)
        cr.line_to(lx, dy + 17.5)
    cr.stroke()
    cr.set_line_width(1.6)
    set_rgba(cr, BRASS_DARK, 0.96)
    for lx in (dx - 34.0, dx + 34.0):
        cr.move_to(lx, top_y + desk_h)
        cr.line_to(lx, dy + 17.5)
    cr.stroke()
    cr.restore()

    d_shadow = [(dx - 41.0, top_y + 15.0 + desk_h), (dx + 43.0, top_y + 15.0 + desk_h), (dx + 40.0, top_y + 20.0 + desk_h), (dx - 38.0, top_y + 20.0 + desk_h)]
    _fill_poly(cr, d_shadow, INK_RGB, 0.30)
    d_top = [(dx - 38.0, top_y - 6.0), (dx + 38.0, top_y - 6.0), (dx + 42.0, top_y + 11.0), (dx - 42.0, top_y + 11.0)]
    d_front = [(dx - 42.0, top_y + 11.0), (dx + 42.0, top_y + 11.0), (dx + 42.0, top_y + 11.0 + desk_h), (dx - 42.0, top_y + 11.0 + desk_h)]
    _fill_poly(cr, d_front, hex_rgb("#4f311e"))
    _stroke_poly(cr, d_front, INK_RGB, 0.88, 1.0)
    _fill_poly(cr, d_top, hex_rgb("#9a683e"))
    _stroke_poly(cr, d_top, hex_rgb(BRASS_HI if hovered else BRASS_MID), 0.92 if hovered else 0.60, 1.25)
    _stroke_poly(cr, d_top, INK_RGB, 0.88, 0.95)
    # Brass front rail glint
    cr.save()
    cr.set_line_width(1.2)
    set_rgba(cr, BRASS_HI, 0.62)
    cr.move_to(dx - 40.5, top_y + 11.0)
    cr.line_to(dx + 40.5, top_y + 11.0)
    cr.stroke()
    cr.restore()

    # Brass typewriter / telegraph key panel on desk
    kb = [(dx - 16.0, top_y + 2.0), (dx + 10.0, top_y + 2.0), (dx + 11.5, top_y + 7.5), (dx - 17.5, top_y + 7.5)]
    _fill_poly(cr, kb, hex_rgb("#2c1e15"))
    _stroke_poly(cr, kb, hex_rgb(BRASS_MID), 0.80, 0.8)
    for kx_i in range(-12, 8, 5):
        cr.new_path()
        set_rgba(cr, BRASS_HI, 0.82)
        cr.arc(dx + kx_i, top_y + 4.8, 1.15, 0.0, math.tau)
        cr.fill()
    # Brass telegraph paddle on right
    cr.new_path()
    set_rgba(cr, BRASS_MID, 0.96)
    cr.arc(dx + 18.0, top_y + 5.0, 2.6, 0, math.tau)
    cr.fill_preserve()
    set_rgb(cr, INK_RGB, 0.85)
    cr.set_line_width(0.8)
    cr.stroke()

    # Brass-bezel Oscilloscope monitor angled slightly off-center (never covers face!)
    scr_col = "#e87860" if (occupied and status == "reviewing") else ("#8fd3a8" if active else "#473b2f")
    mx0 = dx - 32.0
    my0 = top_y - 4.0
    cr.new_path()
    set_rgba(cr, BRASS_DARK, 0.96)
    cr.rectangle(mx0 + 9.0, my0 + 2.0, 4.0, 7.0)
    cr.fill()
    mon_out = [(mx0, my0 - 11.0), (mx0 + 22.0, my0 - 14.0), (mx0 + 22.0, my0 + 3.0), (mx0, my0 + 6.0)]
    _fill_poly(cr, mon_out, hex_rgb("#241913"))
    _stroke_poly(cr, mon_out, hex_rgb(BRASS_MID), 0.96, 1.8)
    _stroke_poly(cr, mon_out, INK_RGB, 0.88, 0.9)
    if active:
        pulse = 0.56 + 0.30 * math.sin(t * 4.2 + phase)
        mon_in = [(mx0 + 2.4, my0 - 8.5), (mx0 + 19.6, my0 - 11.2), (mx0 + 19.6, my0 + 0.8), (mx0 + 2.4, my0 + 3.5)]
        _fill_poly(cr, mon_in, hex_rgb(scr_col), pulse)
        # Oscilloscope waveform line
        cr.save()
        cr.set_line_width(1.1)
        set_rgba(cr, "#fff6d6", 0.88)
        cr.move_to(mx0 + 3.5, my0 - 3.5)
        for sx_i in range(1, 6):
            wv = math.sin(t * 8.0 + phase + sx_i * 1.4) * 2.2
            cr.line_to(mx0 + 3.5 + sx_i * 2.9, my0 - 3.5 - sx_i * 0.4 + wv)
        cr.stroke()
        cr.restore()
        # Tight warm oscilloscope spill confined cleanly to the desk surface
        cr.new_path()
        set_rgba(cr, scr_col, 0.18)
        cr.arc(mx0 + 11.0, top_y - 1.0, 8.2, 0, math.tau)
        cr.fill()

    if not occupied:
        return

    # Miniature warm brass banker lamp / porcelain tea cup on right corner
    cr.new_path()
    set_rgba(cr, "#f5ead2", 0.96)
    cr.arc(dx + 31.0, top_y + 3.5, 4.1, 0, math.tau)
    cr.fill_preserve()
    set_rgb(cr, INK_RGB, 0.80)
    cr.set_line_width(0.8)
    cr.stroke()
    cr.new_path()
    set_rgba(cr, "#6e3f24", 0.96)
    cr.arc(dx + 31.0, top_y + 3.0, 2.4, 0, math.tau)
    cr.fill()
    if status == "working":
        steam_off = math.sin(t * 3.0 + phase) * 1.4
        cr.save()
        cr.set_line_width(1.1)
        set_rgba(cr, "#fff2d4", 0.50)
        cr.move_to(dx + 31.0, top_y - 1.5)
        cr.curve_to(dx + 31.0 + steam_off, top_y - 6.0, dx + 31.0 - steam_off, top_y - 9.0, dx + 31.0, top_y - 12.0)
        cr.stroke()
        cr.restore()

    # Typing hands on brass typewriter
    set_rgba(cr, skin, 0.98 if status == "working" else 0.92)
    if status == "working":
        hl = math.sin(t * 11.0 + phase) * 1.7
        hr = math.cos(t * 11.0 + phase) * 1.7
        for ox, dy_h in [(-9.5, hl), (5.5, hr)]:
            cr.new_path()
            cr.arc(dx + ox, top_y + 2.5 + dy_h, 3.3, 0, math.tau)
            cr.fill_preserve()
            set_rgb(cr, INK_RGB, 0.72)
            cr.set_line_width(0.75)
            cr.stroke()
    else:
        for ox in (-11.0, 7.5):
            cr.new_path()
            cr.arc(dx + ox, top_y + 2.0, 3.0, 0, math.tau)
            cr.fill_preserve()
            set_rgb(cr, INK_RGB, 0.72)
            cr.set_line_width(0.75)
            cr.stroke()


def draw_iso_agent_body(
    cr: Any,
    agent: dict[str, Any],
    status: str,
    t: float,
    phase: float,
    hovered: bool,
    room_accent: str,
) -> None:
    """Draw chair, sepia-inked steampunk character, hands, mahogany desk, oscilloscope & tea."""
    dx, dy = agent_anchor(agent["id"])
    active = status in ("working", "thinking", "reviewing")
    draw_iso_desk_chair(cr, agent, status, t, phase, hovered, room_accent, occupied=True, _part="chair")
    draw_iso_character(
        cr, agent, dx, dy, t, phase, scale=1.0, active=active, hovered=hovered, holding_cup=False, status=status
    )
    draw_iso_desk_chair(cr, agent, status, t, phase, hovered, room_accent, occupied=True, _part="desk")


# ---------------------------------------------------------------------------
# Headless layout verification (called by unit tests)
# ---------------------------------------------------------------------------


def _rects_overlap(a: tuple[int, int, int, int], b: tuple[int, int, int, int]) -> bool:
    return not (a[2] <= b[0] or b[2] <= a[0] or a[3] <= b[1] or b[3] <= a[1])


def _polys_overlap(a: list[tuple[float, float]], b: list[tuple[float, float]]) -> bool:
    for poly_pts in (a, b):
        n = len(poly_pts)
        for i in range(n):
            x1, y1 = poly_pts[i]
            x2, y2 = poly_pts[(i + 1) % n]
            nx, ny = -(y2 - y1), x2 - x1
            pa = [px * nx + py * ny for px, py in a]
            pb = [px * nx + py * ny for px, py in b]
            if max(pa) <= min(pb) or max(pb) <= min(pa):
                return False
    return True


def verify_layout(roster: dict[str, Any] | None = None) -> list[str]:
    issues: list[str] = []
    cw, ch = CANVAS_W, CANVAS_H

    room_bboxes: dict[str, tuple[float, float, float, float]] = {}
    room_polys: dict[str, list[tuple[float, float]]] = {}
    for rid, sp in ROOMS_ISO.items():
        ax, ay, U, V, H, T, D = sp["ax"], sp["ay"], sp["U"], sp["V"], sp["H"], sp["T"], sp["D"]
        x_min = ax - V - T
        x_max = ax + U + T
        y_min = ay - T - H
        y_max = ay + 0.5 * (U + V) + D
        if x_min < 20 or x_max > cw - 20 or y_min < 68 or y_max > ch - 40:
            issues.append(f"room out of safe bounds: {rid} ({x_min:.1f},{y_min:.1f})-({x_max:.1f},{y_max:.1f})")
        room_bboxes[rid] = (x_min, y_min, x_max, y_max)
        room_polys[rid] = room_floor_poly(rid)

    rids = list(ROOMS_ISO.keys())
    for i in range(len(rids)):
        for j in range(i + 1, len(rids)):
            if _polys_overlap(room_polys[rids[i]], room_polys[rids[j]]):
                issues.append(f"floor diamond overlap: {rids[i]} vs {rids[j]}")

    for rid, rect in CONSOLE_RECTS.items():
        rx1, ry1, rx2, ry2 = rect
        for other_id, ob in room_bboxes.items():
            if not (rx2 <= ob[0] or ob[2] <= rx1 or ry2 <= ob[1] or ob[3] <= ry1):
                issues.append(f"console {rid} overlaps room {other_id}")

    badge_items = list(ROOM_BADGES.items())
    for rid, br in badge_items:
        x1, y1, x2, y2 = br
        if x1 < 10 or x2 > cw - 10 or y1 < 70 or y2 > ch - 36 or x2 <= x1 or y2 <= y1:
            issues.append(f"badge out of bounds: {rid} {br}")
        b_poly = [(float(x1), float(y1)), (float(x2), float(y1)), (float(x2), float(y2)), (float(x1), float(y2))]
        for other_rid, fpoly in room_polys.items():
            if _polys_overlap(b_poly, fpoly):
                issues.append(f"badge {rid} overlaps floor {other_rid}")
        for con_rid, crect in CONSOLE_RECTS.items():
            if _rects_overlap(br, crect):
                issues.append(f"badge {rid} overlaps console {con_rid}")
    for i in range(len(badge_items)):
        for j in range(i + 1, len(badge_items)):
            if _rects_overlap(badge_items[i][1], badge_items[j][1]):
                issues.append(f"badge overlap: {badge_items[i][0]} vs {badge_items[j][0]}")

    if roster is not None:
        roster_ids = {a["id"] for a in roster.get("agents", [])}
        if roster_ids != set(AGENT_ISO_POS.keys()):
            issues.append(f"agent mismatch: {roster_ids ^ set(AGENT_ISO_POS.keys())}")
    elif len(AGENT_ISO_POS) != 14:
        issues.append(f"expected 14 agents, got {len(AGENT_ISO_POS)}")

    cartouches: list[tuple[str, tuple[int, int, int, int]]] = []
    desks: list[tuple[str, tuple[int, int, int, int]]] = []
    for aid, (rid, u, v) in AGENT_ISO_POS.items():
        sp = ROOMS_ISO[rid]
        if not (20.0 <= u <= sp["U"] - 20.0 and 20.0 <= v <= sp["V"] - 20.0):
            issues.append(f"agent {aid} too close to wall/edge in {rid}: ({u}, {v})")
        c_rect = agent_cartouche_rect(aid)
        if c_rect[0] < 10 or c_rect[2] > cw - 10 or c_rect[1] < 70 or c_rect[3] > ch - 36:
            issues.append(f"cartouche out of bounds: {aid} {c_rect}")
        cartouches.append((aid, c_rect))
        desks.append((aid, agent_desk_rect(aid)))

    for i in range(len(cartouches)):
        for j in range(i + 1, len(cartouches)):
            a_id, a_r = cartouches[i]
            b_id, b_r = cartouches[j]
            if _rects_overlap(a_r, b_r):
                issues.append(f"cartouche overlap: {a_id} {a_r} vs {b_id} {b_r}")

    for a_id, a_c in cartouches:
        for b_id, b_d in desks:
            if a_id == b_id:
                continue
            if _rects_overlap(a_c, b_d):
                issues.append(f"cartouche/desk overlap: {a_id} {a_c} vs desk {b_id} {b_d}")

    if roster is not None:
        for idx, link in enumerate(roster.get("links", [])):
            curve = link_bezier(link["from"], link["to"], idx)
            if curve is None:
                issues.append(f"missing curve for link {link['from']} -> {link['to']}")
                continue
            for px, py in curve:
                if not (math.isfinite(px) and math.isfinite(py)):
                    issues.append(f"non-finite coord in link {link['from']} -> {link['to']}")
                    break

    def _deck_bbox(sp: dict[str, Any]) -> tuple[int, int, int, int]:
        ax, ay, U, V, H, T, D = sp["ax"], sp["ay"], sp["U"], sp["V"], sp["H"], sp["T"], sp["D"]
        return (int(ax - V - T), int(ay - T - H), int(ax + U + T), int(ay + 0.5 * (U + V) + D))

    lx, ly, lw, lh = LOUNGE_DIRTY_RECT
    l_dirty = (lx, ly, lx + lw, ly + lh)
    l_top_box = _deck_bbox(LOUNGE_DECK_TOP)
    l_bot_box = _deck_bbox(LOUNGE_DECK_BOT)
    l_top_poly = _deck_floor_poly(LOUNGE_DECK_TOP)
    l_bot_poly = _deck_floor_poly(LOUNGE_DECK_BOT)

    for name, box in (
        ("LOUNGE_DECK_TOP", l_top_box),
        ("LOUNGE_DECK_BOT", l_bot_box),
        ("LOUNGE_BADGE_RECT", LOUNGE_BADGE_RECT),
        ("LOUNGE_DIRTY_RECT", l_dirty),
    ):
        x1, y1, x2, y2 = box
        if x1 < 10 or x2 > cw - 10 or y1 < 70 or y2 > ch - 36 or x2 <= x1 or y2 <= y1:
            issues.append(f"lounge element out of bounds: {name} {box}")
        b_poly = [(float(x1), float(y1)), (float(x2), float(y1)), (float(x2), float(y2)), (float(x1), float(y2))]
        for rid, fpoly in room_polys.items():
            if _polys_overlap(b_poly, fpoly):
                issues.append(f"{name} overlaps room floor {rid}")
        for rid, rb in room_bboxes.items():
            if _rects_overlap(box, (int(rb[0]), int(rb[1]), int(rb[2]), int(rb[3]))):
                issues.append(f"{name} overlaps room bbox {rid}")
        for con_rid, crect in CONSOLE_RECTS.items():
            if _rects_overlap(box, crect):
                issues.append(f"{name} overlaps console {con_rid}")
        for badge_rid, brect in ROOM_BADGES.items():
            if _rects_overlap(box, brect):
                issues.append(f"{name} overlaps badge {badge_rid}")
        if _rects_overlap(box, VERDICT_LEGEND_RECT):
            issues.append(f"{name} overlaps VERDICT_LEGEND_RECT")

    if _polys_overlap(l_top_poly, l_bot_poly) or _rects_overlap(l_top_box, l_bot_box):
        issues.append("lounge decks overlap each other")
    if _rects_overlap(LOUNGE_BADGE_RECT, l_top_box) or _rects_overlap(LOUNGE_BADGE_RECT, l_bot_box):
        issues.append("LOUNGE_BADGE_RECT overlaps lounge deck")

    expected_ids = {a["id"] for a in roster.get("agents", [])} if roster is not None else set(AGENT_ISO_POS.keys())
    if set(LOUNGE_AGENT_POS.keys()) != expected_ids:
        issues.append(f"lounge agent mismatch: {expected_ids ^ set(LOUNGE_AGENT_POS.keys())}")
    if len(LOUNGE_AGENT_POS) != 14:
        issues.append(f"expected 14 lounge agents, got {len(LOUNGE_AGENT_POS)}")

    l_items = list(LOUNGE_AGENT_POS.items())
    for aid, (ax_p, ay_p) in l_items:
        in_top = _point_in_deck_iso(LOUNGE_DECK_TOP, ax_p, ay_p, margin=8.0)
        in_bot = _point_in_deck_iso(LOUNGE_DECK_BOT, ax_p, ay_p, margin=8.0)
        if not (in_top or in_bot):
            issues.append(f"lounge agent {aid} outside decks: ({ax_p}, {ay_p})")
    for i in range(len(l_items)):
        for j in range(i + 1, len(l_items)):
            a_id, (ax1, ay1) = l_items[i]
            b_id, (ax2, ay2) = l_items[j]
            dist = math.hypot(ax1 - ax2, ay1 - ay2)
            if dist < 32.5:
                issues.append(f"lounge agents too close: {a_id} vs {b_id} ({dist:.1f}px)")

    return issues
