#!/usr/bin/env python3
"""Vsync-locked (wl_surface.frame) interactive OpenSpace wallpaper daemon."""

from __future__ import annotations

import json
import os
import signal
import subprocess
import sys
import threading
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import gi

gi.require_version("Gtk", "3.0")
gi.require_version("Gdk", "3.0")
gi.require_version("GtkLayerShell", "0.1")
from gi.repository import Gdk, GLib, Gtk, GtkLayerShell  # noqa: E402

try:
    gi.require_version("GLibUnix", "2.0")
    from gi.repository import GLibUnix  # type: ignore  # noqa: E402
except (ImportError, ValueError):
    GLibUnix = None

from core.telemetry import (  # noqa: E402
    RUNTIME_DIR,
    collect_snapshot,
    ensure_runtime_dir,
    format_tokens,
    load_roster,
)
from ui.openspace_scene import OpenSpaceScene  # noqa: E402

AGENTIC_BIN = ROOT / "bin" / "agentic"
WAYBAR_CACHE_PATH = RUNTIME_DIR / "waybar_cache.json"


def _write_waybar_cache(snap: dict) -> None:
    """Publish a tiny JSON payload so Waybar never has to query SQLite / /proc."""
    try:
        active = int(snap["active_conversation_count"])
        total = int(snap["conversation_count"])
        heavy = int(snap["heavy_count"])
        demo = bool(snap["demo_mode"])
        ctx = snap["context"]
        if active > 0:
            text, cls = f"󰚩 {active}", "active"
        elif demo:
            text, cls = "󰚩 ✦", "demo"
        elif heavy > 0:
            text, cls = "󰚩", "heavy"
        else:
            text, cls = "󰚩", "idle"
        lines = [
            f"AGY OpenSpace HQ  ({'Simulation' if demo else 'En direct'})",
            f"Conversations : {active} active(s) / {total} total ({snap['total_size_mb']} MB)",
            f"Contexte : {format_tokens(ctx['total_prompt_tokens'])} tok. • Cache {ctx['cache_hit_pct']:.0f}% • {ctx['health_label']}",
            f"Bureaux actifs : {snap['active_agent_count']} / {len(snap.get('agents', {}))}",
            *((
                f"Quotas Gemini : 5h {((snap.get('usage') or {}).get('quota') or {}).get('gemini', {}).get('five_hour_remaining_pct', 0):.0f}%  •  "
                f"7j {((snap.get('usage') or {}).get('quota') or {}).get('gemini', {}).get('weekly_remaining_pct', 0):.0f}%",
            ) if ((snap.get("usage") or {}).get("quota") or {}).get("ok") else ()),
            "Fond OpenSpace : Actif",
        ]
        if heavy > 0:
            lines.append(f"⚠ {heavy} conversation(s) lourde(s) ≥ 10 MB à compacter")
        lines += [
            "",
            "• Clic gauche : Ouvrir le Centre de contrôle",
            "• Clic droit : Afficher / Masquer l'OpenSpace",
            "• Clic milieu : Nouvelle session CEO",
        ]
        payload = {"ts": time.time(), "json": {"text": text, "tooltip": "\n".join(lines), "class": cls}}
        tmp = WAYBAR_CACHE_PATH.with_suffix(".tmp")
        tmp.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
        os.replace(tmp, WAYBAR_CACHE_PATH)
    except OSError:
        pass


class OpenSpaceWallpaper:
    def __init__(self) -> None:
        self.roster = load_roster()
        self.scene = OpenSpaceScene(self.roster)
        self.snapshot = collect_snapshot()
        _write_waybar_cache(self.snapshot)

        self.hovered: dict | None = None
        self._hover_key: tuple | None = None
        self._occluded = False
        self._refresh_inflight = False
        self._prev_packet_boxes: list[tuple[int, int, int, int]] = []
        self._prev_snap_sig: tuple = self._snap_signature(self.snapshot)
        self._had_demo = bool(self.snapshot.get("demo_mode"))
        self._vsync_tick = 0
        self._last_demo_step = -1
        self._last_occluded_draw = 0.0
        self._tick_id: int | None = None
        self.start_time = time.monotonic()
        self._last_t = 0.0

        self.window = Gtk.Window(type=Gtk.WindowType.TOPLEVEL)
        self.window.set_title("AGY OpenSpace Wallpaper")
        self.window.set_decorated(False)
        self.window.set_app_paintable(True)

        GtkLayerShell.init_for_window(self.window)
        GtkLayerShell.set_layer(self.window, GtkLayerShell.Layer.BOTTOM)
        GtkLayerShell.set_namespace(self.window, "agy-openspace")
        GtkLayerShell.set_exclusive_zone(self.window, -1)
        GtkLayerShell.set_keyboard_mode(self.window, GtkLayerShell.KeyboardMode.NONE)
        for edge in (
            GtkLayerShell.Edge.TOP,
            GtkLayerShell.Edge.BOTTOM,
            GtkLayerShell.Edge.LEFT,
            GtkLayerShell.Edge.RIGHT,
        ):
            GtkLayerShell.set_anchor(self.window, edge, True)

        self.area = Gtk.DrawingArea()
        self.area.add_events(
            Gdk.EventMask.BUTTON_PRESS_MASK
            | Gdk.EventMask.POINTER_MOTION_MASK
            | Gdk.EventMask.LEAVE_NOTIFY_MASK
        )
        self.area.connect("draw", self._on_draw)
        self.area.connect("motion-notify-event", self._on_motion)
        self.area.connect("leave-notify-event", self._on_leave)
        self.area.connect("button-press-event", self._on_click)
        self.window.add(self.area)
        self.window.show_all()

        # Check occlusion immediately before enabling vsync callback so we never spin when hidden
        self._occluded = self._check_occluded()
        self._sync_tick_callback()
        # Background telemetry poll (never stalls rendering thread)
        GLib.timeout_add(1600, self._schedule_refresh)
        # Refresh official account quota asynchronously at startup & every 3 min
        self._schedule_quota_refresh()
        GLib.timeout_add_seconds(180, self._schedule_quota_refresh)
        # Autonomous Iris check for heavy idle conversations (every 5 min, respects 30 min cooldown)
        GLib.timeout_add_seconds(300, self._schedule_auto_compact)

    def _sync_tick_callback(self) -> None:
        if self._occluded:
            if self._tick_id is not None:
                self.area.remove_tick_callback(self._tick_id)
                self._tick_id = None
        else:
            if self._tick_id is None:
                self._tick_id = self.area.add_tick_callback(self._on_vsync_tick)

    @staticmethod
    def _snap_signature(snap: dict) -> tuple:
        ctx = snap.get("context", {}) or {}
        usage = snap.get("usage", {}) or {}
        quota = usage.get("quota", {}) or {}
        gem = quota.get("gemini", {}) or {}
        tp = quota.get("third_party", {}) or {}
        agents_sig = tuple(
            (aid, rec.get("status"), rec.get("task"))
            for aid, rec in sorted((snap.get("agents") or {}).items())
        )
        return (
            bool(snap.get("demo_mode")),
            int(snap.get("active_agent_count", 0)),
            int(snap.get("active_conversation_count", 0)),
            int(snap.get("conversation_count", 0)),
            int(ctx.get("total_prompt_tokens", 0)),
            str(ctx.get("focus_title", "")),
            int(ctx.get("input_tokens", 0)),
            int(ctx.get("cache_read_tokens", 0)),
            int(ctx.get("output_tokens", 0)),
            round(float(ctx.get("saturation_pct", 0.0)), 1),
            str(ctx.get("health", "optimal")),
            float(ctx.get("cache_hit_pct", 0.0)),
            round(float(snap.get("total_size_mb", 0.0)), 1),
            int(snap.get("heavy_count", 0)),
            agents_sig,
            len(snap.get("events", []) or []),
            gem.get("five_hour_remaining_pct"),
            gem.get("weekly_remaining_pct"),
            str(gem.get("five_hour_reset_in") or ""),
            str(gem.get("weekly_reset_in") or ""),
            tp.get("five_hour_remaining_pct"),
            tp.get("weekly_remaining_pct"),
            round(float(usage.get("cache_hit_pct", 0.0)), 1),
            int(usage.get("last_7d_tokens", 0)),
        )

    def _canvas_metrics(self, widget: Gtk.Widget) -> tuple[float, float, float, int, int]:
        alloc = widget.get_allocation()
        w, h = max(1, alloc.width), max(1, alloc.height)
        fit = min(w / float(self.scene.width), h / float(self.scene.height))
        ox = (w - self.scene.width * fit) / 2.0
        oy = (h - self.scene.height * fit) / 2.0
        return fit, ox, oy, w, h

    def _canvas_coords(self, widget: Gtk.Widget, wx: float, wy: float) -> tuple[float, float]:
        fit, ox, oy, _w, _h = self._canvas_metrics(widget)
        return (wx - ox) / fit, (wy - oy) / fit

    def _queue_canvas_rect(self, fit: float, ox: float, oy: float, aw: int, ah: int, x: float, y: float, w: float, h: float) -> None:
        rx = max(0, int(ox + x * fit) - 3)
        ry = max(0, int(oy + y * fit) - 3)
        rw = min(aw - rx, int(w * fit) + 6)
        rh = min(ah - ry, int(h * fit) + 6)
        if rw > 0 and rh > 0:
            self.area.queue_draw_area(rx, ry, rw, rh)

    def _on_draw(self, widget: Gtk.Widget, cr) -> bool:
        alloc = widget.get_allocation()
        if alloc.width <= 0 or alloc.height <= 0:
            return False
        dev_scale = float(widget.get_scale_factor() or 1)
        fit, ox, oy, _w, _h = self._canvas_metrics(widget)
        effective_pixel_scale = fit * dev_scale

        cr.save()
        if ox > 0.5 or oy > 0.5:
            cr.set_source_rgb(0.05, 0.05, 0.09)
            cr.paint()
        cr.translate(ox, oy)
        cr.scale(fit, fit)
        self.scene.render(
            cr,
            self.snapshot,
            time.monotonic() - self.start_time,
            self.hovered,
            pixel_scale=effective_pixel_scale,
        )
        cr.restore()
        return True

    def _queue_hover_delta(self, widget: Gtk.Widget, prev_hit: dict | None, new_hit: dict | None) -> None:
        rects = []
        for hit in (prev_hit, new_hit):
            if hit is None:
                continue
            dr = self.scene.hover_dirty_rect(hit)
            if dr is None:
                self.area.queue_draw()
                return
            rects.append(dr)
        if not rects:
            return
        fit, ox, oy, aw, ah = self._canvas_metrics(widget)
        for bx, by, bw, bh in rects:
            self._queue_canvas_rect(fit, ox, oy, aw, ah, bx, by, bw, bh)

    def _on_motion(self, widget: Gtk.Widget, event: Gdk.EventMotion) -> bool:
        cx, cy = self._canvas_coords(widget, event.x, event.y)
        hit = self.scene.hit_test(cx, cy)
        new_key = (hit["type"], hit["id"]) if hit else None
        if new_key != self._hover_key:
            prev_hit = self.hovered
            self._hover_key = new_key
            self.hovered = hit
            self._queue_hover_delta(widget, prev_hit, hit)
        return False

    def _on_leave(self, widget: Gtk.Widget, _event: Gdk.EventCrossing) -> bool:
        if self._hover_key is not None:
            prev_hit = self.hovered
            self._hover_key = None
            self.hovered = None
            self._queue_hover_delta(widget, prev_hit, None)
        return False

    def _on_click(self, widget: Gtk.Widget, event: Gdk.EventButton) -> bool:
        if event.button != 1:
            return False
        cx, cy = self._canvas_coords(widget, event.x, event.y)
        hit = self.scene.hit_test(cx, cy)
        if not hit:
            return False
        if hit["type"] == "agent":
            cmd = [sys.executable, str(AGENTIC_BIN), "panel", "--tab", "chat", "--agent", hit["id"], "--show"]
        elif hit["type"] == "context_wall":
            cmd = [sys.executable, str(AGENTIC_BIN), "panel", "--tab", "context", "--show"]
        elif hit["type"] == "ticker":
            cmd = [sys.executable, str(AGENTIC_BIN), "panel", "--tab", "events", "--show"]
        elif hit["type"] == "header":
            cmd = [sys.executable, str(AGENTIC_BIN), "panel", "--tab", "conversations", "--show"]
        elif hit["type"] == "room":
            tab = "context" if hit["id"] == "context_ops" else "agents"
            cmd = [sys.executable, str(AGENTIC_BIN), "panel", "--tab", tab, "--show"]
        else:
            return False
        subprocess.Popen(cmd, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)
        return True

    @staticmethod
    def _check_occluded() -> bool:
        try:
            out = subprocess.check_output(["hyprctl", "activeworkspace", "-j"], text=True, timeout=0.6)
            ws = json.loads(out)
            if int(ws.get("windows", 0)) == 0:
                return False
            if ws.get("hasfullscreen"):
                return True
            clients_out = subprocess.check_output(["hyprctl", "clients", "-j"], text=True, timeout=0.6)
            clients = json.loads(clients_out)
            ws_id = ws.get("id")
            return any(
                c.get("workspace", {}).get("id") == ws_id and not c.get("floating") and not c.get("hidden")
                for c in clients
            )
        except Exception:
            return False

    def _schedule_refresh(self) -> bool:
        if self._refresh_inflight:
            return True
        self._refresh_inflight = True

        def _worker() -> None:
            snap = None
            occ = self._occluded
            try:
                snap = collect_snapshot()
                _write_waybar_cache(snap)
                occ = self._check_occluded()
            except Exception:
                pass
            GLib.idle_add(self._apply_refresh, snap, occ)

        threading.Thread(target=_worker, daemon=True).start()
        return True

    def _schedule_quota_refresh(self) -> bool:
        def _worker() -> None:
            try:
                from core.telemetry import refresh_account_quota
                refresh_account_quota(force=False)
            except Exception:
                pass
        threading.Thread(target=_worker, daemon=True).start()
        return True

    def _schedule_auto_compact(self) -> bool:
        def _worker() -> None:
            try:
                from core.telemetry import maybe_auto_compact
                maybe_auto_compact()
            except Exception:
                pass
        threading.Thread(target=_worker, daemon=True).start()
        return True

    def _apply_refresh(self, snap: dict | None, occ: bool) -> bool:
        self._refresh_inflight = False
        was_occluded = self._occluded
        self._occluded = occ
        self._sync_tick_callback()
        if snap is not None:
            self.snapshot = snap
            sig = self._snap_signature(snap)
            demo_now = bool(snap.get("demo_mode"))
            changed = (sig != self._prev_snap_sig) or (demo_now != self._had_demo)
            self._prev_snap_sig = sig
            self._had_demo = demo_now
            if changed or (was_occluded and not occ):
                if occ:
                    fit, ox, oy, aw, ah = self._canvas_metrics(self.area)
                    self._queue_canvas_rect(fit, ox, oy, aw, ah, 0, 44, self.scene.width, 36)
                else:
                    self._prev_packet_boxes.clear()
                    self.area.queue_draw()
        elif was_occluded and not occ:
            self.area.queue_draw()
        return False

    def _packet_boxes_now(self, t: float) -> list[tuple[int, int, int, int]]:
        boxes: list[tuple[int, int, int, int]] = []
        if self.snapshot.get("demo_mode"):
            _ag, pkts, _ev = self.scene._demo.build_overlay(t)
        else:
            now = time.time()
            pkts = []
            for p in self.snapshot.get("packets", []) or []:
                age = now - float(p.get("ts", now))
                prog = age / 3.2
                if 0.0 <= prog < 1.0:
                    pkts.append({**p, "progress": prog})
        for idx, pkt in enumerate(pkts):
            dbox = self.scene.packet_dirty_box(pkt, idx)
            if dbox is not None:
                boxes.append(dbox)
        return boxes

    def _small_animated_boxes(self) -> list[tuple[int, int, int, int]]:
        return self.scene.small_animated_boxes()

    def _on_vsync_tick(self, widget: Gtk.Widget, _frame_clock: Gdk.FrameClock) -> bool:
        if self._occluded:
            self._tick_id = None
            return False
        self._vsync_tick += 1
        t = time.monotonic() - self.start_time

        pkt_boxes = self._packet_boxes_now(t)
        demo_on = bool(self.snapshot.get("demo_mode"))
        agents = self.snapshot.get("agents", {})
        has_active_agent = demo_on or any(
            rec.get("status") in ("working", "thinking", "reviewing") for rec in agents.values()
        )
        # True 60 FPS on packets/demo/active typing; locked 30 FPS (every 2nd vsync) when calm!
        if not pkt_boxes and not has_active_agent and (self._vsync_tick % 2 != 0):
            return True

        self._last_t = t
        fit, ox, oy, aw, ah = self._canvas_metrics(widget)

        # Erase previous packet rects and draw new packet rects (tight Wayland partial damage!)
        for bx, by, bw, bh in self._prev_packet_boxes:
            self._queue_canvas_rect(fit, ox, oy, aw, ah, bx, by, bw, bh)
        for bx, by, bw, bh in pkt_boxes:
            self._queue_canvas_rect(fit, ox, oy, aw, ah, bx, by, bw, bh)
        self._prev_packet_boxes = pkt_boxes

        # Update ambient props & characters cleanly on every 2nd vsync (~30 FPS) for calm silkiness
        if demo_on or (self._vsync_tick % 2 == 0):
            for bx, by, bw, bh in self._small_animated_boxes():
                self._queue_canvas_rect(fit, ox, oy, aw, ah, bx, by, bw, bh)
            for ag in self.scene.agents:
                st = agents.get(ag["id"], {}).get("status", "idle")
                is_act = demo_on or st in ("working", "thinking", "reviewing", "done")
                bx, by, bw, bh = self.scene.agent_dirty_rect(ag["id"], is_act)
                self._queue_canvas_rect(fit, ox, oy, aw, ah, bx, by, bw, bh)

        # In demo mode, agent task badges & ticker change every 2.1s -> full redraw once per step
        if demo_on:
            demo_step = int(t / 2.1)
            if demo_step != self._last_demo_step:
                self._last_demo_step = demo_step
                self.area.queue_draw()

        return True


def main() -> int:
    ensure_runtime_dir()
    pid_file = RUNTIME_DIR / "wallpaper.pid"
    pid_file.write_text(str(os.getpid()), encoding="utf-8")

    OpenSpaceWallpaper()

    def _shutdown(*_args) -> None:
        pid_file.unlink(missing_ok=True)
        WAYBAR_CACHE_PATH.unlink(missing_ok=True)
        Gtk.main_quit()

    signal.signal(signal.SIGTERM, _shutdown)
    signal.signal(signal.SIGINT, _shutdown)
    if GLibUnix is not None:
        GLibUnix.signal_add(GLib.PRIORITY_DEFAULT, signal.SIGTERM, lambda: (_shutdown() or False))
    try:
        Gtk.main()
    finally:
        pid_file.unlink(missing_ok=True)
        WAYBAR_CACHE_PATH.unlink(missing_ok=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
