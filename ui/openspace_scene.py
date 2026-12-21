"""High-performance PyCairo isometric diorama OpenSpace renderer (cached HiDPI surfaces & sprites)."""

from __future__ import annotations

import math
import time
from collections import OrderedDict
from datetime import datetime, timezone
from typing import Any

import cairo
import gi

gi.require_version("Pango", "1.0")
gi.require_version("PangoCairo", "1.0")
from gi.repository import Pango, PangoCairo  # noqa: E402

from core.telemetry import format_tokens  # noqa: E402
from ui.openspace_iso import (  # noqa: E402
    CARTOUCHE_DY1,
    CARTOUCHE_DY2,
    CARTOUCHE_H,
    CARTOUCHE_W,
    CONSOLE_RECTS,
    HALO_RADIUS,
    LOUNGE_AGENT_POS,
    LOUNGE_AGENT_SCALE,
    LOUNGE_BADGE_RECT,
    LOUNGE_DIRTY_RECT,
    ROOM_BADGES,
    ROOM_DRAW_ORDER,
    ROOMS_ISO,
    VERDICT_LEGEND_RECT,
    agent_anchor,
    agent_dirty_box,
    draw_console_arms,
    draw_iso_agent_body,
    draw_iso_backdrop,
    draw_iso_character,
    draw_iso_desk_chair,
    draw_iso_lounge_fx,
    draw_iso_lounge_static,
    draw_iso_room,
    eval_bezier,
    hex_rgb,
    link_bezier,
    lounge_dirty_box,
    point_in_room_iso,
    poly,
    room_floor_poly,
    server_led_anchors,
    set_rgba,
    small_animated_boxes_iso,
)


def rounded_rect(cr: cairo.Context, x: float, y: float, w: float, h: float, r: float) -> None:
    r = max(0.0, min(r, w / 2.0, h / 2.0))
    cr.new_sub_path()
    cr.arc(x + w - r, y + r, r, -math.pi / 2, 0)
    cr.arc(x + w - r, y + h - r, r, 0, math.pi / 2)
    cr.arc(x + r, y + h - r, r, math.pi / 2, math.pi)
    cr.arc(x + r, y + r, r, math.pi, 3 * math.pi / 2)
    cr.close_path()


def _rects_intersect(
    a: tuple[float, float, float, float], b: tuple[float, float, float, float]
) -> bool:
    return not (a[2] < b[0] or b[2] < a[0] or a[3] < b[1] or b[3] < a[1])


def _safe_int(val: Any, default: int = 0) -> int:
    if isinstance(val, bool) or val is None:
        return default
    try:
        return int(val)
    except (TypeError, ValueError):
        return default


def _parse_ts(val: Any) -> float | None:
    if isinstance(val, bool) or val is None:
        return None
    if isinstance(val, (int, float)):
        ts = float(val)
        return ts if math.isfinite(ts) else None
    if isinstance(val, str):
        s = val.strip()
        if not s:
            return None
        try:
            ts = float(s)
            return ts if math.isfinite(ts) else None
        except ValueError:
            pass
        try:
            dt = datetime.fromisoformat(s[:-1] + "+00:00" if s.endswith("Z") else s)
            if dt.tzinfo is None:
                dt = dt.replace(tzinfo=timezone.utc)
            ts = dt.timestamp()
            return ts if math.isfinite(ts) else None
        except ValueError:
            return None
    return None


class _TextSpriteCache:
    """LRU cache of pre-rendered Pango text ImageSurfaces (avoids Pango layout per frame)."""

    def __init__(self, max_entries: int = 320) -> None:
        self._max = max_entries
        self._items: OrderedDict[tuple, tuple[cairo.ImageSurface, int, int]] = OrderedDict()
        self._font_cache: dict[tuple[str, float, bool, bool], Pango.FontDescription] = {}

    def clear(self) -> None:
        self._items.clear()

    def _font_desc(self, family: str, size: float, bold: bool, italic: bool) -> Pango.FontDescription:
        key = (family, size, bold, italic)
        desc = self._font_cache.get(key)
        if desc is None:
            desc = Pango.FontDescription()
            desc.set_family(family)
            desc.set_absolute_size(size * Pango.SCALE)
            if bold:
                desc.set_weight(Pango.Weight.BOLD)
            if italic:
                desc.set_style(Pango.Style.ITALIC)
            self._font_cache[key] = desc
        return desc

    def get(
        self,
        text: str,
        size: float,
        color: str,
        bold: bool,
        italic: bool,
        font_family: str,
        max_width: float | None,
        pixel_scale: float,
    ) -> tuple[cairo.ImageSurface, int, int]:
        scale_q = round(pixel_scale, 3)
        mw_q = None if max_width is None else int(round(max_width))
        key = (text, round(size, 2), color, bold, italic, font_family, mw_q, scale_q)
        hit = self._items.get(key)
        if hit is not None:
            self._items.move_to_end(key)
            return hit

        probe = cairo.ImageSurface(cairo.FORMAT_ARGB32, 1, 1)
        pcr = cairo.Context(probe)
        layout = PangoCairo.create_layout(pcr)
        layout.set_font_description(self._font_desc(font_family, size, bold, italic))
        if mw_q is not None:
            layout.set_width(int(mw_q * Pango.SCALE))
            layout.set_ellipsize(Pango.EllipsizeMode.END)
        layout.set_text(text, -1)
        _ink, logical = layout.get_pixel_extents()
        lw = max(1, logical.width + 2)
        lh = max(1, logical.height + 2)

        pw = max(1, int(math.ceil(lw * scale_q)))
        ph = max(1, int(math.ceil(lh * scale_q)))
        surf = cairo.ImageSurface(cairo.FORMAT_ARGB32, pw, ph)
        surf.set_device_scale(scale_q, scale_q)
        scr = cairo.Context(surf)
        set_rgba(scr, color, 1.0)
        scr.move_to(1, 1)
        PangoCairo.show_layout(scr, layout)

        entry = (surf, lw, lh)
        self._items[key] = entry
        if len(self._items) > self._max:
            self._items.popitem(last=False)
        return entry


class DemoSimulator:
    """Cycles realistic animated traffic when demo_mode is enabled."""

    SCRIPT = [
        ("ceo", "prompt-refiner", "dispatch", "Brief brut reçu"),
        ("prompt-refiner", "scope-guardian", "review", "Simplifier ?"),
        ("scope-guardian", "ceo", "review", "Périmètre OK"),
        ("ceo", "scout-researcher", "dispatch", "Explorer dépôt"),
        ("ceo", "systems-architect", "dispatch", "Plan modulaire"),
        ("scout-researcher", "systems-architect", "dispatch", "Faits vérifiés"),
        ("ceo", "dev-builder", "dispatch", "Lot Backend"),
        ("ceo", "dev-ui", "dispatch", "Lot Interface"),
        ("ceo", "dev-ops", "dispatch", "Intégration"),
        ("dev-builder", "devil-advocate", "review", "Contre-revue"),
        ("dev-ui", "devil-advocate", "review", "Contrôle UX"),
        ("devil-advocate", "dev-builder", "review", "À corriger : edge"),
        ("dev-builder", "qa-verifier", "review", "Re-test"),
        ("dev-ops", "qa-verifier", "review", "Check reload"),
        ("qa-verifier", "ceo", "dispatch", "QA : PASS"),
        ("ceo", "context-optimizer", "context", "Audit tokens"),
        ("context-optimizer", "memory-scribe", "context", "Fiche handoff"),
        ("ceo", "usage-auditor", "context", "Relevé usage"),
        ("usage-auditor", "model-router", "context", "Routage modèles"),
        ("model-router", "ceo", "dispatch", "Optimisations"),
    ]

    def build_overlay(self, t: float) -> tuple[dict[str, dict[str, Any]], list[dict[str, Any]], list[dict[str, Any]]]:
        step_dur = 2.1
        idx = int(t / step_dur) % len(self.SCRIPT)
        agents: dict[str, dict[str, Any]] = {}
        packets: list[dict[str, Any]] = []
        recent_events: list[dict[str, Any]] = []

        for offset in range(4):
            si = (idx - offset) % len(self.SCRIPT)
            src, dst, kind, label = self.SCRIPT[si]
            local_t = (t % step_dur) + offset * step_dur
            prog = local_t / (step_dur * 1.65)
            if 0.0 <= prog <= 1.0:
                packets.append({"from": src, "to": dst, "kind": kind, "label": label, "progress": prog})
            if offset == 0:
                agents[src] = {"status": "working", "task": f"→ {label}"}
                agents[dst] = {"status": "reviewing" if kind == "review" else "working", "task": label}
            elif offset == 1:
                agents.setdefault(dst, {"status": "thinking", "task": label})
            elif offset == 2:
                agents.setdefault(dst, {"status": "done", "task": "Validé"})
            recent_events.append({"kind": kind, "from": src, "to": dst, "label": label, "demo": True})

        agents.setdefault("ceo", {"status": "working", "task": "Orchestration live"})
        agents.setdefault("context-optimizer", {"status": "working", "task": "Surveillance contexte"})
        agents.setdefault("usage-auditor", {"status": "working", "task": "Suivi usage 7j"})
        return agents, packets, recent_events


class OpenSpaceScene:
    """Draws the 1920x1200 stylized low-poly isometric AGY OpenSpace HQ."""

    def __init__(self, roster: dict[str, Any]) -> None:
        self.roster = roster
        self.width = int(roster["canvas"]["width"])
        self.height = int(roster["canvas"]["height"])
        self.pal = roster["palette"]
        self.rooms = roster["rooms"]
        self.rooms_by_id = {r["id"]: r for r in self.rooms}
        self.agents = roster["agents"]
        self.agents_by_id = {a["id"]: a for a in self.agents}
        self.links = roster.get("links", [])
        self._demo = DemoSimulator()

        # Precompute painter's order for agents (ascending y so front agents sit cleanly on top)
        self._agents_draw_order = sorted(self.agents, key=lambda a: agent_anchor(a["id"])[1])
        self._agents_hit_order = list(reversed(self._agents_draw_order))
        self._lounge_draw_order = sorted(
            (a for a in self.agents if a["id"] in LOUNGE_AGENT_POS),
            key=lambda a: LOUNGE_AGENT_POS[a["id"]][1],
        )
        self._coffee_break: bool = False
        self._server_leds = server_led_anchors()
        self._small_boxes = small_animated_boxes_iso()

        # Caches
        self._static_surface: cairo.ImageSurface | None = None
        self._static_scale: float = 0.0
        self._text_cache = _TextSpriteCache(max_entries=360)
        self._halo_cache: dict[tuple[str, float], cairo.ImageSurface] = {}
        self._ctx_wall_cache: tuple[tuple, cairo.ImageSurface] | None = None
        self._usage_wall_cache: tuple[tuple, cairo.ImageSurface] | None = None
        self._ticker_cache: tuple[tuple, cairo.ImageSurface] | None = None
        self._header_cache: tuple[tuple, cairo.ImageSurface] | None = None

        self._agent_hitboxes: list[dict[str, Any]] = []
        self._lounge_agent_hitboxes: list[dict[str, Any]] = []
        self._console_hitboxes: list[dict[str, Any]] = []
        self._build_hitboxes()

    @staticmethod
    def is_coffee_break(snapshot: dict[str, Any], now: float | None = None) -> bool:
        """Return True when all real agents are idle and no demo/conversation/packet is active."""
        if not snapshot:
            return True
        if bool(snapshot.get("demo_mode", False)):
            return False
        if _safe_int(snapshot.get("active_conversation_count", 0)) > 0:
            return False
        now_ts = time.time() if now is None else float(now)
        for pkt in snapshot.get("packets", []) or []:
            if not isinstance(pkt, dict):
                continue
            ts = _parse_ts(pkt.get("ts"))
            if ts is None:
                continue
            if 0.0 <= (now_ts - ts) < 3.2:
                return False
        agents = snapshot.get("agents")
        heavy_count = _safe_int(snapshot.get("heavy_count", 0))
        if isinstance(agents, dict) and agents:
            for aid, rec in agents.items():
                if not isinstance(rec, dict):
                    continue
                status = str(rec.get("status") or "idle")
                if status not in ("working", "thinking", "reviewing"):
                    continue
                # core/telemetry.py synthetically marks context-optimizer as reviewing when heavy_convs > 0
                if aid == "context-optimizer" and status == "reviewing" and heavy_count > 0:
                    upd = _parse_ts(rec.get("updated_at"))
                    if upd is None or not (0.0 <= (now_ts - upd) <= 180.0):
                        continue
                return False
            return True
        return _safe_int(snapshot.get("active_agent_count", 0)) <= 0

    def _build_hitboxes(self) -> None:
        self._agent_hitboxes = []
        for a in self._agents_hit_order:
            aid = a["id"]
            dx, dy = agent_anchor(aid)
            # Covers character, beanie/bubble (dy-74), chair, desk & horizontal cartouche
            self._agent_hitboxes.append({
                "type": "agent",
                "id": aid,
                "rect": [dx - CARTOUCHE_W / 2.0, dy - 74.0, CARTOUCHE_W, 74.0 + CARTOUCHE_DY2],
            })
        self._lounge_agent_hitboxes = []
        for a in reversed(self._lounge_draw_order):
            aid = a["id"]
            lx, ly = LOUNGE_AGENT_POS[aid]
            self._lounge_agent_hitboxes.append({
                "type": "agent",
                "id": aid,
                "rect": [lx - 14.0, ly - 44.0, 28.0, 44.0],
            })
        self._console_hitboxes = []
        for _rid, (x1, y1, x2, y2) in CONSOLE_RECTS.items():
            self._console_hitboxes.append({
                "type": "context_wall",
                "id": "context",
                "rect": [x1, y1, x2 - x1, y2 - y1],
            })
        self._header_hb = {"type": "header", "id": "conversations", "rect": [42, 46, 420, 26]}
        self._ticker_hb = {"type": "ticker", "id": "events", "rect": [42, 1164, 1836, 30]}

    def hit_test(self, x: float, y: float) -> dict[str, Any] | None:
        if self._coffee_break:
            for hb in self._lounge_agent_hitboxes:
                rx, ry, rw, rh = hb["rect"]
                if rx <= x <= rx + rw and ry <= y <= ry + rh:
                    return hb
        for hb in self._agent_hitboxes:
            rx, ry, rw, rh = hb["rect"]
            if rx <= x <= rx + rw and ry <= y <= ry + rh:
                return hb
        for hb in self._console_hitboxes:
            rx, ry, rw, rh = hb["rect"]
            if rx <= x <= rx + rw and ry <= y <= ry + rh:
                return hb
        rx, ry, rw, rh = self._header_hb["rect"]
        if rx <= x <= rx + rw and ry <= y <= ry + rh:
            return self._header_hb
        rx, ry, rw, rh = self._ticker_hb["rect"]
        if rx <= x <= rx + rw and ry <= y <= ry + rh:
            return self._ticker_hb
        for rid in reversed(ROOM_DRAW_ORDER):
            if point_in_room_iso(rid, x, y):
                return {"type": "room", "id": rid, "rect": self._room_screen_bbox(rid)}
        return None

    def _room_screen_bbox(self, rid: str) -> list[float]:
        pts = room_floor_poly(rid)
        xs = [p[0] for p in pts]
        ys = [p[1] for p in pts]
        return [min(xs) - 6.0, min(ys) - 6.0, max(xs) - min(xs) + 12.0, max(ys) - min(ys) + 12.0]

    def _tooltip_rect(self, agent_id: str) -> tuple[float, float, float, float]:
        tw, th = 294.0, 108.0
        if self._coffee_break and agent_id in LOUNGE_AGENT_POS:
            lx, ly = LOUNGE_AGENT_POS[agent_id]
            tx = max(24.0, min(self.width - tw - 24.0, lx - tw / 2.0))
            if ly > 640.0:
                ty = max(78.0, ly - 158.0)
            else:
                ty = min(self.height - th - 52.0, ly + 18.0)
            return (tx, ty, tw, th)
        dx, dy = agent_anchor(agent_id)
        tx = max(24.0, min(self.width - tw - 24.0, dx - tw / 2.0))
        if dy > 290.0:
            ty = max(78.0, dy - 184.0)
        else:
            ty = min(self.height - th - 52.0, dy + 64.0)
        return (tx, ty, tw, th)

    def agent_dirty_rect(self, agent_id: str, active: bool = False) -> tuple[int, int, int, int]:
        return agent_dirty_box(agent_id, active=active)

    def lounge_dirty_rect(self) -> tuple[int, int, int, int]:
        return lounge_dirty_box()

    def small_animated_boxes(self) -> list[tuple[int, int, int, int]]:
        return list(self._small_boxes)

    def hover_dirty_rect(self, hit: dict[str, Any] | None) -> tuple[int, int, int, int] | None:
        if not hit:
            return None
        htype = hit.get("type")
        if htype == "agent":
            aid = hit["id"]
            if aid not in self.agents_by_id:
                return None
            ax, ay, aw, ah = self.agent_dirty_rect(aid, active=not self._coffee_break)
            tx, ty, tw, th = self._tooltip_rect(aid)
            x1 = min(ax, tx)
            y1 = min(ay, ty)
            x2 = max(ax + aw, tx + tw)
            y2 = max(ay + ah, ty + th)
            if self._coffee_break:
                lx, ly, lw, lh = self.lounge_dirty_rect()
                x1 = min(x1, lx)
                y1 = min(y1, ly)
                x2 = max(x2, lx + lw)
                y2 = max(y2, ly + lh)
            ix1 = int(math.floor(x1 - 4))
            iy1 = int(math.floor(y1 - 4))
            ix2 = int(math.ceil(x2 + 4))
            iy2 = int(math.ceil(y2 + 4))
            return (ix1, iy1, ix2 - ix1, iy2 - iy1)
        if htype in ("room", "context_wall", "header", "ticker"):
            rx, ry, rw, rh = hit["rect"]
            return (int(math.floor(rx - 4)), int(math.floor(ry - 4)), int(math.ceil(rw + 8)), int(math.ceil(rh + 8)))
        return None

    def _draw_text(
        self,
        cr: cairo.Context,
        text: str,
        x: float,
        y: float,
        size: float = 12.0,
        color: str = "#cdd6f4",
        alpha: float = 1.0,
        bold: bool = False,
        italic: bool = False,
        align: str = "left",
        font_family: str = "JetBrainsMono Nerd Font",
        max_width: float | None = None,
        pixel_scale: float = 1.0,
    ) -> tuple[float, float]:
        surf, lw, lh = self._text_cache.get(text, size, color, bold, italic, font_family, max_width, pixel_scale)
        ox = x
        if align == "center":
            ox = x - (lw - 2) / 2.0
        elif align == "right":
            ox = x - (lw - 2)
        cr.set_source_surface(surf, ox - 1, y - 1)
        if alpha >= 0.99:
            cr.paint()
        else:
            cr.paint_with_alpha(alpha)
        return lw - 2, lh - 2

    def _get_halo(self, color: str, pixel_scale: float) -> cairo.ImageSurface:
        scale_q = round(pixel_scale, 3)
        key = (color, scale_q)
        surf = self._halo_cache.get(key)
        if surf is not None:
            return surf
        radius = HALO_RADIUS
        dim = int(math.ceil(radius * 2 * scale_q))
        surf = cairo.ImageSurface(cairo.FORMAT_ARGB32, dim, dim)
        surf.set_device_scale(scale_q, scale_q)
        hcr = cairo.Context(surf)
        rad = cairo.RadialGradient(radius, radius, 8, radius, radius, radius)
        rad.add_color_stop_rgba(0.0, *hex_rgb(color), 1.0)
        rad.add_color_stop_rgba(1.0, *hex_rgb(color), 0.0)
        hcr.set_source(rad)
        hcr.rectangle(0, 0, radius * 2, radius * 2)
        hcr.fill()
        self._halo_cache[key] = surf
        return surf

    def _ensure_static_surface(self, pixel_scale: float) -> cairo.ImageSurface:
        scale_q = round(max(0.5, min(3.0, pixel_scale)), 3)
        if self._static_surface is not None and self._static_scale == scale_q:
            return self._static_surface
        # Use ceil() so fractional HiDPI scales (e.g. 2560/1920 = 1.333) never leave a semi-transparent edge row/col
        pw = max(1, int(math.ceil(self.width * scale_q)))
        ph = max(1, int(math.ceil(self.height * scale_q)))
        surf = cairo.ImageSurface(cairo.FORMAT_ARGB32, pw, ph)
        surf.set_device_scale(scale_q, scale_q)
        cr = cairo.Context(surf)
        self._static_scale = scale_q
        self._halo_cache.clear()
        self._ctx_wall_cache = None
        self._usage_wall_cache = None
        self._ticker_cache = None
        self._header_cache = None
        self._render_static(cr, scale_q)
        self._static_surface = surf
        return surf

    def _render_static(self, cr: cairo.Context, scale_q: float) -> None:
        # 1. Deep night studio backdrop
        draw_iso_backdrop(cr, self.width, self.height)

        # 2. Architectural inter-room data cables behind/between dioramas
        self._draw_static_links(cr)

        # 3. 7 floating low-poly architectural dioramas + two-deck coffee lounge
        for rid in ROOM_DRAW_ORDER:
            draw_iso_room(cr, rid)
        draw_iso_lounge_static(cr)

        # 4. Sleek horizontal connector arms linking consoles to dioramas
        draw_console_arms(cr)

        # 5. Crisp horizontal room badges in empty upper triangles
        self._draw_room_badges(cr, scale_q)

        # 6. Verdict legend card in review_arena empty upper-right triangle
        self._draw_verdict_legend(cr, scale_q)

    def _draw_static_links(self, cr: cairo.Context) -> None:
        cr.save()
        cr.set_line_cap(cairo.LINE_CAP_ROUND)
        for idx, link in enumerate(self.links):
            curve = link_bezier(link["from"], link["to"], idx)
            if curve is None:
                continue
            (x0, y0), (x1, y1), (x2, y2), (x3, y3) = curve
            color = {"review": self.pal["red"], "context": self.pal["teal"]}.get(link["kind"], self.pal["blue"])
            # Subtle soft under-glow + dashed crisp conduit line
            cr.set_dash([])
            cr.set_line_width(4.2)
            set_rgba(cr, color, 0.06)
            cr.move_to(x0, y0)
            cr.curve_to(x1, y1, x2, y2, x3, y3)
            cr.stroke()

            cr.set_dash([5, 6])
            cr.set_line_width(1.5)
            set_rgba(cr, color, 0.30)
            cr.move_to(x0, y0)
            cr.curve_to(x1, y1, x2, y2, x3, y3)
            cr.stroke()

            # Tiny endpoint anchor pins
            cr.set_dash([])
            for px, py in ((x0, y0), (x3, y3)):
                cr.new_path()
                set_rgba(cr, color, 0.55)
                cr.arc(px, py, 2.3, 0, math.tau)
                cr.fill()
        cr.restore()

    def _draw_room_badges(self, cr: cairo.Context, s: float) -> None:
        for rid, (x1, y1, x2, y2) in ROOM_BADGES.items():
            sp = ROOMS_ISO[rid]
            room = self.rooms_by_id.get(rid, {})
            accent = sp["accent"]
            icon = str(room.get("icon") or "")
            label = sp["short_label"]
            bw, bh = x2 - x1, y2 - y1
            wide = rid in ("context_ops", "usage_obs")

            rounded_rect(cr, x1, y1, bw, bh, 9 if wide else 10)
            set_rgba(cr, "#141824", 0.88)
            cr.fill_preserve()
            set_rgba(cr, accent, 0.42 if sp.get("hero") else 0.30)
            cr.set_line_width(1.2 if sp.get("hero") else 1.0)
            cr.stroke()

            # Small accent indicator dot/bar on left
            rounded_rect(cr, x1 + 7, y1 + 7, 3.0, bh - 14, 1.5)
            set_rgba(cr, accent, 0.90)
            cr.fill()

            if wide:
                subtitle = str(room.get("subtitle") or "")
                self._draw_text(
                    cr, f"{icon}  {room.get('name', label)}",
                    x1 + 18, y1 + 7.5, size=10.2, color=accent, bold=True, max_width=248, pixel_scale=s,
                )
                if subtitle:
                    self._draw_text(
                        cr, subtitle, x2 - 12, y1 + 9.0, size=8.4, color="#a6adc8", align="right", max_width=190, pixel_scale=s,
                    )
            else:
                self._draw_text(
                    cr, f"{icon} {label}", x1 + 16, y1 + (bh - 13) * 0.5 - 0.5,
                    size=10.0, color=accent, bold=True, max_width=bw - 22, pixel_scale=s,
                )

    def _draw_verdict_legend(self, cr: cairo.Context, s: float) -> None:
        x1, y1, x2, y2 = VERDICT_LEGEND_RECT
        w, h = x2 - x1, y2 - y1
        rounded_rect(cr, x1, y1, w, h, 9)
        set_rgba(cr, "#1a1724", 0.92)
        cr.fill_preserve()
        set_rgba(cr, "#f38ba8", 0.38)
        cr.set_line_width(1.1)
        cr.stroke()
        self._draw_text(cr, "VERDICTS REVUE", x1 + 10, y1 + 5.5, size=7.6, color="#a6adc8", bold=True, pixel_scale=s)
        self._draw_text(cr, "● APPROUVÉ", x1 + 10, y1 + 20.5, size=8.2, color="#a6e3a1", bold=True, pixel_scale=s)
        self._draw_text(cr, "● BLOQUÉ", x1 + 98, y1 + 20.5, size=8.2, color="#f38ba8", bold=True, pixel_scale=s)
        self._draw_text(cr, "● À CORRIGER", x1 + 10, y1 + 36.5, size=8.2, color="#f9e2af", bold=True, pixel_scale=s)
        self._draw_text(cr, "2× max", x1 + 98, y1 + 36.5, size=8.0, color="#9399b2", pixel_scale=s)

    def _draw_lounge_badge(self, cr: cairo.Context, active: bool, s: float) -> None:
        x1, y1, x2, y2 = LOUNGE_BADGE_RECT
        bw, bh = x2 - x1, y2 - y1
        rounded_rect(cr, x1, y1, bw, bh, 10)
        if active:
            set_rgba(cr, "#1f1816", 0.94)
            cr.fill_preserve()
            set_rgba(cr, "#fab387", 0.70)
            cr.set_line_width(1.25)
            cr.stroke()
            rounded_rect(cr, x1 + 7, y1 + 7, 3.0, bh - 14, 1.5)
            set_rgba(cr, "#f9e2af", 0.96)
            cr.fill()
            self._draw_text(
                cr, "☕ Pause café", x1 + bw * 0.5 + 3.0, y1 + (bh - 13) * 0.5 - 0.5,
                size=10.2, color="#f9e2af", bold=True, align="center", max_width=bw - 24, pixel_scale=s,
            )
        else:
            set_rgba(cr, "#141824", 0.78)
            cr.fill_preserve()
            set_rgba(cr, "#fab387", 0.28)
            cr.set_line_width(1.0)
            cr.stroke()
            rounded_rect(cr, x1 + 7, y1 + 7, 3.0, bh - 14, 1.5)
            set_rgba(cr, "#fab387", 0.52)
            cr.fill()
            self._draw_text(
                cr, "Coin café", x1 + bw * 0.5 + 2.0, y1 + (bh - 13) * 0.5 - 0.5,
                size=9.6, color="#a6adc8", bold=True, align="center", max_width=bw - 24, pixel_scale=s,
            )

    def render(
        self,
        cr: cairo.Context,
        snapshot: dict[str, Any],
        t: float,
        hovered: dict[str, Any] | None = None,
        pixel_scale: float = 1.0,
    ) -> None:
        scale_q = round(max(0.5, min(3.0, pixel_scale)), 3)
        # 1. Blit cached static diorama surface with OPERATOR_OVER (preserves 16:9 letterbox fill)
        cr.save()
        cr.set_operator(cairo.OPERATOR_OVER)
        static_surf = self._ensure_static_surface(scale_q)
        cr.set_source_surface(static_surf, 0, 0)
        exact_1to1 = abs(pixel_scale - scale_q) < 1e-4 and abs(static_surf.get_width() - self.width * pixel_scale) < 0.01 and abs(static_surf.get_height() - self.height * pixel_scale) < 0.01
        cr.get_source().set_filter(cairo.FILTER_NEAREST if exact_1to1 else cairo.FILTER_BILINEAR)
        cr.paint()
        cr.restore()

        demo_mode = bool(snapshot.get("demo_mode", False))
        agent_states: dict[str, dict[str, Any]] = dict(snapshot.get("agents", {}))
        packets: list[dict[str, Any]] = []
        recent_events: list[dict[str, Any]] = list(snapshot.get("events", []))[:3]

        clip = cr.clip_extents()
        cx1, cy1, cx2, cy2 = clip
        # Fast path when GTK clips to the header strip peeking beneath Waybar (no dynamic element lies in y=74..84)
        if cy2 <= 84.0 and cy1 >= 40.0 and not hovered:
            self._draw_header_strip(cr, snapshot, demo_mode, t, scale_q)
            return

        now = time.time()
        coffee_break = self.is_coffee_break(snapshot, now=now)
        self._coffee_break = coffee_break

        if demo_mode:
            d_agents, d_packets, d_events = self._demo.build_overlay(t)
            for aid, st in d_agents.items():
                real_st = agent_states.get(aid, {})
                if real_st.get("status") in ("working", "reviewing", "thinking"):
                    continue
                agent_states[aid] = st
            packets.extend(d_packets)
            recent_events = d_events[:3]
        elif not coffee_break:
            for pkt in snapshot.get("packets", []) or []:
                if not isinstance(pkt, dict):
                    continue
                try:
                    ts = float(pkt.get("ts", now))
                except (TypeError, ValueError):
                    continue
                if not math.isfinite(ts):
                    continue
                prog = (now - ts) / 3.2
                if 0.0 <= prog < 1.0:
                    packets.append({**pkt, "progress": prog})

        # Hover highlight (true isometric floor diamond for rooms, rounded rect for consoles!)
        if hovered:
            if hovered["type"] == "room" and hovered["id"] in ROOMS_ISO:
                fpts = room_floor_poly(hovered["id"])
                acc = ROOMS_ISO[hovered["id"]]["accent"]
                poly(cr, fpts)
                set_rgba(cr, acc, 0.10)
                cr.fill()
                poly(cr, fpts)
                set_rgba(cr, acc, 0.65)
                cr.set_line_width(2.2)
                cr.stroke()
            elif hovered["type"] == "context_wall":
                rx, ry, rw, rh = hovered["rect"]
                rounded_rect(cr, rx, ry, rw, rh, 12)
                set_rgba(cr, "#89b4fa", 0.10)
                cr.fill_preserve()
                set_rgba(cr, "#89b4fa", 0.58)
                cr.set_line_width(1.6)
                cr.stroke()

        # Animated server rack LEDs on dev_core rack front face (culled by clip)
        if self._server_leds:
            lminx = min(min(a[0], a[2]) for a in self._server_leds) - 6
            lmaxx = max(max(a[0], a[2]) for a in self._server_leds) + 6
            lminy = min(min(a[1], a[3]) for a in self._server_leds) - 6
            lmaxy = max(max(a[1], a[3]) for a in self._server_leds) + 6
            if _rects_intersect(clip, (lminx, lminy, lmaxx, lmaxy)):
                for i, (x1, y1, x2, y2, ca, cb) in enumerate(self._server_leds):
                    ba = 0.35 + 0.65 * (0.5 + 0.5 * math.sin(t * 4.5 + i * 1.4))
                    bb = 0.25 + 0.75 * (0.5 + 0.5 * math.cos(t * 3.1 + i * 2.0))
                    cr.new_path()
                    set_rgba(cr, ca, ba)
                    cr.arc(x1, y1, 2.0, 0, math.tau)
                    cr.fill()
                    cr.new_path()
                    set_rgba(cr, cb, bb)
                    cr.arc(x2, y2, 1.8, 0, math.tau)
                    cr.fill()

        # Live consoles (culled by clip)
        if _rects_intersect(clip, CONSOLE_RECTS["context_ops"]):
            self._draw_context_wall(cr, snapshot, t, scale_q)
        if _rects_intersect(clip, CONSOLE_RECTS["usage_obs"]):
            self._draw_usage_wall(cr, snapshot, t, scale_q)

        # Agents in 3 clean passes (halos -> bodies/desks -> crisp bubbles & cartouches), culled by clip
        vis_agents: list[tuple[dict[str, Any], dict[str, Any], str, bool, bool]] = []
        for agent in self._agents_draw_order:
            aid = agent["id"]
            st = agent_states.get(aid, {"status": "idle", "task": ""})
            status = "idle" if coffee_break else str(st.get("status") or "idle")
            active = (not coffee_break) and status in ("working", "thinking", "reviewing")
            is_hov = bool(hovered and hovered["type"] == "agent" and hovered["id"] == aid)
            bx, by, bw, bh = self.agent_dirty_rect(aid, active=(active or (is_hov and not coffee_break)))
            if not _rects_intersect(clip, (bx, by, bx + bw, by + bh)):
                continue
            vis_agents.append((agent, st, status, active, is_hov))

        # Pass 0: soft radial halos underneath all furniture & text
        for agent, _st, status, active, is_hov in vis_agents:
            if not (active or (is_hov and not coffee_break)):
                continue
            aid = agent["id"]
            dx, dy = agent_anchor(aid)
            color = agent["color"]
            phase = (sum(ord(c) for c in aid) % 100) / 10.0
            halo_col = self.pal["red"] if status == "reviewing" else color
            pulse = 0.22 + 0.10 * math.sin(t * 3.5 + phase) if active else 0.24
            halo = self._get_halo(halo_col, scale_q)
            cr.set_source_surface(halo, dx - HALO_RADIUS, dy - 16.0 - HALO_RADIUS)
            cr.paint_with_alpha(pulse)

        # Pass 1: chairs + faceted characters + desks + monitors (or empty desks during coffee break)
        for agent, _st, status, _active, is_hov in vis_agents:
            aid = agent["id"]
            phase = (sum(ord(c) for c in aid) % 100) / 10.0
            room_accent = ROOMS_ISO[agent["room"]]["accent"]
            if coffee_break:
                draw_iso_desk_chair(cr, agent, "idle", t, phase, is_hov, room_accent, occupied=False)
            else:
                draw_iso_agent_body(cr, agent, status, t, phase, is_hov, room_accent)

        # Pass 2: crisp geometric status bubbles & unobstructed 138x34 horizontal cartouches
        for agent, st, status, active, is_hov in vis_agents:
            if coffee_break:
                self._draw_agent_hud(
                    cr, agent, {"status": "idle", "task": "En pause ☕"}, "idle", False, t, is_hov, scale_q, coffee_break=True
                )
            else:
                self._draw_agent_hud(cr, agent, st, status, active, t, is_hov, scale_q)

        # Coffee break lounge FX, badge & chatting agents (culled by clip)
        lx, ly, lw, lh = LOUNGE_DIRTY_RECT
        if _rects_intersect(clip, (lx, ly, lx + lw, ly + lh)):
            draw_iso_lounge_fx(cr, t, coffee_break)
            self._draw_lounge_badge(cr, coffee_break, scale_q)
            if coffee_break:
                for agent in self._lounge_draw_order:
                    aid = agent["id"]
                    ax_l, ay_l = LOUNGE_AGENT_POS[aid]
                    phase = (sum(ord(c) for c in aid) % 100) / 10.0
                    is_hov = bool(hovered and hovered["type"] == "agent" and hovered["id"] == aid)
                    draw_iso_character(
                        cr, agent, ax_l, ay_l, t, phase,
                        scale=LOUNGE_AGENT_SCALE, active=False, hovered=is_hov, holding_cup=True,
                    )

        # Moving packets along shared bezier curves
        for idx, pkt in enumerate(packets):
            self._draw_packet(cr, pkt, idx, scale_q)

        # Top header & bottom ticker (culled by clip)
        if cy1 <= 76.0:
            self._draw_header_strip(cr, snapshot, demo_mode, t, scale_q)
        if cy2 >= 1160.0:
            self._draw_ticker(cr, recent_events, demo_mode, scale_q)

        # Agent tooltip on hover
        if hovered and hovered["type"] == "agent":
            ag = self.agents_by_id.get(hovered["id"])
            if ag:
                self._draw_agent_tooltip(cr, ag, agent_states.get(ag["id"], {}), scale_q)

    def _quota_color(self, pct: float | None) -> str:
        if pct is None:
            return self.pal["muted"]
        if pct >= 50.0:
            return self.pal["green"]
        if pct >= 20.0:
            return self.pal["yellow"]
        return self.pal["red"]

    @staticmethod
    def _normalize_pace(raw: Any) -> tuple[str, str] | None:
        if raw is None or raw == "":
            return None
        if isinstance(raw, dict):
            lvl = str(raw.get("level") or raw.get("status") or raw.get("state") or raw.get("pace") or "").lower().strip()
        else:
            lvl = str(raw).lower().strip()
        if not lvl:
            return None
        if lvl in ("critical", "crit", "danger", "alert", "critique", "over", "burn", "high"):
            return ("critical", "Critique")
        if lvl in ("warn", "warning", "elevated", "tight", "fast", "tendu", "rapide", "attention"):
            return ("warn", "Tendu")
        if lvl in ("ok", "good", "normal", "calm", "safe", "stable", "low", "slow", "fluide"):
            return ("ok", "OK")
        return None

    def _draw_context_wall(
        self, cr: cairo.Context, snapshot: dict[str, Any], t: float, s: float
    ) -> None:
        wx, wy, x2, y2 = CONSOLE_RECTS["context_ops"]
        ww, wh = x2 - wx, y2 - wy  # 452 x 132
        ctx = snapshot.get("context", {})
        health = str(ctx.get("health", "optimal"))
        health_color = {
            "optimal": self.pal["green"],
            "warm": self.pal["yellow"],
            "heavy": self.pal["peach"],
            "critical": self.pal["red"],
        }.get(health, self.pal["teal"])

        cache_key = (
            s,
            str(ctx.get("focus_title", "")),
            int(ctx.get("input_tokens", 0)),
            int(ctx.get("cache_read_tokens", 0)),
            int(ctx.get("output_tokens", 0)),
            int(ctx.get("total_prompt_tokens", 0)),
            int(ctx.get("ref_window", 250000)),
            str(ctx.get("health_label", "Optimal")),
            float(ctx.get("cache_hit_pct", 0.0)),
            float(ctx.get("saturation_pct", 0.0)),
            health,
            round(float(snapshot.get("total_size_mb", 0.0)), 1),
            int(snapshot.get("heavy_count", 0)),
        )
        if self._ctx_wall_cache is None or self._ctx_wall_cache[0] != cache_key:
            pw = int(math.ceil((ww + 4) * s))
            ph = int(math.ceil((wh + 4) * s))
            surf = cairo.ImageSurface(cairo.FORMAT_ARGB32, pw, ph)
            surf.set_device_scale(s, s)
            wcr = cairo.Context(surf)
            ox, oy = 2.0, 2.0
            rounded_rect(wcr, ox, oy, ww, wh, 12)
            set_rgba(wcr, "#101722", 0.94)
            wcr.fill_preserve()
            set_rgba(wcr, "#94e2d5", 0.42)
            wcr.set_line_width(1.25)
            wcr.stroke()

            inp = int(ctx.get("input_tokens", 0))
            cache = int(ctx.get("cache_read_tokens", 0))
            out = int(ctx.get("output_tokens", 0))
            total_prompt = int(ctx.get("total_prompt_tokens", 0))
            sat = float(ctx.get("saturation_pct", 0.0))
            cache_pct = float(ctx.get("cache_hit_pct", 0.0))
            size_mb = float(snapshot.get("total_size_mb", 0.0))
            heavy = int(snapshot.get("heavy_count", 0))
            focus_title = str(ctx.get("focus_title", "Aucune session"))

            # Line 1: title + focus + saturation bar (~286x12) + donut CACHE % (r=26)
            self._draw_text(wcr, "MONITEUR DE CONTEXTE", ox + 14, oy + 9, size=9.2, color="#94e2d5", bold=True, pixel_scale=s)
            self._draw_text(wcr, focus_title, ox + 14, oy + 24, size=10.2, color="#cdd6f4", max_width=320, pixel_scale=s)

            bx, by, bw, bh = ox + 14, oy + 44, 286, 12
            rounded_rect(wcr, bx, by, bw, bh, 6)
            set_rgba(wcr, "#313244", 0.95)
            wcr.fill()
            fill_w = max(8.0, bw * min(1.0, sat / 100.0)) if total_prompt > 0 else 0.0
            if fill_w > 0:
                rounded_rect(wcr, bx, by, fill_w, bh, 6)
                set_rgba(wcr, health_color, 0.92)
                wcr.fill()
            self._draw_text(
                wcr,
                f"{format_tokens(total_prompt)} / {format_tokens(int(ctx.get('ref_window', 250000)))}  •  Sortie {format_tokens(out)}  •  {ctx.get('health_label', 'Optimal')}",
                bx, by + 16, size=8.4, color="#a6adc8", max_width=338, pixel_scale=s,
            )

            # Donut CACHE % (r=26)
            cx, cy, cr_r = ox + 402, oy + 42, 26
            wcr.save()
            wcr.set_line_width(6.5)
            wcr.new_path()
            set_rgba(wcr, "#313244", 0.95)
            wcr.arc(cx, cy, cr_r, 0, math.tau)
            wcr.stroke()
            if cache_pct > 0:
                wcr.new_path()
                wcr.set_line_cap(cairo.LINE_CAP_ROUND)
                set_rgba(wcr, "#94e2d5", 0.95)
                wcr.arc(cx, cy, cr_r, -math.pi / 2, -math.pi / 2 + math.tau * min(1.0, cache_pct / 100.0))
                wcr.stroke()
            wcr.restore()
            self._draw_text(wcr, f"{cache_pct:.0f}%", cx, cy - 9, size=11.6, color="#cdd6f4", bold=True, align="center", pixel_scale=s)
            self._draw_text(wcr, "CACHE", cx, cy + 6, size=7.2, color="#94e2d5", align="center", bold=True, pixel_scale=s)

            # Line 2: 4 compact tiles (ENTRÉE, CACHE LU, STOCKAGE, LOURDES)
            kx = ox + 14
            tile_w, tile_h = 100, 42
            for label, val, col in [
                ("ENTRÉE", format_tokens(inp), "#89b4fa"),
                ("CACHE LU", format_tokens(cache), "#94e2d5"),
                ("STOCKAGE", f"{size_mb:.0f} MB", "#f9e2af" if size_mb > 200 else "#a6e3a1"),
                ("LOURDES", f"{heavy}", "#f38ba8" if heavy > 0 else "#a6e3a1"),
            ]:
                rounded_rect(wcr, kx, oy + 78, tile_w, tile_h, 8)
                set_rgba(wcr, "#18202c", 0.95)
                wcr.fill_preserve()
                set_rgba(wcr, col, 0.34)
                wcr.set_line_width(1.0)
                wcr.stroke()
                self._draw_text(wcr, label, kx + tile_w * 0.5, oy + 84, size=7.4, color="#a6adc8", align="center", bold=True, pixel_scale=s)
                self._draw_text(wcr, val, kx + tile_w * 0.5, oy + 98, size=12.6, color=col, align="center", bold=True, pixel_scale=s)
                kx += tile_w + 8

            self._ctx_wall_cache = (cache_key, surf)

        cr.set_source_surface(self._ctx_wall_cache[1], wx - 2.0, wy - 2.0)
        cr.paint()
        pulse = 0.4 + 0.6 * (0.5 + 0.5 * math.sin(t * 2.8))
        cr.new_path()
        set_rgba(cr, health_color, pulse)
        cr.arc(wx + ww - 20, wy + 16, 4.0, 0, math.tau)
        cr.fill()

    def _draw_usage_wall(
        self, cr: cairo.Context, snapshot: dict[str, Any], t: float, s: float
    ) -> None:
        wx, wy, x2, y2 = CONSOLE_RECTS["usage_obs"]
        ww, wh = x2 - wx, y2 - wy  # 452 x 132
        usage = snapshot.get("usage", {}) or {}
        quota = usage.get("quota", {}) or {}
        gem = quota.get("gemini", {}) or {}
        tp = quota.get("third_party", {}) or {}
        g5 = gem.get("five_hour_remaining_pct")
        gw = gem.get("weekly_remaining_pct")
        g5_rst = str(gem.get("five_hour_reset_in") or "")
        gw_rst = str(gem.get("weekly_reset_in") or "")
        tp5 = tp.get("five_hour_remaining_pct")
        tpw = tp.get("weekly_remaining_pct")
        g5_pace = self._normalize_pace(usage.get("gemini_5h_pace"))
        gw_pace = self._normalize_pace(usage.get("gemini_7d_pace"))
        worst_gem = min((p for p in (g5, gw) if isinstance(p, (int, float))), default=None)
        level_col = self._quota_color(worst_gem)
        if any(p is not None and p[0] == "critical" for p in (g5_pace, gw_pace)):
            level_col = self.pal["red"]
        elif any(p is not None and p[0] == "warn" for p in (g5_pace, gw_pace)) and level_col == self.pal["green"]:
            level_col = self.pal["yellow"]

        cache_key = (
            s,
            g5,
            gw,
            g5_rst,
            gw_rst,
            tp5,
            tpw,
            float(usage.get("cache_hit_pct", 0.0)),
            int(usage.get("last_7d_tokens", 0)),
            g5_pace,
            gw_pace,
        )
        if self._usage_wall_cache is None or self._usage_wall_cache[0] != cache_key:
            pw = int(math.ceil((ww + 4) * s))
            ph = int(math.ceil((wh + 4) * s))
            surf = cairo.ImageSurface(cairo.FORMAT_ARGB32, pw, ph)
            surf.set_device_scale(s, s)
            wcr = cairo.Context(surf)
            ox, oy = 2.0, 2.0
            rounded_rect(wcr, ox, oy, ww, wh, 12)
            set_rgba(wcr, "#1b1414", 0.94)
            wcr.fill_preserve()
            set_rgba(wcr, "#fab387", 0.42)
            wcr.set_line_width(1.25)
            wcr.stroke()

            self._draw_text(wcr, "QUOTAS RESTANTS  •  GEMINI", ox + 14, oy + 9, size=9.2, color="#fab387", bold=True, pixel_scale=s)

            # Line 1: two hero quota bars (5h & 7j, 192x11) + % + countdown + discrete pace pill
            pace_palette = {
                "ok": self.pal["green"],
                "warn": self.pal["yellow"],
                "critical": self.pal["red"],
            }
            for row_i, (win_lbl, pct_val, rst_txt, pace) in enumerate([
                ("5h", g5, g5_rst, g5_pace),
                ("7j", gw, gw_rst, gw_pace),
            ]):
                ry_bar = oy + 29 + row_i * 22
                col = self._quota_color(float(pct_val) if isinstance(pct_val, (int, float)) else None)
                self._draw_text(wcr, win_lbl, ox + 14, ry_bar, size=9.8, color="#cdd6f4", bold=True, pixel_scale=s)
                bx, by, bw, bh = ox + 40, ry_bar + 2, 192, 11
                rounded_rect(wcr, bx, by, bw, bh, 5.5)
                set_rgba(wcr, "#313244", 0.95)
                wcr.fill()
                if isinstance(pct_val, (int, float)) and pct_val > 0:
                    fw = max(8.0, bw * min(1.0, float(pct_val) / 100.0))
                    rounded_rect(wcr, bx, by, fw, bh, 5.5)
                    set_rgba(wcr, col, 0.92)
                    wcr.fill()
                pct_str = f"{float(pct_val):.0f}%" if isinstance(pct_val, (int, float)) else "—"
                self._draw_text(wcr, pct_str, bx + bw + 10, ry_bar - 0.5, size=10.4, color=col, bold=True, pixel_scale=s)
                if rst_txt:
                    self._draw_text(wcr, f"↻ {rst_txt}", bx + bw + 50, ry_bar + 1.0, size=8.4, color="#a6adc8", max_width=70, pixel_scale=s)
                if pace is not None:
                    p_lvl, p_lbl = pace
                    p_col = pace_palette.get(p_lvl, self.pal["muted"])
                    px, py, pill_w, pill_h = ox + 362, ry_bar - 0.5, 76, 15
                    rounded_rect(wcr, px, py, pill_w, pill_h, 7.5)
                    set_rgba(wcr, p_col, 0.16)
                    wcr.fill()
                    rounded_rect(wcr, px, py, pill_w, pill_h, 7.5)
                    set_rgba(wcr, p_col, 0.58)
                    wcr.set_line_width(0.9)
                    wcr.stroke()
                    self._draw_text(
                        wcr, f"● {p_lbl}", px + pill_w * 0.5, py + 2.0,
                        size=7.6, color=p_col, bold=True, align="center", max_width=pill_w - 6, pixel_scale=s,
                    )

            # Line 2: 3 compact tiles (3P • 5H, 3P • 7J, CACHE)
            tp5_col = self._quota_color(float(tp5) if isinstance(tp5, (int, float)) else None)
            tpw_col = self._quota_color(float(tpw) if isinstance(tpw, (int, float)) else None)
            kx = ox + 14
            tile_w, tile_h = 136, 42
            for label, val, sub, col in [
                ("3P • 5H", f"{float(tp5):.0f}%" if isinstance(tp5, (int, float)) else "—", "Claude/GPT", tp5_col),
                ("3P • 7J", f"{float(tpw):.0f}%" if isinstance(tpw, (int, float)) else "—", "Hebdo", tpw_col),
                ("CACHE", f"{float(usage.get('cache_hit_pct', 0.0)):.0f}%", f"{format_tokens(int(usage.get('last_7d_tokens', 0)))}/7j", "#94e2d5"),
            ]:
                rounded_rect(wcr, kx, oy + 78, tile_w, tile_h, 8)
                set_rgba(wcr, "#241b1b", 0.95)
                wcr.fill_preserve()
                set_rgba(wcr, col, 0.34)
                wcr.set_line_width(1.0)
                wcr.stroke()
                self._draw_text(wcr, label, kx + 10, oy + 84, size=7.6, color="#a6adc8", bold=True, pixel_scale=s)
                self._draw_text(wcr, sub, kx + tile_w - 10, oy + 83.5, size=8.0, color="#a4aec9", align="right", pixel_scale=s)
                self._draw_text(wcr, val, kx + 10, oy + 98, size=13.0, color=col, bold=True, pixel_scale=s)
                kx += tile_w + 8

            self._usage_wall_cache = (cache_key, surf)

        cr.set_source_surface(self._usage_wall_cache[1], wx - 2.0, wy - 2.0)
        cr.paint()
        pulse = 0.45 + 0.55 * (0.5 + 0.5 * math.sin(t * 2.8))
        cr.new_path()
        set_rgba(cr, level_col, pulse)
        cr.arc(wx + ww - 20, wy + 16, 4.0, 0, math.tau)
        cr.fill()

    def _draw_agent_hud(
        self,
        cr: cairo.Context,
        agent: dict[str, Any],
        st: dict[str, Any],
        status: str,
        active: bool,
        t: float,
        hovered: bool,
        s: float,
        coffee_break: bool = False,
    ) -> None:
        aid = agent["id"]
        dx, dy = agent_anchor(aid)
        color = agent["color"]
        room_accent = ROOMS_ISO[agent["room"]]["accent"]
        task = str(st.get("task") or "")
        phase = (sum(ord(c) for c in aid) % 100) / 10.0

        # 5. Pure PyCairo floating status bubble (crisp centered glyphs, zero font-baseline drift)
        if active or status == "done":
            bob = math.sin(t * 4.0 + phase) * 1.6
            bx, by_b = dx + 19.0, dy - 61.0 + bob
            bcol = {
                "working": color,
                "thinking": self.pal["yellow"],
                "reviewing": self.pal["red"],
                "done": self.pal["green"],
            }.get(status, color)
            source = str(st.get("source") or "inferred")
            is_inferred = source != "real"
            rounded_rect(cr, bx - 9.0, by_b - 9.0, 18.0, 18.0, 9.0)
            set_rgba(cr, "#141824", 0.96)
            cr.fill_preserve()
            cr.save()
            if is_inferred:
                cr.set_dash([3, 2])
            set_rgba(cr, bcol, 0.80 if is_inferred else 0.92)
            cr.set_line_width(1.3)
            cr.stroke()
            cr.restore()

            if status == "working":
                cr.new_path()
                set_rgba(cr, bcol, 0.98)
                cr.arc(bx, by_b, 3.6, 0, math.tau)
                cr.fill()
            elif status == "thinking":
                set_rgba(cr, bcol, 0.98)
                for ox in (-3.6, 0.0, 3.6):
                    cr.new_path()
                    cr.arc(bx + ox, by_b, 1.35, 0, math.tau)
                    cr.fill()
            elif status == "reviewing":
                cr.save()
                cr.set_line_cap(cairo.LINE_CAP_ROUND)
                cr.set_line_width(2.2)
                set_rgba(cr, bcol, 0.98)
                cr.move_to(bx, by_b - 4.3)
                cr.line_to(bx, by_b + 0.8)
                cr.stroke()
                cr.new_path()
                cr.arc(bx, by_b + 4.1, 1.25, 0, math.tau)
                cr.fill()
                cr.restore()
            else:  # done
                cr.save()
                cr.set_line_cap(cairo.LINE_CAP_ROUND)
                cr.set_line_join(cairo.LINE_JOIN_ROUND)
                cr.set_line_width(2.0)
                set_rgba(cr, bcol, 0.98)
                cr.move_to(bx - 4.0, by_b + 0.3)
                cr.line_to(bx - 1.1, by_b + 3.2)
                cr.line_to(bx + 4.2, by_b - 3.0)
                cr.stroke()
                cr.restore()

        # 6. Horizontal frosted name/task cartouche 138x34 at [dx-69, dy+22, dx+69, dy+56]
        cx = dx - CARTOUCHE_W / 2.0
        cy = dy + CARTOUCHE_DY1
        rounded_rect(cr, cx, cy, CARTOUCHE_W, CARTOUCHE_H, 8.0)
        if coffee_break:
            set_rgba(cr, "#141824", 0.90 if hovered else 0.72)
            cr.fill_preserve()
            set_rgba(cr, color if hovered else "#fab387", 0.56 if hovered else 0.22)
            cr.set_line_width(1.15 if hovered else 0.9)
            cr.stroke()
        else:
            set_rgba(cr, "#141824", 0.97 if hovered else 0.92)
            cr.fill_preserve()
            set_rgba(cr, color if (active or hovered) else room_accent, 0.72 if (active or hovered) else 0.36)
            cr.set_line_width(1.25 if (active or hovered) else 1.0)
            cr.stroke()

        first_name = agent["name"].split()[0]
        short_role = agent.get("short_role") or agent["role"].split("&")[0].strip()
        self._draw_text(
            cr, f"{first_name} • {short_role}", dx, cy + 4.5,
            size=9.4, color="#cfd6ed" if coffee_break else "#eef2ff", bold=True, align="center",
            max_width=CARTOUCHE_W - 10, pixel_scale=s,
        )
        if coffee_break:
            self._draw_text(
                cr, task or "En pause ☕", dx, cy + 18.2,
                size=8.0, color="#d8bfa0", align="center", max_width=CARTOUCHE_W - 12, pixel_scale=s,
            )
        elif task:
            self._draw_text(
                cr, task, dx, cy + 18.2,
                size=8.0, color=color, align="center", max_width=CARTOUCHE_W - 12, pixel_scale=s,
            )
        else:
            self._draw_text(
                cr, "Disponible", dx, cy + 18.2,
                size=8.0, color="#9aa3c4", align="center", max_width=CARTOUCHE_W - 12, pixel_scale=s,
            )

    def _draw_packet(self, cr: cairo.Context, pkt: dict[str, Any], idx: int, s: float) -> None:
        curve = link_bezier(pkt.get("from", ""), pkt.get("to", ""), idx)
        if curve is None:
            return
        raw_p = max(0.0, min(1.0, float(pkt.get("progress", 0.0))))
        p = raw_p * raw_p * (3.0 - 2.0 * raw_p)
        col = {"review": self.pal["red"], "context": self.pal["teal"], "done": self.pal["green"]}.get(
            pkt.get("kind", "dispatch"), self.pal["mauve"]
        )

        for step in range(6):
            u = max(0.0, p - step * 0.03)
            tx, ty = eval_bezier(curve, u)
            cr.new_path()
            set_rgba(cr, col, (1.0 - step / 6.0) * 0.56)
            cr.arc(tx, ty, 5.2 - step * 0.55, 0, math.tau)
            cr.fill()

        px, py = eval_bezier(curve, p)
        cr.new_path()
        cr.arc(px, py, 9.0, 0, math.tau)
        set_rgba(cr, "#141824", 0.96)
        cr.fill_preserve()
        set_rgba(cr, col, 0.95)
        cr.set_line_width(1.6)
        cr.stroke()
        cr.new_path()
        cr.arc(px, py, 3.6, 0, math.tau)
        set_rgba(cr, "#ffffff", 0.96)
        cr.fill()

        label = str(pkt.get("label") or "")[:24]
        if label:
            pw = max(76.0, len(label) * 5.8 + 18.0)
            ly_off = -35 - (idx % 2) * 18
            rounded_rect(cr, px - pw / 2.0, py + ly_off, pw, 17, 7)
            set_rgba(cr, "#141824", 0.94)
            cr.fill_preserve()
            set_rgba(cr, col, 0.65)
            cr.set_line_width(1.0)
            cr.stroke()
            self._draw_text(cr, label, px, py + ly_off + 3.0, size=8.6, color="#eef2ff", align="center", max_width=pw - 8, pixel_scale=s)

    def packet_position(self, pkt: dict[str, Any], idx: int = 0) -> tuple[float, float] | None:
        curve = link_bezier(pkt.get("from", ""), pkt.get("to", ""), idx)
        if curve is None:
            return None
        raw_p = max(0.0, min(1.0, float(pkt.get("progress", 0.0))))
        p = raw_p * raw_p * (3.0 - 2.0 * raw_p)
        return eval_bezier(curve, p)

    def packet_dirty_box(self, pkt: dict[str, Any], idx: int = 0) -> tuple[int, int, int, int] | None:
        """Exact dirty rectangle covering packet core, smoothstep trail (0.15 step), and label pill."""
        curve = link_bezier(pkt.get("from", ""), pkt.get("to", ""), idx)
        if curve is None:
            return None
        raw_p = max(0.0, min(1.0, float(pkt.get("progress", 0.0))))
        p = raw_p * raw_p * (3.0 - 2.0 * raw_p)
        pts = [eval_bezier(curve, max(0.0, p - step * 0.03)) for step in range(6)]
        px, py = pts[0]
        label = str(pkt.get("label") or "")[:24]
        half_w = max(44.0, len(label) * 2.9 + 14.0) if label else 14.0
        ly_off = -35.0 - (idx % 2) * 18.0
        minx = min(min(x for x, _y in pts) - 12.0, px - half_w - 4.0)
        maxx = max(max(x for x, _y in pts) + 12.0, px + half_w + 4.0)
        miny = min(min(y for _x, y in pts) - 12.0, py + ly_off - 4.0)
        maxy = max(max(y for _x, y in pts) + 14.0, py + 14.0)
        return (int(math.floor(minx)), int(math.floor(miny)), int(math.ceil(maxx - minx)), int(math.ceil(maxy - miny)))

    def _draw_header_strip(
        self, cr: cairo.Context, snapshot: dict[str, Any], demo_mode: bool, t: float, s: float
    ) -> None:
        y = 48
        active_ag = int(snapshot.get("active_agent_count", 0))
        active_cv = int(snapshot.get("active_conversation_count", 0))
        total_cv = int(snapshot.get("conversation_count", 0))
        mode_txt = "SIMULATION" if demo_mode else "EN DIRECT"
        key = (s, mode_txt, active_ag, active_cv, total_cv)
        if self._header_cache is None or self._header_cache[0] != key:
            surf = cairo.ImageSurface(cairo.FORMAT_ARGB32, int(math.ceil(self.width * s)), int(math.ceil(26 * s)))
            surf.set_device_scale(s, s)
            hcr = cairo.Context(surf)
            rounded_rect(hcr, 42, 2, 420, 22, 11)
            set_rgba(hcr, "#141824", 0.78)
            hcr.fill_preserve()
            set_rgba(hcr, "#45475a", 0.44)
            hcr.set_line_width(1.0)
            hcr.stroke()
            self._draw_text(hcr, f"AGY OPENSPACE HQ  •  {mode_txt}  •  Cliquer un bureau", 68, 6.5, size=9.8, color="#cdd6f4", bold=True, pixel_scale=s)

            rounded_rect(hcr, 1528, 2, 350, 22, 11)
            set_rgba(hcr, "#141824", 0.78)
            hcr.fill_preserve()
            set_rgba(hcr, "#45475a", 0.44)
            hcr.set_line_width(1.0)
            hcr.stroke()
            self._draw_text(hcr, f"󰚩 {active_ag}/{len(self.agents)} actifs   •   󰭹 {active_cv} en cours / {total_cv}", 1703, 6.5, size=9.8, color="#bac2de", align="center", pixel_scale=s)
            self._header_cache = (key, surf)

        cr.set_source_surface(self._header_cache[1], 0, y - 2)
        cr.paint()
        dot_col = self.pal["yellow"] if demo_mode else (self.pal["green"] if active_cv > 0 else self.pal["blue"])
        cr.new_path()
        set_rgba(cr, dot_col, 0.65 + 0.35 * math.sin(t * 3.0))
        cr.arc(57, y + 11, 4.0, 0, math.tau)
        cr.fill()

    def _draw_ticker(
        self, cr: cairo.Context, events: list[dict[str, Any]], demo_mode: bool, s: float
    ) -> None:
        rx, ry, rw, rh = 42, 1166, 1836, 26
        if not events:
            txt = (
                "☕ Pause café en cours — lancez une session CEO depuis Waybar ou activez le mode Démo."
                if self._coffee_break
                else "Bureau calme — lancez une session CEO depuis Waybar ou activez le mode Démo."
            )
            col = "#c9b59e" if self._coffee_break else "#9399b2"
        else:
            prefix = "SIMULATION • " if demo_mode else "FLUX LIVE • "
            parts = []
            for ev in events[:3]:
                src = self.agents_by_id.get(ev.get("from", ""), {}).get("name", str(ev.get("from", ""))).split()[0]
                dst = self.agents_by_id.get(ev.get("to", ""), {}).get("name", str(ev.get("to", ""))).split()[0]
                parts.append(f"{src} → {dst} : {ev.get('label', '')}")
            txt = prefix + "   │   ".join(parts)
            col = "#cdd6f4"
        key = (s, txt, col)
        if self._ticker_cache is None or self._ticker_cache[0] != key:
            surf = cairo.ImageSurface(cairo.FORMAT_ARGB32, int(math.ceil((rw + 4) * s)), int(math.ceil((rh + 4) * s)))
            surf.set_device_scale(s, s)
            tcr = cairo.Context(surf)
            rounded_rect(tcr, 2, 2, rw, rh, 10)
            set_rgba(tcr, "#141824", 0.84)
            tcr.fill_preserve()
            set_rgba(tcr, "#45475a", 0.42)
            tcr.set_line_width(1.0)
            tcr.stroke()
            self._draw_text(tcr, txt, 18, 8.5, size=9.6, color=col, max_width=rw - 32, pixel_scale=s)
            self._ticker_cache = (key, surf)
        cr.set_source_surface(self._ticker_cache[1], rx - 2, ry - 2)
        cr.paint()

    def _draw_agent_tooltip(
        self, cr: cairo.Context, agent: dict[str, Any], st: dict[str, Any], s: float
    ) -> None:
        tx, ty, tw, th = self._tooltip_rect(agent["id"])
        rounded_rect(cr, tx, ty, tw, th, 12)
        set_rgba(cr, "#111420", 0.96)
        cr.fill_preserve()
        set_rgba(cr, agent["color"], 0.75)
        cr.set_line_width(1.3)
        cr.stroke()
        self._draw_text(cr, f"{agent['name']}  ({agent['model']})", tx + 14, ty + 11, size=11.5, color=agent["color"], bold=True, pixel_scale=s)
        self._draw_text(cr, agent["role"], tx + 14, ty + 28, size=9.8, color="#bac2de", pixel_scale=s)
        self._draw_text(cr, f"« {agent['motto']} »", tx + 14, ty + 47, size=9.2, color="#f9e2af", italic=True, max_width=tw - 28, pixel_scale=s)
        state_txt = "Pause café" if (self._coffee_break and st.get("status", "idle") == "idle") else st.get("status", "idle")
        self._draw_text(cr, f"Clic : ouvrir la fiche • État : {state_txt}", tx + 14, ty + 68, size=9.0, color="#9399b2", pixel_scale=s)
        is_real = str(st.get("source") or "inferred") == "real"
        src_label = "réelle" if is_real else "inférée"
        self._draw_text(cr, f"Activité : {src_label}", tx + 14, ty + 84, size=9.0, color="#a6e3a1" if is_real else "#a6adc8", pixel_scale=s)
