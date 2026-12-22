"""Pure routing helper for Third-Party (Claude, extensible GPT) -> Gemini fallback."""

from __future__ import annotations

import datetime as dt
import json
import math
import os
import re
import stat
import subprocess
import tempfile
import threading
import time
from pathlib import Path
from typing import Any

from core import hook_fast as _hook_fast
from core.hook_fast import PROJECT_ROOT, RUNTIME_DIR, ensure_runtime_dir

MODELS_CACHE_PATH = RUNTIME_DIR / "models_cache.json"
QUOTA_CACHE_PATH = RUNTIME_DIR / "quota_cache.json"
SETTINGS_PATH = (
    Path(os.environ.get("ANTIGRAVITY_APP_DATA_DIR", Path.home() / ".gemini" / "antigravity-cli"))
    / "settings.json"
)
ROSTER_PATH = PROJECT_ROOT / "config" / "roster.json"

MODELS_CACHE_TTL = 3600.0
DEFAULT_THIRD_PARTY_MIN_PCT = 1.0
QUOTA_STALE_MAX_AGE = 900.0
TP_COOLDOWN_SECONDS = 300.0

_EFFORT_SUFFIX_RE = re.compile(r"-(none|low|medium|high|xhigh|max)$")
_VALID_MODEL_ID_RE = re.compile(r"^(?=.{3,64}$)[a-z][a-z0-9]*(?:-[a-z0-9.]+)+$")
_ANSI_RE = re.compile(r"\x1b\[[0-9;]*[A-Za-z]")
HARD_QUOTA_RE = re.compile(
    r"(?:NON_RETRYABLE_QUOTA_EXCEEDED"
    r"|You have exhausted your quota on this model"
    r"|third-party quota reached"
    r"|Quota limit reached"
    r"|Model quota reached"
    r"|Out of AI credits"
    r"|AI credits balance is too low"
    r"|prepaid balance is insufficient"
    r"|exhausted your capacity)",
    re.IGNORECASE,
)

_ROUTING_REASON_LABELS: dict[str, str] = {
    "ok": "3P dispo",
    "quota_5h_exhausted": "quota 5h épuisé",
    "quota_7d_exhausted": "quota 7j épuisé",
    "quota_exhausted": "quotas épuisés",
    "quota_cooldown": "cooldown 3P",
    "quota_unknown": "quota inconnu",
    "quota_stale_reset_passed": "cache obsolète",
    "quota_stale_exhausted": "cache épuisé",
    "forced_gemini": "forcé Gemini",
    "tier_gemini": "économie 3P",
    "invalid_model_id": "ID invalide",
    "no_third_party_model": "aucun modèle 3P",
}


def is_valid_model_id(model_id: str | None) -> bool:
    """Return True if model_id is a syntactically valid CLI model identifier."""
    if not isinstance(model_id, str):
        return False
    mid = model_id.strip().lower()
    return bool(mid and _VALID_MODEL_ID_RE.fullmatch(mid))


def format_routing_reason(reason: str | None) -> str:
    """Format a routing reason code into a concise French label."""
    key = str(reason or "").strip()
    if not key:
        return ""
    return _ROUTING_REASON_LABELS.get(key, key.replace("_", " "))

_EFFORT_RANK = {"none": 0, "low": 1, "medium": 2, "high": 3, "xhigh": 4, "max": 5}
_EFFORT_SHORT = {"none": "N", "low": "L", "medium": "M", "high": "H", "xhigh": "XH", "max": "MAX"}
_CLI_EFFORTS = frozenset({"low", "medium", "high", "xhigh"})
_TIER_PREFS: dict[str, tuple[tuple[str, ...], str]] = {
    "pro": (("claude-opus", "gpt", "claude-sonnet"), "high"),
    "inherit": (("claude-sonnet", "gpt", "claude-opus"), "medium"),
    "flash": (("claude-sonnet", "gpt", "claude-opus"), "medium"),
    "flash_lite": (("claude-sonnet", "gpt", "claude-opus"), "low"),
}


def _build_entry(model_id: str, label: str = "") -> dict[str, str]:
    mid = model_id.strip().lower()
    m = _EFFORT_SUFFIX_RE.search(mid)
    effort = m.group(1) if m else ""
    base = mid[: m.start()] if m else mid
    if base.startswith("claude-"):
        cm = re.match(r"^(claude-[a-z]+)", base)
        family = cm.group(1) if cm else "claude"
    elif base.startswith("gpt-"):
        family = "gpt"
    else:
        family = base
    return {
        "id": mid,
        "label": (label or mid).strip(),
        "provider": model_provider(mid),
        "family": family,
        "effort": effort,
    }


def model_provider(model_id: str | None) -> str:
    """Return 'third_party' (claude-/gpt-), 'gemini' (gemini-), or 'unknown'."""
    mid = (model_id or "").strip().lower()
    if mid.startswith(("claude-", "gpt-")):
        return "third_party"
    if mid.startswith("gemini-"):
        return "gemini"
    return "unknown"


def model_has_effort_suffix(model_id: str | None) -> bool:
    """Return True when model_id already encodes its reasoning effort suffix."""
    return bool(_EFFORT_SUFFIX_RE.search((model_id or "").strip().lower()))


_FALLBACK_MODELS: tuple[dict[str, str], ...] = tuple(
    _build_entry(mid, lbl)
    for mid, lbl in (
        ("claude-opus-5-5-low", "Claude Opus 5.5 (Low)"),
        ("claude-opus-5-5-medium", "Claude Opus 5.5 (Medium)"),
        ("claude-opus-5-5-high", "Claude Opus 5.5 (High)"),
        ("claude-sonnet-5-5-low", "Claude Sonnet 5.5 (Low)"),
        ("claude-sonnet-5-5-medium", "Claude Sonnet 5.5 (Medium)"),
        ("claude-sonnet-5-5-high", "Claude Sonnet 5.5 (High)"),
    )
)

_COOLDOWN_LOCK = threading.Lock()
_TP_COOLDOWN_UNTIL = 0.0
_TP_COOLDOWN_EPOCH = -1
_ROSTER_TIER_CACHE: tuple[tuple[Path, int, int], dict[str, str]] | None = None


def _default_accounts_registry_path() -> Path:
    raw = os.environ.get("XDG_STATE_HOME", "").strip()
    base = Path(raw) if raw and os.path.isabs(raw) else Path.home() / ".local" / "state"
    return base / "agentic" / "accounts" / "registry.json"


ACCOUNTS_REGISTRY_PATH = _default_accounts_registry_path()


def _read_registry_epoch_only() -> int:
    """Read only integer `account_epoch` from durable registry.json (fail-open 0, no secrets)."""
    path = ACCOUNTS_REGISTRY_PATH
    try:
        st = os.lstat(path)
        if stat.S_ISLNK(st.st_mode) or not stat.S_ISREG(st.st_mode) or st.st_uid != os.getuid():
            return 0
        flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
        fd = os.open(str(path), flags)
        try:
            fst = os.fstat(fd)
            if not stat.S_ISREG(fst.st_mode) or fst.st_uid != os.getuid() or fst.st_size > 262_144:
                return 0
            with os.fdopen(fd, "r", encoding="utf-8") as fh:
                fd = -1
                data = json.load(fh)
        finally:
            if fd >= 0:
                os.close(fd)
        if isinstance(data, dict):
            raw = data.get("account_epoch", 0)
            if not isinstance(raw, bool):
                return max(0, int(raw or 0))
    except (OSError, ValueError, TypeError, json.JSONDecodeError):
        pass
    return 0


def _current_account_epoch() -> int:
    try:
        raw = _hook_fast.load_state().get("account_epoch", 0)
        st_epoch = 0 if isinstance(raw, bool) else max(0, int(raw or 0))
    except (TypeError, ValueError, OSError):
        st_epoch = 0
    if st_epoch > 0:
        return st_epoch
    return _read_registry_epoch_only()


def _atomic_write_json_0600(path: Path, data: dict[str, Any]) -> None:
    ensure_runtime_dir(path.parent)
    fd, tmp_name = tempfile.mkstemp(prefix=f".{path.name}.", dir=str(path.parent))
    try:
        os.fchmod(fd, 0o600)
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


def _finite_number(val: Any) -> float | None:
    if val is None or isinstance(val, bool) or not isinstance(val, (int, float)):
        return None
    f = float(val)
    return f if math.isfinite(f) else None


def _parse_iso_ts(value: str | None) -> float:
    if not value:
        return 0.0
    txt = str(value).strip().replace("Z", "+00:00")
    txt = re.sub(r"(\.\d{6})\d+", r"\1", txt)
    try:
        parsed = dt.datetime.fromisoformat(txt)
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=dt.timezone.utc)
        return parsed.timestamp()
    except ValueError:
        return 0.0


def _read_quota_cache_light() -> dict[str, Any]:
    try:
        data = json.loads(QUOTA_CACHE_PATH.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, json.JSONDecodeError):
        return {}


def _load_roster_tiers() -> dict[str, str]:
    global _ROSTER_TIER_CACHE
    try:
        st = ROSTER_PATH.stat()
        key = (ROSTER_PATH, st.st_mtime_ns, st.st_size)
        if _ROSTER_TIER_CACHE is not None and _ROSTER_TIER_CACHE[0] == key:
            return _ROSTER_TIER_CACHE[1]
        data = json.loads(ROSTER_PATH.read_text(encoding="utf-8"))
        tiers = {
            str(a["id"]): str(a.get("model") or "inherit")
            for a in (data.get("agents") or [])
            if isinstance(a, dict) and a.get("id")
        }
        _ROSTER_TIER_CACHE = (key, tiers)
        return tiers
    except (OSError, json.JSONDecodeError, AttributeError):
        return {}


def parse_agy_models_output(raw: str) -> list[dict[str, str]]:
    """Parse `agy models` stdout lines (`<id>\\t<label>` or multi-space) into metadata dicts."""
    out: list[dict[str, str]] = []
    seen: set[str] = set()
    for raw_line in (raw or "").splitlines():
        seg = raw_line.rsplit("\r", 1)[-1]
        line = _ANSI_RE.sub("", seg).strip()
        if not line or "Fetching available models" in line:
            continue
        parts = line.split("\t", 1) if "\t" in line else re.split(r"\s{2,}", line, maxsplit=1)
        mid = parts[0].strip().lower()
        if not is_valid_model_id(mid) or mid in seen:
            continue
        seen.add(mid)
        label = parts[1].strip() if len(parts) > 1 and parts[1].strip() else mid
        out.append(_build_entry(mid, label))
    return out


def _read_models_cache_raw() -> list[dict[str, str]]:
    try:
        payload = json.loads(MODELS_CACHE_PATH.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return []
    raw_models = payload.get("models") if isinstance(payload, dict) else None
    if not isinstance(raw_models, list):
        return []
    out: list[dict[str, str]] = []
    seen: set[str] = set()
    for item in raw_models:
        if not isinstance(item, dict):
            continue
        mid = str(item.get("id") or "").strip().lower()
        if not is_valid_model_id(mid) or mid in seen:
            continue
        seen.add(mid)
        out.append(_build_entry(mid, str(item.get("label") or mid)))
    return out


def get_cached_models() -> list[dict[str, str]]:
    """Return cached models synchronously (no subprocess), or the 6 real Claude 5.5 fallbacks."""
    cached = _read_models_cache_raw()
    return cached if cached else [dict(m) for m in _FALLBACK_MODELS]


def refresh_available_models(force: bool = False) -> list[dict[str, str]]:
    """Refresh models cache via `agy models` (timeout=10s, atomic 0o600 write, fail-open)."""
    if not force and MODELS_CACHE_PATH.is_file():
        try:
            age = time.time() - MODELS_CACHE_PATH.stat().st_mtime
            if 0.0 <= age < MODELS_CACHE_TTL:
                cached = _read_models_cache_raw()
                if cached:
                    return cached
        except OSError:
            pass
    try:
        proc = subprocess.run(
            ["agy", "models"],
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            timeout=10,
        )
    except (OSError, subprocess.SubprocessError):
        return get_cached_models()
    if proc.returncode != 0:
        return get_cached_models()
    parsed = parse_agy_models_output(proc.stdout)
    if not parsed:
        return get_cached_models()
    try:
        _atomic_write_json_0600(MODELS_CACHE_PATH, {"updated_at": time.time(), "models": parsed})
    except OSError:
        pass
    return parsed


def read_settings_default_model() -> str:
    """Read-only lookup of `model` from ~/.gemini/antigravity-cli/settings.json."""
    try:
        data = json.loads(SETTINGS_PATH.read_text(encoding="utf-8"))
        if isinstance(data, dict) and isinstance(data.get("model"), str):
            return data["model"].strip()
    except (OSError, json.JSONDecodeError):
        pass
    return ""


def map_label_to_model_id(label: str | None, models: list[dict[str, str]] | None = None) -> str:
    """Map a settings label like 'Gemini Helium (XHigh)' to its exact CLI model ID in catalog."""
    raw = (label or "").strip()
    if not raw:
        return ""
    catalog = models if models is not None else get_cached_models()
    raw_low = raw.lower()
    raw_norm = " ".join(raw_low.split())
    catalog_ids = {str(m.get("id") or "").lower() for m in catalog if m.get("id")}
    if is_valid_model_id(raw_low) and raw_low in catalog_ids:
        return raw_low
    for item in catalog:
        lbl = " ".join(str(item.get("label") or "").lower().split())
        mid = str(item.get("id") or "").lower()
        if lbl and lbl == raw_norm and is_valid_model_id(mid):
            return mid
    return ""


def invalidate_models_cache() -> None:
    """Delete models_cache.json so the next refresh queries the active account."""
    try:
        MODELS_CACHE_PATH.unlink(missing_ok=True)
    except OSError:
        pass


def mark_third_party_cooldown(seconds: float = TP_COOLDOWN_SECONDS, now: float | None = None) -> None:
    """Suppress automatic third-party attempts in-memory for `seconds`."""
    global _TP_COOLDOWN_UNTIL, _TP_COOLDOWN_EPOCH
    dur = _finite_number(seconds)
    if dur is None or dur <= 0.0:
        return
    ref = time.time() if now is None else _finite_number(now)
    if ref is None:
        return
    until = ref + dur
    if not math.isfinite(until):
        return
    with _COOLDOWN_LOCK:
        epoch = _current_account_epoch()
        if epoch != _TP_COOLDOWN_EPOCH:
            _TP_COOLDOWN_UNTIL = 0.0
            _TP_COOLDOWN_EPOCH = epoch
        _TP_COOLDOWN_UNTIL = max(_TP_COOLDOWN_UNTIL, until)


def clear_third_party_cooldown() -> None:
    """Clear the in-memory third-party cooldown."""
    global _TP_COOLDOWN_UNTIL, _TP_COOLDOWN_EPOCH
    with _COOLDOWN_LOCK:
        _TP_COOLDOWN_UNTIL = 0.0
        _TP_COOLDOWN_EPOCH = _current_account_epoch()


def is_third_party_in_cooldown(now: float | None = None) -> bool:
    """Return True if the in-memory third-party cooldown is active for the current account epoch."""
    global _TP_COOLDOWN_UNTIL, _TP_COOLDOWN_EPOCH
    ref_v = time.time() if now is None else _finite_number(now)
    ref = time.time() if ref_v is None else ref_v
    with _COOLDOWN_LOCK:
        epoch = _current_account_epoch()
        if _TP_COOLDOWN_EPOCH != -1 and epoch != _TP_COOLDOWN_EPOCH:
            _TP_COOLDOWN_UNTIL = 0.0
            _TP_COOLDOWN_EPOCH = epoch
            return False
        return ref < _TP_COOLDOWN_UNTIL


def is_quota_exhausted_error(text: str | None) -> bool:
    """Return True only for verified hard quota/credit exhaustion errors (never bare 429)."""
    return bool(text and HARD_QUOTA_RE.search(str(text)))


def get_third_party_status(
    quota: dict[str, Any] | None = None,
    *,
    min_pct: float = DEFAULT_THIRD_PARTY_MIN_PCT,
    now: float | None = None,
) -> dict[str, Any]:
    """Evaluate third-party quota usability without spawning any subprocess."""
    ref_v = time.time() if now is None else _finite_number(now)
    ref_now = time.time() if ref_v is None else ref_v
    min_v = _finite_number(min_pct)
    min_pct_v = max(0.0, min(100.0, DEFAULT_THIRD_PARTY_MIN_PCT if min_v is None else min_v))
    qdata = _read_quota_cache_light() if quota is None else (quota if isinstance(quota, dict) else {})
    tp = qdata.get("third_party") if isinstance(qdata.get("third_party"), dict) else {}
    five_h = _finite_number(tp.get("five_hour_remaining_pct"))
    weekly = _finite_number(tp.get("weekly_remaining_pct"))
    updated_at = _finite_number(qdata.get("updated_at")) or 0.0
    stale = updated_at <= 0.0 or (ref_now - updated_at) > QUOTA_STALE_MAX_AGE or (ref_now - updated_at) < -60.0

    def _result(available: bool, reason: str, is_stale: bool, needs_refresh: bool) -> dict[str, Any]:
        return {
            "available": available,
            "provider": "third_party" if available else "gemini",
            "reason": reason,
            "five_hour_remaining_pct": five_h,
            "weekly_remaining_pct": weekly,
            "min_pct": min_pct_v,
            "stale": is_stale,
            "needs_refresh": needs_refresh,
        }

    if is_third_party_in_cooldown(now=ref_now):
        return _result(False, "quota_cooldown", stale, True)
    if not qdata.get("ok") or five_h is None or weekly is None:
        return _result(False, "quota_unknown", True, True)

    ok_5h = five_h > min_pct_v
    ok_7d = weekly > min_pct_v
    if stale:
        if ok_5h and ok_7d:
            return _result(True, "ok", True, True)
        reset_5h = _parse_iso_ts(tp.get("five_hour_reset_time"))
        reset_7d = _parse_iso_ts(tp.get("weekly_reset_time"))
        reset_passed = (not ok_5h and 0.0 < reset_5h <= ref_now) or (not ok_7d and 0.0 < reset_7d <= ref_now)
        return _result(False, "quota_stale_reset_passed" if reset_passed else "quota_stale_exhausted", True, True)

    if ok_5h and ok_7d:
        return _result(True, "ok", False, False)
    if not ok_5h and not ok_7d:
        return _result(False, "quota_exhausted", False, False)
    return _result(False, "quota_5h_exhausted" if not ok_5h else "quota_7d_exhausted", False, False)


def _select_third_party_model(catalog: list[dict[str, str]], tier: str, effort: str | None) -> str | None:
    tp_models = [m for m in catalog if model_provider(m.get("id")) == "third_party"]
    if not tp_models:
        return None
    prefs, default_eff = _TIER_PREFS.get(tier, _TIER_PREFS["inherit"])
    req_eff = (effort or "").strip().lower()
    if not req_eff or req_eff == "auto":
        target_eff = default_eff
    elif req_eff == "none":
        target_eff = "low"
    elif tier in ("pro", "inherit") and req_eff in ("high", "xhigh", "max"):
        target_eff = "high"
    else:
        target_eff = req_eff if req_eff in _EFFORT_RANK else default_eff
    target_rank = _EFFORT_RANK.get(target_eff, 2)

    for fam in prefs:
        cands = [m for m in tp_models if m.get("family") == fam or str(m.get("id") or "").startswith(f"{fam}-")]
        if not cands:
            continue
        exact = [m for m in cands if m.get("effort") == target_eff]
        if exact:
            return exact[0]["id"]
        ranked = [(int(_EFFORT_RANK[m["effort"]]), m["id"]) for m in cands if m.get("effort") in _EFFORT_RANK]
        if ranked:
            le = [item for item in ranked if item[0] <= target_rank]
            return max(le, key=lambda x: x[0])[1] if le else min(ranked, key=lambda x: x[0])[1]
        return cands[0]["id"]
    return tp_models[0]["id"]


_GEMINI_FALLBACK_PREFS: tuple[str, ...] = (
    "gemini-helium",
    "gemini-4-neon",
    "gemini-4-carbon",
    "gemini-4-hydrogen",
)

_GEMINI_TIER_PREFS: dict[str, tuple[str, ...]] = {
    "pro": ("gemini-helium", "gemini-4-neon", "gemini-4-carbon", "gemini-4-hydrogen"),
    "inherit": ("gemini-helium", "gemini-4-neon", "gemini-4-carbon", "gemini-4-hydrogen"),
    "flash": ("gemini-4-carbon", "gemini-4-hydrogen", "gemini-helium", "gemini-4-neon"),
    "flash_lite": ("gemini-4-hydrogen", "gemini-helium", "gemini-4-carbon", "gemini-4-neon"),
}


def _select_gemini_model(catalog: list[dict[str, str]], tier: str, effort: str | None) -> str | None:
    gem_models = [m for m in catalog if model_provider(m.get("id")) == "gemini"]
    if not gem_models:
        return None
    regular = [m for m in gem_models if "orchestrator" not in str(m.get("id") or "")]
    pool = regular if regular else gem_models
    _prefs, default_eff = _TIER_PREFS.get(tier, _TIER_PREFS["inherit"])
    tier_prefixes = _GEMINI_TIER_PREFS.get(tier, _GEMINI_FALLBACK_PREFS)
    req_eff = (effort or "").strip().lower()
    if not req_eff or req_eff == "auto":
        target_eff = default_eff
    elif req_eff == "none":
        target_eff = "low"
    else:
        target_eff = req_eff if req_eff in _EFFORT_RANK else default_eff
    target_rank = _EFFORT_RANK.get(target_eff, 2)

    for prefix in tier_prefixes:
        cands = [m for m in pool if str(m.get("id") or "").startswith(f"{prefix}-") or m.get("id") == prefix]
        if not cands:
            continue
        exact = [m for m in cands if m.get("effort") == target_eff]
        if exact:
            return exact[0]["id"]
        ranked = [(int(_EFFORT_RANK[m["effort"]]), m["id"]) for m in cands if m.get("effort") in _EFFORT_RANK]
        if ranked:
            le = [item for item in ranked if item[0] <= target_rank]
            return max(le, key=lambda x: x[0])[1] if le else min(ranked, key=lambda x: x[0])[1]
        return cands[0]["id"]
    return pool[0]["id"]


def short_model_label(model_id: str) -> str:
    """Return a compact display label suitable for badges and dropdowns."""
    mid = (model_id or "").strip().lower()
    if not mid or mid == "inconnu":
        return "Inconnu"
    if mid == "auto":
        return "Auto (3P)"
    if mid == "gemini":
        return "Gemini"
    m = _EFFORT_SUFFIX_RE.search(mid)
    eff = _EFFORT_SHORT.get(m.group(1), "") if m else ""
    base = mid[: m.start()] if m else mid
    suffix = f" {eff}" if eff else ""
    if base.startswith("claude-opus"):
        return f"3P · Opus{suffix}"
    if base.startswith("claude-sonnet"):
        return f"3P · Sonnet{suffix}"
    if base.startswith("claude-haiku"):
        return f"3P · Haiku{suffix}"
    if base.startswith("claude-"):
        return f"3P · Claude{suffix}"
    if base.startswith("gpt-"):
        return f"3P · {base.replace('gpt-', 'GPT-', 1)}{suffix}"
    if base == "gemini-pro-orchestrator-neon":
        return "Gemini · Orch Neon"
    if base == "gemini-pro-orchestrator":
        return "Gemini · Orch Carbon"
    if base.startswith("gemini-"):
        name = re.sub(r"^gemini-(?:4-)?", "", base).replace("-", " ").title()
        return f"Gemini · {name}{suffix}"
    return model_id


def resolve_effective_model(
    *,
    requested_model: str | None = "auto",
    agent_id: str | None = None,
    agent_tier: str | None = None,
    effort: str | None = None,
    quota: dict[str, Any] | None = None,
    models: list[dict[str, str]] | None = None,
    force_provider: str | None = None,
    min_pct: float = DEFAULT_THIRD_PARTY_MIN_PCT,
    settings_model_label: str | None = None,
    prev_model_provider: str | None = None,
    roster_models: dict[str, str] | None = None,
) -> dict[str, Any]:
    """Resolve the effective CLI model, effort, provider, label, and fallback reason."""
    req = (requested_model or "").strip().lower()
    raw_eff = (effort or "").strip().lower()
    cli_eff = raw_eff if raw_eff in _CLI_EFFORTS else None
    tp_status = get_third_party_status(quota, min_pct=min_pct)
    catalog = models if models is not None else get_cached_models()

    tier_map = roster_models if roster_models is not None else _load_roster_tiers()
    raw_tier = (agent_tier or (tier_map.get(agent_id or "") if agent_id else "") or "inherit").strip().lower()
    tier = raw_tier if raw_tier in _TIER_PREFS else "inherit"

    def _pack(
        mode: str,
        model: str | None,
        out_effort: str | None,
        provider: str,
        label: str,
        reason: str,
    ) -> dict[str, Any]:
        return {
            "mode": mode,
            "requested_model": req or "auto",
            "model": model,
            "effort": None if (model and model_has_effort_suffix(model)) else out_effort,
            "provider": provider,
            "agent_tier": tier,
            "label": label,
            "fallback_reason": reason,
            "needs_refresh": bool(tp_status["needs_refresh"]),
            "third_party_status": tp_status,
        }

    def _settings_src_and_mapped() -> tuple[str, str]:
        src = settings_model_label if settings_model_label is not None else read_settings_default_model()
        return src, map_label_to_model_id(src, catalog)

    def _is_settings_third_party(src: str, mapped: str) -> bool:
        if mapped and model_provider(mapped) == "third_party":
            return True
        return src.strip().lower().startswith(("claude", "gpt"))

    def _resolve_explicit_gemini() -> str | None:
        _src, mapped = _settings_src_and_mapped()
        if mapped and model_provider(mapped) == "gemini":
            return mapped
        return _select_gemini_model(catalog, tier, raw_eff or None)

    if req == "gemini":
        gem_id = _resolve_explicit_gemini()
        return _pack("manual", gem_id, cli_eff, "gemini", short_model_label(gem_id) if gem_id else "Gemini", "forced_gemini")

    extra_reason = ""
    if req not in ("", "auto"):
        if is_valid_model_id(req) and model_provider(req) in ("third_party", "gemini"):
            return _pack("manual", req, cli_eff, model_provider(req), short_model_label(req), "")
        extra_reason = "invalid_model_id"

    tier_allows_tp = tier == "pro"
    want_tp = force_provider != "gemini" and (
        force_provider == "third_party" or (bool(tp_status["available"]) and tier_allows_tp)
    )
    if want_tp:
        picked = _select_third_party_model(catalog, tier, raw_eff or None)
        if picked:
            return _pack("auto", picked, cli_eff, "third_party", short_model_label(picked), extra_reason)

    if force_provider == "gemini" or prev_model_provider == "third_party":
        out_model = _resolve_explicit_gemini()
    else:
        out_model = _select_gemini_model(catalog, tier, raw_eff or None)
    if force_provider == "gemini":
        reason = "forced_gemini"
    elif not tier_allows_tp and tp_status["available"]:
        reason = "tier_gemini"
    elif tp_status["reason"] != "ok":
        reason = tp_status["reason"]
    else:
        reason = extra_reason or "no_third_party_model"
    label = (
        short_model_label(out_model) if out_model else "Gemini"
    ) if reason in ("forced_gemini", "tier_gemini") else "Gemini (repli)"
    return _pack("auto", out_model, cli_eff, "gemini", label, reason)


def format_routing_line(
    routing: dict[str, Any] | None,
    *,
    quota: dict[str, Any] | None = None,
    models: list[dict[str, str]] | None = None,
) -> str:
    """Format the shared 'Routage auto : ...' status line for Waybar and telemetry."""
    rdict = routing if isinstance(routing, dict) else {}
    rec_label = str(rdict.get("recommended_label") or "").strip()
    rec_reason = str(rdict.get("reason") or rdict.get("fallback_reason") or "").strip()
    if not rec_label:
        if isinstance(quota, dict) and quota.get("ok"):
            tp_status = get_third_party_status(quota)
            rec = resolve_effective_model(requested_model="auto", agent_tier="pro", quota=quota, models=models)
            rec_label = str(rec.get("label") or "").strip()
            rec_reason = str(tp_status.get("reason") or rec.get("fallback_reason") or "").strip()
        else:
            return ""
    if not rec_label:
        return ""
    reason_txt = format_routing_reason(rec_reason)
    suffix = f" ({reason_txt})" if reason_txt else ""
    return f"Routage auto : {rec_label}{suffix}"


def pick_dominant_model(by_model: dict[str, dict[str, int]] | None, fallback: str = "") -> str:
    """Pick the dominant model by (input_tokens + output_tokens, calls), skipping 'inconnu' if possible."""
    if not isinstance(by_model, dict) or not by_model:
        return fallback or ""
    scored: list[tuple[bool, float, float, str]] = []
    for name, rec in by_model.items():
        if not isinstance(rec, dict):
            continue
        clean = str(name or "").strip()
        if not clean:
            continue
        inp = max(0.0, _finite_number(rec.get("input_tokens")) or 0.0)
        out = max(0.0, _finite_number(rec.get("output_tokens")) or 0.0)
        calls = max(0.0, _finite_number(rec.get("calls")) or 0.0)
        raw_tok = inp + out
        tok = raw_tok if math.isfinite(raw_tok) else max(inp, out)
        scored.append((clean.lower() != "inconnu", tok, calls, clean))
    if not scored:
        return fallback or ""
    known = [s for s in scored if s[0]]
    pool = known if known else scored
    return max(pool, key=lambda x: (x[1], x[2], x[3]))[3]


def list_model_choices(models: list[dict[str, str]] | None = None) -> list[tuple[str, str, str]]:
    """Return ordered (id, short_label, tooltip) options for UI selectors and CLI."""
    catalog = models if models is not None else get_cached_models()
    choices: list[tuple[str, str, str]] = [
        ("auto", "Auto (3P)", "Priorité Claude/GPT avec repli automatique vers Gemini"),
    ]
    for m in catalog:
        if model_provider(m.get("id")) == "third_party":
            choices.append((m["id"], short_model_label(m["id"]), m.get("label") or m["id"]))
    choices.append(("gemini", "Gemini", "Forcer Gemini (modèle par défaut agy)"))
    for m in catalog:
        if model_provider(m.get("id")) == "gemini":
            choices.append((m["id"], short_model_label(m["id"]), m.get("label") or m["id"]))
    return choices
