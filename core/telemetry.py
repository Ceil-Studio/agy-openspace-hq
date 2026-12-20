"""Telemetry, conversation management, and state helpers for AGY OpenSpace HQ."""

from __future__ import annotations

import datetime as dt
import fcntl
import json
import os
import re
import signal
import sqlite3
import subprocess
import tempfile
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any

PROJECT_ROOT = Path(__file__).resolve().parent.parent
ROSTER_PATH = PROJECT_ROOT / "config" / "roster.json"
APP_DATA_DIR = Path(os.environ.get("ANTIGRAVITY_APP_DATA_DIR", Path.home() / ".gemini" / "antigravity-cli"))
SUMMARIES_DB = APP_DATA_DIR / "conversation_summaries.db"
CONVERSATIONS_DIR = APP_DATA_DIR / "conversations"
BRAIN_DIR = APP_DATA_DIR / "brain"

RUNTIME_DIR = Path(os.environ.get("XDG_RUNTIME_DIR") or f"/tmp/agentic-{os.getuid()}") / "agentic"
STATE_PATH = RUNTIME_DIR / "state.json"
EVENTS_PATH = RUNTIME_DIR / "events.jsonl"
LOCK_PATH = RUNTIME_DIR / "state.lock"
USAGE_CACHE_PATH = RUNTIME_DIR / "usage_cache.json"
USAGE_CACHE_TTL = 60.0
QUOTA_CACHE_PATH = RUNTIME_DIR / "quota_cache.json"
QUOTA_CACHE_TTL = 180.0
MAX_EVENTS = 180

CONTEXT_REF_WINDOW = 250_000
HEAVY_SIZE_MB = 8.0
HEAVY_TOKENS = 120_000
AUTO_COMPACT_MIN_IDLE_SEC = 900.0

UUID_RE = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}", re.IGNORECASE)
HYPR_ADDR_RE = re.compile(r"^0x[0-9a-fA-F]+$")
_UI_HINT_RE = re.compile(r"(\.css|\.qml|\.html|\.svg|\.tsx|\.jsx|waybar|/ui/|openspace|control_panel|style\.|theme)", re.I)
_OPS_HINT_RE = re.compile(r"(hypr|\.sh$|install|hooks\.json|systemd|docker|tmux|ln\s+-s|hyprctl|systemctl|waybar|backup|\.bak)", re.I)
_QA_HINT_RE = re.compile(r"(pytest|unittest|test_|py_compile|bash\s+-n|\bgrim\b|verify|check|lint|jq\s)", re.I)
_CTX_HINT_RE = re.compile(r"(transcript\.jsonl|conversation_summaries|agy\s+conversations|compact|token|context)", re.I)


def ensure_runtime_dir() -> Path:
    RUNTIME_DIR.mkdir(parents=True, exist_ok=True)
    try:
        os.chmod(RUNTIME_DIR, 0o700)
    except OSError:
        pass
    return RUNTIME_DIR


def load_roster() -> dict[str, Any]:
    with ROSTER_PATH.open("r", encoding="utf-8") as fh:
        return json.load(fh)


def _default_state() -> dict[str, Any]:
    return {
        "version": 1,
        "updated_at": time.time(),
        "demo_mode": False,
        "wallpaper_enabled": True,
        "auto_compact": True,
        "last_auto_compact_ts": 0.0,
        "last_auto_compact_msg": "",
        "compacted_sizes": {},
        "context_alert_buckets": {},
        "agents": {},
        "sessions": {},
        "active_packets": [],
        "last_event": None,
    }


def _atomic_write_json(path: Path, data: dict[str, Any]) -> None:
    ensure_runtime_dir()
    fd, tmp_name = tempfile.mkstemp(prefix=f".{path.name}.", dir=str(path.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(data, fh, ensure_ascii=False, indent=2)
        os.replace(tmp_name, path)
    except Exception:
        try:
            os.unlink(tmp_name)
        except OSError:
            pass
        raise


def load_state() -> dict[str, Any]:
    try:
        with STATE_PATH.open("r", encoding="utf-8") as fh:
            data = json.load(fh)
        if isinstance(data, dict):
            base = _default_state()
            base.update(data)
            return base
    except (OSError, json.JSONDecodeError):
        pass
    return _default_state()


def update_state(mutator) -> dict[str, Any]:
    """Read-modify-write state.json under an advisory flock."""
    ensure_runtime_dir()
    lock_fd = os.open(str(LOCK_PATH), os.O_CREAT | os.O_RDWR, 0o600)
    try:
        locked = False
        deadline = time.monotonic() + 1.5
        while time.monotonic() < deadline:
            try:
                fcntl.flock(lock_fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                locked = True
                break
            except BlockingIOError:
                time.sleep(0.015)
        state = load_state()
        mutator(state)
        state["updated_at"] = time.time()
        _atomic_write_json(STATE_PATH, state)
        return state
    finally:
        try:
            if locked:
                fcntl.flock(lock_fd, fcntl.LOCK_UN)
        except Exception:
            pass
        os.close(lock_fd)


def append_event(event: dict[str, Any]) -> None:
    """Append a structured event to events.jsonl and keep the file bounded."""
    ensure_runtime_dir()
    payload = {"ts": time.time(), **event}
    line = json.dumps(payload, ensure_ascii=False) + "\n"
    lock_fd = os.open(str(LOCK_PATH), os.O_CREAT | os.O_RDWR, 0o600)
    try:
        try:
            fcntl.flock(lock_fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            locked = True
        except BlockingIOError:
            locked = False
        with EVENTS_PATH.open("a", encoding="utf-8") as fh:
            fh.write(line)
        try:
            if EVENTS_PATH.stat().st_size > 120_000:
                lines = EVENTS_PATH.read_text(encoding="utf-8", errors="replace").splitlines()
                EVENTS_PATH.write_text("\n".join(lines[-MAX_EVENTS:]) + "\n", encoding="utf-8")
        except OSError:
            pass
    finally:
        if locked:
            try:
                fcntl.flock(lock_fd, fcntl.LOCK_UN)
            except Exception:
                pass
        os.close(lock_fd)


def read_events(limit: int = 40) -> list[dict[str, Any]]:
    try:
        lines = EVENTS_PATH.read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return []
    out: list[dict[str, Any]] = []
    for raw in lines[-max(1, limit):]:
        try:
            obj = json.loads(raw)
            if isinstance(obj, dict):
                out.append(obj)
        except json.JSONDecodeError:
            continue
    return list(reversed(out))


def infer_agent_from_tool(tool_name: str, args: dict[str, Any] | None = None) -> tuple[str, str, str]:
    """Return (agent_id, event_kind, short_label) for a real tool call."""
    args = args or {}
    name = (tool_name or "").lower()

    if name == "invoke_subagent":
        role_hint = str(args.get("Role") or "").lower()
        type_hint = str(args.get("TypeName") or "").lower()
        target = _match_agent_hint(role_hint, fallback="") if role_hint else ""
        if not target:
            target = _match_agent_hint(f"{type_hint} {args.get('Prompt', '')[:120]}".lower())
        role = str(args.get("Role") or args.get("TypeName") or target)[:32]
        return target, "dispatch", f"Délégation : {role}"

    if name == "send_message":
        msg = str(args.get("Message", ""))[:60]
        hint = msg.lower()
        target = _match_agent_hint(hint) if any(k in hint for k in ("revue", "approuv", "corriger", "test", "context", "reformul")) else "devil-advocate"
        return target, "review", "Échange inter-bureaux"

    if name in ("edit_file", "write_file"):
        path = str(args.get("Path", ""))
        base = os.path.basename(path)
        if "test_" in base or "/tests/" in path:
            return "qa-verifier", "tool", f"Test : {base}"
        if base in ("AGENTS.md", "README.md") or "handoff" in base.lower():
            return "memory-scribe", "context", f"Note : {base}"
        if "/agents/" in path and base.endswith(".md"):
            return "systems-architect", "tool", f"Agent : {base}"
        if _UI_HINT_RE.search(path):
            return "dev-ui", "tool", f"UI : {base}"
        if _OPS_HINT_RE.search(path):
            return "dev-ops", "tool", f"Config : {base}"
        return "dev-builder", "tool", f"Code : {base}"

    if name == "read_file":
        path = str(args.get("Path", ""))
        base = os.path.basename(path)
        if _CTX_HINT_RE.search(path):
            return "context-optimizer", "context", f"Audit : {base}"
        return "scout-researcher", "tool", f"Lecture : {base}"

    if name == "search_web":
        query = str(args.get("query", ""))[:32]
        return "scout-researcher", "tool", f"Web : {query}"

    if name == "run_command":
        cmd = str(args.get("CommandLine", ""))
        summary = str(args.get("toolSummary") or cmd.strip().split("\n")[0])[:36]
        if _CTX_HINT_RE.search(cmd) and "grep" not in cmd:
            return "context-optimizer", "context", f"Contexte : {summary}"
        if _QA_HINT_RE.search(cmd):
            return "qa-verifier", "review", f"Vérif : {summary}"
        if _OPS_HINT_RE.search(cmd):
            return "dev-ops", "tool", f"Ops : {summary}"
        return "dev-builder", "tool", f"Cmd : {summary}"

    if name in ("update_steps", "ask_question", "manage_subagents"):
        return "ceo", "dispatch", f"Pilotage : {name}"

    return "ceo", "tool", f"Outil : {name}"


def _match_agent_hint(text: str, fallback: str = "dev-builder") -> str:
    rules = [
        (("prompt-refiner", "reformul", "cadrage", "brief", "solène"), "prompt-refiner"),
        (("scope-guardian", "scope", "périmètre", "sur-ingénierie", "théo"), "scope-guardian"),
        (("scout-researcher", "research", "scout", "éclaireur", "explore", "kael"), "scout-researcher"),
        (("systems-architect", "architect", "architecture", "noé"), "systems-architect"),
        (("dev-ui", "ui", "css", "gtk", "waybar", "cairo", "visual", "mila"), "dev-ui"),
        (("dev-ops", "ops", "infra", "hyprland", "systemd", "docker", "samir"), "dev-ops"),
        (("devil-advocate", "devil", "critic", "avocat", "review", "revue", "marcus"), "devil-advocate"),
        (("qa-verifier", "qa", "test", "verifier", "vérif", "chloé"), "qa-verifier"),
        (("context-optimizer", "context", "token", "compact", "iris"), "context-optimizer"),
        (("memory-scribe", "memory", "scribe", "handoff", "archiv", "victor"), "memory-scribe"),
        (("usage-auditor", "usage", "auditeur", "quota", "coût", "cost", "finops", "damien"), "usage-auditor"),
        (("model-router", "router", "routage", "modèles", "inès"), "model-router"),
    ]
    for keywords, agent_id in rules:
        if any(kw in text for kw in keywords):
            return agent_id
    return fallback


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
    if input_tokens >= 100_000 or size_mb >= 10.0:
        return "warm", "Tiède"
    return "optimal", "Optimal"


def parse_transcript_metrics(conv_id: str, transcript_path: str | Path | None = None) -> dict[str, Any]:
    path = Path(transcript_path) if transcript_path else (BRAIN_DIR / conv_id / ".system_generated" / "logs" / "transcript.jsonl")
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
    if not path.is_file():
        return result
    try:
        st = path.stat()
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
    return result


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


def list_conversations(limit: int = 100) -> list[dict[str, Any]]:
    """Fast read-only conversation list enriched with sizes, run state, and metrics."""
    running_procs = find_running_agy_processes()
    state = load_state()
    state_sessions = state.get("sessions", {}) if isinstance(state.get("sessions"), dict) else {}
    rows: list[dict[str, Any]] = []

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
                    sess = state_sessions.get(cid, {}) if isinstance(state_sessions.get(cid), dict) else {}
                    sess_recent = (time.time() - float(sess.get("updated_at", 0) or 0)) < 180
                    is_running_hook = bool(sess.get("active")) and sess_recent
                    procs = running_procs.get(cid.lower(), [])
                    is_active = bool(is_running_db or is_running_hook or row["not_fully_idle"] or procs)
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

    return rows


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
        ensure_runtime_dir()
        fd, tmp_name = tempfile.mkstemp(prefix=".quota.", dir=str(RUNTIME_DIR))
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as fh:
                json.dump(parsed, fh, ensure_ascii=False)
            os.replace(tmp_name, QUOTA_CACHE_PATH)
        except Exception:
            try:
                os.unlink(tmp_name)
            except OSError:
                pass
    except OSError:
        pass
    return parsed


def collect_usage_summary(
    brain_dir: Path | None = None,
    roster: dict[str, Any] | None = None,
    max_sessions: int = 40,
    use_cache: bool = True,
) -> dict[str, Any]:
    """Aggregate real multi-session token, model, and tool-call usage from transcripts."""
    now = time.time()
    cache_enabled = bool(use_cache and brain_dir is None)
    if cache_enabled and USAGE_CACHE_PATH.is_file():
        try:
            age = now - USAGE_CACHE_PATH.stat().st_mtime
            if 0 <= age < USAGE_CACHE_TTL:
                cached = json.loads(USAGE_CACHE_PATH.read_text(encoding="utf-8"))
                if isinstance(cached, dict) and "total_prompt_tokens" in cached:
                    cached["quota"] = get_cached_quota()
                    return cached
        except (OSError, json.JSONDecodeError):
            pass

    target_brain = brain_dir if brain_dir is not None else BRAIN_DIR
    roster_data = roster if roster is not None else load_roster()
    roster_models: dict[str, int] = {}
    for ag in roster_data.get("agents", []):
        m = str(ag.get("model") or "inherit")
        roster_models[m] = roster_models.get(m, 0) + 1

    today_start = dt.datetime.fromtimestamp(now, tz=dt.timezone.utc).replace(
        hour=0, minute=0, second=0, microsecond=0
    ).timestamp()
    week_start = now - (7 * 86400)

    total_inp = 0
    total_cache = 0
    total_out = 0
    total_calls = 0
    total_tool_calls = 0
    today_tokens = 0
    last_7d_tokens = 0
    by_model: dict[str, dict[str, int]] = {}
    session_rows: list[dict[str, Any]] = []

    candidates: list[tuple[float, Path]] = []
    if target_brain.is_dir():
        for tf in target_brain.glob("*/.system_generated/logs/transcript.jsonl"):
            try:
                candidates.append((tf.stat().st_mtime, tf))
            except OSError:
                continue
    candidates.sort(key=lambda item: item[0], reverse=True)
    candidates = candidates[:max(1, max_sessions)]

    for mtime, tf in candidates:
        conv_id = tf.parents[2].name
        try:
            st = tf.stat()
            with tf.open("rb") as fh:
                if st.st_size > 2_000_000:
                    fh.seek(st.st_size - 2_000_000)
                    fh.readline()
                chunk = fh.read().decode("utf-8", errors="replace")
        except OSError:
            continue

        s_inp = 0
        s_cache = 0
        s_out = 0
        s_calls = 0
        s_tools = 0
        s_model = ""
        for line in chunk.splitlines():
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
            model = str(obj.get("model") or "inconnu")
            if model and model != "inconnu":
                s_model = model

            s_inp += inp_v
            s_cache += cac_v
            s_out += out_v
            s_calls += 1
            s_tools += tc_v

            rec = by_model.setdefault(
                model, {"calls": 0, "input_tokens": 0, "cache_read_tokens": 0, "output_tokens": 0}
            )
            rec["calls"] += 1
            rec["input_tokens"] += inp_v
            rec["cache_read_tokens"] += cac_v
            rec["output_tokens"] += out_v

            ts = parse_iso_timestamp(obj.get("created_at")) or mtime
            turn_tok = inp_v + cac_v + out_v
            if ts >= today_start:
                today_tokens += turn_tok
            if ts >= week_start:
                last_7d_tokens += turn_tok

        if s_calls > 0:
            total_inp += s_inp
            total_cache += s_cache
            total_out += s_out
            total_calls += s_calls
            total_tool_calls += s_tools
            session_rows.append(
                {
                    "id": conv_id,
                    "input_tokens": s_inp,
                    "cache_read_tokens": s_cache,
                    "output_tokens": s_out,
                    "prompt_tokens": s_inp + s_cache,
                    "calls": s_calls,
                    "tool_calls": s_tools,
                    "model": s_model or "inconnu",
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
        "quota": get_cached_quota(),
    }
    if cache_enabled:
        try:
            ensure_runtime_dir()
            fd, tmp_name = tempfile.mkstemp(prefix=".usage.", dir=str(RUNTIME_DIR))
            try:
                with os.fdopen(fd, "w", encoding="utf-8") as fh:
                    json.dump(summary, fh, ensure_ascii=False)
                os.replace(tmp_name, USAGE_CACHE_PATH)
            except Exception:
                try:
                    os.unlink(tmp_name)
                except OSError:
                    pass
        except OSError:
            pass
    return summary


def collect_snapshot() -> dict[str, Any]:
    """Unified telemetry snapshot consumed by Waybar, Wallpaper, Control Panel, and CLI."""
    roster = load_roster()
    state = load_state()
    conversations = list_conversations(limit=60)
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
    now = time.time()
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
        agent_states[aid] = {
            "status": status,
            "task": str(rec.get("task") or ""),
            "updated_at": updated,
            "count": int(rec.get("count", 0) or 0),
        }

    # Prune expired packets
    packets = []
    for pkt in state.get("active_packets", []) or []:
        if isinstance(pkt, dict) and now - float(pkt.get("ts", 0)) < 12.0:
            packets.append(pkt)

    return {
        "updated_at": now,
        "demo_mode": bool(state.get("demo_mode", False)),
        "wallpaper_enabled": bool(state.get("wallpaper_enabled", True)),
        "auto_compact": bool(state.get("auto_compact", True)),
        "last_auto_compact_ts": float(state.get("last_auto_compact_ts", 0.0) or 0.0),
        "last_auto_compact_msg": str(state.get("last_auto_compact_msg") or ""),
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
        "last_event": state.get("last_event"),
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
        "usage": collect_usage_summary(roster=roster),
        "events": read_events(limit=35),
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


def resume_conversation(conv_id: str, title: str = "") -> tuple[bool, str]:
    cid = conv_id.strip()
    if not UUID_RE.fullmatch(cid):
        return False, "Identifiant de conversation invalide."
    procs = find_running_agy_processes().get(cid.lower(), [])
    if procs:
        addr = _find_hyprland_window_for_pids({p["pid"] for p in procs})
        if addr and _focus_hyprland_window(addr):
            return True, f"Fenêtre existante focalisée ({title or cid[:8]})."
    label = (title or cid[:8])[:40]
    _launch_kitty(["agy", "--resume", cid], f"AGY • {label}", cwd=PROJECT_ROOT)
    return True, f"Reprise lancée : {label}"


def launch_agent(agent_id: str = "ceo", prompt: str | None = None) -> tuple[bool, str]:
    roster = load_roster()
    agent = next((a for a in roster["agents"] if a["id"] == agent_id), None)
    label = f"AGY • {agent['name']} ({agent['role']})" if agent else f"AGY • {agent_id}"
    cmd = ["agy", "--agent", agent_id]
    if prompt:
        cmd += ["-i", prompt]
    _launch_kitty(cmd, label, cwd=PROJECT_ROOT)
    return True, f"Session ouverte : {label}"


def close_conversation_process(conv_id: str) -> tuple[bool, str]:
    procs = find_running_agy_processes().get(conv_id.lower(), [])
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
        sess = st.setdefault("sessions", {}).setdefault(conv_id, {})
        sess["active"] = False
        sess["updated_at"] = time.time()
    update_state(_mark_closed)
    append_event({"kind": "session", "from": "ceo", "to": "context-optimizer", "label": f"Fermée : {conv_id[:8]}", "conv_id": conv_id})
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


def compact_conversations(conv_id: str | None = None, dry_run: bool = False) -> tuple[bool, str]:
    cmd = ["agy", "conversations", "compact"]
    if dry_run:
        cmd.append("--dry-run")
    else:
        cmd.append("-y")
    before_mb = 0.0
    if conv_id:
        if not UUID_RE.fullmatch(conv_id.strip()):
            return False, "ID invalide."
        cmd.append(conv_id)
        before_mb = round(_conversation_size_bytes(conv_id) / (1024 * 1024), 2)
    try:
        proc = subprocess.run(cmd, text=True, capture_output=True, timeout=120)
    except Exception as exc:
        return False, f"Erreur compaction : {exc}"
    output = (proc.stdout or proc.stderr or "").strip()
    if proc.returncode == 0 and not dry_run:
        n_comp, n_skip = _parse_compact_counts(output)
        if "No conversations matched" in output or (n_comp == 0 and ("Skipping" in output or n_skip > 0)):
            return False, "Aucune conversation compactable (session active ou déjà compactée)."
        saved_txt = ""
        if conv_id:
            after_mb = round(_conversation_size_bytes(conv_id) / (1024 * 1024), 2)
            saved = max(0.0, round(before_mb - after_mb, 1))
            saved_txt = f" (-{saved:.1f} Mo)" if saved > 0 else ""
        append_event({"kind": "context", "from": "context-optimizer", "to": "memory-scribe", "label": f"Compaction : {conv_id[:8] if conv_id else 'inactives'}{saved_txt}"})
        return True, (f"{conv_id[:8]} compactée{saved_txt}." if conv_id else (output[-300:] or "Compaction terminée."))
    return proc.returncode == 0, output[-400:] if output else "Compaction terminée."


def maybe_auto_compact(
    min_cooldown_sec: float = 1800.0,
    heavy_min_mb: float = HEAVY_SIZE_MB,
    heavy_min_tokens: int = HEAVY_TOKENS,
    min_idle_sec: float = AUTO_COMPACT_MIN_IDLE_SEC,
) -> tuple[bool, str]:
    """Auto-compact idle conversations heavy by disk size OR prompt tokens (keeps backups)."""
    state = load_state()
    if not state.get("auto_compact", True):
        return False, "Auto-compaction désactivée."
    now = time.time()
    last_ts = float(state.get("last_auto_compact_ts", 0.0) or 0.0)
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
        return False, "Aucune nouvelle conversation inactive lourde (taille ou tokens) à compacter."
    target_ids = [c["id"] for c in targets]
    before_mb = sum(float(c["size_mb"]) for c in targets)
    try:
        proc = subprocess.run(
            ["agy", "conversations", "compact", "-y", *target_ids],
            text=True,
            capture_output=True,
            timeout=120,
        )
    except Exception as exc:
        return False, f"Erreur auto-compaction : {exc}"
    output = (proc.stdout or proc.stderr or "").strip()
    n_comp, n_skip = _parse_compact_counts(output)
    post_rows = {c["id"]: c for c in list_conversations(limit=100) if c["id"] in target_ids} if proc.returncode == 0 else {}
    new_sizes = {cid: r["size_mb"] for cid, r in post_rows.items()}
    new_steps = {cid: int(r.get("step_count") or 0) for cid, r in post_rows.items()}
    after_mb = sum(float(r["size_mb"]) for r in post_rows.values()) if post_rows else before_mb
    saved_mb = max(0.0, round(before_mb - after_mb, 1))
    if proc.returncode != 0:
        summary = f"Échec : {output[:80]}"
    elif n_comp == 0 and ("No conversations matched" in output or n_skip > 0):
        summary = f"0 compactée ({n_skip} ignorée(s))"
    else:
        shown = n_comp if n_comp > 0 else len(target_ids)
        saved_txt = f" (-{saved_mb:.1f} Mo)" if saved_mb > 0 else ""
        skip_txt = f", {n_skip} ignorée(s)" if n_skip > 0 else ""
        summary = f"{shown} conv. compactée(s){saved_txt}{skip_txt}"

    def _mut(st: dict[str, Any]) -> None:
        st["last_auto_compact_ts"] = now
        st["last_auto_compact_msg"] = summary
        if new_sizes:
            st.setdefault("compacted_sizes", {}).update(new_sizes)
        if new_steps:
            st.setdefault("compacted_steps", {}).update(new_steps)
        agents = st.setdefault("agents", {})
        agents["context-optimizer"] = {
            "status": "done" if proc.returncode == 0 else "reviewing",
            "task": f"Auto : {summary[:26]}",
            "updated_at": now,
            "count": int(agents.get("context-optimizer", {}).get("count", 0)) + 1,
        }
        agents["memory-scribe"] = {
            "status": "done" if proc.returncode == 0 else "idle",
            "task": "Backups conservés",
            "updated_at": now,
            "count": int(agents.get("memory-scribe", {}).get("count", 0)) + 1,
        }
        pkts = [p for p in (st.get("active_packets") or []) if isinstance(p, dict) and now - float(p.get("ts", 0)) < 12.0][-12:]
        pkts.append({"from": "context-optimizer", "to": "memory-scribe", "kind": "context", "label": "Auto-compact", "ts": now})
        st["active_packets"] = pkts
        st["last_event"] = {"kind": "context", "from": "context-optimizer", "to": "memory-scribe", "label": f"Auto-compaction : {summary}", "ts": now}

    update_state(_mut)
    append_event({"kind": "context", "from": "context-optimizer", "to": "memory-scribe", "label": f"Auto-compaction : {summary}"})
    return proc.returncode == 0, output or summary


def delete_conversation(conv_id: str) -> tuple[bool, str]:
    if not UUID_RE.fullmatch(conv_id.strip()):
        return False, "ID invalide."
    try:
        proc = subprocess.run(["agy", "conversations", "clean", "-y", conv_id], text=True, capture_output=True, timeout=30)
    except Exception as exc:
        return False, f"Erreur suppression : {exc}"
    output = (proc.stdout or proc.stderr or "").strip()
    db_still_exists = (CONVERSATIONS_DIR / f"{conv_id}.db").is_file()
    if proc.returncode != 0:
        return False, output[-300:] or "Échec de la suppression."
    if "Skipped" in output or "No conversations matched" in output or db_still_exists:
        cont_pids = _find_continue_agy_pids()
        if cont_pids:
            pid_txt = ", ".join(str(p) for p in cont_pids)
            return False, f"Ouverte dans un autre processus (ex. terminal agy -c, PID {pid_txt}). Fermez-le puis réessayez."
        return False, "Impossible de supprimer : conversation encore ouverte dans un autre processus."
    append_event({"kind": "session", "from": "context-optimizer", "to": "memory-scribe", "label": f"Supprimée : {conv_id[:8]}"})
    return True, output[-300:] if output else "Conversation supprimée."


def archive_conversation_api(conv_id: str, archived: bool = True) -> tuple[bool, str]:
    addr = os.environ.get("ANTIGRAVITY_LS_ADDRESS")
    token = os.environ.get("ANTIGRAVITY_CSRF_TOKEN")
    if not addr or not token:
        return False, "API ConversationService indisponible hors session agy."
    req = urllib.request.Request(
        f"http://{addr}/product.v1.ConversationService/UpdateConversation",
        data=json.dumps({"conversationId": conv_id, "annotations": {"archived": archived}}).encode("utf-8"),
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
