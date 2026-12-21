#!/usr/bin/env python3
"""Catppuccin Mocha GTK3 + GtkLayerShell Control Center for AGY OpenSpace HQ."""

from __future__ import annotations

import argparse
import inspect
import json
import math
import os
import shlex
import shutil
import signal
import subprocess
import sys
import threading
import time
from pathlib import Path
from typing import Any, Callable

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import gi

gi.require_version("Gtk", "3.0")
gi.require_version("Gdk", "3.0")
gi.require_version("GtkLayerShell", "0.1")
from gi.repository import Gdk, GLib, Gtk, GtkLayerShell, Pango  # noqa: E402
import cairo  # noqa: E402

try:
    gi.require_version("GLibUnix", "2.0")
    from gi.repository import GLibUnix  # type: ignore  # noqa: E402
except (ImportError, ValueError):
    GLibUnix = None

import core.telemetry as _telemetry  # noqa: E402
try:
    import core.accounts as _accounts  # noqa: E402
except ImportError:
    _accounts = None
from core.model_router import format_routing_reason, refresh_available_models  # noqa: E402
from core.telemetry import (  # noqa: E402
    HEAVY_SIZE_MB,
    RUNTIME_DIR,
    close_conversation_process,
    collect_snapshot,
    compact_conversations,
    delete_conversation,
    ensure_runtime_dir,
    format_relative_time,
    format_tokens,
    load_roster,
    refresh_account_quota,
    update_state,
)
from ui.chat_view import ChatView  # noqa: E402

AGENTIC_BIN = ROOT / "bin" / "agentic"
_SNAP_HAS_FORCE_REFRESH = "force_refresh" in inspect.signature(_telemetry.collect_snapshot).parameters
_UPDATE_HAS_STRICT = "strict" in inspect.signature(update_state).parameters


def _collect_snapshot(force_refresh: bool = False) -> dict[str, Any]:
    if _SNAP_HAS_FORCE_REFRESH:
        return _telemetry.collect_snapshot(force_refresh=force_refresh)
    return _telemetry.collect_snapshot()


def _is_expected_pid(pid: int, needle: str) -> bool:
    fn = getattr(_telemetry, "is_expected_pid", None)
    if callable(fn):
        return bool(fn(pid, needle))
    if not isinstance(pid, int) or isinstance(pid, bool) or pid <= 0 or not needle:
        return False
    try:
        os.kill(pid, 0)
        cmdline = Path(f"/proc/{pid}/cmdline").read_bytes().replace(b"\x00", b" ").decode("utf-8", errors="replace")
        return needle in cmdline
    except OSError:
        return False


def _wallpaper_active() -> bool:
    try:
        pid = int((RUNTIME_DIR / "wallpaper.pid").read_text(encoding="utf-8").strip())
    except (OSError, ValueError):
        return False
    return _is_expected_pid(pid, "openspace_wallpaper.py")

CSS = b"""
window {
    background-color: transparent;
    color: #cdd6f4;
    font-family: "JetBrainsMono Nerd Font", "FiraCode Nerd Font", sans-serif;
    font-size: 12.5px;
}

.hq-shell {
    background-color: rgba(24, 24, 37, 0.96);
    border: 1px solid rgba(137, 180, 250, 0.38);
    border-radius: 16px;
}

.hq-header {
    padding: 12px 14px 8px 14px;
    border-bottom: 1px solid rgba(69, 71, 90, 0.55);
}

.hq-title {
    font-size: 15px;
    font-weight: bold;
    color: #cba6f7;
}

.hq-subtitle {
    font-size: 11px;
    color: #a6adc8;
}

.hq-tabs {
    padding: 6px 10px;
    background-color: rgba(17, 17, 27, 0.45);
    border-bottom: 1px solid rgba(69, 71, 90, 0.45);
}

button.tab-btn {
    background-image: none;
    background-color: transparent;
    color: #a6adc8;
    border: 1px solid transparent;
    border-radius: 99px;
    padding: 5px 9px;
    font-weight: 600;
    font-size: 11px;
    box-shadow: none;
}

button.tab-btn:hover {
    background-color: rgba(69, 71, 90, 0.45);
    color: #cdd6f4;
}

button.tab-btn.selected {
    background-color: rgba(203, 166, 247, 0.22);
    color: #cba6f7;
    border-color: rgba(203, 166, 247, 0.55);
}

button.pill-btn {
    background-image: none;
    background-color: rgba(49, 50, 68, 0.9);
    color: #cdd6f4;
    border: 1px solid rgba(88, 91, 112, 0.6);
    border-radius: 99px;
    padding: 4px 10px;
    font-size: 11px;
    font-weight: 600;
    box-shadow: none;
}

button.pill-btn:hover {
    background-color: rgba(69, 71, 90, 0.95);
}

button.pill-primary {
    background-color: rgba(137, 180, 250, 0.22);
    color: #89b4fa;
    border-color: rgba(137, 180, 250, 0.55);
}

button.pill-primary:hover {
    background-color: #89b4fa;
    color: #11111b;
}

button.pill-teal {
    background-color: rgba(148, 226, 213, 0.16);
    color: #94e2d5;
    border-color: rgba(148, 226, 213, 0.45);
}

button.pill-teal:hover {
    background-color: #94e2d5;
    color: #11111b;
}

button.pill-danger {
    background-color: rgba(243, 139, 168, 0.14);
    color: #f38ba8;
    border-color: rgba(243, 139, 168, 0.45);
}

button.pill-danger:hover {
    background-color: #f38ba8;
    color: #11111b;
}

button.pill-active-toggle {
    background-color: rgba(166, 227, 161, 0.22);
    color: #a6e3a1;
    border-color: rgba(166, 227, 161, 0.6);
}

entry {
    background-color: rgba(17, 17, 27, 0.85);
    color: #cdd6f4;
    border: 1px solid rgba(69, 71, 90, 0.8);
    border-radius: 10px;
    padding: 6px 10px;
    caret-color: #89b4fa;
}

entry:focus {
    border-color: #89b4fa;
}

.card {
    background-color: rgba(30, 30, 46, 0.88);
    border: 1px solid rgba(69, 71, 90, 0.55);
    border-radius: 12px;
    padding: 9px 11px;
    margin-bottom: 7px;
}

.card-active {
    border-color: rgba(166, 227, 161, 0.65);
    background-color: rgba(28, 38, 36, 0.9);
}

.card-heavy {
    border-color: rgba(250, 179, 135, 0.5);
}

.card-title {
    font-weight: bold;
    font-size: 12.5px;
    color: #cdd6f4;
}

.card-meta {
    font-size: 10.5px;
    color: #a6adc8;
}

.badge {
    font-size: 10px;
    font-weight: bold;
    border-radius: 99px;
    padding: 1px 7px;
    background-color: rgba(69, 71, 90, 0.55);
    color: #cdd6f4;
}

.badge-green { background-color: rgba(166, 227, 161, 0.2); color: #a6e3a1; }
.badge-yellow { background-color: rgba(249, 226, 175, 0.2); color: #f9e2af; }
.badge-peach { background-color: rgba(250, 179, 135, 0.22); color: #fab387; }
.badge-red { background-color: rgba(243, 139, 168, 0.2); color: #f38ba8; }
.badge-blue { background-color: rgba(137, 180, 250, 0.2); color: #89b4fa; }
.badge-teal { background-color: rgba(148, 226, 213, 0.2); color: #94e2d5; }
.badge-mauve { background-color: rgba(203, 166, 247, 0.22); color: #cba6f7; }

.section-title {
    font-weight: bold;
    font-size: 12px;
    color: #89b4fa;
    margin-top: 6px;
    margin-bottom: 4px;
}

.footer {
    padding: 7px 14px;
    border-top: 1px solid rgba(69, 71, 90, 0.5);
    background-color: rgba(17, 17, 27, 0.55);
    font-size: 10.5px;
    color: #a6adc8;
}

progressbar trough {
    background-color: rgba(49, 50, 68, 0.95);
    border-radius: 99px;
    min-height: 10px;
}

progressbar progress {
    background-color: #94e2d5;
    border-radius: 99px;
    min-height: 10px;
}

scrollbar slider {
    background-color: rgba(88, 91, 112, 0.6);
    border-radius: 99px;
    min-width: 6px;
}

.chat-header {
    padding: 6px 8px;
    background-color: rgba(30, 30, 46, 0.72);
    border: 1px solid rgba(69, 71, 90, 0.5);
    border-radius: 12px;
}

.chat-combo button {
    background-image: none;
    background-color: rgba(49, 50, 68, 0.9);
    color: #cba6f7;
    border: 1px solid rgba(203, 166, 247, 0.4);
    border-radius: 99px;
    padding: 3px 10px;
    font-size: 11px;
    font-weight: bold;
}

.chat-combo-compact button {
    padding: 2px 8px;
    font-size: 10.5px;
}

.chat-combo button:disabled,
.chat-combo:disabled button,
.chat-combo:disabled button * {
    background-color: rgba(30, 30, 46, 0.55);
    color: #6c7086;
    border-color: rgba(69, 71, 90, 0.42);
    opacity: 0.58;
}

.bubble-user {
    background-color: rgba(137, 180, 250, 0.22);
    border: 1px solid rgba(137, 180, 250, 0.48);
    border-radius: 14px 14px 4px 14px;
    padding: 8px 12px;
    color: #cdd6f4;
}

.bubble-agent {
    background-color: rgba(30, 30, 46, 0.94);
    border: 1px solid rgba(203, 166, 247, 0.32);
    border-radius: 14px 14px 14px 4px;
    padding: 8px 12px;
    color: #cdd6f4;
}

.bubble-error {
    background-color: rgba(243, 139, 168, 0.16);
    border: 1px solid rgba(243, 139, 168, 0.5);
    border-radius: 10px;
    padding: 7px 11px;
    color: #f38ba8;
}

.bubble-header {
    font-size: 10.5px;
    font-weight: bold;
    color: #cba6f7;
}

.bubble-tool {
    font-size: 10px;
    color: #94e2d5;
    background-color: rgba(148, 226, 213, 0.1);
    border-radius: 99px;
    padding: 2px 9px;
}

.bubble-tool-wrap {
    border-radius: 10px;
    padding: 5px 10px;
}

.chat-tabs-bar {
    padding: 2px 0;
}

.chat-tab {
    background-color: rgba(24, 24, 37, 0.85);
    border: 1px solid rgba(69, 71, 90, 0.65);
    border-radius: 9px;
    padding: 1px 4px;
}

.chat-tab-active {
    background-color: rgba(137, 180, 250, 0.22);
    border-color: rgba(137, 180, 250, 0.72);
}

.chat-tab-running {
    border-color: rgba(249, 226, 175, 0.75);
}

.chat-tab-unread {
    border-color: rgba(166, 227, 161, 0.8);
}

.chat-tab-btn {
    background-color: transparent;
    border: none;
    color: #cdd6f4;
    font-size: 10.5px;
    font-weight: bold;
    padding: 2px 5px;
}

.chat-tab-close {
    background-color: transparent;
    border: none;
    color: #a6adc8;
    font-weight: bold;
    padding: 0 3px;
    min-width: 14px;
    min-height: 14px;
}

.chat-tab-close:hover {
    color: #f38ba8;
    background-color: rgba(243, 139, 168, 0.18);
    border-radius: 4px;
}

.attach-bar {
    padding: 4px 6px;
    background-color: rgba(24, 24, 37, 0.78);
    border: 1px solid rgba(137, 180, 250, 0.28);
    border-radius: 10px;
}

.attach-chip {
    background-color: rgba(49, 50, 68, 0.92);
    border: 1px solid rgba(148, 226, 213, 0.35);
    border-radius: 8px;
    padding: 3px 6px;
    color: #cdd6f4;
    font-size: 10.5px;
}

.attach-chip-msg {
    background-color: rgba(17, 17, 27, 0.55);
    border: 1px solid rgba(137, 180, 250, 0.35);
    border-radius: 6px;
    padding: 2px 6px;
    color: #89dceb;
    font-size: 10px;
}

.attach-remove {
    background-color: transparent;
    border: none;
    color: #f38ba8;
    font-weight: bold;
    padding: 0 4px;
    min-width: 16px;
    min-height: 16px;
}

.attach-remove:hover {
    background-color: rgba(243, 139, 168, 0.22);
    border-radius: 4px;
}

.chat-composer {
    padding: 6px;
    background-color: rgba(17, 17, 27, 0.65);
    border: 1px solid rgba(69, 71, 90, 0.65);
    border-radius: 12px;
}

.chat-input,
.chat-input text {
    background-color: transparent;
    color: #cdd6f4;
    caret-color: #89b4fa;
    font-size: 12.5px;
}

.chat-hint {
    font-size: 9.8px;
    color: #6c7086;
    padding-left: 4px;
}

switch {
    background-color: rgba(49, 50, 68, 0.95);
    border: 1px solid rgba(88, 91, 112, 0.65);
    border-radius: 99px;
}

switch:checked {
    background-color: rgba(166, 227, 161, 0.35);
    border-color: rgba(166, 227, 161, 0.75);
}

switch slider {
    background-color: #cdd6f4;
    border-radius: 99px;
}

dialog.rename-dialog {
    background-color: rgba(24, 24, 37, 0.98);
    color: #cdd6f4;
    border: 1px solid rgba(137, 180, 250, 0.48);
    border-radius: 14px;
}

dialog.rename-dialog .dialog-vbox {
    padding: 12px 14px 8px 14px;
}

dialog.rename-dialog .dialog-action-area {
    padding: 4px 14px 12px 14px;
}

.dialog-error {
    color: #f38ba8;
    font-size: 11px;
}

.account-warn {
    color: #fab387;
    font-size: 11px;
}
"""


def make_label(text: str, css_class: str = "", xalign: float = 0.0, wrap: bool = False, ellipsize: bool = False) -> Gtk.Label:
    lbl = Gtk.Label(label=text)
    lbl.set_xalign(xalign)
    if wrap:
        lbl.set_line_wrap(True)
        lbl.set_max_width_chars(62)
    if ellipsize:
        lbl.set_ellipsize(Pango.EllipsizeMode.END)
    if css_class:
        for cls in css_class.split():
            lbl.get_style_context().add_class(cls)
    return lbl


def make_button(text: str, css_class: str = "pill-btn", on_click=None) -> Gtk.Button:
    btn = Gtk.Button(label=text)
    for cls in css_class.split():
        btn.get_style_context().add_class(cls)
    if on_click:
        btn.connect("clicked", on_click)
    return btn


class ControlPanel:
    def __init__(
        self,
        initial_tab: str = "conversations",
        selected_agent: str | None = None,
        initial_conv_id: str | None = None,
        initial_prompt: str | None = None,
        initial_model: str | None = None,
        on_quit: Callable[[], Any] | None = None,
    ) -> None:
        self.roster = load_roster()
        self.agents_by_id = {a["id"]: a for a in self.roster["agents"]}
        self.rooms_by_id = {r["id"]: r for r in self.roster["rooms"]}
        self.snapshot = collect_snapshot()
        self.current_tab = initial_tab
        self.selected_agent = selected_agent
        self.conv_filter = "all"
        self.search_text = ""
        self._search_timer: int | None = None
        self._refresh_inflight = False
        self._pending_conv_refresh = False
        self._pending_conv_force_refresh = False
        self._deferred_conv_rebuild = False
        self._deferred_context_rebuild = False
        self._deferred_accounts_rebuild = False
        self._privacy_toggled_gen = 0
        self._is_shut_down = False
        self.confirm_delete_id: str | None = None
        self._rename_dialog: Gtk.Dialog | None = None
        self._quit_dialog: Gtk.Dialog | None = None
        self._account_dialog: Gtk.Dialog | None = None
        self._on_quit_cb = on_quit
        self.status_msg = "Prêt • Échap masque sans stopper la tâche"
        self._quota_refresh_inflight = False
        self._quota_refresh_pending_force = False
        self._account_switch_inflight = False
        self._account_switch_thread: threading.Thread | None = None
        self._accounts_info: dict[str, Any] | None = None
        self._account_active_id = ""
        self._account_action_buttons: list[tuple[Gtk.Button, bool]] = []

        provider = Gtk.CssProvider()
        provider.load_from_data(CSS)
        Gtk.StyleContext.add_provider_for_screen(
            Gdk.Screen.get_default(), provider, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION
        )

        self.window = Gtk.Window(type=Gtk.WindowType.TOPLEVEL)
        self.window.set_title("AGY OpenSpace Control Center")
        self.window.set_decorated(False)
        self.window.set_app_paintable(True)
        screen = self.window.get_screen()
        rgba_visual = screen.get_rgba_visual() if screen else None
        if rgba_visual is not None:
            self.window.set_visual(rgba_visual)
        self.window.connect("draw", self._on_window_clear)
        self.window.set_default_size(660, 760)
        self.window.set_size_request(660, 760)

        GtkLayerShell.init_for_window(self.window)
        GtkLayerShell.set_layer(self.window, GtkLayerShell.Layer.OVERLAY)
        GtkLayerShell.set_namespace(self.window, "agy-panel")
        GtkLayerShell.set_keyboard_mode(self.window, GtkLayerShell.KeyboardMode.ON_DEMAND)
        GtkLayerShell.set_anchor(self.window, GtkLayerShell.Edge.TOP, True)
        GtkLayerShell.set_anchor(self.window, GtkLayerShell.Edge.RIGHT, True)
        GtkLayerShell.set_margin(self.window, GtkLayerShell.Edge.TOP, 10)
        GtkLayerShell.set_margin(self.window, GtkLayerShell.Edge.RIGHT, 12)

        self.window.connect("key-press-event", self._on_key_press)
        self.window.connect("delete-event", self._on_delete_event)
        self.window.connect("destroy", lambda *_: Gtk.main_quit())

        root_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=0)
        root_box.get_style_context().add_class("hq-shell")
        self.window.add(root_box)

        # Header
        header = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        header.get_style_context().add_class("hq-header")
        title_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=1)
        title_box.pack_start(make_label("󰚩  AGY OpenSpace HQ", "hq-title"), False, False, 0)
        self.subtitle_lbl = make_label("", "hq-subtitle")
        title_box.pack_start(self.subtitle_lbl, False, False, 0)
        header.pack_start(title_box, True, True, 0)

        header.pack_start(
            make_button("󰐕  Nouveau CEO", "pill-btn pill-primary", self._on_new_ceo),
            False,
            False,
            0,
        )
        hide_btn = make_button("󰅖", "pill-btn", lambda *_: self._hide_panel())
        hide_btn.set_tooltip_text("Masquer sans arrêter les tâches (Échap)")
        header.pack_start(hide_btn, False, False, 0)
        quit_btn = make_button("󰐥", "pill-btn pill-danger", lambda *_: self._on_quit())
        quit_btn.set_tooltip_text("Quitter le panneau (agentic panel --quit)")
        header.pack_start(quit_btn, False, False, 0)
        root_box.pack_start(header, False, False, 0)

        # Tabs
        tabs_bar = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=4)
        tabs_bar.get_style_context().add_class("hq-tabs")
        self.tab_buttons: dict[str, Gtk.Button] = {}
        for tid, label in [
            ("chat", "󰒊  Discussion"),
            ("conversations", "󰭹  Historique"),
            ("agents", "󰚩  Bureaux"),
            ("context", "󰘚  Contexte"),
            ("accounts", "󰀄  Comptes"),
            ("events", "󰋚  Journal"),
        ]:
            btn = make_button(label, "tab-btn", lambda _b, key=tid: self._switch_tab(key))
            self.tab_buttons[tid] = btn
            tabs_bar.pack_start(btn, False, False, 0)
        root_box.pack_start(tabs_bar, False, False, 0)

        # Stack keeps the live ChatView mounted across tab switches (never interrupts streaming!)
        self.stack = Gtk.Stack()
        self.stack.set_transition_type(Gtk.StackTransitionType.NONE)

        self.chat_view = ChatView(
            self.roster,
            on_status=self._set_status,
            on_conversation_changed=self._on_chat_conversation_changed,
            on_refresh_routing=lambda: self._refresh_quota_async(force=False),
        )
        self.chat_view.set_margin_top(8)
        self.chat_view.set_margin_bottom(8)
        self.chat_view.set_margin_start(12)
        self.chat_view.set_margin_end(12)
        self.stack.add_named(self.chat_view, "chat")

        # Main dynamic content inside scroll
        self.scroll = Gtk.ScrolledWindow()
        self.scroll.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        self.content_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        self.content_box.set_margin_top(10)
        self.content_box.set_margin_bottom(10)
        self.content_box.set_margin_start(12)
        self.content_box.set_margin_end(12)
        self.scroll.add(self.content_box)
        self.stack.add_named(self.scroll, "pages")
        root_box.pack_start(self.stack, True, True, 0)

        # Footer
        footer = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        footer.get_style_context().add_class("footer")
        self.footer_lbl = make_label(self.status_msg, "", ellipsize=True)
        footer.pack_start(self.footer_lbl, True, True, 0)
        footer.pack_start(make_button("↻", "pill-btn", lambda *_: self._refresh(force_rebuild=True)), False, False, 0)
        root_box.pack_start(footer, False, False, 0)

        self._render_header()
        self._update_tab_styles()
        self._rebuild_content()
        self.window.show_all()

        explicit_model = str(initial_model).strip().lower() or None if initial_model is not None else None
        if initial_conv_id:
            conv = next((c for c in self.snapshot["conversations"] if c["id"] == initial_conv_id), None)
            self.chat_view.open_conversation(
                initial_conv_id,
                title=conv["title"] if conv else initial_conv_id[:8],
                agent_id=(conv.get("agent_id") or selected_agent or "ceo") if conv else (selected_agent or "ceo"),
                model=explicit_model,
            )
            if initial_prompt:
                self.chat_view.send_prompt(initial_prompt)
        elif initial_tab == "chat":
            self.chat_view.start_new(selected_agent or "ceo", initial_prompt=initial_prompt, model=explicit_model)
        elif explicit_model is not None:
            self.chat_view.set_selected_model(explicit_model)

        GLib.timeout_add(3000, self._periodic_refresh)
        self._refresh_quota_async(force=False)
        self._trigger_async_refresh(rebuild_conversations=False)

    def _on_window_clear(self, _widget: Gtk.Widget, cr: cairo.Context) -> bool:
        cr.save()
        cr.set_operator(cairo.OPERATOR_SOURCE)
        cr.set_source_rgba(0, 0, 0, 0)
        cr.paint()
        cr.restore()
        return False

    def _on_delete_event(self, _widget: Gtk.Widget, _event: Gdk.Event) -> bool:
        self._hide_panel()
        return True

    def _close_dialogs(self) -> None:
        for attr in ("_rename_dialog", "_quit_dialog", "_account_dialog"):
            dlg = getattr(self, attr, None)
            if dlg is not None:
                setattr(self, attr, None)
                dlg.destroy()

    def _hide_panel(self) -> None:
        self._close_dialogs()
        self.window.hide()
        n_run = self.chat_view.running_count()
        if n_run > 0:
            self._set_status(f"{n_run} tâche(s) active(s) en arrière-plan • Super+A pour rouvrir")

    def _execute_quit(self) -> None:
        self._close_dialogs()
        if self._on_quit_cb is not None:
            self._on_quit_cb()
        else:
            if not self._is_shut_down:
                self._is_shut_down = True
                self.chat_view.shutdown()
                self.join_background_threads(timeout=5.0)
            Gtk.main_quit()

    def join_background_threads(self, timeout: float = 5.0) -> None:
        t = self._account_switch_thread
        if t is not None and t.is_alive():
            t.join(timeout=timeout)
        if self._account_switch_thread is t and (t is None or not t.is_alive()):
            self._account_switch_thread = None

    def _on_quit(self) -> None:
        n_run = self.chat_view.running_count()
        if n_run <= 0:
            self._execute_quit()
            return
        if self._quit_dialog is not None:
            self._quit_dialog.present()
            return
        dialog = Gtk.Dialog(
            title="Quitter AGY OpenSpace HQ",
            transient_for=self.window,
            flags=Gtk.DialogFlags.MODAL,
            destroy_with_parent=True,
        )
        dialog.set_decorated(False)
        dialog.set_resizable(False)
        dialog.set_default_size(380, -1)
        dialog.set_position(Gtk.WindowPosition.CENTER_ON_PARENT)
        dialog.set_border_width(0)
        dialog.set_app_paintable(True)
        screen = dialog.get_screen()
        rgba_visual = screen.get_rgba_visual() if screen else None
        if rgba_visual is not None:
            dialog.set_visual(rgba_visual)
        dialog.connect("draw", self._on_window_clear)
        dialog.get_style_context().add_class("rename-dialog")
        self._quit_dialog = dialog

        def _on_destroy(_w: Gtk.Widget) -> None:
            if self._quit_dialog is dialog:
                self._quit_dialog = None

        dialog.connect("destroy", _on_destroy)

        content = dialog.get_content_area()
        content.set_spacing(8)
        content.set_margin_top(14)
        content.set_margin_bottom(10)
        content.set_margin_start(14)
        content.set_margin_end(14)
        content.pack_start(make_label("Quitter complètement le panneau ?", "section-title"), False, False, 0)
        content.pack_start(
            make_label(
                f"{n_run} tâche(s) en cours sera/seront interrompue(s) (agentic panel --quit).",
                "card-meta",
                wrap=True,
            ),
            False,
            False,
            0,
        )

        cancel_btn = dialog.add_button("Annuler", Gtk.ResponseType.CANCEL)
        quit_btn = dialog.add_button("Quitter", Gtk.ResponseType.OK)
        cancel_btn.get_style_context().add_class("pill-btn")
        quit_btn.get_style_context().add_class("pill-btn")
        quit_btn.get_style_context().add_class("pill-danger")
        dialog.set_default_response(Gtk.ResponseType.CANCEL)

        def _on_response(_dlg: Gtk.Dialog, resp_id: int) -> None:
            dialog.destroy()
            if resp_id == Gtk.ResponseType.OK:
                self._execute_quit()

        dialog.connect("response", _on_response)
        dialog.show_all()

    def _show_panel(self) -> None:
        self.window.show_all()
        self.window.present()
        self._refresh(force_rebuild=(self.current_tab != "chat"))

    def apply_ipc_command(self, payload: dict[str, Any]) -> None:
        action = str(payload.get("action") or "toggle")
        if action == "toggle":
            if self.window.get_visible():
                self._hide_panel()
            else:
                self._show_panel()
            return
        if action == "show":
            tab = payload.get("tab") or self.current_tab
            aid = payload.get("agent")
            cid = payload.get("conv")
            prompt = payload.get("prompt")
            raw_model = payload.get("model")
            explicit_model = str(raw_model).strip().lower() or None if raw_model is not None else None
            self._show_panel()
            if cid or aid or prompt or explicit_model is not None:
                self.current_tab = "chat"
                self._update_tab_styles()
                self.stack.set_visible_child_name("chat")
                if cid:
                    conv = next((c for c in self.snapshot["conversations"] if c["id"] == cid), None)
                    self.chat_view.open_conversation(
                        cid,
                        title=conv["title"] if conv else cid[:8],
                        agent_id=(conv.get("agent_id") or aid or "ceo") if conv else (aid or "ceo"),
                        model=explicit_model,
                    )
                    if prompt:
                        self.chat_view.send_prompt(prompt)
                elif aid or prompt:
                    self.chat_view.start_new(aid or "ceo", initial_prompt=prompt, model=explicit_model)
                elif explicit_model is not None:
                    self.chat_view.set_selected_model(explicit_model)
                return
            if tab in self.tab_buttons:
                self._switch_tab(str(tab))

    def _on_key_press(self, _widget: Gtk.Widget, event: Gdk.EventKey) -> bool:
        if event.keyval == Gdk.KEY_Escape:
            self._hide_panel()
            return True
        return False

    def _set_status(self, msg: str) -> None:
        self.status_msg = msg
        self.footer_lbl.set_text(msg)

    def _render_header(self) -> None:
        s = self.snapshot
        ctx = s["context"]
        mode = "Simulation" if s.get("demo_mode") else "Direct"
        self.subtitle_lbl.set_text(
            f"{s['active_conversation_count']} active(s) / {s['conversation_count']} conv. • "
            f"{s['total_size_mb']} MB • Contexte : {ctx['health_label']} • {mode}"
        )

    def _update_tab_styles(self) -> None:
        for tid, btn in self.tab_buttons.items():
            ctx = btn.get_style_context()
            if tid == self.current_tab:
                ctx.add_class("selected")
            else:
                ctx.remove_class("selected")

    def _switch_tab(self, tab_id: str) -> None:
        self.current_tab = tab_id
        self.confirm_delete_id = None
        self._update_tab_styles()
        self._rebuild_content()
        if tab_id == "accounts" and self._accounts_info is None:
            self._trigger_async_refresh()

    def _clear_content(self) -> None:
        self._account_action_buttons = []
        for child in self.content_box.get_children():
            self.content_box.remove(child)

    def _rebuild_content(self) -> None:
        if self.current_tab == "chat":
            self.stack.set_visible_child_name("chat")
            return
        self.stack.set_visible_child_name("pages")
        self._clear_content()
        if self.current_tab == "conversations":
            self._build_conversations_tab()
        elif self.current_tab == "agents":
            self._build_agents_tab()
        elif self.current_tab == "context":
            self._build_context_tab()
        elif self.current_tab == "accounts":
            self._build_accounts_tab()
        else:
            self._build_events_tab()
        self.content_box.show_all()

    def _refresh(self, force_rebuild: bool = False, force_refresh: bool = False) -> None:
        self.snapshot = _collect_snapshot(force_refresh=force_refresh)
        self._render_header()
        if force_rebuild:
            self._rebuild_content()

    def _fetch_accounts_info(self, check_server: bool = False) -> dict[str, Any]:
        if _accounts is None or not callable(getattr(_accounts, "list_accounts", None)):
            return {
                "slots": [],
                "active_account_id": "",
                "keyring_active": False,
                "server_active": None,
                "pending_restore_files": [],
                "blocking_agy_count": 0,
                "error": "Module multi-comptes indisponible.",
            }
        try:
            fn = _accounts.list_accounts
            if check_server:
                try:
                    params = inspect.signature(fn).parameters
                    has_kw = "include_server_status" in params or any(
                        p.kind == inspect.Parameter.VAR_KEYWORD for p in params.values()
                    )
                except (TypeError, ValueError):
                    has_kw = False
                if has_kw:
                    try:
                        info = fn(include_server_status=True)
                    except TypeError as exc:
                        if "include_server_status" in str(exc):
                            info = fn()
                        else:
                            raise
                else:
                    info = fn()
            else:
                info = fn()
            if isinstance(info, dict):
                return info
            return {
                "slots": [],
                "active_account_id": "",
                "keyring_active": False,
                "server_active": None,
                "pending_restore_files": [],
                "blocking_agy_count": 0,
                "error": "Réponse list_accounts invalide.",
            }
        except Exception as exc:
            return {
                "slots": [],
                "active_account_id": "",
                "keyring_active": False,
                "server_active": None,
                "pending_restore_files": [],
                "blocking_agy_count": 0,
                "error": f"Comptes indisponibles : {exc}",
            }

    def _periodic_refresh(self) -> bool:
        if not self.window.get_visible() or self._refresh_inflight:
            return True
        self._refresh_inflight = True
        check_server = self.current_tab == "accounts"
        req_privacy_gen = self._privacy_toggled_gen

        def _worker() -> None:
            snap = None
            try:
                snap = collect_snapshot()
            except Exception:
                pass
            acct_info = self._fetch_accounts_info(check_server=check_server)
            GLib.idle_add(self._apply_periodic_refresh, snap, acct_info, req_privacy_gen)

        threading.Thread(target=_worker, daemon=True).start()
        return True

    def _trigger_async_refresh(self, rebuild_conversations: bool = False) -> None:
        self._refresh_async(force_rebuild=False, force_refresh=False, rebuild_conversations=rebuild_conversations)

    def _refresh_async(
        self,
        force_rebuild: bool = False,
        force_refresh: bool = False,
        rebuild_conversations: bool = False,
    ) -> None:
        if rebuild_conversations:
            self._deferred_conv_rebuild = True
        if force_rebuild:
            self._deferred_context_rebuild = True
            self._deferred_accounts_rebuild = True
            self._deferred_conv_rebuild = True
        if self._refresh_inflight:
            self._pending_conv_refresh = True
            if force_refresh:
                self._pending_conv_force_refresh = True
            return
        self._refresh_inflight = True
        check_server = self.current_tab == "accounts"
        req_privacy_gen = self._privacy_toggled_gen

        def _worker() -> None:
            snap = None
            try:
                snap = _collect_snapshot(force_refresh=force_refresh)
            except Exception:
                pass
            acct_info = self._fetch_accounts_info(check_server=check_server)
            GLib.idle_add(self._apply_periodic_refresh, snap, acct_info, req_privacy_gen)

        threading.Thread(target=_worker, daemon=True).start()

    def _apply_periodic_refresh(
        self,
        snap: dict[str, Any] | None,
        acct_info: dict[str, Any] | None = None,
        privacy_gen: int | None = None,
    ) -> bool:
        self._refresh_inflight = False
        stale_privacy = privacy_gen is not None and privacy_gen != self._privacy_toggled_gen
        if not stale_privacy:
            if snap is not None:
                self.snapshot = snap
                self._render_header()
            if acct_info is not None:
                self._accounts_info = acct_info
            focus = self.window.get_focus()
            if not isinstance(focus, Gtk.Entry):
                if self.current_tab == "context":
                    self._deferred_context_rebuild = False
                    self._rebuild_content()
                elif self.current_tab == "accounts":
                    if self._account_dialog is None:
                        self._deferred_accounts_rebuild = False
                        self._rebuild_content()
                elif self.current_tab == "events":
                    self._rebuild_content()
                elif self.current_tab == "conversations" and self._deferred_conv_rebuild:
                    self._deferred_conv_rebuild = False
                    self._rebuild_content()
        elif self.window.get_visible():
            self._pending_conv_refresh = True
        if self._pending_conv_refresh and self.window.get_visible():
            next_force_refresh = self._pending_conv_force_refresh
            self._pending_conv_refresh = False
            self._pending_conv_force_refresh = False
            self._refresh_async(
                force_rebuild=False,
                force_refresh=next_force_refresh,
                rebuild_conversations=False,
            )
        return False

    def _run_bg(self, fn, on_done) -> None:
        def _worker() -> None:
            res = fn()
            GLib.idle_add(on_done, res)
        threading.Thread(target=_worker, daemon=True).start()

    # ─── TAB 1 : CONVERSATIONS ──────────────────────────────────────────────
    def _build_conversations_tab(self) -> None:
        # Search bar
        search = Gtk.SearchEntry()
        search.set_placeholder_text("Rechercher une conversation (titre, ID, agent)…")
        search.set_text(self.search_text)
        search.connect("search-changed", self._on_search_changed)
        self.content_box.pack_start(search, False, False, 0)

        # Filter pills
        fbox = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        s = self.snapshot
        for fid, lbl in [
            ("all", f"Toutes ({s['conversation_count']})"),
            ("active", f"Actives ({s['active_conversation_count']})"),
            ("idle", "En veille"),
            ("heavy", f"Lourdes ({s['heavy_count']})"),
        ]:
            cls = "pill-btn pill-primary" if self.conv_filter == fid else "pill-btn"
            fbox.pack_start(make_button(lbl, cls, lambda _b, key=fid: self._set_filter(key)), False, False, 0)
        self.content_box.pack_start(fbox, False, False, 2)

        q = self.search_text.strip().lower()
        convs = []
        for c in s["conversations"]:
            if self.conv_filter == "active" and not c["is_active"]:
                continue
            if self.conv_filter == "idle" and c["is_active"]:
                continue
            if self.conv_filter == "heavy" and c["size_mb"] < HEAVY_SIZE_MB:
                continue
            if q and q not in c["title"].lower() and q not in c["id"].lower() and q not in c["agent_id"].lower():
                continue
            convs.append(c)

        if not convs:
            self.content_box.pack_start(
                make_label("Aucune conversation ne correspond à ce filtre.", "card-meta", xalign=0.5),
                False,
                False,
                20,
            )
            return

        for c in convs:
            self.content_box.pack_start(self._build_conv_card(c), False, False, 0)

    def _build_conv_card(self, c: dict[str, Any]) -> Gtk.Widget:
        card = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=5)
        ctx = card.get_style_context()
        ctx.add_class("card")
        if c["is_active"]:
            ctx.add_class("card-active")
        elif c["size_mb"] >= HEAVY_SIZE_MB:
            ctx.add_class("card-heavy")

        top = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        dot = "●" if c["is_active"] else ("⚠" if c["size_mb"] >= HEAVY_SIZE_MB else "○")
        dot_cls = "badge badge-green" if c["is_active"] else ("badge badge-peach" if c["size_mb"] >= HEAVY_SIZE_MB else "badge")
        top.pack_start(make_label(dot, dot_cls), False, False, 0)
        privacy_on = bool(self.snapshot.get("privacy_mode", False))
        is_custom = bool(c.get("is_custom_title", False))
        orig_title = "" if privacy_on else str(c.get("original_title") or c.get("title") or "")
        title_lbl = make_label(c["title"], "card-title", ellipsize=True)
        if is_custom and not privacy_on and orig_title:
            title_lbl.set_tooltip_text(f"Titre d'origine : {orig_title}")
        top.pack_start(title_lbl, True, True, 0)
        if is_custom:
            custom_badge = make_label("perso", "badge badge-mauve")
            if not privacy_on and orig_title:
                custom_badge.set_tooltip_text(f"Titre personnalisé • Origine : {orig_title}")
            else:
                custom_badge.set_tooltip_text("Titre personnalisé")
            top.pack_start(custom_badge, False, False, 0)
        top.pack_start(make_label(f"{c['size_mb']:.1f} MB", "badge badge-yellow" if c["size_mb"] >= 25 else "badge"), False, False, 0)
        card.pack_start(top, False, False, 0)

        meta_parts = [c["modified_rel"], f"{c['step_count']} étapes", f"ID {c['id'][:8]}"]
        if c["agent_id"]:
            meta_parts.append(f"Agent: {c['agent_id']}")
        if c["is_active"]:
            meta_parts.append("En cours")
        card.pack_start(make_label("  •  ".join(meta_parts), "card-meta", ellipsize=True), False, False, 0)

        actions = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        is_live_here = self.chat_view.is_conv_running(c["id"])
        resume_lbl = "󰒊  Revenir (en cours)" if is_live_here else "󰐊  Reprendre"
        actions.pack_start(
            make_button(resume_lbl, "pill-btn pill-primary", lambda _b, item=c: self._on_resume(item)),
            False,
            False,
            0,
        )
        if c.get("is_active") and not is_live_here:
            actions.pack_start(
                make_button("󰍉  Focaliser", "pill-btn pill-teal", lambda _b, item=c: self._on_focus_conv(item)),
                False,
                False,
                0,
            )
        if not c["is_active"]:
            actions.pack_start(
                make_button("󰆦  Compacter", "pill-btn pill-teal", lambda _b, item=c: self._on_compact_one(item)),
                False,
                False,
                0,
            )
        if c["has_process"]:
            actions.pack_start(
                make_button("󰅖  Fermer", "pill-btn pill-danger", lambda _b, item=c: self._on_close_conv(item)),
                False,
                False,
                0,
            )
        spacer = Gtk.Label()
        actions.pack_start(spacer, True, True, 0)

        rename_btn = make_button("󰏫", "pill-btn", lambda _b, item=c: self._on_rename_conv(item))
        rename_btn.set_tooltip_text("Renommer cette conversation")
        actions.pack_start(rename_btn, False, False, 0)

        if not c["is_active"]:
            del_lbl = "Confirmer ?" if self.confirm_delete_id == c["id"] else "󰩺"
            actions.pack_start(
                make_button(del_lbl, "pill-btn pill-danger", lambda _b, item=c: self._on_delete_conv(item)),
                False,
                False,
                0,
            )
        card.pack_start(actions, False, False, 0)
        return card

    def _on_search_changed(self, entry: Gtk.SearchEntry) -> None:
        self.search_text = entry.get_text()
        if self._search_timer is not None:
            GLib.source_remove(self._search_timer)
        self._search_timer = GLib.timeout_add(90, self._flush_search)

    def _flush_search(self) -> bool:
        self._search_timer = None
        self._rebuild_content()
        GLib.idle_add(self._focus_search_end)
        return False

    def _focus_search_end(self) -> bool:
        children = self.content_box.get_children()
        if children and isinstance(children[0], Gtk.SearchEntry):
            children[0].grab_focus()
            children[0].set_position(-1)
        return False

    def _set_filter(self, fid: str) -> None:
        self.conv_filter = fid
        self._rebuild_content()

    def _on_new_ceo(self, _btn: Gtk.Button) -> None:
        self.current_tab = "chat"
        self._update_tab_styles()
        self.stack.set_visible_child_name("chat")
        self.chat_view.start_new("ceo")

    def _on_chat_conversation_changed(self, _cid: str) -> None:
        def _apply() -> bool:
            if not self.window.get_visible():
                return False
            self._trigger_async_refresh(rebuild_conversations=(self.current_tab == "conversations"))
            return False
        GLib.idle_add(_apply)

    def _on_resume(self, conv: dict[str, Any]) -> None:
        self.current_tab = "chat"
        self._update_tab_styles()
        self.stack.set_visible_child_name("chat")
        self.chat_view.open_conversation(conv["id"], conv["title"], conv.get("agent_id") or "ceo")

    def _on_focus_conv(self, conv: dict[str, Any]) -> None:
        fn = getattr(_telemetry, "focus_conversation_window", None)
        if not callable(fn):
            self._set_status("Focalisation indisponible (télémétrie non mise à jour).")
            return
        ok, msg = fn(conv["id"])
        self._set_status(msg if msg else ("Fenêtre focalisée." if ok else "Aucune fenêtre Hyprland trouvée."))

    def _on_close_conv(self, conv: dict[str, Any]) -> None:
        ok, msg = close_conversation_process(conv["id"])
        self._set_status(msg)
        self._refresh(force_rebuild=True, force_refresh=True)

    def _on_compact_one(self, conv: dict[str, Any]) -> None:
        self._set_status(f"Compaction de {conv['id'][:8]} en cours…")
        def _done(res: tuple[bool, str]) -> bool:
            ok, msg = res
            self._set_status(f"Compaction OK : {conv['id'][:8]}" if ok else f"Erreur : {msg[:60]}")
            self._refresh(force_rebuild=True, force_refresh=True)
            return False
        self._run_bg(lambda: compact_conversations(conv["id"]), _done)

    def _on_delete_conv(self, conv: dict[str, Any]) -> None:
        if self.confirm_delete_id != conv["id"]:
            self.confirm_delete_id = conv["id"]
            self._set_status(f"Cliquez à nouveau sur 'Confirmer ?' pour supprimer {conv['id'][:8]}.")
            self._rebuild_content()
            return
        self.confirm_delete_id = None
        self._set_status(f"Suppression de {conv['id'][:8]}…")
        def _done(res: tuple[bool, str]) -> bool:
            ok, msg = res
            self._set_status(f"Supprimée : {conv['id'][:8]}" if ok else f"Refusé : {msg[:95]}")
            self._refresh(force_rebuild=True, force_refresh=True)
            return False
        self._run_bg(lambda: delete_conversation(conv["id"]), _done)

    def _on_rename_conv(self, c: dict[str, Any]) -> None:
        if self._rename_dialog is not None:
            self._rename_dialog.destroy()
            self._rename_dialog = None

        cid = str(c["id"])
        privacy_on = bool(self.snapshot.get("privacy_mode", False))
        is_custom = bool(c.get("is_custom_title", False))
        orig_title = "" if privacy_on else str(c.get("original_title") or c.get("title") or "")
        initial_title = "" if privacy_on else str(c.get("title") or "")

        dialog = Gtk.Dialog(
            title="Renommer la conversation",
            transient_for=self.window,
            modal=True,
            destroy_with_parent=True,
        )
        dialog.set_decorated(False)
        dialog.set_resizable(False)
        dialog.set_default_size(440, -1)
        dialog.set_position(Gtk.WindowPosition.CENTER_ON_PARENT)
        dialog.set_border_width(0)
        dialog.set_app_paintable(True)
        screen = dialog.get_screen()
        rgba_visual = screen.get_rgba_visual() if screen else None
        if rgba_visual is not None:
            dialog.set_visual(rgba_visual)
        dialog.connect("draw", self._on_window_clear)
        dialog.get_style_context().add_class("rename-dialog")
        self._rename_dialog = dialog

        def _on_destroy(_w: Gtk.Widget) -> None:
            if self._rename_dialog is dialog:
                self._rename_dialog = None

        dialog.connect("destroy", _on_destroy)

        content = dialog.get_content_area()
        content.set_border_width(0)
        content.set_spacing(8)

        content.pack_start(make_label("󰏫  Renommer la conversation", "card-title"), False, False, 0)
        sub_parts = [f"ID {cid[:8]}"]
        if privacy_on:
            sub_parts.append("Mode privé actif")
        elif is_custom and orig_title:
            sub_parts.append(f"Origine : {orig_title}")
        content.pack_start(make_label("  •  ".join(sub_parts), "card-meta", ellipsize=True), False, False, 0)

        entry_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        entry = Gtk.Entry()
        entry.set_placeholder_text("Nouveau titre...")
        entry.set_text(initial_title)
        entry.set_width_chars(34)
        entry.set_activates_default(True)
        entry_row.pack_start(entry, True, True, 0)

        err_lbl = make_label("", "dialog-error", wrap=True)
        err_lbl.set_no_show_all(True)

        def _show_error(message: str) -> None:
            err_lbl.set_text(message)
            err_lbl.show()
            self._set_status(message)

        def _on_auto(_btn: Gtk.Button) -> None:
            suggest_fn = getattr(_telemetry, "suggest_conversation_title", None)
            if not callable(suggest_fn):
                _show_error("Auto-suggestion indisponible (télémétrie non mise à jour).")
                return
            try:
                suggested = str(suggest_fn(cid, fallback_text=orig_title) or "").strip()
            except Exception as exc:
                _show_error(f"Erreur auto-suggestion : {exc}")
                return
            if not suggested:
                _show_error("Aucune suggestion disponible pour cette conversation.")
                return
            err_lbl.hide()
            entry.set_text(suggested)
            entry.grab_focus()
            entry.set_position(-1)

        auto_btn = make_button("Auto", "pill-btn pill-teal", _on_auto)
        auto_btn.set_tooltip_text("Suggérer un titre automatiquement")
        entry_row.pack_start(auto_btn, False, False, 0)
        content.pack_start(entry_row, False, False, 0)
        content.pack_start(err_lbl, False, False, 0)

        resp_reset = 100
        reset_btn = dialog.add_button("Réinitialiser", resp_reset)
        cancel_btn = dialog.add_button("Annuler", Gtk.ResponseType.CANCEL)
        save_btn = dialog.add_button("Enregistrer", Gtk.ResponseType.OK)

        reset_btn.get_style_context().add_class("pill-btn")
        reset_btn.set_tooltip_text("Restaurer le titre d'origine")
        cancel_btn.get_style_context().add_class("pill-btn")
        save_btn.get_style_context().add_class("pill-btn")
        save_btn.get_style_context().add_class("pill-primary")
        save_btn.set_can_default(True)

        action_area = dialog.get_action_area()
        action_area.set_border_width(0)
        action_area.set_spacing(6)
        action_area.set_homogeneous(False)
        action_area.set_child_secondary(reset_btn, True)
        dialog.set_default_response(Gtk.ResponseType.OK)
        save_btn.grab_default()

        def _apply_title(title_val: str, is_reset: bool = False) -> bool:
            set_fn = getattr(_telemetry, "set_conversation_title", None)
            if not callable(set_fn):
                _show_error("Renommage indisponible (télémétrie non mise à jour).")
                return False
            try:
                ok, msg = set_fn(cid, title_val)
            except Exception as exc:
                _show_error(f"Erreur d'enregistrement : {exc}")
                return False
            if not ok:
                _show_error(msg or "Impossible d'enregistrer le titre.")
                entry.grab_focus()
                return False
            fallback = f"Titre réinitialisé : {cid[:8]}" if (is_reset or not title_val) else f"Titre enregistré : {cid[:8]}"
            self._set_status(msg or fallback)
            self._refresh(force_rebuild=False, force_refresh=True)
            GLib.idle_add(lambda: (self._rebuild_content() or False))
            return True

        def _on_response(_dlg: Gtk.Dialog, resp_id: int) -> None:
            if resp_id == Gtk.ResponseType.OK:
                new_title = entry.get_text().strip()
                if _apply_title(new_title, is_reset=(new_title == "")):
                    dialog.destroy()
            elif resp_id == resp_reset:
                if _apply_title("", is_reset=True):
                    dialog.destroy()
            else:
                dialog.destroy()

        dialog.connect("response", _on_response)
        dialog.show_all()
        entry.grab_focus()
        if initial_title:
            entry.select_region(0, -1)

    # ─── TAB 2 : AGENTS & BUREAUX ───────────────────────────────────────────
    def _build_agents_tab(self) -> None:
        if self.selected_agent and self.selected_agent in self.agents_by_id:
            self.content_box.pack_start(self._build_agent_detail(self.agents_by_id[self.selected_agent]), False, False, 0)

        for room in self.roster["rooms"]:
            self.content_box.pack_start(make_label(f"{room['icon']}  {room['name']} — {room['subtitle']}", "section-title"), False, False, 0)
            for agent in self.roster["agents"]:
                if agent["room"] != room["id"]:
                    continue
                self.content_box.pack_start(self._build_agent_row(agent), False, False, 0)

    def _build_agent_detail(self, agent: dict[str, Any]) -> Gtk.Widget:
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        box.get_style_context().add_class("card")
        box.get_style_context().add_class("card-active")

        st = self.snapshot["agents"].get(agent["id"], {"status": "idle", "task": ""})
        top = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        top.pack_start(make_label(f"󰚩  {agent['name']}  •  {agent['role']}", "card-title"), True, True, 0)
        top.pack_start(make_label(agent["model"], "badge badge-mauve"), False, False, 0)
        top.pack_start(make_label(st.get("status", "idle"), "badge badge-teal"), False, False, 0)
        box.pack_start(top, False, False, 0)

        box.pack_start(make_label(f"« {agent['motto']} »", "card-meta", wrap=True), False, False, 0)
        box.pack_start(make_label(agent["personality"], "card-meta", wrap=True), False, False, 0)
        box.pack_start(make_label(f"Mission : {agent['mission']}", "", wrap=True), False, False, 0)

        rev = ", ".join(agent.get("reviews") or []) or "—"
        rev_by = ", ".join(agent.get("reviewed_by") or []) or "—"
        sup = agent.get("reports_to") or "Utilisateur"
        subs = ", ".join(agent.get("delegates_to") or []) or "Exécution directe"
        box.pack_start(make_label(f"Supérieur : {sup}   •   Pilote : {subs}", "card-meta", wrap=True), False, False, 0)
        box.pack_start(make_label(f"Défie : {rev}   •   Relu par : {rev_by}", "card-meta", wrap=True), False, False, 0)

        prompt_entry = Gtk.Entry()
        prompt_entry.set_placeholder_text(f"Brief rapide pour {agent['name'].split()[0]} (optionnel)…")
        box.pack_start(prompt_entry, False, False, 0)

        row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        row.pack_start(
            make_button(
                f"󰐊  Lancer {agent['name'].split()[0]}",
                "pill-btn pill-primary",
                lambda _b, aid=agent["id"], ent=prompt_entry: self._on_launch_agent(aid, ent.get_text()),
            ),
            False,
            False,
            0,
        )
        row.pack_start(
            make_button("󰚩  Demander au CEO", "pill-btn pill-teal", lambda _b, ent=prompt_entry: self._on_launch_agent("ceo", ent.get_text())),
            False,
            False,
            0,
        )
        box.pack_start(row, False, False, 0)
        return box

    def _build_agent_row(self, agent: dict[str, Any]) -> Gtk.Widget:
        card = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        card.get_style_context().add_class("card")
        st = self.snapshot["agents"].get(agent["id"], {"status": "idle", "task": ""})
        status = st.get("status", "idle")
        b_cls = {
            "working": "badge badge-green",
            "reviewing": "badge badge-red",
            "thinking": "badge badge-yellow",
            "done": "badge badge-teal",
        }.get(status, "badge")

        info = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
        info.pack_start(make_label(f"{agent['name']}  —  {agent['role']}", "card-title", ellipsize=True), False, False, 0)
        sub = st.get("task") or f"« {agent['motto']} »"
        info.pack_start(make_label(sub, "card-meta", ellipsize=True), False, False, 0)
        card.pack_start(info, True, True, 0)

        card.pack_start(make_label(agent["model"], "badge badge-blue"), False, False, 0)
        card.pack_start(make_label(status, b_cls), False, False, 0)
        card.pack_start(
            make_button("Fiche", "pill-btn", lambda _b, aid=agent["id"]: self._select_agent(aid)),
            False,
            False,
            0,
        )
        card.pack_start(
            make_button("󰐊", "pill-btn pill-primary", lambda _b, aid=agent["id"]: self._on_launch_agent(aid, "")),
            False,
            False,
            0,
        )
        return card

    def _select_agent(self, aid: str) -> None:
        self.selected_agent = aid
        self._rebuild_content()
        GLib.idle_add(lambda: self.scroll.get_vadjustment().set_value(0) or False)

    def _on_launch_agent(self, aid: str, prompt: str) -> None:
        self.current_tab = "chat"
        self._update_tab_styles()
        self.stack.set_visible_child_name("chat")
        self.chat_view.start_new(aid, initial_prompt=prompt.strip() or None)

    # ─── TAB 3 : CONTEXTE & CONTRÔLES ───────────────────────────────────────
    def _build_context_tab(self) -> None:
        s = self.snapshot
        ctx = s["context"]

        health_card = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        health_card.get_style_context().add_class("card")
        top = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        top.pack_start(make_label("󰘚  Santé du contexte actif", "card-title"), True, True, 0)
        h_cls = {"optimal": "badge badge-green", "warm": "badge badge-yellow", "heavy": "badge badge-peach", "critical": "badge badge-red"}.get(ctx["health"], "badge")
        top.pack_start(make_label(ctx["health_label"], h_cls), False, False, 0)
        health_card.pack_start(top, False, False, 0)

        health_card.pack_start(make_label(f"Session suivie : {ctx['focus_title']}", "card-meta", ellipsize=True), False, False, 0)
        pb = Gtk.ProgressBar()
        pb.set_fraction(max(0.0, min(1.0, float(ctx["saturation_pct"]) / 100.0)))
        health_card.pack_start(pb, False, False, 2)
        health_card.pack_start(
            make_label(
                f"Prompt : {format_tokens(ctx['total_prompt_tokens'])} / {format_tokens(ctx['ref_window'])} réf. ({ctx['saturation_pct']:.1f}%)   •   "
                f"Entrée : {format_tokens(ctx['input_tokens'])}   •   Cache : {format_tokens(ctx['cache_read_tokens'])} ({ctx['cache_hit_pct']:.0f}%)",
                "card-meta",
                wrap=True,
            ),
            False,
            False,
            0,
        )
        health_card.pack_start(
            make_label(
                f"Sortie récente : {format_tokens(ctx['output_tokens'])}   •   Étapes : {ctx['step_count']}   •   Modèle : {ctx['model'] or 'auto'}",
                "card-meta",
            ),
            False,
            False,
            0,
        )
        self.content_box.pack_start(health_card, False, False, 0)

        # Storage & recommendations card
        rec_card = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        rec_card.get_style_context().add_class("card")
        rec_card.pack_start(make_label(f"󰋊  Stockage total : {s['total_size_mb']} MB ({s['conversation_count']} conversations)", "card-title"), False, False, 0)
        tips = []
        if s["heavy_count"] > 0:
            tips.append(f"• {s['heavy_count']} conversation(s) inactive(s) ≥ {int(HEAVY_SIZE_MB)} MB : compactez-les pour alléger.")
        if ctx["cache_hit_pct"] >= 60:
            tips.append(f"• Excellent taux de cache lecture ({ctx['cache_hit_pct']:.0f}%) : Iris est satisfaite.")
        if ctx["total_prompt_tokens"] >= 120_000:
            tips.append("• Contexte chargé : créez une fiche de reprise avec Victor (memory-scribe) et ouvrez une session fraîche.")
        if not tips:
            tips.append("• Tout est fluide et optimal pour le moment.")
        for tip in tips:
            rec_card.pack_start(make_label(tip, "card-meta", wrap=True), False, False, 0)

        row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        row.pack_start(make_button("󰍉  Aperçu compaction", "pill-btn", lambda *_: self._on_compact_all(dry_run=True)), False, False, 0)
        row.pack_start(make_button("󰆦  Compacter inactives", "pill-btn pill-teal", lambda *_: self._on_compact_all(dry_run=False)), False, False, 0)
        rec_card.pack_start(row, False, False, 2)
        self.content_box.pack_start(rec_card, False, False, 0)

        # Compact account summary card (full management in dedicated "accounts" tab)
        self.content_box.pack_start(self._build_account_compact_card(s), False, False, 0)

        # Multi-session usage & official remaining quotas card (Observatoire Usage & Tokens)
        usage = s.get("usage") or {}
        quota = usage.get("quota") or {}
        usage_card = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        usage_card.get_style_context().add_class("card")
        utop = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        utop.pack_start(make_label("󰄪  Observatoire Usage & Quotas", "card-title"), True, True, 0)
        utop.pack_start(make_button("↻ Quotas", "pill-btn", lambda *_: self._refresh_quota_async(force=True)), False, False, 0)
        usage_card.pack_start(utop, False, False, 0)
        if quota.get("ok"):
            for gkey, glabel in [("gemini", "Gemini"), ("third_party", "Claude & GPT")]:
                grp = quota.get(gkey) or {}
                if not grp:
                    continue
                for wlabel, pkey, rkey, pace_key in [
                    (f"{glabel} — 5h", "five_hour_remaining_pct", "five_hour_reset_in", "gemini_5h_pace" if gkey == "gemini" else "third_party_5h_pace"),
                    (f"{glabel} — Hebdo", "weekly_remaining_pct", "weekly_reset_in", "gemini_7d_pace" if gkey == "gemini" else "third_party_7d_pace"),
                ]:
                    pval = grp.get(pkey)
                    if not isinstance(pval, (int, float)):
                        continue
                    rst = str(grp.get(rkey) or "")
                    row_q = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
                    row_q.pack_start(make_label(wlabel, "card-meta"), True, True, 0)
                    pace_info = self._format_pace_info(usage.get(pace_key)) if pace_key else None
                    if pace_info is not None:
                        p_badge, p_cls, p_detail = pace_info
                        row_q.pack_start(make_label(p_badge, p_cls), False, False, 0)
                    else:
                        p_detail = ""
                    bcls = "badge badge-green" if pval >= 50 else ("badge badge-yellow" if pval >= 20 else "badge badge-red")
                    badge_txt = f"{pval:.1f}% restant" + (f"  •  ↻ {rst}" if rst else "")
                    row_q.pack_start(make_label(badge_txt, bcls), False, False, 0)
                    usage_card.pack_start(row_q, False, False, 0)
                    qpb = Gtk.ProgressBar()
                    qpb.set_fraction(max(0.0, min(1.0, float(pval) / 100.0)))
                    usage_card.pack_start(qpb, False, False, 1)
                    if p_detail:
                        usage_card.pack_start(make_label(p_detail, "card-meta", wrap=True), False, False, 0)
        else:
            err = str(quota.get("error") or "Chargement des quotas officiels…")
            usage_card.pack_start(make_label(err, "card-meta", wrap=True), False, False, 0)
        routing = usage.get("routing") if isinstance(usage.get("routing"), dict) else {}
        rec_label = str(routing.get("recommended_label") or "").strip()
        if rec_label:
            avail = bool(routing.get("available"))
            reason_txt = format_routing_reason(routing.get("reason"))
            route_txt = f"{rec_label} ({reason_txt})" if reason_txt else rec_label
            route_cls = "badge badge-mauve" if avail else "badge badge-yellow"
            route_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
            route_row.pack_start(make_label("Routage auto :", "card-meta"), True, True, 0)
            route_badge = make_label(route_txt, route_cls)
            tip_parts = []
            if routing.get("recommended_model"):
                tip_parts.append(f"Modèle recommandé : {routing['recommended_model']}")
            if routing.get("stale"):
                tip_parts.append("Quota en cache périmé — actualisation recommandée")
            if tip_parts:
                route_badge.set_tooltip_text("\n".join(tip_parts))
            route_row.pack_start(route_badge, False, False, 0)
            usage_card.pack_start(route_row, False, False, 3)
        usage_card.pack_start(
            make_label(
                f"7 derniers jours : {format_tokens(int(usage.get('last_7d_tokens', 0)))}   •   "
                f"Aujourd'hui : {format_tokens(int(usage.get('today_tokens', 0)))}   •   "
                f"Sessions lues : {int(usage.get('sessions_scanned', 0))}",
                "card-meta",
                wrap=True,
            ),
            False,
            False,
            0,
        )
        usage_card.pack_start(
            make_label(
                f"Entrée : {format_tokens(int(usage.get('total_input_tokens', 0)))}   •   "
                f"Cache : {format_tokens(int(usage.get('total_cache_read_tokens', 0)))} ({float(usage.get('cache_hit_pct', 0.0)):.1f}%)   •   "
                f"Sorties : {format_tokens(int(usage.get('total_output_tokens', 0)))}   •   "
                f"Appels outils : {int(usage.get('total_tool_calls', 0))}   •   "
                f"Sous-agents : {int(usage.get('subagent_calls', 0) or 0)}",
                "card-meta",
                wrap=True,
            ),
            False,
            False,
            0,
        )
        rm = usage.get("roster_models") or {}
        if rm:
            rm_txt = "  •  ".join(f"{k}: {v}" for k, v in sorted(rm.items()))
            usage_card.pack_start(make_label(f"Modèles des bureaux : {rm_txt}", "card-meta", wrap=True), False, False, 0)
        by_model = usage.get("by_model") or {}
        if by_model:
            bm_txt = "  •  ".join(
                f"{m}: {v.get('calls', 0)} appels / {format_tokens(int(v.get('output_tokens', 0)))} out"
                for m, v in sorted(by_model.items(), key=lambda kv: kv[1].get("calls", 0), reverse=True)[:3]
            )
            usage_card.pack_start(make_label(f"Modèles mesurés : {bm_txt}", "card-meta", wrap=True), False, False, 0)
        urow = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        urow.pack_start(
            make_button(
                "󰄪  Auditer l'usage (Damien)",
                "pill-btn",
                lambda *_: self._open_agent_chat("usage-auditor"),
            ),
            False,
            False,
            0,
        )
        urow.pack_start(
            make_button(
                "󰓅  Optimiser les modèles (Inès)",
                "pill-btn",
                lambda *_: self._open_agent_chat("model-router"),
            ),
            False,
            False,
            0,
        )
        usage_card.pack_start(urow, False, False, 2)
        self.content_box.pack_start(usage_card, False, False, 0)

        # Visual Controls Card
        ctrl_card = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        ctrl_card.get_style_context().add_class("card")
        ctrl_card.pack_start(make_label("󰍹  Affichage OpenSpace", "card-title"), False, False, 0)

        wp_on = _wallpaper_active()
        demo_on = bool(s.get("demo_mode", False))
        auto_cmp_on = bool(s.get("auto_compact", False))
        privacy_on = bool(s.get("privacy_mode", False))
        btn_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        btn_row.pack_start(
            make_button(
                "Fond d'écran : ACTIF" if wp_on else "Fond d'écran : MASQUÉ",
                "pill-btn pill-active-toggle" if wp_on else "pill-btn",
                self._on_toggle_wallpaper,
            ),
            False,
            False,
            0,
        )
        btn_row.pack_start(
            make_button(
                "Mode Démo : ON" if demo_on else "Mode Démo : OFF",
                "pill-btn pill-active-toggle" if demo_on else "pill-btn",
                self._on_toggle_demo,
            ),
            False,
            False,
            0,
        )
        btn_row.pack_start(
            make_button(
                "Auto-compact : ON" if auto_cmp_on else "Auto-compact : OFF",
                "pill-btn pill-active-toggle" if auto_cmp_on else "pill-btn",
                self._on_toggle_auto_compact,
            ),
            False,
            False,
            0,
        )
        ctrl_card.pack_start(btn_row, False, False, 0)

        privacy_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=10)
        privacy_row.pack_start(
            make_label("Mode privé (masque titres et extraits dans Waybar et le fond d'écran)", "card-meta", wrap=True),
            True,
            True,
            0,
        )
        privacy_sw = Gtk.Switch()
        privacy_sw.set_active(privacy_on)
        privacy_sw.set_valign(Gtk.Align.CENTER)
        privacy_sw.connect("state-set", self._on_toggle_privacy)
        privacy_row.pack_start(privacy_sw, False, False, 0)
        ctrl_card.pack_start(privacy_row, False, False, 0)

        if s.get("last_auto_compact_msg"):
            ctrl_card.pack_start(
                make_label(
                    f"Dernière action auto d'Iris : {s['last_auto_compact_msg']} ({format_relative_time(float(s.get('last_auto_compact_ts', 0) or 0))})",
                    "card-meta",
                    wrap=True,
                ),
                False,
                False,
                0,
            )
        ctrl_card.pack_start(
            make_label("Le fond d'écran OpenSpace tourne sur la couche basse Wayland (sous vos fenêtres). En le masquant, votre fond hyprpaper normal réapparaît aussitôt.", "card-meta", wrap=True),
            False,
            False,
            0,
        )
        self.content_box.pack_start(ctrl_card, False, False, 0)

    def _parse_accounts_state(self, s: dict[str, Any] | None = None) -> dict[str, Any]:
        snap = self.snapshot if s is None else s
        privacy_on = bool(snap.get("privacy_mode", False))
        snap_acct = snap.get("account") if isinstance(snap.get("account"), dict) else {}
        module_ok = _accounts is not None and callable(getattr(_accounts, "list_accounts", None))
        info = self._accounts_info
        loading = module_ok and info is None

        slots: list[dict[str, Any]] = []
        active_id = ""
        keyring_active = False
        server_active: bool | None = None
        blocking_count = 0
        blocking_err = ""
        registry_err = ""
        load_err = ""
        pending_restore: list[str] = []

        if not module_ok:
            load_err = "Module multi-comptes indisponible."
        elif isinstance(info, dict):
            load_err = str(info.get("error") or "").strip()
            registry_err = str(info.get("registry_error") or "").strip()
            active_id = str(info.get("active_account_id") or "").strip()
            keyring_active = bool(info.get("keyring_active", False))
            raw_srv = info.get("server_active") if "server_active" in info else info.get("agy_server_active")
            server_active = True if raw_srv is True else (False if raw_srv is False else None)
            raw_blocking = info.get("blocking_agy_count", 0)
            if not isinstance(raw_blocking, bool):
                try:
                    blocking_count = int(raw_blocking or 0)
                except (TypeError, ValueError):
                    blocking_count = 0
            blocking_err = str(info.get("blocking_agy_error") or "").strip()
            raw_pending = info.get("pending_restore_files")
            if isinstance(raw_pending, (list, tuple, set)):
                pending_restore = [str(p).strip() for p in raw_pending if str(p).strip()]
            elif raw_pending:
                pending_restore = [str(raw_pending).strip()]
            slots = [sl for sl in (info.get("slots") or []) if isinstance(sl, dict) and str(sl.get("id") or "").strip()]

        active_slot = next((sl for sl in slots if str(sl.get("id") or "").strip() == active_id), None)
        if active_slot is None:
            active_slot = next((sl for sl in slots if sl.get("is_active")), None)
        if active_slot is not None and not active_id:
            active_id = str(active_slot.get("id") or "").strip()

        if active_slot is not None:
            active_label = str(active_slot.get("label") or active_id).strip()
            active_email = "" if privacy_on else str(active_slot.get("email_masked") or "").strip()
            active_display = f"{active_label} ({active_email})" if active_email else active_label
        elif not slots:
            active_label = ""
            active_email = ""
            active_display = "Compte par défaut (non enregistré)"
        else:
            snap_label = str(snap_acct.get("label") or snap_acct.get("id") or "").strip()
            active_label = snap_label
            active_email = "" if (privacy_on or not snap_label) else str(snap_acct.get("email_masked") or "").strip()
            if active_label:
                active_display = f"{active_label} ({active_email})" if active_email else active_label
            else:
                active_display = "Compte par défaut (non enregistré)"

        self._account_active_id = active_id

        return {
            "module_ok": module_ok,
            "loading": loading,
            "privacy_on": privacy_on,
            "snap_acct": snap_acct,
            "slots": slots,
            "active_id": active_id,
            "active_slot": active_slot,
            "active_label": active_label,
            "active_email": active_email,
            "active_display": active_display,
            "keyring_active": keyring_active,
            "server_active": server_active,
            "blocking_count": blocking_count,
            "blocking_err": blocking_err,
            "registry_err": registry_err,
            "pending_restore": pending_restore,
            "load_err": load_err,
        }

    def _build_account_compact_card(self, s: dict[str, Any]) -> Gtk.Widget:
        card = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        card.get_style_context().add_class("card")
        st = self._parse_accounts_state(s)
        if not st["module_ok"]:
            summary = "Compte agy : module indisponible"
        elif st["active_slot"] is not None:
            summary = f"Compte agy : {st['active_display']}"
        elif st["loading"]:
            snap_acct = st["snap_acct"]
            snap_label = str(snap_acct.get("label") or snap_acct.get("id") or "").strip()
            if snap_label:
                snap_email = "" if st["privacy_on"] else str(snap_acct.get("email_masked") or "").strip()
                disp = f"{snap_label} ({snap_email})" if snap_email else snap_label
                summary = f"Compte agy : {disp}"
            else:
                summary = "Compte agy : chargement…"
        else:
            summary = f"Compte agy : {st['active_display']}"
        card.pack_start(make_label(summary, "card-title", ellipsize=True), True, True, 0)
        card.pack_start(
            make_button("Gérer →", "pill-btn pill-primary", lambda *_: self._switch_tab("accounts")),
            False,
            False,
            0,
        )
        return card

    # ─── TAB 4 : COMPTES GOOGLE AGY ─────────────────────────────────────────
    def _build_accounts_tab(self) -> None:
        st = self._parse_accounts_state()
        note = "Les conversations et titres personnalisés restent communs à tous les comptes."

        if not st["module_ok"]:
            card = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
            card.get_style_context().add_class("card")
            card.pack_start(make_label("󰀄  Comptes Google agy", "card-title"), False, False, 0)
            card.pack_start(
                make_label("Module multi-comptes indisponible.", "dialog-error", wrap=True),
                False,
                False,
                0,
            )
            self.content_box.pack_start(card, False, False, 0)
            self.content_box.pack_start(make_label(note, "card-meta", wrap=True), False, False, 4)
            return

        if st["loading"]:
            card = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
            card.get_style_context().add_class("card")
            card.pack_start(make_label("󰀄  Comptes Google agy", "card-title"), False, False, 0)
            card.pack_start(make_label("Chargement des comptes…", "card-meta"), False, False, 0)
            self.content_box.pack_start(card, False, False, 0)
            self.content_box.pack_start(make_label(note, "card-meta", wrap=True), False, False, 4)
            return

        # Header card
        header_card = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        header_card.get_style_context().add_class("card")
        htop = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        htop.pack_start(make_label("󰀄  Comptes Google agy", "card-title"), True, True, 0)
        if st["active_slot"] is not None:
            htop.pack_start(make_label("Actif", "badge badge-green"), False, False, 0)
        else:
            htop.pack_start(make_label("Non enregistré", "badge badge-yellow"), False, False, 0)
        header_card.pack_start(htop, False, False, 0)

        active_txt = f"Compte actif : {st['active_display']}"
        header_card.pack_start(make_label(active_txt, "card-meta", wrap=True), False, False, 0)

        if st["load_err"]:
            header_card.pack_start(make_label(f"⚠ {st['load_err']}", "dialog-error", wrap=True), False, False, 0)
        if st["registry_err"]:
            header_card.pack_start(
                make_label(f"⚠ Registre : {st['registry_err']}", "dialog-error", wrap=True),
                False,
                False,
                0,
            )
        if st["pending_restore"]:
            files_txt = ", ".join(st["pending_restore"])
            header_card.pack_start(
                make_label(
                    f"⚠ Restauration en attente : {files_txt}",
                    "account-warn",
                    wrap=True,
                ),
                False,
                False,
                0,
            )
        if st["keyring_active"]:
            header_card.pack_start(
                make_label("⚠ Trousseau D-Bus actif — bascule bloquée", "account-warn", wrap=True),
                False,
                False,
                0,
            )
        if st["server_active"] is True:
            header_card.pack_start(
                make_label("⚠ Serveur agy actif — bascule bloquée", "account-warn", wrap=True),
                False,
                False,
                0,
            )
        if st["blocking_count"] > 0:
            header_card.pack_start(
                make_label(
                    f"⚠ {st['blocking_count']} processus agy actif(s) — ferme les autres sessions agy pour basculer ou ajouter",
                    "account-warn",
                    wrap=True,
                ),
                False,
                False,
                0,
            )
        elif st["blocking_count"] < 0 and st["blocking_err"]:
            header_card.pack_start(
                make_label(f"⚠ Processus agy : {st['blocking_err']}", "account-warn", wrap=True),
                False,
                False,
                0,
            )
        self.content_box.pack_start(header_card, False, False, 0)

        # Slots list
        slots = st["slots"]
        self.content_box.pack_start(
            make_label(f"Comptes enregistrés ({len(slots)})", "section-title"),
            False,
            False,
            0,
        )
        if not slots:
            empty_card = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)
            empty_card.get_style_context().add_class("card")
            empty_card.pack_start(
                make_label(
                    "Aucun compte enregistré pour l'instant.\n"
                    "Enregistre ton compte actuel pour pouvoir en ajouter un second et basculer.",
                    "card-meta",
                    wrap=True,
                ),
                False,
                False,
                0,
            )
            self.content_box.pack_start(empty_card, False, False, 0)
        else:
            for sl in slots:
                self.content_box.pack_start(
                    self._build_account_slot_card(
                        sl,
                        privacy_on=st["privacy_on"],
                        active_id=st["active_id"],
                    ),
                    False,
                    False,
                    0,
                )

        # Quick actions card
        actions_card = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        actions_card.get_style_context().add_class("card")
        actions_card.pack_start(make_label("Actions rapides", "card-title"), False, False, 0)
        arow = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        save_btn = make_button(
            "Enregistrer l'actuel",
            "pill-btn pill-primary",
            lambda *_: self._open_save_account_dialog(),
        )
        add_btn = make_button(
            "+ Ajouter un compte",
            "pill-btn pill-teal",
            lambda *_: self._open_add_account_dialog(),
        )
        refresh_btn = make_button(
            "↻  Rafraîchir",
            "pill-btn",
            lambda *_: self._on_refresh_accounts_clicked(),
        )
        self._account_action_buttons.append((save_btn, True))
        self._account_action_buttons.append((add_btn, True))
        arow.pack_start(save_btn, False, False, 0)
        arow.pack_start(add_btn, False, False, 0)
        arow.pack_start(refresh_btn, False, False, 0)
        actions_card.pack_start(arow, False, False, 0)
        self.content_box.pack_start(actions_card, False, False, 0)

        # Discreet footer note
        self.content_box.pack_start(make_label(note, "card-meta", wrap=True), False, False, 4)
        self._update_account_action_sensitivity()

    def _build_account_slot_card(
        self,
        sl: dict[str, Any],
        *,
        privacy_on: bool,
        active_id: str,
    ) -> Gtk.Widget:
        sid = str(sl.get("id") or "").strip()
        sl_label = str(sl.get("label") or sid).strip()
        is_active = bool(sl.get("is_active")) or (bool(active_id) and sid == active_id)
        has_token = bool(sl.get("has_token", True))

        card = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        card.get_style_context().add_class("card")
        if is_active:
            card.get_style_context().add_class("card-active")

        info_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=3)
        title_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        title_row.pack_start(make_label(f"{sl_label} ({sid})", "card-title", ellipsize=True), False, False, 0)
        if is_active:
            title_row.pack_start(make_label("Actif", "badge badge-green"), False, False, 0)
        info_box.pack_start(title_row, False, False, 0)

        sub_parts: list[str] = []
        if not privacy_on:
            email_masked = str(sl.get("email_masked") or "").strip()
            if email_masked:
                sub_parts.append(email_masked)
        q_raw = sl.get("quota_updated_at")
        q_updated = (
            float(q_raw)
            if isinstance(q_raw, (int, float)) and not isinstance(q_raw, bool) and math.isfinite(float(q_raw))
            else 0.0
        )
        if q_updated > 0:
            q_bits: list[str] = []
            g5 = sl.get("gemini_5h_pct")
            tp5 = sl.get("tp_5h_pct")
            if isinstance(g5, (int, float)) and not isinstance(g5, bool) and math.isfinite(float(g5)):
                q_bits.append(f"G {g5:.0f}%")
            if isinstance(tp5, (int, float)) and not isinstance(tp5, bool) and math.isfinite(float(tp5)):
                q_bits.append(f"3P {tp5:.0f}%")
            if q_bits:
                sub_parts.append(" · ".join(q_bits))
        if sub_parts:
            info_box.pack_start(make_label("  •  ".join(sub_parts), "card-meta", ellipsize=True), False, False, 0)
        if not has_token:
            info_box.pack_start(
                make_label("⚠ Token manquant dans le coffre", "dialog-error", wrap=True),
                False,
                False,
                0,
            )
        card.pack_start(info_box, True, True, 0)

        if not is_active:
            btn_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
            btn_box.set_valign(Gtk.Align.CENTER)
            switch_btn = make_button(
                "Basculer",
                "pill-btn pill-primary",
                lambda _b, target=sid: self._on_switch_account_clicked(target),
            )
            if not has_token:
                switch_btn.set_tooltip_text("Token absent du coffre — impossible de basculer")
            del_btn = make_button(
                "Supprimer",
                "pill-btn pill-danger",
                lambda _b, item=sl: self._open_remove_account_dialog(item),
            )
            self._account_action_buttons.append((switch_btn, has_token))
            self._account_action_buttons.append((del_btn, True))
            btn_box.pack_start(switch_btn, False, False, 0)
            btn_box.pack_start(del_btn, False, False, 0)
            card.pack_start(btn_box, False, False, 0)

        return card

    def _on_refresh_accounts_clicked(self) -> None:
        self._set_status("Actualisation des comptes et quotas…")
        self._refresh_async(force_rebuild=True, force_refresh=True)
        self._refresh_quota_async(force=True)

    def _update_account_action_sensitivity(self) -> None:
        can_act = _accounts is not None and not self._account_switch_inflight
        for btn, enabled_when_idle in self._account_action_buttons:
            btn.set_sensitive(can_act and enabled_when_idle)

    def _run_account_bg_op(
        self,
        *,
        status_start: str,
        fn: Callable[[], tuple[bool, str]],
        on_success: Callable[[str], None],
        default_ok_msg: str,
        default_err_msg: str,
        on_error: Callable[[str], str] | None = None,
    ) -> None:
        if self._account_switch_inflight:
            self._set_status("Une opération sur les comptes est déjà en cours — patiente un instant.")
            return
        self._account_switch_inflight = True
        self.chat_view.set_account_switch_busy(True)
        self._update_account_action_sensitivity()
        self._set_status(status_start)

        def _done(res: tuple[bool, str]) -> bool:
            try:
                ok, msg = res
                text = str(msg or "").strip()
                if ok:
                    on_success(text or default_ok_msg)
                else:
                    err_text = text or default_err_msg
                    if on_error is not None:
                        err_text = on_error(err_text)
                    self._refresh_async(force_rebuild=True)
                    self._set_status(err_text)
            finally:
                self._account_switch_inflight = False
                self._account_switch_thread = None
                self.chat_view.set_account_switch_busy(False)
                self._update_account_action_sensitivity()
            return False

        def _worker() -> None:
            try:
                res = fn()
            except Exception as exc:
                res = (False, f"Erreur opération compte : {exc}")
            GLib.idle_add(_done, res)

        t = threading.Thread(target=_worker, daemon=True)
        self._account_switch_thread = t
        try:
            t.start()
        except Exception as exc:
            self._account_switch_inflight = False
            self._account_switch_thread = None
            self.chat_view.set_account_switch_busy(False)
            self._update_account_action_sensitivity()
            self._set_status(f"Erreur opération compte : {exc}")

    def _on_switch_account_clicked(self, slot_id: str) -> None:
        if self._account_switch_inflight or _accounts is None:
            return
        if self.chat_view.has_running_sessions():
            self._set_status("Termine les sessions de chat actives avant de changer de compte.")
            return
        target_id = str(slot_id or "").strip()
        if not target_id or target_id == self._account_active_id:
            return

        def _on_ok(msg: str) -> None:
            self._account_active_id = target_id
            self._refresh_quota_async(force=True)
            self._refresh_async(force_rebuild=True, force_refresh=True)
            self._set_status(msg)

        self._run_account_bg_op(
            status_start=f"Bascule vers le compte « {target_id} »…",
            fn=lambda: _accounts.switch_account(target_id, refresh=False),
            on_success=_on_ok,
            default_ok_msg=f"Compte actif basculé vers « {target_id} ».",
            default_err_msg="Bascule de compte refusée.",
        )

    def _create_account_dialog(self, title: str, width: int = 440) -> Gtk.Dialog:
        if self._account_dialog is not None:
            prev = self._account_dialog
            self._account_dialog = None
            prev.destroy()

        dialog = Gtk.Dialog(
            title=title,
            transient_for=self.window,
            modal=True,
            destroy_with_parent=True,
        )
        dialog.set_decorated(False)
        dialog.set_resizable(False)
        dialog.set_default_size(width, -1)
        dialog.set_position(Gtk.WindowPosition.CENTER_ON_PARENT)
        dialog.set_border_width(0)
        dialog.set_app_paintable(True)
        screen = dialog.get_screen()
        rgba_visual = screen.get_rgba_visual() if screen else None
        if rgba_visual is not None:
            dialog.set_visual(rgba_visual)
        dialog.connect("draw", self._on_window_clear)
        dialog.get_style_context().add_class("rename-dialog")
        self._account_dialog = dialog

        def _on_destroy(_w: Gtk.Widget) -> None:
            if self._account_dialog is dialog:
                self._account_dialog = None
                if self._deferred_accounts_rebuild and self.current_tab == "accounts":
                    def _deferred_apply() -> bool:
                        if (
                            self._account_dialog is None
                            and self.current_tab == "accounts"
                            and self.window.get_visible()
                        ):
                            self._deferred_accounts_rebuild = False
                            self._rebuild_content()
                        return False
                    GLib.idle_add(_deferred_apply)

        dialog.connect("destroy", _on_destroy)
        content = dialog.get_content_area()
        content.set_border_width(0)
        content.set_spacing(8)
        action_area = dialog.get_action_area()
        action_area.set_border_width(0)
        action_area.set_spacing(6)
        return dialog

    def _validate_account_slot_id(self, slot_id: str) -> tuple[bool, str]:
        if _accounts is None or not callable(getattr(_accounts, "validate_slot_id", None)):
            return False, "Module multi-comptes indisponible."
        try:
            _accounts.validate_slot_id(slot_id)
            return True, ""
        except ValueError as exc:
            return False, str(exc)

    def _open_remove_account_dialog(self, slot: dict[str, Any]) -> None:
        if self._account_switch_inflight or _accounts is None:
            return
        sid = str(slot.get("id") or "").strip()
        if not sid:
            return
        sl_label = str(slot.get("label") or sid).strip()

        dialog = self._create_account_dialog("Supprimer un compte", width=420)
        content = dialog.get_content_area()
        content.pack_start(
            make_label(f"󰩺  Supprimer « {sl_label} » ({sid}) ?", "card-title", wrap=True),
            False,
            False,
            0,
        )
        content.pack_start(
            make_label(
                "Ce compte sera retiré du coffre local uniquement. Aucun « agy logout » ne sera "
                "exécuté et toutes vos conversations et titres personnalisés restent intacts.",
                "card-meta",
                wrap=True,
            ),
            False,
            False,
            0,
        )

        cancel_btn = dialog.add_button("Annuler", Gtk.ResponseType.CANCEL)
        del_btn = dialog.add_button("Supprimer", Gtk.ResponseType.OK)
        cancel_btn.get_style_context().add_class("pill-btn")
        del_btn.get_style_context().add_class("pill-btn")
        del_btn.get_style_context().add_class("pill-danger")
        dialog.set_default_response(Gtk.ResponseType.CANCEL)

        def _on_response(_dlg: Gtk.Dialog, resp_id: int) -> None:
            dialog.destroy()
            if resp_id != Gtk.ResponseType.OK:
                return
            self._run_account_bg_op(
                status_start=f"Suppression du compte « {sid} »…",
                fn=lambda: _accounts.remove_account(sid),
                on_success=lambda msg: (
                    self._refresh_async(force_rebuild=True, force_refresh=True),
                    self._set_status(msg),
                ),
                default_ok_msg=f"Compte « {sid} » supprimé du coffre.",
                default_err_msg="Suppression du compte refusée.",
            )

        dialog.connect("response", _on_response)
        dialog.show_all()

    def _open_save_account_dialog(self) -> None:
        if self._account_switch_inflight or _accounts is None:
            return
        dialog = self._create_account_dialog("Enregistrer le compte actuel")
        content = dialog.get_content_area()
        content.pack_start(make_label("󰆓  Enregistrer le compte actuel", "card-title"), False, False, 0)
        content.pack_start(
            make_label(
                "Enregistre la session agy actuellement connectée dans le coffre local "
                "(sans écraser une identité différente).",
                "card-meta",
                wrap=True,
            ),
            False,
            False,
            0,
        )
        if self.chat_view.has_running_sessions():
            content.pack_start(
                make_label(
                    "⚠ Session de chat active : la sauvegarde lit le jeton courant sans l'interrompre.",
                    "account-warn",
                    wrap=True,
                ),
                False,
                False,
                0,
            )

        grid = Gtk.Grid(column_spacing=8, row_spacing=6)
        grid.attach(make_label("ID", "card-meta"), 0, 0, 1, 1)
        id_entry = Gtk.Entry()
        id_entry.set_placeholder_text("acc1")
        id_entry.set_hexpand(True)
        id_entry.set_activates_default(True)
        grid.attach(id_entry, 1, 0, 1, 1)

        grid.attach(make_label("Nom", "card-meta"), 0, 1, 1, 1)
        name_entry = Gtk.Entry()
        name_entry.set_placeholder_text("Principal")
        name_entry.set_hexpand(True)
        name_entry.set_activates_default(True)
        grid.attach(name_entry, 1, 1, 1, 1)
        content.pack_start(grid, False, False, 0)

        err_lbl = make_label("", "dialog-error", wrap=True)
        err_lbl.set_no_show_all(True)
        content.pack_start(err_lbl, False, False, 0)

        cancel_btn = dialog.add_button("Annuler", Gtk.ResponseType.CANCEL)
        save_btn = dialog.add_button("Enregistrer", Gtk.ResponseType.OK)
        cancel_btn.get_style_context().add_class("pill-btn")
        save_btn.get_style_context().add_class("pill-btn")
        save_btn.get_style_context().add_class("pill-primary")
        save_btn.set_can_default(True)
        dialog.set_default_response(Gtk.ResponseType.OK)
        save_btn.grab_default()

        def _format_save_err(err: str) -> str:
            if "--force" in err:
                return f"{err} (aucun écrasement forcé depuis le panneau)"
            return err

        def _on_response(_dlg: Gtk.Dialog, resp_id: int) -> None:
            if resp_id != Gtk.ResponseType.OK:
                dialog.destroy()
                return
            slot_id = id_entry.get_text().strip()
            label = name_entry.get_text().strip()
            ok_id, err_msg = self._validate_account_slot_id(slot_id)
            if not ok_id:
                err_lbl.set_text(err_msg)
                err_lbl.show()
                id_entry.grab_focus()
                return
            dialog.destroy()
            disp = label or slot_id

            def _on_ok(msg: str) -> None:
                self._account_active_id = slot_id
                self._refresh_async(force_rebuild=True, force_refresh=True)
                self._set_status(msg)

            self._run_account_bg_op(
                status_start=f"Enregistrement du compte « {disp} »…",
                fn=lambda: _accounts.save_current_account(slot_id, label),
                on_success=_on_ok,
                default_ok_msg=f"Compte « {disp} » ({slot_id}) sauvegardé.",
                default_err_msg="Impossible d'enregistrer le compte.",
                on_error=_format_save_err,
            )

        dialog.connect("response", _on_response)
        dialog.show_all()
        id_entry.grab_focus()

    def _open_add_account_dialog(self) -> None:
        if self._account_switch_inflight or _accounts is None:
            return
        st = self._parse_accounts_state()
        dialog = self._create_account_dialog("Ajouter un compte", width=460)
        content = dialog.get_content_area()
        content.pack_start(make_label("󰐕  Ajouter un compte Google agy", "card-title"), False, False, 0)
        content.pack_start(
            make_label(
                "Ouvre un terminal kitty pour connecter un nouveau compte sans exécuter « agy logout ».",
                "card-meta",
                wrap=True,
            ),
            False,
            False,
            0,
        )

        if not st["active_id"]:
            content.pack_start(
                make_label(
                    "⚠ Compte actuel non enregistré : enregistre-le d'abord avec « Enregistrer l'actuel » "
                    "avant d'en ajouter un autre.",
                    "account-warn",
                    wrap=True,
                ),
                False,
                False,
                0,
            )
        has_chat_session = bool(self.chat_view.has_running_sessions())
        server_active = st["server_active"] is True
        blocking_count = int(st["blocking_count"] or 0)
        has_active_agy = has_chat_session or server_active or blocking_count > 0
        if st["keyring_active"]:
            content.pack_start(
                make_label(
                    "⚠ Trousseau D-Bus actif — ajout susceptible d'être bloqué.",
                    "account-warn",
                    wrap=True,
                ),
                False,
                False,
                0,
            )
        active_warn_lbl: Gtk.Label | None = None
        if has_active_agy:
            details: list[str] = []
            if has_chat_session:
                details.append("session de chat active dans le panneau")
            if server_active:
                details.append("serveur agy actif")
            if blocking_count > 0:
                details.append(f"{blocking_count} processus agy actif(s)")
            content.pack_start(
                make_label(
                    f"⚠ Détecté : {', '.join(details)}.",
                    "account-warn",
                    wrap=True,
                ),
                False,
                False,
                0,
            )
            active_warn_lbl = make_label("", "account-warn", wrap=True)
            content.pack_start(active_warn_lbl, False, False, 0)

        grid = Gtk.Grid(column_spacing=8, row_spacing=6)
        grid.attach(make_label("ID", "card-meta"), 0, 0, 1, 1)
        id_entry = Gtk.Entry()
        id_entry.set_placeholder_text("acc2")
        id_entry.set_hexpand(True)
        id_entry.set_activates_default(True)
        grid.attach(id_entry, 1, 0, 1, 1)

        grid.attach(make_label("Nom", "card-meta"), 0, 1, 1, 1)
        name_entry = Gtk.Entry()
        name_entry.set_placeholder_text("Travail")
        name_entry.set_hexpand(True)
        name_entry.set_activates_default(True)
        grid.attach(name_entry, 1, 1, 1, 1)
        content.pack_start(grid, False, False, 0)

        no_browser_chk = Gtk.CheckButton(label="Sans navigateur (--no-browser)")
        content.pack_start(no_browser_chk, False, False, 0)
        force_close_chk = Gtk.CheckButton(label="Fermer de force les sessions agy actives")
        force_close_chk.set_active(True)
        content.pack_start(force_close_chk, False, False, 0)

        def _sync_active_warning(*_args: Any) -> None:
            if active_warn_lbl is None:
                return
            if force_close_chk.get_active():
                active_warn_lbl.set_text(
                    "Les sessions agy actives (et le serveur agy) seront fermées de force avant la connexion."
                )
            else:
                active_warn_lbl.set_text(
                    "Des sessions agy actives bloqueront l'ajout si tu ne les fermes pas avant."
                )

        force_close_chk.connect("toggled", _sync_active_warning)
        _sync_active_warning()

        content.pack_start(
            make_label(
                "Ferme uniquement les processus agy et le serveur agy avant la connexion (ce panneau reste ouvert). "
                "Sélectionne le 2e compte Google dans le navigateur (si le même compte est reconnecté "
                "automatiquement, coche --no-browser et ouvre l'URL en navigation privée).",
                "card-meta",
                wrap=True,
            ),
            False,
            False,
            0,
        )

        err_lbl = make_label("", "dialog-error", wrap=True)
        err_lbl.set_no_show_all(True)
        content.pack_start(err_lbl, False, False, 0)

        cancel_btn = dialog.add_button("Annuler", Gtk.ResponseType.CANCEL)
        launch_btn = dialog.add_button("Ajouter", Gtk.ResponseType.OK)
        cancel_btn.get_style_context().add_class("pill-btn")
        launch_btn.get_style_context().add_class("pill-btn")
        launch_btn.get_style_context().add_class("pill-teal")
        launch_btn.set_can_default(True)
        dialog.set_default_response(Gtk.ResponseType.OK)
        launch_btn.grab_default()

        def _on_response(_dlg: Gtk.Dialog, resp_id: int) -> None:
            if resp_id != Gtk.ResponseType.OK:
                dialog.destroy()
                return
            if self._account_switch_inflight:
                err_lbl.set_text("Une opération sur les comptes est déjà en cours — patiente avant d'ajouter.")
                err_lbl.show()
                return
            slot_id = id_entry.get_text().strip()
            label = name_entry.get_text().strip()
            no_browser = bool(no_browser_chk.get_active())
            force_close = bool(force_close_chk.get_active())
            ok_id, err_msg = self._validate_account_slot_id(slot_id)
            if not ok_id:
                err_lbl.set_text(err_msg)
                err_lbl.show()
                id_entry.grab_focus()
                return

            kitty_bin = shutil.which("kitty")
            if not kitty_bin:
                cli_parts = ["agentic", "account", "add", slot_id]
                if label:
                    cli_parts.append(f"--label={label}")
                if no_browser:
                    cli_parts.append("--no-browser")
                if force_close:
                    cli_parts.append("--force-close")
                self._set_status(f"kitty introuvable — exécute : {shlex.join(cli_parts)}")
                dialog.destroy()
                return

            cmd = [
                kitty_bin, "--title", "AGY — Ajout de compte",
                "sh", "-c",
                '"$@"; rc=$?; echo ""; echo "Terminé (code $rc). Appuie sur Entrée pour fermer…"; read -r _ || true; exit "$rc"',
                "agy-add-account",
                sys.executable, str(AGENTIC_BIN), "account", "add", slot_id,
            ]
            if label:
                cmd.append(f"--label={label}")
            if no_browser:
                cmd.append("--no-browser")
            if force_close:
                cmd.append("--force-close")
            try:
                subprocess.Popen(
                    cmd,
                    start_new_session=True,
                    stdin=subprocess.DEVNULL,
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                )
            except OSError as exc:
                err_lbl.set_text(f"Impossible de lancer kitty : {exc}")
                err_lbl.show()
                return

            disp = label or slot_id
            if force_close:
                self._set_status(
                    f"Terminal ouvert (fermeture auto des sessions agy) pour ajouter « {disp} » "
                    "— clique Rafraîchir une fois connecté."
                )
            else:
                self._set_status(f"Terminal ouvert pour ajouter « {disp} » — clique Rafraîchir une fois connecté.")
            dialog.destroy()

        dialog.connect("response", _on_response)
        dialog.show_all()
        id_entry.grab_focus()

    def _refresh_quota_async(self, force: bool = False) -> None:
        if self._quota_refresh_inflight:
            if force:
                self._quota_refresh_pending_force = True
            return
        self._quota_refresh_inflight = True
        if force:
            self._set_status("Actualisation des quotas (agy usage)…")

        def _fetch() -> tuple[dict[str, Any], list[dict[str, str]] | None]:
            try:
                res = refresh_account_quota(force=force)
            except Exception as exc:
                res = {"ok": False, "error": f"Erreur quotas : {exc}"}
            models: list[dict[str, str]] | None = None
            try:
                models = refresh_available_models(force=force)
            except Exception:
                models = None
            return res, models

        def _done(payload: tuple[dict[str, Any], list[dict[str, str]] | None]) -> bool:
            res, models = payload
            self._quota_refresh_inflight = False
            try:
                self.chat_view.refresh_model_choices(models)
            except Exception:
                pass
            if self._quota_refresh_pending_force:
                self._quota_refresh_pending_force = False
                self._refresh_quota_async(force=True)
                return False
            if self.current_tab == "accounts":
                if self.window.get_visible():
                    self._deferred_accounts_rebuild = True
                    self._refresh_async(force_rebuild=False, force_refresh=False)
            else:
                self._refresh(force_rebuild=(self.current_tab == "context" and self.window.get_visible()))
            if force:
                if res.get("ok"):
                    self._set_status("Quotas 5h et hebdo mis à jour.")
                else:
                    self._set_status(str(res.get("error") or "Erreur quotas"))
            return False

        self._run_bg(_fetch, _done)

    def _open_agent_chat(self, agent_id: str) -> None:
        self.current_tab = "chat"
        self._update_tab_styles()
        self.stack.set_visible_child_name("chat")
        self.chat_view.start_new(agent_id)

    def _on_compact_all(self, dry_run: bool) -> None:
        self._set_status("Analyse de compaction…" if dry_run else "Compaction des conversations inactives…")
        def _done(res: tuple[bool, str]) -> bool:
            ok, msg = res
            short = msg.replace("\n", " | ")[:85]
            self._set_status(short if ok else f"Erreur : {short}")
            self._refresh(force_rebuild=True, force_refresh=True)
            return False
        self._run_bg(lambda: compact_conversations(None, dry_run=dry_run), _done)

    def _on_toggle_wallpaper(self, _btn: Gtk.Button) -> None:
        subprocess.run([sys.executable, str(AGENTIC_BIN), "wallpaper", "toggle"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        time.sleep(0.25)
        self._refresh(force_rebuild=True, force_refresh=True)
        self._set_status("Fond d'écran OpenSpace basculé.")

    def _persist_state_toggle(self, key: str, value: bool) -> tuple[bool, str]:
        try:
            if _UPDATE_HAS_STRICT:
                res = update_state(lambda s: s.__setitem__(key, value), strict=True)
            else:
                res = update_state(lambda s: s.__setitem__(key, value))
            if isinstance(res, dict) and res.get(key) != value:
                return False, "Échec : verrou state.json occupé, modification non enregistrée."
            return True, ""
        except TypeError as exc:
            if "strict" in str(exc):
                try:
                    res = update_state(lambda s: s.__setitem__(key, value))
                    if isinstance(res, dict) and res.get(key) != value:
                        return False, "Échec : verrou state.json occupé, modification non enregistrée."
                    return True, ""
                except (TimeoutError, OSError) as inner:
                    return False, f"Échec d'enregistrement : {inner}"
            return False, f"Échec d'enregistrement : {exc}"
        except (TimeoutError, OSError) as exc:
            return False, f"Échec d'enregistrement : {exc}"

    def _on_toggle_demo(self, _btn: Gtk.Button) -> None:
        cur = bool(self.snapshot.get("demo_mode", False))
        ok, err = self._persist_state_toggle("demo_mode", not cur)
        if not ok:
            self._set_status(err)
            return
        self._refresh(force_rebuild=True)
        self._set_status("Mode Démo activé." if not cur else "Mode Démo désactivé (télémétrie réelle).")

    @staticmethod
    def _format_pace_info(raw: Any) -> tuple[str, str, str] | None:
        if raw is None or raw == "":
            return None
        detail = ""
        if isinstance(raw, dict):
            lvl = str(raw.get("level") or raw.get("status") or raw.get("state") or raw.get("pace") or "").lower().strip()
            detail = str(raw.get("label") or raw.get("summary") or "").strip()
            if not detail and raw.get("eta"):
                detail = f"Épuisement estimé : {raw['eta']}"
        else:
            lvl = str(raw).lower().strip()
        if not lvl:
            return None
        if lvl in ("critical", "crit", "danger", "alert", "critique", "over", "burn", "high"):
            return ("Rythme critique", "badge badge-red", detail)
        if lvl in ("warn", "warning", "elevated", "tight", "fast", "tendu", "rapide", "attention"):
            return ("Rythme tendu", "badge badge-yellow", detail)
        if lvl in ("ok", "good", "normal", "calm", "safe", "stable", "low", "slow", "fluide"):
            return ("Rythme OK", "badge badge-green", detail)
        return None

    def _on_toggle_auto_compact(self, _btn: Gtk.Button) -> None:
        cur = bool(self.snapshot.get("auto_compact", False))
        ok, err = self._persist_state_toggle("auto_compact", not cur)
        if not ok:
            self._set_status(err)
            return
        self._refresh(force_rebuild=True)
        self._set_status("Auto-compaction Iris activée." if not cur else "Auto-compaction Iris désactivée.")

    def _on_toggle_privacy(self, _sw: Gtk.Switch, active: bool) -> bool:
        target = bool(active)
        ok, err = self._persist_state_toggle("privacy_mode", target)
        if not ok:
            self._set_status(err)
            return True
        self._privacy_toggled_gen += 1
        self.snapshot["privacy_mode"] = target
        self._refresh(force_rebuild=False)
        self._set_status("Mode privé activé (titres et extraits masqués)." if target else "Mode privé désactivé.")
        GLib.idle_add(lambda: (self._rebuild_content() or False))
        return False

    # ─── TAB 5 : JOURNAL ────────────────────────────────────────────────────
    def _build_events_tab(self) -> None:
        events = self.snapshot.get("events", [])
        if not events:
            self.content_box.pack_start(
                make_label("Aucun événement live enregistré pour l'instant.\nLancez une session CEO ou activez le mode Démo pour voir les flux.", "card-meta", xalign=0.5, wrap=True),
                False,
                False,
                20,
            )
            return
        for ev in events:
            card = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
            card.get_style_context().add_class("card")
            kind = str(ev.get("kind") or "tool")
            b_cls = {"review": "badge badge-red", "context": "badge badge-teal", "dispatch": "badge badge-mauve", "stop": "badge badge-green"}.get(kind, "badge badge-blue")
            src_name = self.agents_by_id.get(ev.get("from", ""), {}).get("name", str(ev.get("from", "?"))).split()[0]
            dst_name = self.agents_by_id.get(ev.get("to", ""), {}).get("name", str(ev.get("to", "?"))).split()[0]
            top = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
            top.pack_start(make_label(kind.upper(), b_cls), False, False, 0)
            top.pack_start(make_label(f"{src_name} → {dst_name}", "card-title"), True, True, 0)
            top.pack_start(make_label(format_relative_time(float(ev.get("ts", 0))), "card-meta"), False, False, 0)
            card.pack_start(top, False, False, 0)
            card.pack_start(make_label(str(ev.get("label") or ""), "card-meta", ellipsize=True), False, False, 0)
            self.content_box.pack_start(card, False, False, 0)


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--tab", default="conversations", choices=["chat", "conversations", "agents", "context", "accounts", "events"])
    parser.add_argument("--agent", default=None)
    parser.add_argument("--conv", default=None)
    parser.add_argument("--prompt", default=None)
    parser.add_argument("--model", default=None, help="Modèle initial : auto, gemini ou ID explicite")
    args = parser.parse_args()

    ensure_runtime_dir()
    pid_file = RUNTIME_DIR / "panel.pid"
    pid_file.write_text(str(os.getpid()), encoding="utf-8")

    panel = ControlPanel(
        initial_tab=args.tab,
        selected_agent=args.agent,
        initial_conv_id=args.conv,
        initial_prompt=args.prompt,
        initial_model=args.model,
        on_quit=lambda: _shutdown(),
    )

    cmd_file = RUNTIME_DIR / "panel_cmd.json"
    stopped = False
    pending_shutdown = False
    pending_ipc = False

    def _shutdown() -> bool:
        nonlocal stopped
        if not stopped:
            stopped = True
            panel._close_dialogs()
            if not panel._is_shut_down:
                panel._is_shut_down = True
                panel.chat_view.shutdown()
                panel.join_background_threads(timeout=5.0)
            pid_file.unlink(missing_ok=True)
            cmd_file.unlink(missing_ok=True)
            Gtk.main_quit()
        return False

    def _handle_ipc() -> bool:
        payload: dict[str, Any] = {"action": "toggle"}
        try:
            if cmd_file.is_file():
                loaded = json.loads(cmd_file.read_text(encoding="utf-8"))
                if isinstance(loaded, dict):
                    payload = loaded
                cmd_file.unlink(missing_ok=True)
        except (OSError, json.JSONDecodeError):
            pass
        if payload.get("action") == "quit":
            return _shutdown()
        panel.apply_ipc_command(payload)
        return True

    if GLibUnix is not None:
        GLibUnix.signal_add(GLib.PRIORITY_DEFAULT, signal.SIGTERM, _shutdown)
        GLibUnix.signal_add(GLib.PRIORITY_DEFAULT, signal.SIGINT, _shutdown)
        GLibUnix.signal_add(GLib.PRIORITY_DEFAULT, signal.SIGUSR1, _handle_ipc)
    else:
        def _flag_shutdown(_signum, _frame) -> None:
            nonlocal pending_shutdown
            pending_shutdown = True

        def _flag_ipc(_signum, _frame) -> None:
            nonlocal pending_ipc
            pending_ipc = True

        def _poll_signals() -> bool:
            nonlocal pending_ipc
            if pending_shutdown:
                return _shutdown()
            if pending_ipc:
                pending_ipc = False
                return _handle_ipc()
            return True

        signal.signal(signal.SIGTERM, _flag_shutdown)
        signal.signal(signal.SIGINT, _flag_shutdown)
        signal.signal(signal.SIGUSR1, _flag_ipc)
        GLib.timeout_add(150, _poll_signals)
    try:
        Gtk.main()
    finally:
        if not panel._is_shut_down:
            panel._is_shut_down = True
            panel.chat_view.shutdown()
            panel.join_background_threads(timeout=5.0)
        pid_file.unlink(missing_ok=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
