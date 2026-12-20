#!/usr/bin/env python3
"""Fast, fail-open Antigravity lifecycle hook for AGY OpenSpace HQ telemetry.

Strict protojson contract:
- Reads JSON payload from stdin.
- Writes `{}` (or valid empty object) to stdout and exits 0.
- Never blocks or breaks any agent turn.
"""

from __future__ import annotations

import json
import os
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from core.telemetry import (  # noqa: E402
    append_event,
    infer_agent_from_tool,
    parse_transcript_metrics,
    update_state,
)


def _trim_packets(packets: list[dict]) -> list[dict]:
    now = time.time()
    return [p for p in packets if isinstance(p, dict) and now - float(p.get("ts", 0)) < 12.0][-14:]


def handle_payload(payload: dict) -> dict:
    event_name = str(payload.get("hookEventName") or "")
    conv_id = str(payload.get("conversationId") or "")
    transcript_path = str(payload.get("transcriptPath") or "")
    model_name = str(payload.get("modelName") or "")
    last_input = str(payload.get("lastUserInput") or "").strip().replace("\n", " ")[:90]
    now = time.time()

    if event_name == "SessionStart":
        def _mut(st: dict) -> None:
            st.setdefault("sessions", {})[conv_id] = {
                "active": True,
                "agent_id": "ceo",
                "model": model_name,
                "preview": last_input,
                "updated_at": now,
            }
            st.setdefault("agents", {})["ceo"] = {
                "status": "working",
                "task": "Nouvelle session",
                "updated_at": now,
                "count": int(st.get("agents", {}).get("ceo", {}).get("count", 0)) + 1,
            }
            st["last_event"] = {"kind": "session", "from": "ceo", "to": "prompt-refiner", "label": "Session démarrée", "ts": now}
        update_state(_mut)
        append_event({"kind": "session", "from": "ceo", "to": "prompt-refiner", "label": f"Démarrée ({model_name or 'agy'})", "conv_id": conv_id})
        return

    if event_name == "PreInvocation":
        inv_num = int(payload.get("invocationNum") or 0)
        target = "prompt-refiner" if inv_num == 0 else "ceo"
        label = last_input[:38] if (inv_num == 0 and last_input) else "Réflexion en cours"
        inject_steps: list[dict] = []
        if inv_num == 0 and conv_id:
            metrics = parse_transcript_metrics(conv_id, transcript_path or None)
            inp_tok = int(metrics.get("input_tokens", 0))
            prompt_tok = inp_tok + int(metrics.get("cache_read_tokens", 0))
            cache_pct = float(metrics.get("cache_hit_pct", 0.0))
            bucket = ""
            if prompt_tok >= 220_000:
                bucket = "220k"
            elif prompt_tok >= 150_000 and cache_pct < 75.0:
                bucket = "150k-lowcache"
            elif inp_tok >= 35_000:
                bucket = "uncached-35k"
            if bucket:
                should_alert = {"yes": False}
                def _mark_alert(st: dict) -> None:
                    buckets = st.setdefault("context_alert_buckets", {})
                    if buckets.get(conv_id) != bucket:
                        buckets[conv_id] = bucket
                        should_alert["yes"] = True
                update_state(_mark_alert)
                if should_alert["yes"]:
                    k = round(prompt_tok / 1000)
                    ki = round(inp_tok / 1000)
                    inject_steps.append({
                        "systemMessage": {
                            "systemMessage": (
                                f"[Iris] ~{k}k tok. (cache {cache_pct:.0f}%, hors cache {ki}k). "
                                "Reste bref, évite de relire de gros fichiers entiers, "
                                "et suggère /compact (handoff popup) pour repartir léger."
                            )
                        }
                    })
                    append_event({"kind": "context", "from": "context-optimizer", "to": "ceo", "label": f"Alerte {bucket} (~{k}k)", "conv_id": conv_id})
        def _mut(st: dict) -> None:
            sess = st.setdefault("sessions", {}).setdefault(conv_id, {})
            sess.update({"active": True, "model": model_name or sess.get("model", ""), "updated_at": now})
            if last_input:
                sess["preview"] = last_input
            st.setdefault("agents", {})["ceo"] = {
                "status": "thinking",
                "task": label,
                "updated_at": now,
                "count": int(st.get("agents", {}).get("ceo", {}).get("count", 0)),
            }
            if inv_num == 0 and last_input:
                st.setdefault("agents", {})["prompt-refiner"] = {
                    "status": "working",
                    "task": f"Cadrage : {label[:26]}",
                    "updated_at": now,
                    "count": int(st.get("agents", {}).get("prompt-refiner", {}).get("count", 0)) + 1,
                }
                pkts = _trim_packets(st.get("active_packets", []))
                pkts.append({"from": "ceo", "to": "prompt-refiner", "kind": "dispatch", "label": "Brief", "ts": now})
                st["active_packets"] = pkts
            st["last_event"] = {"kind": "dispatch", "from": "ceo", "to": target, "label": label, "ts": now}
        update_state(_mut)
        if inv_num == 0 and last_input:
            append_event({"kind": "dispatch", "from": "ceo", "to": "prompt-refiner", "label": label, "conv_id": conv_id})
        return {"injectSteps": inject_steps} if inject_steps else {}

    if event_name == "PreToolUse":
        tool_call = payload.get("toolCall") if isinstance(payload.get("toolCall"), dict) else {}
        tool_name = str(tool_call.get("name") or "")
        args = tool_call.get("args") if isinstance(tool_call.get("args"), dict) else {}
        agent_id, kind, label = infer_agent_from_tool(tool_name, args)
        def _mut(st: dict) -> None:
            agents = st.setdefault("agents", {})
            prev = agents.get(agent_id, {}) if isinstance(agents.get(agent_id), dict) else {}
            status = "reviewing" if kind == "review" else "working"
            agents[agent_id] = {
                "status": status,
                "task": label,
                "updated_at": now,
                "count": int(prev.get("count", 0)) + 1,
            }
            agents.setdefault("ceo", {})["updated_at"] = now
            agents["ceo"]["status"] = "working"
            pkts = _trim_packets(st.get("active_packets", []))
            origin = "ceo" if agent_id != "ceo" else "prompt-refiner"
            pkts.append({"from": origin, "to": agent_id, "kind": kind, "label": label[:24], "ts": now})
            st["active_packets"] = pkts
            st["last_event"] = {"kind": kind, "from": origin, "to": agent_id, "label": label, "ts": now}
            sess = st.setdefault("sessions", {}).setdefault(conv_id, {})
            sess.update({"active": True, "updated_at": now})
        update_state(_mut)
        append_event({"kind": kind, "from": "ceo", "to": agent_id, "label": label, "conv_id": conv_id})
        return

    if event_name == "PostToolUse":
        tool_call = payload.get("toolCall") if isinstance(payload.get("toolCall"), dict) else {}
        tool_name = str(tool_call.get("name") or "")
        args = tool_call.get("args") if isinstance(tool_call.get("args"), dict) else {}
        agent_id, kind, label = infer_agent_from_tool(tool_name, args)
        err = str(payload.get("error") or "")
        if err:
            def _mut(st: dict) -> None:
                st.setdefault("agents", {})[agent_id] = {
                    "status": "reviewing",
                    "task": f"Erreur : {err[:28]}",
                    "updated_at": now,
                    "count": int(st.get("agents", {}).get(agent_id, {}).get("count", 0)),
                }
                pkts = _trim_packets(st.get("active_packets", []))
                pkts.append({"from": agent_id, "to": "devil-advocate", "kind": "review", "label": "Échec", "ts": now})
                st["active_packets"] = pkts
            update_state(_mut)
            append_event({"kind": "review", "from": agent_id, "to": "devil-advocate", "label": f"Anomalie : {err[:36]}", "conv_id": conv_id})
        return

    if event_name == "Stop":
        reason = str(payload.get("terminationReason") or "")
        metrics = parse_transcript_metrics(conv_id, transcript_path or None)
        def _mut(st: dict) -> None:
            sess = st.setdefault("sessions", {}).setdefault(conv_id, {})
            sess.update({"active": False, "updated_at": now, "stop_reason": reason})
            agents = st.setdefault("agents", {})
            for aid, rec in list(agents.items()):
                if isinstance(rec, dict) and rec.get("status") in ("working", "thinking"):
                    rec["status"] = "done"
                    rec["updated_at"] = now
            agents["context-optimizer"] = {
                "status": "reviewing" if metrics.get("health") in ("heavy", "critical") else "done",
                "task": f"Audit : {metrics.get('health_label', 'Optimal')}",
                "updated_at": now,
                "count": int(agents.get("context-optimizer", {}).get("count", 0)) + 1,
            }
            pkts = _trim_packets(st.get("active_packets", []))
            pkts.append({"from": "ceo", "to": "context-optimizer", "kind": "context", "label": "Audit fin", "ts": now})
            st["active_packets"] = pkts
            agents["usage-auditor"] = {
                "status": "done",
                "task": "Usage mis à jour",
                "updated_at": now,
                "count": int(agents.get("usage-auditor", {}).get("count", 0)) + 1,
            }
            pkts.append({"from": "ceo", "to": "usage-auditor", "kind": "context", "label": "Relevé usage", "ts": now})
            st["last_event"] = {"kind": "stop", "from": "ceo", "to": "usage-auditor", "label": f"Tour terminé ({reason or 'OK'})", "ts": now}
        update_state(_mut)
        append_event({"kind": "stop", "from": "ceo", "to": "usage-auditor", "label": f"Tour terminé ({reason or 'OK'})", "conv_id": conv_id})


def main() -> int:
    response: dict = {}
    try:
        raw = sys.stdin.read()
        if raw.strip():
            payload = json.loads(raw)
            if isinstance(payload, dict):
                res = handle_payload(payload)
                if isinstance(res, dict):
                    response = res
    except Exception:
        # Fail-open strictly required: never disrupt the agent loop.
        if os.environ.get("AGENTIC_HOOK_DEBUG"):
            raise
    sys.stdout.write(json.dumps(response, ensure_ascii=False) + "\n")
    sys.stdout.flush()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
