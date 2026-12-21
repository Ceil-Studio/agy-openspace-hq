#!/usr/bin/env python3
"""Vsync-locked (wl_surface.frame) interactive OpenSpace wallpaper daemon."""

from __future__ import annotations

import inspect
import json
import math
import os
import signal
import socket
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
from gi.repository import Gdk, Gio, GLib, Gtk, GtkLayerShell  # noqa: E402

try:
    gi.require_version("GLibUnix", "2.0")
    from gi.repository import GLibUnix  # type: ignore  # noqa: E402
except (ImportError, ValueError):
    GLibUnix = None

import core.telemetry as _telemetry  # noqa: E402
from core.telemetry import (  # noqa: E402
    EVENTS_PATH,
    RUNTIME_DIR,
    STATE_PATH,
    ensure_runtime_dir,
    load_roster,
)
from ui.openspace_scene import OpenSpaceScene  # noqa: E402

AGENTIC_BIN = ROOT / "bin" / "agentic"
WAYBAR_CACHE_PATH = RUNTIME_DIR / "waybar_cache.json"
_SNAP_HAS_FORCE_REFRESH = "force_refresh" in inspect.signature(_telemetry.collect_snapshot).parameters
_OCCLUSION_EVENTS = frozenset({
    "workspace",
    "workspacev2",
    "focusedmon",
    "focusedmonv2",
    "openwindow",
    "closewindow",
    "movewindow",
    "movewindowv2",
    "fullscreen",
    "changefloatingmode",
    "minimized",
})
_BATTERY_CACHE: tuple[float, bool] = (0.0, False)


def _is_on_battery() -> bool:
    """Return True when running on battery power (result cached for 30 s)."""
    global _BATTERY_CACHE
    now = time.monotonic()
    ts, cached = _BATTERY_CACHE
    if ts > 0.0 and (now - ts) < 30.0:
        return cached
    on_bat = False
    ps_root = Path("/sys/class/power_supply")
    if ps_root.is_dir():
        saw_mains = False
        mains_online = False
        saw_sys_battery = False
        bat_discharging = False
        try:
            entries = list(ps_root.iterdir())
        except OSError:
            entries = []
        for entry in entries:
            try:
                scope_path = entry / "scope"
                if scope_path.is_file():
                    scope = scope_path.read_text(encoding="utf-8").strip()
                    if scope == "Device":
                        continue
                else:
                    scope = ""
                ptype = (entry / "type").read_text(encoding="utf-8").strip()
                if ptype == "Mains":
                    saw_mains = True
                    if (entry / "online").read_text(encoding="utf-8").strip() == "1":
                        mains_online = True
                elif ptype == "Battery" and scope in ("", "System"):
                    saw_sys_battery = True
                    if (entry / "status").read_text(encoding="utf-8").strip() == "Discharging":
                        bat_discharging = True
            except OSError:
                continue
        if saw_mains:
            on_bat = not mains_online
        elif saw_sys_battery:
            on_bat = bat_discharging
        else:
            on_bat = False
    _BATTERY_CACHE = (now, on_bat)
    return on_bat


def _collect_snapshot(force_refresh: bool = False) -> dict:
    if _SNAP_HAS_FORCE_REFRESH:
        return _telemetry.collect_snapshot(force_refresh=force_refresh)
    return _telemetry.collect_snapshot()


def _publish_waybar_cache(snap: dict) -> None:
    """Delegate Waybar cache generation to core.telemetry.write_waybar_cache."""
    writer = getattr(_telemetry, "write_waybar_cache", None)
    if callable(writer):
        try:
            writer(snap)
        except OSError:
            pass


def _hypr_socket2_path() -> Path | None:
    xdg = os.environ.get("XDG_RUNTIME_DIR")
    sig = os.environ.get("HYPRLAND_INSTANCE_SIGNATURE")
    if not xdg or not sig:
        return None
    return Path(xdg) / "hypr" / sig / ".socket2.sock"


def _pace_sig(raw: object) -> object:
    if isinstance(raw, dict):
        return tuple(sorted((str(k), str(v)) for k, v in raw.items()))
    return raw


class OpenSpaceWallpaper:
    def __init__(self) -> None:
        self.roster = load_roster()
        self.scene = OpenSpaceScene(self.roster)
        self.snapshot = _collect_snapshot(force_refresh=True)
        _publish_waybar_cache(self.snapshot)

        self.hovered: dict | None = None
        self._hover_key: tuple | None = None
        self._occluded = False
        self._refresh_inflight = False
        self._refresh_pending = False
        self._refresh_pending_force = False
        self._quota_refresh_lock = threading.Lock()
        self._quota_refresh_inflight = False
        self._occ_inflight = False
        self._occ_pending = False
        self._occ_debounce_id: int | None = None
        self._fs_debounce_id: int | None = None
        self._sock2_connected = False
        self._stop_event = threading.Event()
        self._occ_idle_lock = threading.Lock()
        self._occ_idle_queued = False
        self._dir_monitor: Gio.FileMonitor | None = None
        self._watched_names = frozenset({STATE_PATH.name, EVENTS_PATH.name})
        self._prev_packet_boxes: list[tuple[int, int, int, int]] = []
        self._prev_snap_sig: tuple = self._snap_signature(self.snapshot)
        self._had_demo = bool(self.snapshot.get("demo_mode"))
        self._had_coffee = OpenSpaceScene.is_coffee_break(self.snapshot)
        self._last_demo_step = -1
        self._tick_id: int | None = None
        self.start_time = time.monotonic()
        self._last_render_mono = 0.0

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
        # Event-driven runtime monitoring (STATE_PATH & EVENTS_PATH via Gio.FileMonitor, debounced ~80 ms)
        self._setup_runtime_monitor()
        # Event-driven Hyprland occlusion listener on .socket2.sock (15s fallback poll when disconnected)
        threading.Thread(target=self._socket2_loop, daemon=True).start()
        GLib.timeout_add_seconds(15, self._on_occlusion_fallback_poll)
        # Slow reconciliation poll (12s) forcing a fresh SQLite / /proc scan
        GLib.timeout_add_seconds(12, self._on_slow_poll)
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
        routing = usage.get("routing") if isinstance(usage.get("routing"), dict) else {}
        agents_sig = tuple(
            (aid, rec.get("status"), rec.get("task"), rec.get("source", "inferred"))
            for aid, rec in sorted((snap.get("agents") or {}).items())
        )
        return (
            bool(snap.get("demo_mode")),
            bool(snap.get("privacy_mode", False)),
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
            _pace_sig(usage.get("gemini_5h_pace")),
            _pace_sig(usage.get("gemini_7d_pace")),
            _pace_sig(usage.get("third_party_5h_pace")),
            _pace_sig(usage.get("third_party_7d_pace")),
            (
                str(routing.get("provider") or ""),
                bool(routing.get("available", False)),
                str(routing.get("reason") or ""),
            ) if routing else None,
            int(usage.get("subagent_calls", 0) or 0),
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
            cr.set_source_rgb(0.067, 0.043, 0.031)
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

    def _setup_runtime_monitor(self) -> None:
        try:
            ensure_runtime_dir()
            gdir = Gio.File.new_for_path(str(RUNTIME_DIR))
            flags = getattr(Gio.FileMonitorFlags, "WATCH_MOVES", Gio.FileMonitorFlags.NONE)
            mon = gdir.monitor_directory(flags, None)
            mon.set_rate_limit(50)
            mon.connect("changed", self._on_runtime_file_changed)
            self._dir_monitor = mon
        except Exception:
            self._dir_monitor = None

    def _on_runtime_file_changed(self, _monitor, file_obj, other_file, event_type) -> None:
        if event_type not in (
            Gio.FileMonitorEvent.CHANGED,
            Gio.FileMonitorEvent.CHANGES_DONE_HINT,
            Gio.FileMonitorEvent.CREATED,
            Gio.FileMonitorEvent.MOVED_IN,
            Gio.FileMonitorEvent.RENAMED,
            Gio.FileMonitorEvent.ATTRIBUTE_CHANGED,
        ):
            return
        names = self._watched_names
        hit = (file_obj is not None and file_obj.get_basename() in names) or (
            other_file is not None and other_file.get_basename() in names
        )
        if not hit:
            return
        if self._fs_debounce_id is not None:
            GLib.source_remove(self._fs_debounce_id)
        self._fs_debounce_id = GLib.timeout_add(80, self._flush_fs_refresh)

    def _flush_fs_refresh(self) -> bool:
        self._fs_debounce_id = None
        self._schedule_refresh(force_refresh=False)
        return False

    def _socket2_loop(self) -> None:
        while not self._stop_event.is_set():
            sock_path = _hypr_socket2_path()
            if sock_path is None or not sock_path.exists():
                self._sock2_connected = False
                self._stop_event.wait(3.0)
                continue
            sock: socket.socket | None = None
            try:
                sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
                sock.settimeout(2.0)
                sock.connect(str(sock_path))
                self._sock2_connected = True
                self._signal_occlusion_from_thread()
                buf = ""
                while not self._stop_event.is_set():
                    try:
                        chunk = sock.recv(4096)
                    except socket.timeout:
                        continue
                    if not chunk:
                        break
                    buf += chunk.decode("utf-8", errors="replace")
                    saw_occ = False
                    while "\n" in buf:
                        line, buf = buf.split("\n", 1)
                        ev_name = line.split(">>", 1)[0].strip()
                        if ev_name in _OCCLUSION_EVENTS:
                            saw_occ = True
                    if saw_occ:
                        self._signal_occlusion_from_thread()
            except OSError:
                pass
            finally:
                self._sock2_connected = False
                if sock is not None:
                    try:
                        sock.close()
                    except OSError:
                        pass
            if not self._stop_event.is_set():
                self._stop_event.wait(2.5)

    def _signal_occlusion_from_thread(self) -> None:
        if self._stop_event.is_set():
            return
        with self._occ_idle_lock:
            if self._occ_idle_queued:
                return
            self._occ_idle_queued = True
        GLib.idle_add(self._queue_occlusion_debounced)

    def _queue_occlusion_debounced(self) -> bool:
        with self._occ_idle_lock:
            self._occ_idle_queued = False
        if self._stop_event.is_set():
            return False
        if self._occ_debounce_id is not None:
            GLib.source_remove(self._occ_debounce_id)
        self._occ_debounce_id = GLib.timeout_add(50, self._flush_occlusion_check)
        return False

    def _flush_occlusion_check(self) -> bool:
        self._occ_debounce_id = None
        self._schedule_occlusion_check()
        return False

    def _on_occlusion_fallback_poll(self) -> bool:
        if not self._sock2_connected:
            self._schedule_occlusion_check()
        return True

    def _schedule_occlusion_check(self) -> None:
        if self._occ_inflight:
            self._occ_pending = True
            return
        self._occ_inflight = True

        def _worker() -> None:
            occ = self._check_occluded()
            GLib.idle_add(self._apply_occlusion, occ)

        threading.Thread(target=_worker, daemon=True).start()

    def _apply_occlusion(self, occ: bool) -> bool:
        self._occ_inflight = False
        if self._stop_event.is_set():
            return False
        was_occluded = self._occluded
        self._occluded = occ
        self._sync_tick_callback()
        if was_occluded and not occ:
            self._prev_packet_boxes.clear()
            self.area.queue_draw()
        if self._occ_pending:
            self._occ_pending = False
            self._schedule_occlusion_check()
        return False

    def _on_slow_poll(self) -> bool:
        if self._stop_event.is_set():
            return False
        self._schedule_refresh(force_refresh=True)
        return True

    def _schedule_refresh(self, force_refresh: bool = False) -> bool:
        if self._stop_event.is_set():
            return False
        if self._refresh_inflight:
            self._refresh_pending = True
            self._refresh_pending_force = self._refresh_pending_force or force_refresh
            return True
        self._refresh_inflight = True

        def _worker() -> None:
            snap = None
            try:
                if self._stop_event.is_set():
                    return
                snap = _collect_snapshot(force_refresh=force_refresh)
                if not self._stop_event.is_set():
                    _publish_waybar_cache(snap)
            except Exception:
                pass
            if not self._stop_event.is_set():
                GLib.idle_add(self._apply_refresh, snap)

        threading.Thread(target=_worker, daemon=True).start()
        return True

    def _schedule_quota_refresh(self) -> bool:
        if self._stop_event.is_set():
            return False
        with self._quota_refresh_lock:
            if self._quota_refresh_inflight:
                return True
            self._quota_refresh_inflight = True

        def _worker() -> None:
            try:
                if self._stop_event.is_set():
                    return
                try:
                    from core.telemetry import refresh_account_quota
                    refresh_account_quota(force=False)
                except Exception:
                    pass
                if self._stop_event.is_set():
                    return
                try:
                    from core.model_router import refresh_available_models
                    refresh_available_models(force=False)
                except Exception:
                    pass
            finally:
                with self._quota_refresh_lock:
                    self._quota_refresh_inflight = False

        try:
            threading.Thread(target=_worker, daemon=True).start()
        except Exception:
            with self._quota_refresh_lock:
                self._quota_refresh_inflight = False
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

    def _apply_refresh(self, snap: dict | None) -> bool:
        self._refresh_inflight = False
        if self._stop_event.is_set():
            return False
        if snap is not None:
            self.snapshot = snap
            sig = self._snap_signature(snap)
            demo_now = bool(snap.get("demo_mode"))
            coffee_now = OpenSpaceScene.is_coffee_break(snap)
            changed = (sig != self._prev_snap_sig) or (demo_now != self._had_demo) or (coffee_now != self._had_coffee)
            self._prev_snap_sig = sig
            self._had_demo = demo_now
            self._had_coffee = coffee_now
            if changed:
                if self._occluded:
                    fit, ox, oy, aw, ah = self._canvas_metrics(self.area)
                    self._queue_canvas_rect(fit, ox, oy, aw, ah, 0, 44, self.scene.width, 36)
                else:
                    self._prev_packet_boxes.clear()
                    self.area.queue_draw()
        if self._refresh_pending:
            next_force = self._refresh_pending_force
            self._refresh_pending = False
            self._refresh_pending_force = False
            self._schedule_refresh(force_refresh=next_force)
        return False

    def _packet_boxes_now(self, t: float) -> list[tuple[int, int, int, int]]:
        boxes: list[tuple[int, int, int, int]] = []
        if self.snapshot.get("demo_mode"):
            _ag, pkts, _ev = self.scene._demo.build_overlay(t)
        else:
            now = time.time()
            pkts = []
            for p in self.snapshot.get("packets", []) or []:
                if not isinstance(p, dict):
                    continue
                try:
                    ts = float(p.get("ts", now))
                except (TypeError, ValueError):
                    continue
                if not math.isfinite(ts):
                    continue
                prog = (now - ts) / 3.2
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
        now = time.monotonic()
        t = now - self.start_time

        pkt_boxes = self._packet_boxes_now(t)
        demo_on = bool(self.snapshot.get("demo_mode"))
        coffee_now = OpenSpaceScene.is_coffee_break(self.snapshot)
        if coffee_now != self._had_coffee:
            self._had_coffee = coffee_now
            self._prev_packet_boxes.clear()
            self.area.queue_draw()
        agents = self.snapshot.get("agents", {})
        has_active_agent = (not coffee_now) and (
            demo_on
            or bool(pkt_boxes)
            or any(
                rec.get("status") in ("working", "thinking", "reviewing") for rec in agents.values()
            )
        )
        on_bat = _is_on_battery()
        if has_active_agent:
            target_fps = 24.0 if on_bat else 30.0
        else:
            target_fps = 4.0 if on_bat else 10.0
        if (now - self._last_render_mono) < (1.0 / target_fps) * 0.92:
            return True
        self._last_render_mono = now

        fit, ox, oy, aw, ah = self._canvas_metrics(widget)

        # Erase previous packet rects and draw new packet rects (tight Wayland partial damage!)
        for bx, by, bw, bh in self._prev_packet_boxes:
            self._queue_canvas_rect(fit, ox, oy, aw, ah, bx, by, bw, bh)
        for bx, by, bw, bh in pkt_boxes:
            self._queue_canvas_rect(fit, ox, oy, aw, ah, bx, by, bw, bh)
        self._prev_packet_boxes = pkt_boxes

        for bx, by, bw, bh in self._small_animated_boxes():
            self._queue_canvas_rect(fit, ox, oy, aw, ah, bx, by, bw, bh)
        if coffee_now:
            bx, by, bw, bh = self.scene.lounge_dirty_rect()
            self._queue_canvas_rect(fit, ox, oy, aw, ah, bx, by, bw, bh)
        else:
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

    def stop(self) -> None:
        self._stop_event.set()
        if self._fs_debounce_id is not None:
            GLib.source_remove(self._fs_debounce_id)
            self._fs_debounce_id = None
        if self._occ_debounce_id is not None:
            GLib.source_remove(self._occ_debounce_id)
            self._occ_debounce_id = None
        if self._dir_monitor is not None:
            try:
                self._dir_monitor.cancel()
            except Exception:
                pass
            self._dir_monitor = None


def main() -> int:
    ensure_runtime_dir()
    pid_file = RUNTIME_DIR / "wallpaper.pid"
    pid_file.write_text(str(os.getpid()), encoding="utf-8")

    wallpaper = OpenSpaceWallpaper()
    stopped = False
    pending_shutdown = False

    def _shutdown() -> bool:
        nonlocal stopped
        if not stopped:
            stopped = True
            wallpaper.stop()
            pid_file.unlink(missing_ok=True)
            WAYBAR_CACHE_PATH.unlink(missing_ok=True)
            Gtk.main_quit()
        return False

    if GLibUnix is not None:
        GLibUnix.signal_add(GLib.PRIORITY_DEFAULT, signal.SIGTERM, _shutdown)
        GLibUnix.signal_add(GLib.PRIORITY_DEFAULT, signal.SIGINT, _shutdown)
    else:
        def _flag_shutdown(_signum, _frame) -> None:
            nonlocal pending_shutdown
            pending_shutdown = True

        def _poll_shutdown() -> bool:
            if pending_shutdown:
                return _shutdown()
            return True

        signal.signal(signal.SIGTERM, _flag_shutdown)
        signal.signal(signal.SIGINT, _flag_shutdown)
        GLib.timeout_add(150, _poll_shutdown)
    try:
        Gtk.main()
    finally:
        wallpaper.stop()
        pid_file.unlink(missing_ok=True)
        WAYBAR_CACHE_PATH.unlink(missing_ok=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
