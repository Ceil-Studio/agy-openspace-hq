#!/usr/bin/env python3
"""Ultra-fast Waybar custom-module JSON emitter for AGY OpenSpace HQ."""

from __future__ import annotations

import argparse
import json
import os
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import core.telemetry as _telemetry  # noqa: E402
from core.telemetry import HEAVY_SIZE_MB, RUNTIME_DIR, collect_snapshot, format_tokens  # noqa: E402

WAYBAR_CACHE_PATH = RUNTIME_DIR / "waybar_cache.json"
DEFAULT_MAX_AGE = 15.0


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


def _read_fresh_cache(max_age: float = DEFAULT_MAX_AGE) -> dict | None:
    try:
        data = json.loads(WAYBAR_CACHE_PATH.read_text(encoding="utf-8"))
        if isinstance(data, dict) and (time.time() - float(data.get("ts", 0))) < max_age:
            payload = data.get("json")
            if isinstance(payload, dict) and "text" in payload:
                return payload
    except (OSError, json.JSONDecodeError, ValueError):
        pass
    return None


def _fallback_payload(s: dict) -> dict:
    active = int(s.get("active_conversation_count", 0))
    total = int(s.get("conversation_count", 0))
    heavy = int(s.get("heavy_count", 0))
    demo = bool(s.get("demo_mode", False))
    private = bool(s.get("privacy_mode", False))
    wp_on = _wallpaper_active()
    ctx = s.get("context") or {}

    if active > 0:
        text, cls = f"󰚩 {active}", "active"
    elif demo:
        text, cls = "󰚩 ✦", "demo"
    elif heavy > 0:
        text, cls = "󰚩", "heavy"
    else:
        text, cls = "󰚩", "idle"

    mode_lbl = "Simulation" if demo else ("Privé" if private else "En direct")
    tooltip_lines = [
        f"AGY OpenSpace HQ  ({mode_lbl})",
        f"Conversations : {active} active(s) / {total} total ({s.get('total_size_mb', 0)} MB)",
        f"Contexte : {format_tokens(int(ctx.get('total_prompt_tokens', 0) or 0))} tok. • Cache {float(ctx.get('cache_hit_pct') or 0.0):.0f}% • {ctx.get('health_label', 'Optimal')}",
        f"Bureaux actifs : {s.get('active_agent_count', 0)} / {len(s.get('agents', {}))}",
    ]
    quota = (s.get("usage") or {}).get("quota") or {}
    if quota.get("ok"):
        gem = quota.get("gemini") or {}
        g5 = gem.get("five_hour_remaining_pct")
        gw = gem.get("weekly_remaining_pct")
        g5_ok = isinstance(g5, (int, float)) and not isinstance(g5, bool)
        gw_ok = isinstance(gw, (int, float)) and not isinstance(gw, bool)
        if g5_ok or gw_ok:
            g5_txt = f"{float(g5):.0f}%" if g5_ok else "n/a"
            gw_txt = f"{float(gw):.0f}%" if gw_ok else "n/a"
            tooltip_lines.append(f"Quotas Gemini : 5h {g5_txt}  •  7j {gw_txt}")
    tooltip_lines.append(f"Fond OpenSpace : {'Actif' if wp_on else 'Masqué'}")
    if heavy > 0:
        tooltip_lines.append(f"⚠ {heavy} conversation(s) lourde(s) ≥ {int(HEAVY_SIZE_MB)} MB à compacter")
    tooltip_lines += [
        "",
        "• Clic gauche : Ouvrir le Centre de contrôle",
        "• Clic droit : Afficher / Masquer l'OpenSpace",
        "• Clic milieu : Nouvelle session CEO",
    ]
    return {"text": text, "tooltip": "\n".join(tooltip_lines), "class": cls}


def _build_payload(max_age: float = DEFAULT_MAX_AGE) -> dict:
    cached = _read_fresh_cache(max_age=max_age)
    if cached is not None:
        return cached
    try:
        snap = collect_snapshot()
        writer = getattr(_telemetry, "write_waybar_cache", None)
        if callable(writer):
            res = writer(snap)
            if isinstance(res, dict) and isinstance(res.get("json"), dict) and "text" in res["json"]:
                return res["json"]
            if isinstance(res, dict) and "text" in res:
                return res
        return _fallback_payload(snap)
    except Exception as exc:
        return {"text": "󰚩", "tooltip": f"AGY HQ erreur : {exc}", "class": "error"}


def _file_sig() -> tuple[int, bool]:
    try:
        mtime_ns = WAYBAR_CACHE_PATH.stat().st_mtime_ns
    except OSError:
        mtime_ns = 0
    return (mtime_ns, _wallpaper_active())


def _emit(payload: dict) -> None:
    print(json.dumps(payload, ensure_ascii=False), flush=True)


def main() -> int:
    parser = argparse.ArgumentParser(description="Waybar JSON status emitter for AGY OpenSpace HQ")
    parser.add_argument(
        "--watch",
        action="store_true",
        help="Rester actif et émettre un JSON dès que le cache change de mtime",
    )
    args = parser.parse_args()

    if not args.watch:
        _emit(_build_payload())
        return 0

    try:
        last_sig = _file_sig()
        last_payload = _build_payload()
        _emit(last_payload)
        last_emit = time.monotonic()
        while True:
            time.sleep(0.5)
            sig = _file_sig()
            now = time.monotonic()
            if sig != last_sig:
                last_sig = sig
                last_payload = _build_payload()
                _emit(last_payload)
                last_emit = now
            elif (now - last_emit) >= DEFAULT_MAX_AGE:
                payload = _build_payload()
                last_emit = now
                last_sig = _file_sig()
                if payload != last_payload:
                    last_payload = payload
                    _emit(payload)
    except (KeyboardInterrupt, BrokenPipeError):
        return 0


if __name__ == "__main__":
    raise SystemExit(main())
