"""Ultra-fast, stdlib-only runtime state and routing helpers for Antigravity hooks.

Strictly avoids importing sqlite3, subprocess, or urllib so hook invocations
stay lightweight and never stall the agent loop.
"""

from __future__ import annotations

import fcntl
import json
import os
import re
import stat
import tempfile
import time
from pathlib import Path
from typing import Any

PROJECT_ROOT = Path(__file__).resolve().parent.parent
RUNTIME_DIR = Path(os.environ.get("XDG_RUNTIME_DIR") or f"/tmp/agentic-{os.getuid()}") / "agentic"
STATE_PATH = RUNTIME_DIR / "state.json"
EVENTS_PATH = RUNTIME_DIR / "events.jsonl"
LOCK_PATH = RUNTIME_DIR / "state.lock"
MAX_EVENTS = 180
EVENTS_MAX_BYTES = 120_000
STATE_LOCK_TIMEOUT_SEC = 0.6
EVENT_LOCK_TIMEOUT_SEC = 0.4
LOCK_RETRY_SLEEP_SEC = 0.015

_UI_HINT_RE = re.compile(
    r"(\.css|\.qml|\.html|\.svg|\.tsx|\.jsx|waybar|/ui/|openspace|control_panel|style\.|theme)",
    re.I,
)
_OPS_HINT_RE = re.compile(
    r"(hypr|\.sh$|install|hooks\.json|systemd|docker|tmux|ln\s+-s|hyprctl|systemctl|waybar|backup|\.bak)",
    re.I,
)
_QA_HINT_RE = re.compile(
    r"(pytest|unittest|test_|py_compile|bash\s+-n|\bgrim\b|verify|check|lint|jq\s)",
    re.I,
)
_CTX_HINT_RE = re.compile(
    r"(transcript\.jsonl|conversation_summaries|agy\s+conversations|compact|token|context)",
    re.I,
)

_AGENT_HINT_RULES: tuple[tuple[tuple[str, ...], str], ...] = (
    (("prompt-refiner", "reformul", "cadrage", "brief", "solène"), "prompt-refiner"),
    (("scope-guardian", "scope", "périmètre", "sur-ingénierie", "théo"), "scope-guardian"),
    (("scout-researcher", "research", "scout", "éclaireur", "explore", "kael"), "scout-researcher"),
    (("systems-architect", "architect", "architecture", "noé"), "systems-architect"),
    (("dev-builder", "builder", "core", "backend", "léo"), "dev-builder"),
    (("dev-ui", "ui", "css", "gtk", "waybar", "cairo", "visual", "mila"), "dev-ui"),
    (("dev-ops", "ops", "infra", "hyprland", "systemd", "docker", "samir"), "dev-ops"),
    (("devil-advocate", "devil", "critic", "avocat", "review", "revue", "marcus"), "devil-advocate"),
    (("qa-verifier", "qa", "test", "verifier", "vérif", "chloé"), "qa-verifier"),
    (("context-optimizer", "context", "token", "compact", "iris"), "context-optimizer"),
    (("memory-scribe", "memory", "scribe", "handoff", "archiv", "victor"), "memory-scribe"),
    (("usage-auditor", "usage", "auditeur", "quota", "coût", "cost", "finops", "damien"), "usage-auditor"),
    (("model-router", "router", "routage", "modèles", "inès"), "model-router"),
    (("ceo", "aria"), "ceo"),
)


def _is_tmp_agentic_dir(path: Path) -> bool:
    return path == Path(f"/tmp/agentic-{os.getuid()}") or (
        path.parent == Path("/tmp") and path.name.startswith("agentic-")
    )


def _ensure_owned_dir(path: Path) -> None:
    """Create or validate a directory without following symlinks and enforce 0o700."""
    uid = os.getuid()
    try:
        st = os.lstat(path)
    except FileNotFoundError:
        try:
            os.mkdir(path, 0o700)
        except FileExistsError:
            pass
        st = os.lstat(path)

    if stat.S_ISLNK(st.st_mode):
        raise PermissionError(f"Refusing symlink runtime directory: {path}")
    if not stat.S_ISDIR(st.st_mode):
        raise PermissionError(f"Runtime path is not a directory: {path}")
    if st.st_uid != uid:
        raise PermissionError(f"Runtime directory {path} owned by uid {st.st_uid}, expected {uid}")

    flags = os.O_RDONLY | os.O_DIRECTORY | getattr(os, "O_NOFOLLOW", 0)
    fd = os.open(str(path), flags)
    try:
        fst = os.fstat(fd)
        if not stat.S_ISDIR(fst.st_mode) or fst.st_uid != uid:
            raise PermissionError(f"Runtime directory ownership changed during validation: {path}")
        try:
            os.fchmod(fd, 0o700)
        except OSError:
            pass
    finally:
        os.close(fd)


def ensure_runtime_dir(target: Path | None = None) -> Path:
    """Ensure the runtime directory exists securely (rejects symlinks and wrong owner)."""
    path = RUNTIME_DIR if target is None else target
    parent = path.parent
    if _is_tmp_agentic_dir(parent):
        _ensure_owned_dir(parent)
    elif not parent.exists():
        parent.mkdir(parents=True, exist_ok=True)
    _ensure_owned_dir(path)
    return path


def _default_state() -> dict[str, Any]:
    return {
        "version": 1,
        "updated_at": time.time(),
        "demo_mode": False,
        "wallpaper_enabled": True,
        "privacy_mode": False,
        "auto_compact": False,
        "last_auto_compact_ts": 0.0,
        "last_auto_compact_msg": "",
        "last_auto_compact_pending": "",
        "compacted_sizes": {},
        "compacted_steps": {},
        "context_alert_buckets": {},
        "custom_titles": {},
        "active_account_id": "",
        "active_account_label": "",
        "account_epoch": 0,
        "account_switched_at": 0.0,
        "agents": {},
        "sessions": {},
        "active_packets": [],
        "last_event": None,
    }


def _atomic_write_json(path: Path, data: dict[str, Any]) -> None:
    """Atomically persist compact JSON with flush, fsync, and os.replace."""
    ensure_runtime_dir(path.parent)
    fd, tmp_name = tempfile.mkstemp(prefix=f".{path.name}.", dir=str(path.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(data, fh, ensure_ascii=False, separators=(",", ":"))
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp_name, path)
    except Exception:
        try:
            os.unlink(tmp_name)
        except OSError:
            pass
        raise


def load_state() -> dict[str, Any]:
    """Load runtime state merged over defaults, failing open on missing/corrupt JSON."""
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


def _acquire_flock(lock_fd: int, timeout_sec: float) -> bool:
    deadline = time.monotonic() + max(0.0, timeout_sec)
    while True:
        try:
            fcntl.flock(lock_fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            return True
        except BlockingIOError:
            if time.monotonic() >= deadline:
                return False
            time.sleep(LOCK_RETRY_SLEEP_SEC)


def update_state(mutator, strict: bool = False) -> dict[str, Any]:
    """Read-modify-write state.json under flock; fail open by default or raise when strict=True."""
    ensure_runtime_dir(STATE_PATH.parent)
    lock_fd = os.open(str(LOCK_PATH), os.O_CREAT | os.O_RDWR, 0o600)
    locked = False
    try:
        locked = _acquire_flock(lock_fd, STATE_LOCK_TIMEOUT_SEC)
        if not locked:
            if strict:
                raise TimeoutError("Verrou state.json occupé")
            return load_state()
        state = load_state()
        mutator(state)
        state["updated_at"] = time.time()
        _atomic_write_json(STATE_PATH, state)
        return state
    finally:
        if locked:
            try:
                fcntl.flock(lock_fd, fcntl.LOCK_UN)
            except OSError:
                pass
        os.close(lock_fd)


def _truncate_events_atomic(path: Path) -> None:
    lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
    trimmed = "\n".join(lines[-MAX_EVENTS:]) + ("\n" if lines else "")
    fd, tmp_name = tempfile.mkstemp(prefix=".events.", dir=str(path.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(trimmed)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp_name, path)
    except Exception:
        try:
            os.unlink(tmp_name)
        except OSError:
            pass
        raise


def append_event(event: dict[str, Any]) -> bool:
    """Append a structured event under flock; skip if lock times out and truncate atomically."""
    ensure_runtime_dir(EVENTS_PATH.parent)
    payload = {"ts": time.time(), **event}
    line = json.dumps(payload, ensure_ascii=False, separators=(",", ":")) + "\n"
    lock_fd = os.open(str(LOCK_PATH), os.O_CREAT | os.O_RDWR, 0o600)
    locked = False
    try:
        locked = _acquire_flock(lock_fd, EVENT_LOCK_TIMEOUT_SEC)
        if not locked:
            return False
        ev_fd = os.open(str(EVENTS_PATH), os.O_CREAT | os.O_WRONLY | os.O_APPEND, 0o600)
        try:
            with os.fdopen(ev_fd, "a", encoding="utf-8") as fh:
                fh.write(line)
                fh.flush()
        except Exception:
            raise
        try:
            if EVENTS_PATH.stat().st_size > EVENTS_MAX_BYTES:
                _truncate_events_atomic(EVENTS_PATH)
        except OSError:
            pass
        return True
    finally:
        if locked:
            try:
                fcntl.flock(lock_fd, fcntl.LOCK_UN)
            except OSError:
                pass
        os.close(lock_fd)


def redact_for_privacy(text: str, enabled: bool = True, placeholder: str = "[masqué]") -> str:
    """Mask free-form text when privacy mode is enabled."""
    if not text:
        return ""
    return placeholder if enabled else str(text)


def _match_agent_hint(text: str, fallback: str = "dev-builder") -> str:
    for keywords, agent_id in _AGENT_HINT_RULES:
        if any(kw in text for kw in keywords):
            return agent_id
    return fallback


def route_tool_to_agent(
    tool_name: str,
    args: dict[str, Any] | None = None,
    *,
    privacy_mode: bool = False,
) -> tuple[str, str, str, str]:
    """Return (agent_id, event_kind, short_label, source) for a tool call.

    source is "real" for explicit invoke_subagent Role/TypeName matches,
    and "inferred" for regex/heuristic routing.
    """
    args = args or {}
    name = (tool_name or "").lower()

    if name == "invoke_subagent":
        role_raw = str(args.get("Role") or "").strip()
        type_raw = str(args.get("TypeName") or "").strip()
        role_match = _match_agent_hint(role_raw.lower(), fallback="") if role_raw else ""
        type_match = _match_agent_hint(type_raw.lower(), fallback="") if type_raw else ""
        if role_match or type_match:
            target = role_match or type_match
            source = "real"
        else:
            target = _match_agent_hint(str(args.get("Prompt", "")[:120]).lower())
            source = "inferred"
        shown = target if privacy_mode else ((role_raw or type_raw or target)[:32])
        return target, "dispatch", f"Délégation : {shown}", source

    if name == "send_message":
        msg = str(args.get("Message", ""))[:60]
        hint = msg.lower()
        target = (
            _match_agent_hint(hint)
            if any(k in hint for k in ("revue", "approuv", "corriger", "test", "context", "reformul"))
            else "devil-advocate"
        )
        return target, "review", "Échange inter-bureaux", "inferred"

    if name in ("edit_file", "write_file"):
        path = str(args.get("Path", ""))
        base = os.path.basename(path)
        shown = "" if privacy_mode else f" : {base}"
        if "test_" in base or "/tests/" in path:
            return "qa-verifier", "tool", f"Test{shown}", "inferred"
        if base in ("AGENTS.md", "README.md") or "handoff" in base.lower():
            return "memory-scribe", "context", f"Note{shown}", "inferred"
        if "/agents/" in path and base.endswith(".md"):
            return "systems-architect", "tool", f"Agent{shown}", "inferred"
        if _UI_HINT_RE.search(path):
            return "dev-ui", "tool", f"UI{shown}", "inferred"
        if _OPS_HINT_RE.search(path):
            return "dev-ops", "tool", f"Config{shown}", "inferred"
        return "dev-builder", "tool", f"Code{shown}", "inferred"

    if name == "read_file":
        path = str(args.get("Path", ""))
        base = os.path.basename(path)
        shown = "" if privacy_mode else f" : {base}"
        if _CTX_HINT_RE.search(path):
            return "context-optimizer", "context", f"Audit{shown}", "inferred"
        return "scout-researcher", "tool", f"Lecture{shown}", "inferred"

    if name == "search_web":
        query = str(args.get("query", ""))[:32]
        label = "Web" if privacy_mode else f"Web : {query}"
        return "scout-researcher", "tool", label, "inferred"

    if name == "run_command":
        cmd = str(args.get("CommandLine", ""))
        summary = str(args.get("toolSummary") or cmd.strip().split("\n")[0])[:36]
        shown = "" if privacy_mode else f" : {summary}"
        if _CTX_HINT_RE.search(cmd) and "grep" not in cmd:
            return "context-optimizer", "context", f"Contexte{shown}", "inferred"
        if _QA_HINT_RE.search(cmd):
            return "qa-verifier", "review", f"Vérif{shown}", "inferred"
        if _OPS_HINT_RE.search(cmd):
            return "dev-ops", "tool", f"Ops{shown}", "inferred"
        return "dev-builder", "tool", f"Cmd{shown}", "inferred"

    if name in ("update_steps", "ask_question", "manage_subagents"):
        return "ceo", "dispatch", f"Pilotage : {name}", "inferred"

    return "ceo", "tool", f"Outil : {name}", "inferred"
