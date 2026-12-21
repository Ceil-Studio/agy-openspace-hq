"""Durable custom conversation titles (survive reboots, unlike the tmpfs runtime state).

Storage: ``$XDG_STATE_HOME/agentic/titles.json`` (default ``~/.local/state/agentic``),
directory 0o700, file 0o600, atomic writes under ``fcntl.flock`` on ``titles.lock``.
Format: ``{"version": 1, "titles": {"<uuid-lower>": "<titre>"}}``.

Legacy titles still stored in the runtime ``state.json`` (``custom_titles``) are merged
into the durable file (durable wins on conflict), then removed from ``state.json`` with a
compare-and-delete so concurrent legacy writes are never lost.
"""

from __future__ import annotations

import fcntl
import json
import os
import re
import time
from pathlib import Path
from typing import Any

from core import hook_fast

MAX_TITLE_LEN = 80
TITLES_LOCK_TIMEOUT_SEC = 2.0
UUID_RE = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}", re.IGNORECASE)


def _default_state_home() -> Path:
    raw = os.environ.get("XDG_STATE_HOME", "").strip()
    base = Path(raw) if raw and os.path.isabs(raw) else Path.home() / ".local" / "state"
    return base / "agentic"


TITLES_PATH = _default_state_home() / "titles.json"


class TitlesLockTimeout(TimeoutError):
    """Raised when titles.lock cannot be acquired in time."""


def normalize_title(title: Any) -> str:
    """Collapse whitespace and clamp to MAX_TITLE_LEN."""
    return " ".join(str(title or "").split())[:MAX_TITLE_LEN].strip()


def _sanitize(raw: Any) -> dict[str, str]:
    """Keep only valid UUID keys (lower-cased) with non-empty, clamped titles."""
    if not isinstance(raw, dict):
        return {}
    out: dict[str, str] = {}
    for key, value in raw.items():
        cid = str(key or "").strip().lower()
        clean = normalize_title(value)
        if UUID_RE.fullmatch(cid) and clean:
            out[cid] = clean
    return out


# --- durable file -------------------------------------------------------------------------


def _read_raw() -> bytes:
    with TITLES_PATH.open("rb") as fh:
        return fh.read()


def _parse(raw: bytes) -> dict[str, str] | None:
    """Return sanitized titles, or None when the content is corrupt (bad UTF-8/JSON/shape)."""
    try:
        data = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, ValueError):
        return None
    if not isinstance(data, dict):
        return None
    titles = data.get("titles", {})
    if not isinstance(titles, dict):
        return None
    return _sanitize(titles)


def _backup_corrupt(raw: bytes) -> None:
    """Best-effort copy of a corrupt titles.json to titles.json.corrupt.<ts> (0o600)."""
    backup = TITLES_PATH.with_name(f"{TITLES_PATH.name}.corrupt.{time.time_ns()}")
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0)
    try:
        fd = os.open(str(backup), flags, 0o600)
    except OSError:
        return
    try:
        with os.fdopen(fd, "wb") as fh:
            fh.write(raw)
            fh.flush()
            os.fsync(fh.fileno())
    except OSError:
        pass


def _read_durable_for_write() -> tuple[dict[str, str], bool]:
    """Strict read used before writing: (titles, was_corrupt).

    Missing file -> ({}, False). Other OSError (permissions, I/O) propagates so we never
    overwrite a file we could not read. Corrupt content is backed up then treated as {}.
    """
    try:
        raw = _read_raw()
    except FileNotFoundError:
        return {}, False
    parsed = _parse(raw)
    if parsed is None:
        _backup_corrupt(raw)
        return {}, True
    return parsed, False


def _read_durable(strict: bool = False) -> dict[str, str]:
    """Read titles.json. Non-strict: fail-open {} on any error. Strict: see _read_durable_for_write."""
    if strict:
        return _read_durable_for_write()[0]
    try:
        raw = _read_raw()
    except OSError:
        return {}
    return _parse(raw) or {}


def _fsync_dir(path: Path) -> None:
    try:
        fd = os.open(str(path), os.O_RDONLY | os.O_DIRECTORY)
    except OSError:
        return
    try:
        os.fsync(fd)
    except OSError:
        pass
    finally:
        os.close(fd)


def _write_durable(titles: dict[str, str]) -> None:
    """Atomic write (tmp 0o600 + fsync + os.replace + dir fsync) inside a 0o700 directory."""
    hook_fast._atomic_write_json(TITLES_PATH, {"version": 1, "titles": dict(sorted(titles.items()))})
    _fsync_dir(TITLES_PATH.parent)


# --- legacy runtime state ----------------------------------------------------------------


def _legacy_raw(state: dict[str, Any] | None) -> dict[Any, Any]:
    if state is None:
        try:
            state = hook_fast.load_state()
        except Exception:
            return {}
    raw = state.get("custom_titles") if isinstance(state, dict) else None
    return raw if isinstance(raw, dict) else {}


def _clear_legacy(migrated: dict[str, str]) -> None:
    """Compare-and-delete migrated entries from state.json; purge invalid ones (best effort)."""

    def _mut(st: dict[str, Any]) -> None:
        legacy = st.get("custom_titles")
        if not isinstance(legacy, dict):
            st["custom_titles"] = {}
            return
        for key in list(legacy.keys()):
            cid = str(key or "").strip().lower()
            clean = normalize_title(legacy[key])
            if not UUID_RE.fullmatch(cid) or not clean:
                legacy.pop(key, None)
            elif cid in migrated and clean == migrated[cid]:
                legacy.pop(key, None)

    try:
        hook_fast.update_state(_mut)
    except OSError:
        pass


def _open_lock() -> int:
    lock_path = TITLES_PATH.with_name("titles.lock")
    fd = os.open(str(lock_path), os.O_CREAT | os.O_RDWR | getattr(os, "O_NOFOLLOW", 0), 0o600)
    try:
        os.fchmod(fd, 0o600)
    except OSError:
        pass
    return fd


def _locked_mutation(mutator) -> dict[str, str]:
    """Under titles.lock: strict durable read, merge fresh legacy, mutate, persist, purge legacy."""
    hook_fast.ensure_runtime_dir(TITLES_PATH.parent)
    lock_fd = _open_lock()
    locked = False
    try:
        locked = hook_fast._acquire_flock(lock_fd, TITLES_LOCK_TIMEOUT_SEC)
        if not locked:
            raise TitlesLockTimeout("Verrou titles.json occupé")
        current, was_corrupt = _read_durable_for_write()
        legacy_raw = _legacy_raw(None)  # always fresh, never a caller snapshot
        legacy = _sanitize(legacy_raw)
        updated = {**legacy, **current}  # durable wins on conflict
        mutator(updated)
        if updated != current or was_corrupt:
            _write_durable(updated)
        if legacy_raw:
            _clear_legacy(legacy)
        return updated
    finally:
        if locked:
            try:
                fcntl.flock(lock_fd, fcntl.LOCK_UN)
            except OSError:
                pass
        os.close(lock_fd)


# --- public API --------------------------------------------------------------------------


def load_titles_strict() -> dict[str, str]:
    """Read durable titles strictly without swallowing OSError or corrupt JSON.

    Missing durable file returns legacy state titles (or {}). Corrupt JSON raises
    ValueError without rewriting or backing up the file.
    """
    try:
        raw = _read_raw()
    except FileNotFoundError:
        durable: dict[str, str] = {}
    else:
        parsed = _parse(raw)
        if parsed is None:
            raise ValueError(f"titles.json corrompu : {TITLES_PATH}")
        durable = parsed
    legacy = _sanitize(_legacy_raw(None))
    return {**legacy, **durable} if legacy else durable


def load_custom_titles(state: dict[str, Any] | None = None) -> dict[str, str]:
    """Return {uuid-lower: title}; fail-open {} and transparently migrate legacy state titles.

    ``state`` (already-loaded runtime state) is only a fast path to detect legacy entries;
    the migration itself always re-reads state.json under the titles lock.
    """
    durable = _read_durable()
    legacy_raw = _legacy_raw(state)
    if not legacy_raw:
        return durable
    try:
        return _locked_mutation(lambda _titles: None)
    except (OSError, TimeoutError):
        return {**_sanitize(legacy_raw), **durable}  # display-only fallback, nothing persisted


def set_title(conv_id: str, title: str) -> str:
    """Set (or reset when empty) a title; returns the stored clean title.

    Raises ValueError (bad id), TitlesLockTimeout, or OSError (unreadable/unwritable file).
    """
    cid = str(conv_id or "").strip().lower()
    if not UUID_RE.fullmatch(cid):
        raise ValueError("invalid conversation id")
    clean = normalize_title(title)

    def _mut(titles: dict[str, str]) -> None:
        if clean:
            titles[cid] = clean
        else:
            titles.pop(cid, None)

    _locked_mutation(_mut)
    return clean


def remove_title(conv_id: str) -> None:
    """Remove a title (e.g. after conversation deletion). Raises TitlesLockTimeout/OSError."""
    set_title(conv_id, "")
