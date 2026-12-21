"""Pure PyCairo stylized low-poly isometric diorama engine for AGY OpenSpace HQ.

Zero dependencies on GTK, GLib, Pango, or telemetry — safe for headless unit tests
and cached static surface rendering.
"""

from __future__ import annotations

import math
from functools import lru_cache
from typing import Any

# Exact 2:1 isometric projection
COS_X = 1.0
SIN_Y = 0.5

CANVAS_W = 1920
CANVAS_H = 1200

# 7 floating architectural dioramas (U, V, H, T, D, ax, ay)
ROOMS_ISO: dict[str, dict[str, Any]] = {
    "prompt_lab": {
        "U": 236.0, "V": 200.0, "H": 58.0, "T": 9.0, "D": 18.0,
        "ax": 310.0, "ay": 152.0,
        "floor_style": "planks_oak",
        "floor_a": "#cca882", "floor_b": "#c19b74",
        "wall_a": "#f1e4d1", "wall_b": "#e3d4be", "wall_cap": "#faf3e8",
        "slab_l": "#7a6352", "slab_r": "#53443c", "slab_lip": "#e5d3bc",
        "trim": "#6c5544",
        "rug_kind": "rect", "rug": "#e4b967", "rug_border": "#b88a3c",
        "accent": "#f9e2af",
        "badge_rect": (101, 85, 244, 117),
        "short_label": "Cadrage & Brief",
    },
    "ceo_office": {
        "U": 248.0, "V": 224.0, "H": 68.0, "T": 10.0, "D": 20.0,
        "ax": 948.0, "ay": 152.0,
        "floor_style": "planks_walnut",
        "floor_a": "#8c624d", "floor_b": "#7f5744",
        "wall_a": "#e7e1ef", "wall_b": "#d4cbe1", "wall_cap": "#f4effa",
        "slab_l": "#58465d", "slab_r": "#3b2f42", "slab_lip": "#d5c7df",
        "trim": "#47353d",
        "rug_kind": "rect", "rug": "#5c467a", "rug_border": "#e3c168",
        "accent": "#cba6f7",
        "badge_rect": (714, 74, 872, 108),
        "short_label": "Direction CEO",
        "hero": True,
    },
    "research_lab": {
        "U": 200.0, "V": 236.0, "H": 58.0, "T": 9.0, "D": 18.0,
        "ax": 1610.0, "ay": 152.0,
        "floor_style": "planks_cedar",
        "floor_a": "#b9936c", "floor_b": "#ae8761",
        "wall_a": "#dce7e5", "wall_b": "#cad8d6", "wall_cap": "#eef5f4",
        "slab_l": "#55686d", "slab_r": "#3b4950", "slab_lip": "#c7dad8",
        "trim": "#4a5d61",
        "rug_kind": "rect", "rug": "#496d7e", "rug_border": "#7fa8b8",
        "accent": "#89dceb",
        "badge_rect": (1365, 85, 1525, 117),
        "short_label": "Étude & Archi",
    },
    "dev_core": {
        "U": 388.0, "V": 200.0, "H": 60.0, "T": 9.0, "D": 18.0,
        "ax": 489.0, "ay": 509.0,
        "floor_style": "tiles_corp",
        "floor_a": "#b8b2a8", "floor_b": "#aba59b", "floor_zone": "#c2a98d",
        "wall_a": "#dde3ed", "wall_b": "#cbd3e2", "wall_cap": "#f0f3f9",
        "slab_l": "#566176", "slab_r": "#3b4355", "slab_lip": "#cfd7e6",
        "trim": "#4b5568",
        "rug_kind": "rect", "rug": "#4a6080", "rug_border": "#7ea2d0",
        "accent": "#89b4fa",
        "badge_rect": (280, 440, 424, 472),
        "short_label": "Développement",
    },
    "review_arena": {
        "U": 316.0, "V": 228.0, "H": 60.0, "T": 9.0, "D": 18.0,
        "ax": 1315.0, "ay": 520.0,
        "floor_style": "planks_birch",
        "floor_a": "#b5937e", "floor_b": "#a88671",
        "wall_a": "#ece0de", "wall_b": "#dccdcb", "wall_cap": "#f7f0ef",
        "slab_l": "#6c5258", "slab_r": "#4a373d", "slab_lip": "#dec8ca",
        "trim": "#5a4247",
        "rug_kind": "round", "rug": "#724455", "rug_border": "#cf7e95",
        "accent": "#f38ba8",
        "badge_rect": (1078, 451, 1236, 483),
        "short_label": "Revue & QA",
    },
    "context_ops": {
        "U": 220.0, "V": 200.0, "H": 56.0, "T": 9.0, "D": 18.0,
        "ax": 711.0, "ay": 918.0,
        "floor_style": "tiles_sage",
        "floor_a": "#9eb0ad", "floor_b": "#91a3a0", "floor_zone": "#b49d86",
        "wall_a": "#dce9e6", "wall_b": "#c8dad6", "wall_cap": "#edf5f3",
        "slab_l": "#4c6664", "slab_r": "#344849", "slab_lip": "#c2dbd7",
        "trim": "#405957",
        "rug_kind": "rect", "rug": "#3e6d6a", "rug_border": "#7ac2b8",
        "accent": "#94e2d5",
        "badge_rect": (34, 906, 486, 934),
        "short_label": "Contexte & Mémoire",
    },
    "usage_obs": {
        "U": 200.0, "V": 220.0, "H": 56.0, "T": 9.0, "D": 18.0,
        "ax": 1209.0, "ay": 918.0,
        "floor_style": "planks_honey",
        "floor_a": "#cfa982", "floor_b": "#c39d75",
        "wall_a": "#f2e5d7", "wall_b": "#e3d3c2", "wall_cap": "#faf3ec",
        "slab_l": "#7a5e4e", "slab_r": "#543f36", "slab_lip": "#e6d0bc",
        "trim": "#664c3d",
        "rug_kind": "round", "rug": "#b96b52", "rug_border": "#f0b08a",
        "accent": "#fab387",
        "badge_rect": (1434, 906, 1886, 934),
        "short_label": "Observatoire Usage",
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

# Exact (room_id, u, v) anchor coordinates for all 14 agents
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

# Horizontal HUD elements (x1, y1, x2, y2)
ROOM_BADGES: dict[str, tuple[int, int, int, int]] = {
    rid: spec["badge_rect"] for rid, spec in ROOMS_ISO.items()
}
CONSOLE_RECTS: dict[str, tuple[int, int, int, int]] = {
    "context_ops": (34, 944, 486, 1076),
    "usage_obs": (1434, 944, 1886, 1076),
}
VERDICT_LEGEND_RECT: tuple[int, int, int, int] = (1460, 456, 1636, 514)

# Two-deck Coffee Break Lounge ("Coin pause café") left of dev_core
LOUNGE_DECK_TOP: dict[str, Any] = {
    "U": 116.0, "V": 116.0, "H": 46.0, "T": 6.0, "D": 14.0,
    "ax": 148.0, "ay": 494.0,
    "floor_style": "planks_oak",
    "floor_a": "#c9a176", "floor_b": "#bc9166",
    "wall_a": "#eee0cb", "wall_b": "#dfd0b8", "wall_cap": "#f9f1e4",
    "slab_l": "#7a5743", "slab_r": "#52392d", "slab_lip": "#e8cfae",
    "trim": "#634434",
    "accent": "#fab387",
}
LOUNGE_DECK_BOT: dict[str, Any] = {
    "U": 116.0, "V": 116.0, "H": 0.0, "T": 6.0, "D": 14.0,
    "ax": 148.0, "ay": 710.0,
    "floor_style": "planks_birch",
    "floor_a": "#c49c74", "floor_b": "#b78d64",
    "wall_a": "#eee0cb", "wall_b": "#dfd0b8", "wall_cap": "#f9f1e4",
    "slab_l": "#70503e", "slab_r": "#4b3428", "slab_lip": "#e6cba8",
    "trim": "#5e4132",
    "accent": "#f9e2af",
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

# Rack footprint in dev_core
DEV_RACK_SPEC = {"u0": 344.0, "v0": 12.0, "du": 32.0, "dv": 34.0, "dz": 54.0}

# Cartouche & halo dimensions (shared by renderer, hitboxes, dirty rects, and tests)
CARTOUCHE_W = 138
CARTOUCHE_H = 34
CARTOUCHE_DY1 = 22
CARTOUCHE_DY2 = 56
HALO_RADIUS = 68

# ---------------------------------------------------------------------------
# Color helpers
# ---------------------------------------------------------------------------


@lru_cache(maxsize=128)
def hex_rgb(value: str) -> tuple[float, float, float]:
    s = value.lstrip("#")
    return (int(s[0:2], 16) / 255.0, int(s[2:4], 16) / 255.0, int(s[4:6], 16) / 255.0)


def _clamp01(v: float) -> float:
    return 0.0 if v < 0.0 else (1.0 if v > 1.0 else v)


def mix_rgb(a: tuple[float, float, float], b: tuple[float, float, float], f: float) -> tuple[float, float, float]:
    t = _clamp01(f)
    return (a[0] + (b[0] - a[0]) * t, a[1] + (b[1] - a[1]) * t, a[2] + (b[2] - a[2]) * t)


def shade_rgb(hex_color: str, factor: float, cool: float = 0.0) -> tuple[float, float, float]:
    r, g, b = hex_rgb(hex_color)
    base = (_clamp01(r * factor), _clamp01(g * factor), _clamp01(b * factor))
    if cool > 0.0:
        return mix_rgb(base, (0.14, 0.17, 0.28), cool)
    if cool < 0.0:
        return mix_rgb(base, (1.0, 0.94, 0.84), -cool)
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
    """Tight bounding box (x1, y1, x2, y2) of the agent's desk, monitor, mug & front legs."""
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
    """Return animated LED positions on the front-left face of the dev_core server rack."""
    sp = ROOMS_ISO["dev_core"]
    ax, ay = sp["ax"], sp["ay"]
    u0 = DEV_RACK_SPEC["u0"]
    v_front = DEV_RACK_SPEC["v0"] + DEV_RACK_SPEC["dv"]
    out = []
    for i in range(5):
        z = 11.0 + i * 8.4
        x1, y1 = proj(ax, ay, u0 + 7.0, v_front, z)
        x2, y2 = proj(ax, ay, u0 + 13.0, v_front, z)
        col_a = "#a6e3a1" if i % 2 == 0 else "#89dceb"
        col_b = "#f9e2af" if i == 2 else "#89b4fa"
        out.append((x1, y1, x2, y2, col_a, col_b))
    return out


def small_animated_boxes_iso() -> list[tuple[int, int, int, int]]:
    """Tight dirty rects for header dot, server rack LEDs, and console pulse dots."""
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
    return boxes


# ---------------------------------------------------------------------------
# Exterior dock points & clean cable routing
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


# Explicit architectural bezier curves for the 12 inter-room links (avoiding walls & consoles)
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
        # Slight lateral offset so bidirectional traffic stays visually readable
        off = 8.0 if idx % 2 == 0 else -8.0
        return (d, (c[0] + off, c[1]), (b[0] + off, b[1]), a)

    # Clean fallback for DemoSimulator pairs outside the 16 roster links
    sd = room_docks(s_room)
    dd = room_docks(d_room)
    # Choose nearest exterior docks avoiding consoles (x < 486 or x > 1434 at y > 900)
    def _ok(pt: tuple[float, float]) -> bool:
        return not (pt[1] > 880 and (pt[0] < 495 or pt[0] > 1425))

    s_pts = [p for p in sd.values() if _ok(p)]
    d_pts = [p for p in dd.values() if _ok(p)]
    best = min(
        ((p, q) for p in s_pts for q in d_pts),
        key=lambda pq: (pq[0][0] - pq[1][0]) ** 2 + (pq[0][1] - pq[1][1]) ** 2,
    )
    p0, p3 = best
    # Route cross-row or badge/console-crossing fallback links cleanly via central corridor x ∈ [940..1040]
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
        # First guide left of review_arena badge along the central corridor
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
# PyCairo primitive builders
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
    edge_hi: float = 0.14,
    outline_alpha: float = 0.18,
    lw: float = 0.65,
) -> None:
    top_rgb = hex_rgb(top) if isinstance(top, str) else top
    if left is None:
        left_rgb = shade_rgb(top, 0.80, cool=-0.04) if isinstance(top, str) else mix_rgb(top_rgb, (0.05, 0.04, 0.04), 0.22)
    else:
        left_rgb = hex_rgb(left) if isinstance(left, str) else left
    if right is None:
        right_rgb = shade_rgb(top, 0.62, cool=0.14) if isinstance(top, str) else mix_rgb(top_rgb, (0.10, 0.13, 0.22), 0.42)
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
        dark = (0.06, 0.07, 0.12)
        _stroke_poly(cr, p_l, dark, outline_alpha, lw)
        _stroke_poly(cr, p_r, dark, outline_alpha, lw)
        _stroke_poly(cr, p_t, dark, outline_alpha * 0.75, lw)

    if edge_hi > 0.0:
        cr.save()
        cr.set_line_width(0.95)
        set_rgb(cr, (1.0, 0.98, 0.93), edge_hi)
        a0 = proj(ax, ay, u0, v1, z1)
        a1 = proj(ax, ay, u1, v1, z1)
        a2 = proj(ax, ay, u1, v0, z1)
        cr.move_to(a0[0], a0[1])
        cr.line_to(a1[0], a1[1])
        cr.line_to(a2[0], a2[1])
        cr.stroke()
        cr.restore()


def _iso_contact_shadow(cr: Any, ax: float, ay: float, u0: float, v0: float, du: float, dv: float, alpha: float = 0.22, expand: float = 3.0) -> None:
    pts = [
        proj(ax, ay, u0 - expand * 0.4, v0 - expand * 0.4, 0.0),
        proj(ax, ay, u0 + du + expand, v0 - expand * 0.3, 0.0),
        proj(ax, ay, u0 + du + expand * 1.1, v0 + dv + expand * 0.85, 0.0),
        proj(ax, ay, u0 - expand * 0.3, v0 + dv + expand * 0.95, 0.0),
    ]
    _fill_poly(cr, pts, (0.04, 0.05, 0.09), alpha)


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

    # Lower half skirt gradient across width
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
    grad.add_color_stop_rgb(0.55, *mix_rgb(l_rgb, r_rgb, 0.35))
    grad.add_color_stop_rgb(1.0, *r_rgb)
    cr.set_source(grad)
    cr.fill()

    top_pts = [(cx + math.cos(i * math.tau / steps) * rx, cy_t + math.sin(i * math.tau / steps) * ry) for i in range(steps)]
    _fill_poly(cr, top_pts, t_rgb)
    _stroke_poly(cr, top_pts, (1.0, 0.97, 0.90), 0.16, 0.85)


def _rounded_rect_path(cr: Any, x: float, y: float, w: float, h: float, r: float) -> None:
    r = max(0.0, min(r, w * 0.5, h * 0.5))
    cr.new_sub_path()
    cr.arc(x + w - r, y + r, r, -math.pi / 2, 0)
    cr.arc(x + w - r, y + h - r, r, 0, math.pi / 2)
    cr.arc(x + r, y + h - r, r, math.pi / 2, math.pi)
    cr.arc(x + r, y + r, r, math.pi, 1.5 * math.pi)
    cr.close_path()


# ---------------------------------------------------------------------------
# Studio backdrop & subtle atmospheric glows
# ---------------------------------------------------------------------------


def draw_iso_backdrop(cr: Any, w: int = CANVAS_W, h: int = CANVAS_H) -> None:
    import cairo
    # Deep studio night gradient (#0f1320 -> #171d31)
    bg = cairo.RadialGradient(w * 0.5, h * 0.36, 90, w * 0.5, h * 0.52, w * 0.72)
    bg.add_color_stop_rgb(0.0, *hex_rgb("#1c233a"))
    bg.add_color_stop_rgb(0.45, *hex_rgb("#171d31"))
    bg.add_color_stop_rgb(1.0, *hex_rgb("#0f1320"))
    cr.set_source(bg)
    cr.paint()

    # Subtle ambient colored key pools behind each floating diorama
    glows = [
        (330, 260, 270, "#f9e2af", 0.055),
        (960, 260, 340, "#cba6f7", 0.075),
        (1600, 260, 270, "#89dceb", 0.055),
        (580, 640, 330, "#89b4fa", 0.055),
        (1355, 650, 300, "#f38ba8", 0.050),
        (710, 1020, 280, "#94e2d5", 0.052),
        (1200, 1020, 280, "#fab387", 0.052),
    ]
    for gx, gy, gr, col, alp in glows:
        rg = cairo.RadialGradient(gx, gy, 18, gx, gy, gr)
        rg.add_color_stop_rgba(0.0, *hex_rgb(col), alp)
        rg.add_color_stop_rgba(1.0, *hex_rgb(col), 0.0)
        cr.set_source(rg)
        cr.rectangle(gx - gr, gy - gr, gr * 2, gr * 2)
        cr.fill()

    # Subtle 2:1 isometric architectural blueprint grid
    cr.save()
    cr.set_line_width(0.85)
    set_rgba(cr, "#8fa4d8", 0.026)
    step = 64
    for c in range(-h, w + h, step):
        cr.move_to(c, 0)
        cr.line_to(c + h * 2, h)
        cr.move_to(c, 0)
        cr.line_to(c - h * 2, h)
    cr.stroke()
    cr.restore()

    # Very subtle star/studio vignette dust specks in background corners
    cr.save()
    set_rgba(cr, "#cbd6f5", 0.06)
    for i in range(42):
        sx = (i * 227 + 91) % w
        sy = (i * 139 + 67) % h
        if 180 < sy < 1140 and 160 < sx < 1760:
            continue
        cr.new_path()
        cr.arc(sx, sy, 1.0 + (i % 3) * 0.35, 0, math.tau)
        cr.fill()
    cr.restore()


# ---------------------------------------------------------------------------
# Architectural shells (slab, floor textures, cutaway walls, windows, rugs)
# ---------------------------------------------------------------------------


def _draw_slab_and_shadow(cr: Any, sp: dict[str, Any]) -> None:
    import cairo
    ax, ay, U, V, D = sp["ax"], sp["ay"], sp["U"], sp["V"], sp["D"]
    accent = sp["accent"]
    bev = 6.0

    # Ambient tinted bounce pool under island
    cx, cy = proj(ax, ay, U * 0.5, V * 0.5, -D - 14.0)
    rx, ry = (U + V) * 0.62, (U + V) * 0.30
    cr.save()
    cr.translate(cx, cy + 8.0)
    cr.scale(1.0, ry / max(1.0, rx))
    ag = cairo.RadialGradient(0, 0, rx * 0.15, 0, 0, rx)
    ag.add_color_stop_rgba(0.0, *hex_rgb(accent), 0.12)
    ag.add_color_stop_rgba(0.65, *hex_rgb("#070910"), 0.20)
    ag.add_color_stop_rgba(1.0, *hex_rgb("#070910"), 0.0)
    cr.set_source(ag)
    cr.arc(0, 0, rx, 0, math.tau)
    cr.fill()
    cr.restore()

    # Multi-layer crisp architectural drop shadow beneath slab
    for off_y, expand, alpha in [(24.0, 14.0, 0.14), (16.0, 8.0, 0.22), (8.0, 2.0, 0.32)]:
        pts = [
            proj(ax, ay, -expand * 0.5, -expand * 0.5, -D - off_y),
            proj(ax, ay, U + expand, -expand * 0.3, -D - off_y),
            proj(ax, ay, U + expand, V + expand, -D - off_y),
            proj(ax, ay, -expand * 0.3, V + expand, -D - off_y),
        ]
        _fill_poly(cr, pts, (0.02, 0.03, 0.06), alpha)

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
    _fill_poly(cr, sl_bev, shade_rgb(sp["slab_l"], 0.72, cool=0.10))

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
    _fill_poly(cr, sr_bev, shade_rgb(sp["slab_r"], 0.68, cool=0.18))

    # Crisp wooden/stone upper lip trim (top 3.5px of slab sides)
    lip_l = [
        proj(ax, ay, 0.0, V, 0.0),
        proj(ax, ay, U, V, 0.0),
        proj(ax, ay, U, V, -3.5),
        proj(ax, ay, 0.0, V, -3.5),
    ]
    lip_r = [
        proj(ax, ay, U, 0.0, 0.0),
        proj(ax, ay, U, V, 0.0),
        proj(ax, ay, U, V, -3.5),
        proj(ax, ay, U, 0.0, -3.5),
    ]
    _fill_poly(cr, lip_l, hex_rgb(sp["slab_lip"]))
    _fill_poly(cr, lip_r, shade_rgb(sp["slab_lip"], 0.78, cool=0.10))

    # Subtle accent pinstripe recessed inside slab
    cr.save()
    cr.set_line_width(1.25)
    set_rgba(cr, accent, 0.45)
    a0 = proj(ax, ay, 6.0, V, -D + bev + 2.5)
    a1 = proj(ax, ay, U, V, -D + bev + 2.5)
    a2 = proj(ax, ay, U, 6.0, -D + bev + 2.5)
    cr.move_to(*a0)
    cr.line_to(*a1)
    cr.line_to(*a2)
    cr.stroke()
    cr.restore()

    # Subtle vertical front edge catch-light (gold shimmer on hero CEO suite)
    cr.save()
    cr.set_line_width(1.6 if sp.get("hero") else 1.0)
    if sp.get("hero"):
        set_rgba(cr, "#e3c168", 0.55)
    else:
        set_rgb(cr, (1.0, 0.96, 0.88), 0.16)
    cr.move_to(*proj(ax, ay, U, V, 0.0))
    cr.line_to(*proj(ax, ay, U, V, -D + bev))
    cr.stroke()
    cr.restore()


def _draw_floor(cr: Any, sp: dict[str, Any]) -> None:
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
        pw = 16.0
        n = int(math.ceil(V / pw)) + 1
        for i in range(n):
            v0 = i * pw
            c = mix_rgb(fa, fb, (i % 3) * 0.45)
            strip = [
                proj(ax, ay, 0.0, v0, 0.0),
                proj(ax, ay, U, v0, 0.0),
                proj(ax, ay, U, v0 + pw, 0.0),
                proj(ax, ay, 0.0, v0 + pw, 0.0),
            ]
            _fill_poly(cr, strip, c)
            # Subtle seam line
            cr.set_line_width(0.65)
            set_rgb(cr, (0.12, 0.08, 0.06), 0.14)
            cr.move_to(*proj(ax, ay, 0.0, v0, 0.0))
            cr.line_to(*proj(ax, ay, U, v0, 0.0))
            cr.stroke()
            # Staggered butt joints
            joff = (i * 53) % 88 + 26
            while joff < U:
                cr.move_to(*proj(ax, ay, joff, v0, 0.0))
                cr.line_to(*proj(ax, ay, joff, v0 + pw, 0.0))
                joff += 88.0
            cr.stroke()
    elif style == "tiles_corp":
        tile = 26.0
        nu = int(math.ceil(U / tile)) + 1
        nv = int(math.ceil(V / tile)) + 1
        for iu in range(nu):
            for iv in range(nv):
                u0, v0 = iu * tile, iv * tile
                # Warm oak collaboration zone along v >= 146 or left strip
                if u0 < 126.0 and v0 >= 66.0:
                    c = hex_rgb(sp["floor_zone"]) if (iv % 2 == 0) else shade_rgb(sp["floor_zone"], 0.94)
                else:
                    c = fa if (iu + iv) % 2 == 0 else fb
                tpts = [
                    proj(ax, ay, u0, v0, 0.0),
                    proj(ax, ay, u0 + tile, v0, 0.0),
                    proj(ax, ay, u0 + tile, v0 + tile, 0.0),
                    proj(ax, ay, u0, v0 + tile, 0.0),
                ]
                _fill_poly(cr, tpts, c)
                _stroke_poly(cr, tpts, (0.16, 0.18, 0.24), 0.10, 0.55)
        # Subtle brass divider strip between stone and wood zone
        cr.set_line_width(1.6)
        set_rgba(cr, "#e8d2b0", 0.55)
        cr.move_to(*proj(ax, ay, 126.0, 66.0, 0.0))
        cr.line_to(*proj(ax, ay, 126.0, V, 0.0))
        cr.move_to(*proj(ax, ay, 0.0, 66.0, 0.0))
        cr.line_to(*proj(ax, ay, 126.0, 66.0, 0.0))
        cr.stroke()
    elif style == "tiles_sage":
        tile = 24.0
        nu = int(math.ceil(U / tile)) + 1
        nv = int(math.ceil(V / tile)) + 1
        for iu in range(nu):
            for iv in range(nv):
                u0, v0 = iu * tile, iv * tile
                if v0 >= 144.0:
                    c = hex_rgb(sp["floor_zone"]) if (iu % 2 == 0) else shade_rgb(sp["floor_zone"], 0.94)
                else:
                    c = fa if (iu + iv) % 2 == 0 else fb
                tpts = [
                    proj(ax, ay, u0, v0, 0.0),
                    proj(ax, ay, u0 + tile, v0, 0.0),
                    proj(ax, ay, u0 + tile, v0 + tile, 0.0),
                    proj(ax, ay, u0, v0 + tile, 0.0),
                ]
                _fill_poly(cr, tpts, c)
                _stroke_poly(cr, tpts, (0.12, 0.20, 0.22), 0.11, 0.55)

    # Soft directional AO along the foot of both back walls
    ao_w = 18.0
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
    import cairo
    ga = cairo.LinearGradient(*proj(ax, ay, 0.0, 0.0, 0.0), *proj(ax, ay, 0.0, ao_w, 0.0))
    ga.add_color_stop_rgba(0.0, 0.06, 0.05, 0.10, 0.26)
    ga.add_color_stop_rgba(1.0, 0.06, 0.05, 0.10, 0.0)
    poly(cr, ao_a)
    cr.set_source(ga)
    cr.fill()
    gb = cairo.LinearGradient(*proj(ax, ay, 0.0, 0.0, 0.0), *proj(ax, ay, ao_w, 0.0, 0.0))
    gb.add_color_stop_rgba(0.0, 0.06, 0.05, 0.10, 0.30)
    gb.add_color_stop_rgba(1.0, 0.06, 0.05, 0.10, 0.0)
    poly(cr, ao_b)
    cr.set_source(gb)
    cr.fill()
    cr.restore()

    # Crisp thin outer floor lip highlight
    cr.save()
    cr.set_line_width(1.0)
    set_rgb(cr, (1.0, 0.97, 0.90), 0.22)
    cr.move_to(*proj(ax, ay, 0.0, V, 0.0))
    cr.line_to(*proj(ax, ay, U, V, 0.0))
    cr.line_to(*proj(ax, ay, U, 0.0, 0.0))
    cr.stroke()
    cr.restore()


def _draw_rug(cr: Any, rid: str, sp: dict[str, Any]) -> None:
    ax, ay, U, V = sp["ax"], sp["ay"], sp["U"], sp["V"]
    rug_rgb = hex_rgb(sp["rug"])
    bdr_rgb = hex_rgb(sp["rug_border"])

    if sp["rug_kind"] == "round":
        if rid == "review_arena":
            cu, cv, rx, ry = 158.0, 108.0, 86.0, 43.0
        else:
            cu, cv, rx, ry = 104.0, 118.0, 74.0, 37.0
        # Slight rug shadow
        _fill_poly(cr, _iso_ellipse_pts(ax, ay, cu + 1.5, cv + 1.5, rx + 2, ry + 1), (0.06, 0.04, 0.08), 0.18)
        outer = _iso_ellipse_pts(ax, ay, cu, cv, rx, ry)
        _fill_poly(cr, outer, rug_rgb, 0.92)
        _stroke_poly(cr, outer, bdr_rgb, 0.72, 1.8)
        inner = _iso_ellipse_pts(ax, ay, cu, cv, rx - 9.0, ry - 4.5)
        _stroke_poly(cr, inner, bdr_rgb, 0.42, 1.0)
        return

    # Rectangular rugs tailored per room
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
    _fill_poly(cr, sh, (0.05, 0.04, 0.08), 0.16)
    pts = [
        proj(ax, ay, u0, v0, 0.0),
        proj(ax, ay, u0 + du, v0, 0.0),
        proj(ax, ay, u0 + du, v0 + dv, 0.0),
        proj(ax, ay, u0, v0 + dv, 0.0),
    ]
    _fill_poly(cr, pts, rug_rgb, 0.92)
    _stroke_poly(cr, pts, bdr_rgb, 0.85 if rid == "ceo_office" else 0.55, 1.8 if rid == "ceo_office" else 1.2)
    ins = 8.0
    ipts = [
        proj(ax, ay, u0 + ins, v0 + ins, 0.0),
        proj(ax, ay, u0 + du - ins, v0 + ins, 0.0),
        proj(ax, ay, u0 + du - ins, v0 + dv - ins, 0.0),
        proj(ax, ay, u0 + ins, v0 + dv - ins, 0.0),
    ]
    _stroke_poly(cr, ipts, bdr_rgb, 0.52 if rid == "ceo_office" else 0.30, 1.0)
    # Subtle woven stripes on rug
    cr.save()
    poly(cr, ipts)
    cr.clip()
    cr.set_line_width(0.8)
    set_rgb(cr, (1.0, 0.96, 0.88), 0.06)
    for k in range(int(u0 + ins), int(u0 + du), 12):
        cr.move_to(*proj(ax, ay, k, v0 + ins, 0.0))
        cr.line_to(*proj(ax, ay, k, v0 + dv - ins, 0.0))
    cr.stroke()
    cr.restore()


def _draw_walls(cr: Any, rid: str, sp: dict[str, Any]) -> None:
    import cairo
    ax, ay, U, V, H, T = sp["ax"], sp["ay"], sp["U"], sp["V"], sp["H"], sp["T"]
    accent = sp["accent"]
    wall_a = hex_rgb(sp["wall_a"])
    wall_b = hex_rgb(sp["wall_b"])
    wall_cap = hex_rgb(sp["wall_cap"])
    trim = hex_rgb(sp["trim"])

    # Back-right wall inner face (v = 0, u = 0..U)
    wa_in = [
        proj(ax, ay, 0.0, 0.0, 0.0),
        proj(ax, ay, U, 0.0, 0.0),
        proj(ax, ay, U, 0.0, H),
        proj(ax, ay, 0.0, 0.0, H),
    ]
    # Back-left wall inner face (u = 0, v = 0..V)
    wb_in = [
        proj(ax, ay, 0.0, 0.0, 0.0),
        proj(ax, ay, 0.0, V, 0.0),
        proj(ax, ay, 0.0, V, H),
        proj(ax, ay, 0.0, 0.0, H),
    ]
    # Wall A cut-end (u = U, v = -T..0)
    wa_end = [
        proj(ax, ay, U, -T, 0.0),
        proj(ax, ay, U, 0.0, 0.0),
        proj(ax, ay, U, 0.0, H),
        proj(ax, ay, U, -T, H),
    ]
    # Wall B cut-end (v = V, u = -T..0)
    wb_end = [
        proj(ax, ay, -T, V, 0.0),
        proj(ax, ay, 0.0, V, 0.0),
        proj(ax, ay, 0.0, V, H),
        proj(ax, ay, -T, V, H),
    ]
    # Top wall caps (L-shaped extruded thickness)
    wa_cap = [
        proj(ax, ay, -T, -T, H),
        proj(ax, ay, U, -T, H),
        proj(ax, ay, U, 0.0, H),
        proj(ax, ay, -T, 0.0, H),
    ]
    wb_cap = [
        proj(ax, ay, -T, 0.0, H),
        proj(ax, ay, 0.0, 0.0, H),
        proj(ax, ay, 0.0, V, H),
        proj(ax, ay, -T, V, H),
    ]

    _fill_poly(cr, wa_in, wall_a)
    _fill_poly(cr, wb_in, wall_b)

    # Vertical warm gradient shading on both walls
    ga = cairo.LinearGradient(*proj(ax, ay, 0.0, 0.0, H), *proj(ax, ay, 0.0, 0.0, 0.0))
    ga.add_color_stop_rgba(0.0, 1.0, 0.98, 0.92, 0.09)
    ga.add_color_stop_rgba(0.75, 0.08, 0.07, 0.12, 0.0)
    ga.add_color_stop_rgba(1.0, 0.08, 0.07, 0.12, 0.14)
    poly(cr, wa_in)
    cr.set_source(ga)
    cr.fill()

    gb = cairo.LinearGradient(*proj(ax, ay, 0.0, 0.0, H), *proj(ax, ay, 0.0, 0.0, 0.0))
    gb.add_color_stop_rgba(0.0, 0.95, 0.97, 1.0, 0.06)
    gb.add_color_stop_rgba(0.75, 0.08, 0.10, 0.18, 0.03)
    gb.add_color_stop_rgba(1.0, 0.08, 0.08, 0.16, 0.18)
    poly(cr, wb_in)
    cr.set_source(gb)
    cr.fill()

    # Subtle vertical corner crease AO at (u=0, v=0)
    cr.save()
    c0, c1 = proj(ax, ay, 0.0, 0.0, 0.0), proj(ax, ay, 0.0, 0.0, H)
    cr.set_line_width(2.2)
    set_rgb(cr, (0.08, 0.07, 0.14), 0.14)
    cr.move_to(*c0)
    cr.line_to(*c1)
    cr.stroke()
    cr.restore()

    # Baseboards (plinthes)
    bh = 6.5
    pl_a = [proj(ax, ay, 0.0, 0.0, 0.0), proj(ax, ay, U, 0.0, 0.0), proj(ax, ay, U, 0.0, bh), proj(ax, ay, 0.0, 0.0, bh)]
    pl_b = [proj(ax, ay, 0.0, 0.0, 0.0), proj(ax, ay, 0.0, V, 0.0), proj(ax, ay, 0.0, V, bh), proj(ax, ay, 0.0, 0.0, bh)]
    _fill_poly(cr, pl_a, mix_rgb(trim, wall_a, 0.28))
    _fill_poly(cr, pl_b, mix_rgb(trim, wall_b, 0.20))

    # Subtle crown accent line near wall top
    cr.save()
    cr.set_line_width(2.0)
    set_rgba(cr, accent, 0.42)
    cr.move_to(*proj(ax, ay, 0.0, 0.0, H - 3.0))
    cr.line_to(*proj(ax, ay, U, 0.0, H - 3.0))
    cr.move_to(*proj(ax, ay, 0.0, 0.0, H - 3.0))
    cr.line_to(*proj(ax, ay, 0.0, V, H - 3.0))
    cr.stroke()
    cr.restore()

    # Wall cut ends + caps
    _fill_poly(cr, wa_end, shade_rgb(sp["wall_a"], 0.68, cool=0.14))
    _fill_poly(cr, wb_end, shade_rgb(sp["wall_b"], 0.78, cool=-0.02))
    _fill_poly(cr, wa_cap, wall_cap)
    _fill_poly(cr, wb_cap, wall_cap)

    # Fine outer & inner edge highlights on cutaway walls
    _stroke_poly(cr, wa_cap, (1.0, 0.99, 0.96), 0.26, 0.8)
    _stroke_poly(cr, wb_cap, (1.0, 0.99, 0.96), 0.26, 0.8)
    cr.save()
    cr.set_line_width(0.85)
    set_rgb(cr, (0.08, 0.09, 0.16), 0.20)
    cr.move_to(*proj(ax, ay, U, 0.0, 0.0))
    cr.line_to(*proj(ax, ay, U, 0.0, H))
    cr.move_to(*proj(ax, ay, 0.0, V, 0.0))
    cr.line_to(*proj(ax, ay, 0.0, V, H))
    cr.stroke()
    cr.restore()

    # Recessed glowing windows & warm sunlight beams
    if rid == "prompt_lab":
        _draw_window_a(cr, sp, u0=140.0, du=66.0, z0=18.0, dz=30.0, warm=True, beam_len=118.0)
    elif rid == "ceo_office":
        _draw_window_a(cr, sp, u0=72.0, du=124.0, z0=16.0, dz=40.0, warm=True, beam_len=148.0, panes=3)
    elif rid == "research_lab":
        _draw_window_b(cr, sp, v0=148.0, dv=64.0, z0=18.0, dz=30.0, warm=True, beam_len=118.0)
    elif rid == "usage_obs":
        _draw_window_a(cr, sp, u0=48.0, du=88.0, z0=18.0, dz=28.0, warm=True, beam_len=112.0, panes=2)
    elif rid == "context_ops":
        _draw_window_a(cr, sp, u0=132.0, du=58.0, z0=22.0, dz=22.0, warm=False, beam_len=74.0, panes=2)


def _draw_window_a(
    cr: Any, sp: dict[str, Any], u0: float, du: float, z0: float, dz: float,
    warm: bool = True, beam_len: float = 110.0, panes: int = 2,
) -> None:
    import cairo
    ax, ay, T = sp["ax"], sp["ay"], sp["T"]
    u1, z1 = u0 + du, z0 + dz
    recess = 5.5

    # Sunlight floor beam (soft warm trapezoid spilling onto parquet)
    beam_pts = [
        proj(ax, ay, u0 + 2.0, 1.0, 0.0),
        proj(ax, ay, u1 - 2.0, 1.0, 0.0),
        proj(ax, ay, u1 + 26.0, beam_len, 0.0),
        proj(ax, ay, u0 + 18.0, beam_len, 0.0),
    ]
    bg = cairo.LinearGradient(*proj(ax, ay, u0 + du * 0.5, 0.0, 0.0), *proj(ax, ay, u0 + du * 0.5 + 22.0, beam_len, 0.0))
    if warm:
        bg.add_color_stop_rgba(0.0, 1.0, 0.90, 0.64, 0.24)
        bg.add_color_stop_rgba(0.55, 1.0, 0.87, 0.58, 0.10)
        bg.add_color_stop_rgba(1.0, 1.0, 0.86, 0.56, 0.0)
    else:
        bg.add_color_stop_rgba(0.0, 0.72, 0.92, 0.96, 0.20)
        bg.add_color_stop_rgba(1.0, 0.72, 0.92, 0.96, 0.0)
    poly(cr, beam_pts)
    cr.set_source(bg)
    cr.fill()

    # Recessed glass pane
    glass = [
        proj(ax, ay, u0, -recess, z0),
        proj(ax, ay, u1, -recess, z0),
        proj(ax, ay, u1, -recess, z1),
        proj(ax, ay, u0, -recess, z1),
    ]
    gg = cairo.LinearGradient(*proj(ax, ay, u0, -recess, z1), *proj(ax, ay, u1, -recess, z0))
    if warm:
        gg.add_color_stop_rgb(0.0, *hex_rgb("#fff5cf"))
        gg.add_color_stop_rgb(0.55, *hex_rgb("#ffe29e"))
        gg.add_color_stop_rgb(1.0, *hex_rgb("#f6b979"))
    else:
        gg.add_color_stop_rgb(0.0, *hex_rgb("#e2f7fb"))
        gg.add_color_stop_rgb(1.0, *hex_rgb("#9cd4e8"))
    poly(cr, glass)
    cr.set_source(gg)
    cr.fill()

    # Window recess side reveals
    left_rev = [proj(ax, ay, u0, -recess, z0), proj(ax, ay, u0, 0.0, z0), proj(ax, ay, u0, 0.0, z1), proj(ax, ay, u0, -recess, z1)]
    bot_rev = [proj(ax, ay, u0, -recess, z0), proj(ax, ay, u1, -recess, z0), proj(ax, ay, u1, 0.0, z0), proj(ax, ay, u0, 0.0, z0)]
    _fill_poly(cr, left_rev, shade_rgb(sp["wall_a"], 0.72, cool=0.10))
    _fill_poly(cr, bot_rev, hex_rgb("#f6efe4"))

    # Mullions
    cr.save()
    cr.set_line_width(2.0)
    set_rgb(cr, (0.97, 0.94, 0.89), 0.95)
    for i in range(1, panes):
        um = u0 + du * (i / panes)
        cr.move_to(*proj(ax, ay, um, -recess * 0.4, z0))
        cr.line_to(*proj(ax, ay, um, -recess * 0.4, z1))
    zm = z0 + dz * 0.56
    cr.move_to(*proj(ax, ay, u0, -recess * 0.4, zm))
    cr.line_to(*proj(ax, ay, u1, -recess * 0.4, zm))
    cr.stroke()
    cr.restore()

    # Protruding sill
    _iso_box(cr, ax, ay, u0 - 2.5, -1.0, z0 - 2.4, du + 5.0, 4.0, 2.4, "#faf3e8", "#e2d4c2", "#c8b9aa", outline_alpha=0.14)
    # Outer crisp frame line
    frame_pts = [proj(ax, ay, u0, 0.0, z0), proj(ax, ay, u1, 0.0, z0), proj(ax, ay, u1, 0.0, z1), proj(ax, ay, u0, 0.0, z1)]
    _stroke_poly(cr, frame_pts, (0.36, 0.30, 0.28), 0.35, 1.3)
    # Subtle window glow aura
    poly(cr, frame_pts)
    set_rgba(cr, "#ffe9b0" if warm else "#b6ebf5", 0.14)
    cr.fill()
    _ = T


def _draw_window_b(
    cr: Any, sp: dict[str, Any], v0: float, dv: float, z0: float, dz: float,
    warm: bool = True, beam_len: float = 110.0,
) -> None:
    import cairo
    ax, ay = sp["ax"], sp["ay"]
    v1, z1 = v0 + dv, z0 + dz
    recess = 5.5

    beam_pts = [
        proj(ax, ay, 1.0, v0 + 2.0, 0.0),
        proj(ax, ay, 1.0, v1 - 2.0, 0.0),
        proj(ax, ay, beam_len, v1 + 18.0, 0.0),
        proj(ax, ay, beam_len, v0 + 26.0, 0.0),
    ]
    bg = cairo.LinearGradient(*proj(ax, ay, 0.0, v0 + dv * 0.5, 0.0), *proj(ax, ay, beam_len, v0 + dv * 0.5 + 20.0, 0.0))
    bg.add_color_stop_rgba(0.0, 1.0, 0.90, 0.64, 0.22 if warm else 0.18)
    bg.add_color_stop_rgba(1.0, 1.0, 0.87, 0.58, 0.0)
    poly(cr, beam_pts)
    cr.set_source(bg)
    cr.fill()

    glass = [
        proj(ax, ay, -recess, v0, z0),
        proj(ax, ay, -recess, v1, z0),
        proj(ax, ay, -recess, v1, z1),
        proj(ax, ay, -recess, v0, z1),
    ]
    gg = cairo.LinearGradient(*proj(ax, ay, -recess, v0, z1), *proj(ax, ay, -recess, v1, z0))
    gg.add_color_stop_rgb(0.0, *hex_rgb("#fff5cf"))
    gg.add_color_stop_rgb(0.55, *hex_rgb("#ffdca0"))
    gg.add_color_stop_rgb(1.0, *hex_rgb("#f0b57c"))
    poly(cr, glass)
    cr.set_source(gg)
    cr.fill()

    top_rev = [proj(ax, ay, -recess, v0, z1), proj(ax, ay, -recess, v1, z1), proj(ax, ay, 0.0, v1, z1), proj(ax, ay, 0.0, v0, z1)]
    bot_rev = [proj(ax, ay, -recess, v0, z0), proj(ax, ay, -recess, v1, z0), proj(ax, ay, 0.0, v1, z0), proj(ax, ay, 0.0, v0, z0)]
    _fill_poly(cr, top_rev, shade_rgb(sp["wall_b"], 0.72, cool=0.12))
    _fill_poly(cr, bot_rev, hex_rgb("#f3ece2"))

    cr.save()
    cr.set_line_width(2.0)
    set_rgb(cr, (0.97, 0.94, 0.89), 0.95)
    vm = v0 + dv * 0.5
    cr.move_to(*proj(ax, ay, -recess * 0.4, vm, z0))
    cr.line_to(*proj(ax, ay, -recess * 0.4, vm, z1))
    zm = z0 + dz * 0.56
    cr.move_to(*proj(ax, ay, -recess * 0.4, v0, zm))
    cr.line_to(*proj(ax, ay, -recess * 0.4, v1, zm))
    cr.stroke()
    cr.restore()

    _iso_box(cr, ax, ay, -1.0, v0 - 2.5, z0 - 2.4, 4.0, dv + 5.0, 2.4, "#faf3e8", "#ded2c4", "#bfb2a4", outline_alpha=0.14)
    frame_pts = [proj(ax, ay, 0.0, v0, z0), proj(ax, ay, 0.0, v1, z0), proj(ax, ay, 0.0, v1, z1), proj(ax, ay, 0.0, v0, z1)]
    _stroke_poly(cr, frame_pts, (0.36, 0.30, 0.28), 0.35, 1.3)


# ---------------------------------------------------------------------------
# Signature low-poly furniture & props (RVSTU-inspired)
# ---------------------------------------------------------------------------


def _draw_plant(cr: Any, ax: float, ay: float, u: float, v: float, scale: float = 1.0, kind: str = "monstera") -> None:
    _iso_contact_shadow(cr, ax, ay, u - 8 * scale, v - 8 * scale, 16 * scale, 16 * scale, 0.22, 2.5 * scale)
    pot_h = 13.0 * scale
    pot_rx = 7.5 * scale
    _iso_cylinder(cr, ax, ay, u, v, 0.0, pot_rx, pot_rx * 0.5, pot_h, "#634131", "#cc7e5c", "#98583e", steps=14)
    # Pot rim
    _iso_cylinder(cr, ax, ay, u, v, pot_h - 2.2 * scale, pot_rx * 1.15, pot_rx * 0.58, 2.6 * scale, "#d98c68", "#d2835f", "#9e5c40", steps=14)

    cx, cy = proj(ax, ay, u, v, pot_h)
    if kind == "snake":
        # Upright pointed low-poly blades
        blades = [(-5, 22, "#469473"), (-2, 27, "#5cb38c"), (1.5, 24, "#3b7f64"), (4.5, 19, "#69c298"), (-3.5, 16, "#78cf9f")]
        for ox, h, col in blades:
            bx = cx + ox * scale
            pts = [(bx - 2.6 * scale, cy + 1.0), (bx, cy - h * scale), (bx + 2.6 * scale, cy + 1.0)]
            _fill_poly(cr, pts, hex_rgb(col))
            _stroke_poly(cr, pts, (1.0, 0.98, 0.85), 0.16, 0.5)
        return

    # Layered broad low-poly leaves (monstera / ficus)
    leaves = [
        (-11, -13, -0.7, 9.0, 5.2, "#3f8760"),
        (11, -12, 0.6, 8.8, 5.0, "#367354"),
        (-8, -22, -0.35, 9.5, 5.6, "#4da172"),
        (7, -23, 0.35, 9.2, 5.4, "#46966b"),
        (0, -28, 0.0, 8.8, 5.8, "#64bd8a"),
        (-2, -16, -0.1, 7.6, 4.4, "#57b07e"),
    ] if kind == "ficus" else [
        (-11, -10, -0.75, 9.5, 5.5, "#3a7d5c"),
        (10, -10, 0.72, 9.0, 5.0, "#31694d"),
        (-5, -18, -0.30, 10.2, 6.0, "#4ca373"),
        (6, -17, 0.35, 9.2, 5.5, "#429066"),
        (0, -23, 0.02, 8.2, 5.2, "#62bd87"),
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
        _stroke_poly(cr, pts, (0.95, 1.0, 0.90), 0.14, 0.6)
        cr.restore()


def _draw_floor_lamp(cr: Any, ax: float, ay: float, u: float, v: float, shade_col: str = "#fff1cf") -> None:
    import cairo
    _iso_contact_shadow(cr, ax, ay, u - 7, v - 7, 14, 14, 0.18, 1.5)
    _iso_cylinder(cr, ax, ay, u, v, 0.0, 6.5, 3.2, 2.2, "#c8a76e", "#a98954", "#7e633b", steps=14)
    bx, by = proj(ax, ay, u, v, 2.0)
    tx, ty = proj(ax, ay, u, v, 44.0)
    cr.save()
    cr.set_line_width(2.0)
    set_rgba(cr, "#d7b676", 0.95)
    cr.move_to(bx, by)
    cr.line_to(tx, ty)
    cr.stroke()
    cr.restore()
    # Soft warm ambient cone beneath shade
    glow = cairo.RadialGradient(tx, ty + 14, 2, tx, ty + 18, 28)
    glow.add_color_stop_rgba(0.0, *hex_rgb("#ffd98a"), 0.28)
    glow.add_color_stop_rgba(1.0, *hex_rgb("#ffd98a"), 0.0)
    cr.set_source(glow)
    cr.arc(tx, ty + 18, 28, 0, math.tau)
    cr.fill()
    # Tapered conical shade
    pts = [(tx - 8.5, ty + 5), (tx + 8.5, ty + 5), (tx + 5.5, ty - 8), (tx - 5.5, ty - 8)]
    _fill_poly(cr, pts, hex_rgb(shade_col))
    _stroke_poly(cr, pts, (0.65, 0.50, 0.30), 0.28, 0.8)


def _draw_wall_frame_a(cr: Any, ax: float, ay: float, u0: float, du: float, z0: float, dz: float, frame_col: str, bg_col: str) -> list[tuple[float, float]]:
    pts = [proj(ax, ay, u0, 1.2, z0), proj(ax, ay, u0 + du, 1.2, z0), proj(ax, ay, u0 + du, 1.2, z0 + dz), proj(ax, ay, u0, 1.2, z0 + dz)]
    _iso_box(cr, ax, ay, u0, 0.0, z0, du, 2.2, dz, frame_col, shade_rgb(frame_col, 0.86), shade_rgb(frame_col, 0.65), outline_alpha=0.20)
    in_pts = [proj(ax, ay, u0 + 2.5, 2.3, z0 + 2.5), proj(ax, ay, u0 + du - 2.5, 2.3, z0 + 2.5), proj(ax, ay, u0 + du - 2.5, 2.3, z0 + dz - 2.5), proj(ax, ay, u0 + 2.5, 2.3, z0 + dz - 2.5)]
    _fill_poly(cr, in_pts, hex_rgb(bg_col))
    return pts


def _draw_wall_frame_b(cr: Any, ax: float, ay: float, v0: float, dv: float, z0: float, dz: float, frame_col: str, bg_col: str) -> None:
    _iso_box(cr, ax, ay, 0.0, v0, z0, 2.2, dv, dz, frame_col, shade_rgb(frame_col, 0.84), shade_rgb(frame_col, 0.68), outline_alpha=0.20)
    in_pts = [proj(ax, ay, 2.3, v0 + 2.5, z0 + 2.5), proj(ax, ay, 2.3, v0 + dv - 2.5, z0 + 2.5), proj(ax, ay, 2.3, v0 + dv - 2.5, z0 + dz - 2.5), proj(ax, ay, 2.3, v0 + 2.5, z0 + dz - 2.5)]
    _fill_poly(cr, in_pts, hex_rgb(bg_col))


def _draw_prompt_lab_props(cr: Any, sp: dict[str, Any]) -> None:
    ax, ay = sp["ax"], sp["ay"]
    # Corkboard on wall B with colorful pinned notes
    _draw_wall_frame_b(cr, ax, ay, 34.0, 82.0, 20.0, 28.0, "#8d6342", "#c89660")
    notes = [(40, 32, 12, 10, "#f9e2af"), (56, 36, 13, 10, "#f5c2e7"), (74, 30, 11, 11, "#a6e3a1"), (92, 34, 14, 10, "#89dceb"), (48, 22, 12, 8, "#fab387"), (72, 21, 16, 8, "#ffffff")]
    for nv, nz, dv, dz, col in notes:
        np = [proj(ax, ay, 2.6, nv, nz), proj(ax, ay, 2.6, nv + dv, nz), proj(ax, ay, 2.6, nv + dv, nz + dz), proj(ax, ay, 2.6, nv, nz + dz)]
        _fill_poly(cr, np, hex_rgb(col), 0.96)
        px, py = proj(ax, ay, 2.8, nv + dv * 0.5, nz + dz - 1.5)
        cr.new_path()
        set_rgba(cr, "#e05873", 0.95)
        cr.arc(px, py, 1.4, 0, math.tau)
        cr.fill()

    # Wall shelf with pencil cups & sketch folders on wall A
    _iso_box(cr, ax, ay, 28.0, 0.0, 32.0, 86.0, 12.0, 3.2, "#a77c58", "#8e6646", "#6c4c34")
    _iso_box(cr, ax, ay, 36.0, 2.0, 35.2, 8.0, 7.0, 9.5, "#f9e2af", "#f0cf7d", "#c7a354")
    _iso_box(cr, ax, ay, 48.0, 2.0, 35.2, 7.0, 7.0, 7.5, "#89dceb", "#6bbcd0", "#4f8fa0")
    _iso_box(cr, ax, ay, 66.0, 2.0, 35.2, 18.0, 8.0, 4.0, "#f5f0e6", "#d9d1c3", "#b8afa2")
    _iso_box(cr, ax, ay, 88.0, 2.0, 35.2, 18.0, 8.0, 5.5, "#f5c2e7", "#d99ec9", "#b37ba3")

    # Standing easel / whiteboard behind & between Solène and Théo
    _iso_contact_shadow(cr, ax, ay, 88.0, 24.0, 62.0, 18.0, 0.18, 2.0)
    cr.save()
    cr.set_line_width(2.0)
    set_rgba(cr, "#7f583d", 0.95)
    for lu, lv, lz in [(94, 34, 0), (144, 34, 0), (119, 18, 0)]:
        cr.move_to(*proj(ax, ay, lu, lv, lz))
        cr.line_to(*proj(ax, ay, 119.0 + (lu - 119.0) * 0.65, 29.0, 39.0))
    cr.stroke()
    cr.restore()
    _iso_box(cr, ax, ay, 86.0, 26.0, 16.0, 66.0, 4.0, 32.0, "#b8906a", "#f8f7f2", "#d8d4cc", outline_alpha=0.22)
    # Post-its & BRIEF arrow on whiteboard
    for pu, pz, col in [(94, 34, "#f9e2af"), (104, 32, "#fab387"), (132, 34, "#a6e3a1"), (141, 31, "#89dceb")]:
        pp = [proj(ax, ay, pu, 30.3, pz), proj(ax, ay, pu + 7, 30.3, pz), proj(ax, ay, pu + 7, 30.3, pz + 7), proj(ax, ay, pu, 30.3, pz + 7)]
        _fill_poly(cr, pp, hex_rgb(col))
    cr.save()
    cr.set_line_width(1.6)
    set_rgba(cr, "#5c6a8a", 0.85)
    cr.move_to(*proj(ax, ay, 113, 30.4, 28))
    cr.line_to(*proj(ax, ay, 129, 30.4, 28))
    cr.move_to(*proj(ax, ay, 125, 30.4, 30.5))
    cr.line_to(*proj(ax, ay, 129, 30.4, 28))
    cr.line_to(*proj(ax, ay, 125, 30.4, 25.5))
    # Subtle sketch lines under post-its
    cr.set_line_width(1.0)
    set_rgba(cr, "#7f8aa8", 0.55)
    for uz in (24.0, 21.0):
        cr.move_to(*proj(ax, ay, 94, 30.4, uz))
        cr.line_to(*proj(ax, ay, 114, 30.4, uz))
        cr.move_to(*proj(ax, ay, 128, 30.4, uz))
        cr.line_to(*proj(ax, ay, 146, 30.4, uz))
    cr.stroke()
    cr.restore()

    # Low side credenza + monstera plant
    _iso_contact_shadow(cr, ax, ay, 10.0, 152.0, 26.0, 36.0, 0.22, 2.0)
    _iso_box(cr, ax, ay, 10.0, 152.0, 0.0, 24.0, 36.0, 16.0, "#e9d7bf", "#d0b89c", "#a38c76")
    _iso_box(cr, ax, ay, 14.0, 158.0, 16.0, 14.0, 10.0, 5.0, "#f5c2e7", "#d99ec9", "#b37ba3")
    _draw_plant(cr, ax, ay, 214.0, 30.0, 1.05, kind="monstera")
    _draw_plant(cr, ax, ay, 212.0, 174.0, 0.82, kind="ficus")


def _draw_ceo_office_props(cr: Any, sp: dict[str, Any]) -> None:
    ax, ay = sp["ax"], sp["ay"]
    # Framed landscape painting on wall B
    _draw_wall_frame_b(cr, ax, ay, 56.0, 88.0, 22.0, 34.0, "#d8b468", "#2d2a4a")
    # Stylized low-poly mountains + warm sunset inside painting
    sun_x, sun_y = proj(ax, ay, 2.6, 102.0, 44.0)
    cr.new_path()
    set_rgba(cr, "#fab387", 0.92)
    cr.arc(sun_x, sun_y, 6.2, 0, math.tau)
    cr.fill()
    m1 = [proj(ax, ay, 2.7, 60.0, 25.0), proj(ax, ay, 2.7, 86.0, 44.0), proj(ax, ay, 2.7, 114.0, 25.0)]
    m2 = [proj(ax, ay, 2.7, 88.0, 25.0), proj(ax, ay, 2.7, 118.0, 48.0), proj(ax, ay, 2.7, 140.0, 25.0)]
    _fill_poly(cr, m1, hex_rgb("#6d5285"))
    _fill_poly(cr, m2, hex_rgb("#483862"))

    # Executive credenza along back-right wall (under window / side)
    _iso_contact_shadow(cr, ax, ay, 72.0, 8.0, 118.0, 22.0, 0.24, 2.5)
    _iso_box(cr, ax, ay, 72.0, 8.0, 0.0, 118.0, 20.0, 17.0, "#5e3f35", "#4c3129", "#372324")
    # Brass handles + dossier stacks + coffee tray
    for hu in (86, 118, 150):
        _iso_box(cr, ax, ay, hu, 28.0, 10.0, 10.0, 1.5, 1.6, "#e3c168", "#caa650", "#9c7d36", outline_alpha=0.0)
    _iso_box(cr, ax, ay, 84.0, 12.0, 17.0, 22.0, 12.0, 4.0, "#cba6f7", "#a683d4", "#7b5fa3")
    _iso_box(cr, ax, ay, 114.0, 13.0, 17.0, 20.0, 10.0, 2.6, "#e8dfd2", "#cfc4b6", "#aa9f94")
    _iso_cylinder(cr, ax, ay, 160.0, 18.0, 17.0, 4.2, 2.1, 5.5, "#6f4e37", "#f5efe6", "#cfc7bc", steps=10)

    # Cream/velvet executive sofa along wall B
    _iso_contact_shadow(cr, ax, ay, 10.0, 74.0, 32.0, 82.0, 0.24, 3.0)
    _iso_box(cr, ax, ay, 10.0, 74.0, 0.0, 28.0, 82.0, 11.0, "#f2e8dc", "#dfd1c2", "#bdae9f")
    _iso_box(cr, ax, ay, 10.0, 74.0, 11.0, 9.0, 82.0, 14.0, "#f6eee4", "#e3d6c8", "#c2b4a6")
    _iso_box(cr, ax, ay, 10.0, 74.0, 11.0, 28.0, 9.0, 9.0, "#f4ebe0", "#ddd0c0", "#baa99a")
    _iso_box(cr, ax, ay, 10.0, 147.0, 11.0, 28.0, 9.0, 9.0, "#f4ebe0", "#ddd0c0", "#baa99a")
    # Two velvet accent pillows
    _iso_box(cr, ax, ay, 19.0, 86.0, 11.0, 7.0, 14.0, 10.0, "#9168bf", "#7b53a6", "#5a397e")
    _iso_box(cr, ax, ay, 19.0, 132.0, 11.0, 7.0, 13.0, 9.5, "#e3c168", "#caa650", "#9c7e35")

    # Low coffee table near sofa (leaves plenty of space around Aria at u=124, v=116)
    _iso_contact_shadow(cr, ax, ay, 48.0, 94.0, 20.0, 42.0, 0.22, 2.0)
    _iso_box(cr, ax, ay, 48.0, 94.0, 7.0, 20.0, 42.0, 3.0, "#a8c7da", "#6c4d3e", "#4e362c")
    for lu, lv in [(50, 96), (64, 96), (50, 132), (64, 132)]:
        _iso_box(cr, ax, ay, lu, lv, 0.0, 2.4, 2.4, 7.0, "#4a332b")

    # Tall brass floor lamp & grand ficus
    _draw_floor_lamp(cr, ax, ay, 212.0, 22.0, "#fff0c4")
    _draw_plant(cr, ax, ay, 28.0, 24.0, 1.32, kind="ficus")
    _draw_plant(cr, ax, ay, 216.0, 194.0, 0.94, kind="monstera")


def _draw_research_lab_props(cr: Any, sp: dict[str, Any]) -> None:
    ax, ay = sp["ax"], sp["ay"]
    # 3D floor-to-top bookcase on back-right wall (filled with colorful tilted books!)
    _iso_contact_shadow(cr, ax, ay, 24.0, 4.0, 134.0, 22.0, 0.24, 2.5)
    _iso_box(cr, ax, ay, 24.0, 4.0, 0.0, 134.0, 18.0, 48.0, "#8f6544", "#6e4b32", "#4d3424")
    book_cols = ["#89b4fa", "#89dceb", "#a6e3a1", "#f9e2af", "#cba6f7", "#fab387", "#f38ba8", "#e5c890"]
    for sh_i, sz in enumerate((5.0, 19.0, 33.0)):
        # Shelf recess backing
        recess = [proj(ax, ay, 28.0, 22.2, sz), proj(ax, ay, 154.0, 22.2, sz), proj(ax, ay, 154.0, 22.2, sz + 11.0), proj(ax, ay, 28.0, 22.2, sz + 11.0)]
        _fill_poly(cr, recess, hex_rgb("#39281d"))
        bu = 30.0
        bi = sh_i * 5
        while bu < 149.0:
            bw = 4.2 + (bi % 3) * 1.6
            bh = 7.2 + ((bi * 3) % 4) * 1.1
            tilt = 1.6 if (bi % 6 == 4) else 0.0
            bp = [
                proj(ax, ay, bu, 22.3, sz),
                proj(ax, ay, bu + bw, 22.3, sz),
                proj(ax, ay, bu + bw + tilt, 22.3, sz + bh),
                proj(ax, ay, bu + tilt, 22.3, sz + bh),
            ]
            _fill_poly(cr, bp, hex_rgb(book_cols[bi % len(book_cols)]), 0.92)
            bu += bw + 1.8
            bi += 1
        # Shelf plank lip
        _iso_box(cr, ax, ay, 26.0, 21.0, sz - 1.6, 130.0, 2.2, 1.8, "#a87d56", "#8c6340", "#63432b", outline_alpha=0.1)

    # Framed architectural blueprint sketch on wall B
    _draw_wall_frame_b(cr, ax, ay, 36.0, 74.0, 22.0, 26.0, "#708496", "#23425d")
    cr.save()
    cr.set_line_width(0.8)
    set_rgba(cr, "#89dceb", 0.72)
    for gv in (46, 62, 78, 94):
        cr.move_to(*proj(ax, ay, 2.5, gv, 26))
        cr.line_to(*proj(ax, ay, 2.5, gv, 44))
    for gz in (30, 38):
        cr.move_to(*proj(ax, ay, 2.5, 42, gz))
        cr.line_to(*proj(ax, ay, 2.5, 102, gz))
    cr.stroke()
    cr.restore()

    # Blueprint roll bin near corner
    _iso_contact_shadow(cr, ax, ay, 166.0, 12.0, 22.0, 22.0, 0.22, 1.8)
    _iso_cylinder(cr, ax, ay, 176.0, 22.0, 0.0, 10.0, 5.0, 16.0, "#243b52", "#355875", "#1f374d", steps=14)
    for ox, oy, col in [(-3, 8, "#d4f3f9"), (2, 10, "#89dceb"), (5, 7, "#f9e2af")]:
        cx, cy = proj(ax, ay, 176.0 + ox, 22.0, 16.0)
        pts = [(cx - 2.2, cy + 2), (cx + ox * 0.5 - 2.0, cy - oy), (cx + ox * 0.5 + 2.2, cy - oy), (cx + 2.2, cy + 2)]
        _fill_poly(cr, pts, hex_rgb(col))

    # Reading armchair + floor lamp
    _iso_contact_shadow(cr, ax, ay, 18.0, 74.0, 28.0, 30.0, 0.22, 2.0)
    _iso_box(cr, ax, ay, 18.0, 74.0, 0.0, 28.0, 30.0, 11.0, "#50788c", "#3e6274", "#2e4856")
    _iso_box(cr, ax, ay, 18.0, 74.0, 11.0, 9.0, 30.0, 16.0, "#5c889e", "#466d80", "#325161")
    _iso_box(cr, ax, ay, 27.0, 82.0, 11.0, 12.0, 14.0, 6.0, "#f9e2af", "#dfc485", "#b3995e")
    _draw_floor_lamp(cr, ax, ay, 18.0, 134.0, "#ffefc8")
    _draw_plant(cr, ax, ay, 174.0, 206.0, 0.96, kind="monstera")


def _draw_dev_core_props(cr: Any, sp: dict[str, Any]) -> None:
    ax, ay = sp["ax"], sp["ay"]
    # Wall Kanban board on wall A
    _draw_wall_frame_a(cr, ax, ay, 36.0, 138.0, 20.0, 32.0, "#526078", "#1a2232")
    cols = [(44, "#f9e2af"), (88, "#89b4fa"), (132, "#a6e3a1")]
    for cu, col in cols:
        for rz in (40, 33, 26):
            cp = [proj(ax, ay, cu, 2.5, rz), proj(ax, ay, cu + 32, 2.5, rz), proj(ax, ay, cu + 32, 2.5, rz + 4.8), proj(ax, ay, cu, 2.5, rz + 4.8)]
            _fill_poly(cr, cp, hex_rgb(col), 0.72 if rz > 26 else 0.35)

    # Wall Pipeline / Code display on wall A
    _draw_wall_frame_a(cr, ax, ay, 198.0, 130.0, 20.0, 32.0, "#4e647a", "#111824")
    bars = [
        (206, 44, 24, "#cba6f7"), (234, 44, 42, "#89b4fa"), (280, 44, 34, "#a6e3a1"),
        (206, 36, 18, "#f9e2af"), (228, 36, 62, "#89dceb"), (294, 36, 22, "#a6e3a1"),
        (206, 28, 36, "#89b4fa"), (246, 28, 28, "#f5c2e7"), (278, 28, 32, "#a6e3a1"),
    ]
    for bu, bz, blen, col in bars:
        bp = [proj(ax, ay, bu, 2.5, bz), proj(ax, ay, bu + blen, 2.5, bz), proj(ax, ay, bu + blen, 2.5, bz + 3.6), proj(ax, ay, bu, 2.5, bz + 3.6)]
        _fill_poly(cr, bp, hex_rgb(col), 0.78)

    # Low frosted glass divider partition on wall B edge (open-plan feel)
    _iso_box(cr, ax, ay, 12.0, 160.0, 0.0, 18.0, 4.0, 24.0, "#9ab6cf", "#a6c5dd", "#7b9bb5", outline_alpha=0.22)
    _iso_box(cr, ax, ay, 12.0, 160.0, 0.0, 18.0, 4.0, 4.0, "#5c677d")

    # Water cooler near back-left corner
    _iso_contact_shadow(cr, ax, ay, 14.0, 18.0, 16.0, 16.0, 0.20, 1.5)
    _iso_box(cr, ax, ay, 14.0, 18.0, 0.0, 15.0, 15.0, 22.0, "#eef2f7", "#d4dce8", "#aab6ca")
    _iso_cylinder(cr, ax, ay, 21.5, 25.5, 22.0, 6.2, 3.1, 12.0, "#bfe9fb", "#7bc9ee", "#52a2cf", steps=14)
    # Taps
    _iso_box(cr, ax, ay, 17.5, 33.0, 15.0, 2.2, 1.2, 2.2, "#f38ba8", outline_alpha=0.0)
    _iso_box(cr, ax, ay, 21.5, 33.0, 15.0, 2.2, 1.2, 2.2, "#89b4fa", outline_alpha=0.0)

    # Signature 3D Server Rack at EXACT u=344..376, v=12..46, dz=54
    rs = DEV_RACK_SPEC
    _iso_contact_shadow(cr, ax, ay, rs["u0"], rs["v0"], rs["du"], rs["dv"], 0.28, 3.0)
    _iso_box(cr, ax, ay, rs["u0"], rs["v0"], 0.0, rs["du"], rs["dv"], rs["dz"], "#2d3246", "#1d2232", "#141824", edge_hi=0.22, outline_alpha=0.35)
    # Front-left server blade bays (v = v0 + dv)
    vf = rs["v0"] + rs["dv"] + 0.3
    for i in range(5):
        z = 7.5 + i * 8.4
        bay = [proj(ax, ay, rs["u0"] + 3.0, vf, z), proj(ax, ay, rs["u0"] + rs["du"] - 3.0, vf, z), proj(ax, ay, rs["u0"] + rs["du"] - 3.0, vf, z + 6.4), proj(ax, ay, rs["u0"] + 3.0, vf, z + 6.4)]
        _fill_poly(cr, bay, hex_rgb("#2e354a"))
        _stroke_poly(cr, bay, (0.45, 0.56, 0.78), 0.26, 0.6)
    # Right face ventilation louvers
    cr.save()
    cr.set_line_width(0.85)
    set_rgba(cr, "#52607a", 0.45)
    ur = rs["u0"] + rs["du"] + 0.3
    for z in range(8, 48, 5):
        cr.move_to(*proj(ax, ay, ur, rs["v0"] + 5.0, z))
        cr.line_to(*proj(ax, ay, ur, rs["v0"] + rs["dv"] - 5.0, z))
    cr.stroke()
    cr.restore()

    # Large corner plants framing open plan
    _draw_plant(cr, ax, ay, 360.0, 174.0, 1.08, kind="monstera")
    _draw_plant(cr, ax, ay, 28.0, 172.0, 0.88, kind="ficus")


def _draw_review_arena_props(cr: Any, sp: dict[str, Any]) -> None:
    ax, ay = sp["ax"], sp["ay"]
    # Checklist board on wall A
    _draw_wall_frame_a(cr, ax, ay, 34.0, 108.0, 22.0, 28.0, "#8f626e", "#241b25")
    for idx_r, (rz, col) in enumerate(((41, "#a6e3a1"), (34, "#a6e3a1"), (27, "#f9e2af"))):
        dot_x, dot_y = proj(ax, ay, 42.0, 2.5, rz + 2.0)
        if idx_r < 2:
            cr.save()
            cr.set_line_width(1.3)
            set_rgba(cr, col, 0.95)
            cr.move_to(dot_x - 2.4, dot_y + 0.1)
            cr.line_to(dot_x - 0.5, dot_y + 1.8)
            cr.line_to(dot_x + 2.6, dot_y - 1.8)
            cr.stroke()
            cr.restore()
        else:
            cr.new_path()
            set_rgba(cr, col, 0.92)
            cr.arc(dot_x, dot_y, 2.0, 0, math.tau)
            cr.fill()
        bp = [proj(ax, ay, 49.0, 2.5, rz), proj(ax, ay, 128.0 - idx_r * 10.0, 2.5, rz), proj(ax, ay, 128.0 - idx_r * 10.0, 2.5, rz + 3.2), proj(ax, ay, 49.0, 2.5, rz + 3.2)]
        _fill_poly(cr, bp, hex_rgb("#dce0f0"), 0.58)

    # Compact credenza along wall B with binders
    _iso_contact_shadow(cr, ax, ay, 8.0, 28.0, 20.0, 62.0, 0.22, 2.0)
    _iso_box(cr, ax, ay, 8.0, 28.0, 0.0, 18.0, 62.0, 16.0, "#754f58", "#5f3e46", "#452d34")
    for bv, col in [(36, "#f38ba8"), (44, "#a6e3a1"), (52, "#f9e2af")]:
        _iso_box(cr, ax, ay, 12.0, bv, 16.0, 10.0, 5.5, 9.0, col)

    # Elliptical round meeting table at EXACT (u=158, v=56), rx=42, ry=21
    cu, cv, rx, ry = 158.0, 56.0, 42.0, 21.0
    # 4 surrounding low-poly stools (drawn behind/around table)
    stools = [(cu - 34, cv - 18), (cu + 34, cv - 18), (cu - 32, cv + 22), (cu + 32, cv + 22)]
    for su, sv in stools[:2]:
        _iso_contact_shadow(cr, ax, ay, su - 7, sv - 7, 14, 14, 0.20, 1.5)
        _iso_cylinder(cr, ax, ay, su, sv, 0.0, 6.0, 3.0, 9.0, "#4e3945", "#3a2933", "#2b1e26", steps=12)
        _iso_cylinder(cr, ax, ay, su, sv, 9.0, 8.2, 4.1, 3.0, "#a86178", "#8f4e63", "#693848", steps=14)

    _iso_contact_shadow(cr, ax, ay, cu - 38, cv - 38, 76, 76, 0.26, 2.0)
    # Central pedestal base
    _iso_cylinder(cr, ax, ay, cu, cv, 0.0, 15.0, 7.5, 3.5, "#59434d", "#45333b", "#31242b", steps=18)
    _iso_cylinder(cr, ax, ay, cu, cv, 3.5, 6.0, 3.0, 14.0, "#4c3842", "#3e2d36", "#2c2026", steps=14)
    # Thick elliptical tabletop
    _iso_cylinder(cr, ax, ay, cu, cv, 17.5, rx, ry, 4.2, "#46333e", "#36252f", "#271a22", steps=30)
    # Accent inlay ring + tiny dossiers & scale emblem
    tcx, tcy = proj(ax, ay, cu, cv, 21.8)
    ring = [(tcx + math.cos(i * math.tau / 28) * rx * 0.62, tcy + math.sin(i * math.tau / 28) * ry * 0.62) for i in range(28)]
    _stroke_poly(cr, ring, hex_rgb("#f38ba8"), 0.42, 1.2)
    cr.new_path()
    set_rgba(cr, "#f38ba8", 0.24)
    poly(cr, [(tcx + math.cos(i * math.tau / 20) * rx * 0.25, tcy + math.sin(i * math.tau / 20) * ry * 0.25) for i in range(20)])
    cr.fill()
    # Two review folders on tabletop
    _iso_box(cr, ax, ay, cu - 20, cv - 4, 21.7, 13.0, 9.0, 1.4, "#f9e2af", outline_alpha=0.1)
    _iso_box(cr, ax, ay, cu + 8, cv - 6, 21.7, 12.0, 9.0, 1.4, "#a6e3a1", outline_alpha=0.1)
    # Front 2 stools
    for su, sv in stools[2:]:
        _iso_contact_shadow(cr, ax, ay, su - 7, sv - 7, 14, 14, 0.20, 1.5)
        _iso_cylinder(cr, ax, ay, su, sv, 0.0, 6.0, 3.0, 9.0, "#4e3945", "#3a2933", "#2b1e26", steps=12)
        _iso_cylinder(cr, ax, ay, su, sv, 9.0, 8.2, 4.1, 3.0, "#a86178", "#8f4e63", "#693848", steps=14)

    _draw_plant(cr, ax, ay, 286.0, 30.0, 0.98, kind="ficus")
    _draw_plant(cr, ax, ay, 286.0, 198.0, 0.85, kind="monstera")


def _draw_context_ops_props(cr: Any, sp: dict[str, Any]) -> None:
    ax, ay = sp["ax"], sp["ay"]
    # Tall metallic archive cabinets along wall B with colorful category labels
    _iso_contact_shadow(cr, ax, ay, 8.0, 26.0, 26.0, 118.0, 0.24, 2.5)
    for cv, lbl_col in [(26.0, "#94e2d5"), (64.0, "#89b4fa"), (102.0, "#f9e2af")]:
        _iso_box(cr, ax, ay, 8.0, cv, 0.0, 24.0, 34.0, 38.0, "#667c80", "#4f6468", "#36464a")
        for dz in (5.0, 16.0, 27.0):
            # Drawer recessed front face (+u face)
            df = [proj(ax, ay, 32.3, cv + 3.0, dz), proj(ax, ay, 32.3, cv + 31.0, dz), proj(ax, ay, 32.3, cv + 31.0, dz + 8.5), proj(ax, ay, 32.3, cv + 3.0, dz + 8.5)]
            _fill_poly(cr, df, hex_rgb("#43585c"))
            # Label tag
            tag = [proj(ax, ay, 32.5, cv + 11.0, dz + 3.2), proj(ax, ay, 32.5, cv + 23.0, dz + 3.2), proj(ax, ay, 32.5, cv + 23.0, dz + 6.0), proj(ax, ay, 32.5, cv + 11.0, dz + 6.0)]
            _fill_poly(cr, tag, hex_rgb(lbl_col), 0.90)

    # Framed memory telemetry chart on wall A
    _draw_wall_frame_a(cr, ax, ay, 36.0, 78.0, 20.0, 26.0, "#4b6968", "#132224")
    for idx_b, (bu, bh, col) in enumerate([(44, 14, "#94e2d5"), (58, 19, "#a6e3a1"), (72, 11, "#89b4fa"), (86, 17, "#f9e2af"), (100, 9, "#94e2d5")]):
        bp = [proj(ax, ay, bu, 2.5, 24.0), proj(ax, ay, bu + 8.0, 2.5, 24.0), proj(ax, ay, bu + 8.0, 2.5, 24.0 + bh), proj(ax, ay, bu, 2.5, 24.0 + bh)]
        _fill_poly(cr, bp, hex_rgb(col), 0.85)
        _ = idx_b

    # Snake plant & backup caddy
    _draw_plant(cr, ax, ay, 196.0, 176.0, 1.05, kind="snake")
    _draw_plant(cr, ax, ay, 22.0, 174.0, 0.88, kind="snake")


def _draw_bean_bag(cr: Any, ax: float, ay: float, u: float, v: float, base_col: str, hi_col: str, sh_col: str) -> None:
    _iso_contact_shadow(cr, ax, ay, u - 14, v - 14, 28, 28, 0.24, 2.0)
    cx, cy = proj(ax, ay, u, v, 0.0)
    # Faceted low-poly bean bag (5 polygonal facets wrapping around dome)
    base = [
        (cx - 16, cy - 2),
        (cx - 11, cy + 7),
        (cx + 2, cy + 9),
        (cx + 15, cy + 5),
        (cx + 17, cy - 4),
        (cx + 10, cy - 12),
        (cx - 5, cy - 14),
    ]
    top_pt = (cx - 2, cy - 20)
    mid_pt = (cx + 2, cy - 11)
    _fill_poly(cr, base, hex_rgb(base_col))
    facets = [
        ([base[0], base[1], mid_pt, top_pt], hi_col),
        ([base[1], base[2], base[3], mid_pt], base_col),
        ([base[3], base[4], base[5], mid_pt], sh_col),
        ([base[5], base[6], top_pt, mid_pt], base_col),
        ([base[6], base[0], top_pt], hi_col),
    ]
    for pts, col in facets:
        _fill_poly(cr, pts, hex_rgb(col))
        _stroke_poly(cr, pts, (1.0, 0.98, 0.92), 0.14, 0.65)
    # Subtle soft seat dimple
    cr.new_path()
    set_rgb(cr, (0.05, 0.07, 0.10), 0.22)
    cr.arc(cx + 1, cy - 8, 3.2, 0, math.tau)
    cr.fill()


def _draw_usage_obs_props(cr: Any, sp: dict[str, Any]) -> None:
    ax, ay = sp["ax"], sp["ay"]
    # Framed metric poster on wall B
    _draw_wall_frame_b(cr, ax, ay, 36.0, 74.0, 22.0, 25.0, "#b87a5b", "#2a1e18")
    cr.save()
    cr.set_line_width(1.6)
    set_rgba(cr, "#fab387", 0.92)
    pts = [proj(ax, ay, 2.6, v, z) for v, z in [(42, 26), (56, 33), (68, 29), (82, 40), (96, 37), (104, 43)]]
    cr.move_to(*pts[0])
    for px, py in pts[1:]:
        cr.line_to(px, py)
    cr.stroke()
    cr.restore()

    # Startup coffee bar / espresso corner on wall A right side
    _iso_contact_shadow(cr, ax, ay, 140.0, 8.0, 48.0, 20.0, 0.22, 2.0)
    _iso_box(cr, ax, ay, 140.0, 8.0, 0.0, 48.0, 20.0, 17.0, "#d8b490", "#b88e68", "#8a684a")
    _iso_box(cr, ax, ay, 148.0, 11.0, 17.0, 16.0, 12.0, 11.0, "#4c4a52", "#37363d", "#24242a")
    _iso_cylinder(cr, ax, ay, 174.0, 17.0, 17.0, 3.8, 1.9, 4.8, "#6f4e37", "#faf4eb", "#d6cfc6", steps=10)

    # Signature RVSTU Startup lounge corner: 2 faceted bean-bags (green & blue) + wood coffee table + mugs/snacks
    _draw_bean_bag(cr, ax, ay, 34.0, 62.0, "#4f9d78", "#65b58f", "#387558")
    _draw_bean_bag(cr, ax, ay, 38.0, 122.0, "#4d78b8", "#6593d4", "#36588c")
    # Low round wood coffee table between them
    _iso_contact_shadow(cr, ax, ay, 14.0, 84.0, 26.0, 24.0, 0.22, 1.5)
    _iso_cylinder(cr, ax, ay, 28.0, 96.0, 0.0, 4.0, 2.0, 8.5, "#6b4b38", "#593d2d", "#402b20", steps=10)
    _iso_cylinder(cr, ax, ay, 28.0, 96.0, 8.5, 13.0, 6.5, 3.0, "#d9b086", "#bc9066", "#8f6948", steps=18)
    # Ceramic mugs & tiny snack plate
    _iso_cylinder(cr, ax, ay, 24.0, 92.0, 11.5, 2.4, 1.2, 3.2, "#6f4e37", "#faf4eb", "#d4ccc2", steps=10)
    _iso_cylinder(cr, ax, ay, 32.0, 99.0, 11.5, 3.4, 1.7, 1.2, "#f9e2af", "#e0c482", "#b89f63", steps=12)

    _draw_plant(cr, ax, ay, 176.0, 198.0, 0.96, kind="monstera")
    _draw_plant(cr, ax, ay, 22.0, 196.0, 0.86, kind="snake")


def draw_iso_room(cr: Any, room_id: str) -> None:
    sp = ROOMS_ISO[room_id]
    _draw_slab_and_shadow(cr, sp)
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
    """Thin glowing horizontal connector arms joining live consoles to their dioramas."""
    connections = [
        ("context_ops", "#94e2d5", [(486, 986, 514, 986), (486, 1034, 514, 1034)]),
        ("usage_obs", "#fab387", [(1406, 986, 1434, 986), (1406, 1034, 1434, 1034)]),
    ]
    for _rid, col, segs in connections:
        for x1, y1, x2, y2 in segs:
            cr.save()
            cr.set_line_width(4.0)
            set_rgba(cr, col, 0.14)
            cr.move_to(x1, y1)
            cr.line_to(x2, y2)
            cr.stroke()
            cr.set_line_width(1.6)
            set_rgba(cr, col, 0.68)
            cr.move_to(x1, y1)
            cr.line_to(x2, y2)
            cr.stroke()
            for px in (x1, x2):
                cr.new_path()
                set_rgba(cr, col, 0.92)
                cr.arc(px, y1, 2.6, 0, math.tau)
                cr.fill()
            cr.restore()


# ---------------------------------------------------------------------------
# Coffee break lounge ("Coin pause café" — two floating decks & timber bridge)
# ---------------------------------------------------------------------------


def _draw_mini_pouf(
    cr: Any, ax: float, ay: float, u: float, v: float, base_col: str, hi_col: str, sh_col: str, scale: float = 0.58
) -> None:
    cx, cy = proj(ax, ay, u, v, 0.0)
    cr.save()
    cr.translate(cx, cy)
    cr.scale(scale, scale)
    _draw_bean_bag(cr, 0.0, 0.0, 0.0, 0.0, base_col, hi_col, sh_col)
    cr.restore()


def _draw_lounge_bridge(cr: Any) -> None:
    # Vertical timber boardwalk connecting south tip of TOP (148, 610) to north tip of BOT (148, 710)
    x_l, x_r = 124.0, 172.0
    y_t, y_b = 608.0, 716.0

    # Soft shadow beneath bridge spanning the floating gap
    sh_pts = [(x_l + 6.0, y_t + 14.0), (x_r + 12.0, y_t + 14.0), (x_r + 10.0, y_b + 6.0), (x_l + 4.0, y_b + 6.0)]
    _fill_poly(cr, sh_pts, (0.02, 0.03, 0.06), 0.24)

    # Dark walnut underside stringer beams (thickness illusion)
    for bx in (x_l + 2.0, x_r - 7.0):
        beam = [(bx, y_t), (bx + 5.0, y_t), (bx + 5.0, y_b - 2.0), (bx, y_b - 2.0)]
        _fill_poly(cr, beam, hex_rgb("#463026"))

    # Sloped upper landing apron flush with TOP deck's south V-edges
    apron = [(x_l, 598.0), (148.0, 610.0), (x_r, 598.0), (x_r, y_t + 4.0), (x_l, y_t + 4.0)]
    _fill_poly(cr, apron, hex_rgb("#a87b52"))
    _stroke_poly(cr, apron, (0.14, 0.09, 0.06), 0.20, 0.65)

    # Individual wooden deck planks
    plank_n = 9
    dy_step = (y_b - y_t) / plank_n
    for i in range(plank_n):
        py0 = y_t + i * dy_step + 1.0
        py1 = py0 + dy_step - 2.2
        col = "#b88a5e" if i % 2 == 0 else "#aa7c52"
        # Side skirt thickness
        _fill_poly(cr, [(x_l, py1), (x_r, py1), (x_r, py1 + 4.0), (x_l, py1 + 4.0)], hex_rgb("#5a3e30"))
        plank = [(x_l, py0), (x_r, py0), (x_r, py1), (x_l, py1)]
        _fill_poly(cr, plank, hex_rgb(col))
        _stroke_poly(cr, plank, (0.14, 0.09, 0.06), 0.22, 0.65)
        # Subtle sun catch-light along top plank lip
        cr.save()
        cr.set_line_width(0.8)
        set_rgb(cr, (1.0, 0.94, 0.82), 0.26)
        cr.move_to(x_l + 1.5, py0 + 0.6)
        cr.line_to(x_r - 1.5, py0 + 0.6)
        cr.stroke()
        cr.restore()

    # Brass/walnut handrails and corner posts
    posts = [(x_l + 2.0, 604.0), (x_r - 2.0, 604.0), (x_l + 2.0, y_b - 6.0), (x_r - 2.0, y_b - 6.0)]
    for side_x in (x_l + 2.0, x_r - 2.0):
        cr.save()
        cr.set_line_width(2.0)
        set_rgba(cr, "#8d684c", 0.95)
        cr.move_to(side_x, 594.0)
        cr.line_to(side_x, y_b - 18.0)
        cr.stroke()
        cr.set_line_width(1.1)
        set_rgba(cr, "#e3b87a", 0.72)
        cr.move_to(side_x, 599.5)
        cr.line_to(side_x, y_b - 12.5)
        cr.stroke()
        cr.restore()

    for px, py in posts:
        cr.new_path()
        set_rgba(cr, "#4d3428", 0.98)
        cr.rectangle(px - 2.3, py - 14.0, 4.6, 15.0)
        cr.fill()
        cr.new_path()
        set_rgba(cr, "#e5bc7a", 0.95)
        cr.arc(px, py - 14.5, 2.4, 0, math.tau)
        cr.fill()


def _draw_lounge_top_props(cr: Any, sp: dict[str, Any]) -> None:
    ax, ay = sp["ax"], sp["ay"]

    # Warm terracotta oval café rug in center of upper terrace
    cu, cv, rx, ry = 60.0, 62.0, 46.0, 23.0
    _fill_poly(cr, _iso_ellipse_pts(ax, ay, cu + 1.0, cv + 1.0, rx + 2.0, ry + 1.0), (0.06, 0.04, 0.07), 0.18)
    rug_outer = _iso_ellipse_pts(ax, ay, cu, cv, rx, ry)
    _fill_poly(cr, rug_outer, hex_rgb("#6f4439"), 0.88)
    _stroke_poly(cr, rug_outer, hex_rgb("#e5b97d"), 0.65, 1.3)

    # Chalkboard café menu on back-right wall (wall A)
    _draw_wall_frame_a(cr, ax, ay, 24.0, 56.0, 23.0, 17.0, "#754f38", "#241d1c")
    for row_i, (z, col, ln) in enumerate(((35.0, "#f9e2af", 32.0), (30.5, "#fab387", 24.0), (26.5, "#a6e3a1", 28.0))):
        cr.save()
        cr.set_line_width(1.2)
        set_rgba(cr, col, 0.82)
        cr.move_to(*proj(ax, ay, 30.0, 2.5, z))
        cr.line_to(*proj(ax, ay, 30.0 + ln, 2.5, z))
        cr.stroke()
        cr.restore()
        _ = row_i

    # Floating wooden shelf on wall B with tiny jars
    _iso_box(cr, ax, ay, 0.0, 24.0, 27.0, 8.0, 44.0, 2.4, "#9d704f", "#835a3e", "#5f3f2c")
    _iso_cylinder(cr, ax, ay, 4.2, 34.0, 29.4, 2.5, 1.3, 4.5, "#f9e2af", "#e3c888", "#b39a62", steps=10)
    _iso_cylinder(cr, ax, ay, 4.2, 46.0, 29.4, 2.4, 1.2, 5.2, "#94e2d5", "#76c4b8", "#519188", steps=10)
    _iso_cylinder(cr, ax, ay, 4.2, 58.0, 29.4, 2.6, 1.3, 3.8, "#f5c2e7", "#d9a3cc", "#ab7a9e", steps=10)

    # Espresso bar counter along wall A (tucked tight v=2..16 behind scout-researcher)
    _iso_contact_shadow(cr, ax, ay, 14.0, 2.0, 80.0, 16.0, 0.22, 1.8)
    _iso_box(cr, ax, ay, 14.0, 2.0, 0.0, 80.0, 14.0, 13.0, "#8f6244", "#704932", "#4e3325")
    # Cream marble countertop lip
    _iso_box(cr, ax, ay, 13.0, 1.5, 13.0, 82.0, 15.5, 2.2, "#f3eadb", "#ddd0bc", "#b9ab97")
    # Brushed copper front panel trim
    cr.save()
    cr.set_line_width(1.4)
    set_rgba(cr, "#d99262", 0.72)
    cr.move_to(*proj(ax, ay, 18.0, 16.1, 6.5))
    cr.line_to(*proj(ax, ay, 90.0, 16.1, 6.5))
    cr.stroke()
    cr.restore()

    # Copper espresso machine (placed right of scout-researcher so both are crystal clear!)
    _iso_box(cr, ax, ay, 70.0, 4.0, 15.2, 20.0, 10.0, 11.5, "#d89162", "#3b2c2a", "#261d1c")
    _iso_box(cr, ax, ay, 72.0, 13.8, 17.5, 14.0, 1.8, 2.6, "#c9cfd8", "#9aa3b2", "#757e8c", outline_alpha=0.15)
    # Tiny glowing brew LED
    lx, ly = proj(ax, ay, 86.0, 14.2, 23.0)
    cr.new_path()
    set_rgba(cr, "#f9e2af", 0.92)
    cr.arc(lx, ly, 1.2, 0, math.tau)
    cr.fill()
    # Two porcelain espresso cups stacked on left side of counter
    _iso_cylinder(cr, ax, ay, 24.0, 9.0, 15.2, 2.6, 1.3, 3.2, "#6f4e37", "#faf4eb", "#d4ccc2", steps=10)
    _iso_cylinder(cr, ax, ay, 31.0, 9.0, 15.2, 2.4, 1.2, 3.5, "#f5efe6", "#e8dfd2", "#c7bdb2", steps=10)
    # Glass pastry stand / golden croissants & pink macaron
    _iso_cylinder(cr, ax, ay, 46.0, 9.0, 15.2, 5.8, 2.9, 1.4, "#e6c69c", "#caa678", "#9e7e58", steps=14)
    _iso_cylinder(cr, ax, ay, 44.0, 8.2, 16.6, 2.4, 1.2, 2.0, "#f9e2af", "#e3c57a", "#b89c58", steps=10)
    _iso_cylinder(cr, ax, ay, 48.2, 9.8, 16.6, 2.2, 1.1, 1.8, "#f5c2e7", "#d9a2ca", "#ab7a9e", steps=10)

    # Cosy sofa along wall B (u=2..18, v=24..72, tucked behind scope-guardian)
    _iso_contact_shadow(cr, ax, ay, 2.0, 24.0, 18.0, 48.0, 0.22, 1.8)
    _iso_box(cr, ax, ay, 2.0, 24.0, 0.0, 16.0, 48.0, 8.5, "#b36b58", "#965646", "#6e3d32")
    _iso_box(cr, ax, ay, 2.0, 24.0, 8.5, 5.5, 48.0, 9.5, "#c27864", "#9e5c4c", "#744136")
    _iso_box(cr, ax, ay, 2.0, 24.0, 8.5, 16.0, 5.5, 6.0, "#ba705d", "#965646", "#6e3d32")
    _iso_box(cr, ax, ay, 2.0, 66.5, 8.5, 16.0, 5.5, 6.0, "#ba705d", "#965646", "#6e3d32")
    # Accent cushions
    _iso_box(cr, ax, ay, 8.0, 32.0, 8.5, 4.5, 9.0, 6.5, "#f9e2af", "#dfc485", "#b3995e")
    _iso_box(cr, ax, ay, 8.0, 54.0, 8.5, 4.5, 8.5, 6.2, "#f5e6d3", "#d8c7b3", "#b09e8a")

    # Small round café table between memory-scribe & systems-architect (uv=86,82 -> screen 152,578)
    _iso_contact_shadow(cr, ax, ay, 76.0, 72.0, 20.0, 20.0, 0.20, 1.2)
    _iso_cylinder(cr, ax, ay, 86.0, 82.0, 0.0, 2.8, 1.4, 7.5, "#5c4033", "#4a3328", "#36241d", steps=10)
    _iso_cylinder(cr, ax, ay, 86.0, 82.0, 7.5, 10.5, 5.2, 2.2, "#d8b088", "#ba9068", "#8f6948", steps=16)
    _iso_cylinder(cr, ax, ay, 83.0, 80.5, 9.7, 1.9, 1.0, 2.4, "#6f4e37", "#faf4eb", "#d4ccc2", steps=10)
    _iso_cylinder(cr, ax, ay, 89.2, 83.5, 9.7, 2.0, 1.0, 2.2, "#6f4e37", "#f5c2e7", "#cc95be", steps=10)

    # Framing potted plants (small scale so they stay architectural and clear)
    _draw_plant(cr, ax, ay, 104.0, 15.0, 0.62, kind="monstera")
    _draw_plant(cr, ax, ay, 14.0, 100.0, 0.54, kind="snake")
    # Small plum pouf tucked in the open front-right pocket beside the café table
    _draw_mini_pouf(cr, ax, ay, 100.0, 74.0, "#9168bf", "#ad85db", "#6a4791", scale=0.44)


def _draw_lounge_bot_props(cr: Any, sp: dict[str, Any]) -> None:
    ax, ay = sp["ax"], sp["ay"]

    # Warm circular woven gathering rug under the 8 agents
    cu, cv, rx, ry = 58.0, 58.0, 52.0, 26.0
    _fill_poly(cr, _iso_ellipse_pts(ax, ay, cu + 1.0, cv + 1.0, rx + 2.0, ry + 1.0), (0.06, 0.04, 0.07), 0.18)
    outer = _iso_ellipse_pts(ax, ay, cu, cv, rx, ry)
    _fill_poly(cr, outer, hex_rgb("#543b49"), 0.88)
    _stroke_poly(cr, outer, hex_rgb("#fab387"), 0.65, 1.4)
    inner = _iso_ellipse_pts(ax, ay, cu, cv, rx - 8.0, ry - 4.0)
    _stroke_poly(cr, inner, hex_rgb("#f9e2af"), 0.35, 0.9)

    # 2 cosy low-poly poufs tucked symmetrically in the open wedge behind dev-ui / context-optimizer
    _draw_mini_pouf(cr, ax, ay, 18.0, 40.0, "#4f9d78", "#65b58f", "#387558", scale=0.42)
    _draw_mini_pouf(cr, ax, ay, 40.0, 18.0, "#4d78b8", "#6593d4", "#36588c", scale=0.42)

    # Central low round wooden coffee table at uv=(58, 58) -> screen (148, 768)
    _iso_contact_shadow(cr, ax, ay, 42.0, 42.0, 32.0, 32.0, 0.24, 1.6)
    _iso_cylinder(cr, ax, ay, 58.0, 58.0, 0.0, 4.2, 2.1, 7.5, "#5c4033", "#4a3328", "#36241d", steps=12)
    _iso_cylinder(cr, ax, ay, 58.0, 58.0, 7.5, 16.5, 8.2, 2.6, "#dab28a", "#bc926a", "#8f6948", steps=20)
    # French press carafe, 2 mugs & golden pastry plate
    _iso_cylinder(cr, ax, ay, 56.0, 55.0, 10.1, 2.8, 1.4, 5.6, "#d99262", "#4e3428", "#2d1f1b", steps=10)
    _iso_cylinder(cr, ax, ay, 63.0, 60.0, 10.1, 2.0, 1.0, 2.5, "#6f4e37", "#faf4eb", "#d4ccc2", steps=10)
    _iso_cylinder(cr, ax, ay, 52.0, 61.5, 10.1, 2.0, 1.0, 2.3, "#6f4e37", "#f9e2af", "#d6bd7a", steps=10)
    _iso_cylinder(cr, ax, ay, 61.0, 53.5, 10.1, 3.2, 1.6, 1.0, "#f5c2e7", "#e0c482", "#b89f63", steps=12)

    # Outer framing mini plants on the open left & right diamond tips (clear of all standing feet!)
    _draw_plant(cr, ax, ay, 10.0, 106.0, 0.42, kind="snake")
    _draw_plant(cr, ax, ay, 106.0, 10.0, 0.44, kind="monstera")


def draw_iso_lounge_static(cr: Any) -> None:
    """Draw the static architecture, bridge, furniture, and plants of the coffee break lounge."""
    # Upper deck slab, floor, cutaway walls & café bar props
    _draw_slab_and_shadow(cr, LOUNGE_DECK_TOP)
    _draw_floor(cr, LOUNGE_DECK_TOP)
    _draw_walls(cr, "lounge_top", LOUNGE_DECK_TOP)
    _draw_lounge_top_props(cr, LOUNGE_DECK_TOP)

    # Connecting wooden boardwalk bridge
    _draw_lounge_bridge(cr)

    # Lower open deck slab, terrace floor, rug, poufs, central table & plants
    _draw_slab_and_shadow(cr, LOUNGE_DECK_BOT)
    _draw_floor(cr, LOUNGE_DECK_BOT)
    _draw_lounge_bot_props(cr, LOUNGE_DECK_BOT)


def draw_iso_lounge_fx(cr: Any, t: float, active: bool) -> None:
    """Draw animated warm amber string lights, glow pools & espresso steam (pure OPERATOR_OVER)."""
    import cairo

    cr.save()
    cr.set_operator(cairo.OPERATOR_OVER)

    # 1. Subtle warm ambient glow on both terraces
    glow_alpha = 0.14 if active else 0.04
    for cx, cy, rx, ry in ((148.0, 550.0, 108.0, 58.0), (148.0, 768.0, 110.0, 56.0)):
        cr.save()
        cr.translate(cx, cy)
        cr.scale(1.0, ry / rx)
        rg = cairo.RadialGradient(0.0, 0.0, 10.0, 0.0, 0.0, rx)
        rg.add_color_stop_rgba(0.0, *hex_rgb("#fab387"), glow_alpha)
        rg.add_color_stop_rgba(0.65, *hex_rgb("#f9e2af"), glow_alpha * 0.45)
        rg.add_color_stop_rgba(1.0, *hex_rgb("#f9e2af"), 0.0)
        cr.set_source(rg)
        cr.arc(0.0, 0.0, rx, 0.0, math.tau)
        cr.fill()
        cr.restore()

    # 2. Delicate amber festoon string lights along the top deck cutaway walls & bridge span
    strands = [
        ((32.0, 506.0), (88.0, 482.0), (148.0, 450.0), 5),
        ((148.0, 450.0), (208.0, 482.0), (264.0, 506.0), 5),
        ((126.0, 594.0), (148.0, 616.0), (170.0, 594.0), 4),
    ]
    for bi, (p0, p1, p2, count) in enumerate(strands):
        cr.save()
        cr.set_line_width(0.95)
        set_rgba(cr, "#46372f", 0.72 if active else 0.42)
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
            twinkle = 0.76 + 0.24 * math.sin(t * 2.4 + bi * 1.9 + i * 1.3)
            if active:
                bg = cairo.RadialGradient(bx, by, 0.5, bx, by, 9.5)
                bg.add_color_stop_rgba(0.0, *hex_rgb("#fff1c2"), 0.48 * twinkle)
                bg.add_color_stop_rgba(0.5, *hex_rgb("#fab387"), 0.16 * twinkle)
                bg.add_color_stop_rgba(1.0, *hex_rgb("#fab387"), 0.0)
                cr.set_source(bg)
                cr.arc(bx, by, 9.5, 0.0, math.tau)
                cr.fill()
                cr.new_path()
                set_rgba(cr, "#fff2c6", 0.92 * twinkle)
                cr.arc(bx, by, 2.2, 0.0, math.tau)
                cr.fill()
            else:
                cr.new_path()
                set_rgba(cr, "#9c8266", 0.55)
                cr.arc(bx, by, 1.8, 0.0, math.tau)
                cr.fill()

    # 3. Warm rising steam wisps from espresso machine & center carafe
    steam_spots = [
        (221.0, 513.0, 0.95),  # copper espresso machine (right of scout-researcher)
        (146.0, 750.0, 0.85),  # bottom terrace French press
    ]
    if active:
        steam_spots.append((152.0, 567.0, 0.65))  # top terrace bistro table
    for idx_s, (sx, sy, amp) in enumerate(steam_spots):
        sway = math.sin(t * 2.2 + idx_s * 1.7) * 2.8 * amp
        lift = (t * 4.5 + idx_s * 1.8) % 4.5
        alpha = (0.42 if active else 0.20) * (1.0 - lift / 9.0)
        cr.save()
        cr.set_line_cap(cairo.LINE_CAP_ROUND)
        cr.set_line_width(1.1)
        set_rgba(cr, "#fff5e6", alpha)
        cr.move_to(sx, sy)
        cr.curve_to(
            sx + sway, sy - 4.0 - lift * 0.3,
            sx - sway, sy - 8.0 - lift * 0.5,
            sx + sway * 0.4, sy - 11.5 - lift * 0.7,
        )
        cr.stroke()
        cr.restore()

    cr.restore()


# ---------------------------------------------------------------------------
# Stylized low-poly isometric agent (chair + faceted character + desk + screen)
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
    """Draw faceted isometric character centered on anchor (cx, cy), optionally holding a coffee cup."""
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

    # Standing contact shadow & stylized legs when in lounge mode
    if holding_cup:
        cr.save()
        cr.translate(0.0, 2.5)
        cr.scale(1.0, 0.45)
        cr.new_path()
        cr.arc(0.0, 0.0, 15.0, 0.0, math.tau)
        set_rgb(cr, (0.04, 0.05, 0.09), 0.30)
        cr.fill()
        cr.restore()
        if hovered:
            cr.save()
            cr.translate(0.0, 2.5)
            cr.scale(1.0, 0.45)
            cr.new_path()
            cr.arc(0.0, 0.0, 17.5, 0.0, math.tau)
            set_rgba(cr, color, 0.78)
            cr.set_line_width(2.4)
            cr.stroke()
            cr.restore()
        # Legs & shoes
        _fill_poly(cr, [(-9.5, -13.0), (-2.0, -13.0), (-2.2, 1.0), (-9.2, 1.0)], hex_rgb("#2e3447"))
        _fill_poly(cr, [(2.0, -13.0), (9.5, -13.0), (9.2, 1.0), (2.2, 1.0)], hex_rgb("#252a3a"))
        _rounded_rect_path(cr, -10.8, 0.0, 9.2, 4.0, 2.0)
        _rounded_rect_path(cr, 1.6, 0.0, 9.2, 4.0, 2.0)
        set_rgba(cr, "#1b1e29", 0.96)
        cr.fill()

    ty = -33.0 + bob * 0.55
    # Torso 3-face faceted block (front-lit left, shaded right, bright shoulder collar)
    torso_l = [(-14.0, ty + 2.0), (0.0, ty + 5.0), (-1.0, ty + 22.0), (-13.0, ty + 20.0)]
    torso_r = [(0.0, ty + 5.0), (14.0, ty + 2.0), (13.0, ty + 20.0), (-1.0, ty + 22.0)]
    collar_top = [(-12.0, ty - 1.0), (12.0, ty - 1.0), (14.0, ty + 2.0), (0.0, ty + 5.0), (-14.0, ty + 2.0)]
    _fill_poly(cr, torso_l, hex_rgb(color))
    _fill_poly(cr, torso_r, shade_rgb(color, 0.78, cool=0.16))
    _fill_poly(cr, collar_top, shade_rgb(color, 1.12, cool=-0.06))
    # Shirt V-neck hint
    shirt = [(-4.5, ty + 1.0), (4.5, ty + 1.0), (0.0, ty + 9.0)]
    _fill_poly(cr, shirt, hex_rgb("#f5f0e8"), 0.92)
    if acc == "tie":
        tie = [(0.0, ty + 3.0), (-2.6, ty + 12.0), (0.0, ty + 16.5), (2.6, ty + 12.0)]
        _fill_poly(cr, tie, hex_rgb("#1e2030"), 0.92)

    # Neck
    cr.new_path()
    set_rgb(cr, shade_rgb(skin, 0.88))
    cr.rectangle(-3.2, ty - 5.5, 6.4, 7.0)
    cr.fill()

    # Head (warm round + subtle right side shadow facet)
    hy = ty - 15.0 + bob * 0.45
    cr.new_path()
    set_rgba(cr, skin, 1.0)
    cr.arc(0.0, hy, 12.6, 0, math.tau)
    cr.fill()
    # Gentle cheek-side shade arc
    cr.save()
    cr.new_path()
    cr.arc(0.0, hy, 12.6, -math.pi * 0.35, math.pi * 0.48)
    cr.close_path()
    set_rgb(cr, (0.28, 0.14, 0.10), 0.10)
    cr.fill()
    cr.restore()

    # Faceted stylized hair cap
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
    _stroke_poly(cr, hair_pts, (1.0, 0.96, 0.88), 0.14, 0.7)

    # Blush & tiny smile
    set_rgba(cr, "#e88496", 0.32 if holding_cup else 0.28)
    for ox in (-6.8, 6.8):
        cr.new_path()
        cr.arc(ox, hy + 4.2, 2.0, 0, math.tau)
        cr.fill()
    cr.new_path()
    cr.set_line_width(1.1)
    set_rgba(cr, "#5c3b31", 0.72)
    cr.arc(0.0, hy + 4.0, 3.0 if holding_cup else 2.8, 0.18 * math.pi, 0.82 * math.pi)
    cr.stroke()

    # Blinking eyes
    blink = math.sin(t * 0.85 + phase * 3.0) > 0.985
    set_rgba(cr, "#1b1d2b", 0.94)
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

    # Accessories
    if acc == "glasses":
        set_rgba(cr, "#1e2030", 0.88)
        cr.set_line_width(1.25)
        for ox in (-4.4, 4.4):
            cr.new_path()
            cr.arc(ox, hy + 1.2, 3.6, 0, math.tau)
            cr.stroke()
        cr.new_path()
        cr.move_to(-0.9, hy + 1.2)
        cr.line_to(0.9, hy + 1.2)
        cr.stroke()
    elif acc == "headphones":
        cr.set_line_width(2.6)
        set_rgba(cr, "#151824", 0.95)
        cr.new_path()
        cr.arc(0.0, hy - 0.8, 13.8, math.pi * 1.05, math.pi * 1.95)
        cr.stroke()
        _rounded_rect_path(cr, -16.0, hy - 4.0, 4.8, 9.2, 2.2)
        _rounded_rect_path(cr, 11.2, hy - 4.0, 4.8, 9.2, 2.2)
        set_rgba(cr, color, 0.96)
        cr.fill()
    elif acc == "cap":
        _rounded_rect_path(cr, -12.5, hy - 14.0, 25.0, 7.2, 3.6)
        set_rgba(cr, color, 0.96)
        cr.fill()
        visor = [(-2.0, hy - 8.2), (16.0, hy - 6.8), (11.0, hy - 4.2), (-3.0, hy - 6.2)]
        _fill_poly(cr, visor, shade_rgb(color, 0.78, cool=0.12))
    elif acc == "beanie":
        cr.new_path()
        cr.arc(0.0, hy - 5.8, 12.4, math.pi, math.tau)
        set_rgba(cr, color, 0.95)
        cr.fill()
        cr.new_path()
        cr.arc(0.0, hy - 18.8, 3.6, 0, math.tau)
        set_rgba(cr, "#faf2ec", 0.95)
        cr.fill()
    elif acc == "crown_pin":
        crown = [(-5.5, hy - 12.8), (-3.2, hy - 19.8), (0.0, hy - 15.2), (3.2, hy - 19.8), (5.5, hy - 12.8)]
        _fill_poly(cr, crown, hex_rgb("#f9e2af"))
        _stroke_poly(cr, crown, hex_rgb("#c79b42"), 0.85, 0.9)

    # Coffee cup held in right hand when on coffee break
    if holding_cup:
        sip = math.sin(t * 1.4 + phase) * 1.5
        cup_x = 12.5
        cup_y = ty + 10.5 + sip
        # Relaxed left hand
        cr.new_path()
        set_rgba(cr, skin, 0.95)
        cr.arc(-13.2, ty + 17.5, 3.2, 0.0, math.tau)
        cr.fill()
        # Steaming porcelain mug
        _rounded_rect_path(cr, cup_x - 3.6, cup_y - 3.2, 7.2, 7.8, 1.5)
        set_rgba(cr, "#faf3e8", 0.98)
        cr.fill()
        cr.save()
        cr.set_line_width(1.2)
        set_rgba(cr, "#faf3e8", 0.95)
        cr.new_path()
        cr.arc(cup_x + 3.6, cup_y + 0.5, 2.2, -math.pi * 0.5, math.pi * 0.5)
        cr.stroke()
        cr.restore()
        # Coffee surface rim
        cr.new_path()
        set_rgba(cr, "#6f4e37", 0.98)
        cr.arc(cup_x, cup_y - 2.6, 2.4, 0.0, math.tau)
        cr.fill()
        # Holding hand
        cr.new_path()
        set_rgba(cr, skin, 0.98)
        cr.arc(cup_x - 1.2, cup_y + 2.0, 3.0, 0.0, math.tau)
        cr.fill()
        # Subtle animated steam curl
        st_off = math.sin(t * 2.8 + phase) * 1.6
        cr.save()
        cr.set_line_width(1.2)
        cr.set_line_cap(1)  # ROUND
        set_rgba(cr, "#fff5e6", 0.55)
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
    """Draw the ergonomic swivel chair and low desk (empty/dark when occupied=False)."""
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
        # 1. Floor contact shadow under chair & desk cluster
        cr.save()
        cr.translate(dx, dy + 6.0)
        cr.scale(1.0, 0.48)
        cr.new_path()
        cr.arc(0, 0, 34.0, 0, math.tau)
        set_rgb(cr, (0.04, 0.05, 0.09), 0.28)
        cr.fill()
        cr.restore()

        # 2. Ergonomic swivel chair (5-star base + gas stem + seat + backrest)
        cr.save()
        cr.set_line_width(2.2)
        cr.set_line_cap(1)  # ROUND
        set_rgba(cr, "#2c3040", 0.95)
        for ang in (0.4, 1.6, 2.8, 4.1, 5.3):
            cr.move_to(dx, dy + 2.0)
            cr.line_to(dx + math.cos(ang) * 14.0, dy + 2.0 + math.sin(ang) * 6.5)
        cr.stroke()
        cr.restore()
        cr.new_path()
        set_rgba(cr, "#43485c", 0.95)
        cr.rectangle(dx - 2.0, dy - 12.0, 4.0, 14.0)
        cr.fill()

        # Chair backrest (colored accent shell behind agent)
        back_pts = [
            (dx - 16.0, dy - 42.0 + bob * 0.2),
            (dx + 16.0, dy - 42.0 + bob * 0.2),
            (dx + 14.0, dy - 14.0),
            (dx - 14.0, dy - 14.0),
        ]
        _fill_poly(cr, back_pts, shade_rgb(color, 0.56 if occupied else 0.44, cool=0.18))
        _stroke_poly(cr, back_pts, hex_rgb(color), 0.58 if hovered else (0.35 if occupied else 0.24), 1.1)

        # Chair seat cushion
        seat_pts = [(dx - 14.0, dy - 15.0), (dx + 14.0, dy - 15.0), (dx + 12.0, dy - 9.0), (dx - 12.0, dy - 9.0)]
        _fill_poly(cr, seat_pts, shade_rgb(color, 0.44 if occupied else 0.36, cool=0.22))

    if _part not in ("all", "desk"):
        return

    # 4. Low sleek front isometric desk (positioned LOW so torso, face & accessories pop clearly!)
    top_y = dy - 1.5
    desk_h = 4.6
    # Subtle steel legs (visible cleanly below top)
    cr.save()
    cr.set_line_width(2.2)
    set_rgba(cr, "#3c4356", 0.95)
    for lx in (dx - 34.0, dx + 34.0):
        cr.move_to(lx, top_y + desk_h)
        cr.line_to(lx, dy + 17.5)
    cr.stroke()
    cr.restore()

    # Angled isometric-styled warm birch desk surface with crisp front shadow
    d_shadow = [(dx - 41.0, top_y + 15.0 + desk_h), (dx + 43.0, top_y + 15.0 + desk_h), (dx + 40.0, top_y + 20.0 + desk_h), (dx - 38.0, top_y + 20.0 + desk_h)]
    _fill_poly(cr, d_shadow, (0.04, 0.05, 0.09), 0.22)
    d_top = [(dx - 38.0, top_y - 6.0), (dx + 38.0, top_y - 6.0), (dx + 42.0, top_y + 11.0), (dx - 42.0, top_y + 11.0)]
    d_front = [(dx - 42.0, top_y + 11.0), (dx + 42.0, top_y + 11.0), (dx + 42.0, top_y + 11.0 + desk_h), (dx - 42.0, top_y + 11.0 + desk_h)]
    _fill_poly(cr, d_front, hex_rgb("#5a4236"))
    _fill_poly(cr, d_top, hex_rgb("#e0d3c2"))
    _stroke_poly(cr, d_top, (0.18, 0.14, 0.12), 0.28, 0.85)
    _stroke_poly(cr, d_top, hex_rgb(room_accent), 0.48 if hovered else 0.22, 1.0)
    cr.save()
    cr.set_line_width(1.1)
    set_rgb(cr, (1.0, 0.98, 0.94), 0.46)
    cr.move_to(dx - 42.0, top_y + 11.0)
    cr.line_to(dx + 42.0, top_y + 11.0)
    cr.stroke()
    cr.restore()

    # Keyboard & mouse on desk
    kb = [(dx - 16.0, top_y + 2.0), (dx + 10.0, top_y + 2.0), (dx + 11.5, top_y + 7.5), (dx - 17.5, top_y + 7.5)]
    _fill_poly(cr, kb, hex_rgb("#2a2f42"))
    cr.new_path()
    set_rgba(cr, "#3b425c", 0.95)
    cr.arc(dx + 18.0, top_y + 5.0, 2.5, 0, math.tau)
    cr.fill()

    # Sleek off-center low monitor (never obscures face!) angled slightly toward agent
    scr_col = "#f38ba8" if (occupied and status == "reviewing") else (color if active else "#3d465e")
    mx0 = dx - 32.0
    my0 = top_y - 4.0
    # Stand
    cr.new_path()
    set_rgba(cr, "#485168", 0.95)
    cr.rectangle(mx0 + 9.0, my0 + 2.0, 4.0, 7.0)
    cr.fill()
    # Monitor casing (angled subtle parallelogram)
    mon_out = [(mx0, my0 - 11.0), (mx0 + 22.0, my0 - 14.0), (mx0 + 22.0, my0 + 3.0), (mx0, my0 + 6.0)]
    _fill_poly(cr, mon_out, hex_rgb("#1c2030"))
    _stroke_poly(cr, mon_out, hex_rgb(scr_col), 0.95 if active else 0.45, 1.3)
    # Screen glow when working/thinking/reviewing (with tiny code/UI lines!)
    if active:
        pulse = 0.52 + 0.32 * math.sin(t * 4.2 + phase)
        mon_in = [(mx0 + 2.2, my0 - 8.5), (mx0 + 19.6, my0 - 11.2), (mx0 + 19.6, my0 + 0.8), (mx0 + 2.2, my0 + 3.5)]
        _fill_poly(cr, mon_in, hex_rgb(scr_col), pulse)
        cr.save()
        cr.set_line_width(1.05)
        set_rgb(cr, (1.0, 1.0, 1.0), 0.72)
        for _li, (ll, ly_off) in enumerate(((12.0, -5.8), (14.5, -2.5), (9.5, 0.8))):
            cr.move_to(mx0 + 4.0, my0 + ly_off)
            cr.line_to(mx0 + 4.0 + ll, my0 + ly_off - 0.15 * ll)
        cr.stroke()
        cr.restore()
        # Soft ambient spill on desk top
        cr.new_path()
        set_rgba(cr, scr_col, 0.24)
        cr.arc(mx0 + 12.0, top_y + 2.0, 12.0, 0, math.tau)
        cr.fill()

    if not occupied:
        return

    # Second mini laptop/mug on right corner of desk (taken to the lounge during coffee break!)
    cr.new_path()
    set_rgba(cr, "#f5eee6", 0.96)
    cr.arc(dx + 31.0, top_y + 3.5, 4.2, 0, math.tau)
    cr.fill()
    cr.new_path()
    set_rgba(cr, "#6f4e37", 0.96)
    cr.arc(dx + 31.0, top_y + 3.0, 2.5, 0, math.tau)
    cr.fill()
    if status == "working":
        steam_off = math.sin(t * 3.0 + phase) * 1.4
        cr.save()
        cr.set_line_width(1.1)
        set_rgb(cr, (1.0, 0.98, 0.94), 0.42)
        cr.move_to(dx + 31.0, top_y - 1.5)
        cr.curve_to(dx + 31.0 + steam_off, top_y - 6.0, dx + 31.0 - steam_off, top_y - 9.0, dx + 31.0, top_y - 12.0)
        cr.stroke()
        cr.restore()

    # Animated typing arms/hands resting right on desk keyboard edge
    set_rgba(cr, skin, 0.98 if status == "working" else 0.92)
    if status == "working":
        hl = math.sin(t * 11.0 + phase) * 1.7
        hr = math.cos(t * 11.0 + phase) * 1.7
        for ox, dy_h in [(-9.5, hl), (5.5, hr)]:
            cr.new_path()
            cr.arc(dx + ox, top_y + 2.5 + dy_h, 3.3, 0, math.tau)
            cr.fill()
    else:
        for ox in (-11.0, 7.5):
            cr.new_path()
            cr.arc(dx + ox, top_y + 2.0, 3.0, 0, math.tau)
            cr.fill()


def draw_iso_agent_body(
    cr: Any,
    agent: dict[str, Any],
    status: str,
    t: float,
    phase: float,
    hovered: bool,
    room_accent: str,
) -> None:
    """Draw chair, faceted isometric character, hands, low desk, monitor & mug."""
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
    """Separating-axis theorem test for two convex 2D polygons."""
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

    # 1. Room bounds & non-overlap of screen-space floor diamonds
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

    # Check consoles don't overlap room slabs
    for rid, rect in CONSOLE_RECTS.items():
        rx1, ry1, rx2, ry2 = rect
        for other_id, ob in room_bboxes.items():
            if not (rx2 <= ob[0] or ob[2] <= rx1 or ry2 <= ob[1] or ob[3] <= ry1):
                issues.append(f"console {rid} overlaps room {other_id}")

    # Check ROOM_BADGES bounds, pairwise non-overlap & non-overlap with consoles / floor diamonds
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

    # 2. All 14 agents present, inside their room floor, cartouches & desks strictly disjoint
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

    # Cartouche <-> neighbor desk/monitor/mug overlap check
    for a_id, a_c in cartouches:
        for b_id, b_d in desks:
            if a_id == b_id:
                continue
            if _rects_overlap(a_c, b_d):
                issues.append(f"cartouche/desk overlap: {a_id} {a_c} vs desk {b_id} {b_d}")

    # 3. Validate all links have finite bezier curves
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

    # 4. Validate coffee break lounge decks, badge, dirty rect & 14 agent spots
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
