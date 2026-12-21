"""Native agy stream-json chat client and transcript history loader for AGY OpenSpace HQ."""

from __future__ import annotations

import html
import json
import os
import re
import tempfile
import urllib.parse
import signal
import subprocess
import threading
import time
from pathlib import Path
from typing import Any, Callable

from core import telemetry as _telemetry
from core.telemetry import (
    BRAIN_DIR,
    MAX_TITLE_LEN,
    PROJECT_ROOT,
    UUID_RE,
    _MASKED_TITLE,
    _SHORT_TITLE_LINE_RE,
    _SHORT_TITLE_RE,
    _clean_title_piece,
    suggest_conversation_title,
)

_USER_REQ_RE = re.compile(r"<USER_REQUEST>\s*(.*?)\s*</USER_REQUEST>", re.S)

ATTACHMENTS_DIR = Path.home() / ".cache" / "agy-openspace" / "attachments"
_ATTACH_MARKER = "[Pièces jointes — utilise read_file sur ces chemins exacts pour les inspecter :]"
_SAFE_SCHEMES = {"file", "http", "https"}
_IMAGE_EXTS = {".png", ".jpg", ".jpeg", ".webp", ".gif", ".heic", ".heif", ".bmp"}

_FENCED_CODE_RE = re.compile(r"```[a-zA-Z0-9_+-]*\n(.*?)```", re.S)
_INLINE_CODE_RE = re.compile(r"`([^`\n]+)`")
_MD_LINK_RE = re.compile(r"\[([^\]\n]+)\]\(([^)\s]+)\)")
_BOLD_RE = re.compile(r"\*\*(.+?)\*\*")
_ITALIC_RE = re.compile(r"(?<![\w*])\*([^\s*][^*\n]*?[^\s*]|[^\s*])\*(?![\w*])")
_HEADING_RE = re.compile(r"^(#{1,4})\s+(.*)$")
_BULLET_RE = re.compile(r"^(\s*)[-*+]\s+(.*)$")
_QUOTE_RE = re.compile(r"^>\s?(.*)$")
_HR_RE = re.compile(r"^\s*(?:-{3,}|\*{3,}|_{3,})\s*$")


def format_file_size(num_bytes: int) -> str:
    n = max(0, int(num_bytes))
    if n >= 1024 * 1024:
        return f"{n / (1024 * 1024):.1f} Mo"
    if n >= 1024:
        return f"{max(1, round(n / 1024))} Ko"
    return f"{n} o"


def is_image_path(path: Path | str) -> bool:
    return Path(path).suffix.lower() in _IMAGE_EXTS


def is_safe_open_uri(uri: str) -> bool:
    try:
        parsed = urllib.parse.urlparse((uri or "").strip())
    except ValueError:
        return False
    return parsed.scheme.lower() in _SAFE_SCHEMES and bool(parsed.netloc or parsed.path)


def save_attachment_bytes(data: bytes, ext: str = ".png", prefix: str = "clip") -> Path:
    """Persist pasted clipboard bytes atomically in cache dir with 0700 permissions."""
    ATTACHMENTS_DIR.mkdir(parents=True, exist_ok=True)
    try:
        os.chmod(ATTACHMENTS_DIR, 0o700)
    except OSError:
        pass
    clean_ext = re.sub(r"[^a-zA-Z0-9.]", "", ext or ".png").lower()
    if not clean_ext.startswith("."):
        clean_ext = "." + (clean_ext or "png")
    stamp = time.strftime("%Y%m%d-%H%M%S")
    clean_prefix = re.sub(r"[^a-zA-Z0-9_-]", "", prefix or "clip") or "clip"
    fd, tmp_name = tempfile.mkstemp(prefix=f"{clean_prefix}-{stamp}-", suffix=clean_ext, dir=str(ATTACHMENTS_DIR))
    try:
        with os.fdopen(fd, "wb") as fh:
            fh.write(data)
        try:
            os.chmod(tmp_name, 0o600)
        except OSError:
            pass
        return Path(tmp_name)
    except Exception:
        try:
            os.unlink(tmp_name)
        except OSError:
            pass
        raise


def parse_uri_list(raw: str) -> list[Path]:
    """Decode text/uri-list into existing local file paths."""
    paths: list[Path] = []
    for line in (raw or "").splitlines():
        s = line.strip()
        if not s or s.startswith("#"):
            continue
        parsed = urllib.parse.urlparse(s)
        if parsed.scheme.lower() != "file":
            continue
        local = urllib.parse.unquote(parsed.path)
        p = Path(local)
        if p.is_file():
            paths.append(p)
    return paths


def compose_prompt_with_attachments(text: str, attachments: list[dict[str, Any]]) -> str:
    body = (text or "").strip()
    if not attachments:
        return body
    if not body:
        body = "Analyse les pièces jointes ci-dessous."
    lines = [body, "", _ATTACH_MARKER]
    for att in attachments:
        kind = "image" if att.get("kind") == "image" else "fichier"
        sz = format_file_size(int(att.get("size") or 0))
        lines.append(f"- {att['path']} ({kind}, {sz})")
    return "\n".join(lines)


def parse_user_attachments_from_prompt(text: str) -> tuple[str, list[str]]:
    """Split a saved USER_INPUT back into display text and attachment basenames."""
    raw = (text or "").strip()
    if _ATTACH_MARKER not in raw:
        return raw, []
    before, after = raw.split(_ATTACH_MARKER, 1)
    names: list[str] = []
    for line in after.splitlines():
        s = line.strip()
        if s.startswith("- "):
            item = s[2:].split(" (", 1)[0].strip()
            if item:
                names.append(Path(item).name)
    return before.strip(), names


def _format_inline_md(line: str) -> str:
    code_tokens: list[str] = []

    def _stash_code(match: re.Match[str]) -> str:
        idx = len(code_tokens)
        inner = html.escape(match.group(1), quote=False)
        code_tokens.append(f'<tt><span background="#181825" foreground="#94e2d5"> {inner} </span></tt>')
        return f"\x00IC{idx}\x00"

    work = _INLINE_CODE_RE.sub(_stash_code, line)
    work = html.escape(work, quote=False)

    link_tokens: list[str] = []

    def _stash_link(match: re.Match[str]) -> str:
        label = match.group(1)
        url_raw = html.unescape(match.group(2))
        if not is_safe_open_uri(url_raw):
            return match.group(0)
        idx = len(link_tokens)
        href = html.escape(url_raw, quote=True)
        link_tokens.append(f'<a href="{href}"><span foreground="#89b4fa">{label}</span></a>')
        return f"\x00LK{idx}\x00"

    work = _MD_LINK_RE.sub(_stash_link, work)
    work = _BOLD_RE.sub(r"<b>\1</b>", work)
    work = _ITALIC_RE.sub(r"<i>\1</i>", work)

    for idx, tok in enumerate(link_tokens):
        work = work.replace(f"\x00LK{idx}\x00", tok)
    for idx, tok in enumerate(code_tokens):
        work = work.replace(f"\x00IC{idx}\x00", tok)
    return work


def markdown_to_pango(text: str) -> str:
    """Convert common Markdown safely into GTK/Pango markup (Catppuccin Mocha)."""
    raw = (text or "").replace("\r\n", "\n")
    blocks: list[str] = []

    def _stash_block(match: re.Match[str]) -> str:
        idx = len(blocks)
        body = html.escape(match.group(1).rstrip("\n"), quote=False)
        blocks.append(f'<tt><span background="#11111b" foreground="#cdd6f4">{body}</span></tt>')
        return f"\n\x00CB{idx}\x00\n"

    work = _FENCED_CODE_RE.sub(_stash_block, raw)
    out_lines: list[str] = []
    for line in work.split("\n"):
        stripped = line.strip()
        if stripped.startswith("\x00CB") and stripped.endswith("\x00"):
            out_lines.append(stripped)
            continue
        if _HR_RE.match(line):
            out_lines.append('<span foreground="#45475a">────────────────────────</span>')
            continue
        hm = _HEADING_RE.match(line)
        if hm:
            lvl = len(hm.group(1))
            col = "#cba6f7" if lvl == 1 else ("#89b4fa" if lvl == 2 else "#b4befe")
            content = _format_inline_md(hm.group(2).strip())
            size_attr = ' size="large"' if lvl == 1 else (' size="medium"' if lvl == 2 else "")
            out_lines.append(f'<span foreground="{col}"{size_attr}><b>{content}</b></span>')
            continue
        bm = _BULLET_RE.match(line)
        if bm:
            indent = "  " * (len(bm.group(1)) // 2)
            out_lines.append(f'{indent}<span foreground="#89dceb">•</span> {_format_inline_md(bm.group(2))}')
            continue
        qm = _QUOTE_RE.match(line)
        if qm:
            out_lines.append(f'<span foreground="#a6adc8"><i>│ {_format_inline_md(qm.group(1))}</i></span>')
            continue
        out_lines.append(_format_inline_md(line))

    rendered = "\n".join(out_lines)
    for idx, tok in enumerate(blocks):
        rendered = rendered.replace(f"\x00CB{idx}\x00", tok)
    return rendered


def extract_user_text(raw: str) -> str:
    m = _USER_REQ_RE.search(raw or "")
    if m:
        return m.group(1).strip()
    return (raw or "").strip()


def load_conversation_history(conv_id: str, max_messages: int = 60, max_bytes: int = 262_144) -> list[dict[str, Any]]:
    """Read tail of transcript.jsonl into clean UI messages (user, assistant, tool)."""
    if not conv_id or not UUID_RE.fullmatch(conv_id.strip()):
        return []
    path = BRAIN_DIR / conv_id / ".system_generated" / "logs" / "transcript.jsonl"
    if not path.is_file():
        return []
    try:
        st = path.stat()
        with path.open("rb") as fh:
            if st.st_size > max_bytes:
                fh.seek(st.st_size - max_bytes)
                fh.readline()
            chunk = fh.read().decode("utf-8", errors="replace")
    except OSError:
        return []

    items: list[dict[str, Any]] = []
    for line in chunk.splitlines():
        if not line.strip():
            continue
        try:
            obj = json.loads(line)
        except json.JSONDecodeError:
            continue
        if not isinstance(obj, dict):
            continue
        stype = str(obj.get("type") or "")
        if stype == "USER_INPUT":
            txt = extract_user_text(str(obj.get("content") or ""))
            if txt:
                items.append({"role": "user", "text": txt, "ts": str(obj.get("created_at") or "")})
        elif stype == "PLANNER_RESPONSE":
            txt = str(obj.get("content") or "").strip()
            if txt:
                items.append({
                    "role": "assistant",
                    "text": txt,
                    "model": str(obj.get("model") or ""),
                    "input_tokens": int(obj.get("input_tokens") or 0),
                    "cache_read_tokens": int(obj.get("cache_read_tokens") or 0),
                    "output_tokens": int(obj.get("output_tokens") or 0),
                })
            else:
                # Tool-only planner turn -> compact pill if tool_calls present
                tcs = obj.get("tool_calls") or []
                if isinstance(tcs, list) and tcs:
                    names = [str(tc.get("name") or "") for tc in tcs if isinstance(tc, dict) and tc.get("name")]
                    if names:
                        summary = ", ".join(names[:3]) + (f" +{len(names) - 3}" if len(names) > 3 else "")
                        items.append({"role": "tool", "text": summary})
        elif stype == "ERROR":
            txt = str(obj.get("content") or "").strip()
            if txt:
                items.append({"role": "error", "text": txt[:400]})
    return items[-max_messages:]


def parse_stream_event(line: str) -> dict[str, Any] | None:
    raw = line.strip()
    if not raw or not raw.startswith("{"):
        return None
    try:
        obj = json.loads(raw)
        return obj if isinstance(obj, dict) else None
    except json.JSONDecodeError:
        return None


VALID_EFFORTS = ("low", "medium", "high", "xhigh")

HANDOFF_PROMPT = (
    "Produis une fiche de reprise ULTRA-COMPACTE (<= 24 lignes, zéro blabla, aucun appel d'outil) "
    "pour continuer cette conversation dans une session neuve :\n"
    "- **Titre court** : 3 à 6 mots descriptifs (sans markdown)\n"
    "- **Objectif** (1-2 lignes)\n"
    "- **Décisions validées**\n"
    "- **Fichiers modifiés / créés** (chemins exacts)\n"
    "- **État vérifié** (ce qui passe vs ouvert)\n"
    "- **Prochaine action immédiate**"
)

_SUITE_SUFFIX_RE = re.compile(r"(?:\s*\(suite(?:\s+\d+)?\))+\s*$", re.IGNORECASE)


def _clamp_title(text: str, max_len: int = MAX_TITLE_LEN) -> str:
    clean = " ".join(text.split()).strip()
    if len(clean) <= max_len:
        return clean
    cut = clean[:max_len]
    sp = cut.rfind(" ")
    if sp >= max_len // 2:
        cut = cut[:sp]
    return cut.rstrip(" ,;:-–—…").strip()


def build_handoff_title(
    handoff_text: str,
    source_title: str = "",
    source_is_custom: bool = False,
) -> str:
    """Derive a concise session title from a handoff sheet without extra LLM calls."""
    text = str(handoff_text or "")
    m = _SHORT_TITLE_RE.search(text)
    if m:
        extracted = _clamp_title(_clean_title_piece(m.group(1)), MAX_TITLE_LEN)
        if len(extracted) >= 4 and extracted.lower() != _MASKED_TITLE:
            return extracted

    clean_src = _SUITE_SUFFIX_RE.sub("", _clean_title_piece(source_title)).strip()
    if clean_src.lower() == _MASKED_TITLE:
        clean_src = ""
    suffix = " (suite)"
    if source_is_custom and clean_src:
        base = _clamp_title(clean_src, MAX_TITLE_LEN - len(suffix))
        if base:
            return f"{base}{suffix}"

    filtered_text = _SHORT_TITLE_LINE_RE.sub("", text).strip()
    if filtered_text:
        suggested = suggest_conversation_title("", fallback_text=filtered_text)
        clamped = _clamp_title(suggested, MAX_TITLE_LEN) if suggested else ""
        if clamped and clamped.lower() != _MASKED_TITLE:
            return clamped

    if clean_src:
        base = _clamp_title(clean_src, MAX_TITLE_LEN - len(suffix))
        if base:
            return f"{base}{suffix}"
    return "Suite de session"


def build_handoff_seed_prompt(handoff_text: str, prev_conv_id: str = "") -> str:
    ref = f" (suite de {prev_conv_id[:8]})" if prev_conv_id else ""
    return (
        f"Reprends ce chantier à partir de cette fiche de reprise{ref}. "
        "Garde la réponse initiale courte : confirme juste que tu es prêt et demande/exécute la suite.\n\n"
        f"{handoff_text.strip()}"
    )


def can_delete_handoff_source(
    src_conv_id: str,
    new_conv_id: str,
    new_turn_status: str,
    *,
    saw_result: bool = False,
    source_running: bool = False,
    source_modified: bool = False,
    require_persisted: bool = True,
    conversations_dir: Path | None = None,
) -> tuple[bool, str]:
    """Fail-closed guard before deleting a /compact source conversation."""
    if new_turn_status != "SUCCESS":
        if new_turn_status == "CANCELLED":
            return False, "Reprise interrompue : ancienne session conservée."
        return False, "Reprise échouée : ancienne session conservée."
    if not saw_result:
        return False, "Reprise non confirmée (résultat absent) : ancienne session conservée."
    src = (src_conv_id or "").strip().lower()
    new = (new_conv_id or "").strip().lower()
    if not UUID_RE.fullmatch(src) or not UUID_RE.fullmatch(new):
        return False, "ID de session invalide : ancienne session conservée."
    if src == new:
        return False, "Même session détectée : suppression annulée."
    if source_running:
        return False, "Ancienne session encore active : non supprimée."
    if source_modified:
        return False, "Ancienne session réutilisée : non supprimée."
    if require_persisted:
        cdir = conversations_dir if conversations_dir is not None else _telemetry.CONVERSATIONS_DIR
        if not cdir.is_dir():
            return False, "Répertoire des sessions introuvable : ancienne conservée."
        persisted = False
        for ext in (".db", ".db-wal", ".pb"):
            candidate = cdir / f"{new}{ext}"
            try:
                if candidate.is_file() and candidate.stat().st_size > 0:
                    persisted = True
                    break
            except OSError:
                continue
        if not persisted:
            return False, "Nouvelle session non enregistrée sur disque : ancienne conservée."
    return True, ""


def build_agy_command(
    prompt: str,
    agent_id: str | None = None,
    conv_id: str | None = None,
    effort: str | None = None,
) -> list[str]:
    cmd = ["agy"]
    if conv_id and UUID_RE.fullmatch(conv_id.strip()):
        cmd += ["--resume", conv_id.strip()]
    elif agent_id:
        cmd += ["--agent", agent_id.strip()]
    eff = (effort or "").strip().lower()
    if eff in VALID_EFFORTS:
        cmd += ["--effort", eff]
    cmd += ["-p", prompt, "--output-format", "stream-json"]
    return cmd


class AgyChatSession:
    """Streams multi-turn conversations via `agy -p ... --output-format stream-json`."""

    def __init__(self, cwd: Path = PROJECT_ROOT) -> None:
        self.cwd = cwd
        self._proc: subprocess.Popen[str] | None = None
        self._lock = threading.Lock()
        self._cancelled = False
        self._last_saw_result = False

    @property
    def is_running(self) -> bool:
        with self._lock:
            return self._proc is not None and self._proc.poll() is None

    @property
    def last_saw_result(self) -> bool:
        with self._lock:
            return self._last_saw_result

    def cancel(self) -> None:
        with self._lock:
            self._cancelled = True
            proc = self._proc
        if proc is not None and proc.poll() is None:
            try:
                proc.terminate()
                try:
                    proc.wait(timeout=1.5)
                except subprocess.TimeoutExpired:
                    proc.kill()
            except OSError:
                pass

    def send(
        self,
        prompt: str,
        agent_id: str | None,
        conv_id: str | None,
        *,
        on_init: Callable[[str, str], None] | None = None,
        on_text_delta: Callable[[str], None] | None = None,
        on_step: Callable[[str, str, str], None] | None = None,
        on_usage: Callable[[dict[str, Any]], None] | None = None,
        on_done: Callable[[str, str, str], None] | None = None,
        effort: str | None = None,
    ) -> None:
        """Start streaming turn in a background thread."""
        if self.is_running:
            if on_done:
                on_done("BUSY", "Une réponse est déjà en cours.", conv_id or "")
            return
        with self._lock:
            self._cancelled = False
            self._last_saw_result = False
        threading.Thread(
            target=self._run_worker,
            args=(prompt, agent_id, conv_id, effort, on_init, on_text_delta, on_step, on_usage, on_done),
            daemon=True,
        ).start()

    def _run_worker(
        self,
        prompt: str,
        agent_id: str | None,
        conv_id: str | None,
        effort: str | None,
        on_init,
        on_text_delta,
        on_step,
        on_usage,
        on_done,
    ) -> None:
        cmd = build_agy_command(prompt, agent_id=agent_id, conv_id=conv_id, effort=effort)
        final_cid = conv_id or ""
        final_status = "ERROR"
        final_error = ""
        stderr_lines: list[str] = []
        saw_result = False

        try:
            proc = subprocess.Popen(
                cmd,
                cwd=str(self.cwd) if self.cwd.is_dir() else None,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
                bufsize=1,
            )
            with self._lock:
                self._proc = proc

            def _drain_stderr() -> None:
                if proc.stderr is None:
                    return
                for err_line in proc.stderr:
                    s = err_line.strip()
                    if s and len(stderr_lines) < 10:
                        stderr_lines.append(s)

            err_thread = threading.Thread(target=_drain_stderr, daemon=True)
            err_thread.start()

            assert proc.stdout is not None
            for line in proc.stdout:
                ev = parse_stream_event(line)
                if not ev:
                    continue
                etype = str(ev.get("event") or "")
                if etype == "init":
                    cid = str(ev.get("conversation_id") or "")
                    init_info = ev.get("init") if isinstance(ev.get("init"), dict) else {}
                    ag = str(init_info.get("agent") or agent_id or "ceo")
                    if cid:
                        final_cid = cid
                    if on_init:
                        on_init(final_cid, ag)
                elif etype == "step_update":
                    su = ev.get("step_update") if isinstance(ev.get("step_update"), dict) else {}
                    stype = str(su.get("step_type") or "")
                    sstate = str(su.get("state") or "")
                    delta = su.get("text_delta")
                    if isinstance(delta, str) and delta and stype == "agent_response" and on_text_delta:
                        on_text_delta(delta)
                    if stype and stype not in ("user_input", "agent_response", "system_message"):
                        label = str(su.get("tool_name") or su.get("summary") or stype)
                        if on_step:
                            on_step(stype, sstate, label[:60])
                    usage = su.get("usage")
                    if isinstance(usage, dict) and on_usage:
                        on_usage(usage)
                elif etype == "result":
                    saw_result = True
                    res = ev.get("result") if isinstance(ev.get("result"), dict) else {}
                    final_cid = str(res.get("conversation_id") or final_cid)
                    final_status = str(res.get("status") or "SUCCESS")
                    final_error = str(res.get("error") or "")
                    usage = res.get("usage")
                    if isinstance(usage, dict) and on_usage:
                        on_usage(usage)

            proc.wait(timeout=5)
            err_thread.join(timeout=1.0)
            if self._cancelled:
                final_status = "CANCELLED"
                final_error = "Réponse interrompue."
            elif not saw_result:
                if proc.returncode == 0:
                    final_status = "SUCCESS"
                else:
                    final_status = "ERROR"
                    final_error = " | ".join(stderr_lines)[:260] or f"Code retour {proc.returncode}"
        except Exception as exc:
            final_status = "CANCELLED" if self._cancelled else "ERROR"
            final_error = str(exc)[:260]
        finally:
            with self._lock:
                self._proc = None
                self._last_saw_result = saw_result
            if on_done:
                on_done(final_status, final_error, final_cid)
