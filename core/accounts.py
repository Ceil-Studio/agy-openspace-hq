"""Opaque multi-account vault for Google `agy` OAuth tokens.

Depends strictly on stdlib and `core.hook_fast`.
Conversations stay shared across accounts (Option B); only the opaque auth
bundle (`antigravity-oauth-token`, `antigravity-oauth-token-unified`, and
`antigravity-unified-session`) is swapped atomically under exclusive `flock`
with strict fail-closed guards.

Security invariants:
- Never parses, decodes, logs, prints, or copies auth token files or session
  markers to `/tmp` or `$XDG_RUNTIME_DIR`. Only opaque bytes and `sha256`
  digests are used.
- Rejects symlinks (`lstat`/`O_NOFOLLOW`) and foreign owners (`uid != getuid()`).
- Directories use mode `0o700`; vault files, locks, and quota snapshots use `0o600`.
- Raw emails from `agy login --status` exist transiently in memory only, and are
  immediately reduced to `email_masked` and (only when unmasked) a salted
  HMAC-SHA256 prefix (`email_hmac`). When the CLI returns an already-masked
  email containing `*`, `email_hmac` is left empty and identity verification
  relies strictly on `token_sha256` (fail-closed on unknown rotation).
"""

from __future__ import annotations

import contextlib
import errno
import fcntl
import hashlib
import hmac
import json
import math
import os
import re
import secrets
import signal
import stat
import subprocess
import tempfile
import time
from pathlib import Path
from typing import Any, Callable, Iterator

from core import hook_fast


def _default_state_home() -> Path:
    raw = os.environ.get("XDG_STATE_HOME", "").strip()
    base = Path(raw) if raw and os.path.isabs(raw) else Path.home() / ".local" / "state"
    return base / "agentic"


def _default_app_data_dir() -> Path:
    raw = os.environ.get("ANTIGRAVITY_APP_DATA_DIR", "").strip()
    return Path(raw) if raw and os.path.isabs(raw) else Path.home() / ".gemini" / "antigravity-cli"


ACCOUNTS_DIR = _default_state_home() / "accounts"
REGISTRY_PATH = ACCOUNTS_DIR / "registry.json"
LOCK_PATH = ACCOUNTS_DIR / "accounts.lock"
SLOTS_DIR = ACCOUNTS_DIR / "slots"
LIVE_TOKEN_PATH = _default_app_data_dir() / "antigravity-oauth-token"
LIVE_UNIFIED_TOKEN_PATH: Path | None = None
LIVE_UNIFIED_MARKER_PATH: Path | None = None
QUOTA_BY_ACCOUNT_DIR = hook_fast.RUNTIME_DIR / "quota_by_account"
PROC_ROOT = Path("/proc")
SLOT_OPTIONAL_FILES: tuple[str, ...] = ()

_AUTH_ROLE_ORDER: tuple[str, ...] = ("legacy", "unified", "marker")
_AUTH_TOKEN_ROLES: frozenset[str] = frozenset({"legacy", "unified"})
_SLOT_AUTH_FILENAMES: dict[str, str] = {
    "legacy": "token.opaque",
    "unified": "token-unified.opaque",
    "marker": "unified-session.marker",
}

ACCOUNTS_LOCK_TIMEOUT_SEC = 3.0
_MAX_TOKEN_BYTES = 10 * 1024 * 1024
_MAX_LABEL_LEN = 48
_SLOT_ID_RE = re.compile(r"\A[a-z0-9][a-z0-9_-]{0,23}\Z")
_EMAIL_RE = re.compile(r"([A-Za-z0-9._%+\-*]+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,})")
_ANSI_RE = re.compile(r"\x1b\[[0-9;?]*[ -/]*[@-~]")
_CTRL_RE = re.compile(r"[\x00-\x1f\x7f]")
_KEYRING_BUS_NAMES = frozenset({"org.freedesktop.secrets", "org.kde.secretservicecompat"})
_SERVER_INACTIVE_MARKERS = ("inactive", "not running", "stopped", "not active")
_RUNTIME_CACHE_FILES = ("quota_cache.json", "models_cache.json", "waybar_cache.json")
_PENDING_RESTORE_PREFIX = ".pending_restore."


def _safe_int(val: Any) -> int:
    if isinstance(val, bool):
        return 0
    try:
        return max(0, int(val or 0))
    except (TypeError, ValueError):
        return 0


def validate_slot_id(slot_id: str) -> str:
    """Validate slot identifier strictly against `^[a-z0-9][a-z0-9_-]{0,23}$`."""
    if not isinstance(slot_id, str) or not _SLOT_ID_RE.fullmatch(slot_id):
        raise ValueError(
            "ID de slot invalide (1 à 24 caractères : a-z, 0-9, _ ou -, débutant par a-z ou 0-9)."
        )
    return slot_id


def _clean_label(label: str, fallback: str = "") -> str:
    text = _ANSI_RE.sub("", str(label or ""))
    text = _CTRL_RE.sub(" ", text)
    clean = " ".join(text.split())[:_MAX_LABEL_LEN].strip()
    return clean if clean else fallback


def _runtime_dir() -> Path:
    return hook_fast.RUNTIME_DIR


def _mask_email(raw_email: str) -> str:
    email = raw_email.strip().lower()
    if "@" not in email:
        return ""
    if "*" in email:
        return email[:64]
    local, domain = email.split("@", 1)
    if not local or not domain:
        return ""
    if len(local) == 1:
        masked_local = "*"
    elif len(local) == 2:
        masked_local = f"{local[0]}*"
    else:
        masked_local = f"{local[:2]}***"
    return f"{masked_local}@{domain}"[:64]


def _compute_email_hmac(raw_email: str, salt_hex: str) -> str:
    """Compute truncated HMAC-SHA256 only for unmasked emails (no '*' wildcard)."""
    email = raw_email.strip().lower()
    if not email or "@" not in email or "*" in email:
        return ""
    try:
        salt = bytes.fromhex(salt_hex)
    except ValueError:
        return ""
    if len(salt) < 16:
        return ""
    return hmac.new(salt, email.encode("utf-8"), hashlib.sha256).hexdigest()[:16]


def _sha256_hex(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _live_auth_paths() -> dict[str, Path]:
    """Return the three live auth file paths (`legacy`, `unified`, `marker`)."""
    unified = (
        LIVE_UNIFIED_TOKEN_PATH
        if LIVE_UNIFIED_TOKEN_PATH is not None
        else LIVE_TOKEN_PATH.with_name(f"{LIVE_TOKEN_PATH.name}-unified")
    )
    if LIVE_UNIFIED_MARKER_PATH is not None:
        marker = LIVE_UNIFIED_MARKER_PATH
    elif LIVE_TOKEN_PATH.parent.name == "antigravity-cli":
        marker = LIVE_TOKEN_PATH.parent.parent / "antigravity-unified-session"
    else:
        marker = LIVE_TOKEN_PATH.with_name("antigravity-unified-session")
    return {
        "legacy": LIVE_TOKEN_PATH,
        "unified": unified,
        "marker": marker,
    }


def _bundle_has_token(bundle: dict[str, bytes]) -> bool:
    """Return True when the bundle contains at least one token file (marker alone is insufficient)."""
    return any(role in bundle for role in _AUTH_TOKEN_ROLES)


def _bundle_auth_files(bundle: dict[str, bytes]) -> list[str]:
    return sorted(bundle.keys())


def _bundle_sha256(bundle: dict[str, bytes]) -> str:
    """Hash an auth bundle, staying byte-compatible with legacy `token.opaque`-only slots."""
    if not bundle:
        return ""
    if set(bundle.keys()) == {"legacy"}:
        return _sha256_hex(bundle["legacy"])
    digest = hashlib.sha256()
    digest.update(b"agy-auth-bundle-v1\x00")
    for role in sorted(bundle.keys()):
        data = bundle[role]
        role_bytes = role.encode("ascii")
        digest.update(len(role_bytes).to_bytes(4, "big"))
        digest.update(role_bytes)
        digest.update(len(data).to_bytes(8, "big"))
        digest.update(data)
    return digest.hexdigest()


def _check_no_symlink_and_owner(path: Path, *, expect_dir: bool | None = None) -> os.stat_result | None:
    """Inspect path with lstat; refuse symlinks, wrong owner, and mismatched file kind."""
    try:
        st = os.lstat(path)
    except FileNotFoundError:
        return None
    if stat.S_ISLNK(st.st_mode):
        raise PermissionError(f"Lien symbolique refusé : {path}")
    uid = os.getuid()
    if st.st_uid != uid:
        raise PermissionError(f"Propriétaire invalide pour {path} (uid {st.st_uid}, attendu {uid})")
    if expect_dir is True and not stat.S_ISDIR(st.st_mode):
        raise PermissionError(f"Répertoire attendu : {path}")
    if expect_dir is False and not stat.S_ISREG(st.st_mode):
        raise PermissionError(f"Fichier régulier attendu : {path}")
    return st


def _mkdir_chain_0700(target: Path) -> None:
    """Create missing ancestor directories with explicit 0o700 mode (ignores umask)."""
    missing: list[Path] = []
    cur = target
    while not cur.exists() and not cur.is_symlink() and cur != cur.parent:
        missing.append(cur)
        cur = cur.parent
    for d in reversed(missing):
        try:
            os.mkdir(d, 0o700)
        except FileExistsError:
            pass
        else:
            try:
                os.chmod(d, 0o700)
            except OSError:
                pass


def _ensure_secure_dir(path: Path) -> Path:
    """Ensure directory hierarchy exists without symlinks on vault leaves, enforcing 0o700."""
    if path == SLOTS_DIR:
        _ensure_secure_dir(ACCOUNTS_DIR)
    elif path.parent == SLOTS_DIR:
        _ensure_secure_dir(SLOTS_DIR)
    else:
        try:
            rel = path.relative_to(SLOTS_DIR)
            if len(rel.parts) > 1:
                cur = _ensure_secure_dir(SLOTS_DIR)
                for part in rel.parts[:-1]:
                    cur = cur / part
                    hook_fast._ensure_owned_dir(cur)
        except ValueError:
            pass
    parent = path.parent
    if parent != path:
        if not parent.exists() and not parent.is_symlink():
            _mkdir_chain_0700(parent)
        parent_st = _check_no_symlink_and_owner(parent, expect_dir=True)
        if parent_st is None:
            raise PermissionError(f"Répertoire parent inaccessible : {parent}")
    hook_fast._ensure_owned_dir(path)
    return path


def _ensure_live_parent_dir(path: Path) -> Path:
    """Validate LIVE_TOKEN_PATH parent (no symlink, owned by uid) without forcing chmod on foreign dirs."""
    parent = path.parent
    st = _check_no_symlink_and_owner(parent, expect_dir=True)
    if st is None:
        _mkdir_chain_0700(parent)
        _check_no_symlink_and_owner(parent, expect_dir=True)
    return parent


def _fsync_dir(path: Path) -> None:
    flags = os.O_RDONLY | os.O_DIRECTORY | getattr(os, "O_NOFOLLOW", 0)
    try:
        fd = os.open(str(path), flags)
    except OSError:
        return
    try:
        fst = os.fstat(fd)
        if stat.S_ISDIR(fst.st_mode) and fst.st_uid == os.getuid():
            os.fsync(fd)
    except OSError:
        pass
    finally:
        os.close(fd)


def _read_regular_bytes_secure(path: Path, *, max_bytes: int = _MAX_TOKEN_BYTES) -> bytes:
    """Read a regular non-symlink file owned by current uid without blocking on FIFOs."""
    st = _check_no_symlink_and_owner(path, expect_dir=False)
    if st is None:
        raise FileNotFoundError(str(path))
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
    try:
        fd = os.open(str(path), flags)
    except OSError as exc:
        if exc.errno == errno.ELOOP:
            raise PermissionError(f"Lien symbolique refusé : {path}") from exc
        raise
    try:
        fst = os.fstat(fd)
        if not stat.S_ISREG(fst.st_mode):
            raise PermissionError(f"Fichier régulier attendu : {path}")
        if fst.st_uid != os.getuid():
            raise PermissionError(f"Propriétaire invalide pour {path}")
        if fst.st_size > max_bytes:
            raise PermissionError(f"Fichier trop volumineux : {path}")
        chunks: list[bytes] = []
        total = 0
        while True:
            chunk = os.read(fd, 65536)
            if not chunk:
                break
            total += len(chunk)
            if total > max_bytes:
                raise PermissionError(f"Fichier trop volumineux : {path}")
            chunks.append(chunk)
        return b"".join(chunks)
    finally:
        os.close(fd)


def _atomic_write_bytes_0600(path: Path, data: bytes, *, secure_parent: bool = True) -> None:
    """Atomically write bytes with 0o600 permissions, file fsync, replace, and dir fsync."""
    if secure_parent:
        _ensure_secure_dir(path.parent)
    else:
        _ensure_live_parent_dir(path)
    _check_no_symlink_and_owner(path, expect_dir=False)
    fd, tmp_name = tempfile.mkstemp(prefix=f".{path.name}.", dir=str(path.parent))
    try:
        os.fchmod(fd, 0o600)
        with os.fdopen(fd, "wb") as fh:
            fh.write(data)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp_name, path)
        _fsync_dir(path.parent)
    except BaseException:
        try:
            os.unlink(tmp_name)
        except OSError:
            pass
        raise


def _atomic_write_json_0600(path: Path, data: dict[str, Any]) -> None:
    raw = json.dumps(data, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    _atomic_write_bytes_0600(path, raw, secure_parent=True)


def _slot_dir(slot_id: str) -> Path:
    sid = validate_slot_id(slot_id)
    return SLOTS_DIR / sid


def _validate_optional_relpath(rel: str) -> Path:
    p = Path(rel)
    if p.is_absolute() or not p.parts or any(part in ("..", ".", "") for part in p.parts):
        raise ValueError(f"Chemin optionnel invalide : {rel}")
    return p


def _save_optional_files(slot_dir: Path) -> None:
    if not SLOT_OPTIONAL_FILES:
        return
    live_root = LIVE_TOKEN_PATH.parent
    for rel in SLOT_OPTIONAL_FILES:
        rp = _validate_optional_relpath(rel)
        src = live_root / rp
        dst = slot_dir / "optional" / rp
        st = _check_no_symlink_and_owner(src, expect_dir=False)
        if st is None:
            if dst.exists() or dst.is_symlink():
                _check_no_symlink_and_owner(dst, expect_dir=False)
                dst.unlink(missing_ok=True)
            continue
        raw = _read_regular_bytes_secure(src)
        _ensure_secure_dir(dst.parent)
        _atomic_write_bytes_0600(dst, raw, secure_parent=True)


def _restore_optional_files(slot_dir: Path) -> None:
    if not SLOT_OPTIONAL_FILES:
        return
    live_root = LIVE_TOKEN_PATH.parent
    for rel in SLOT_OPTIONAL_FILES:
        rp = _validate_optional_relpath(rel)
        src = slot_dir / "optional" / rp
        dst = live_root / rp
        st = _check_no_symlink_and_owner(src, expect_dir=False)
        if st is None:
            continue
        raw = _read_regular_bytes_secure(src)
        _atomic_write_bytes_0600(dst, raw, secure_parent=False)


def _open_accounts_lock() -> int:
    _ensure_secure_dir(ACCOUNTS_DIR)
    _check_no_symlink_and_owner(LOCK_PATH, expect_dir=False)
    flags = os.O_CREAT | os.O_RDWR | getattr(os, "O_NOFOLLOW", 0)
    try:
        fd = os.open(str(LOCK_PATH), flags, 0o600)
    except OSError as exc:
        if exc.errno == errno.ELOOP:
            raise PermissionError(f"Lien symbolique refusé : {LOCK_PATH}") from exc
        raise
    try:
        fst = os.fstat(fd)
        if not stat.S_ISREG(fst.st_mode) or fst.st_uid != os.getuid():
            raise PermissionError(f"Fichier de verrou invalide : {LOCK_PATH}")
        os.fchmod(fd, 0o600)
        return fd
    except Exception:
        os.close(fd)
        raise


@contextlib.contextmanager
def _exclusive_accounts_lock(timeout_sec: float = ACCOUNTS_LOCK_TIMEOUT_SEC) -> Iterator[None]:
    fd = _open_accounts_lock()
    locked = False
    try:
        locked = hook_fast._acquire_flock(fd, timeout_sec)
        if not locked:
            raise TimeoutError("Verrou accounts.lock occupé (opération multi-comptes en cours).")
        yield
    finally:
        if locked:
            try:
                fcntl.flock(fd, fcntl.LOCK_UN)
            except OSError:
                pass
        os.close(fd)


@contextlib.contextmanager
def try_shared_accounts_lock() -> Iterator[bool]:
    """Acquire non-blocking shared lock on accounts.lock; yields False if a switch holds LOCK_EX."""
    try:
        if not ACCOUNTS_DIR.exists() and not ACCOUNTS_DIR.is_symlink():
            yield True
            return
        fd = _open_accounts_lock()
    except (OSError, PermissionError):
        yield False
        return
    locked = False
    try:
        try:
            fcntl.flock(fd, fcntl.LOCK_SH | fcntl.LOCK_NB)
            locked = True
        except BlockingIOError:
            yield False
            return
        yield True
    finally:
        if locked:
            try:
                fcntl.flock(fd, fcntl.LOCK_UN)
            except OSError:
                pass
        os.close(fd)


def _default_registry() -> dict[str, Any]:
    return {
        "version": 1,
        "salt_hex": secrets.token_hex(32),
        "active_slot_id": "",
        "account_epoch": 0,
        "slots": {},
    }


def _validate_registry_shape(data: Any) -> dict[str, Any]:
    if not isinstance(data, dict):
        raise RuntimeError("registry.json invalide (racine non-objet).")
    slots_raw = data.get("slots", {})
    if not isinstance(slots_raw, dict):
        raise RuntimeError("registry.json invalide (slots non-objet).")
    salt_hex = str(data.get("salt_hex") or "").strip().lower()
    if len(salt_hex) < 32 or not re.fullmatch(r"[0-9a-f]+", salt_hex):
        salt_hex = secrets.token_hex(32)
    epoch = _safe_int(data.get("account_epoch", 0))
    active = str(data.get("active_slot_id") or "").strip()
    if active:
        try:
            active = validate_slot_id(active)
        except ValueError:
            active = ""
    slots: dict[str, dict[str, Any]] = {}
    for sid, meta in slots_raw.items():
        if not isinstance(meta, dict):
            continue
        try:
            clean_sid = validate_slot_id(str(sid))
        except ValueError:
            continue
        slots[clean_sid] = dict(meta)
    if active and active not in slots:
        active = ""
    return {
        "version": 1,
        "salt_hex": salt_hex,
        "active_slot_id": active,
        "account_epoch": epoch,
        "slots": slots,
    }


def _load_registry_strict() -> dict[str, Any]:
    _check_no_symlink_and_owner(ACCOUNTS_DIR, expect_dir=True)
    st = _check_no_symlink_and_owner(REGISTRY_PATH, expect_dir=False)
    if st is None:
        return _default_registry()
    raw = _read_regular_bytes_secure(REGISTRY_PATH, max_bytes=1_048_576)
    try:
        data = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise RuntimeError(f"registry.json corrompu : {exc}") from exc
    return _validate_registry_shape(data)


def _load_registry_readonly_with_error() -> tuple[dict[str, Any], str]:
    try:
        return _load_registry_strict(), ""
    except (OSError, PermissionError, RuntimeError) as exc:
        return _default_registry(), str(exc)


def _load_registry_readonly() -> dict[str, Any]:
    reg, _err = _load_registry_readonly_with_error()
    return reg


def _save_registry(reg: dict[str, Any]) -> None:
    _ensure_secure_dir(ACCOUNTS_DIR)
    _atomic_write_json_0600(REGISTRY_PATH, reg)


def _next_epoch(reg: dict[str, Any]) -> int:
    """Return monotonic account epoch combining durable registry and runtime state."""
    rg_epoch = _safe_int(reg.get("account_epoch", 0))
    st_epoch = _safe_int(hook_fast.load_state().get("account_epoch", 0))
    return max(rg_epoch, st_epoch) + 1


def _list_pending_restore_files() -> list[str]:
    try:
        st = _check_no_symlink_and_owner(ACCOUNTS_DIR, expect_dir=True)
        if st is None:
            return []
        return sorted(
            p.name for p in ACCOUNTS_DIR.iterdir() if p.name.startswith(_PENDING_RESTORE_PREFIX)
        )
    except (OSError, PermissionError):
        return []


def _probe_live_email_raw() -> str:
    """Query `agy login --status` silently; raw email stays transient in memory."""
    try:
        proc = subprocess.run(
            ["agy", "login", "--status"],
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            timeout=5,
        )
    except (OSError, subprocess.SubprocessError):
        return ""
    if proc.returncode != 0:
        return ""
    combined = f"{proc.stdout or ''}\n{proc.stderr or ''}"
    match = _EMAIL_RE.search(combined)
    return match.group(1).strip() if match else ""


def _probe_live_identity(salt_hex: str) -> tuple[str, str]:
    raw_email = _probe_live_email_raw()
    if not raw_email:
        return "", ""
    return _mask_email(raw_email), _compute_email_hmac(raw_email, salt_hex)


def _read_proc_starttime(pid: int) -> str | None:
    """Read field 22 (`starttime`) from `PROC_ROOT/<pid>/stat`, handling spaces/parens in `comm`."""
    try:
        raw = (PROC_ROOT / str(pid) / "stat").read_text(encoding="utf-8", errors="replace")
    except OSError:
        return None
    rparen = raw.rfind(")")
    if rparen < 0:
        return None
    rest = raw[rparen + 1 :].split()
    if len(rest) < 20:
        return None
    starttime = rest[19].strip()
    return starttime if starttime.isdigit() else None


def _ancestor_pids(start_pid: int | None = None) -> set[int]:
    """Return `start_pid` (default `os.getpid()`) and its ancestors from `PPid:` (max 64, cycle-safe)."""
    cur = os.getpid() if start_pid is None else int(start_pid)
    ancestors: set[int] = set()
    if cur <= 0:
        return ancestors
    for _ in range(64):
        if cur <= 0 or cur in ancestors:
            break
        ancestors.add(cur)
        try:
            text = (PROC_ROOT / str(cur) / "status").read_text(encoding="utf-8", errors="replace")
        except OSError:
            break
        ppid = 0
        for line in text.splitlines():
            if line.startswith("PPid:"):
                try:
                    ppid = int(line.split(":", 1)[1].strip())
                except ValueError:
                    ppid = 0
                break
        if ppid <= 0 or ppid in ancestors:
            break
        cur = ppid
    return ancestors


def _is_agy_proc_entry(entry: Path) -> bool:
    """Return True if a `/proc/<pid>` entry belongs to the `agy` binary."""
    try:
        raw = (entry / "cmdline").read_bytes()
        if raw:
            parts = [p for p in raw.split(b"\x00") if p]
            if parts and Path(parts[0].decode("utf-8", errors="replace")).name == "agy":
                return True
    except (FileNotFoundError, ProcessLookupError, PermissionError, OSError):
        pass
    try:
        exe_target = os.readlink(entry / "exe")
        if exe_target.endswith(" (deleted)"):
            exe_target = exe_target[: -len(" (deleted)")]
        if Path(exe_target).name == "agy":
            return True
    except (FileNotFoundError, ProcessLookupError, PermissionError, OSError):
        pass
    return False


def find_all_agy_processes(exclude_pids: set[int] | None = None) -> list[int]:
    """Return sorted PIDs of running `agy` processes (checks argv[0] and /proc/<pid>/exe).

    Raises RuntimeError if `/proc` cannot be enumerated (fail-closed).
    """
    skip = {os.getpid()}
    if exclude_pids:
        skip.update(int(p) for p in exclude_pids)
    try:
        entries = list(PROC_ROOT.iterdir())
    except OSError as exc:
        raise RuntimeError(f"Impossible d'énumérer {PROC_ROOT} : {exc}") from exc
    pids: list[int] = []
    for entry in entries:
        if not entry.name.isdigit():
            continue
        pid = int(entry.name)
        if pid in skip:
            continue
        if _is_agy_proc_entry(entry):
            pids.append(pid)
    pids.sort()
    return pids


def _is_same_agy_instance(pid: int, starttime: str) -> bool:
    return _read_proc_starttime(pid) == starttime and _is_agy_proc_entry(PROC_ROOT / str(pid))


def _wait_for_agy_exit(candidates: list[tuple[int, str]], timeout_sec: float) -> list[tuple[int, str]]:
    deadline = time.monotonic() + max(0.0, timeout_sec)
    alive = [(pid, st0) for pid, st0 in candidates if _is_same_agy_instance(pid, st0)]
    while alive:
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            break
        time.sleep(min(0.1, remaining))
        alive = [(pid, st0) for pid, st0 in alive if _is_same_agy_instance(pid, st0)]
    return alive


def _send_agy_signal(
    candidates: list[tuple[int, str]],
    sig: signal.Signals,
    signaled: dict[int, str],
) -> tuple[list[tuple[int, str]], str]:
    sent: list[tuple[int, str]] = []
    for pid, st0 in candidates:
        if not _is_same_agy_instance(pid, st0):
            continue
        try:
            os.kill(pid, sig)
        except ProcessLookupError:
            continue
        except PermissionError as exc:
            return sent, f"Permission refusée pour fermer le processus agy PID {pid} ({exc})."
        except OSError as exc:
            return sent, f"Impossible d'envoyer {sig.name} au processus agy PID {pid} ({exc})."
        signaled[pid] = st0
        sent.append((pid, st0))
    return sent, ""


def force_stop_agy_sessions(
    exclude_pids: set[int] | None = None,
    *,
    grace_sec: float = 3.0,
    kill_wait_sec: float = 2.0,
) -> tuple[bool, str, list[int]]:
    """Gracefully stop (SIGTERM) then force-kill (SIGKILL) active `agy` sessions.

    Protects the current process, all its ancestors (`PPid:` chain), and `exclude_pids`,
    and guards every signal against PID reuse via `/proc/<pid>/stat` `starttime`.
    """
    protected = _ancestor_pids() | {int(p) for p in (exclude_pids or ())}

    def _blocked_msg(pids: list[int]) -> str:
        pid_txt = ", ".join(str(p) for p in pids)
        return (
            f"Impossible de fermer cette session agy car elle héberge la commande en cours : "
            f"PID {pid_txt}."
        )

    try:
        all_pids = find_all_agy_processes()
    except RuntimeError as exc:
        return False, f"Vérification des processus agy impossible ({exc}).", []
    blocked_ancestors = [pid for pid in all_pids if pid in protected]
    if blocked_ancestors:
        return False, _blocked_msg(blocked_ancestors), []

    srv_active, _srv_detail = is_agy_server_active()
    if srv_active:
        try:
            subprocess.run(
                ["agy", "server", "stop"],
                stdin=subprocess.DEVNULL,
                text=True,
                capture_output=True,
                timeout=8,
            )
        except (FileNotFoundError, subprocess.TimeoutExpired, OSError):
            pass
        try:
            all_pids = find_all_agy_processes()
        except RuntimeError as exc:
            return False, f"Vérification des processus agy impossible ({exc}).", []
        blocked_ancestors = [pid for pid in all_pids if pid in protected]
        if blocked_ancestors:
            return False, _blocked_msg(blocked_ancestors), []

    targets: list[tuple[int, str]] = []
    for pid in all_pids:
        st0 = _read_proc_starttime(pid)
        if st0 is not None:
            targets.append((pid, st0))

    signaled: dict[int, str] = {}

    def _killed_now() -> list[int]:
        return sorted(pid for pid, st0 in signaled.items() if not _is_same_agy_instance(pid, st0))

    sent_term, term_err = _send_agy_signal(targets, signal.SIGTERM, signaled)
    if term_err:
        return False, term_err, _killed_now()

    still_alive = _wait_for_agy_exit(sent_term, grace_sec)
    if still_alive:
        sent_kill, kill_err = _send_agy_signal(still_alive, signal.SIGKILL, signaled)
        if kill_err:
            return False, kill_err, _killed_now()
        _wait_for_agy_exit(sent_kill, kill_wait_sec)

    killed_pids = _killed_now()
    try:
        remaining = find_all_agy_processes()
    except RuntimeError as exc:
        return False, f"Vérification finale des processus agy impossible ({exc}).", killed_pids
    srv_after, srv_detail = is_agy_server_active()
    if remaining or srv_after:
        parts: list[str] = []
        if remaining:
            parts.append(f"PID {', '.join(str(p) for p in remaining)}")
        if srv_after:
            parts.append(f"serveur agy actif ({srv_detail})")
        return False, f"Impossible de fermer toutes les sessions agy : {'; '.join(parts)}.", killed_pids

    msg = f"{len(killed_pids)} session(s) agy fermée(s)." if killed_pids else "Aucune session agy active."
    return True, msg, killed_pids


def _ensure_no_agy_processes_now() -> tuple[bool, str]:
    try:
        blocking_pids = find_all_agy_processes()
    except RuntimeError as exc:
        return False, f"Vérification des processus agy impossible ({exc})."
    if blocking_pids:
        pid_txt = ", ".join(str(p) for p in blocking_pids)
        return False, f"Processus agy actif(s) (PID : {pid_txt}). Fermez-les avant de continuer."
    return True, ""


def is_agy_server_active() -> tuple[bool, str]:
    """Check `agy server status` fail-closed on ambiguous errors or timeouts."""
    try:
        proc = subprocess.run(
            ["agy", "server", "status"],
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            timeout=5,
        )
    except FileNotFoundError:
        return False, "agy introuvable"
    except (OSError, subprocess.SubprocessError) as exc:
        return True, f"statut serveur inconnu ({exc})"

    combined = f"{proc.stdout or ''}\n{proc.stderr or ''}".strip()
    low = combined.lower()
    first_line = combined.splitlines()[0][:120] if combined else ""
    if any(marker in low for marker in _SERVER_INACTIVE_MARKERS):
        return False, first_line or "inactive"
    if proc.returncode != 0:
        return True, f"statut serveur ambigu (code {proc.returncode}) : {first_line}"
    return True, first_line or "active"


def is_keyring_active() -> tuple[bool, str]:
    """Detect active Secret Service bus owner via `busctl --user --acquired list`.

    Returns `(False, "busctl absent")` only if `busctl` is missing; fails closed
    `(True, ...)` on timeout, D-Bus error, or non-zero exit code.
    """
    try:
        proc = subprocess.run(
            ["busctl", "--user", "--acquired", "list", "--no-pager", "--no-legend"],
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            timeout=3,
        )
    except FileNotFoundError:
        return False, "busctl absent"
    except (OSError, subprocess.SubprocessError) as exc:
        return True, f"statut trousseau inconnu ({exc})"
    if proc.returncode != 0:
        err = (proc.stderr or proc.stdout or "").strip().splitlines()
        detail = err[0][:80] if err else f"code {proc.returncode}"
        return True, f"statut trousseau inconnu ({detail})"

    for line in (proc.stdout or "").splitlines():
        cols = line.split()
        if len(cols) < 2:
            continue
        name = cols[0]
        if name not in _KEYRING_BUS_NAMES:
            continue
        pid_col = cols[1]
        conn_col = cols[4] if len(cols) >= 5 else ""
        if conn_col not in ("", "(activatable)") or pid_col != "-":
            return True, f"{name} actif (PID {pid_col})"
    return False, "inactif"


def _invalidate_runtime_caches() -> None:
    rdir = _runtime_dir()
    for fname in _RUNTIME_CACHE_FILES:
        try:
            (rdir / fname).unlink(missing_ok=True)
        except OSError:
            pass


def _save_quota_cache_for_slot(slot_id: str) -> None:
    if not slot_id:
        return
    try:
        sid = validate_slot_id(slot_id)
    except ValueError:
        return
    src = _runtime_dir() / "quota_cache.json"
    try:
        raw = _read_regular_bytes_secure(src, max_bytes=262_144)
        parsed = json.loads(raw.decode("utf-8"))
        if not isinstance(parsed, dict):
            return
    except (OSError, PermissionError, UnicodeDecodeError, json.JSONDecodeError):
        return
    _save_quota_for_slot(sid, parsed)


def _save_quota_for_slot(slot_id: str, quota_data: dict[str, Any]) -> None:
    sid = validate_slot_id(slot_id)
    _ensure_secure_dir(QUOTA_BY_ACCOUNT_DIR)
    _atomic_write_json_0600(QUOTA_BY_ACCOUNT_DIR / f"{sid}.json", quota_data)


def _read_quota_for_slot(slot_id: str) -> dict[str, Any]:
    try:
        sid = validate_slot_id(slot_id)
        path = QUOTA_BY_ACCOUNT_DIR / f"{sid}.json"
        raw = _read_regular_bytes_secure(path, max_bytes=262_144)
        data = json.loads(raw.decode("utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, PermissionError, ValueError, UnicodeDecodeError, json.JSONDecodeError):
        return {}


def save_quota_snapshot_for_active(
    quota_data: dict[str, Any],
    *,
    expected_epoch: int | None = None,
) -> bool:
    """Persist quota snapshot under `quota_by_account/<active_id>.json` (0o600).

    Refuses to write (returns False) if `expected_epoch` no longer matches the
    current account epoch or if no active account is configured.
    """
    if not isinstance(quota_data, dict):
        return False
    active_id, _label, cur_epoch, _sw, _meta = _resolve_active_state_and_reg()
    if expected_epoch is not None and cur_epoch != _safe_int(expected_epoch):
        return False
    if not active_id:
        return False
    try:
        _save_quota_for_slot(active_id, quota_data)
        return True
    except (OSError, PermissionError, ValueError):
        return False


def _sync_state_account(
    active_id: str,
    active_label: str,
    epoch: int,
    switched_at: float,
    *,
    strict: bool = True,
) -> None:
    def _mut(st: dict[str, Any]) -> None:
        st["active_account_id"] = active_id
        st["active_account_label"] = active_label
        st["account_epoch"] = int(epoch)
        st["account_switched_at"] = float(switched_at)

    hook_fast.update_state(_mut, strict=strict)


def _validate_bundle_paths(paths: dict[str, Path], *, check_parents: bool = True) -> None:
    checked_parents: set[Path] = set()
    for role in _AUTH_ROLE_ORDER:
        path = paths[role]
        if check_parents and path.parent not in checked_parents:
            if path.parent.exists() or path.parent.is_symlink():
                _check_no_symlink_and_owner(path.parent, expect_dir=True)
            checked_parents.add(path.parent)
        _check_no_symlink_and_owner(path, expect_dir=False)


def _read_live_auth_bundle() -> dict[str, bytes]:
    """Read all present live auth files securely (accepts empty 0-byte marker files)."""
    paths = _live_auth_paths()
    _validate_bundle_paths(paths, check_parents=True)
    bundle: dict[str, bytes] = {}
    for role in _AUTH_ROLE_ORDER:
        path = paths[role]
        st = _check_no_symlink_and_owner(path, expect_dir=False)
        if st is None:
            continue
        bundle[role] = _read_regular_bytes_secure(path)
    return bundle


def _read_slot_auth_bundle(slot_dir: Path) -> dict[str, bytes]:
    """Read opaque auth files from a slot directory (compatible with `token.opaque`-only slots)."""
    _check_no_symlink_and_owner(slot_dir, expect_dir=True)
    paths = {role: slot_dir / _SLOT_AUTH_FILENAMES[role] for role in _AUTH_ROLE_ORDER}
    _validate_bundle_paths(paths, check_parents=False)
    bundle: dict[str, bytes] = {}
    for role in _AUTH_ROLE_ORDER:
        path = paths[role]
        st = _check_no_symlink_and_owner(path, expect_dir=False)
        if st is None:
            continue
        bundle[role] = _read_regular_bytes_secure(path)
    return bundle


def _write_slot_auth_bundle(slot_dir: Path, bundle: dict[str, bytes]) -> None:
    """Atomically write roles in `bundle` (0o600) inside `slot_dir` and delete absent roles."""
    _ensure_secure_dir(slot_dir)
    paths = {role: slot_dir / _SLOT_AUTH_FILENAMES[role] for role in _AUTH_ROLE_ORDER}
    _validate_bundle_paths(paths, check_parents=False)
    try:
        for role in _AUTH_ROLE_ORDER:
            path = paths[role]
            if role in bundle:
                _atomic_write_bytes_0600(path, bundle[role], secure_parent=True)
            elif _check_no_symlink_and_owner(path, expect_dir=False) is not None:
                path.unlink(missing_ok=True)
    finally:
        _fsync_dir(slot_dir)


def _unlink_live_auth_paths(roles: list[str] | tuple[str, ...]) -> None:
    paths = _live_auth_paths()
    touched_parents: set[Path] = set()
    try:
        for role in roles:
            path = paths[role]
            if _check_no_symlink_and_owner(path, expect_dir=False) is not None:
                path.unlink(missing_ok=True)
                touched_parents.add(path.parent)
    finally:
        for parent in touched_parents:
            _fsync_dir(parent)


def _slot_token_exists_secure(slot_id: str) -> bool:
    try:
        _check_no_symlink_and_owner(ACCOUNTS_DIR, expect_dir=True)
        _check_no_symlink_and_owner(SLOTS_DIR, expect_dir=True)
        sdir = _slot_dir(slot_id)
        _check_no_symlink_and_owner(sdir, expect_dir=True)
        found = False
        for role in _AUTH_ROLE_ORDER:
            st = _check_no_symlink_and_owner(sdir / _SLOT_AUTH_FILENAMES[role], expect_dir=False)
            if st is not None and role in _AUTH_TOKEN_ROLES:
                found = True
        return found
    except (OSError, PermissionError, ValueError):
        return False


def _ensure_switch_guards() -> tuple[bool, str]:
    ok_proc, proc_msg = _ensure_no_agy_processes_now()
    if not ok_proc:
        return False, proc_msg
    srv_active, srv_detail = is_agy_server_active()
    if srv_active:
        return False, f"Serveur agy actif ({srv_detail}). Exécutez 'agy server stop' d'abord."
    kr_active, kr_detail = is_keyring_active()
    if kr_active:
        return False, f"Trousseau système actif ({kr_detail}) non pris en charge par le coffre opaque."
    return True, ""


def _resolve_active_state_and_reg(
    state: dict[str, Any] | None = None,
    reg: dict[str, Any] | None = None,
) -> tuple[str, str, int, float, dict[str, Any]]:
    st = hook_fast.load_state() if state is None else state
    rg = _load_registry_readonly() if reg is None else reg
    st_id = str(st.get("active_account_id") or "").strip()
    rg_id = str(rg.get("active_slot_id") or "").strip()
    active_id = st_id or rg_id
    slots = rg.get("slots") if isinstance(rg.get("slots"), dict) else {}
    meta = slots.get(active_id, {}) if active_id in slots else {}
    label = str(st.get("active_account_label") or meta.get("label") or active_id).strip() if active_id else ""
    st_epoch = _safe_int(st.get("account_epoch", 0))
    rg_epoch = _safe_int(rg.get("account_epoch", 0))
    try:
        switched_at = float(st.get("account_switched_at", 0.0) or 0.0)
    except (TypeError, ValueError):
        switched_at = 0.0
    return active_id, label, max(st_epoch, rg_epoch), switched_at, meta


def get_active_account_meta(privacy_mode: bool = False) -> dict[str, Any]:
    """Fast, subprocess-free metadata for the active account."""
    active_id, label, epoch, switched_at, meta = _resolve_active_state_and_reg()
    email_masked = "" if (privacy_mode or not active_id) else str(meta.get("email_masked") or "")
    return {
        "id": active_id,
        "label": label,
        "email_masked": email_masked,
        "epoch": epoch,
        "switched_at": switched_at,
    }


def get_account_status(privacy_mode: bool | None = None) -> dict[str, Any]:
    """Return full account diagnostics without exposing raw token bytes or emails."""
    state = hook_fast.load_state()
    pm = bool(state.get("privacy_mode", False)) if privacy_mode is None else bool(privacy_mode)
    reg, reg_error = _load_registry_readonly_with_error()
    active_id, active_label, epoch, switched_at, active_meta = _resolve_active_state_and_reg(state, reg)
    slots = reg.get("slots") if isinstance(reg.get("slots"), dict) else {}

    blocking_agy_error = ""
    try:
        blocking_pids = find_all_agy_processes()
        blocking_count = len(blocking_pids)
    except RuntimeError as exc:
        blocking_pids = []
        blocking_count = -1
        blocking_agy_error = str(exc)

    srv_active, srv_detail = is_agy_server_active()
    kr_active, kr_detail = is_keyring_active()

    live_present = False
    live_sha_prefix = ""
    live_error = ""
    live_auth_files: list[str] = []
    token_matches_active: bool | None = None
    try:
        live_bundle = _read_live_auth_bundle()
        live_auth_files = _bundle_auth_files(live_bundle)
        if _bundle_has_token(live_bundle):
            live_present = True
            live_sha = _bundle_sha256(live_bundle)
            live_sha_prefix = live_sha[:12]
            if active_id and active_meta:
                expected_sha = str(active_meta.get("token_sha256") or "")
                token_matches_active = bool(expected_sha and hmac.compare_digest(live_sha, expected_sha))
        elif active_id:
            token_matches_active = False
    except (OSError, PermissionError) as exc:
        live_error = str(exc)
        if active_id:
            token_matches_active = False

    return {
        "active_account_id": active_id,
        "active_account_label": active_label,
        "email_masked": "" if (pm or not active_id) else str(active_meta.get("email_masked") or ""),
        "account_epoch": epoch,
        "switched_at": switched_at,
        "slot_count": len(slots),
        "live_token_present": live_present,
        "live_auth_files": live_auth_files,
        "live_token_sha256_prefix": live_sha_prefix,
        "live_token_error": live_error,
        "token_matches_active": token_matches_active,
        "registry_error": reg_error,
        "pending_restore_files": _list_pending_restore_files(),
        "blocking_agy_pids": blocking_pids,
        "blocking_agy_count": blocking_count,
        "blocking_agy_error": blocking_agy_error,
        "server_active": srv_active,
        "server_detail": srv_detail,
        "keyring_active": kr_active,
        "keyring_detail": kr_detail,
    }


def list_accounts(privacy_mode: bool | None = None, include_server_status: bool = False) -> dict[str, Any]:
    """List vault slots and active runtime guards matching the UI contract."""
    state = hook_fast.load_state()
    pm = bool(state.get("privacy_mode", False)) if privacy_mode is None else bool(privacy_mode)
    reg, reg_error = _load_registry_readonly_with_error()
    active_id, _label, epoch, _switched_at, _meta = _resolve_active_state_and_reg(state, reg)
    slots = reg.get("slots") if isinstance(reg.get("slots"), dict) else {}

    blocking_agy_error = ""
    try:
        blocking_count = len(find_all_agy_processes())
    except RuntimeError as exc:
        blocking_count = -1
        blocking_agy_error = str(exc)

    kr_active, _kr_detail = is_keyring_active()
    srv_active: bool | None = None
    srv_detail = ""
    if include_server_status:
        srv_active, srv_detail = is_agy_server_active()

    items: list[dict[str, Any]] = []
    for sid in sorted(slots.keys()):
        meta = slots[sid]
        qdata = _read_quota_for_slot(sid)
        gem = qdata.get("gemini") if isinstance(qdata.get("gemini"), dict) else {}
        tp = qdata.get("third_party") if isinstance(qdata.get("third_party"), dict) else {}
        q_raw = qdata.get("updated_at")
        q_updated = (
            float(q_raw)
            if isinstance(q_raw, (int, float)) and not isinstance(q_raw, bool) and math.isfinite(float(q_raw))
            else 0.0
        )
        items.append({
            "id": sid,
            "label": str(meta.get("label") or sid),
            "email_masked": "" if pm else str(meta.get("email_masked") or ""),
            "is_active": sid == active_id,
            "has_token": _slot_token_exists_secure(sid),
            "last_used_at": float(meta.get("last_used_at", 0.0) or 0.0),
            "quota_updated_at": q_updated,
            "gemini_5h_pct": gem.get("five_hour_remaining_pct"),
            "tp_5h_pct": tp.get("five_hour_remaining_pct"),
        })

    return {
        "active_account_id": active_id,
        "account_epoch": epoch,
        "keyring_active": kr_active,
        "server_active": srv_active,
        "server_detail": srv_detail,
        "blocking_agy_count": blocking_count,
        "blocking_agy_error": blocking_agy_error,
        "registry_error": reg_error,
        "pending_restore_files": _list_pending_restore_files(),
        "slots": items,
    }


def _restore_live_bundle_best_effort(prev_bundle: dict[str, bytes]) -> bool:
    """Restore `prev_bundle` to live paths and remove any role absent from it."""
    ok = True
    paths = _live_auth_paths()
    touched_parents: set[Path] = set()
    for role in _AUTH_ROLE_ORDER:
        path = paths[role]
        try:
            if role in prev_bundle:
                _atomic_write_bytes_0600(path, prev_bundle[role], secure_parent=False)
            elif _check_no_symlink_and_owner(path, expect_dir=False) is not None:
                path.unlink(missing_ok=True)
                touched_parents.add(path.parent)
        except (OSError, PermissionError):
            ok = False
    for parent in touched_parents:
        _fsync_dir(parent)
    return ok


def _apply_live_auth_bundle(
    target_bundle: dict[str, bytes],
    *,
    live_before: dict[str, bytes] | None = None,
    check_before_swap: Callable[[], tuple[bool, str]] | None = None,
) -> tuple[bool, str]:
    """Atomically swap live auth paths to `target_bundle` with full BaseException rollback."""
    paths = _live_auth_paths()
    snapshot = live_before if live_before is not None else _read_live_auth_bundle()
    _validate_bundle_paths(paths, check_parents=True)
    if check_before_swap is not None:
        ok, msg = check_before_swap()
        if not ok:
            return False, msg
    touched_parents: set[Path] = set()
    try:
        for role in _AUTH_ROLE_ORDER:
            path = paths[role]
            if role in target_bundle:
                _atomic_write_bytes_0600(path, target_bundle[role], secure_parent=False)
            elif _check_no_symlink_and_owner(path, expect_dir=False) is not None:
                path.unlink(missing_ok=True)
                touched_parents.add(path.parent)
        for parent in touched_parents:
            _fsync_dir(parent)
        return True, ""
    except BaseException:
        for parent in touched_parents:
            _fsync_dir(parent)
        _restore_live_bundle_best_effort(snapshot)
        raise


def _stash_live_auth_bundle(bundle: dict[str, bytes]) -> Path:
    """Save the live auth bundle in a 0o700 `.pending_restore.*` directory inside ACCOUNTS_DIR."""
    _ensure_secure_dir(ACCOUNTS_DIR)
    backup_dir = Path(tempfile.mkdtemp(prefix=_PENDING_RESTORE_PREFIX, dir=str(ACCOUNTS_DIR)))
    try:
        os.chmod(backup_dir, 0o700)
        for role in _AUTH_ROLE_ORDER:
            if role in bundle:
                _atomic_write_bytes_0600(
                    backup_dir / _SLOT_AUTH_FILENAMES[role],
                    bundle[role],
                    secure_parent=True,
                )
        _fsync_dir(backup_dir)
        _fsync_dir(ACCOUNTS_DIR)
        return backup_dir
    except BaseException:
        try:
            _remove_dir_secure(backup_dir)
        except (OSError, PermissionError):
            pass
        raise


def _restore_live_from_backup(
    backup_dir: Path | None,
    fallback_bundle: dict[str, bytes] | None = None,
) -> None:
    if backup_dir is None:
        _restore_live_bundle_best_effort(fallback_bundle or {})
        return
    bundle: dict[str, bytes] | None = None
    try:
        bundle = _read_slot_auth_bundle(backup_dir)
    except (OSError, PermissionError):
        bundle = fallback_bundle
    if not bundle and fallback_bundle:
        bundle = fallback_bundle
    if bundle is None:
        return
    if _restore_live_bundle_best_effort(bundle):
        try:
            _remove_dir_secure(backup_dir)
        except (OSError, PermissionError):
            pass


def _remove_dir_secure(target_dir: Path) -> None:
    st = _check_no_symlink_and_owner(target_dir, expect_dir=True)
    if st is None:
        return
    for root, dirs, files in os.walk(target_dir, topdown=False, followlinks=False):
        rpath = Path(root)
        for fname in files:
            fpath = rpath / fname
            fst = os.lstat(fpath)
            if fst.st_uid != os.getuid():
                raise PermissionError(f"Propriétaire invalide : {fpath}")
            fpath.unlink()
        for dname in dirs:
            dpath = rpath / dname
            dst = os.lstat(dpath)
            if stat.S_ISLNK(dst.st_mode):
                if dst.st_uid != os.getuid():
                    raise PermissionError(f"Propriétaire invalide : {dpath}")
                dpath.unlink()
            else:
                if dst.st_uid != os.getuid():
                    raise PermissionError(f"Propriétaire invalide : {dpath}")
                dpath.rmdir()
    target_dir.rmdir()
    _fsync_dir(target_dir.parent)


def _remove_slot_dir_secure(slot_dir: Path) -> None:
    _remove_dir_secure(slot_dir)


def _refresh_after_switch() -> str:
    notes: list[str] = []
    try:
        from core.telemetry import refresh_account_quota

        q = refresh_account_quota(force=True)
        if not q.get("ok"):
            notes.append("quota non rafraîchi")
    except Exception:
        notes.append("quota non rafraîchi")
    try:
        from core.model_router import refresh_available_models

        refresh_available_models(force=True)
    except Exception:
        notes.append("modèles non rafraîchis")
    return f" ({', '.join(notes)})" if notes else " (caches rafraîchis)"


def _verify_live_matches_slot(
    live_sha: str,
    slot_meta: dict[str, Any],
    salt_hex: str,
) -> tuple[bool, bool, str, str]:
    """Return (matches, rotated, email_masked, email_hmac) for the live bundle vs slot metadata."""
    prev_sha = str(slot_meta.get("token_sha256") or "")
    if prev_sha and hmac.compare_digest(live_sha, prev_sha):
        return True, False, "", ""
    email_masked, live_hmac = _probe_live_identity(salt_hex)
    prev_hmac = str(slot_meta.get("email_hmac") or "")
    if prev_hmac and live_hmac and hmac.compare_digest(prev_hmac, live_hmac):
        return True, True, email_masked, live_hmac
    return False, False, email_masked, live_hmac


def save_current_account(
    slot_id: str,
    label: str = "",
    *,
    allow_identity_overwrite: bool = False,
) -> tuple[bool, str]:
    """Save the current opaque live auth bundle into `slots/<slot_id>/`."""
    try:
        sid = validate_slot_id(slot_id)
    except ValueError as exc:
        return False, str(exc)

    try:
        with _exclusive_accounts_lock():
            live_bundle = _read_live_auth_bundle()
            if not _bundle_has_token(live_bundle):
                return False, "Aucun token live trouvé (connectez-vous d'abord avec agy login)."
            live_sha = _bundle_sha256(live_bundle)
            reg = _load_registry_strict()
            reg_before = json.loads(json.dumps(reg))
            prev_active = str(reg.get("active_slot_id") or "")
            slots = reg["slots"]
            existing = slots.get(sid)
            email_masked, email_hmac = _probe_live_identity(reg["salt_hex"])

            if existing is not None:
                if not allow_identity_overwrite:
                    ex_hmac = str(existing.get("email_hmac") or "")
                    ex_sha = str(existing.get("token_sha256") or "")
                    if ex_hmac and email_hmac:
                        if not hmac.compare_digest(ex_hmac, email_hmac):
                            return (
                                False,
                                f"Refus d'écraser le slot '{sid}' : identité différente du compte live "
                                "(utilisez --force pour forcer).",
                            )
                    elif ex_sha and not hmac.compare_digest(ex_sha, live_sha):
                        return (
                            False,
                            f"Refus d'écraser le slot '{sid}' : token différent sans identité vérifiable "
                            "(utilisez --force pour forcer).",
                        )
            elif not allow_identity_overwrite:
                for other_id, other_meta in slots.items():
                    o_hmac = str(other_meta.get("email_hmac") or "")
                    o_sha = str(other_meta.get("token_sha256") or "")
                    if (email_hmac and o_hmac and hmac.compare_digest(email_hmac, o_hmac)) or (
                        o_sha and hmac.compare_digest(live_sha, o_sha)
                    ):
                        return (
                            False,
                            f"Ce compte correspond déjà au slot '{other_id}' "
                            "(utilisez --force pour forcer).",
                        )

            now = time.time()
            sdir = _slot_dir(sid)
            slot_existed = sdir.exists() or sdir.is_symlink()
            prev_bundle_before: dict[str, bytes] = {}
            if slot_existed:
                prev_bundle_before = _read_slot_auth_bundle(sdir)

            prev_label = str(existing.get("label") or "") if isinstance(existing, dict) else ""
            final_label = _clean_label(label, fallback=prev_label or sid)
            ex_sha_old = str(existing.get("token_sha256") or "") if isinstance(existing, dict) else ""
            ex_hmac_old = str(existing.get("email_hmac") or "") if isinstance(existing, dict) else ""
            identity_changed = bool(
                allow_identity_overwrite
                and isinstance(existing, dict)
                and (
                    (email_hmac and ex_hmac_old and not hmac.compare_digest(email_hmac, ex_hmac_old))
                    or (not email_hmac and ex_sha_old and not hmac.compare_digest(live_sha, ex_sha_old))
                )
            )
            if identity_changed:
                keep_masked = email_masked
                keep_hmac = email_hmac
            else:
                keep_masked = email_masked or (
                    str(existing.get("email_masked") or "") if isinstance(existing, dict) else ""
                )
                keep_hmac = email_hmac or ex_hmac_old
            created_at = float(existing.get("created_at", now) or now) if isinstance(existing, dict) else now

            new_epoch = (
                _next_epoch(reg)
                if prev_active != sid
                else max(_safe_int(reg.get("account_epoch", 0)), _safe_int(hook_fast.load_state().get("account_epoch", 0)))
            )
            slots[sid] = {
                "label": final_label,
                "email_masked": keep_masked,
                "email_hmac": keep_hmac,
                "token_sha256": live_sha,
                "auth_files": _bundle_auth_files(live_bundle),
                "created_at": created_at,
                "last_used_at": now,
            }
            reg["active_slot_id"] = sid
            reg["account_epoch"] = new_epoch

            wrote_bundle = False
            wrote_registry = False

            def _rollback_save() -> None:
                if wrote_bundle:
                    try:
                        if prev_bundle_before:
                            _write_slot_auth_bundle(sdir, prev_bundle_before)
                        elif not slot_existed:
                            _remove_slot_dir_secure(sdir)
                        else:
                            _write_slot_auth_bundle(sdir, {})
                    except (OSError, PermissionError):
                        pass
                if wrote_registry:
                    try:
                        _save_registry(reg_before)
                    except (OSError, PermissionError):
                        pass

            try:
                wrote_bundle = True
                _write_slot_auth_bundle(sdir, live_bundle)
                _save_optional_files(sdir)
                wrote_registry = True
                _save_registry(reg)
                _sync_state_account(sid, final_label, new_epoch, now)
            except BaseException as exc:
                _rollback_save()
                if isinstance(exc, Exception):
                    return False, f"Échec sauvegarde (rollback effectué) : {exc}"
                raise

            _save_quota_cache_for_slot(sid)
            return True, f"Compte '{final_label}' ({sid}) sauvegardé."
    except (PermissionError, TimeoutError, RuntimeError, OSError) as exc:
        return False, str(exc)


def _check_live_bundle_for_add(
    live_bundle: dict[str, bytes],
    reg: dict[str, Any],
    prev_id: str,
) -> tuple[bool, str, str, bool, str, str]:
    """Validate live bundle compatibility with active slot before mutating or stopping sessions."""
    if not _bundle_has_token(live_bundle):
        return True, "", "", False, "", ""
    if not prev_id or prev_id not in reg["slots"]:
        return (
            False,
            "Token live non enregistré. Sauvegardez-le d'abord avec 'agentic account save <slot>'.",
            "",
            False,
            "",
            "",
        )
    live_sha = _bundle_sha256(live_bundle)
    matched, rotated, r_masked, r_hmac = _verify_live_matches_slot(
        live_sha, reg["slots"][prev_id], reg["salt_hex"]
    )
    if not matched:
        return (
            False,
            f"Token live divergent du slot actif '{prev_id}' "
            f"(rotation OAuth non vérifiable ou compte différent). "
            f"Exécutez 'agentic account save {prev_id} --force' si c'est le même compte, "
            "ou sauvegardez-le dans un nouveau slot.",
            live_sha,
            False,
            "",
            "",
        )
    return True, "", live_sha, rotated, r_masked, r_hmac


def add_account(
    slot_id: str,
    label: str = "",
    no_browser: bool = False,
    force_close: bool = False,
) -> tuple[bool, str]:
    """Enroll a new Google account safely without ever invoking `agy logout`."""
    try:
        sid = validate_slot_id(slot_id)
    except ValueError as exc:
        return False, str(exc)

    try:
        with _exclusive_accounts_lock():
            reg = _load_registry_strict()
            if sid in reg["slots"]:
                return False, f"Le slot '{sid}' existe déjà."

            prev_id = str(reg.get("active_slot_id") or "")
            killed_pids: list[int] = []
            prechecked_bundle: dict[str, bytes] | None = None
            precheck_meta: tuple[str, bool, str, str] | None = None

            if force_close:
                kr_active, kr_detail = is_keyring_active()
                if kr_active:
                    return (
                        False,
                        f"Trousseau système actif ({kr_detail}) non pris en charge par le coffre opaque.",
                    )
                prechecked_bundle = _read_live_auth_bundle()
                ok_compat, compat_msg, live_sha, rotated, r_masked, r_hmac = _check_live_bundle_for_add(
                    prechecked_bundle, reg, prev_id
                )
                if not ok_compat:
                    return False, compat_msg
                precheck_meta = (live_sha, rotated, r_masked, r_hmac)

                ok_stop, stop_msg, killed_pids = force_stop_agy_sessions()
                if not ok_stop:
                    return False, stop_msg

            ok_guard, guard_msg = _ensure_switch_guards()
            if not ok_guard:
                return False, guard_msg

            live_bundle = _read_live_auth_bundle()
            live_has_token = _bundle_has_token(live_bundle)
            if prechecked_bundle is not None and live_bundle == prechecked_bundle and precheck_meta is not None:
                live_sha, rotated, r_masked, r_hmac = precheck_meta
            else:
                ok_compat, compat_msg, live_sha, rotated, r_masked, r_hmac = _check_live_bundle_for_add(
                    live_bundle, reg, prev_id
                )
                if not ok_compat:
                    return False, compat_msg

            backup_dir: Path | None = None
            prev_bundle_before: dict[str, bytes] | None = None
            wrote_prev_rotated = False
            reg_before = json.loads(json.dumps(reg))
            now = time.time()

            if live_has_token:
                prev_meta = reg["slots"][prev_id]
                if rotated:
                    prev_dir = _ensure_secure_dir(_slot_dir(prev_id))
                    prev_bundle_before = _read_slot_auth_bundle(prev_dir)
                    wrote_prev_rotated = True
                    try:
                        _write_slot_auth_bundle(prev_dir, live_bundle)
                        _save_optional_files(prev_dir)
                        prev_meta["token_sha256"] = live_sha
                        prev_meta["auth_files"] = _bundle_auth_files(live_bundle)
                        prev_meta["last_used_at"] = now
                        if r_masked:
                            prev_meta["email_masked"] = r_masked
                        if r_hmac:
                            prev_meta["email_hmac"] = r_hmac
                        _save_registry(reg)
                    except BaseException:
                        try:
                            _write_slot_auth_bundle(prev_dir, prev_bundle_before)
                        except (OSError, PermissionError):
                            pass
                        try:
                            _save_registry(reg_before)
                        except (OSError, PermissionError):
                            pass
                        raise

            slot_created = False
            wrote_registry = False
            committed = False
            live_touched = False

            def _rollback_add(*, restore_prev_rot: bool = False) -> None:
                if slot_created:
                    try:
                        _remove_slot_dir_secure(_slot_dir(sid))
                    except (OSError, PermissionError):
                        pass
                if wrote_registry:
                    try:
                        _save_registry(reg_before)
                    except (OSError, PermissionError):
                        pass
                if restore_prev_rot and wrote_prev_rotated and prev_id and prev_bundle_before is not None:
                    try:
                        _write_slot_auth_bundle(_slot_dir(prev_id), prev_bundle_before)
                    except (OSError, PermissionError):
                        pass
                if live_touched:
                    _restore_live_from_backup(backup_dir, live_bundle)
                elif backup_dir is not None:
                    try:
                        _remove_dir_secure(backup_dir)
                    except (OSError, PermissionError):
                        pass

            try:
                if live_bundle:
                    # Stage full live auth bundle strictly inside ACCOUNTS_DIR (0o700/0o600); never call `agy logout`.
                    backup_dir = _stash_live_auth_bundle(live_bundle)

                    ok_proc, proc_msg = _ensure_no_agy_processes_now()
                    if not ok_proc:
                        _rollback_add()
                        return False, proc_msg

                    live_touched = True
                    _unlink_live_auth_paths(_bundle_auth_files(live_bundle))
                else:
                    live_touched = True

                cmd = ["agy", "login"]
                if no_browser:
                    cmd.append("--no-browser")
                try:
                    proc = subprocess.run(cmd)
                except FileNotFoundError:
                    _rollback_add()
                    return False, "Binaire agy introuvable ; compte précédent restauré."
                except (OSError, subprocess.SubprocessError) as exc:
                    _rollback_add()
                    return False, f"Échec agy login ({exc}) ; compte précédent restauré."

                if proc.returncode != 0:
                    _rollback_add()
                    return False, f"agy login a échoué (code {proc.returncode}) ; compte précédent restauré."

                new_bundle = _read_live_auth_bundle()
                if not _bundle_has_token(new_bundle):
                    _rollback_add()
                    return False, "Aucun nouveau token détecté après connexion ; compte précédent restauré."
                new_sha = _bundle_sha256(new_bundle)
                new_masked, new_hmac = _probe_live_identity(reg["salt_hex"])
                for existing_id, meta in reg["slots"].items():
                    ex_hmac = str(meta.get("email_hmac") or "")
                    ex_sha = str(meta.get("token_sha256") or "")
                    if (new_hmac and ex_hmac and hmac.compare_digest(new_hmac, ex_hmac)) or (
                        ex_sha and hmac.compare_digest(new_sha, ex_sha)
                    ):
                        _rollback_add()
                        return (
                            False,
                            f"Ce compte ({new_masked or 'identique'}) correspond déjà au slot '{existing_id}' "
                            "— sélectionne l'autre compte Google dans le navigateur "
                            "(ou utilise --no-browser en navigation privée) ; compte précédent restauré.",
                        )

                if prev_id:
                    _save_quota_cache_for_slot(prev_id)

                final_label = _clean_label(label, fallback=sid)
                sdir = _ensure_secure_dir(_slot_dir(sid))
                slot_created = True
                _write_slot_auth_bundle(sdir, new_bundle)
                _save_optional_files(sdir)

                new_epoch = _next_epoch(reg)
                reg["slots"][sid] = {
                    "label": final_label,
                    "email_masked": new_masked,
                    "email_hmac": new_hmac,
                    "token_sha256": new_sha,
                    "auth_files": _bundle_auth_files(new_bundle),
                    "created_at": now,
                    "last_used_at": now,
                }
                reg["active_slot_id"] = sid
                reg["account_epoch"] = new_epoch
                wrote_registry = True
                _save_registry(reg)
                _sync_state_account(sid, final_label, new_epoch, now)
                committed = True

                cleanup_warn = ""
                if backup_dir is not None:
                    try:
                        _remove_dir_secure(backup_dir)
                    except (OSError, PermissionError):
                        cleanup_warn = (
                            " (avertissement : dossier temporaire .pending_restore.* non supprimé)"
                        )
                _invalidate_runtime_caches()
                closed_note = f" ({len(killed_pids)} session(s) agy fermée(s))." if killed_pids else "."
                return True, f"Nouveau compte '{final_label}' ({sid}) ajouté et activé{closed_note}{cleanup_warn}"
            except BaseException as exc:
                if not committed:
                    _rollback_add(restore_prev_rot=wrote_registry)
                elif backup_dir is not None:
                    try:
                        _remove_dir_secure(backup_dir)
                    except (OSError, PermissionError):
                        pass
                if isinstance(exc, Exception):
                    return False, f"Erreur lors de l'enregistrement (rollback effectué) : {exc}"
                raise
    except (PermissionError, TimeoutError, RuntimeError, OSError) as exc:
        return False, str(exc)


def switch_account(slot_id: str, *, refresh: bool = False) -> tuple[bool, str]:
    """Atomically swap live auth bundle to `slots/<slot_id>/`."""
    try:
        sid = validate_slot_id(slot_id)
    except ValueError as exc:
        return False, str(exc)

    already_active = False
    target_label = sid
    try:
        with _exclusive_accounts_lock():
            reg = _load_registry_strict()
            if sid not in reg["slots"]:
                return False, f"Slot inconnu : '{sid}'."
            target_dir = _slot_dir(sid)
            target_bundle = _read_slot_auth_bundle(target_dir)
            if not _bundle_has_token(target_bundle):
                return False, f"Aucun token opaque trouvé pour le slot '{sid}'."
            target_sha = _bundle_sha256(target_bundle)
            target_meta = reg["slots"][sid]
            target_label = str(target_meta.get("label") or sid)

            ok_guard, guard_msg = _ensure_switch_guards()
            if not ok_guard:
                return False, guard_msg

            prev_id = str(reg.get("active_slot_id") or "")
            live_bundle = _read_live_auth_bundle()
            live_has_token = _bundle_has_token(live_bundle)
            live_sha = _bundle_sha256(live_bundle) if live_has_token else ""

            if sid == prev_id and live_has_token and hmac.compare_digest(live_sha, target_sha):
                st = hook_fast.load_state()
                st_epoch = _safe_int(st.get("account_epoch", 0))
                rg_epoch = _safe_int(reg.get("account_epoch", 0))
                sync_epoch = max(st_epoch, rg_epoch)
                if (
                    str(st.get("active_account_id") or "") != sid
                    or str(st.get("active_account_label") or "") != target_label
                    or st_epoch != sync_epoch
                ):
                    _sync_state_account(sid, target_label, sync_epoch, time.time())
                already_active = True
            else:
                now = time.time()
                reg_before = json.loads(json.dumps(reg))
                prev_bundle_before: dict[str, bytes] | None = None
                wrote_prev_rotated = False

                if live_has_token:
                    if not prev_id or prev_id not in reg["slots"]:
                        return (
                            False,
                            "Token live non enregistré dans un slot. Exécutez d'abord 'agentic account save <slot>'.",
                        )
                    prev_meta = reg["slots"][prev_id]
                    matched, rotated, r_masked, r_hmac = _verify_live_matches_slot(
                        live_sha, prev_meta, reg["salt_hex"]
                    )
                    if not matched:
                        return (
                            False,
                            f"Token live divergent du slot actif '{prev_id}' "
                            f"(rotation OAuth non vérifiable ou compte différent). "
                            f"Exécutez 'agentic account save {prev_id} --force' si c'est le même compte, "
                            "ou sauvegardez-le dans un nouveau slot.",
                        )
                    if rotated:
                        prev_dir = _ensure_secure_dir(_slot_dir(prev_id))
                        prev_bundle_before = _read_slot_auth_bundle(prev_dir)
                        prev_meta["token_sha256"] = live_sha
                        prev_meta["auth_files"] = _bundle_auth_files(live_bundle)
                        prev_meta["last_used_at"] = now
                        if r_masked:
                            prev_meta["email_masked"] = r_masked
                        if r_hmac:
                            prev_meta["email_hmac"] = r_hmac
                else:
                    rotated = False

                if prev_id:
                    _save_quota_cache_for_slot(prev_id)

                new_epoch = _next_epoch(reg)
                reg["active_slot_id"] = sid
                reg["account_epoch"] = new_epoch
                reg["slots"][sid]["last_used_at"] = now
                apply_bundle = live_bundle if (rotated and sid == prev_id) else target_bundle

                replaced_live = False
                wrote_registry = False

                def _rollback_switch() -> None:
                    if replaced_live:
                        _restore_live_bundle_best_effort(live_bundle)
                    if wrote_prev_rotated and prev_id and prev_bundle_before is not None:
                        try:
                            _write_slot_auth_bundle(_slot_dir(prev_id), prev_bundle_before)
                        except (OSError, PermissionError):
                            pass
                    if wrote_registry:
                        try:
                            _save_registry(reg_before)
                        except (OSError, PermissionError):
                            pass

                try:
                    ok_proc, proc_msg = _ensure_no_agy_processes_now()
                    if not ok_proc:
                        return False, proc_msg
                    if rotated and prev_id:
                        prev_dir = _ensure_secure_dir(_slot_dir(prev_id))
                        wrote_prev_rotated = True
                        _write_slot_auth_bundle(prev_dir, live_bundle)
                        _save_optional_files(prev_dir)
                    if apply_bundle is not live_bundle:
                        ok_swap, swap_msg = _apply_live_auth_bundle(
                            apply_bundle,
                            live_before=live_bundle,
                            check_before_swap=_ensure_no_agy_processes_now,
                        )
                        if not ok_swap:
                            _rollback_switch()
                            return False, swap_msg
                        replaced_live = True
                        _restore_optional_files(target_dir)
                    wrote_registry = True
                    _save_registry(reg)
                    _sync_state_account(sid, target_label, new_epoch, now)
                except BaseException as exc:
                    _rollback_switch()
                    if isinstance(exc, Exception):
                        return False, f"Échec du basculement (rollback effectué) : {exc}"
                    raise

                _invalidate_runtime_caches()
    except (PermissionError, TimeoutError, RuntimeError, OSError) as exc:
        return False, str(exc)

    note = _refresh_after_switch() if refresh else ""
    if already_active:
        return True, f"Compte '{target_label}' ({sid}) déjà actif{note}."
    return True, f"Compte actif : {target_label} ({sid}){note}."


def remove_account(slot_id: str) -> tuple[bool, str]:
    """Delete an inactive slot from the vault without calling `agy logout`."""
    try:
        sid = validate_slot_id(slot_id)
    except ValueError as exc:
        return False, str(exc)

    try:
        with _exclusive_accounts_lock():
            reg = _load_registry_strict()
            if sid not in reg["slots"]:
                return False, f"Slot inconnu : '{sid}'."
            if sid == reg.get("active_slot_id"):
                return (
                    False,
                    f"Impossible de supprimer le slot actif '{sid}'. Basculez d'abord vers un autre compte.",
                )
            _remove_slot_dir_secure(_slot_dir(sid))
            del reg["slots"][sid]
            _save_registry(reg)
            try:
                qpath = QUOTA_BY_ACCOUNT_DIR / f"{sid}.json"
                if _check_no_symlink_and_owner(qpath, expect_dir=False) is not None:
                    qpath.unlink(missing_ok=True)
            except (OSError, PermissionError):
                pass
            return True, f"Slot '{sid}' supprimé du coffre."
    except (PermissionError, TimeoutError, RuntimeError, OSError) as exc:
        return False, str(exc)


def logout_current_account() -> tuple[bool, str]:
    """Explicit Option C logout: runs `agy logout`, clears active pointer, and bumps epoch."""
    try:
        with _exclusive_accounts_lock():
            ok_proc, proc_msg = _ensure_no_agy_processes_now()
            if not ok_proc:
                return False, proc_msg
            srv_active, srv_detail = is_agy_server_active()
            if srv_active:
                return False, f"Serveur agy actif ({srv_detail}). Exécutez 'agy server stop' d'abord."
            ok_proc2, proc_msg2 = _ensure_no_agy_processes_now()
            if not ok_proc2:
                return False, proc_msg2
            try:
                proc = subprocess.run(
                    ["agy", "logout"],
                    stdin=subprocess.DEVNULL,
                    capture_output=True,
                    text=True,
                    timeout=15,
                )
            except FileNotFoundError:
                return False, "Binaire agy introuvable."
            except (OSError, subprocess.SubprocessError) as exc:
                return False, f"Échec agy logout : {exc}"
            if proc.returncode != 0:
                return False, f"Échec agy logout (code {proc.returncode})."

            cleanup_warn = ""
            try:
                residual = _read_live_auth_bundle()
                if residual:
                    _unlink_live_auth_paths(_bundle_auth_files(residual))
            except (OSError, PermissionError) as exc:
                cleanup_warn = f" (avertissement : fichiers d'auth résiduels non nettoyés : {exc})"

            reg = _load_registry_strict()
            new_epoch = _next_epoch(reg)
            now = time.time()
            reg["active_slot_id"] = ""
            reg["account_epoch"] = new_epoch
            _save_registry(reg)
            _sync_state_account("", "", new_epoch, now)
            _invalidate_runtime_caches()
            return True, f"Déconnexion effectuée (session révoquée côté agy).{cleanup_warn}"
    except (PermissionError, TimeoutError, RuntimeError, OSError) as exc:
        return False, str(exc)
