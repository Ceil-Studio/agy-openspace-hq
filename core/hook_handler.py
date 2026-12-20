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

from core.hook_fast import (  # noqa: E402
    append_event,
    redact_for_privacy,
    route_tool_to_agent,
    update_state,
)


def _trim_packets(packets: list[dict]) -> list[dict]:
    now = time.time()
    return [p for p in packets if isinstance(p, dict) and now - float(p.get("ts", 0)) < 12.0][-14:]


def _safe_int(value: object, default: int = 0) -> int:
    try:
        return int(value)  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return default


def handle_payload(payload: dict) -> dict | None:
    event_name = str(payload.get("hookEventName") or "")
    conv_id = str(payload.get("conversationId") or "").strip()
    transcript_path = str(payload.get("transcriptPath") or "")
    model_name = str(payload.get("modelName") or "")
    raw_input = str(payload.get("lastUserInput") or "").strip().replace("\n", " ")[:90]
    now = time.time()

    if event_name == "SessionStart":
        state_pm = [True]
        ran = [False]

        def _mut(st: dict) -> None:
            pm = bool(st.get("privacy_mode", False))
            state_pm[0] = pm
            ran[0] = True
            if conv_id:
                st.setdefault("sessions", {})[conv_id] = {
                    "active": True,
                    "agent_id": "ceo",
                    "model": model_name,
                    "preview": redact_for_privacy(raw_input, pm),
                    "updated_at": now,
                }
            agents = st.setdefault("agents", {})
            prev_ceo = agents.get("ceo", {}) if isinstance(agents.get("ceo"), dict) else {}
            agents["ceo"] = {
                "status": "working",
                "task": "Nouvelle session",
                "updated_at": now,
                "count": int(prev_ceo.get("count", 0)) + 1,
                "source": "inferred",
            }
            st["last_event"] = {
                "kind": "session",
                "from": "ceo",
                "to": "prompt-refiner",
                "label": "Session démarrée",
                "ts": now,
                "source": "inferred",
            }

        update_state(_mut)
        if ran[0]:
            append_event({
                "kind": "session",
                "from": "ceo",
                "to": "prompt-refiner",
                "label": f"Démarrée ({model_name or 'agy'})",
                "conv_id": conv_id,
                "source": "inferred",
            })
        return None

    if event_name == "PreInvocation":
        inv_num = _safe_int(payload.get("invocationNum"), 0)
        target = "prompt-refiner" if inv_num == 0 else "ceo"
        inject_steps: list[dict] = []
        if inv_num == 0 and conv_id:
            from core.telemetry import parse_transcript_metrics  # Lazy import to keep non-alert hooks fast.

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
                    append_event({
                        "kind": "context",
                        "from": "context-optimizer",
                        "to": "ceo",
                        "label": f"Alerte {bucket} (~{k}k)",
                        "conv_id": conv_id,
                        "source": "inferred",
                    })

        state_pm = [True]
        ran = [False]
        ev_label_box = ["Réflexion en cours"]

        def _mut(st: dict) -> None:
            pm = bool(st.get("privacy_mode", False))
            state_pm[0] = pm
            ran[0] = True
            if inv_num == 0 and raw_input:
                ev_label = "Nouveau message" if pm else raw_input[:38]
            else:
                ev_label = "Réflexion en cours"
            ev_label_box[0] = ev_label
            if conv_id:
                sess = st.setdefault("sessions", {}).setdefault(conv_id, {})
                sess.update({"active": True, "model": model_name or sess.get("model", ""), "updated_at": now})
                if raw_input:
                    sess["preview"] = redact_for_privacy(raw_input, pm)
            agents = st.setdefault("agents", {})
            prev_ceo = agents.get("ceo", {}) if isinstance(agents.get("ceo"), dict) else {}
            agents["ceo"] = {
                "status": "thinking",
                "task": ev_label,
                "updated_at": now,
                "count": int(prev_ceo.get("count", 0)),
                "source": "inferred",
            }
            if inv_num == 0 and raw_input:
                prev_pr = agents.get("prompt-refiner", {}) if isinstance(agents.get("prompt-refiner"), dict) else {}
                pr_task = "Cadrage en cours" if pm else f"Cadrage : {ev_label[:26]}"
                agents["prompt-refiner"] = {
                    "status": "working",
                    "task": pr_task,
                    "updated_at": now,
                    "count": int(prev_pr.get("count", 0)) + 1,
                    "source": "inferred",
                }
                pkts = _trim_packets(st.get("active_packets", []))
                pkts.append({"from": "ceo", "to": "prompt-refiner", "kind": "dispatch", "label": "Brief", "ts": now, "source": "inferred"})
                st["active_packets"] = pkts
            st["last_event"] = {"kind": "dispatch", "from": "ceo", "to": target, "label": ev_label, "ts": now, "source": "inferred"}

        update_state(_mut)
        if ran[0] and inv_num == 0 and raw_input:
            append_event({
                "kind": "dispatch",
                "from": "ceo",
                "to": "prompt-refiner",
                "label": ev_label_box[0],
                "conv_id": conv_id,
                "source": "inferred",
            })
        return {"injectSteps": inject_steps} if inject_steps else {}

    if event_name == "PostInvocation":
        inv_num = _safe_int(payload.get("invocationNum"), 0)
        err_raw = str(payload.get("error") or "")
        state_pm = [True]
        ran = [False]

        def _mut(st: dict) -> None:
            pm = bool(st.get("privacy_mode", False))
            state_pm[0] = pm
            ran[0] = True
            lbl = (f"Erreur inv. #{inv_num}" if pm else f"Erreur : {err_raw[:28]}") if err_raw else f"Inv. #{inv_num} terminée"
            if conv_id:
                sess = st.setdefault("sessions", {}).setdefault(conv_id, {})
                sess.update({"active": True, "model": model_name or sess.get("model", ""), "updated_at": now})
            agents = st.setdefault("agents", {})
            prev_ceo = agents.get("ceo", {}) if isinstance(agents.get("ceo"), dict) else {}
            agents["ceo"] = {
                "status": "reviewing" if err_raw else "working",
                "task": lbl,
                "updated_at": now,
                "count": int(prev_ceo.get("count", 0)) + 1,
                "source": "inferred",
            }
            if err_raw:
                pkts = _trim_packets(st.get("active_packets", []))
                pkts.append({"from": "ceo", "to": "devil-advocate", "kind": "review", "label": "Échec", "ts": now, "source": "inferred"})
                st["active_packets"] = pkts
            st["last_event"] = {
                "kind": "review" if err_raw else "invocation",
                "from": "ceo",
                "to": "devil-advocate" if err_raw else "usage-auditor",
                "label": lbl,
                "ts": now,
                "source": "inferred",
            }

        update_state(_mut)
        if ran[0]:
            pm = state_pm[0]
            err_shown = redact_for_privacy(err_raw[:28], pm)
            ev_label = (f"Anomalie : {err_shown}" if err_raw else f"Inv. #{inv_num} terminée")
            append_event({
                "kind": "review" if err_raw else "invocation",
                "from": "ceo",
                "to": "devil-advocate" if err_raw else "usage-auditor",
                "label": ev_label,
                "conv_id": conv_id,
                "source": "inferred",
            })
        return {}

    if event_name == "PreToolUse":
        tool_call = payload.get("toolCall") if isinstance(payload.get("toolCall"), dict) else {}
        tool_name = str(tool_call.get("name") or "")
        args = tool_call.get("args") if isinstance(tool_call.get("args"), dict) else {}
        routed: dict[str, str] = {}
        ran = [False]

        def _mut(st: dict) -> None:
            pm = bool(st.get("privacy_mode", False))
            aid, knd, lbl, src = route_tool_to_agent(tool_name, args, privacy_mode=pm)
            routed.update({"aid": aid, "knd": knd, "lbl": lbl, "src": src})
            ran[0] = True
            agents = st.setdefault("agents", {})
            prev = agents.get(aid, {}) if isinstance(agents.get(aid), dict) else {}
            status = "reviewing" if knd == "review" else "working"
            agents[aid] = {
                "status": status,
                "task": lbl,
                "updated_at": now,
                "count": int(prev.get("count", 0)) + 1,
                "source": src,
            }
            if aid != "ceo":
                ceo = agents.setdefault("ceo", {})
                ceo["updated_at"] = now
                ceo["status"] = "working"
                ceo["source"] = "inferred"
            pkts = _trim_packets(st.get("active_packets", []))
            origin = "ceo" if aid != "ceo" else "prompt-refiner"
            pkts.append({"from": origin, "to": aid, "kind": knd, "label": lbl[:24], "ts": now, "source": src})
            st["active_packets"] = pkts
            st["last_event"] = {"kind": knd, "from": origin, "to": aid, "label": lbl, "ts": now, "source": src}
            if conv_id:
                sess = st.setdefault("sessions", {}).setdefault(conv_id, {})
                sess.update({"active": True, "updated_at": now})

        update_state(_mut)
        if ran[0]:
            append_event({
                "kind": routed["knd"],
                "from": "ceo",
                "to": routed["aid"],
                "label": routed["lbl"],
                "conv_id": conv_id,
                "source": routed["src"],
            })
        return None

    if event_name == "PostToolUse":
        tool_call = payload.get("toolCall") if isinstance(payload.get("toolCall"), dict) else {}
        tool_name = str(tool_call.get("name") or "")
        args = tool_call.get("args") if isinstance(tool_call.get("args"), dict) else {}
        err = str(payload.get("error") or "")
        if err:
            state_pm = [True]
            routed: dict[str, str] = {}
            ran = [False]

            def _mut(st: dict) -> None:
                pm = bool(st.get("privacy_mode", False))
                aid, _knd, _lbl, src = route_tool_to_agent(tool_name, args, privacy_mode=pm)
                state_pm[0] = pm
                routed.update({"aid": aid, "src": src})
                ran[0] = True
                agents = st.setdefault("agents", {})
                prev = agents.get(aid, {}) if isinstance(agents.get(aid), dict) else {}
                agents[aid] = {
                    "status": "reviewing",
                    "task": "Erreur outil" if pm else f"Erreur : {err[:28]}",
                    "updated_at": now,
                    "count": int(prev.get("count", 0)),
                    "source": src,
                }
                pkts = _trim_packets(st.get("active_packets", []))
                pkts.append({"from": aid, "to": "devil-advocate", "kind": "review", "label": "Échec", "ts": now, "source": src})
                st["active_packets"] = pkts

            update_state(_mut)
            if ran[0]:
                err_ev = redact_for_privacy(err[:36], state_pm[0])
                append_event({
                    "kind": "review",
                    "from": routed["aid"],
                    "to": "devil-advocate",
                    "label": f"Anomalie : {err_ev}",
                    "conv_id": conv_id,
                    "source": routed["src"],
                })
        return None

    if event_name == "Stop":
        reason_raw = str(payload.get("terminationReason") or "")
        state_pm = [True]
        ran = [False]

        def _mut(st: dict) -> None:
            pm = bool(st.get("privacy_mode", False))
            state_pm[0] = pm
            ran[0] = True
            r_lbl = "OK" if pm else (reason_raw or "OK")
            if conv_id:
                sess = st.setdefault("sessions", {}).setdefault(conv_id, {})
                sess.update({"active": False, "updated_at": now, "stop_reason": redact_for_privacy(reason_raw, pm)})
            agents = st.setdefault("agents", {})
            for aid, rec in list(agents.items()):
                if isinstance(rec, dict) and rec.get("status") in ("working", "thinking"):
                    rec["status"] = "done"
                    rec["updated_at"] = now
            prev_ctx = agents.get("context-optimizer", {}) if isinstance(agents.get("context-optimizer"), dict) else {}
            agents["context-optimizer"] = {
                "status": "done",
                "task": "Fin de tour",
                "updated_at": now,
                "count": int(prev_ctx.get("count", 0)) + 1,
                "source": "inferred",
            }
            pkts = _trim_packets(st.get("active_packets", []))
            pkts.append({"from": "ceo", "to": "context-optimizer", "kind": "context", "label": "Audit fin", "ts": now, "source": "inferred"})
            prev_ua = agents.get("usage-auditor", {}) if isinstance(agents.get("usage-auditor"), dict) else {}
            agents["usage-auditor"] = {
                "status": "done",
                "task": "Usage mis à jour",
                "updated_at": now,
                "count": int(prev_ua.get("count", 0)) + 1,
                "source": "inferred",
            }
            pkts.append({"from": "ceo", "to": "usage-auditor", "kind": "context", "label": "Relevé usage", "ts": now, "source": "inferred"})
            st["active_packets"] = pkts
            st["last_event"] = {
                "kind": "stop",
                "from": "ceo",
                "to": "usage-auditor",
                "label": f"Tour terminé ({r_lbl})",
                "ts": now,
                "source": "inferred",
            }

        update_state(_mut)
        if ran[0]:
            reason_shown = "OK" if state_pm[0] else (reason_raw or "OK")
            append_event({
                "kind": "stop",
                "from": "ceo",
                "to": "usage-auditor",
                "label": f"Tour terminé ({reason_shown})",
                "conv_id": conv_id,
                "source": "inferred",
            })
        return None

    return None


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
