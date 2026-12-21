"""Integrated native GTK3 Catppuccin Mocha multi-tab parallel chat view for AGY OpenSpace HQ."""

from __future__ import annotations

import re
import subprocess
import threading
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable

import gi

gi.require_version("Gtk", "3.0")
gi.require_version("Gdk", "3.0")
gi.require_version("GdkPixbuf", "2.0")
from gi.repository import Gdk, GdkPixbuf, GLib, Gtk, Pango  # noqa: E402

from core.chat_client import (  # noqa: E402
    HANDOFF_PROMPT,
    AgyChatSession,
    build_handoff_seed_prompt,
    build_handoff_title,
    can_delete_handoff_source,
    compose_prompt_with_attachments,
    format_file_size,
    is_image_path,
    is_safe_open_uri,
    load_conversation_history,
    markdown_to_pango,
    parse_uri_list,
    parse_user_attachments_from_prompt,
    save_attachment_bytes,
)
from core.telemetry import (  # noqa: E402
    PROJECT_ROOT,
    delete_conversation,
    format_tokens,
    load_state,
    set_conversation_title,
)

MAX_ATTACHMENTS = 8
MAX_FILE_BYTES = 50 * 1024 * 1024
MAX_TABS = 10


@dataclass
class ChatTabState:
    tab_id: str
    session: AgyChatSession
    scroll: Gtk.ScrolledWindow
    msg_box: Gtk.Box
    agent_id: str = "ceo"
    effort: str = "auto"
    conv_id: str | None = None
    title: str = "Nouvelle"
    usage_text: str = ""
    draft_text: str = ""
    attachments: list[dict[str, Any]] = field(default_factory=list)
    streaming_outer: Gtk.Box | None = None
    streaming_label: Gtk.Label | None = None
    streaming_buffer: str = ""
    last_tool_chip: Gtk.Label | None = None
    has_unread: bool = False
    is_empty: bool = True
    turn_seq: int = 0


class ChatView(Gtk.Box):
    """Embedded multi-tab parallel chat interface powered by `agy --output-format stream-json`."""

    def __init__(
        self,
        roster: dict[str, Any],
        on_status: Callable[[str], None] | None = None,
        on_conversation_changed: Callable[[str], None] | None = None,
    ) -> None:
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        self.roster = roster
        self.agents_by_id = {a["id"]: a for a in roster["agents"]}
        self.on_status = on_status or (lambda _m: None)
        self.on_conversation_changed = on_conversation_changed or (lambda _cid: None)

        self._tab_seq = 0
        self._tabs: dict[str, ChatTabState] = {}
        self._tab_order: list[str] = []
        self._active_tab_id: str = ""
        self._agent_combo_locked = False
        self._effort_combo_locked = False
        self._deleting_convs: set[str] = set()
        self._delete_threads: set[threading.Thread] = set()

        self._build_ui()
        self._create_tab(agent_id="ceo", make_active=True)

    # ─── Backwards-compatible properties (mirror active tab) ──────────────
    @property
    def active_tab(self) -> ChatTabState:
        return self._tabs[self._active_tab_id]

    @property
    def session(self) -> AgyChatSession:
        return self.active_tab.session

    @property
    def current_conv_id(self) -> str | None:
        return self.active_tab.conv_id

    @property
    def current_conv_title(self) -> str:
        return self.active_tab.title

    @property
    def current_agent_id(self) -> str:
        return self.active_tab.agent_id

    def running_count(self) -> int:
        return sum(1 for t in self._tabs.values() if t.session.is_running)

    def has_any_running(self) -> bool:
        return any(t.session.is_running for t in self._tabs.values())

    def is_conv_running(self, conv_id: str) -> bool:
        target = (conv_id or "").strip().lower()
        if not target:
            return False
        return any(
            (t.conv_id or "").strip().lower() == target and t.session.is_running
            for t in self._tabs.values()
        )

    def find_tab_by_conv(self, conv_id: str) -> ChatTabState | None:
        target = (conv_id or "").strip().lower()
        if not target:
            return None
        for tid in self._tab_order:
            tab = self._tabs[tid]
            if (tab.conv_id or "").strip().lower() == target:
                return tab
        return None

    # ─── UI construction ──────────────────────────────────────────────────
    def _build_ui(self) -> None:
        # Parallel conversations tab strip
        tabs_outer = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=4)
        tabs_outer.get_style_context().add_class("chat-tabs-bar")

        tabs_scroll = Gtk.ScrolledWindow()
        tabs_scroll.set_policy(Gtk.PolicyType.AUTOMATIC, Gtk.PolicyType.NEVER)
        tabs_scroll.set_hexpand(True)
        self.tab_strip = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=4)
        tabs_scroll.add(self.tab_strip)
        tabs_outer.pack_start(tabs_scroll, True, True, 0)

        btn_add_tab = Gtk.Button(label="󰐕")
        btn_add_tab.set_tooltip_text("Nouvel onglet de conversation en parallèle")
        btn_add_tab.get_style_context().add_class("pill-btn")
        btn_add_tab.connect("clicked", lambda *_: self.start_new(self.current_agent_id, force_new_tab=True))
        tabs_outer.pack_start(btn_add_tab, False, False, 0)
        self.pack_start(tabs_outer, False, False, 0)

        # Header bar (Agent selector + actions for active tab)
        hdr = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        hdr.get_style_context().add_class("chat-header")

        self.agent_combo = Gtk.ComboBoxText()
        self.agent_combo.get_style_context().add_class("chat-combo")
        for ag in self.roster["agents"]:
            self.agent_combo.append(ag["id"], f"{ag['name']} • {ag.get('short_role', ag['role'])}")
        self.agent_combo.set_active_id("ceo")
        self.agent_combo.connect("changed", self._on_agent_changed)
        hdr.pack_start(self.agent_combo, False, False, 0)

        self.conv_lbl = Gtk.Label(label="Nouvelle discussion")
        self.conv_lbl.set_xalign(0.0)
        self.conv_lbl.set_ellipsize(Pango.EllipsizeMode.END)
        self.conv_lbl.get_style_context().add_class("card-meta")
        hdr.pack_start(self.conv_lbl, True, True, 2)

        self.effort_combo = Gtk.ComboBoxText()
        self.effort_combo.set_tooltip_text("Effort de raisonnement (économise les quotas 5h/7j sur Low/Med)")
        self.effort_combo.get_style_context().add_class("chat-combo")
        for eid, elbl in [
            ("auto", "Auto"),
            ("low", "Éco"),
            ("medium", "Équil."),
            ("high", "Haut"),
            ("xhigh", "Max"),
        ]:
            self.effort_combo.append(eid, elbl)
        self.effort_combo.set_active_id("auto")
        self.effort_combo.connect("changed", self._on_effort_changed)
        hdr.pack_start(self.effort_combo, False, False, 0)

        self.usage_lbl = Gtk.Label(label="")
        self.usage_lbl.get_style_context().add_class("badge")
        self.usage_lbl.get_style_context().add_class("badge-teal")
        hdr.pack_start(self.usage_lbl, False, False, 0)

        btn_compact = Gtk.Button(label="󰆦")
        btn_compact.set_tooltip_text("Handoff /compact → résume, ouvre un onglet neuf auto-titré et supprime l'ancienne session après succès de la reprise")
        btn_compact.get_style_context().add_class("pill-btn")
        btn_compact.connect("clicked", lambda *_: self.trigger_handoff_compact())
        hdr.pack_start(btn_compact, False, False, 0)

        btn_tty = Gtk.Button(label="")
        btn_tty.set_tooltip_text("Ouvrir cet onglet dans un terminal Kitty (optionnel)")
        btn_tty.get_style_context().add_class("pill-btn")
        btn_tty.connect("clicked", self._on_open_kitty_fallback)
        hdr.pack_start(btn_tty, False, False, 0)
        self.pack_start(hdr, False, False, 0)

        # Per-tab message stack (instant tab switch, preserves scroll & live streaming)
        self.msg_stack = Gtk.Stack()
        self.msg_stack.set_transition_type(Gtk.StackTransitionType.NONE)
        self.msg_stack.set_vexpand(True)
        self.pack_start(self.msg_stack, True, True, 0)

        # Attachments preview bar (scoped to active tab)
        self.attach_box = Gtk.FlowBox()
        self.attach_box.set_selection_mode(Gtk.SelectionMode.NONE)
        self.attach_box.set_max_children_per_line(4)
        self.attach_box.set_row_spacing(4)
        self.attach_box.set_column_spacing(6)
        self.attach_box.set_no_show_all(True)
        self.attach_box.get_style_context().add_class("attach-bar")
        self.pack_start(self.attach_box, False, False, 0)

        # Composer footer
        composer = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        composer.get_style_context().add_class("chat-composer")

        btn_attach = Gtk.Button(label="󰁦")
        btn_attach.set_tooltip_text("Joindre une image ou un fichier (ou Ctrl+V / glisser-déposer)")
        btn_attach.get_style_context().add_class("pill-btn")
        btn_attach.set_valign(Gtk.Align.END)
        btn_attach.connect("clicked", self._on_pick_attachments)
        composer.pack_start(btn_attach, False, False, 0)

        tv_scroll = Gtk.ScrolledWindow()
        tv_scroll.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        tv_scroll.set_min_content_height(46)
        tv_scroll.set_max_content_height(120)
        tv_scroll.set_hexpand(True)

        self.input_view = Gtk.TextView()
        self.input_view.set_wrap_mode(Gtk.WrapMode.WORD_CHAR)
        self.input_view.set_left_margin(8)
        self.input_view.set_right_margin(8)
        self.input_view.set_top_margin(6)
        self.input_view.set_bottom_margin(6)
        self.input_view.get_style_context().add_class("chat-input")
        self.input_view.connect("key-press-event", self._on_input_key_press)
        tv_scroll.add(self.input_view)
        composer.pack_start(tv_scroll, True, True, 0)

        self.send_btn = Gtk.Button(label="󰒊 Envoyer")
        self.send_btn.get_style_context().add_class("pill-btn")
        self.send_btn.get_style_context().add_class("pill-primary")
        self.send_btn.set_valign(Gtk.Align.END)
        self.send_btn.connect("clicked", self._on_send_or_cancel)
        composer.pack_start(self.send_btn, False, False, 0)
        self.pack_start(composer, False, False, 0)

        uri_target = Gtk.TargetEntry.new("text/uri-list", 0, 0)
        for widget in (self, self.input_view):
            widget.drag_dest_set(Gtk.DestDefaults.ALL, [uri_target], Gdk.DragAction.COPY)
            widget.connect("drag-data-received", self._on_drag_data_received)

        hint = Gtk.Label(label="Entrée : envoyer  •  Shift+Entrée : ligne  •  Ctrl+V / glisser / 󰁦 : PJ  •  + : parallèle")
        hint.set_xalign(0.0)
        hint.get_style_context().add_class("chat-hint")
        self.pack_start(hint, False, False, 0)

    # ─── Tab management ───────────────────────────────────────────────────
    def _create_tab(
        self,
        agent_id: str = "ceo",
        conv_id: str | None = None,
        title: str = "",
        make_active: bool = True,
        exclude_tab_id: str | None = None,
    ) -> ChatTabState:
        if len(self._tabs) >= MAX_TABS:
            # Recycle oldest idle tab if limit reached
            recyclable = next(
                (
                    self._tabs[tid]
                    for tid in self._tab_order
                    if not self._tabs[tid].session.is_running
                    and tid != self._active_tab_id
                    and tid != exclude_tab_id
                ),
                None,
            )
            if recyclable is not None:
                self._close_tab(recyclable.tab_id, allow_last=True)

        self._tab_seq += 1
        tid = f"tab-{self._tab_seq}"
        aid = agent_id if agent_id in self.agents_by_id else "ceo"

        scroll = Gtk.ScrolledWindow()
        scroll.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        scroll.set_vexpand(True)
        msg_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        msg_box.set_margin_top(6)
        msg_box.set_margin_bottom(8)
        msg_box.set_margin_start(4)
        msg_box.set_margin_end(4)
        scroll.add(msg_box)
        scroll.show_all()
        self.msg_stack.add_named(scroll, tid)

        ag_first = self.agents_by_id.get(aid, {}).get("name", "AGY").split()[0]
        tab = ChatTabState(
            tab_id=tid,
            session=AgyChatSession(cwd=PROJECT_ROOT),
            scroll=scroll,
            msg_box=msg_box,
            agent_id=aid,
            conv_id=conv_id,
            title=title or ag_first,
            is_empty=(conv_id is None),
        )
        self._tabs[tid] = tab
        self._tab_order.append(tid)

        if conv_id is None:
            self._render_empty_state(tab)
        if make_active or not self._active_tab_id:
            self._switch_tab(tid)
        else:
            self._render_tab_strip()
        return tab

    def _get_input_text(self) -> str:
        buf = self.input_view.get_buffer()
        start, end = buf.get_bounds()
        return buf.get_text(start, end, False)

    def _set_input_text(self, text: str) -> None:
        self.input_view.get_buffer().set_text(text)

    def _switch_tab(self, tab_id: str) -> None:
        if tab_id not in self._tabs:
            return
        if self._active_tab_id and self._active_tab_id in self._tabs:
            self._tabs[self._active_tab_id].draft_text = self._get_input_text()
        self._active_tab_id = tab_id
        tab = self._tabs[tab_id]
        tab.has_unread = False
        self.msg_stack.set_visible_child_name(tab_id)
        self._agent_combo_locked = True
        self.agent_combo.set_active_id(tab.agent_id)
        self._agent_combo_locked = False
        self._effort_combo_locked = True
        self.effort_combo.set_active_id(tab.effort)
        self._effort_combo_locked = False
        self._set_input_text(tab.draft_text)
        self._sync_header_for_active()
        self._render_attachments_bar()
        self._render_tab_strip()
        GLib.idle_add(self._scroll_to_bottom, tab)
        self.input_view.grab_focus()

    def _close_tab(self, tab_id: str, allow_last: bool = False) -> bool:
        tab = self._tabs.get(tab_id)
        if tab is None:
            return False
        if tab.session.is_running:
            self.on_status("Arrête cette tâche avant de fermer l'onglet.")
            return False
        if len(self._tabs) <= 1 and not allow_last:
            tab.conv_id = None
            tab.title = self.agents_by_id.get(tab.agent_id, {}).get("name", "AGY").split()[0]
            tab.usage_text = ""
            tab.draft_text = ""
            tab.attachments.clear()
            tab.is_empty = True
            self._set_input_text("")
            self._render_empty_state(tab)
            self._sync_header_for_active()
            self._render_attachments_bar()
            self._render_tab_strip()
            return True

        self.msg_stack.remove(tab.scroll)
        del self._tabs[tab_id]
        self._tab_order = [tid for tid in self._tab_order if tid != tab_id]
        if self._active_tab_id == tab_id and self._tab_order:
            self._active_tab_id = ""
            self._switch_tab(self._tab_order[-1])
        else:
            self._render_tab_strip()
        return True

    def _sync_header_for_active(self) -> None:
        tab = self.active_tab
        if tab.conv_id:
            self.conv_lbl.set_text(f"{tab.title} ({tab.conv_id[:8]})")
        else:
            ag_name = self.agents_by_id.get(tab.agent_id, {}).get("name", "AGY")
            self.conv_lbl.set_text(f"Nouvelle discussion • {ag_name.split()[0]}")
        self.usage_lbl.set_text(tab.usage_text)
        self._set_busy(tab.session.is_running)

    def _render_tab_strip(self) -> None:
        for child in self.tab_strip.get_children():
            self.tab_strip.remove(child)
        for tid in self._tab_order:
            tab = self._tabs[tid]
            box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=3)
            ctx = box.get_style_context()
            ctx.add_class("chat-tab")
            if tid == self._active_tab_id:
                ctx.add_class("chat-tab-active")
            if tab.session.is_running:
                ctx.add_class("chat-tab-running")
                prefix = "● "
            elif tab.has_unread:
                ctx.add_class("chat-tab-unread")
                prefix = "✓ "
            else:
                prefix = ""

            short = (tab.title or "Nouvelle").strip()
            if len(short) > 16:
                short = short[:15] + "…"
            sel = Gtk.Button(label=f"{prefix}{short}")
            sel.set_relief(Gtk.ReliefStyle.NONE)
            sel.get_style_context().add_class("chat-tab-btn")
            sel.connect("clicked", lambda _b, key=tid: self._switch_tab(key))
            box.pack_start(sel, False, False, 0)

            rm = Gtk.Button(label="×")
            rm.set_tooltip_text("Fermer cet onglet")
            rm.get_style_context().add_class("chat-tab-close")
            rm.connect("clicked", lambda _b, key=tid: self._close_tab(key))
            box.pack_start(rm, False, False, 0)
            box.show_all()
            self.tab_strip.pack_start(box, False, False, 0)
        self.tab_strip.show_all()

    # ─── Per-tab message rendering ────────────────────────────────────────
    def _clear_messages(self, tab: ChatTabState) -> None:
        tab.streaming_outer = None
        tab.streaming_label = None
        tab.streaming_buffer = ""
        tab.last_tool_chip = None
        for child in tab.msg_box.get_children():
            tab.msg_box.remove(child)

    def _scroll_to_bottom(self, tab: ChatTabState) -> bool:
        adj = tab.scroll.get_vadjustment()
        adj.set_value(max(0.0, adj.get_upper() - adj.get_page_size()))
        return False

    def _on_activate_link(self, _lbl: Gtk.Label, uri: str) -> bool:
        if is_safe_open_uri(uri):
            subprocess.Popen(
                ["xdg-open", uri],
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                start_new_session=True,
            )
            return True
        return False

    def _set_label_markdown(self, lbl: Gtk.Label, raw_text: str) -> None:
        markup = markdown_to_pango(raw_text)
        probe = re.sub(r"</?a(?:\s+[^>]*)?>", "", markup)
        try:
            ok, _attr, _txt, _accel = Pango.parse_markup(probe, -1, "\x00")
        except GLib.Error:
            ok = False
        if ok:
            lbl.set_markup(markup)
        else:
            lbl.set_text(raw_text)

    def _render_empty_state(self, tab: ChatTabState) -> None:
        self._clear_messages(tab)
        ag = self.agents_by_id.get(tab.agent_id, self.agents_by_id["ceo"])
        card = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        card.get_style_context().add_class("card")
        title = Gtk.Label(label=f"󰚩  {ag['name']} — {ag['role']}")
        title.set_xalign(0.0)
        title.get_style_context().add_class("card-title")
        card.pack_start(title, False, False, 0)

        motto = Gtk.Label(label=f"« {ag['motto']} »\n{ag['mission']}")
        motto.set_xalign(0.0)
        motto.set_line_wrap(True)
        motto.set_max_width_chars(64)
        motto.get_style_context().add_class("card-meta")
        card.pack_start(motto, False, False, 0)

        chips = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        for text, prompt in [
            ("󰏫 Reformuler", "Aide-moi à reformuler proprement ma prochaine demande."),
            ("󰘚 Contexte", "Fais un bilan rapide de la santé de mon contexte actuel."),
            ("󰄪 Quotas & usage", "Fais un point rapide sur mes quotas 5h/hebdo et ma consommation."),
        ]:
            b = Gtk.Button(label=text)
            b.get_style_context().add_class("pill-btn")
            b.connect("clicked", lambda _b, p=prompt, t=tab: self.send_prompt(p, tab=t))
            chips.pack_start(b, False, False, 0)
        card.pack_start(chips, False, False, 2)
        tab.msg_box.pack_start(card, False, False, 4)
        tab.msg_box.show_all()

    def _add_bubble(
        self,
        tab: ChatTabState,
        role: str,
        text: str,
        header: str = "",
        attachments: list[str] | None = None,
        use_markdown: bool = False,
    ) -> tuple[Gtk.Box, Gtk.Label]:
        outer = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=0)
        bubble = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)

        if role == "user":
            bubble.get_style_context().add_class("bubble-user")
            bubble.set_margin_start(64)
            outer.pack_end(bubble, False, False, 0)
        elif role == "tool":
            lbl = Gtk.Label(label=f"⚙  {text}")
            lbl.set_xalign(0.0)
            lbl.set_ellipsize(Pango.EllipsizeMode.END)
            lbl.get_style_context().add_class("bubble-tool")
            outer.pack_start(lbl, False, False, 2)
            tab.msg_box.pack_start(outer, False, False, 0)
            tab.msg_box.show_all()
            GLib.idle_add(self._scroll_to_bottom, tab)
            return outer, lbl
        elif role == "error":
            bubble.get_style_context().add_class("bubble-error")
            outer.pack_start(bubble, True, True, 0)
        else:
            bubble.get_style_context().add_class("bubble-agent")
            bubble.set_margin_end(40)
            if header:
                hl = Gtk.Label(label=header)
                hl.set_xalign(0.0)
                hl.get_style_context().add_class("bubble-header")
                bubble.pack_start(hl, False, False, 0)
            outer.pack_start(bubble, True, True, 0)

        if attachments:
            att_row = Gtk.FlowBox()
            att_row.set_selection_mode(Gtk.SelectionMode.NONE)
            att_row.set_max_children_per_line(3)
            att_row.set_column_spacing(4)
            att_row.set_row_spacing(3)
            for name in attachments:
                icon = "󰋩" if is_image_path(name) else "󰈙"
                chip = Gtk.Label(label=f"{icon} {name}")
                chip.set_ellipsize(Pango.EllipsizeMode.MIDDLE)
                chip.set_max_width_chars(24)
                chip.get_style_context().add_class("attach-chip-msg")
                att_row.add(chip)
            bubble.pack_start(att_row, False, False, 0)

        lbl = Gtk.Label()
        lbl.set_xalign(0.0)
        lbl.set_line_wrap(True)
        lbl.set_line_wrap_mode(Pango.WrapMode.WORD_CHAR)
        lbl.set_selectable(True)
        lbl.set_max_width_chars(72)
        if use_markdown and role == "assistant":
            lbl.connect("activate-link", self._on_activate_link)
            self._set_label_markdown(lbl, text)
        else:
            lbl.set_text(text)
            if role == "assistant":
                lbl.connect("activate-link", self._on_activate_link)
        bubble.pack_start(lbl, False, False, 0)
        tab.msg_box.pack_start(outer, False, False, 0)
        tab.msg_box.show_all()
        GLib.idle_add(self._scroll_to_bottom, tab)
        return outer, lbl

    # ─── Attachments (scoped to active tab) ───────────────────────────────
    def _clear_attachments(self, tab: ChatTabState | None = None) -> None:
        target = tab or self.active_tab
        target.attachments.clear()
        if target.tab_id == self._active_tab_id:
            self._render_attachments_bar()

    def _add_attachment_path(self, path: Path) -> bool:
        tab = self.active_tab
        try:
            resolved = path.resolve()
            if not resolved.is_file():
                self.on_status(f"Fichier introuvable : {path.name}")
                return False
            size = resolved.stat().st_size
        except OSError as exc:
            self.on_status(f"Erreur lecture fichier : {exc}")
            return False
        if size > MAX_FILE_BYTES:
            self.on_status(f"Fichier trop lourd (> 50 Mo) : {resolved.name}")
            return False
        if len(tab.attachments) >= MAX_ATTACHMENTS:
            self.on_status(f"Limite atteinte ({MAX_ATTACHMENTS} pièces jointes max).")
            return False
        spath = str(resolved)
        if any(a["path"] == spath for a in tab.attachments):
            return False
        tab.attachments.append(
            {
                "path": spath,
                "name": resolved.name,
                "kind": "image" if is_image_path(resolved) else "file",
                "size": size,
            }
        )
        self._render_attachments_bar()
        self.on_status(f"Pièce jointe ajoutée : {resolved.name} ({format_file_size(size)})")
        return True

    def _remove_attachment(self, path: str) -> None:
        tab = self.active_tab
        tab.attachments = [a for a in tab.attachments if a["path"] != path]
        self._render_attachments_bar()

    def _render_attachments_bar(self) -> None:
        for child in self.attach_box.get_children():
            self.attach_box.remove(child)
        atts = self.active_tab.attachments
        if not atts:
            self.attach_box.hide()
            return
        for att in atts:
            chip = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=5)
            chip.get_style_context().add_class("attach-chip")
            if att["kind"] == "image":
                try:
                    pb = GdkPixbuf.Pixbuf.new_from_file_at_scale(att["path"], 24, 24, True)
                    chip.pack_start(Gtk.Image.new_from_pixbuf(pb), False, False, 0)
                except GLib.Error:
                    chip.pack_start(Gtk.Label(label="󰋩"), False, False, 0)
            else:
                chip.pack_start(Gtk.Label(label="󰈙"), False, False, 0)

            lbl = Gtk.Label(label=f"{att['name']} ({format_file_size(att['size'])})")
            lbl.set_ellipsize(Pango.EllipsizeMode.MIDDLE)
            lbl.set_max_width_chars(24)
            chip.pack_start(lbl, False, False, 0)

            rm = Gtk.Button(label="×")
            rm.set_tooltip_text("Retirer")
            rm.get_style_context().add_class("attach-remove")
            rm.connect("clicked", lambda _b, p=att["path"]: self._remove_attachment(p))
            chip.pack_start(rm, False, False, 0)
            chip.show_all()
            self.attach_box.add(chip)
        self.attach_box.show()

    def _on_pick_attachments(self, _btn: Gtk.Button) -> None:
        dialog = Gtk.FileChooserDialog(
            title="Joindre des images ou fichiers",
            parent=self.get_toplevel() if isinstance(self.get_toplevel(), Gtk.Window) else None,
            action=Gtk.FileChooserAction.OPEN,
        )
        dialog.add_buttons(Gtk.STOCK_CANCEL, Gtk.ResponseType.CANCEL, "Joindre", Gtk.ResponseType.OK)
        dialog.set_select_multiple(True)
        filt_all = Gtk.FileFilter()
        filt_all.set_name("Tous les fichiers")
        filt_all.add_pattern("*")
        filt_img = Gtk.FileFilter()
        filt_img.set_name("Images (PNG, JPEG, WebP, GIF)")
        for pat in ("*.png", "*.jpg", "*.jpeg", "*.webp", "*.gif", "*.bmp", "*.heic"):
            filt_img.add_pattern(pat)
        dialog.add_filter(filt_all)
        dialog.add_filter(filt_img)
        resp = dialog.run()
        files = dialog.get_filenames() if resp == Gtk.ResponseType.OK else []
        dialog.destroy()
        for fname in files:
            self._add_attachment_path(Path(fname))

    def _on_drag_data_received(
        self,
        _widget: Gtk.Widget,
        _drag_ctx: Gdk.DragContext,
        _x: int,
        _y: int,
        selection: Gtk.SelectionData,
        _info: int,
        _time: int,
    ) -> None:
        uris = selection.get_uris() or []
        added = 0
        for uri in uris:
            for p in parse_uri_list(uri):
                if self._add_attachment_path(p):
                    added += 1
        if not added and selection.get_data():
            raw = selection.get_data().decode("utf-8", errors="ignore")
            for p in parse_uri_list(raw):
                self._add_attachment_path(p)

    def _try_paste_clipboard_attachment(self) -> bool:
        cb = Gtk.Clipboard.get(Gdk.SELECTION_CLIPBOARD)
        try:
            uris = cb.wait_for_uris()
        except Exception:
            uris = None
        if uris:
            added = sum(1 for uri in uris for p in parse_uri_list(uri) if self._add_attachment_path(p))
            if added:
                return True
        try:
            pixbuf = cb.wait_for_image()
        except Exception:
            pixbuf = None
        if pixbuf is not None:
            ok, data = pixbuf.save_to_bufferv("png", [], [])
            if ok and data:
                return self._add_attachment_path(save_attachment_bytes(bytes(data), ext=".png", prefix="clip"))
        try:
            types_proc = subprocess.run(["wl-paste", "--list-types"], capture_output=True, text=True, timeout=1.0)
            types = {ln.strip().lower() for ln in types_proc.stdout.splitlines() if ln.strip()}
        except (OSError, subprocess.TimeoutExpired):
            return False
        if "text/uri-list" in types:
            try:
                uri_proc = subprocess.run(["wl-paste", "-t", "text/uri-list"], capture_output=True, text=True, timeout=1.5)
                if any(self._add_attachment_path(p) for p in parse_uri_list(uri_proc.stdout)):
                    return True
            except (OSError, subprocess.TimeoutExpired):
                pass
        for mime, ext in [("image/png", ".png"), ("image/jpeg", ".jpg"), ("image/webp", ".webp"), ("image/gif", ".gif")]:
            if mime in types:
                try:
                    img_proc = subprocess.run(["wl-paste", "--no-newline", "-t", mime], capture_output=True, timeout=2.5)
                    if img_proc.returncode == 0 and img_proc.stdout:
                        return self._add_attachment_path(save_attachment_bytes(img_proc.stdout, ext=ext, prefix="clip"))
                except (OSError, subprocess.TimeoutExpired):
                    continue
        return False

    # ─── Public API (non-destructive parallel tabs) ───────────────────────
    def start_new(
        self,
        agent_id: str = "ceo",
        initial_prompt: str | None = None,
        force: bool = False,
        force_new_tab: bool = False,
    ) -> bool:
        aid = agent_id if agent_id in self.agents_by_id else "ceo"
        cur = self.active_tab
        if not force_new_tab and cur.is_empty and not cur.session.is_running and cur.conv_id is None and not cur.attachments:
            cur.agent_id = aid
            cur.title = self.agents_by_id.get(aid, {}).get("name", "AGY").split()[0]
            self._render_empty_state(cur)
            self._sync_header_for_active()
            self._agent_combo_locked = True
            self.agent_combo.set_active_id(aid)
            self._agent_combo_locked = False
            self._render_tab_strip()
            tab = cur
        else:
            tab = self._create_tab(agent_id=aid, make_active=True)
        if initial_prompt:
            self.send_prompt(initial_prompt, tab=tab)
        return True

    def open_conversation(self, conv_id: str, title: str = "", agent_id: str = "", force: bool = False) -> bool:
        if (conv_id or "").strip().lower() in self._deleting_convs:
            self.on_status("Suppression de cette session en cours — patiente un instant.")
            return False
        # 1. Already open in a tab -> just focus it immediately (keeps live stream untouched!)
        existing = self.find_tab_by_conv(conv_id)
        if existing is not None:
            self._switch_tab(existing.tab_id)
            if existing.session.is_running:
                self.on_status("Conversation déjà active — tâche en cours conservée.")
            else:
                self.on_status(f"Onglet actif : {existing.title[:36]}")
            return True

        # 2. Reuse current tab ONLY if completely idle & empty; otherwise open a NEW parallel tab
        cur = self.active_tab
        if cur.is_empty and not cur.session.is_running and cur.conv_id is None and not cur.attachments:
            tab = cur
            tab.conv_id = conv_id
            tab.title = title or conv_id[:8]
            if agent_id in self.agents_by_id:
                tab.agent_id = agent_id
            tab.is_empty = False
        else:
            tab = self._create_tab(agent_id=agent_id or "ceo", conv_id=conv_id, title=title or conv_id[:8], make_active=True)
            tab.is_empty = False

        self._clear_messages(tab)
        history = load_conversation_history(conv_id, max_messages=60)
        ag_name = self.agents_by_id.get(tab.agent_id, {}).get("name", "AGY")
        if not history:
            self._add_bubble(
                tab,
                "assistant",
                "Historique vide ou non disponible localement — envoie un message pour continuer cette conversation.",
                ag_name,
                use_markdown=True,
            )
        else:
            last_usage = None
            for msg in history:
                role = msg["role"]
                if role == "user":
                    body, att_names = parse_user_attachments_from_prompt(msg["text"])
                    self._add_bubble(tab, "user", body, attachments=att_names or None)
                elif role == "assistant":
                    self._add_bubble(tab, "assistant", msg["text"], ag_name, use_markdown=True)
                    if msg.get("input_tokens") or msg.get("cache_read_tokens"):
                        last_usage = msg
                elif role == "tool":
                    self._add_bubble(tab, "tool", msg["text"])
                elif role == "error":
                    self._add_bubble(tab, "error", msg["text"])
            if last_usage:
                tot = int(last_usage.get("input_tokens", 0)) + int(last_usage.get("cache_read_tokens", 0))
                tab.usage_text = f"{format_tokens(tot)} tok."

        self._switch_tab(tab.tab_id)
        n_run = self.running_count()
        extra = f" • {n_run} active(s) en parallèle" if n_run > 0 else ""
        self.on_status(f"Conversation ouverte : {tab.title[:30]}{extra}")
        return True

    def _on_agent_changed(self, combo: Gtk.ComboBoxText) -> None:
        if self._agent_combo_locked:
            return
        aid = combo.get_active_id()
        tab = self.active_tab
        if aid and aid in self.agents_by_id and aid != tab.agent_id:
            if tab.session.is_running or tab.conv_id is not None:
                # Open a fresh parallel tab for the selected agent instead of killing current one!
                self._agent_combo_locked = True
                combo.set_active_id(tab.agent_id)
                self._agent_combo_locked = False
                self._create_tab(agent_id=aid, make_active=True)
                self.on_status("Nouvel onglet ouvert pour cet agent.")
                return
            tab.agent_id = aid
            tab.title = self.agents_by_id[aid]["name"].split()[0]
            self._render_empty_state(tab)
            self._sync_header_for_active()
            self._render_tab_strip()

    def _on_input_key_press(self, _widget: Gtk.Widget, event: Gdk.EventKey) -> bool:
        if (event.state & Gdk.ModifierType.CONTROL_MASK) and event.keyval in (Gdk.KEY_v, Gdk.KEY_V):
            if self._try_paste_clipboard_attachment():
                return True
            return False
        if event.keyval in (Gdk.KEY_Return, Gdk.KEY_KP_Enter):
            if event.state & Gdk.ModifierType.SHIFT_MASK:
                return False
            self._on_send_or_cancel(None)
            return True
        return False

    def _on_effort_changed(self, combo: Gtk.ComboBoxText) -> None:
        if self._effort_combo_locked:
            return
        eid = combo.get_active_id()
        if eid:
            self.active_tab.effort = eid
            self.on_status(f"Effort défini : {combo.get_active_text()}")

    def trigger_handoff_compact(self, tab: ChatTabState | None = None, delete_source: bool = True) -> bool:
        target = tab or self.active_tab
        if target.session.is_running:
            self.on_status("Attends la fin du tour avant de compacter cette session.")
            return False
        if not target.conv_id:
            self.on_status("Session encore neuve : rien à compacter.")
            return False
        if target.conv_id.strip().lower() in self._deleting_convs:
            self.on_status("Suppression déjà en cours pour cette session.")
            return False
        old_cid = target.conv_id
        self.send_prompt(
            HANDOFF_PROMPT,
            tab=target,
            effort_override="low",
            on_handoff_source=old_cid,
            handoff_delete_source=delete_source,
        )
        return True

    def _on_send_or_cancel(self, _btn) -> None:
        tab = self.active_tab
        if tab.session.is_running:
            tab.session.cancel()
            self.on_status(f"Arrêt de « {tab.title[:24]} »…")
            return
        text = self._get_input_text().strip()
        if not text and not tab.attachments:
            return
        if text.lower() in ("/compact", "/handoff") and not tab.attachments:
            self._set_input_text("")
            tab.draft_text = ""
            self.trigger_handoff_compact(tab, delete_source=(text.lower() == "/compact"))
            return
        self._set_input_text("")
        tab.draft_text = ""
        self.send_prompt(text, tab=tab)

    def _set_busy(self, busy: bool) -> None:
        ctx = self.send_btn.get_style_context()
        if busy:
            self.send_btn.set_label("󰅖 Arrêter")
            ctx.remove_class("pill-primary")
            ctx.add_class("pill-danger")
        else:
            self.send_btn.set_label("󰒊 Envoyer")
            ctx.remove_class("pill-danger")
            ctx.add_class("pill-primary")

    def send_prompt(
        self,
        prompt: str,
        tab: ChatTabState | None = None,
        effort_override: str | None = None,
        on_handoff_source: str | None = None,
        auto_title: str | None = None,
        on_turn_done: Callable[[str, str, str], None] | None = None,
        handoff_delete_source: bool = True,
    ) -> None:
        target = tab or self.active_tab
        if (target.conv_id or "").strip().lower() in self._deleting_convs:
            self.on_status("Suppression de cette session en cours — patiente un instant.")
            return
        if target.session.is_running:
            self.on_status("Cet onglet est déjà en cours — ouvre un onglet « + » pour écrire en parallèle.")
            return
        target.turn_seq += 1
        pending_atts = list(target.attachments)
        self._clear_attachments(target)
        display_text = (prompt or "").strip() or "Analyse les pièces jointes ci-dessous."
        wire_prompt = compose_prompt_with_attachments(prompt, pending_atts)
        att_names = [a["name"] for a in pending_atts]
        desired_title = (auto_title or "").strip()
        title_applied = False
        done_retry = False

        if target.is_empty and len(target.msg_box.get_children()) == 1:
            first = target.msg_box.get_children()[0]
            if isinstance(first, Gtk.Box) and first.get_style_context().has_class("card"):
                target.msg_box.remove(first)
        target.is_empty = False

        self._add_bubble(target, "user", display_text, attachments=att_names or None)
        ag_name = self.agents_by_id.get(target.agent_id, {}).get("name", "AGY")
        target.streaming_buffer = ""
        target.streaming_outer, target.streaming_label = self._add_bubble(target, "assistant", "…", ag_name)
        target.last_tool_chip = None
        target.has_unread = False
        if not target.conv_id:
            target.title = (desired_title or display_text)[:28]

        if target.tab_id == self._active_tab_id:
            self._set_busy(True)
        self._render_tab_strip()
        n_run = self.running_count()
        self.on_status(f"{ag_name.split()[0]} réfléchit…" + (f" ({n_run + 1} en parallèle)" if n_run > 0 else ""))

        def _apply_auto_title(cid: str, from_done: bool = False) -> None:
            nonlocal title_applied, done_retry
            if not desired_title or title_applied or not cid:
                return
            title_applied = True
            if from_done:
                done_retry = True
            target.title = desired_title[:28]

            def _bg_title(target_cid: str = cid, label: str = desired_title, is_done: bool = from_done) -> None:
                try:
                    cur_state = load_state()
                    if isinstance(cur_state, dict) and cur_state.get("privacy_mode", False):
                        return
                except Exception:
                    pass
                ok, _msg = set_conversation_title(target_cid, label)
                if ok:
                    def _refresh_conv(c: str = target_cid) -> bool:
                        self.on_conversation_changed(c)
                        return False
                    GLib.idle_add(_refresh_conv)
                elif not is_done:
                    def _reset_title_flag() -> bool:
                        nonlocal title_applied
                        if not done_retry:
                            title_applied = False
                        return False
                    GLib.idle_add(_reset_title_flag)

            threading.Thread(target=_bg_title, daemon=True).start()

        def on_init(cid: str, ag: str) -> None:
            def _ui() -> bool:
                if cid:
                    target.conv_id = cid
                    _apply_auto_title(cid)
                    self.on_conversation_changed(cid)
                if ag in self.agents_by_id:
                    target.agent_id = ag
                if target.tab_id == self._active_tab_id:
                    self._sync_header_for_active()
                self._render_tab_strip()
                return False
            GLib.idle_add(_ui)

        def on_text_delta(delta: str) -> None:
            def _ui() -> bool:
                target.streaming_buffer += delta
                if target.streaming_label is not None:
                    target.streaming_label.set_text(target.streaming_buffer)
                if target.streaming_outer is not None:
                    target.msg_box.reorder_child(target.streaming_outer, -1)
                self._scroll_to_bottom(target)
                return False
            GLib.idle_add(_ui)

        def on_step(_stype: str, sstate: str, label: str) -> None:
            def _ui() -> bool:
                txt = f"{label} ({sstate.lower()})" if sstate else label
                if target.last_tool_chip is not None and sstate == "DONE":
                    target.last_tool_chip.set_text(f"✓  {label}")
                else:
                    _outer, tool_lbl = self._add_bubble(target, "tool", txt)
                    target.last_tool_chip = tool_lbl
                if target.streaming_outer is not None:
                    target.msg_box.reorder_child(target.streaming_outer, -1)
                GLib.idle_add(self._scroll_to_bottom, target)
                return False
            GLib.idle_add(_ui)

        def on_usage(usage: dict[str, Any]) -> None:
            def _ui() -> bool:
                inp = int(usage.get("input_tokens") or 0)
                cache = int(usage.get("cache_read_tokens") or 0)
                tot = inp + cache
                if tot > 0:
                    pct = round((cache / tot) * 100) if tot else 0
                    target.usage_text = f"{format_tokens(tot)} tok. • {pct}%"
                    if target.tab_id == self._active_tab_id:
                        self.usage_lbl.set_text(target.usage_text)
                return False
            GLib.idle_add(_ui)

        def on_done(status: str, err: str, cid: str) -> None:
            def _ui() -> bool:
                nonlocal done_retry
                if cid:
                    target.conv_id = cid
                    _apply_auto_title(cid, from_done=True)
                    done_retry = True
                    self.on_conversation_changed(cid)
                if target.streaming_outer is not None:
                    target.msg_box.reorder_child(target.streaming_outer, -1)
                if status == "SUCCESS":
                    if target.streaming_label is not None:
                        if target.streaming_buffer:
                            self._set_label_markdown(target.streaming_label, target.streaming_buffer)
                        else:
                            target.streaming_label.set_text("(Terminé)")
                    if target.tab_id != self._active_tab_id:
                        target.has_unread = True
                        self.on_status(f"Réponse prête dans « {target.title[:24]} ».")
                    else:
                        self.on_status("Réponse terminée.")
                    if on_handoff_source and not target.streaming_buffer.strip():
                        self.on_status("Fiche de reprise vide : aucune nouvelle session créée, ancienne conservée.")
                    elif on_handoff_source and target.streaming_buffer.strip():
                        try:
                            state = load_state()
                            if not isinstance(state, dict):
                                state = {}
                        except Exception:
                            state = {}
                        privacy_mode = bool(state.get("privacy_mode", False))
                        raw_titles = state.get("custom_titles", {})
                        custom_titles = raw_titles if isinstance(raw_titles, dict) else {}
                        src_cid = on_handoff_source.strip().lower()
                        existing_src_title = str(custom_titles.get(src_cid) or "").strip()
                        src_is_custom = bool(existing_src_title)
                        raw_src_title = existing_src_title or target.title
                        src_title = "" if raw_src_title.strip().lower() == "[masqué]" else raw_src_title
                        handoff_text = target.streaming_buffer
                        if privacy_mode:
                            new_title = "Session reprise"
                            auto_title_arg: str | None = None
                        else:
                            new_title = build_handoff_title(
                                handoff_text,
                                source_title=src_title,
                                source_is_custom=src_is_custom and bool(src_title),
                            )
                            auto_title_arg = new_title
                        src_tab = target
                        src_turn_seq = target.turn_seq
                        src_id_raw = on_handoff_source
                        seed_prompt = build_handoff_seed_prompt(handoff_text, on_handoff_source)
                        fresh = self._create_tab(
                            agent_id=target.agent_id,
                            make_active=True,
                            exclude_tab_id=target.tab_id,
                        )
                        fresh.effort = target.effort
                        self._effort_combo_locked = True
                        self.effort_combo.set_active_id(fresh.effort)
                        self._effort_combo_locked = False
                        fresh.title = new_title[:28]
                        if fresh.session.is_running or fresh.tab_id == target.tab_id:
                            self._set_input_text(seed_prompt)
                            self._render_tab_strip()
                            self.on_status(
                                f"Fiche prête : « {new_title} » (Entrée pour repartir) • ancienne session conservée"
                            )
                        elif not handoff_delete_source:
                            self.send_prompt(
                                seed_prompt,
                                tab=fresh,
                                effort_override="low",
                                auto_title=auto_title_arg,
                            )
                            if privacy_mode:
                                fresh.title = "Session reprise"
                                self._render_tab_strip()
                            self.on_status(
                                f"Reprise auto lancée : « {new_title} » • ancienne session conservée"
                            )
                        else:
                            def _delete_source_after_handoff(
                                new_status: str,
                                new_err: str,
                                new_cid: str,
                                *,
                                old_id: str = src_id_raw,
                                old_norm: str = src_cid,
                                old_tab: ChatTabState = src_tab,
                                old_turn_seq: int = src_turn_seq,
                                new_tab: ChatTabState = fresh,
                            ) -> None:
                                old_present = old_tab.tab_id in self._tabs
                                old_same_tab_modified = old_present and (
                                    old_tab.turn_seq != old_turn_seq
                                    or (old_tab.conv_id or "").strip().lower() != old_norm
                                )
                                has_other_tab = any(
                                    t.tab_id != old_tab.tab_id
                                    and (t.conv_id or "").strip().lower() == old_norm
                                    for t in self._tabs.values()
                                )
                                old_running = self.is_conv_running(old_norm) or (
                                    old_present and not old_same_tab_modified and old_tab.session.is_running
                                )
                                old_modified = old_same_tab_modified or has_other_tab
                                allowed, reason = can_delete_handoff_source(
                                    old_id,
                                    new_cid,
                                    new_status,
                                    saw_result=new_tab.session.last_saw_result,
                                    source_running=old_running,
                                    source_modified=old_modified,
                                )
                                if not allowed:
                                    if new_status == "ERROR" and new_err:
                                        self.on_status(f"{reason} ({new_err[:40]})")
                                    else:
                                        self.on_status(reason)
                                    return
                                if old_norm in self._deleting_convs:
                                    return
                                self._deleting_convs.add(old_norm)
                                self.on_status(f"Suppression de l'ancienne session {old_id[:8]}…")

                                def _bg_delete() -> None:
                                    try:
                                        ok, msg = delete_conversation(old_id)
                                    except Exception as exc:
                                        ok, msg = False, f"Erreur suppression : {exc}"
                                    cur_thread = threading.current_thread()

                                    def _after_delete() -> bool:
                                        try:
                                            if ok:
                                                self.on_conversation_changed(old_id)
                                                detached = False
                                                old_still_matches = (
                                                    old_tab.tab_id in self._tabs
                                                    and not old_tab.session.is_running
                                                    and (old_tab.conv_id or "").strip().lower() == old_norm
                                                    and old_tab.turn_seq == old_turn_seq
                                                )
                                                if old_still_matches:
                                                    is_viewing_old = self._active_tab_id == old_tab.tab_id
                                                    live_draft = (
                                                        self._get_input_text()
                                                        if is_viewing_old
                                                        else old_tab.draft_text
                                                    )
                                                    keep_open = (
                                                        is_viewing_old
                                                        or bool(live_draft.strip())
                                                        or bool(old_tab.attachments)
                                                        or len(self._tabs) <= 1
                                                    )
                                                    if keep_open:
                                                        old_tab.conv_id = None
                                                        old_tab.is_empty = False
                                                        self._add_bubble(
                                                            old_tab,
                                                            "tool",
                                                            "Session d'origine supprimée — contenu conservé ici.",
                                                        )
                                                        if is_viewing_old:
                                                            self._sync_header_for_active()
                                                        self._render_tab_strip()
                                                        detached = True
                                                    else:
                                                        self._close_tab(old_tab.tab_id)
                                                if new_tab.tab_id in self._tabs:
                                                    suffix = " (onglet détaché)" if detached else ""
                                                    self.on_status(
                                                        f"Reprise prête • ancienne session {old_id[:8]} supprimée{suffix}."
                                                    )
                                                else:
                                                    self.on_status(
                                                        f"Ancienne session {old_id[:8]} supprimée (onglet de reprise fermé)."
                                                    )
                                            else:
                                                self.on_status(f"Ancienne session conservée : {msg}")
                                        finally:
                                            self._deleting_convs.discard(old_norm)
                                            self._delete_threads.discard(cur_thread)
                                        return False

                                    GLib.idle_add(_after_delete)

                                del_thread = threading.Thread(target=_bg_delete, daemon=True)
                                self._delete_threads.add(del_thread)
                                del_thread.start()

                            self.send_prompt(
                                seed_prompt,
                                tab=fresh,
                                effort_override="low",
                                auto_title=auto_title_arg,
                                on_turn_done=_delete_source_after_handoff,
                            )
                            if privacy_mode:
                                fresh.title = "Session reprise"
                                self._render_tab_strip()
                            self.on_status(
                                f"Reprise auto lancée : « {new_title} » • suppression auto après succès de la reprise…"
                            )
                elif status == "CANCELLED":
                    if target.streaming_label is not None:
                        if target.streaming_buffer:
                            self._set_label_markdown(target.streaming_label, target.streaming_buffer)
                        else:
                            target.streaming_label.set_text("(Interrompu)")
                    self.on_status(f"« {target.title[:24]} » interrompu.")
                else:
                    self._add_bubble(target, "error", err or f"Statut : {status}")
                    if target.tab_id != self._active_tab_id:
                        target.has_unread = True
                    self.on_status(f"Erreur : {(err or status)[:50]}")
                target.streaming_label = None
                target.streaming_outer = None
                if target.tab_id == self._active_tab_id:
                    self._set_busy(False)
                    self.input_view.grab_focus()
                self._render_tab_strip()
                GLib.idle_add(self._scroll_to_bottom, target)
                if on_turn_done is not None:
                    on_turn_done(status, err, cid)
                return False
            GLib.idle_add(_ui)

        chosen_effort = effort_override if effort_override is not None else target.effort
        target.session.send(
            wire_prompt,
            agent_id=target.agent_id if target.conv_id is None else None,
            conv_id=target.conv_id,
            effort=None if chosen_effort == "auto" else chosen_effort,
            on_init=on_init,
            on_text_delta=on_text_delta,
            on_step=on_step,
            on_usage=on_usage,
            on_done=on_done,
        )

    def _on_open_kitty_fallback(self, _btn) -> None:
        tab = self.active_tab
        if (tab.conv_id or "").strip().lower() in self._deleting_convs:
            self.on_status("Suppression de cette session en cours — ouverture bloquée.")
            return
        if tab.conv_id:
            cmd = ["kitty", "--title", f"AGY • {tab.title[:32]}", "-d", str(PROJECT_ROOT), "-e", "agy", "--resume", tab.conv_id]
        else:
            cmd = ["kitty", "--title", f"AGY • {tab.agent_id}", "-d", str(PROJECT_ROOT), "-e", "agy", "--agent", tab.agent_id]
        subprocess.Popen(cmd, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)
        self.on_status("Terminal Kitty ouvert (optionnel).")

    def shutdown(self) -> None:
        for tab in list(self._tabs.values()):
            if tab.session.is_running:
                tab.session.cancel()
        for t in list(self._delete_threads):
            if t.is_alive():
                t.join(timeout=2.5)
