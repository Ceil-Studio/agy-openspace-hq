"""Telemetry, conversation management, and state helpers for AGY OpenSpace HQ."""

from __future__ import annotations

import datetime as dt
import json
import math
import os
import re
import signal
import sqlite3
import subprocess
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any

from core.hook_fast import (
    EVENTS_MAX_BYTES,
    EVENTS_PATH,
    LOCK_PATH,
    MAX_EVENTS,
    PROJECT_ROOT,
    RUNTIME_DIR,
    STATE_PATH,
    _atomic_write_json,
    _default_state,
    append_event,
    ensure_runtime_dir,
    load_state,
    redact_for_privacy,
    route_tool_to_agent,
    update_state,
)
from core import accounts as _accounts
from core import titles as _titles
from core.titles import load_custom_titles  # noqa: F401  (public re-export)
from core.model_router import (
    format_routing_line,
    get_third_party_status,
    model_provider,
    pick_dominant_model,
    resolve_effective_model,
)

ROSTER_PATH = PROJECT_ROOT / "config" / "roster.json"
APP_DATA_DIR = Path(os.environ.get("ANTIGRAVITY_APP_DATA_DIR", Path.home() / ".gemini" / "antigravity-cli"))
SUMMARIES_DB = APP_DATA_DIR / "conversation_summaries.db"
CONVERSATIONS_DIR = APP_DATA_DIR / "conversations"
BRAIN_DIR = APP_DATA_DIR / "brain"

USAGE_CACHE_PATH = RUNTIME_DIR / "usage_cache.json"
USAGE_INCR_PATH = RUNTIME_DIR / "usage_incr.json"
USAGE_CACHE_TTL = 60.0
QUOTA_CACHE_PATH = RUNTIME_DIR / "quota_cache.json"
QUOTA_CACHE_TTL = 180.0
WAYBAR_CACHE_PATH = RUNTIME_DIR / "waybar_cache.json"
EVENTS_TAIL_BYTES = 65_536
SNAPSHOT_SLOW_TTL = 10.0
_TRANSCRIPT_CACHE_MAX = 256
_USAGE_MAX_READ_BYTES = 2_000_000
_QUOTA_SHRINK_PRIOR_RATIO = 0.15

CONTEXT_REF_WINDOW = 250_000
HEAVY_SIZE_MB = 8.0
HEAVY_TOKENS = 120_000
AUTO_COMPACT_MIN_IDLE_SEC = 900.0
MAX_TITLE_LEN = _titles.MAX_TITLE_LEN
_SUGGEST_MAX_LEN = 56
_SUGGEST_MAX_READ_BYTES = 16_384

UUID_RE = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}", re.IGNORECASE)
HYPR_ADDR_RE = re.compile(r"^0x[0-9a-fA-F]+$")
_RESET_IN_RE = re.compile(r"^(?:(\d+)j)?(?:(\d+)h)?(?:(\d+)m|(?<=h)(\d+))?(?:(\d+)s)?$", re.I)
_USER_REQUEST_TAG_RE = re.compile(r"</?USER_REQUEST>", re.IGNORECASE)
_HTML_TAG_RE = re.compile(r"<[^>]{1,80}>")
_MD_LINK_RE = re.compile(r"\[([^\]]+)\]\((?:https?://|www\.)[^)]+\)", re.IGNORECASE)
_ANY_MD_LINK_RE = re.compile(r"\[([^\]\n]+)\]\(([^)\s]+)\)")
_URL_RE = re.compile(r"(?:https?://|www\.)\S+", re.IGNORECASE)
_SHORT_TITLE_RE = re.compile(
    r"(?:^|\n)[ \t]*(?:[-*•][ \t]*)?(?:#{1,4}[ \t]*)?(?:\*{1,2})?titre\s+court"
    r"[ \t]*(?::[ \t]*(?:\*{1,2})?|(?:\*{1,2})[ \t]*:[ \t]*(?:\*{1,2})?)[ \t]*([^\r\n]+)",
    re.IGNORECASE,
)
_SHORT_TITLE_LINE_RE = re.compile(
    r"^[ \t]*(?:[-*•][ \t]*)?(?:#{1,4}[ \t]*)?(?:\*{1,2})?titre\s+court"
    r"[ \t]*(?::[ \t]*(?:\*{1,2})?|(?:\*{1,2})[ \t]*:[ \t]*(?:\*{1,2})?)[ \t]*[^\r\n]*$",
    re.IGNORECASE | re.MULTILINE,
)
_MASKED_TITLE = "[masqué]"
_OBJECTIF_RE = re.compile(
    r"(?<![\w-])objectif\s*\*{0,2}\s*:\s*\*{0,2}[ \t]*(?:[\r\n]+[ \t]*)?([^\r\n]+)",
    re.IGNORECASE,
)
_SENTENCE_SPLIT_RE = re.compile(r"(?<=[.!?])\s+(?=[A-ZÀ-ÖØ-Þ])")
_POLITE_PREFIX_RE = re.compile(
    r"^(?:"
    r"(?:salut|bonjour|bonsoir|hello|hey|coucou|yo|tiens|"
    r"s'il\s+te\s+pla[îi]t|stp|merci(?:\s+d'avance)?(?:\s+(?:de|pour))?|"
    r"j'aimerais(?:\s+bien)?(?:\s+que\s+tu(?:\s+puisses)?|\s+qu'on(?:\s+puisse)?)?|"
    r"je\s+(?:voudrais|veux|souhaite)(?:\s+bien)?(?:\s+que\s+tu(?:\s+puisses)?)?|"
    r"est[- ]ce\s+que\s+tu\s+(?:peux|pourrais)|"
    r"est[- ]ce\s+qu'on\s+(?:peut|pourrait)|"
    r"(?:peux|pourrais)[- ]tu)(?:[\s,:;.!?]+|$)|"
    r"j'ai\s+un(?:\s+petit)?\s+(?:soucis?|probl[èe]me)"
    r"(?:\s+d'\s*|\s+(?:avec|sur|pour|de)(?:[\s,:;.!?]+|$)|(?:[\s,:;.!?]+|$))"
    r")[\s,:;.!?\-–—]*",
    re.IGNORECASE,
)
_POLITE_SUFFIX_RE = re.compile(
    r"[\s,;:.!?]*(?:s'il\s+te\s+pla[îi]t|stp|merci(?:\s+d'avance)?)[.!?\s]*$",
    re.IGNORECASE,
)
_TRAILING_STOPWORDS = frozenset({
    "à", "au", "aux", "avec", "ce", "ces", "cet", "cette", "d", "dans", "de",
    "des", "du", "en", "et", "l", "la", "le", "les", "ma", "mes", "mon", "ni",
    "ou", "par", "pour", "que", "qui", "sa", "sans", "se", "ses", "son", "sur",
    "ta", "tes", "ton", "un", "une", "vers",
})

_ROSTER_CACHE: tuple[tuple[Path, int, int], dict[str, Any]] | None = None
_TRANSCRIPT_METRICS_CACHE: dict[tuple[str, int, int], dict[str, Any]] = {}
_TRANSCRIPT_METRICS_LOCK = threading.Lock()
_SNAPSHOT_SLOW_CACHE: dict[str, Any] | None = None
_SNAPSHOT_CACHE_LOCK = threading.Lock()
_SNAPSHOT_CACHE_GEN = 0


def load_roster() -> dict[str, Any]:
    global _ROSTER_CACHE
    st = ROSTER_PATH.stat()
    key = (ROSTER_PATH, st.st_mtime_ns, st.st_size)
    if _ROSTER_CACHE is not None and _ROSTER_CACHE[0] == key:
        return _ROSTER_CACHE[1]
    with ROSTER_PATH.open("r", encoding="utf-8") as fh:
        data = json.load(fh)
    _ROSTER_CACHE = (key, data)
    return data


def read_events(limit: int = 40) -> list[dict[str, Any]]:
    """Read the most recent JSONL events from the last 64 KiB of events.jsonl."""
    try:
        with EVENTS_PATH.open("rb") as fh:
            st = os.fstat(fh.fileno())
            if st.st_size > EVENTS_TAIL_BYTES:
                fh.seek(st.st_size - EVENTS_TAIL_BYTES)
                fh.readline()  # discard partial first line
            lines = fh.read().decode("utf-8", errors="replace").splitlines()
    except OSError:
        return []
    out: list[dict[str, Any]] = []
    for raw in lines[-max(1, limit):]:
        if not raw.strip():
            continue
        try:
            obj = json.loads(raw)
            if isinstance(obj, dict):
                out.append(obj)
        except json.JSONDecodeError:
            continue
    return list(reversed(out))


def infer_agent_from_tool(tool_name: str, args: dict[str, Any] | None = None) -> tuple[str, str, str]:
    """Return (agent_id, event_kind, short_label) for a real tool call."""
    agent_id, kind, label, _source = route_tool_to_agent(tool_name, args)
    return agent_id, kind, label


def parse_iso_timestamp(value: str | None) -> float:
    if not value:
        return 0.0
    txt = str(value).strip()
    if not txt:
        return 0.0
    txt = txt.replace("Z", "+00:00")
    txt = re.sub(r"(\.\d{6})\d+", r"\1", txt)
    try:
        parsed = dt.datetime.fromisoformat(txt)
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=dt.timezone.utc)
        return parsed.timestamp()
    except ValueError:
        return 0.0


def format_relative_time(ts: float) -> str:
    if ts <= 0:
        return "inconnue"
    diff = max(0, time.time() - ts)
    if diff < 60:
        return "à l'instant"
    if diff < 3600:
        return f"il y a {int(diff // 60)} min"
    if diff < 86400:
        return f"il y a {int(diff // 3600)} h"
    days = int(diff // 86400)
    return "hier" if days == 1 else f"il y a {days} j"


def format_tokens(count: int) -> str:
    if count >= 1_000_000:
        return f"{count / 1_000_000:.2f}M"
    if count >= 1_000:
        return f"{count / 1_000:.1f}k"
    return str(count)


def context_health_bucket(input_tokens: int, size_mb: float = 0.0) -> tuple[str, str]:
    """Return (level_key, french_label) based on optimal efficiency threshold and DB size."""
    if input_tokens >= 320_000 or size_mb >= 60.0:
        return "critical", "Critique"
    if input_tokens >= 200_000 or size_mb >= 25.0:
        return "heavy", "Chargé"
    if input_tokens >= 100_000 or size_mb >= HEAVY_SIZE_MB:
        return "warm", "Tiède"
    return "optimal", "Optimal"


def parse_transcript_metrics(conv_id: str, transcript_path: str | Path | None = None) -> dict[str, Any]:
    cid = (conv_id or "").strip()
    path = Path(transcript_path) if transcript_path else (BRAIN_DIR / cid / ".system_generated" / "logs" / "transcript.jsonl")
    result: dict[str, Any] = {
        "exists": False,
        "input_tokens": 0,
        "cache_read_tokens": 0,
        "output_tokens": 0,
        "total_output_tokens": 0,
        "cache_hit_pct": 0.0,
        "last_model": "",
        "last_step_index": 0,
        "last_activity_ts": 0.0,
        "transcript_bytes": 0,
        "health": "optimal",
        "health_label": "Optimal",
    }
    if not cid and not transcript_path:
        return result
    if not path.is_file():
        return result
    try:
        st = path.stat()
        cache_key = (str(path), st.st_size, st.st_mtime_ns)
        with _TRANSCRIPT_METRICS_LOCK:
            cached = _TRANSCRIPT_METRICS_CACHE.get(cache_key)
        if cached is not None:
            return dict(cached)
        result["exists"] = True
        result["transcript_bytes"] = st.st_size
        result["last_activity_ts"] = st.st_mtime
        with path.open("rb") as fh:
            if st.st_size > 163_840:
                fh.seek(st.st_size - 163_840)
                fh.readline()  # discard partial first line
            chunk = fh.read().decode("utf-8", errors="replace")
    except OSError:
        return result

    total_out = 0
    for line in chunk.splitlines():
        if not line.strip():
            continue
        try:
            obj = json.loads(line)
        except json.JSONDecodeError:
            continue
        if not isinstance(obj, dict):
            continue
        step_idx = obj.get("step_index")
        if isinstance(step_idx, int) and step_idx > result["last_step_index"]:
            result["last_step_index"] = step_idx
        out_tok = obj.get("output_tokens")
        if isinstance(out_tok, int):
            total_out += out_tok
            result["output_tokens"] = out_tok
        inp_tok = obj.get("input_tokens")
        cache_tok = obj.get("cache_read_tokens")
        if isinstance(inp_tok, int) and inp_tok >= 0:
            result["input_tokens"] = inp_tok
        if isinstance(cache_tok, int) and cache_tok >= 0:
            result["cache_read_tokens"] = cache_tok
        if obj.get("model"):
            result["last_model"] = str(obj["model"])
        ts = parse_iso_timestamp(obj.get("created_at"))
        if ts > result["last_activity_ts"]:
            result["last_activity_ts"] = ts

    result["total_output_tokens"] = total_out
    denom = result["input_tokens"] + result["cache_read_tokens"]
    if denom > 0:
        result["cache_hit_pct"] = round((result["cache_read_tokens"] / denom) * 100.0, 1)
    level, label = context_health_bucket(result["input_tokens"] + result["cache_read_tokens"])
    result["health"] = level
    result["health_label"] = label
    with _TRANSCRIPT_METRICS_LOCK:
        if len(_TRANSCRIPT_METRICS_CACHE) >= _TRANSCRIPT_CACHE_MAX:
            _TRANSCRIPT_METRICS_CACHE.pop(next(iter(_TRANSCRIPT_METRICS_CACHE)))
        _TRANSCRIPT_METRICS_CACHE[cache_key] = dict(result)
    return result


def is_expected_pid(pid: int, needle: str) -> bool:
    """Verify that pid is alive and its /proc cmdline contains needle."""
    if not isinstance(pid, int) or isinstance(pid, bool) or pid <= 0 or not needle:
        return False
    try:
        os.kill(pid, 0)
    except OSError:
        return False
    try:
        cmdline = (
            Path(f"/proc/{pid}/cmdline")
            .read_bytes()
            .replace(b"\x00", b" ")
            .decode("utf-8", errors="replace")
        )
    except OSError:
        return False
    return needle in cmdline


def find_running_agy_processes() -> dict[str, list[dict[str, Any]]]:
    """Map conversation_id -> list of running CLI process descriptors from /proc."""
    mapping: dict[str, list[dict[str, Any]]] = {}
    proc_root = Path("/proc")
    for entry in proc_root.iterdir():
        if not entry.name.isdigit():
            continue
        pid = int(entry.name)
        try:
            raw_cmd = (entry / "cmdline").read_bytes()
        except OSError:
            continue
        if not raw_cmd:
            continue
        parts = [p.decode("utf-8", errors="replace") for p in raw_cmd.split(b"\x00") if p]
        if not parts:
            continue
        exe = os.path.basename(parts[0])
        if exe != "agy" and not (len(parts) > 1 and os.path.basename(parts[1]) == "agy"):
            continue
        # Never target the shared server daemon or helper subcommands
        if "server" in parts[1:3]:
            continue
        conv_ids: list[str] = []
        for idx, tok in enumerate(parts):
            if tok in ("--resume", "--conversation", "-r") and idx + 1 < len(parts):
                if UUID_RE.fullmatch(parts[idx + 1]):
                    conv_ids.append(parts[idx + 1].lower())
        for cid in conv_ids:
            mapping.setdefault(cid, []).append({"pid": pid, "cmdline": " ".join(parts[:6])})
    return mapping


def _conversation_size_bytes(conv_id: str) -> int:
    total = 0
    for suffix in (".db", ".db-wal", ".db-shm", ".pb"):
        p = CONVERSATIONS_DIR / f"{conv_id}{suffix}"
        try:
            if p.is_file():
                total += p.stat().st_size
        except OSError:
            pass
    return total


def _list_conversations_raw(
    limit: int = 100,
    state: dict[str, Any] | None = None,
) -> tuple[list[dict[str, Any]], dict[str, tuple[bool, bool]]]:
    """Read-only SQLite + /proc conversation scan returning rows and DB active flags."""
    running_procs = find_running_agy_processes()
    st_obj = state if state is not None else load_state()
    state_sessions = st_obj.get("sessions", {}) if isinstance(st_obj.get("sessions"), dict) else {}
    rows: list[dict[str, Any]] = []
    db_flags: dict[str, tuple[bool, bool]] = {}
    now = time.time()

    if SUMMARIES_DB.is_file():
        uri = f"file:{SUMMARIES_DB}?mode=ro"
        try:
            conn = sqlite3.connect(uri, uri=True, timeout=0.6)
            conn.row_factory = sqlite3.Row
            try:
                cursor = conn.execute(
                    """
                    SELECT conversation_id, title, preview, step_count, last_modified_time,
                           status, agent_name, parent_conversation_id, not_fully_idle, killed
                    FROM conversation_summaries
                    WHERE (parent_conversation_id IS NULL OR parent_conversation_id = '')
                    ORDER BY last_modified_time DESC
                    LIMIT ?
                    """,
                    (limit,),
                )
                for row in cursor:
                    cid = str(row["conversation_id"])
                    size_bytes = _conversation_size_bytes(cid)
                    size_mb = round(size_bytes / (1024 * 1024), 1)
                    mod_ts = parse_iso_timestamp(row["last_modified_time"])
                    db_status = str(row["status"] or "")
                    is_running_db = "RUNNING" in db_status and not row["killed"]
                    not_fully_idle = bool(row["not_fully_idle"])
                    db_flags[cid] = (is_running_db, not_fully_idle)
                    sess = state_sessions.get(cid, {}) if isinstance(state_sessions.get(cid), dict) else {}
                    sess_recent = (now - float(sess.get("updated_at", 0) or 0)) < 180
                    is_running_hook = bool(sess.get("active")) and sess_recent
                    procs = running_procs.get(cid.lower(), [])
                    is_active = bool(is_running_db or is_running_hook or not_fully_idle or procs)
                    agent_id = str(row["agent_name"] or sess.get("agent_id") or "")
                    title = str(row["title"] or row["preview"] or cid[:8]).strip()
                    if len(title) > 90:
                        title = title[:87] + "…"
                    health, health_label = context_health_bucket(0, size_mb)
                    if is_active:
                        metrics = parse_transcript_metrics(cid)
                        if metrics["exists"]:
                            health, health_label = context_health_bucket(
                                metrics["input_tokens"] + metrics["cache_read_tokens"], size_mb
                            )
                    else:
                        metrics = {}
                    rows.append(
                        {
                            "id": cid,
                            "title": title,
                            "step_count": int(row["step_count"] or 0),
                            "modified_ts": mod_ts,
                            "modified_rel": format_relative_time(mod_ts),
                            "size_bytes": size_bytes,
                            "size_mb": size_mb,
                            "is_active": is_active,
                            "has_process": bool(procs),
                            "pids": [p["pid"] for p in procs],
                            "agent_id": agent_id,
                            "health": health,
                            "health_label": health_label,
                            "metrics": metrics,
                        }
                    )
            finally:
                conn.close()
        except sqlite3.Error:
            pass

    return rows, db_flags


def list_conversations(limit: int = 100) -> list[dict[str, Any]]:
    """Fast read-only conversation list enriched with sizes, run state, and metrics."""
    rows, _flags = _list_conversations_raw(limit=limit)
    return rows


def set_conversation_title(conv_id: str, title: str) -> tuple[bool, str]:
    """Persist or reset a custom conversation title in the durable titles.json (never touches SQLite)."""
    raw_id = str(conv_id or "").strip()
    if not UUID_RE.fullmatch(raw_id):
        return False, "Identifiant de conversation invalide."
    try:
        clean = _titles.set_title(raw_id, title)
    except TimeoutError:
        return False, "Verrou titles.json occupé."
    except OSError as exc:
        return False, f"Écriture des titres impossible : {exc}"
    if not clean:
        return True, "Titre réinitialisé."
    return True, f"Titre mis à jour : {clean}"


def _unescape_json_fragment(frag: str) -> str:
    safe = re.sub(r"\\u[0-9a-fA-F]{0,3}$", "", frag)
    if (len(safe) - len(safe.rstrip("\\"))) % 2 == 1:
        safe = safe[:-1]
    try:
        return str(json.loads(f'"{safe}"'))
    except json.JSONDecodeError:
        return (
            safe.replace("\\n", "\n")
            .replace("\\r", "\r")
            .replace("\\t", "\t")
            .replace('\\"', '"')
            .replace("\\\\", "\\")
        )


def _extract_first_user_text(conv_id: str) -> str:
    """Read up to 16 KiB of transcript.jsonl to extract the first USER_INPUT content."""
    path = BRAIN_DIR / conv_id / ".system_generated" / "logs" / "transcript.jsonl"
    if not path.is_file():
        return ""
    try:
        with path.open("rb") as fh:
            raw = fh.read(_SUGGEST_MAX_READ_BYTES).decode("utf-8", errors="replace")
    except OSError:
        return ""
    for line in raw.splitlines():
        if not line.strip():
            continue
        try:
            obj = json.loads(line)
        except json.JSONDecodeError:
            if re.search(r'"type"\s*:\s*"USER_INPUT"', line[:300]):
                cm = re.search(r'"content"\s*:\s*"((?:\\.|[^"\\])*)', line)
                if cm:
                    return _unescape_json_fragment(cm.group(1))
            continue
        if isinstance(obj, dict) and obj.get("type") == "USER_INPUT":
            content = obj.get("content")
            if isinstance(content, str) and content.strip():
                return content
    return ""


def _read_sqlite_original_title(conv_id: str) -> str:
    """Read-only lookup of a conversation's SQLite title/preview (never writes)."""
    if not SUMMARIES_DB.is_file():
        return ""
    try:
        conn = sqlite3.connect(f"file:{SUMMARIES_DB}?mode=ro", uri=True, timeout=0.6)
        try:
            row = conn.execute(
                "SELECT title, preview FROM conversation_summaries WHERE lower(conversation_id) = ? LIMIT 1",
                (conv_id,),
            ).fetchone()
        finally:
            conn.close()
        if row:
            return str(row[0] or row[1] or "").strip()
    except sqlite3.Error:
        pass
    return ""


def _truncate_title_words(text: str, max_len: int = _SUGGEST_MAX_LEN) -> str:
    clean = " ".join(text.split()).strip(" ,;:.!?-–—/")
    if not clean:
        return ""
    if len(clean) > max_len:
        cut = clean[:max_len]
        if clean[max_len] != " ":
            sp = cut.rfind(" ")
            if sp > 0:
                cut = cut[:sp]
        clean = cut.rstrip(" ,;:.!?-–—/")
    words = clean.split()
    while len(words) > 1 and words[-1].lower().strip("'") in _TRAILING_STOPWORDS:
        words.pop()
    clean = " ".join(words).rstrip(" ,;:.!?-–—/")
    if not clean:
        return ""
    return clean[0].upper() + clean[1:]


def _sanitize_title_text(raw: str) -> str:
    txt = str(raw or "").replace("’", "'")
    txt = _USER_REQUEST_TAG_RE.sub(" ", txt)
    txt = _MD_LINK_RE.sub(r"\1", txt)
    txt = _URL_RE.sub(" ", txt)
    txt = _HTML_TAG_RE.sub(" ", txt)
    txt = txt.replace("`", "").replace("**", "").replace("__", "")
    txt = re.sub(r"^\s*(?:#{1,6}\s+|>\s*|[-*•]+\s+|\d+[.)]\s+)+", "", txt)
    txt = re.sub(r"(?<!\w)[*_]+|[*_]+(?!\w)", "", txt)
    txt = " ".join(txt.split())
    for _ in range(6):
        nxt = _POLITE_PREFIX_RE.sub("", txt, count=1).strip()
        if nxt == txt:
            break
        txt = nxt
    txt = _POLITE_SUFFIX_RE.sub("", txt).strip()
    return _truncate_title_words(txt, _SUGGEST_MAX_LEN)


def _clean_title_piece(raw: str) -> str:
    txt = _ANY_MD_LINK_RE.sub(r"\1", str(raw or ""))
    txt = txt.replace("`", "").replace("**", "").replace("__", "")
    txt = re.sub(r"(?<!\w)[*_]+|[*_]+(?!\w)", "", txt)
    txt = " ".join(txt.split())
    for _ in range(2):
        txt = txt.strip(" \t\"'«»“”")
        txt = re.sub(r"(?:…|\.{3,})\s*$", "", txt)
    return txt.strip()


def _clean_title_candidate(raw: str) -> str:
    text = str(raw or "").replace("’", "'")
    text = _USER_REQUEST_TAG_RE.sub("\n", text)
    m_short = _SHORT_TITLE_RE.search(text)
    if m_short:
        cleaned_short = _truncate_title_words(_clean_title_piece(m_short.group(1)), _SUGGEST_MAX_LEN)
        if len(cleaned_short) >= 4 and cleaned_short.lower() != _MASKED_TITLE:
            return cleaned_short
    text_no_short = _SHORT_TITLE_LINE_RE.sub("", text)
    m = _OBJECTIF_RE.search(text_no_short)
    if m:
        first_sentence = _SENTENCE_SPLIT_RE.split(m.group(1).strip(), maxsplit=1)[0]
        cleaned = _sanitize_title_text(first_sentence)
        if cleaned:
            return cleaned
    for line in text_no_short.splitlines():
        cleaned = _sanitize_title_text(line)
        if cleaned:
            return cleaned
    return ""


def suggest_conversation_title(conv_id: str, fallback_text: str = "") -> str:
    """Suggest a concise title locally (0 LLM / 0 quota) from transcript, fallback, or SQLite."""
    raw_id = str(conv_id or "").strip().lower()
    is_uuid = bool(UUID_RE.fullmatch(raw_id))
    if is_uuid:
        transcript_text = _extract_first_user_text(raw_id)
        if transcript_text:
            suggested = _clean_title_candidate(transcript_text)
            if suggested:
                return suggested
    if fallback_text:
        suggested = _clean_title_candidate(str(fallback_text))
        if suggested:
            return suggested
    if is_uuid:
        orig = _read_sqlite_original_title(raw_id)
        if orig:
            suggested = _clean_title_candidate(orig)
            if suggested:
                return suggested
    return ""


def format_countdown(iso_value: str | None, now: float | None = None) -> str:
    """Format an ISO reset timestamp into a compact French countdown (ex: '4h38', '6j23h')."""
    ts = parse_iso_timestamp(iso_value)
    if ts <= 0:
        return ""
    ref = time.time() if now is None else now
    rem = int(max(0, ts - ref))
    if rem == 0:
        return "maintenant"
    days, rem = divmod(rem, 86400)
    hours, rem = divmod(rem, 3600)
    mins = rem // 60
    if days > 0:
        return f"{days}j{hours:02d}h"
    if hours > 0:
        return f"{hours}h{mins:02d}"
    return f"{max(1, mins)}m"


def parse_agy_usage_json(raw: str, now: float | None = None) -> dict[str, Any]:
    """Parse `agy usage --json` output into clean remaining % buckets for Gemini & 3P."""
    ts_now = time.time() if now is None else now
    result: dict[str, Any] = {
        "ok": False,
        "updated_at": ts_now,
        "error": "",
        "gemini": {},
        "third_party": {},
    }
    try:
        payload = json.loads(raw)
    except (json.JSONDecodeError, TypeError) as exc:
        result["error"] = f"JSON invalide : {exc}"
        return result
    if not isinstance(payload, dict) or payload.get("status") != "SUCCESS":
        result["error"] = str(payload.get("status") if isinstance(payload, dict) else "réponse invalide")
        return result
    groups = ((payload.get("command") or {}).get("data") or {}).get("groups") or []
    for grp in groups:
        if not isinstance(grp, dict):
            continue
        gname = str(grp.get("name") or "").lower()
        target_key = "gemini" if "gemini" in gname else ("third_party" if ("claude" in gname or "gpt" in gname) else "")
        if not target_key:
            continue
        gdata: dict[str, Any] = {"name": str(grp.get("name") or target_key)}
        for bucket in grp.get("buckets") or []:
            if not isinstance(bucket, dict):
                continue
            win = str(bucket.get("window") or "")
            frac = bucket.get("remaining_fraction")
            if not isinstance(frac, (int, float)):
                continue
            pct = round(max(0.0, min(1.0, float(frac))) * 100.0, 1)
            reset_iso = str(bucket.get("reset_time") or "")
            if win == "5h":
                gdata["five_hour_remaining_pct"] = pct
                gdata["five_hour_reset_time"] = reset_iso
                gdata["five_hour_reset_in"] = format_countdown(reset_iso, ts_now)
            elif win == "weekly":
                gdata["weekly_remaining_pct"] = pct
                gdata["weekly_reset_time"] = reset_iso
                gdata["weekly_reset_in"] = format_countdown(reset_iso, ts_now)
        if gdata:
            result[target_key] = gdata
    result["ok"] = bool(result["gemini"] or result["third_party"])
    return result


def get_cached_quota() -> dict[str, Any]:
    """Read cached account quota synchronously without network stalls."""
    if QUOTA_CACHE_PATH.is_file():
        try:
            data = json.loads(QUOTA_CACHE_PATH.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                now = time.time()
                # Keep countdown labels fresh relative to current wall clock
                for key in ("gemini", "third_party"):
                    grp = data.get(key)
                    if isinstance(grp, dict):
                        if grp.get("five_hour_reset_time"):
                            grp["five_hour_reset_in"] = format_countdown(grp["five_hour_reset_time"], now)
                        if grp.get("weekly_reset_time"):
                            grp["weekly_reset_in"] = format_countdown(grp["weekly_reset_time"], now)
                return data
        except (OSError, json.JSONDecodeError):
            pass
    return {"ok": False, "updated_at": 0.0, "error": "", "gemini": {}, "third_party": {}}


def _parse_reset_in_hours(reset_in: str | None) -> float | None:
    """Parse a compact French countdown ('4h38', '6j23h', '12m', '30s', 'maintenant') into hours."""
    if not reset_in:
        return None
    raw = str(reset_in).strip().lower()
    if not raw:
        return None
    if raw == "maintenant":
        return 0.0
    match = _RESET_IN_RE.fullmatch(raw)
    if not match or not any(match.groups()):
        return None
    days = int(match.group(1) or 0)
    hours = int(match.group(2) or 0)
    mins = int(match.group(3) or match.group(4) or 0)
    secs = int(match.group(5) or 0)
    return days * 24.0 + hours + (mins / 60.0) + (secs / 3600.0)


def compute_quota_pace(
    remaining_pct: float | None,
    reset_in: str | None,
    window_hours: float,
) -> dict[str, Any]:
    """Estimate quota burn pace with Bayesian shrinkage when elapsed_ratio < 0.15."""
    unknown: dict[str, Any] = {
        "pace": "unknown",
        "projected_used_pct": None,
        "eta_hours": None,
        "label": "Indéterminé",
    }
    if (
        remaining_pct is None
        or isinstance(remaining_pct, bool)
        or not isinstance(remaining_pct, (int, float))
        or not math.isfinite(float(remaining_pct))
        or isinstance(window_hours, bool)
        or not math.isfinite(float(window_hours))
        or float(window_hours) <= 0.0
    ):
        return unknown
    rem_hours = _parse_reset_in_hours(reset_in)
    if rem_hours is None:
        return unknown

    win_h = float(window_hours)
    rem_pct = max(0.0, min(100.0, float(remaining_pct)))
    used_pct = 100.0 - rem_pct
    rem_hours = max(0.0, min(win_h, rem_hours))
    elapsed_hours = win_h - rem_hours
    elapsed_ratio = elapsed_hours / win_h

    if rem_pct <= 0.0:
        eff_rate = (used_pct / 100.0) / max(elapsed_ratio, _QUOTA_SHRINK_PRIOR_RATIO)
        projected = max(100.0, round(eff_rate * 100.0, 1))
        return {"pace": "critical", "projected_used_pct": projected, "eta_hours": 0.0, "label": "Épuisé"}

    if used_pct <= 0.0:
        return {"pace": "ok", "projected_used_pct": 0.0, "eta_hours": None, "label": "Stable (0% proj.)"}

    used_ratio = used_pct / 100.0
    if elapsed_ratio < _QUOTA_SHRINK_PRIOR_RATIO:
        eff_rate = (used_ratio + _QUOTA_SHRINK_PRIOR_RATIO) / (elapsed_ratio + _QUOTA_SHRINK_PRIOR_RATIO)
    else:
        eff_rate = used_ratio / elapsed_ratio

    projected = round(eff_rate * 100.0, 1)
    burn_pct_per_h = (eff_rate * 100.0) / win_h
    eta_hours = round(rem_pct / burn_pct_per_h, 1) if burn_pct_per_h > 0.0 else None

    if projected >= 130.0:
        pace = "critical"
        label = f"Critique ({projected:.0f}% proj.)"
    elif projected >= 105.0:
        pace = "warn"
        label = f"Tendu ({projected:.0f}% proj.)"
    else:
        pace = "ok"
        label = f"Stable ({projected:.0f}% proj.)"
    return {
        "pace": pace,
        "projected_used_pct": projected,
        "eta_hours": eta_hours,
        "label": label,
    }


def _enrich_usage_quota_and_pace(summary: dict[str, Any]) -> dict[str, Any]:
    out = dict(summary)
    quota = get_cached_quota()
    gem = quota.get("gemini") if isinstance(quota.get("gemini"), dict) else {}
    tp = quota.get("third_party") if isinstance(quota.get("third_party"), dict) else {}
    out["quota"] = quota
    out["gemini_5h_pace"] = compute_quota_pace(
        gem.get("five_hour_remaining_pct"),
        gem.get("five_hour_reset_in"),
        5.0,
    )
    out["gemini_7d_pace"] = compute_quota_pace(
        gem.get("weekly_remaining_pct"),
        gem.get("weekly_reset_in"),
        168.0,
    )
    out["third_party_5h_pace"] = compute_quota_pace(
        tp.get("five_hour_remaining_pct"),
        tp.get("five_hour_reset_in"),
        5.0,
    )
    out["third_party_7d_pace"] = compute_quota_pace(
        tp.get("weekly_remaining_pct"),
        tp.get("weekly_reset_in"),
        168.0,
    )
    tp_status = get_third_party_status(quota)
    rec = resolve_effective_model(requested_model="auto", agent_tier="pro", quota=quota)
    out["routing"] = {
        **tp_status,
        "recommended_model": rec["model"],
        "recommended_label": rec["label"],
    }
    out["subagent_calls"] = int(out.get("subagent_calls", 0) or 0)
    return out


def refresh_account_quota(force: bool = False) -> dict[str, Any]:
    """Fetch official account quota via `agy usage --json` and atomically update cache."""
    now = time.time()
    if not force and QUOTA_CACHE_PATH.is_file():
        try:
            age = now - QUOTA_CACHE_PATH.stat().st_mtime
            if 0 <= age < QUOTA_CACHE_TTL:
                cached = get_cached_quota()
                if cached.get("ok"):
                    return cached
        except OSError:
            pass
    try:
        epoch_before = int(_accounts.get_active_account_meta().get("epoch", 0) or 0)
    except Exception:
        epoch_before = 0
    try:
        proc = subprocess.run(
            ["agy", "usage", "--json"],
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            timeout=15,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        existing = get_cached_quota()
        existing["error"] = f"Quota indisponible : {exc}"
        return existing

    parsed = parse_agy_usage_json(proc.stdout, now=now)
    if not parsed.get("ok"):
        existing = get_cached_quota()
        existing["error"] = parsed.get("error") or (proc.stderr.strip()[:120] or "Échec agy usage")
        return existing

    try:
        epoch_after = int(_accounts.get_active_account_meta().get("epoch", 0) or 0)
    except Exception:
        epoch_after = epoch_before
    if epoch_after != epoch_before:
        existing = get_cached_quota()
        existing["error"] = "Compte modifié pendant le rafraîchissement du quota (résultat ignoré)."
        return existing

    try:
        _atomic_write_json(QUOTA_CACHE_PATH, parsed)
    except OSError:
        pass
    try:
        _accounts.save_quota_snapshot_for_active(parsed, expected_epoch=epoch_before)
    except Exception:
        pass
    return parsed


def _load_usage_incr_cache() -> dict[str, dict[str, Any]]:
    try:
        data = json.loads(USAGE_INCR_PATH.read_text(encoding="utf-8"))
        if isinstance(data, dict) and isinstance(data.get("files"), dict):
            return data["files"]
    except (OSError, json.JSONDecodeError):
        pass
    return {}


def _scan_transcript_usage_incremental(
    tf: Path,
    mtime: float,
    prev: dict[str, Any] | None,
) -> dict[str, Any] | None:
    """Incrementally parse PLANNER_RESPONSE lines using (inode, size, offset, partial)."""
    try:
        st = tf.stat()
    except OSError:
        return None

    inode = int(st.st_ino)
    size = int(st.st_size)
    can_reuse = (
        isinstance(prev, dict)
        and int(prev.get("inode", -1)) == inode
        and size >= int(prev.get("offset", 0))
    )
    if can_reuse and size == int(prev.get("size", -1)):
        return prev

    if can_reuse and (size - int(prev.get("offset", 0))) <= _USAGE_MAX_READ_BYTES:
        start_offset = int(prev.get("offset", 0))
        entry: dict[str, Any] = {
            "inode": inode,
            "size": size,
            "offset": start_offset,
            "partial": bool(prev.get("partial", False)),
            "inp": int(prev.get("inp", 0)),
            "cache": int(prev.get("cache", 0)),
            "out": int(prev.get("out", 0)),
            "calls": int(prev.get("calls", 0)),
            "tools": int(prev.get("tools", 0)),
            "subagent_calls": int(prev.get("subagent_calls", 0)),
            "model": str(prev.get("model") or ""),
            "by_model": {k: dict(v) for k, v in (prev.get("by_model") or {}).items() if isinstance(v, dict)},
            "by_day": {k: int(v) for k, v in (prev.get("by_day") or {}).items()},
        }
    else:
        start_offset = 0
        entry = {
            "inode": inode,
            "size": size,
            "offset": 0,
            "partial": False,
            "inp": 0,
            "cache": 0,
            "out": 0,
            "calls": 0,
            "tools": 0,
            "subagent_calls": 0,
            "model": "",
            "by_model": {},
            "by_day": {},
        }

    try:
        with tf.open("rb") as fh:
            if start_offset == 0 and size > _USAGE_MAX_READ_BYTES:
                fh.seek(size - _USAGE_MAX_READ_BYTES)
                fh.readline()  # discard partial first line
                start_offset = fh.tell()
            else:
                fh.seek(start_offset)
            raw = fh.read()
    except OSError:
        return None

    last_nl = raw.rfind(b"\n")
    if last_nl == -1:
        entry["offset"] = start_offset
        entry["partial"] = bool(raw)
        return entry

    complete = raw[: last_nl + 1]
    entry["offset"] = start_offset + last_nl + 1
    entry["partial"] = (last_nl + 1) < len(raw)

    by_model: dict[str, dict[str, int]] = entry["by_model"]
    by_day: dict[str, int] = entry["by_day"]
    for line in complete.decode("utf-8", errors="replace").splitlines():
        if not line.strip():
            continue
        try:
            obj = json.loads(line)
        except json.JSONDecodeError:
            continue
        if not isinstance(obj, dict) or obj.get("type") != "PLANNER_RESPONSE":
            continue
        inp = obj.get("input_tokens")
        cac = obj.get("cache_read_tokens")
        out = obj.get("output_tokens")
        inp_v = inp if isinstance(inp, int) and inp >= 0 else 0
        cac_v = cac if isinstance(cac, int) and cac >= 0 else 0
        out_v = out if isinstance(out, int) and out >= 0 else 0
        tcs = obj.get("tool_calls")
        tc_v = len(tcs) if isinstance(tcs, list) else 0
        sub_v = (
            sum(1 for tc in tcs if isinstance(tc, dict) and str(tc.get("name") or "").lower() == "invoke_subagent")
            if isinstance(tcs, list)
            else 0
        )
        model = str(obj.get("model") or "inconnu")
        if model and model != "inconnu":
            entry["model"] = model

        entry["inp"] += inp_v
        entry["cache"] += cac_v
        entry["out"] += out_v
        entry["calls"] += 1
        entry["tools"] += tc_v
        entry["subagent_calls"] += sub_v

        rec = by_model.setdefault(
            model, {"calls": 0, "input_tokens": 0, "cache_read_tokens": 0, "output_tokens": 0}
        )
        rec["calls"] += 1
        rec["input_tokens"] += inp_v
        rec["cache_read_tokens"] += cac_v
        rec["output_tokens"] += out_v

        ts = parse_iso_timestamp(obj.get("created_at")) or mtime
        day_key = dt.datetime.fromtimestamp(ts, tz=dt.timezone.utc).strftime("%Y-%m-%d")
        by_day[day_key] = by_day.get(day_key, 0) + inp_v + cac_v + out_v

    return entry


def collect_usage_summary(
    brain_dir: Path | None = None,
    roster: dict[str, Any] | None = None,
    max_sessions: int = 40,
    use_cache: bool = True,
) -> dict[str, Any]:
    """Aggregate real multi-session token, model, tool-call, and subagent usage incrementally."""
    now = time.time()
    cache_enabled = bool(use_cache and brain_dir is None)
    if cache_enabled and USAGE_CACHE_PATH.is_file():
        try:
            age = now - USAGE_CACHE_PATH.stat().st_mtime
            if 0 <= age < USAGE_CACHE_TTL:
                cached = json.loads(USAGE_CACHE_PATH.read_text(encoding="utf-8"))
                if isinstance(cached, dict) and "total_prompt_tokens" in cached and "subagent_calls" in cached:
                    return _enrich_usage_quota_and_pace(cached)
        except (OSError, json.JSONDecodeError):
            pass

    target_brain = brain_dir if brain_dir is not None else BRAIN_DIR
    roster_data = roster if roster is not None else load_roster()
    roster_models: dict[str, int] = {}
    for ag in roster_data.get("agents", []):
        m = str(ag.get("model") or "inherit")
        roster_models[m] = roster_models.get(m, 0) + 1

    today_dt = dt.datetime.fromtimestamp(now, tz=dt.timezone.utc).date()
    today_key = today_dt.isoformat()
    week_cutoff_key = (today_dt - dt.timedelta(days=6)).isoformat()
    prune_cutoff_key = (today_dt - dt.timedelta(days=8)).isoformat()

    total_inp = 0
    total_cache = 0
    total_out = 0
    total_calls = 0
    total_tool_calls = 0
    total_subagent_calls = 0
    today_tokens = 0
    last_7d_tokens = 0
    by_model: dict[str, dict[str, int]] = {}
    session_rows: list[dict[str, Any]] = []

    prev_files = _load_usage_incr_cache() if cache_enabled else {}
    next_files: dict[str, dict[str, Any]] = {}

    candidates: list[tuple[float, Path]] = []
    if target_brain.is_dir():
        for tf in target_brain.glob("*/.system_generated/logs/transcript.jsonl"):
            try:
                candidates.append((tf.stat().st_mtime, tf))
            except OSError:
                continue
    candidates.sort(key=lambda item: item[0], reverse=True)
    candidates = candidates[: max(1, max_sessions)]

    for mtime, tf in candidates:
        conv_id = tf.parents[2].name
        key = str(tf)
        entry = _scan_transcript_usage_incremental(tf, mtime, prev_files.get(key))
        if entry is None:
            continue
        entry["by_day"] = {d: v for d, v in entry["by_day"].items() if d >= prune_cutoff_key}
        next_files[key] = entry

        if entry["calls"] <= 0:
            continue
        total_inp += entry["inp"]
        total_cache += entry["cache"]
        total_out += entry["out"]
        total_calls += entry["calls"]
        total_tool_calls += entry["tools"]
        total_subagent_calls += entry["subagent_calls"]
        today_tokens += int(entry["by_day"].get(today_key, 0))
        last_7d_tokens += sum(int(v) for d, v in entry["by_day"].items() if d >= week_cutoff_key)
        for model, rec in entry["by_model"].items():
            agg = by_model.setdefault(
                model, {"calls": 0, "input_tokens": 0, "cache_read_tokens": 0, "output_tokens": 0}
            )
            agg["calls"] += int(rec.get("calls", 0))
            agg["input_tokens"] += int(rec.get("input_tokens", 0))
            agg["cache_read_tokens"] += int(rec.get("cache_read_tokens", 0))
            agg["output_tokens"] += int(rec.get("output_tokens", 0))

        last_model = entry["model"] or "inconnu"
        dominant_model = pick_dominant_model(entry.get("by_model"), fallback=last_model) or "inconnu"
        session_rows.append(
            {
                "id": conv_id,
                "input_tokens": entry["inp"],
                "cache_read_tokens": entry["cache"],
                "output_tokens": entry["out"],
                "prompt_tokens": entry["inp"] + entry["cache"],
                "calls": entry["calls"],
                "tool_calls": entry["tools"],
                "subagent_calls": entry["subagent_calls"],
                "model": dominant_model,
                "last_model": last_model,
            }
        )

    session_rows.sort(key=lambda r: r["input_tokens"] + r["output_tokens"], reverse=True)
    total_prompt = total_inp + total_cache
    cache_pct = round((total_cache / total_prompt) * 100.0, 1) if total_prompt > 0 else 0.0
    if total_calls == 0:
        level, label = "idle", "Aucune donnée"
    elif cache_pct < 35.0 and total_prompt >= 200_000:
        level, label = "drift", "À surveiller"
    elif cache_pct >= 65.0:
        level, label = "frugal", "Sobre"
    else:
        level, label = "normal", "Normal"

    summary: dict[str, Any] = {
        "updated_at": now,
        "sessions_scanned": len(session_rows),
        "total_calls": total_calls,
        "total_tool_calls": total_tool_calls,
        "subagent_calls": total_subagent_calls,
        "total_input_tokens": total_inp,
        "total_cache_read_tokens": total_cache,
        "total_prompt_tokens": total_prompt,
        "total_output_tokens": total_out,
        "today_tokens": today_tokens,
        "last_7d_tokens": last_7d_tokens,
        "cache_hit_pct": cache_pct,
        "by_model": by_model,
        "roster_models": roster_models,
        "top_sessions": session_rows[:3],
        "level": level,
        "level_label": label,
    }
    if cache_enabled:
        try:
            _atomic_write_json(USAGE_INCR_PATH, {"version": 1, "files": next_files})
            _atomic_write_json(USAGE_CACHE_PATH, summary)
        except OSError:
            pass
    return _enrich_usage_quota_and_pace(summary)


def _wallpaper_is_running() -> bool:
    pid_file = RUNTIME_DIR / "wallpaper.pid"
    try:
        pid = int(pid_file.read_text(encoding="utf-8").strip())
    except (OSError, ValueError):
        return False
    return is_expected_pid(pid, "openspace_wallpaper.py")


def _is_finite_pct(val: object) -> bool:
    return isinstance(val, (int, float)) and not isinstance(val, bool) and math.isfinite(float(val))


def _fmt_quota_pct(val: object) -> str:
    if not _is_finite_pct(val):
        return "n/a"
    return f"{float(val):.0f}%"


def write_waybar_cache(snapshot: dict[str, Any]) -> dict[str, Any]:
    """Build and atomically write Waybar's compact JSON cache using HEAVY_SIZE_MB."""
    active = int(snapshot.get("active_conversation_count", 0) or 0)
    total = int(snapshot.get("conversation_count", 0) or 0)
    heavy = int(snapshot.get("heavy_count", 0) or 0)
    demo = bool(snapshot.get("demo_mode", False))
    private = bool(snapshot.get("privacy_mode", False))
    ctx = snapshot.get("context") if isinstance(snapshot.get("context"), dict) else {}
    usage = snapshot.get("usage") if isinstance(snapshot.get("usage"), dict) else {}
    quota = usage.get("quota") if isinstance(usage.get("quota"), dict) else {}
    wp_on = _wallpaper_is_running()

    if active > 0:
        text, cls = f"󰚩 {active}", "active"
    elif demo:
        text, cls = "󰚩 ✦", "demo"
    elif heavy > 0:
        text, cls = "󰚩", "heavy"
    else:
        text, cls = "󰚩", "idle"

    mode_lbl = "Simulation" if demo else ("Privé" if private else "En direct")
    lines = [f"AGY OpenSpace HQ  ({mode_lbl})"]
    acct = snapshot.get("account") if isinstance(snapshot.get("account"), dict) else {}
    acct_id = str(acct.get("id") or "").strip()
    if acct_id:
        acct_lbl = str(acct.get("label") or acct_id).strip()
        acct_mail = "" if private else str(acct.get("email_masked") or "").strip()
        lines.append(f"Compte : {acct_lbl} ({acct_mail})" if acct_mail else f"Compte : {acct_lbl}")
    lines += [
        f"Conversations : {active} active(s) / {total} total ({snapshot.get('total_size_mb', 0)} MB)",
        f"Contexte : {format_tokens(int(ctx.get('total_prompt_tokens', 0) or 0))} tok. • "
        f"Cache {float(ctx.get('cache_hit_pct', 0.0) or 0.0):.0f}% • {ctx.get('health_label', 'Optimal')}",
        f"Bureaux actifs : {int(snapshot.get('active_agent_count', 0) or 0)} / {len(snapshot.get('agents') or {})}",
    ]
    if quota.get("ok"):
        gem = quota.get("gemini") if isinstance(quota.get("gemini"), dict) else {}
        five_h_raw = gem.get("five_hour_remaining_pct")
        weekly_raw = gem.get("weekly_remaining_pct")
        pace5 = usage.get("gemini_5h_pace") if isinstance(usage.get("gemini_5h_pace"), dict) else {}
        pace_suffix = (
            f" ({pace5['label']})"
            if _is_finite_pct(five_h_raw) and pace5.get("pace") in ("warn", "critical") and pace5.get("label")
            else ""
        )
        lines.append(
            f"Quotas Gemini : 5h {_fmt_quota_pct(five_h_raw)}{pace_suffix}  •  "
            f"7j {_fmt_quota_pct(weekly_raw)}"
        )
        tp = quota.get("third_party") if isinstance(quota.get("third_party"), dict) else {}
        if tp:
            tp5_raw = tp.get("five_hour_remaining_pct")
            tp7_raw = tp.get("weekly_remaining_pct")
            tp_pace5 = usage.get("third_party_5h_pace") if isinstance(usage.get("third_party_5h_pace"), dict) else {}
            tp_pace7 = usage.get("third_party_7d_pace") if isinstance(usage.get("third_party_7d_pace"), dict) else {}
            tp5_suffix = (
                f" ({tp_pace5['label']})"
                if _is_finite_pct(tp5_raw) and tp_pace5.get("pace") in ("warn", "critical") and tp_pace5.get("label")
                else ""
            )
            tp7_suffix = (
                f" ({tp_pace7['label']})"
                if _is_finite_pct(tp7_raw) and tp_pace7.get("pace") in ("warn", "critical") and tp_pace7.get("label")
                else ""
            )
            lines.append(
                f"Quotas Claude/GPT : 5h {_fmt_quota_pct(tp5_raw)}{tp5_suffix}  •  "
                f"7j {_fmt_quota_pct(tp7_raw)}{tp7_suffix}"
            )
    routing_line = format_routing_line(usage.get("routing"), quota=quota)
    if routing_line:
        lines.append(routing_line)
    lines.append(f"Fond OpenSpace : {'Actif' if wp_on else 'Masqué'}")
    if heavy > 0:
        lines.append(f"⚠ {heavy} conversation(s) lourde(s) ≥ {int(HEAVY_SIZE_MB)} MB à compacter")
    lines += [
        "",
        "• Clic gauche : Ouvrir le Centre de contrôle",
        "• Clic droit : Afficher / Masquer l'OpenSpace",
        "• Clic milieu : Nouvelle session CEO",
    ]
    payload = {"text": text, "tooltip": "\n".join(lines), "class": cls}
    try:
        _atomic_write_json(WAYBAR_CACHE_PATH, {"ts": time.time(), "json": payload})
    except OSError:
        pass
    return payload


def collect_snapshot(force_refresh: bool = False) -> dict[str, Any]:
    """Unified telemetry snapshot with 10s slow cache (/proc, SQLite, usage) and fresh state/events."""
    global _SNAPSHOT_SLOW_CACHE
    roster = load_roster()
    state = load_state()
    events = read_events(limit=35)
    privacy_mode = bool(state.get("privacy_mode", False))
    acct_meta = _accounts.get_active_account_meta(privacy_mode=privacy_mode)
    try:
        account_epoch = int(acct_meta.get("epoch", 0) or 0)
    except (TypeError, ValueError):
        account_epoch = 0
    now = time.time()
    mono = time.monotonic()

    cache_key = (SUMMARIES_DB, CONVERSATIONS_DIR, BRAIN_DIR, ROSTER_PATH, account_epoch)
    with _SNAPSHOT_CACHE_LOCK:
        slow = _SNAPSHOT_SLOW_CACHE
        cache_gen = _SNAPSHOT_CACHE_GEN
    if (
        not force_refresh
        and slow is not None
        and slow.get("key") == cache_key
        and (mono - float(slow.get("ts", 0.0))) < SNAPSHOT_SLOW_TTL
    ):
        raw_convs = slow["raw_convs"]
        db_flags = slow["db_flags"]
        usage = _enrich_usage_quota_and_pace(slow["usage"])
    else:
        raw_convs, db_flags = _list_conversations_raw(limit=60, state=state)
        usage_fresh = collect_usage_summary(roster=roster)
        with _SNAPSHOT_CACHE_LOCK:
            if _SNAPSHOT_CACHE_GEN == cache_gen:
                _SNAPSHOT_SLOW_CACHE = {
                    "ts": mono,
                    "key": cache_key,
                    "raw_convs": raw_convs,
                    "db_flags": db_flags,
                    "usage": usage_fresh,
                }
        usage = usage_fresh

    state_sessions = state.get("sessions", {}) if isinstance(state.get("sessions"), dict) else {}
    custom_titles = _titles.load_custom_titles(state)
    conversations: list[dict[str, Any]] = []
    for raw_c in raw_convs:
        c = dict(raw_c)
        cid = c["id"]
        is_running_db, not_fully_idle = db_flags.get(cid, (False, False))
        sess = state_sessions.get(cid, {}) if isinstance(state_sessions.get(cid), dict) else {}
        sess_recent = (now - float(sess.get("updated_at", 0) or 0)) < 180
        is_running_hook = bool(sess.get("active")) and sess_recent
        c["is_active"] = bool(is_running_db or is_running_hook or not_fully_idle or c.get("has_process"))
        c["modified_rel"] = format_relative_time(float(c.get("modified_ts", 0.0) or 0.0))
        orig_title = str(c.get("title") or "")
        custom_title = custom_titles.get(cid.lower(), "")
        c["original_title"] = orig_title
        if custom_title:
            c["title"] = custom_title
            c["is_custom_title"] = True
        else:
            c["title"] = orig_title
            c["is_custom_title"] = False
        if privacy_mode:
            c["title"] = redact_for_privacy(str(c.get("title") or ""), True)
            c["original_title"] = redact_for_privacy(str(c.get("original_title") or ""), True)
        conversations.append(c)

    active_convs = [c for c in conversations if c["is_active"]]
    total_size_mb = round(sum(c["size_mb"] for c in conversations), 1)
    heavy_convs = [c for c in conversations if not c["is_active"] and c["size_mb"] >= HEAVY_SIZE_MB]

    # Context telemetry comes from the most recent active conversation, else most recent transcript
    focus_conv = active_convs[0] if active_convs else (conversations[0] if conversations else None)
    ctx_metrics = (
        focus_conv["metrics"]
        if focus_conv and focus_conv.get("metrics")
        else (parse_transcript_metrics(focus_conv["id"]) if focus_conv else parse_transcript_metrics(""))
    )
    total_prompt_tokens = int(ctx_metrics.get("input_tokens", 0)) + int(ctx_metrics.get("cache_read_tokens", 0))
    focus_size = float(focus_conv["size_mb"]) if focus_conv else 0.0
    ctx_health, ctx_health_label = context_health_bucket(total_prompt_tokens, focus_size)

    # Fresh agent status map (auto-decay after inactivity)
    agent_states: dict[str, dict[str, Any]] = {}
    raw_agents = state.get("agents", {}) if isinstance(state.get("agents"), dict) else {}
    active_count = 0
    for agent in roster["agents"]:
        aid = agent["id"]
        rec = raw_agents.get(aid, {}) if isinstance(raw_agents.get(aid), dict) else {}
        updated = float(rec.get("updated_at", 0) or 0)
        age = now - updated if updated else 999999
        status = str(rec.get("status") or "idle")
        if status in ("working", "reviewing", "thinking") and age > 180:
            status = "idle"
        elif status == "done" and age > 45:
            status = "idle"
        if aid == "ceo" and active_convs and status == "idle":
            status = "working"
        if aid == "context-optimizer" and heavy_convs and status == "idle":
            status = "reviewing"
        if status in ("working", "reviewing", "thinking"):
            active_count += 1
        raw_task = str(rec.get("task") or "")
        agent_states[aid] = {
            "status": status,
            "task": redact_for_privacy(raw_task, privacy_mode),
            "updated_at": updated,
            "count": int(rec.get("count", 0) or 0),
            "source": "real" if rec.get("source") == "real" else "inferred",
        }

    # Prune expired packets
    packets: list[dict[str, Any]] = []
    for pkt in state.get("active_packets", []) or []:
        if isinstance(pkt, dict) and now - float(pkt.get("ts", 0)) < 12.0:
            pkt_copy = dict(pkt)
            if privacy_mode:
                pkt_copy["label"] = redact_for_privacy(str(pkt_copy.get("label") or ""), True)
            packets.append(pkt_copy)

    last_event = state.get("last_event")
    if isinstance(last_event, dict) and privacy_mode:
        last_event = dict(last_event)
        last_event["label"] = redact_for_privacy(str(last_event.get("label") or ""), True)

    if privacy_mode:
        safe_events: list[dict[str, Any]] = []
        for ev in events:
            ev_copy = dict(ev)
            ev_copy["label"] = redact_for_privacy(str(ev_copy.get("label") or ""), True)
            safe_events.append(ev_copy)
        events = safe_events

    return {
        "updated_at": now,
        "demo_mode": bool(state.get("demo_mode", False)),
        "wallpaper_enabled": bool(state.get("wallpaper_enabled", True)),
        "privacy_mode": privacy_mode,
        "account": acct_meta,
        "auto_compact": bool(state.get("auto_compact", False)),
        "last_auto_compact_ts": float(state.get("last_auto_compact_ts", 0.0) or 0.0),
        "last_auto_compact_msg": redact_for_privacy(str(state.get("last_auto_compact_msg") or ""), privacy_mode),
        "last_auto_compact_pending": redact_for_privacy(str(state.get("last_auto_compact_pending") or ""), privacy_mode),
        "conversations": conversations,
        "conversation_count": len(conversations),
        "active_conversations": active_convs,
        "active_conversation_count": len(active_convs),
        "heavy_conversations": heavy_convs,
        "heavy_count": len(heavy_convs),
        "total_size_mb": total_size_mb,
        "active_agent_count": active_count,
        "agents": agent_states,
        "packets": packets,
        "last_event": last_event,
        "context": {
            "focus_title": focus_conv["title"] if focus_conv else "Aucune session",
            "focus_id": focus_conv["id"] if focus_conv else "",
            "input_tokens": int(ctx_metrics.get("input_tokens", 0)),
            "cache_read_tokens": int(ctx_metrics.get("cache_read_tokens", 0)),
            "total_prompt_tokens": total_prompt_tokens,
            "output_tokens": int(ctx_metrics.get("output_tokens", 0)),
            "total_output_tokens": int(ctx_metrics.get("total_output_tokens", 0)),
            "cache_hit_pct": float(ctx_metrics.get("cache_hit_pct", 0.0)),
            "step_count": int(focus_conv["step_count"]) if focus_conv else 0,
            "model": str(ctx_metrics.get("last_model") or ""),
            "health": ctx_health,
            "health_label": ctx_health_label,
            "saturation_pct": min(100.0, round((total_prompt_tokens / CONTEXT_REF_WINDOW) * 100.0, 1)),
            "ref_window": CONTEXT_REF_WINDOW,
        },
        "usage": usage,
        "events": events,
    }


def _find_hyprland_window_for_pids(pids: set[int]) -> str | None:
    if not pids:
        return None
    try:
        out = subprocess.check_output(["hyprctl", "clients", "-j"], text=True, timeout=1.5)
        clients = json.loads(out)
    except Exception:
        return None
    # Build parent map to check if kitty owns an agy child
    parent_map: dict[int, int] = {}
    for entry in Path("/proc").iterdir():
        if not entry.name.isdigit():
            continue
        try:
            stat_txt = (entry / "stat").read_text(encoding="utf-8", errors="replace")
            after_comm = stat_txt.rsplit(")", 1)[1].split()
            parent_map[int(entry.name)] = int(after_comm[1])
        except Exception:
            continue
    client_pids = {int(c.get("pid", 0)): c.get("address") for c in clients if c.get("address")}
    for pid in pids:
        cur = pid
        for _ in range(8):
            if cur in client_pids:
                return str(client_pids[cur])
            nxt = parent_map.get(cur, 0)
            if nxt <= 1 or nxt == cur:
                break
            cur = nxt
    return None


def _launch_kitty(args: list[str], title: str, cwd: Path | None = None) -> None:
    cmd = ["kitty", "--title", title]
    if cwd and cwd.is_dir():
        cmd += ["-d", str(cwd)]
    cmd += ["-e", *args]
    subprocess.Popen(
        cmd,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        start_new_session=True,
    )


def _focus_hyprland_window(addr: str) -> bool:
    clean = (addr or "").strip()
    if not HYPR_ADDR_RE.fullmatch(clean):
        return False
    cmds = [
        ["hyprctl", "dispatch", "focuswindow", f"address:{clean}"],
        ["hyprctl", "dispatch", f'hl.dsp.focus({{address="{clean}"}})'],
    ]
    for cmd in cmds:
        try:
            proc = subprocess.run(
                cmd,
                capture_output=True,
                text=True,
                timeout=1.5,
            )
        except (OSError, subprocess.SubprocessError):
            return False
        out = f"{proc.stdout or ''}\n{proc.stderr or ''}".lower()
        if proc.returncode == 0 and not any(
            tok in out for tok in ("error", "unknown", "invalid", "couldn't", "not found", "failed")
        ):
            return True
    return False


def focus_conversation_window(conv_id: str) -> tuple[bool, str]:
    """Validate conv_id and focus its existing Hyprland window without launching Kitty."""
    cid = (conv_id or "").strip()
    if not UUID_RE.fullmatch(cid):
        return False, "Identifiant de conversation invalide."
    procs = find_running_agy_processes().get(cid.lower(), [])
    if not procs:
        return False, "Aucun processus actif détecté pour cette conversation."
    addr = _find_hyprland_window_for_pids({p["pid"] for p in procs})
    if addr and _focus_hyprland_window(addr):
        return True, f"Fenêtre existante focalisée ({cid[:8]})."
    return False, "Fenêtre Hyprland introuvable pour cette conversation."


def _quota_for_cli_routing() -> dict[str, Any]:
    cached = get_cached_quota()
    if not cached.get("ok"):
        return refresh_account_quota(force=False)
    return cached


def resume_conversation(conv_id: str, title: str = "", model: str = "auto") -> tuple[bool, str]:
    cid = (conv_id or "").strip()
    if not UUID_RE.fullmatch(cid):
        return False, "Identifiant de conversation invalide."
    focused, _msg = focus_conversation_window(cid)
    if focused:
        return True, f"Fenêtre existante focalisée ({title or cid[:8]})."
    label = (title or cid[:8])[:40]
    quota = _quota_for_cli_routing()
    last_model = str(parse_transcript_metrics(cid).get("last_model") or "")
    resolved = resolve_effective_model(
        requested_model=model,
        quota=quota,
        prev_model_provider=model_provider(last_model) if last_model else None,
    )
    cmd = ["agy", "--resume", cid]
    if resolved["model"]:
        cmd += ["--model", resolved["model"]]
    _launch_kitty(cmd, f"AGY • {label}", cwd=PROJECT_ROOT)
    return True, f"Reprise lancée : {label} ({resolved['label']})"


def launch_agent(agent_id: str = "ceo", prompt: str | None = None, model: str = "auto") -> tuple[bool, str]:
    roster = load_roster()
    agent = next((a for a in roster["agents"] if a["id"] == agent_id), None)
    label = f"AGY • {agent['name']} ({agent['role']})" if agent else f"AGY • {agent_id}"
    quota = _quota_for_cli_routing()
    resolved = resolve_effective_model(
        requested_model=model,
        agent_id=agent_id,
        agent_tier=str(agent.get("model") or "inherit") if agent else None,
        quota=quota,
    )
    cmd = ["agy", "--agent", agent_id]
    if resolved["model"]:
        cmd += ["--model", resolved["model"]]
    if prompt:
        cmd += ["-i", prompt]
    _launch_kitty(cmd, label, cwd=PROJECT_ROOT)
    return True, f"Session ouverte : {label} ({resolved['label']})"


def close_conversation_process(conv_id: str) -> tuple[bool, str]:
    cid = (conv_id or "").strip()
    if not UUID_RE.fullmatch(cid):
        return False, "Identifiant de conversation invalide."
    procs = find_running_agy_processes().get(cid.lower(), [])
    if not procs:
        return False, "Aucun processus terminal actif détecté pour cette conversation."
    stopped = 0
    for proc in procs:
        try:
            os.kill(proc["pid"], signal.SIGTERM)
            stopped += 1
        except OSError:
            pass

    def _mark_closed(st: dict[str, Any]) -> None:
        sess = st.setdefault("sessions", {}).setdefault(cid, {})
        sess["active"] = False
        sess["updated_at"] = time.time()

    update_state(_mark_closed)
    append_event({"kind": "session", "from": "ceo", "to": "context-optimizer", "label": f"Fermée : {cid[:8]}", "conv_id": cid, "source": "inferred"})
    return True, f"{stopped} processus arrêté(s) proprement."


def _find_continue_agy_pids() -> list[int]:
    """Find running `agy -c` / `agy --continue` CLI PIDs (which omit the UUID from cmdline)."""
    pids: list[int] = []
    for entry in Path("/proc").iterdir():
        if not entry.name.isdigit():
            continue
        try:
            parts = [p.decode("utf-8", errors="replace") for p in (entry / "cmdline").read_bytes().split(b"\x00") if p]
        except OSError:
            continue
        if not parts:
            continue
        exe = os.path.basename(parts[0])
        if exe != "agy":
            continue
        if "-c" in parts[1:] or "--continue" in parts[1:]:
            pids.append(int(entry.name))
    return pids


def _parse_compact_counts(output: str) -> tuple[int, int]:
    compacted = 0
    skipped = 0
    m_c = re.search(r"Compacted\s+(\d+)", output, re.I)
    if m_c:
        compacted = int(m_c.group(1))
    m_s = re.search(r"Skipped\s+(\d+)", output, re.I)
    if m_s:
        skipped = int(m_s.group(1))
    return compacted, skipped


def _notify_nonblocking(title: str, body: str) -> None:
    """Best-effort non-blocking desktop notification via notify-send."""
    try:
        subprocess.Popen(
            ["notify-send", "-a", "AGY OpenSpace HQ", title, body],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            start_new_session=True,
        )
    except OSError:
        pass


def compact_conversations(conv_id: str | None = None, dry_run: bool = False) -> tuple[bool, str]:
    with _accounts.try_shared_accounts_lock() as lock_ok:
        if not lock_ok:
            return False, "Bascule de compte en cours : réessaie dans un instant."
        return _compact_conversations_locked(conv_id, dry_run=dry_run)


def _compact_conversations_locked(conv_id: str | None = None, dry_run: bool = False) -> tuple[bool, str]:
    global _SNAPSHOT_SLOW_CACHE, _SNAPSHOT_CACHE_GEN
    cmd = ["agy", "conversations", "compact"]
    if dry_run:
        cmd.append("--dry-run")
    else:
        cmd.append("-y")
    before_mb = 0.0
    cid = ""
    if conv_id is not None:
        cid = conv_id.strip()
        if not UUID_RE.fullmatch(cid):
            return False, "ID invalide."
        cmd.append(cid)
        before_mb = round(_conversation_size_bytes(cid) / (1024 * 1024), 2)
    try:
        proc = subprocess.run(cmd, text=True, capture_output=True, timeout=120)
    except Exception as exc:
        return False, f"Erreur compaction : {exc}"
    output = (proc.stdout or proc.stderr or "").strip()
    if proc.returncode == 0 and not dry_run:
        n_comp, n_skip = _parse_compact_counts(output)
        if "No conversations matched" in output or (n_comp == 0 and ("Skipping" in output or n_skip > 0)):
            return False, "Aucune conversation compactable (session active ou déjà compactée)."
        with _SNAPSHOT_CACHE_LOCK:
            _SNAPSHOT_CACHE_GEN += 1
            _SNAPSHOT_SLOW_CACHE = None
        saved_txt = ""
        if cid:
            after_mb = round(_conversation_size_bytes(cid) / (1024 * 1024), 2)
            saved = max(0.0, round(before_mb - after_mb, 1))
            saved_txt = f" (-{saved:.1f} Mo)" if saved > 0 else ""
        append_event({"kind": "context", "from": "context-optimizer", "to": "memory-scribe", "label": f"Compaction : {cid[:8] if cid else 'inactives'}{saved_txt}", "source": "inferred"})
        return True, (f"{cid[:8]} compactée{saved_txt}." if cid else (output[-300:] or "Compaction terminée."))
    return proc.returncode == 0, output[-400:] if output else "Compaction terminée."


def maybe_auto_compact(
    min_cooldown_sec: float = 1800.0,
    heavy_min_mb: float = HEAVY_SIZE_MB,
    heavy_min_tokens: int = HEAVY_TOKENS,
    min_idle_sec: float = AUTO_COMPACT_MIN_IDLE_SEC,
) -> tuple[bool, str]:
    """Auto-compact idle conversations heavy by disk size OR prompt tokens (keeps backups)."""
    with _accounts.try_shared_accounts_lock() as lock_ok:
        if not lock_ok:
            return False, "Changement de compte en cours (auto-compaction reportée)."
        return _maybe_auto_compact_locked(
            min_cooldown_sec=min_cooldown_sec,
            heavy_min_mb=heavy_min_mb,
            heavy_min_tokens=heavy_min_tokens,
            min_idle_sec=min_idle_sec,
        )


def _maybe_auto_compact_locked(
    min_cooldown_sec: float = 1800.0,
    heavy_min_mb: float = HEAVY_SIZE_MB,
    heavy_min_tokens: int = HEAVY_TOKENS,
    min_idle_sec: float = AUTO_COMPACT_MIN_IDLE_SEC,
) -> tuple[bool, str]:
    state = load_state()
    if not state.get("auto_compact", False):
        return False, "Auto-compaction désactivée."
    now = time.time()
    last_ts = float(state.get("last_auto_compact_ts", 0.0) or 0.0)
    if state.get("last_auto_compact_pending") and (now - last_ts) < 150.0:
        return False, "Auto-compaction déjà en cours."
    if (now - last_ts) < min_cooldown_sec:
        return False, "Cooldown auto-compaction actif."
    convs = list_conversations(limit=100)
    prev_sizes = state.get("compacted_sizes", {}) if isinstance(state.get("compacted_sizes"), dict) else {}
    prev_steps = state.get("compacted_steps", {}) if isinstance(state.get("compacted_steps"), dict) else {}
    targets: list[dict[str, Any]] = []
    for c in convs:
        if c["is_active"] or c["has_process"]:
            continue
        idle_age = now - float(c.get("modified_ts") or 0.0)
        if idle_age < min_idle_sec:
            continue
        cid = c["id"]
        grew_mb = (c["size_mb"] - float(prev_sizes.get(cid, 0.0) or 0.0)) >= 1.5
        grew_steps = int(c.get("step_count") or 0) > int(prev_steps.get(cid, -1) or -1)
        is_heavy_mb = c["size_mb"] >= heavy_min_mb and grew_mb
        is_heavy_tok = False
        if not is_heavy_mb and grew_steps:
            m = parse_transcript_metrics(cid)
            ptok = int(m.get("input_tokens", 0)) + int(m.get("cache_read_tokens", 0))
            is_heavy_tok = ptok >= heavy_min_tokens
        if is_heavy_mb or is_heavy_tok:
            targets.append(c)
    if not targets:
        if state.get("last_auto_compact_pending"):
            update_state(lambda st: st.__setitem__("last_auto_compact_pending", ""))
        return False, "Aucune nouvelle conversation inactive lourde (taille ou tokens) à compacter."
    target_ids = [c["id"] for c in targets]
    before_mb = sum(float(c["size_mb"]) for c in targets)
    pending_msg = f"{len(targets)} conv. en cours (~{before_mb:.1f} Mo)"
    reserved = {"ok": False, "reason": "", "pm": False}

    def _reserve(st: dict[str, Any]) -> None:
        if not st.get("auto_compact", False):
            reserved["reason"] = "Auto-compaction désactivée."
            return
        cur_last_ts = float(st.get("last_auto_compact_ts", 0.0) or 0.0)
        if st.get("last_auto_compact_pending") and (now - cur_last_ts) < 150.0:
            reserved["reason"] = "Auto-compaction déjà en cours."
            return
        if (now - cur_last_ts) < min_cooldown_sec:
            reserved["reason"] = "Cooldown auto-compaction actif."
            return
        reserved["ok"] = True
        reserved["pm"] = bool(st.get("privacy_mode", False))
        st["last_auto_compact_ts"] = now
        st["last_auto_compact_pending"] = pending_msg

    try:
        update_state(_reserve, strict=True)
    except TimeoutError:
        return False, "Verrou state.json occupé."
    if not reserved["ok"]:
        return False, reserved["reason"] or "Auto-compaction ignorée."
    try:
        proc = subprocess.run(
            ["agy", "conversations", "compact", "-y", *target_ids],
            text=True,
            capture_output=True,
            timeout=120,
        )
    except Exception as exc:
        update_state(lambda st: st.__setitem__("last_auto_compact_pending", ""))
        return False, f"Erreur auto-compaction : {exc}"
    output = (proc.stdout or proc.stderr or "").strip()
    n_comp, n_skip = _parse_compact_counts(output)
    post_rows = (
        {c["id"]: c for c in list_conversations(limit=100) if c["id"] in target_ids}
        if proc.returncode == 0 and n_comp > 0
        else {}
    )
    new_sizes = {cid: r["size_mb"] for cid, r in post_rows.items()}
    new_steps = {cid: int(r.get("step_count") or 0) for cid, r in post_rows.items()}
    after_mb = sum(float(r["size_mb"]) for r in post_rows.values()) if post_rows else before_mb
    saved_mb = max(0.0, round(before_mb - after_mb, 1))
    if proc.returncode != 0:
        summary_raw = f"Échec : {output[:80]}"
        summary_priv = "Échec auto-compaction"
    elif n_comp == 0:
        summary_raw = f"0 compactée ({n_skip} ignorée(s))" if n_skip > 0 else "0 compactée"
        summary_priv = summary_raw
    else:
        saved_txt = f" (-{saved_mb:.1f} Mo)" if saved_mb > 0 else ""
        skip_txt = f", {n_skip} ignorée(s)" if n_skip > 0 else ""
        summary_raw = f"{n_comp} conv. compactée(s){saved_txt}{skip_txt}"
        summary_priv = summary_raw

    final_pm = [reserved["pm"]]

    def _mut(st: dict[str, Any]) -> None:
        pm = bool(st.get("privacy_mode", False))
        final_pm[0] = pm
        shown_summary = summary_priv if pm else summary_raw
        st["last_auto_compact_ts"] = now
        st["last_auto_compact_msg"] = shown_summary
        st["last_auto_compact_pending"] = ""
        if n_comp > 0 and new_sizes:
            st.setdefault("compacted_sizes", {}).update(new_sizes)
        if n_comp > 0 and new_steps:
            st.setdefault("compacted_steps", {}).update(new_steps)
        agents = st.setdefault("agents", {})
        agents["context-optimizer"] = {
            "status": "done" if proc.returncode == 0 else "reviewing",
            "task": f"Auto : {shown_summary[:26]}",
            "updated_at": now,
            "count": int(agents.get("context-optimizer", {}).get("count", 0)) + 1,
            "source": "inferred",
        }
        agents["memory-scribe"] = {
            "status": "done" if proc.returncode == 0 else "idle",
            "task": "Backups conservés",
            "updated_at": now,
            "count": int(agents.get("memory-scribe", {}).get("count", 0)) + 1,
            "source": "inferred",
        }
        pkts = [p for p in (st.get("active_packets") or []) if isinstance(p, dict) and now - float(p.get("ts", 0)) < 12.0][-12:]
        pkts.append({"from": "context-optimizer", "to": "memory-scribe", "kind": "context", "label": "Auto-compact", "ts": now, "source": "inferred"})
        st["active_packets"] = pkts
        st["last_event"] = {"kind": "context", "from": "context-optimizer", "to": "memory-scribe", "label": f"Auto-compaction : {shown_summary}", "ts": now, "source": "inferred"}

    update_state(_mut)
    notify_summary = summary_priv if final_pm[0] else summary_raw
    append_event({"kind": "context", "from": "context-optimizer", "to": "memory-scribe", "label": f"Auto-compaction : {notify_summary}", "source": "inferred"})
    _notify_nonblocking("Iris • Auto-compaction", notify_summary)
    return proc.returncode == 0, output or notify_summary


def delete_conversation(conv_id: str) -> tuple[bool, str]:
    with _accounts.try_shared_accounts_lock() as lock_ok:
        if not lock_ok:
            return False, "Bascule de compte en cours : réessaie dans un instant."
        return _delete_conversation_locked(conv_id)


def _delete_conversation_locked(conv_id: str) -> tuple[bool, str]:
    global _SNAPSHOT_SLOW_CACHE, _SNAPSHOT_CACHE_GEN
    cid = (conv_id or "").strip()
    if not UUID_RE.fullmatch(cid):
        return False, "ID invalide."
    cid_low = cid.lower()
    try:
        proc = subprocess.run(["agy", "conversations", "clean", "-y", cid_low], text=True, capture_output=True, timeout=30)
    except Exception as exc:
        return False, f"Erreur suppression : {exc}"
    output = (proc.stdout or proc.stderr or "").strip()
    db_still_exists = any(
        (CONVERSATIONS_DIR / f"{cid_low}{ext}").is_file() for ext in (".db", ".db-wal", ".pb")
    )
    if proc.returncode != 0:
        return False, output[-300:] or "Échec de la suppression."
    if "Skipped" in output or db_still_exists:
        cont_pids = _find_continue_agy_pids()
        if cont_pids:
            pid_txt = ", ".join(str(p) for p in cont_pids)
            return False, f"Ouverte dans un autre processus (ex. terminal agy -c, PID {pid_txt}). Fermez-le puis réessayez."
        return False, "Impossible de supprimer : conversation encore ouverte dans un autre processus."
    if "No conversations matched" in output:
        return False, "Session déjà absente du disque."

    title_note = ""
    try:
        _titles.remove_title(cid_low)
    except (OSError, TimeoutError) as exc:
        title_note = f" (titre personnalisé non effacé : {exc})"
    with _SNAPSHOT_CACHE_LOCK:
        _SNAPSHOT_CACHE_GEN += 1
        _SNAPSHOT_SLOW_CACHE = None
    append_event({"kind": "session", "from": "context-optimizer", "to": "memory-scribe", "label": f"Supprimée : {cid_low[:8]}", "source": "inferred"})
    return True, (output[-300:] if output else "Conversation supprimée.") + title_note


def archive_conversation_api(conv_id: str, archived: bool = True) -> tuple[bool, str]:
    """Call the undocumented internal ConversationService API (requires ANTIGRAVITY_CSRF_TOKEN).

    Best-effort only: depends on internal environment variables
    (ANTIGRAVITY_LS_ADDRESS, ANTIGRAVITY_CSRF_TOKEN) and Connect endpoint
    `product.v1.ConversationService/UpdateConversation`, which may change
    without notice across Antigravity versions.
    """
    cid = (conv_id or "").strip()
    if not UUID_RE.fullmatch(cid):
        return False, "Identifiant de conversation invalide."
    addr = os.environ.get("ANTIGRAVITY_LS_ADDRESS")
    token = os.environ.get("ANTIGRAVITY_CSRF_TOKEN")
    if not addr or not token:
        return False, "API ConversationService indisponible hors session agy."
    req = urllib.request.Request(
        f"http://{addr}/product.v1.ConversationService/UpdateConversation",
        data=json.dumps({"conversationId": cid, "annotations": {"archived": archived}}).encode("utf-8"),
        headers={
            "Content-Type": "application/json",
            "Connect-Protocol-Version": "1",
            "x-antigravity-csrf-token": token,
        },
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=3) as resp:
            if resp.status == 200:
                return True, "Archivée." if archived else "Désarchivée."
    except (urllib.error.URLError, OSError) as exc:
        return False, str(exc)
    return False, "Échec archivage."
