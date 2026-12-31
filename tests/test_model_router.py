"""Unit tests for core.model_router, chat_client fallback, and telemetry routing."""

from __future__ import annotations

import ast
import importlib.machinery
import importlib.util
import io
import json
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from core import chat_client, model_router, telemetry  # noqa: E402

SAMPLE_AGY_MODELS = "\n".join([
    "\rFetching available models...\r",
    "gemini-4-neon-high\tGemini Neon (High)",
    "gemini-4-neon-xhigh\tGemini Neon (XHigh)",
    "gemini-helium-xhigh\tGemini Helium (XHigh)",
    "gemini-helium-low\tGemini Helium (Low)",
    "gemini-pro-orchestrator-neon\tOrchestrator (Neon)",
    "gemini-pro-orchestrator\tOrchestrator (Carbon)",
    "claude-opus-5-5-low\tClaude Opus 5.5 (Low)",
    "claude-opus-5-5-medium\tClaude Opus 5.5 (Medium)",
    "claude-opus-5-5-high\tClaude Opus 5.5 (High)",
    "claude-sonnet-5-5-low\tClaude Sonnet 5.5 (Low)",
    "claude-sonnet-5-5-medium\tClaude Sonnet 5.5 (Medium)",
    "claude-sonnet-5-5-high\tClaude Sonnet 5.5 (High)",
    "gpt-5-medium\tGPT-5 (Medium)",
    "claude-opus-5-5-high\tDuplicate Ignored",
    "INVALID ID!\tShould Ignore",
])


class TestModelRouterPure(unittest.TestCase):
    def setUp(self) -> None:
        model_router.clear_third_party_cooldown()

    def tearDown(self) -> None:
        model_router.clear_third_party_cooldown()

    def test_ast_purity(self) -> None:
        src = (ROOT / "core" / "model_router.py").read_text(encoding="utf-8")
        tree = ast.parse(src)
        imports: set[str] = set()
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    imports.add(alias.name)
            elif isinstance(node, ast.ImportFrom) and node.module:
                imports.add(node.module)
        for forbidden in ("gi", "cairo", "sqlite3", "core.telemetry"):
            self.assertNotIn(forbidden, imports)

    def test_parse_agy_models_output_and_gpt_extensibility(self) -> None:
        parsed = model_router.parse_agy_models_output(SAMPLE_AGY_MODELS)
        ids = [m["id"] for m in parsed]
        self.assertEqual(len(ids), len(set(ids)))
        self.assertIn("gemini-4-neon-high", ids)
        self.assertIn("gemini-pro-orchestrator-neon", ids)
        self.assertIn("claude-opus-5-5-high", ids)
        self.assertIn("gpt-5-medium", ids)
        self.assertNotIn("invalid id!", ids)

        gpt = next(m for m in parsed if m["id"] == "gpt-5-medium")
        self.assertEqual(gpt["provider"], "third_party")
        self.assertEqual(gpt["family"], "gpt")
        self.assertEqual(gpt["effort"], "medium")
        self.assertEqual(gpt["label"], "GPT-5 (Medium)")

        orch = next(m for m in parsed if m["id"] == "gemini-pro-orchestrator")
        self.assertEqual(orch["provider"], "gemini")
        self.assertEqual(orch["effort"], "")

        # Multi-space fallback format + ANSI stripping + rejecting prose lines
        spaced = "\n".join([
            "\x1b[32mclaude-opus-5-5-high\x1b[0m   Claude Opus 5.5 (High)",
            "ok\tDone",
            "note  msg",
            "gpt-5.2-high\tGPT-5.2 (High)",
        ])
        sp_parsed = model_router.parse_agy_models_output(spaced)
        self.assertEqual([m["id"] for m in sp_parsed], ["claude-opus-5-5-high", "gpt-5.2-high"])
        self.assertTrue(model_router.is_valid_model_id("gpt-5.2-high"))
        self.assertFalse(model_router.is_valid_model_id("ok"))
        self.assertFalse(model_router.is_valid_model_id("note"))
        self.assertFalse(model_router.is_valid_model_id("gemini"))
        self.assertFalse(model_router.is_valid_model_id("auto"))
        self.assertFalse(model_router.is_valid_model_id(None))

    def test_fallback_contains_only_six_real_claude_models(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            with patch.object(model_router, "MODELS_CACHE_PATH", Path(tmp) / "missing.json"):
                fb = model_router.get_cached_models()
        ids = {m["id"] for m in fb}
        expected = {
            "claude-opus-5-5-low",
            "claude-opus-5-5-medium",
            "claude-opus-5-5-high",
            "claude-sonnet-5-5-low",
            "claude-sonnet-5-5-medium",
            "claude-sonnet-5-5-high",
        }
        self.assertEqual(ids, expected)
        self.assertFalse(any(mid.startswith("gpt-") for mid in ids))

    def test_model_provider_suffix_and_label_mapping(self) -> None:
        self.assertEqual(model_router.model_provider("claude-opus-5-5-high"), "third_party")
        self.assertEqual(model_router.model_provider("gpt-5-medium"), "third_party")
        self.assertEqual(model_router.model_provider("gemini-helium-xhigh"), "gemini")
        self.assertEqual(model_router.model_provider("gemini"), "unknown")
        self.assertEqual(model_router.model_provider(""), "unknown")

        self.assertTrue(model_router.model_has_effort_suffix("claude-opus-5-5-high"))
        self.assertTrue(model_router.model_has_effort_suffix("gemini-helium-xhigh"))
        self.assertFalse(model_router.model_has_effort_suffix("gemini-pro-orchestrator"))
        self.assertFalse(model_router.model_has_effort_suffix(None))

        catalog = model_router.parse_agy_models_output(SAMPLE_AGY_MODELS)
        self.assertEqual(model_router.map_label_to_model_id("Gemini Helium (XHigh)", catalog), "gemini-helium-xhigh")
        self.assertEqual(model_router.map_label_to_model_id("gemini neon (high)", catalog), "gemini-4-neon-high")
        self.assertEqual(model_router.map_label_to_model_id("Orchestrator (Neon)", catalog), "gemini-pro-orchestrator-neon")
        self.assertEqual(model_router.map_label_to_model_id("Gemini Unknown (High)", catalog), "")
        self.assertEqual(model_router.map_label_to_model_id("GPT 99 (High)", catalog), "")
        # M1: Never fabricate a Gemini slug when catalog is empty or fallback (6 Claude only)
        self.assertEqual(model_router.map_label_to_model_id("Gemini Helium (XHigh)", []), "")
        self.assertEqual(model_router.map_label_to_model_id("Gemini Neon (High)", list(model_router._FALLBACK_MODELS)), "")
        self.assertEqual(model_router.short_model_label("gemini"), "Gemini")

    def test_get_third_party_status_all_states(self) -> None:
        now = 1_800_000_000.0
        fresh_ok = {
            "ok": True,
            "updated_at": now - 30.0,
            "third_party": {"five_hour_remaining_pct": 55.0, "weekly_remaining_pct": 80.0},
        }
        st_ok = model_router.get_third_party_status(fresh_ok, now=now)
        self.assertTrue(st_ok["available"])
        self.assertEqual(st_ok["provider"], "third_party")
        self.assertEqual(st_ok["reason"], "ok")
        self.assertFalse(st_ok["stale"])
        self.assertFalse(st_ok["needs_refresh"])
        self.assertEqual(
            set(st_ok.keys()),
            {
                "available",
                "provider",
                "reason",
                "five_hour_remaining_pct",
                "weekly_remaining_pct",
                "min_pct",
                "stale",
                "needs_refresh",
            },
        )

        # Boundary: == min_pct is exhausted
        at_min = {
            "ok": True,
            "updated_at": now - 10.0,
            "third_party": {"five_hour_remaining_pct": 1.0, "weekly_remaining_pct": 50.0},
        }
        st_min = model_router.get_third_party_status(at_min, min_pct=1.0, now=now)
        self.assertFalse(st_min["available"])
        self.assertEqual(st_min["reason"], "quota_5h_exhausted")

        low_7d = {
            "ok": True,
            "updated_at": now - 10.0,
            "third_party": {"five_hour_remaining_pct": 50.0, "weekly_remaining_pct": 0.5},
        }
        self.assertEqual(model_router.get_third_party_status(low_7d, now=now)["reason"], "quota_7d_exhausted")

        both_low = {
            "ok": True,
            "updated_at": now - 10.0,
            "third_party": {"five_hour_remaining_pct": 0.0, "weekly_remaining_pct": 0.0},
        }
        self.assertEqual(model_router.get_third_party_status(both_low, now=now)["reason"], "quota_exhausted")

        # Invalid numeric values -> quota_unknown
        for bad in (float("nan"), float("inf"), float("-inf"), True, False, None, "50"):
            q_bad = {
                "ok": True,
                "updated_at": now - 10.0,
                "third_party": {"five_hour_remaining_pct": bad, "weekly_remaining_pct": 50.0},
            }
            st_bad = model_router.get_third_party_status(q_bad, now=now)
            self.assertFalse(st_bad["available"])
            self.assertEqual(st_bad["reason"], "quota_unknown")
            self.assertTrue(st_bad["needs_refresh"])

        # Stale > min_pct -> allow optimistic try + request refresh
        stale_ok = {
            "ok": True,
            "updated_at": now - (model_router.QUOTA_STALE_MAX_AGE + 10.0),
            "third_party": {"five_hour_remaining_pct": 25.0, "weekly_remaining_pct": 40.0},
        }
        st_stale_ok = model_router.get_third_party_status(stale_ok, now=now)
        self.assertTrue(st_stale_ok["available"])
        self.assertTrue(st_stale_ok["stale"])
        self.assertTrue(st_stale_ok["needs_refresh"])

        # Stale <= min_pct -> conservative Gemini
        stale_ex = {
            "ok": True,
            "updated_at": now - (model_router.QUOTA_STALE_MAX_AGE + 60.0),
            "third_party": {
                "five_hour_remaining_pct": 0.0,
                "weekly_remaining_pct": 40.0,
                "five_hour_reset_time": "2099-01-01T00:00:00Z",
            },
        }
        st_stale_ex = model_router.get_third_party_status(stale_ex, now=now)
        self.assertFalse(st_stale_ex["available"])
        self.assertEqual(st_stale_ex["reason"], "quota_stale_exhausted")
        self.assertTrue(st_stale_ex["needs_refresh"])

        stale_rst = {
            "ok": True,
            "updated_at": now - (model_router.QUOTA_STALE_MAX_AGE + 60.0),
            "third_party": {
                "five_hour_remaining_pct": 0.0,
                "weekly_remaining_pct": 40.0,
                "five_hour_reset_time": "2020-01-01T00:00:00Z",
            },
        }
        st_stale_rst = model_router.get_third_party_status(stale_rst, now=now)
        self.assertFalse(st_stale_rst["available"])
        self.assertEqual(st_stale_rst["reason"], "quota_stale_reset_passed")
        self.assertTrue(st_stale_rst["needs_refresh"])

        # Cooldown overrides fresh quota
        model_router.mark_third_party_cooldown(60.0, now=now)
        self.assertTrue(model_router.is_third_party_in_cooldown(now=now + 10.0))
        st_cd = model_router.get_third_party_status(fresh_ok, now=now + 10.0)
        self.assertFalse(st_cd["available"])
        self.assertEqual(st_cd["reason"], "quota_cooldown")
        self.assertTrue(st_cd["needs_refresh"])
        self.assertFalse(model_router.is_third_party_in_cooldown(now=now + 61.0))

        # Non-finite / invalid cooldown durations and timestamps are safely ignored
        model_router.clear_third_party_cooldown()
        for bad_dur in (float("inf"), float("-inf"), float("nan"), 0.0, -5.0, True):
            model_router.mark_third_party_cooldown(bad_dur, now=now)
            self.assertFalse(model_router.is_third_party_in_cooldown(now=now))
        model_router.mark_third_party_cooldown(60.0, now=float("nan"))
        self.assertFalse(model_router.is_third_party_in_cooldown(now=now))
        # Overflow guard: 1e308 + 1e308 -> inf must be rejected
        model_router.mark_third_party_cooldown(1e308, now=1e308)
        self.assertFalse(model_router.is_third_party_in_cooldown(now=1e308))
        self.assertEqual(model_router._TP_COOLDOWN_UNTIL, 0.0)
        fresh_wall = {
            "ok": True,
            "updated_at": time.time() - 10.0,
            "third_party": {"five_hour_remaining_pct": 55.0, "weekly_remaining_pct": 80.0},
        }
        st_nan_now = model_router.get_third_party_status(fresh_wall, now=float("nan"))
        self.assertTrue(st_nan_now["available"])
        self.assertEqual(st_nan_now["reason"], "ok")
        self.assertFalse(st_nan_now["stale"])
        self.assertIsInstance(model_router.is_third_party_in_cooldown(now=float("nan")), bool)

    def test_resolve_effective_model_tiers_clamp_and_fallbacks(self) -> None:
        now = time.time()
        catalog = model_router.parse_agy_models_output(SAMPLE_AGY_MODELS)
        q_ok = {
            "ok": True,
            "updated_at": now,
            "third_party": {"five_hour_remaining_pct": 90.0, "weekly_remaining_pct": 95.0},
        }
        q_ex = {
            "ok": True,
            "updated_at": now,
            "third_party": {"five_hour_remaining_pct": 0.0, "weekly_remaining_pct": 95.0},
        }

        pro_cases = [
            ("pro", None, "claude-opus-5-5-high"),
            ("pro", "xhigh", "claude-opus-5-5-high"),
            ("pro", "medium", "claude-opus-5-5-medium"),
            ("pro", "none", "claude-opus-5-5-low"),
        ]
        for tier, eff, expected in pro_cases:
            res = model_router.resolve_effective_model(
                requested_model="auto",
                agent_tier=tier,
                effort=eff,
                quota=q_ok,
                models=catalog,
                force_provider="third_party",
                settings_model_label="Gemini Helium (XHigh)",
            )
            self.assertEqual(res["model"], expected, f"tier={tier} effort={eff}")
            self.assertIsNone(res["effort"])
            self.assertEqual(res["provider"], "third_party")
            self.assertEqual(res["mode"], "auto")
            self.assertEqual(res["fallback_reason"], "")

        # Helium-first policy: auto never routes to 3P; default effort follows the tier (pro=high, inherit=medium)
        tier_catalog = model_router.parse_agy_models_output("\n".join([
            "gemini-helium-high\tGemini Helium (High)",
            "gemini-helium-medium\tGemini Helium (Medium)",
            "gemini-helium-low\tGemini Helium (Low)",
            "gemini-4-carbon-medium\tGemini 4 Carbon (Medium)",
            "gemini-4-hydrogen-low\tGemini 4 Hydrogen (Low)",
            "claude-opus-5-5-high\tClaude Opus 5.5 (High)",
            "claude-sonnet-5-5-medium\tClaude Sonnet 5.5 (Medium)",
        ]))
        gemini_tier_cases = [
            ("pro", None, "gemini-helium-high"),
            ("pro", "low", "gemini-helium-low"),
            ("inherit", None, "gemini-helium-medium"),
            ("flash", None, "gemini-helium-low"),
            ("flash", "xhigh", "gemini-helium-high"),
            ("flash_lite", None, "gemini-helium-low"),
        ]
        for tier, eff, expected in gemini_tier_cases:
            res = model_router.resolve_effective_model(
                requested_model="auto",
                agent_tier=tier,
                effort=eff,
                quota=q_ok,
                models=tier_catalog,
                settings_model_label="Gemini Helium (XHigh)",
            )
            self.assertEqual(res["model"], expected, f"tier={tier} effort={eff}")
            self.assertIsNone(res["effort"])
            self.assertEqual(res["provider"], "gemini")
            self.assertEqual(res["mode"], "auto")
            self.assertEqual(res["fallback_reason"], "tier_gemini")

        # GPT extensibility when Claude is absent (explicit force_provider="third_party")
        gpt_only = model_router.parse_agy_models_output("gpt-5-medium\tGPT-5 (Medium)\n")
        res_gpt = model_router.resolve_effective_model(
            agent_tier="pro",
            quota=q_ok,
            models=gpt_only,
            force_provider="third_party",
            settings_model_label="",
        )
        self.assertEqual(res_gpt["model"], "gpt-5-medium")
        self.assertEqual(res_gpt["label"], "3P · GPT-5 M")

        # Fresh launch fallback -> resolves explicit Gemini model matching tier/effort
        res_fresh_fb = model_router.resolve_effective_model(
            agent_tier="pro", effort="low", quota=q_ex, models=catalog, settings_model_label="Gemini Helium (XHigh)"
        )
        self.assertEqual(res_fresh_fb["model"], "gemini-helium-low")
        self.assertIsNone(res_fresh_fb["effort"])
        self.assertEqual(res_fresh_fb["provider"], "gemini")
        self.assertEqual(res_fresh_fb["fallback_reason"], "quota_5h_exhausted")

        # Fallback from existing 3P session -> explicit Gemini ID, effort=None
        res_resume_fb = model_router.resolve_effective_model(
            agent_tier="pro",
            effort="low",
            quota=q_ex,
            models=catalog,
            prev_model_provider="third_party",
            settings_model_label="Gemini Helium (XHigh)",
        )
        self.assertEqual(res_resume_fb["model"], "gemini-helium-xhigh")
        self.assertIsNone(res_resume_fb["effort"])
        self.assertEqual(res_resume_fb["provider"], "gemini")

        # Explicit "gemini" request -> manual mode + explicit Gemini ID
        res_gem = model_router.resolve_effective_model(
            requested_model="gemini",
            effort="low",
            quota=q_ok,
            models=catalog,
            settings_model_label="Gemini Neon (High)",
        )
        self.assertEqual(res_gem["mode"], "manual")
        self.assertEqual(res_gem["model"], "gemini-4-neon-high")
        self.assertIsNone(res_gem["effort"])
        self.assertEqual(res_gem["fallback_reason"], "forced_gemini")

        # Manual suffixed -> effort=None; manual non-suffixed -> preserves effort
        res_man_suf = model_router.resolve_effective_model(
            requested_model="claude-opus-5-5-medium", effort="high", quota=q_ex, models=catalog
        )
        self.assertEqual(res_man_suf["mode"], "manual")
        self.assertEqual(res_man_suf["model"], "claude-opus-5-5-medium")
        self.assertIsNone(res_man_suf["effort"])

        res_man_nosuf = model_router.resolve_effective_model(
            requested_model="gemini-pro-orchestrator", effort="high", quota=q_ex, models=catalog
        )
        self.assertEqual(res_man_nosuf["mode"], "manual")
        self.assertEqual(res_man_nosuf["model"], "gemini-pro-orchestrator")
        self.assertEqual(res_man_nosuf["effort"], "high")

        # settings.json pointing to a third-party model must never return claude-* when Gemini is required
        res_gem_from_tp = model_router.resolve_effective_model(
            requested_model="gemini",
            agent_tier="pro",
            quota=q_ok,
            models=catalog,
            settings_model_label="Claude Opus 5.5 (High)",
        )
        self.assertEqual(res_gem_from_tp["provider"], "gemini")
        self.assertTrue((res_gem_from_tp["model"] or "").startswith("gemini-"))
        self.assertIsNone(res_gem_from_tp["effort"])

        res_fb_from_tp = model_router.resolve_effective_model(
            requested_model="auto",
            agent_tier="pro",
            quota=q_ex,
            models=catalog,
            force_provider="gemini",
            prev_model_provider="third_party",
            settings_model_label="Claude Opus 5.5 (High)",
        )
        self.assertEqual(res_fb_from_tp["provider"], "gemini")
        self.assertTrue((res_fb_from_tp["model"] or "").startswith("gemini-"))

        res_auto_ex_from_tp = model_router.resolve_effective_model(
            requested_model="auto",
            agent_tier="pro",
            quota=q_ex,
            models=catalog,
            settings_model_label="Claude Opus 5.5 (High)",
        )
        self.assertEqual(res_auto_ex_from_tp["provider"], "gemini")
        self.assertTrue((res_auto_ex_from_tp["model"] or "").startswith("gemini-"))

        # Invalid model ID -> falls back to auto with tier_gemini when 3P available
        # (this catalog has no Helium High/Medium, so pro picks the closest lower effort: Low)
        res_inv = model_router.resolve_effective_model(
            requested_model="bad model!!", agent_tier="pro", quota=q_ok, models=catalog
        )
        self.assertEqual(res_inv["mode"], "auto")
        self.assertEqual(res_inv["model"], "gemini-helium-low")
        self.assertEqual(res_inv["provider"], "gemini")
        self.assertEqual(res_inv["fallback_reason"], "tier_gemini")

        # Invalid model ID with 3P exhausted -> preserves quota reason (does not mask it)
        res_inv_ex = model_router.resolve_effective_model(
            requested_model="bad model!!", agent_tier="pro", quota=q_ex, models=catalog
        )
        self.assertEqual(res_inv_ex["provider"], "gemini")
        self.assertEqual(res_inv_ex["fallback_reason"], "quota_5h_exhausted")

        # Shared formatting helpers
        self.assertEqual(model_router.format_routing_reason("ok"), "3P dispo")
        self.assertEqual(model_router.format_routing_reason("quota_5h_exhausted"), "quota 5h épuisé")
        self.assertEqual(model_router.format_routing_reason("quota_7d_exhausted"), "quota 7j épuisé")
        self.assertEqual(model_router.format_routing_reason("quota_exhausted"), "quotas épuisés")
        self.assertEqual(model_router.format_routing_reason("quota_cooldown"), "cooldown 3P")
        self.assertEqual(model_router.format_routing_reason("quota_unknown"), "quota inconnu")
        self.assertEqual(model_router.format_routing_reason("quota_stale_reset_passed"), "cache obsolète")
        self.assertEqual(model_router.format_routing_reason("quota_stale_exhausted"), "cache épuisé")
        self.assertEqual(model_router.format_routing_reason("forced_gemini"), "forcé Gemini")
        self.assertEqual(model_router.format_routing_reason("invalid_model_id"), "ID invalide")
        self.assertEqual(
            model_router.format_routing_line({"recommended_label": "3P · Opus H", "reason": "ok"}),
            "Routage auto : 3P · Opus H (3P dispo)",
        )
        self.assertEqual(
            model_router.format_routing_line(None, quota=q_ok, models=catalog),
            "Routage auto : Gemini · Helium L (3P dispo)",
        )
        self.assertEqual(model_router.format_routing_line({}, quota=None), "")
        self.assertEqual(model_router.format_routing_line(None, quota={"ok": False}), "")

    def test_is_quota_exhausted_error_strict_matching(self) -> None:
        hard_samples = [
            "NON_RETRYABLE_QUOTA_EXCEEDED",
            "Error: You have exhausted your quota on this model.",
            "third-party quota reached for workspace",
            "Quota limit reached",
            "Model quota reached",
            "Out of AI credits",
            "AI credits balance is too low",
            "prepaid balance is insufficient",
            "We have exhausted your capacity on this model",
        ]
        for msg in hard_samples:
            self.assertTrue(model_router.is_quota_exhausted_error(msg), f"should match: {msg}")
        for non_match in (
            "",
            None,
            "HTTP 429 Too Many Requests",
            "429",
            "Temporary timeout",
            "SyntaxError",
            "RESOURCE_EXHAUSTED",
            "rpc error: code = RESOURCE_EXHAUSTED desc = ...",
        ):
            self.assertFalse(model_router.is_quota_exhausted_error(non_match), f"must not match: {non_match}")

    def test_pick_dominant_model_and_choices(self) -> None:
        # Mirrors the 3 large sessions ending on gemini-helium-low after heavy neon/opus turns
        for heavy_model in ("claude-opus-5-5-high", "gemini-4-neon-high", "gemini-helium-xhigh"):
            by_model = {
                heavy_model: {"calls": 18, "input_tokens": 250_000, "output_tokens": 12_000},
                "gemini-helium-low": {"calls": 2, "input_tokens": 1_500, "output_tokens": 200},
                "inconnu": {"calls": 50, "input_tokens": 999_999, "output_tokens": 999_999},
            }
            self.assertEqual(model_router.pick_dominant_model(by_model, fallback="gemini-helium-low"), heavy_model)
        # NaN / inf / bool values never raise ValueError
        bad_by_model = {
            "gemini-helium-low": {"calls": float("nan"), "input_tokens": float("nan"), "output_tokens": float("inf")},
            "claude-opus-5-5-high": {"calls": True, "input_tokens": 100, "output_tokens": 50},
            "gemini-4-neon-high": {"calls": 1, "input_tokens": float("-inf"), "output_tokens": "bad"},
        }
        self.assertEqual(model_router.pick_dominant_model(bad_by_model, fallback="fb"), "claude-opus-5-5-high")
        self.assertEqual(model_router.pick_dominant_model({"inconnu": {"calls": 1, "input_tokens": 10}}, "fb"), "inconnu")
        self.assertEqual(model_router.pick_dominant_model({}, "gemini-helium-low"), "gemini-helium-low")

        catalog = model_router.parse_agy_models_output(SAMPLE_AGY_MODELS)
        choices = model_router.list_model_choices(catalog)
        self.assertEqual(choices[0][0], "auto")
        self.assertEqual(choices[0][1], "Auto (Helium)")
        self.assertIn("Gemini Helium", choices[0][2])
        self.assertEqual(model_router.short_model_label("auto"), "Auto (Helium)")
        self.assertTrue(any(cid == "gemini" for cid, _, _ in choices))
        self.assertTrue(any(cid == "gpt-5-medium" for cid, _, _ in choices))


class TestChatClientAndTelemetryRouting(unittest.TestCase):
    def setUp(self) -> None:
        model_router.clear_third_party_cooldown()

    def tearDown(self) -> None:
        model_router.clear_third_party_cooldown()

    def test_build_agy_command_model_and_effort(self) -> None:
        base = chat_client.build_agy_command("Bonjour", agent_id="ceo", effort="high")
        self.assertEqual(base, ["agy", "--agent", "ceo", "--effort", "high", "-p", "Bonjour", "--output-format", "stream-json"])
        self.assertEqual(chat_client.build_agy_command("Bonjour", agent_id="ceo", effort="high", model=None), base)

        suffixed = chat_client.build_agy_command("Go", agent_id="ceo", effort="high", model="claude-opus-5-5-high")
        self.assertEqual(
            suffixed,
            ["agy", "--agent", "ceo", "--model", "claude-opus-5-5-high", "-p", "Go", "--output-format", "stream-json"],
        )

        unsuffixed = chat_client.build_agy_command("Go", agent_id="ceo", effort="high", model="gemini-pro-orchestrator")
        self.assertEqual(
            unsuffixed,
            ["agy", "--agent", "ceo", "--model", "gemini-pro-orchestrator", "--effort", "high", "-p", "Go", "--output-format", "stream-json"],
        )

        invalid = chat_client.build_agy_command("Go", agent_id="ceo", effort="low", model="bad model!!")
        self.assertEqual(invalid, ["agy", "--agent", "ceo", "--effort", "low", "-p", "Go", "--output-format", "stream-json"])

    @staticmethod
    def _fake_popen(stdout_lines: list[str], stderr_text: str = "", rc: int = 0) -> MagicMock:
        p = MagicMock()
        p.stdout = io.StringIO("\n".join(stdout_lines) + ("\n" if stdout_lines else ""))
        p.stderr = io.StringIO(stderr_text)
        p.returncode = rc
        p.poll.return_value = rc
        p.wait.return_value = rc
        return p

    def test_chat_session_fallback_auto_switched_and_no_loop(self) -> None:
        sess = chat_client.AgyChatSession(cwd=ROOT)
        cmds: list[list[str]] = []
        fallbacks: list[tuple[str, str, str]] = []
        dones: list[tuple[str, str, str]] = []
        catalog = model_router.parse_agy_models_output(SAMPLE_AGY_MODELS)

        p1 = self._fake_popen([
            json.dumps({"event": "result", "result": {"conversation_id": "aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee", "status": "ERROR", "error": "You have exhausted your quota on this model"}})
        ])
        p2 = self._fake_popen([
            json.dumps({"event": "result", "result": {"conversation_id": "aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee", "status": "SUCCESS"}})
        ])

        def _popen(cmd, **kwargs):
            cmds.append(list(cmd))
            return p1 if len(cmds) == 1 else p2

        exhausted_q = {"ok": True, "updated_at": time.time(), "third_party": {"five_hour_remaining_pct": 0.0, "weekly_remaining_pct": 50.0}}
        with (
            patch("core.chat_client.subprocess.Popen", side_effect=_popen),
            patch("core.telemetry.refresh_account_quota", return_value=exhausted_q),
            patch("core.model_router.read_settings_default_model", return_value="Gemini Helium (XHigh)"),
            patch("core.model_router.get_cached_models", return_value=catalog),
        ):
            model_router.mark_third_party_cooldown(120.0)
            sess._run_worker(
                "hi",
                "ceo",
                None,
                "high",
                None,
                None,
                None,
                None,
                lambda s, e, c: dones.append((s, e, c)),
                model="claude-opus-5-5-high",
                model_mode="auto",
                on_model_fallback=lambda o, n, r: fallbacks.append((o, n, r)),
            )

        self.assertEqual(len(cmds), 2)
        self.assertIn("claude-opus-5-5-high", cmds[0])
        self.assertIn("gemini-helium-xhigh", cmds[1])
        self.assertNotIn("--effort", cmds[1])
        self.assertEqual(fallbacks, [("claude-opus-5-5-high", "gemini-helium-xhigh", "auto_switched")])
        self.assertEqual(len(dones), 1)
        self.assertEqual(dones[0][0], "SUCCESS")
        self.assertTrue(sess.last_saw_result)
        # M3: Quota error path never clears an existing cooldown
        self.assertTrue(model_router.is_third_party_in_cooldown())

        # M3: SUCCESS on third_party clears cooldown; SUCCESS on gemini does not
        p_ok = self._fake_popen([
            json.dumps({"event": "result", "result": {"conversation_id": "aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee", "status": "SUCCESS"}})
        ])
        with patch("core.chat_client.subprocess.Popen", return_value=p_ok):
            sess._run_worker(
                "hi", "ceo", None, None, None, None, None, None, None,
                model="gemini-helium-xhigh", model_mode="auto",
            )
        self.assertTrue(model_router.is_third_party_in_cooldown())
        p_tp_ok = self._fake_popen([
            json.dumps({"event": "result", "result": {"conversation_id": "aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee", "status": "SUCCESS"}})
        ])
        with patch("core.chat_client.subprocess.Popen", return_value=p_tp_ok):
            sess._run_worker(
                "hi", "ceo", None, None, None, None, None, None, None,
                model="claude-opus-5-5-high", model_mode="auto",
            )
        self.assertFalse(model_router.is_third_party_in_cooldown())

        # Verify no infinite loop if Gemini also returns a quota error
        cmds2: list[list[str]] = []
        dones2: list[tuple[str, str, str]] = []
        err_line = json.dumps({"event": "result", "result": {"status": "ERROR", "error": "You have exhausted your quota on this model"}})

        def _popen_err(cmd, **kwargs):
            cmds2.append(list(cmd))
            return self._fake_popen([err_line])

        with (
            patch("core.chat_client.subprocess.Popen", side_effect=_popen_err),
            patch("core.telemetry.refresh_account_quota", side_effect=RuntimeError("offline")),
            patch("core.model_router._read_quota_cache_light", return_value={}),
            patch("core.model_router.read_settings_default_model", return_value="Gemini Helium (XHigh)"),
            patch("core.model_router.get_cached_models", return_value=catalog),
        ):
            sess._run_worker(
                "hi",
                "ceo",
                None,
                "high",
                None,
                None,
                None,
                None,
                lambda s, e, c: dones2.append((s, e, c)),
                model="claude-opus-5-5-high",
                model_mode="auto",
            )
        self.assertEqual(len(cmds2), 2)
        self.assertEqual(len(dones2), 1)
        self.assertEqual(dones2[0][0], "ERROR")
        self.assertTrue(model_router.is_third_party_in_cooldown())

    def test_chat_session_partial_turn_and_manual_and_bare_429(self) -> None:
        sess = chat_client.AgyChatSession(cwd=ROOT)
        catalog = model_router.parse_agy_models_output(SAMPLE_AGY_MODELS)
        high_q = {"ok": True, "updated_at": time.time(), "third_party": {"five_hour_remaining_pct": 80.0, "weekly_remaining_pct": 80.0}}

        for side_ev in (
            {"event": "step_update", "step_update": {"step_type": "agent_response", "text_delta": "Début..."}},
            {"event": "step_update", "step_update": {"step_type": "tool_call", "tool_name": "read_file"}},
        ):
            cmds: list[list[str]] = []
            fbs: list[tuple[str, str, str]] = []
            dones: list[tuple[str, str, str]] = []
            p = self._fake_popen([
                json.dumps(side_ev),
                json.dumps({"event": "result", "result": {"status": "ERROR", "error": "third-party quota reached"}}),
            ])
            model_router.clear_third_party_cooldown()
            with (
                patch("core.chat_client.subprocess.Popen", side_effect=lambda c, **kw: (cmds.append(list(c)), p)[1]),
                patch("core.telemetry.refresh_account_quota", return_value=high_q),
                patch("core.model_router.read_settings_default_model", return_value="Gemini Helium (XHigh)"),
                patch("core.model_router.get_cached_models", return_value=catalog),
            ):
                sess._run_worker(
                    "hi",
                    "ceo",
                    None,
                    "high",
                    None,
                    lambda d: None,
                    lambda st, ss, lb: None,
                    None,
                    lambda s, e, c: dones.append((s, e, c)),
                    model="claude-opus-5-5-high",
                    model_mode="auto",
                    on_model_fallback=lambda o, n, r: fbs.append((o, n, r)),
                )
            self.assertEqual(len(cmds), 1)
            self.assertEqual(fbs, [("claude-opus-5-5-high", "gemini-helium-xhigh", "partial_turn")])
            self.assertEqual(dones[0][0], "ERROR")
            # Refresh inconsistency (> min_pct despite hard error) triggers cooldown
            self.assertTrue(model_router.is_third_party_in_cooldown())

        # Manual mode never falls back silently
        man_cmds: list[list[str]] = []
        man_fbs: list[tuple[str, str, str]] = []
        p_man = self._fake_popen([json.dumps({"event": "result", "result": {"status": "ERROR", "error": "Model quota reached"}})])
        with patch("core.chat_client.subprocess.Popen", side_effect=lambda c, **kw: (man_cmds.append(list(c)), p_man)[1]):
            sess._run_worker(
                "hi",
                "ceo",
                None,
                None,
                None,
                None,
                None,
                None,
                lambda s, e, c: None,
                model="claude-opus-5-5-high",
                model_mode="manual",
                on_model_fallback=lambda o, n, r: man_fbs.append((o, n, r)),
            )
        self.assertEqual(len(man_cmds), 1)
        self.assertEqual(man_fbs, [])

        # Bare 429 never triggers fallback
        c429: list[list[str]] = []
        fb429: list[tuple[str, str, str]] = []
        p429 = self._fake_popen([json.dumps({"event": "result", "result": {"status": "ERROR", "error": "HTTP 429 retry later"}})])
        with patch("core.chat_client.subprocess.Popen", side_effect=lambda c, **kw: (c429.append(list(c)), p429)[1]):
            sess._run_worker(
                "hi",
                "ceo",
                None,
                None,
                None,
                None,
                None,
                None,
                lambda s, e, c: None,
                model="claude-opus-5-5-high",
                model_mode="auto",
                on_model_fallback=lambda o, n, r: fb429.append((o, n, r)),
            )
        self.assertEqual(len(c429), 1)
        self.assertEqual(fb429, [])

    def test_b1_is_running_during_quota_refresh(self) -> None:
        sess = chat_client.AgyChatSession(cwd=ROOT)
        entered = threading.Event()
        release = threading.Event()
        done_ev = threading.Event()
        done_seen_running: list[bool] = []
        busy_dones: list[tuple[str, str, str]] = []
        catalog = model_router.parse_agy_models_output(SAMPLE_AGY_MODELS)
        exhausted_q = {"ok": True, "updated_at": time.time(), "third_party": {"five_hour_remaining_pct": 0.0, "weekly_remaining_pct": 50.0}}

        def _blocking_refresh(force: bool = False):
            entered.set()
            release.wait(timeout=5.0)
            return exhausted_q

        p1 = self._fake_popen([
            json.dumps({"event": "result", "result": {"status": "ERROR", "error": "You have exhausted your quota on this model"}})
        ])
        p2 = self._fake_popen([
            json.dumps({"event": "result", "result": {"status": "SUCCESS"}})
        ])
        calls = 0

        def _popen(cmd, **kwargs):
            nonlocal calls
            calls += 1
            return p1 if calls == 1 else p2

        with (
            patch("core.chat_client.subprocess.Popen", side_effect=_popen),
            patch("core.telemetry.refresh_account_quota", side_effect=_blocking_refresh),
            patch("core.model_router.read_settings_default_model", return_value="Gemini Helium (XHigh)"),
            patch("core.model_router.get_cached_models", return_value=catalog),
        ):
            started = sess.send(
                "hi",
                "ceo",
                None,
                model="claude-opus-5-5-high",
                model_mode="auto",
                on_done=lambda s, e, c: (done_seen_running.append(sess.is_running), done_ev.set()),
            )
            self.assertTrue(started)
            self.assertTrue(entered.wait(timeout=3.0))
            self.assertTrue(sess.is_running)
            second_started = sess.send(
                "second",
                "ceo",
                None,
                model="claude-opus-5-5-high",
                model_mode="auto",
                on_done=lambda s, e, c: busy_dones.append((s, e, c)),
            )
            self.assertFalse(second_started)
            self.assertEqual(len(busy_dones), 1)
            self.assertEqual(busy_dones[0][0], "BUSY")
            release.set()
            self.assertTrue(done_ev.wait(timeout=3.0))

        self.assertFalse(sess.is_running)
        self.assertEqual(done_seen_running, [False])

    def test_m3_stderr_quota_and_m4_buffered_init_and_tool_calls(self) -> None:
        sess = chat_client.AgyChatSession(cwd=ROOT)
        catalog = model_router.parse_agy_models_output(SAMPLE_AGY_MODELS)
        exhausted_q = {"ok": True, "updated_at": time.time(), "third_party": {"five_hour_remaining_pct": 0.0, "weekly_remaining_pct": 50.0}}

        # M3: generic plugin stderr "quota limit reached" never retries or sets cooldown
        cmds_se: list[list[str]] = []
        p_se = self._fake_popen([], stderr_text="plugin warning: quota limit reached", rc=1)
        with patch("core.chat_client.subprocess.Popen", side_effect=lambda c, **kw: (cmds_se.append(list(c)), p_se)[1]):
            sess._run_worker(
                "hi", "ceo", None, None, None, None, None, None, None,
                model="claude-opus-5-5-high", model_mode="auto",
            )
        self.assertEqual(len(cmds_se), 1)
        self.assertFalse(model_router.is_third_party_in_cooldown())

        # M3: explicit stderr quota retries on Gemini without marking cooldown
        cmds_se2: list[list[str]] = []
        p_se2_1 = self._fake_popen([], stderr_text="NON_RETRYABLE_QUOTA_EXCEEDED", rc=1)
        p_se2_2 = self._fake_popen([json.dumps({"event": "result", "result": {"status": "SUCCESS"}})])
        with (
            patch("core.chat_client.subprocess.Popen", side_effect=lambda c, **kw: (cmds_se2.append(list(c)), p_se2_1 if len(cmds_se2) == 1 else p_se2_2)[1]),
            patch("core.telemetry.refresh_account_quota", side_effect=RuntimeError("offline")),
            patch("core.model_router.read_settings_default_model", return_value="Gemini Helium (XHigh)"),
            patch("core.model_router.get_cached_models", return_value=catalog),
        ):
            sess._run_worker(
                "hi", "ceo", None, None, None, None, None, None, None,
                model="claude-opus-5-5-high", model_mode="auto",
            )
        self.assertEqual(len(cmds_se2), 2)
        self.assertFalse(model_router.is_third_party_in_cooldown())

        # M4: buffered init discarded when attempt 1 fails before side effects and retries on Gemini
        inits: list[tuple[str, str]] = []
        dones: list[tuple[str, str, str]] = []
        p_m4_1 = self._fake_popen([
            json.dumps({"event": "init", "conversation_id": "11111111-1111-1111-1111-111111111111", "init": {"agent": "ceo"}}),
            json.dumps({"event": "result", "result": {"status": "ERROR", "error": "You have exhausted your quota on this model"}}),
        ])
        p_m4_2 = self._fake_popen([
            json.dumps({"event": "init", "conversation_id": "22222222-2222-2222-2222-222222222222", "init": {"agent": "ceo"}}),
            json.dumps({"event": "result", "result": {"conversation_id": "22222222-2222-2222-2222-222222222222", "status": "SUCCESS"}}),
        ])
        m4_cmds: list[list[str]] = []
        with (
            patch("core.chat_client.subprocess.Popen", side_effect=lambda c, **kw: (m4_cmds.append(list(c)), p_m4_1 if len(m4_cmds) == 1 else p_m4_2)[1]),
            patch("core.telemetry.refresh_account_quota", return_value=exhausted_q),
            patch("core.model_router.read_settings_default_model", return_value="Gemini Helium (XHigh)"),
            patch("core.model_router.get_cached_models", return_value=catalog),
        ):
            sess._run_worker(
                "hi", "ceo", None, None,
                lambda cid, ag: inits.append((cid, ag)),
                None, None, None,
                lambda s, e, c: dones.append((s, e, c)),
                model="claude-opus-5-5-high", model_mode="auto",
            )
        self.assertEqual(inits, [("22222222-2222-2222-2222-222222222222", "ceo")])
        self.assertEqual(dones, [("SUCCESS", "", "22222222-2222-2222-2222-222222222222")])

        # Minor: step_update with step_type="" and tool_calls flushes buffered init & prevents retry
        order: list[str] = []
        fbs: list[tuple[str, str, str]] = []
        p_tc = self._fake_popen([
            json.dumps({"event": "init", "conversation_id": "33333333-3333-3333-3333-333333333333", "init": {"agent": "ceo"}}),
            json.dumps({"event": "step_update", "step_update": {"step_type": "", "tool_calls": [{"name": "read_file"}]}}),
            json.dumps({"event": "result", "result": {"status": "ERROR", "error": "You have exhausted your quota on this model"}}),
        ])
        tc_cmds: list[list[str]] = []
        with (
            patch("core.chat_client.subprocess.Popen", side_effect=lambda c, **kw: (tc_cmds.append(list(c)), p_tc)[1]),
            patch("core.telemetry.refresh_account_quota", return_value=exhausted_q),
            patch("core.model_router.read_settings_default_model", return_value="Gemini Helium (XHigh)"),
            patch("core.model_router.get_cached_models", return_value=catalog),
        ):
            sess._run_worker(
                "hi", "ceo", None, None,
                lambda cid, ag: order.append(f"init:{cid}"),
                None,
                lambda st, ss, lb: order.append(f"step:{st}"),
                None, None,
                model="claude-opus-5-5-high", model_mode="auto",
                on_model_fallback=lambda o, n, r: fbs.append((o, n, r)),
            )
        self.assertEqual(len(tc_cmds), 1)
        self.assertEqual(order, ["init:33333333-3333-3333-3333-333333333333", "step:tool_call"])
        self.assertEqual(fbs, [("claude-opus-5-5-high", "gemini-helium-xhigh", "partial_turn")])

    def test_proc_wait_timeout_terminates_and_kills(self) -> None:
        import subprocess

        sess = chat_client.AgyChatSession(cwd=ROOT)
        p_hang = self._fake_popen([json.dumps({"event": "result", "result": {"status": "SUCCESS"}})])
        p_hang.wait.side_effect = [
            subprocess.TimeoutExpired(cmd=["agy"], timeout=5),
            subprocess.TimeoutExpired(cmd=["agy"], timeout=2),
            0,
        ]
        with patch("core.chat_client.subprocess.Popen", return_value=p_hang):
            sess._run_worker("hi", "ceo", None, None, None, None, None, None, None, model="gemini-helium-xhigh")
        p_hang.terminate.assert_called_once()
        p_hang.kill.assert_called_once()
        self.assertEqual(p_hang.wait.call_count, 3)

    def test_cancel_during_quota_refresh_and_none_returncode(self) -> None:
        sess = chat_client.AgyChatSession(cwd=ROOT)
        entered = threading.Event()
        release = threading.Event()
        done_ev = threading.Event()
        inits: list[tuple[str, str]] = []
        dones: list[tuple[str, str, str]] = []
        catalog = model_router.parse_agy_models_output(SAMPLE_AGY_MODELS)
        exhausted_q = {"ok": True, "updated_at": time.time(), "third_party": {"five_hour_remaining_pct": 0.0, "weekly_remaining_pct": 50.0}}

        def _blocking_refresh(force: bool = False):
            entered.set()
            release.wait(timeout=5.0)
            return exhausted_q

        p1 = self._fake_popen([
            json.dumps({"event": "init", "conversation_id": "44444444-4444-4444-4444-444444444444", "init": {"agent": "ceo"}}),
            json.dumps({"event": "result", "result": {"status": "ERROR", "error": "You have exhausted your quota on this model"}}),
        ])
        with (
            patch("core.chat_client.subprocess.Popen", return_value=p1),
            patch("core.telemetry.refresh_account_quota", side_effect=_blocking_refresh),
            patch("core.model_router.read_settings_default_model", return_value="Gemini Helium (XHigh)"),
            patch("core.model_router.get_cached_models", return_value=catalog),
        ):
            self.assertTrue(
                sess.send(
                    "hi",
                    "ceo",
                    None,
                    model="claude-opus-5-5-high",
                    model_mode="auto",
                    on_init=lambda cid, ag: inits.append((cid, ag)),
                    on_done=lambda s, e, c: (dones.append((s, e, c)), done_ev.set()),
                )
            )
            self.assertTrue(entered.wait(timeout=3.0))
            sess.cancel()
            release.set()
            self.assertTrue(done_ev.wait(timeout=3.0))

        self.assertEqual(inits, [])
        self.assertEqual(len(dones), 1)
        self.assertEqual(dones[0][0], "CANCELLED")
        self.assertEqual(dones[0][1], "Réponse interrompue.")

        # Micro-nit: proc.returncode is None without result event -> "Code retour inconnu"
        sess_rc = chat_client.AgyChatSession(cwd=ROOT)
        dones_rc: list[tuple[str, str, str]] = []
        p_none = self._fake_popen([], rc=0)
        p_none.returncode = None
        with patch("core.chat_client.subprocess.Popen", return_value=p_none):
            sess_rc._run_worker(
                "hi", "ceo", None, None, None, None, None, None,
                lambda s, e, c: dones_rc.append((s, e, c)),
                model="gemini-helium-xhigh",
            )
        self.assertEqual(dones_rc[0][0], "ERROR")
        self.assertEqual(dones_rc[0][1], "Code retour inconnu")

    def test_cli_cmd_panel_explicit_auto_vs_omitted(self) -> None:
        agentic_path = ROOT / "bin" / "agentic"
        loader = importlib.machinery.SourceFileLoader("agentic_cli_test", str(agentic_path))
        spec = importlib.util.spec_from_loader(loader.name, loader)
        assert spec is not None
        cli_mod = importlib.util.module_from_spec(spec)
        loader.exec_module(cli_mod)

        self.assertFalse(hasattr(cli_mod, "_panel_supports_model_arg"))

        # Panel already running: model="auto" -> "show" with model="auto" (never "toggle")
        sent: list[dict] = []
        with (
            patch.object(cli_mod, "_is_running", return_value=4242),
            patch.object(cli_mod, "_send_panel_cmd", side_effect=lambda p: (sent.append(p), True)[1]),
        ):
            cli_mod.cmd_panel(tab="chat", model="auto")
            cli_mod.cmd_panel(tab="chat", model=None)
        self.assertEqual(sent[0]["action"], "show")
        self.assertEqual(sent[0]["model"], "auto")
        self.assertEqual(sent[1], {"action": "toggle"})

        # Cold start: model="auto" passes --model auto; model=None omits --model
        started_args: list[list[str] | None] = []
        with (
            patch.object(cli_mod, "_is_running", return_value=None),
            patch.object(cli_mod, "_start_daemon", side_effect=lambda s, p, a=None: (started_args.append(a), 99)[1]),
        ):
            cli_mod.cmd_panel(tab="conversations", model="auto")
            cli_mod.cmd_panel(tab="conversations", model=None)
        self.assertEqual(started_args[0], ["--tab", "conversations", "--model", "auto"])
        self.assertEqual(started_args[1], ["--tab", "conversations"])

        # Argparse default=None for ceo/agent/panel/resume when --model is omitted
        for argv, target_fn, expected_model in (
            (["agentic", "panel"], "cmd_panel", None),
            (["agentic", "panel", "--model", "auto"], "cmd_panel", "auto"),
            (["agentic", "ceo"], "cmd_panel", None),
            (["agentic", "ceo", "--model", "auto"], "cmd_panel", "auto"),
            (["agentic", "agent", "dev-builder"], "cmd_panel", None),
            (["agentic", "resume", "11111111-1111-1111-1111-111111111111"], "cmd_panel", None),
        ):
            with (
                patch.object(sys, "argv", argv),
                patch.object(cli_mod, target_fn, return_value=0) as mock_fn,
            ):
                rc = cli_mod.main()
            self.assertEqual(rc, 0)
            self.assertEqual(mock_fn.call_args.kwargs.get("model"), expected_model, f"argv={argv}")

    def test_telemetry_enrichment_dominant_model_and_waybar(self) -> None:
        now = time.time()
        fake_quota = {
            "ok": True,
            "updated_at": now,
            "gemini": {"five_hour_remaining_pct": 80.0, "five_hour_reset_in": "2h30", "weekly_remaining_pct": 70.0, "weekly_reset_in": "3j12h"},
            "third_party": {"five_hour_remaining_pct": 40.0, "five_hour_reset_in": "2h30", "weekly_remaining_pct": 90.0, "weekly_reset_in": "5j00h"},
        }
        # Fixed catalog: the result must not depend on the models cached on this machine
        catalog = model_router.parse_agy_models_output("\n".join([
            "gemini-helium-high\tGemini Helium (High)",
            "gemini-helium-low\tGemini Helium (Low)",
        ]))
        with (
            patch.object(telemetry, "get_cached_quota", return_value=fake_quota),
            patch.object(model_router, "get_cached_models", return_value=catalog),
        ):
            enriched = telemetry._enrich_usage_quota_and_pace({"subagent_calls": 2})
        self.assertEqual(enriched["third_party_5h_pace"]["pace"], "warn")
        self.assertEqual(enriched["third_party_7d_pace"]["pace"], "ok")
        self.assertTrue(enriched["routing"]["available"])
        self.assertEqual(enriched["routing"]["recommended_model"], "gemini-helium-high")

        with tempfile.TemporaryDirectory() as tmp:
            tpath = Path(tmp)
            tdir = tpath / "sess-dom" / ".system_generated" / "logs"
            tdir.mkdir(parents=True)
            lines = [
                {"type": "PLANNER_RESPONSE", "model": "claude-opus-5-5-high", "input_tokens": 50000, "cache_read_tokens": 0, "output_tokens": 2000, "created_at": "2026-12-20T09:00:00Z"},
                {"type": "PLANNER_RESPONSE", "model": "gemini-helium-low", "input_tokens": 1000, "cache_read_tokens": 0, "output_tokens": 100, "created_at": "2026-12-20T09:05:00Z"},
            ]
            (tdir / "transcript.jsonl").write_text("\n".join(json.dumps(x) for x in lines) + "\n", encoding="utf-8")
            with patch.object(telemetry, "get_cached_quota", return_value=fake_quota):
                summary = telemetry.collect_usage_summary(brain_dir=tpath, use_cache=False)
            top = summary["top_sessions"][0]
            self.assertEqual(top["model"], "claude-opus-5-5-high")
            self.assertEqual(top["last_model"], "gemini-helium-low")

            snap = {
                "active_conversation_count": 0,
                "conversation_count": 1,
                "heavy_count": 0,
                "total_size_mb": 1.0,
                "demo_mode": False,
                "active_agent_count": 0,
                "agents": {"ceo": {}},
                "context": {"total_prompt_tokens": 1000, "cache_hit_pct": 50.0, "health_label": "Optimal"},
                "usage": enriched,
            }
            with patch.object(telemetry, "WAYBAR_CACHE_PATH", tpath / "waybar_cache.json"):
                wb = telemetry.write_waybar_cache(snap)
            self.assertIn("Quotas Claude/GPT : 5h 40% (Tendu", wb["tooltip"])
            self.assertIn("Routage auto : Gemini · Helium H (3P dispo)", wb["tooltip"])

            # Non-finite third-party percentages in write_waybar_cache render as n/a without pace suffix
            snap_bad = {
                **snap,
                "usage": {
                    **enriched,
                    "quota": {
                        "ok": True,
                        "gemini": {"five_hour_remaining_pct": float("nan"), "weekly_remaining_pct": 70.0},
                        "third_party": {"five_hour_remaining_pct": float("inf"), "weekly_remaining_pct": True},
                    },
                },
            }
            with patch.object(telemetry, "WAYBAR_CACHE_PATH", tpath / "waybar_cache_bad.json"):
                wb_bad = telemetry.write_waybar_cache(snap_bad)
            self.assertIn("Quotas Gemini : 5h n/a  •  7j 70%", wb_bad["tooltip"])
            self.assertIn("Quotas Claude/GPT : 5h n/a  •  7j n/a", wb_bad["tooltip"])
            self.assertNotIn("nan%", wb_bad["tooltip"])
            self.assertNotIn("inf%", wb_bad["tooltip"])


if __name__ == "__main__":
    unittest.main()
