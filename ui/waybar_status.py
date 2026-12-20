#!/usr/bin/env python3
"""Ultra-fast Waybar custom-module JSON emitter for AGY OpenSpace HQ."""

from __future__ import annotations

import json
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from core.telemetry import RUNTIME_DIR, collect_snapshot, format_tokens  # noqa: E402

WAYBAR_CACHE_PATH = RUNTIME_DIR / "waybar_cache.json"


def _read_fresh_cache(max_age: float = 6.0) -> dict | None:
    try:
        if not (RUNTIME_DIR / "wallpaper.pid").is_file():
            return None
        data = json.loads(WAYBAR_CACHE_PATH.read_text(encoding="utf-8"))
        if isinstance(data, dict) and (time.time() - float(data.get("ts", 0))) < max_age:
            payload = data.get("json")
            if isinstance(payload, dict) and "text" in payload:
                return payload
    except (OSError, json.JSONDecodeError, ValueError):
        pass
    return None


def main() -> int:
    cached = _read_fresh_cache()
    if cached is not None:
        print(json.dumps(cached, ensure_ascii=False))
        return 0

    try:
        s = collect_snapshot()
    except Exception as exc:
        print(json.dumps({"text": "󰚩", "tooltip": f"AGY HQ erreur : {exc}", "class": "error"}))
        return 0

    active = int(s["active_conversation_count"])
    total = int(s["conversation_count"])
    heavy = int(s["heavy_count"])
    demo = bool(s["demo_mode"])
    wp_on = (RUNTIME_DIR / "wallpaper.pid").is_file()
    ctx = s["context"]

    if active > 0:
        text, cls = f"󰚩 {active}", "active"
    elif demo:
        text, cls = "󰚩 ✦", "demo"
    elif heavy > 0:
        text, cls = "󰚩", "heavy"
    else:
        text, cls = "󰚩", "idle"

    tooltip_lines = [
        f"AGY OpenSpace HQ  ({'Simulation' if demo else 'En direct'})",
        f"Conversations : {active} active(s) / {total} total ({s['total_size_mb']} MB)",
        f"Contexte : {format_tokens(ctx['total_prompt_tokens'])} tok. • Cache {ctx['cache_hit_pct']:.0f}% • {ctx['health_label']}",
        f"Bureaux actifs : {s['active_agent_count']} / {len(s.get('agents', {}))}",
        *((
            f"Quotas Gemini : 5h {((s.get('usage') or {}).get('quota') or {}).get('gemini', {}).get('five_hour_remaining_pct', 0):.0f}%  •  "
            f"7j {((s.get('usage') or {}).get('quota') or {}).get('gemini', {}).get('weekly_remaining_pct', 0):.0f}%",
        ) if ((s.get("usage") or {}).get("quota") or {}).get("ok") else ()),
        f"Fond OpenSpace : {'Actif' if wp_on else 'Masqué'}",
    ]
    if heavy > 0:
        tooltip_lines.append(f"⚠ {heavy} conversation(s) lourde(s) ≥ 10 MB à compacter")
    tooltip_lines += [
        "",
        "• Clic gauche : Ouvrir le Centre de contrôle",
        "• Clic droit : Afficher / Masquer l'OpenSpace",
        "• Clic milieu : Nouvelle session CEO",
    ]
    print(json.dumps({"text": text, "tooltip": "\n".join(tooltip_lines), "class": cls}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
