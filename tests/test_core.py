"""Unit tests for AGY OpenSpace HQ core modules and roster integrity."""

from __future__ import annotations

import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from core import chat_client, telemetry, titles  # noqa: E402

_TITLES_TMP: tempfile.TemporaryDirectory | None = None
_TITLES_ORIG_PATH = titles.TITLES_PATH


def setUpModule() -> None:
    """Never touch the real ~/.local/state/agentic/titles.json from in-process tests."""
    global _TITLES_TMP
    _TITLES_TMP = tempfile.TemporaryDirectory()
    titles.TITLES_PATH = Path(_TITLES_TMP.name) / "agentic" / "titles.json"


def tearDownModule() -> None:
    titles.TITLES_PATH = _TITLES_ORIG_PATH
    if _TITLES_TMP is not None:
        _TITLES_TMP.cleanup()


class TestRosterAndAgents(unittest.TestCase):
    def test_roster_matches_agent_files(self) -> None:
        roster = telemetry.load_roster()
        room_ids = {r["id"] for r in roster["rooms"]}
        agent_ids = {a["id"] for a in roster["agents"]}
        self.assertGreaterEqual(len(room_ids), 7)
        self.assertIn("usage_obs", room_ids)
        self.assertNotIn("lounge", room_ids)
        self.assertEqual(len(agent_ids), 14)
        self.assertIn("usage-auditor", agent_ids)
        self.assertIn("model-router", agent_ids)
        self.assertNotIn("librarian-ux", agent_ids)
        for agent in roster["agents"]:
            self.assertIn(agent["room"], room_ids)
            md_path = ROOT / "agents" / f"{agent['id']}.md"
            self.assertTrue(md_path.is_file(), f"Missing agent markdown: {md_path}")
            head = md_path.read_text(encoding="utf-8").splitlines()[:10]
            self.assertEqual(head[0], "---")
            self.assertTrue(any(line == f"name: {agent['id']}" for line in head))
        for link in roster["links"]:
            self.assertIn(link["from"], agent_ids)
            self.assertIn(link["to"], agent_ids)

    def test_hierarchy_and_autonomy(self) -> None:
        roster = telemetry.load_roster()
        agent_ids = {a["id"] for a in roster["agents"]}
        for agent in roster["agents"]:
            self.assertTrue(agent.get("autonomous"))
            sup = agent.get("reports_to")
            self.assertTrue(sup == "utilisateur" or sup in agent_ids)
            for sub in agent.get("delegates_to", []):
                self.assertIn(sub, agent_ids)
            md_txt = (ROOT / "agents" / f"{agent['id']}.md").read_text(encoding="utf-8")
            self.assertIn("## Autonomie hiérarchique", md_txt)
            if agent.get("delegates_to"):
                self.assertIn("invoke_subagent", md_txt)


class TestTelemetryHelpers(unittest.TestCase):
    def test_infer_agent_from_tool(self) -> None:
        ag, kind, _ = telemetry.infer_agent_from_tool("invoke_subagent", {"Role": "Devil Advocate", "TypeName": "research"})
        self.assertEqual(ag, "devil-advocate")
        self.assertEqual(kind, "dispatch")

        ag_ui, _, _ = telemetry.infer_agent_from_tool("write_file", {"Path": "/home/user/.config/waybar/style.css"})
        self.assertEqual(ag_ui, "dev-ui")

        ag_ops, _, _ = telemetry.infer_agent_from_tool("edit_file", {"Path": "/home/user/.config/hypr/hyprland.lua"})
        self.assertEqual(ag_ops, "dev-ops")

        ag_qa, _, _ = telemetry.infer_agent_from_tool("run_command", {"CommandLine": "python3 -m unittest"})
        self.assertEqual(ag_qa, "qa-verifier")

        ag_ctx, _, _ = telemetry.infer_agent_from_tool("run_command", {"CommandLine": "agy conversations compact --dry-run"})
        self.assertEqual(ag_ctx, "context-optimizer")

        ag_usage, _, _ = telemetry.infer_agent_from_tool("invoke_subagent", {"Role": "Usage Auditor", "TypeName": "usage-auditor"})
        self.assertEqual(ag_usage, "usage-auditor")

        ag_router, _, _ = telemetry.infer_agent_from_tool("invoke_subagent", {"Role": "Routage modèles", "TypeName": "model-router"})
        self.assertEqual(ag_router, "model-router")

    def test_parse_transcript_metrics(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tfile = Path(tmp) / "transcript.jsonl"
            lines = [
                {"step_index": 0, "type": "USER_INPUT", "created_at": "2026-12-20T09:00:00Z"},
                {
                    "step_index": 1,
                    "type": "PLANNER_RESPONSE",
                    "model": "gemini-helium-xhigh",
                    "input_tokens": 20000,
                    "cache_read_tokens": 80000,
                    "output_tokens": 500,
                    "created_at": "2026-12-20T09:00:10Z",
                },
            ]
            tfile.write_text("\n".join(json.dumps(x) for x in lines) + "\n", encoding="utf-8")
            m = telemetry.parse_transcript_metrics("fake-id", tfile)
            self.assertTrue(m["exists"])
            self.assertEqual(m["input_tokens"], 20000)
            self.assertEqual(m["cache_read_tokens"], 80000)
            self.assertEqual(m["cache_hit_pct"], 80.0)
            self.assertEqual(m["output_tokens"], 500)
            self.assertEqual(m["health"], "warm")

    def test_collect_usage_summary(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tdir = Path(tmp) / "sess-1" / ".system_generated" / "logs"
            tdir.mkdir(parents=True)
            lines = [
                {
                    "step_index": 1,
                    "type": "PLANNER_RESPONSE",
                    "model": "gemini-helium-xhigh",
                    "input_tokens": 10000,
                    "cache_read_tokens": 30000,
                    "output_tokens": 800,
                    "tool_calls": [{"name": "read_file"}, {"name": "run_command"}],
                    "created_at": "2026-12-20T09:00:00Z",
                },
                {
                    "step_index": 2,
                    "type": "PLANNER_RESPONSE",
                    "model": "gemini-flash",
                    "input_tokens": 5000,
                    "cache_read_tokens": 15000,
                    "output_tokens": 200,
                    "tool_calls": [{"name": "send_message"}],
                    "created_at": "2026-12-20T09:05:00Z",
                },
            ]
            (tdir / "transcript.jsonl").write_text("\n".join(json.dumps(x) for x in lines) + "\n", encoding="utf-8")
            u = telemetry.collect_usage_summary(brain_dir=Path(tmp), use_cache=False)
            self.assertEqual(u["sessions_scanned"], 1)
            self.assertEqual(u["total_calls"], 2)
            self.assertEqual(u["total_tool_calls"], 3)
            self.assertEqual(u["total_input_tokens"], 15000)
            self.assertEqual(u["total_cache_read_tokens"], 45000)
            self.assertEqual(u["total_output_tokens"], 1000)
            self.assertEqual(u["cache_hit_pct"], 75.0)
            self.assertEqual(u["level"], "frugal")
            self.assertEqual(set(u["by_model"].keys()), {"gemini-helium-xhigh", "gemini-flash"})
            self.assertEqual(u["roster_models"]["flash_lite"], 2)

    def test_parse_agy_usage_json_and_countdown(self) -> None:
        raw = json.dumps({
            "status": "SUCCESS",
            "command": {
                "name": "usage",
                "data": {
                    "groups": [
                        {
                            "name": "Gemini Models",
                            "buckets": [
                                {"window": "weekly", "remaining_fraction": 0.875, "reset_time": "2026-12-27T12:00:00Z"},
                                {"window": "5h", "remaining_fraction": 0.62, "reset_time": "2026-12-20T16:30:00Z"},
                            ],
                        },
                        {
                            "name": "Claude and GPT models",
                            "buckets": [
                                {"window": "weekly", "remaining_fraction": 1.0},
                                {"window": "5h", "remaining_fraction": 0.95},
                            ],
                        },
                    ]
                },
            },
        })
        now_ts = telemetry.parse_iso_timestamp("2026-12-20T12:00:00Z")
        parsed = telemetry.parse_agy_usage_json(raw, now=now_ts)
        self.assertTrue(parsed["ok"])
        self.assertEqual(parsed["gemini"]["weekly_remaining_pct"], 87.5)
        self.assertEqual(parsed["gemini"]["weekly_reset_in"], "7j00h")
        self.assertEqual(parsed["gemini"]["five_hour_remaining_pct"], 62.0)
        self.assertEqual(parsed["gemini"]["five_hour_reset_in"], "4h30")
        self.assertEqual(parsed["third_party"]["weekly_remaining_pct"], 100.0)
        self.assertEqual(parsed["third_party"]["five_hour_remaining_pct"], 95.0)
        self.assertFalse(telemetry.parse_agy_usage_json("not json")["ok"])

    def test_parse_compact_counts_and_hybrid_thresholds(self) -> None:
        self.assertEqual(telemetry._parse_compact_counts("Compacted 2 conversation(s). Skipped 1 active."), (2, 1))
        self.assertEqual(telemetry._parse_compact_counts("No conversations matched."), (0, 0))
        self.assertEqual(telemetry.HEAVY_SIZE_MB, 8.0)
        self.assertEqual(telemetry.HEAVY_TOKENS, 120_000)

    def test_context_health_buckets(self) -> None:
        self.assertEqual(telemetry.context_health_bucket(40_000, 1.0)[0], "optimal")
        self.assertEqual(telemetry.context_health_bucket(120_000, 2.0)[0], "warm")
        self.assertEqual(telemetry.context_health_bucket(220_000, 2.0)[0], "heavy")
        self.assertEqual(telemetry.context_health_bucket(340_000, 2.0)[0], "critical")

    def test_hook_contract_fail_open(self) -> None:
        proc = subprocess.run(
            [sys.executable, str(ROOT / "core" / "hook_handler.py")],
            input="{malformed json",
            text=True,
            capture_output=True,
            timeout=5,
        )
        self.assertEqual(proc.returncode, 0)
        self.assertEqual(json.loads(proc.stdout.strip()), {})

    def test_waybar_status_json(self) -> None:
        import os

        with tempfile.TemporaryDirectory() as tmp:
            env = dict(os.environ)
            env["XDG_RUNTIME_DIR"] = tmp
            env["XDG_STATE_HOME"] = str(Path(tmp) / "state")
            env["HOME"] = tmp
            env["ANTIGRAVITY_APP_DATA_DIR"] = str(Path(tmp) / "appdata")
            proc = subprocess.run(
                [sys.executable, str(ROOT / "ui" / "waybar_status.py")],
                env=env,
                text=True,
                capture_output=True,
                timeout=5,
            )
        self.assertEqual(proc.returncode, 0)
        payload = json.loads(proc.stdout.strip())
        self.assertIn("text", payload)
        self.assertIn("tooltip", payload)
        self.assertIn("class", payload)

    def test_focus_hyprland_window_validation_and_fallback(self) -> None:
        from unittest.mock import MagicMock, patch

        with patch("core.telemetry.subprocess.run") as mrun:
            self.assertFalse(telemetry._focus_hyprland_window("not-an-address; rm -rf /"))
            mrun.assert_not_called()

        ok_proc = MagicMock(returncode=0, stdout="ok", stderr="")
        with patch("core.telemetry.subprocess.run", return_value=ok_proc) as mrun:
            self.assertTrue(telemetry._focus_hyprland_window("0x55a1b2c3"))
            self.assertEqual(mrun.call_count, 1)
            self.assertEqual(mrun.call_args[0][0], ["hyprctl", "dispatch", "focuswindow", "address:0x55a1b2c3"])

        err_proc = MagicMock(returncode=0, stdout="Unknown dispatcher", stderr="")
        with patch("core.telemetry.subprocess.run", side_effect=[err_proc, ok_proc]) as mrun:
            self.assertTrue(telemetry._focus_hyprland_window("0x55a1b2c3"))
            self.assertEqual(mrun.call_count, 2)
            self.assertEqual(mrun.call_args_list[1][0][0], ["hyprctl", "dispatch", 'hl.dsp.focus({address="0x55a1b2c3"})'])

        nf_proc = MagicMock(returncode=0, stdout="Window not found", stderr="")
        with patch("core.telemetry.subprocess.run", side_effect=[nf_proc, nf_proc]):
            self.assertFalse(telemetry._focus_hyprland_window("0x55a1b2c3"))


class TestChatClient(unittest.TestCase):
    def test_extract_user_text(self) -> None:
        raw = "<USER_REQUEST>\nBonjour Aria\n</USER_REQUEST>\n<ADDITIONAL_METADATA>ignored</ADDITIONAL_METADATA>"
        self.assertEqual(chat_client.extract_user_text(raw), "Bonjour Aria")
        self.assertEqual(chat_client.extract_user_text("Simple text"), "Simple text")

    def test_build_agy_command(self) -> None:
        cmd_new = chat_client.build_agy_command("Salut", agent_id="ceo")
        self.assertEqual(cmd_new, ["agy", "--agent", "ceo", "-p", "Salut", "--output-format", "stream-json"])
        cid = "11111111-2222-3333-4444-555555555555"
        cmd_res = chat_client.build_agy_command("Suite", agent_id="ceo", conv_id=cid)
        self.assertEqual(cmd_res, ["agy", "--resume", cid, "-p", "Suite", "--output-format", "stream-json"])
        cmd_eff = chat_client.build_agy_command("Quick", agent_id="ceo", effort="low")
        self.assertEqual(cmd_eff, ["agy", "--agent", "ceo", "--effort", "low", "-p", "Quick", "--output-format", "stream-json"])
        seed = chat_client.build_handoff_seed_prompt("- Objectif: test", cid)
        self.assertIn(cid[:8], seed)
        self.assertIn("- Objectif: test", seed)

    def test_handoff_prompt_and_build_handoff_title(self) -> None:
        self.assertIn("Titre court", chat_client.HANDOFF_PROMPT)
        sheet = "- **Titre court** : OpenSpace HQ — Auto handoff\n- **Objectif** : Ignoré ici"
        self.assertEqual(chat_client.build_handoff_title(sheet), "OpenSpace HQ — Auto handoff")
        noisy = '- Titre court : `"OpenSpace HQ — Titres & /compact"`…\n- **Objectif** : autre'
        self.assertEqual(chat_client.build_handoff_title(noisy), "OpenSpace HQ — Titres & /compact")

        self.assertEqual(
            chat_client.build_handoff_title(
                "- **Titre court** : Autre titre\n- **Objectif** : Ignoré",
                source_title="Mon Titre",
                source_is_custom=True,
                preserve_custom_exact=False,
            ),
            "Mon Titre (suite)",
        )
        self.assertEqual(
            chat_client.build_handoff_title(
                "- **Titre court** : Autre titre\n- **Objectif** : Ignoré",
                source_title="Mon Titre (suite 2)",
                source_is_custom=True,
                preserve_custom_exact=True,
            ),
            "Mon Titre (suite 2)",
        )
        self.assertEqual(
            chat_client.build_handoff_title(
                "- **Titre court** : Autre titre",
                source_title='`Projet` "Alpha" *v2* _core_ ...',
                source_is_custom=True,
                preserve_custom_exact=True,
            ),
            '`Projet` "Alpha" *v2* _core_ ...',
        )
        self.assertEqual(
            chat_client.build_handoff_title(
                "- **Titre court** : Autre titre",
                source_title="Session auto",
                source_is_custom=False,
                preserve_custom_exact=True,
            ),
            "Autre titre",
        )
        long_exact = chat_client.build_handoff_title(
            "- **Titre court** : Autre titre",
            source_title="Mot " * 30,
            source_is_custom=True,
            preserve_custom_exact=True,
        )
        self.assertLessEqual(len(long_exact), telemetry.MAX_TITLE_LEN)
        self.assertGreaterEqual(len(long_exact), 4)
        self.assertFalse(long_exact.endswith("(suite)"))
        self.assertEqual(
            chat_client.build_handoff_title(
                "- **Titre court** : Titre de fiche",
                source_title="[masqué]",
                source_is_custom=True,
                preserve_custom_exact=True,
            ),
            "Titre de fiche",
        )

        self.assertEqual(
            chat_client.build_handoff_title(
                "- **Objectif** : Refaire le chat",
                source_title="Mon Projet (suite 2)",
                source_is_custom=True,
            ),
            "Mon Projet (suite)",
        )
        self.assertEqual(
            chat_client.build_handoff_title(
                "- **Objectif** : Corriger les titres auto\n- **Décisions** : garder minimal",
                source_title="Session brute",
                source_is_custom=False,
            ),
            "Corriger les titres auto",
        )
        long_title = "- **Titre court** : " + ("Mot " * 30)
        clamped = chat_client.build_handoff_title(long_title)
        self.assertLessEqual(len(clamped), telemetry.MAX_TITLE_LEN)
        self.assertGreaterEqual(len(clamped), 4)

        long_custom = chat_client.build_handoff_title("", source_title="A" * 100, source_is_custom=True)
        self.assertLessEqual(len(long_custom), telemetry.MAX_TITLE_LEN)
        self.assertTrue(long_custom.endswith(" (suite)"))

        self.assertEqual(chat_client.build_handoff_title("", source_title="Ancien onglet"), "Ancien onglet (suite)")
        self.assertEqual(chat_client.build_handoff_title(""), "Suite de session")
        self.assertEqual(
            chat_client.build_handoff_title("", source_title="[masqué]", source_is_custom=True),
            "Suite de session",
        )
        self.assertNotIn(
            "titre court",
            chat_client.build_handoff_title("- **Titre court** :\n", source_title="").lower(),
        )
        self.assertEqual(
            chat_client.build_handoff_title("- **Titre court** :\n", source_title=""),
            "Suite de session",
        )

    def test_can_delete_handoff_source(self) -> None:
        src = "11111111-2222-3333-4444-555555555555"
        new = "aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee"
        with tempfile.TemporaryDirectory() as tmp:
            cdir = Path(tmp)
            ok, msg = chat_client.can_delete_handoff_source(
                src, new, "SUCCESS", saw_result=True, conversations_dir=cdir
            )
            self.assertFalse(ok)
            self.assertIn("non enregistrée", msg)

            (cdir / f"{new}.db").write_bytes(b"")
            ok_empty, _ = chat_client.can_delete_handoff_source(
                src, new, "SUCCESS", saw_result=True, conversations_dir=cdir
            )
            self.assertFalse(ok_empty)

            (cdir / f"{new}.db").write_bytes(b"sqlite")
            # Default saw_result=False is strictly fail-closed
            ok_no_res, msg_no_res = chat_client.can_delete_handoff_source(
                src, new, "SUCCESS", conversations_dir=cdir
            )
            self.assertFalse(ok_no_res)
            self.assertIn("résultat absent", msg_no_res)

            ok_valid, msg_valid = chat_client.can_delete_handoff_source(
                src.upper(), new.upper(), "SUCCESS", saw_result=True, conversations_dir=cdir
            )
            self.assertTrue(ok_valid)
            self.assertEqual(msg_valid, "")

            (cdir / f"{new}.db").unlink()
            (cdir / f"{new}.db-wal").write_bytes(b"wal")
            ok_wal, _ = chat_client.can_delete_handoff_source(
                src, new, "SUCCESS", saw_result=True, conversations_dir=cdir
            )
            self.assertTrue(ok_wal)

            for bad_status, expected in [("CANCELLED", "interrompue"), ("ERROR", "échouée"), ("BUSY", "échouée")]:
                ok_s, msg_s = chat_client.can_delete_handoff_source(
                    src, new, bad_status, saw_result=True, conversations_dir=cdir
                )
                self.assertFalse(ok_s)
                self.assertIn(expected, msg_s)

            self.assertFalse(
                chat_client.can_delete_handoff_source(src, "", "SUCCESS", saw_result=True, conversations_dir=cdir)[0]
            )
            self.assertFalse(
                chat_client.can_delete_handoff_source("bad", new, "SUCCESS", saw_result=True, conversations_dir=cdir)[0]
            )
            self.assertFalse(
                chat_client.can_delete_handoff_source(src, src.upper(), "SUCCESS", saw_result=True, conversations_dir=cdir)[0]
            )
            self.assertFalse(
                chat_client.can_delete_handoff_source(
                    src, new, "SUCCESS", saw_result=True, source_running=True, conversations_dir=cdir
                )[0]
            )
            self.assertFalse(
                chat_client.can_delete_handoff_source(
                    src, new, "SUCCESS", saw_result=True, source_modified=True, conversations_dir=cdir
                )[0]
            )

            missing_dir = cdir / "missing"
            ok_miss, msg_miss = chat_client.can_delete_handoff_source(
                src, new, "SUCCESS", saw_result=True, conversations_dir=missing_dir
            )
            self.assertFalse(ok_miss)
            self.assertIn("introuvable", msg_miss)
            self.assertTrue(
                chat_client.can_delete_handoff_source(
                    src, new, "SUCCESS", saw_result=True, require_persisted=False, conversations_dir=missing_dir
                )[0]
            )

    def test_chat_session_last_saw_result_flag(self) -> None:
        import io
        from unittest.mock import MagicMock, patch

        sess = chat_client.AgyChatSession(cwd=ROOT)
        self.assertFalse(sess.last_saw_result)

        def _fake_popen(lines: list[str]) -> MagicMock:
            p = MagicMock()
            p.stdout = io.StringIO("\n".join(lines) + "\n")
            p.stderr = io.StringIO("")
            p.returncode = 0
            p.poll.return_value = 0
            p.wait.return_value = 0
            return p

        done_no_res: list[tuple[str, str, str]] = []
        with patch("core.chat_client.subprocess.Popen", return_value=_fake_popen(['{"event":"init","conversation_id":"aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee"}'])):
            sess._run_worker("hi", "ceo", None, "low", None, None, None, None, lambda s, e, c: done_no_res.append((s, e, c)))
        self.assertEqual(done_no_res[0][0], "SUCCESS")
        self.assertFalse(sess.last_saw_result)

        done_with_res: list[tuple[str, str, str]] = []
        with patch(
            "core.chat_client.subprocess.Popen",
            return_value=_fake_popen(['{"event":"result","result":{"conversation_id":"aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee","status":"SUCCESS"}}']),
        ):
            sess._run_worker("hi", "ceo", None, "low", None, None, None, None, lambda s, e, c: done_with_res.append((s, e, c)))
        self.assertEqual(done_with_res[0][0], "SUCCESS")
        self.assertTrue(sess.last_saw_result)

    def test_parse_stream_event(self) -> None:
        ev = chat_client.parse_stream_event('{"event":"init","conversation_id":"abc"}')
        self.assertIsNotNone(ev)
        self.assertEqual(ev["event"], "init")
        self.assertIsNone(chat_client.parse_stream_event("not json"))

    def test_markdown_to_pango_and_safety(self) -> None:
        sample = (
            "# Titre\n"
            "Texte **gras** et *italique* avec `code <tag>` & lien [notes](file:///home/user/notes.md).\n"
            "- élément A\n"
            "> citation\n"
            "---\n"
            "```python\n"
            "print(1 < 2 and '**not bold**')\n"
            "```\n"
            "[bad](javascript:alert(1))\n"
        )
        out = chat_client.markdown_to_pango(sample)
        self.assertIn("<b>gras</b>", out)
        self.assertIn("<i>italique</i>", out)
        self.assertIn("&lt;tag&gt;", out)
        self.assertIn("&amp;", out)
        self.assertIn('href="file:///home/user/notes.md"', out)
        self.assertIn("•</span> élément A", out)
        self.assertIn("print(1 &lt; 2 and &#x27;**not bold**&#x27;)", out.replace("'", "&#x27;"))
        self.assertNotIn('href="javascript:', out)
        # Validate Pango markup (GTK handles <a> natively on top of Pango)
        import re
        import gi
        gi.require_version("Pango", "1.0")
        from gi.repository import Pango
        probe = re.sub(r"</?a(?:\s+[^>]*)?>", "", out)
        ok, _attr, _plain, _acc = Pango.parse_markup(probe, -1, "\x00")
        self.assertTrue(ok)

    def test_attachments_roundtrip_and_uri_list(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            f = Path(tmp) / "ma capture.png"
            f.write_bytes(b"\x89PNGfake")
            parsed = chat_client.parse_uri_list(f"# comment\nfile://{tmp}/ma%20capture.png\nhttps://example.com/x\n")
            self.assertEqual(parsed, [f])
            atts = [{"path": str(f), "name": f.name, "kind": "image", "size": 8}]
            wire = chat_client.compose_prompt_with_attachments("Regarde ça", atts)
            self.assertIn(str(f), wire)
            body, names = chat_client.parse_user_attachments_from_prompt(wire)
            self.assertEqual(body, "Regarde ça")
            self.assertEqual(names, ["ma capture.png"])
            self.assertTrue(chat_client.is_safe_open_uri("file:///home/user/a.md"))
            self.assertTrue(chat_client.is_safe_open_uri("https://example.com"))
            self.assertFalse(chat_client.is_safe_open_uri("javascript:alert(1)"))

    def test_load_real_conversation_history(self) -> None:
        from unittest.mock import patch

        cid = "11111111-2222-3333-4444-555555555555"
        with tempfile.TemporaryDirectory() as tmp:
            tdir = Path(tmp) / cid / ".system_generated" / "logs"
            tdir.mkdir(parents=True)
            lines = [
                {"type": "USER_INPUT", "content": "<USER_REQUEST>\nBonjour Aria\n</USER_REQUEST>", "created_at": "2026-12-20T09:00:00Z"},
                {"type": "PLANNER_RESPONSE", "content": "Bonjour, comment puis-je aider ?", "created_at": "2026-12-20T09:00:05Z"},
            ]
            (tdir / "transcript.jsonl").write_text("\n".join(json.dumps(x) for x in lines) + "\n", encoding="utf-8")
            with patch.object(chat_client, "BRAIN_DIR", Path(tmp)):
                msgs = chat_client.load_conversation_history(cid, max_messages=10)
        self.assertGreater(len(msgs), 0)
        self.assertTrue(all("role" in m and "text" in m for m in msgs))

    def test_delete_conversation_detects_skipped(self) -> None:
        from unittest.mock import MagicMock, patch
        fake_proc = MagicMock(returncode=0, stdout="No conversations matched.\nSkipped 1 active conversation(s) currently open in another process.\n", stderr="")
        with patch("core.telemetry.subprocess.run", return_value=fake_proc):
            ok, msg = telemetry.delete_conversation("11111111-2222-3333-4444-555555555555")
        self.assertFalse(ok)
        self.assertIn("autre processus", msg)


class TestOpenSpaceIsoLayout(unittest.TestCase):
    def test_iso_module_is_pure_and_layout_valid(self) -> None:
        import ast
        from ui import openspace_iso

        iso_path = ROOT / "ui" / "openspace_iso.py"
        tree = ast.parse(iso_path.read_text(encoding="utf-8"))
        imported: set[str] = set()
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    imported.add(alias.name.split(".")[0])
            elif isinstance(node, ast.ImportFrom) and node.module:
                imported.add(node.module.split(".")[0])
        for forbidden in ("gi", "Gtk", "GLib", "Pango", "core"):
            self.assertNotIn(forbidden, imported)

        roster = telemetry.load_roster()
        self.assertEqual(openspace_iso.verify_layout(roster), [])
        self.assertEqual(len(openspace_iso.AGENT_ISO_POS), 14)
        self.assertEqual(len(roster["links"]), 16)

        # Every DemoSimulator SCRIPT pair also produces a finite curve
        import math
        from ui.openspace_scene import DemoSimulator
        for idx, (src, dst, _k, _l) in enumerate(DemoSimulator.SCRIPT):
            curve = openspace_iso.link_bezier(src, dst, idx)
            self.assertIsNotNone(curve, f"missing demo curve {src}->{dst}")
            assert curve is not None
            for px, py in curve:
                self.assertTrue(math.isfinite(px) and math.isfinite(py))

    def test_scene_render_smoke_and_hit_tests(self) -> None:
        import cairo
        from ui import openspace_iso
        from ui.openspace_scene import OpenSpaceScene

        roster = telemetry.load_roster()
        scene = OpenSpaceScene(roster)
        surf = cairo.ImageSurface(cairo.FORMAT_ARGB32, scene.width, scene.height)
        cr = cairo.Context(surf)
        snap = {
            "demo_mode": True,
            "active_agent_count": 3,
            "active_conversation_count": 1,
            "conversation_count": 5,
            "total_size_mb": 12.4,
            "heavy_count": 0,
            "agents": {"ceo": {"status": "working", "task": "Orchestration"}},
            "context": {
                "focus_title": "Session test",
                "input_tokens": 12000,
                "cache_read_tokens": 48000,
                "output_tokens": 900,
                "total_prompt_tokens": 60000,
                "ref_window": 250000,
                "cache_hit_pct": 80.0,
                "saturation_pct": 24.0,
                "health": "optimal",
                "health_label": "Optimal",
            },
            "usage": {
                "cache_hit_pct": 78.0,
                "last_7d_tokens": 150000,
                "quota": {
                    "gemini": {
                        "five_hour_remaining_pct": 72.0,
                        "five_hour_reset_in": "3h12",
                        "weekly_remaining_pct": 88.0,
                        "weekly_reset_in": "5j14h",
                    },
                    "third_party": {
                        "five_hour_remaining_pct": 95.0,
                        "weekly_remaining_pct": 100.0,
                    },
                },
            },
        }
        scene.render(cr, snap, 3.1)

        hit_ceo = scene.hit_test(956, 272)
        self.assertIsNotNone(hit_ceo)
        assert hit_ceo is not None
        self.assertEqual((hit_ceo["type"], hit_ceo["id"]), ("agent", "ceo"))

        hit_ctx = scene.hit_test(200, 1000)
        self.assertIsNotNone(hit_ctx)
        assert hit_ctx is not None
        self.assertEqual((hit_ctx["type"], hit_ctx["id"]), ("context_wall", "context"))

        hit_usage = scene.hit_test(1600, 1000)
        self.assertIsNotNone(hit_usage)
        assert hit_usage is not None
        self.assertEqual((hit_usage["type"], hit_usage["id"]), ("context_wall", "context"))

        self.assertTrue(openspace_iso.point_in_room_iso("ceo_office", 956, 272))
        self.assertFalse(openspace_iso.point_in_room_iso("ceo_office", 100, 100))

        self.assertTrue(len(scene.small_animated_boxes()) >= 4)
        for aid in openspace_iso.AGENT_ISO_POS:
            bx, by, bw, bh = scene.agent_dirty_rect(aid, True)
            self.assertGreater(bw, 100)
            self.assertGreater(bh, 100)
        hrect = scene.hover_dirty_rect(hit_ceo)
        self.assertIsNotNone(hrect)
        assert hrect is not None
        self.assertGreater(hrect[2], 150)

    def test_alpha_2560x1600_letterbox_1920x1080_and_packet_trail(self) -> None:
        import cairo
        from ui import openspace_iso
        from ui.openspace_scene import OpenSpaceScene

        roster = telemetry.load_roster()
        scene = OpenSpaceScene(roster)
        snap = {"demo_mode": False, "agents": {}, "context": {}, "usage": {}}

        # 1. alpha == 255 along bottom & right borders at 2560x1600 (scale = 4/3)
        w, h = 2560, 1600
        fit = min(w / scene.width, h / scene.height)
        s_hi = cairo.ImageSurface(cairo.FORMAT_ARGB32, w, h)
        cr_hi = cairo.Context(s_hi)
        cr_hi.set_source_rgba(0, 0, 0, 0)
        cr_hi.paint()
        cr_hi.scale(fit, fit)
        scene.render(cr_hi, snap, 1.0, pixel_scale=fit)
        s_hi.flush()
        buf = s_hi.get_data()
        stride = s_hi.get_stride()
        # Little-endian ARGB32 -> byte index +3 is alpha
        for x in range(0, w, 16):
            self.assertEqual(buf[(h - 1) * stride + x * 4 + 3], 255, f"bottom edge alpha < 255 at x={x}")
        for y in range(0, h, 16):
            self.assertEqual(buf[y * stride + (w - 1) * 4 + 3], 255, f"right edge alpha < 255 at y={y}")

        # 2. Letterbox preserved at 1920x1080 (OPERATOR_OVER never clears bars outside fitted scene)
        lw, lh = 1920, 1080
        lfit = min(lw / scene.width, lh / scene.height)
        ox = (lw - scene.width * lfit) / 2.0
        s_lb = cairo.ImageSurface(cairo.FORMAT_ARGB32, lw, lh)
        cr_lb = cairo.Context(s_lb)
        cr_lb.set_source_rgb(0.2, 0.4, 0.6)
        cr_lb.paint()
        cr_lb.save()
        cr_lb.translate(ox, 0.0)
        cr_lb.scale(lfit, lfit)
        scene.render(cr_lb, snap, 1.0, pixel_scale=lfit)
        cr_lb.restore()
        s_lb.flush()
        lbuf = s_lb.get_data()
        lstride = s_lb.get_stride()
        # Check left bar pixel (x=10, y=540) stayed exact (B=153, G=102, R=51, A=255)
        b, g, r, a = lbuf[540 * lstride + 10 * 4 : 540 * lstride + 10 * 4 + 4]
        self.assertEqual((r, g, b, a), (51, 102, 153, 255))

        # 3. packet_dirty_box covers full smoothstep trail on tall corridor links
        for idx, (src, dst) in enumerate([("ceo", "context-optimizer"), ("model-router", "ceo")]):
            for raw_p in (0.12, 0.35, 0.62, 0.88):
                pkt = {"from": src, "to": dst, "progress": raw_p, "label": "Test"}
                dbox = scene.packet_dirty_box(pkt, idx)
                self.assertIsNotNone(dbox)
                assert dbox is not None
                bx, by, bw, bh = dbox
                curve = openspace_iso.link_bezier(src, dst, idx)
                assert curve is not None
                p = raw_p * raw_p * (3.0 - 2.0 * raw_p)
                for step in range(6):
                    tx, ty = openspace_iso.eval_bezier(curve, max(0.0, p - step * 0.03))
                    self.assertTrue(bx <= tx <= bx + bw and by <= ty <= by + bh, f"{src}->{dst} trail outside box")

        # 4. Zero collisions of all 14x13 curves against ROOM_BADGES["review_arena"] and CONSOLE_RECTS
        ids = list(openspace_iso.AGENT_ISO_POS.keys())
        blocked = [("review_arena_badge", openspace_iso.ROOM_BADGES["review_arena"]), *openspace_iso.CONSOLE_RECTS.items()]
        collisions = []
        for s_id in ids:
            for d_id in ids:
                if s_id == d_id:
                    continue
                for idx in (0, 1):
                    curve = openspace_iso.link_bezier(s_id, d_id, idx)
                    assert curve is not None
                    for st in range(1, 32):
                        px, py = openspace_iso.eval_bezier(curve, st / 32.0)
                        for bname, (x1, y1, x2, y2) in blocked:
                            if x1 <= px <= x2 and y1 <= py <= y2:
                                collisions.append((s_id, d_id, idx, bname, round(px, 1), round(py, 1)))
                                break
        self.assertEqual(collisions, [], f"curve collisions: {collisions[:5]}")

    def test_coffee_break_lounge_logic_render_and_hit_test(self) -> None:
        import cairo
        from ui import openspace_iso
        from ui.openspace_scene import OpenSpaceScene

        now = 1_700_000_000.0
        # is_coffee_break decision table
        self.assertTrue(OpenSpaceScene.is_coffee_break({}, now=now))
        self.assertFalse(OpenSpaceScene.is_coffee_break({"demo_mode": True}, now=now))
        self.assertFalse(OpenSpaceScene.is_coffee_break({"active_conversation_count": 1}, now=now))
        self.assertTrue(
            OpenSpaceScene.is_coffee_break(
                {
                    "heavy_count": 2,
                    "active_agent_count": 1,
                    "agents": {"context-optimizer": {"status": "reviewing", "updated_at": 0}},
                },
                now=now,
            )
        )
        self.assertTrue(
            OpenSpaceScene.is_coffee_break(
                {
                    "heavy_count": 2,
                    "active_agent_count": 1,
                    "agents": {"context-optimizer": {"status": "reviewing", "updated_at": now - 300.0}},
                },
                now=now,
            )
        )
        self.assertFalse(
            OpenSpaceScene.is_coffee_break(
                {
                    "heavy_count": 2,
                    "active_agent_count": 1,
                    "agents": {"context-optimizer": {"status": "reviewing", "updated_at": now - 30.0}},
                },
                now=now,
            )
        )
        self.assertFalse(
            OpenSpaceScene.is_coffee_break({"agents": {"dev-ui": {"status": "working"}}}, now=now)
        )
        self.assertFalse(
            OpenSpaceScene.is_coffee_break({"packets": [{"ts": now - 1.2}]}, now=now)
        )
        self.assertTrue(
            OpenSpaceScene.is_coffee_break({"packets": [{"ts": now - 3.5}]}, now=now)
        )
        self.assertFalse(OpenSpaceScene.is_coffee_break({"active_agent_count": 1}, now=now))
        # Robust timestamp & counter parsing (ISO-8601, NaN/inf/future, malformed strings)
        from datetime import datetime, timezone
        iso_fresh = datetime.fromtimestamp(now - 30.0, tz=timezone.utc).isoformat().replace("+00:00", "Z")
        self.assertFalse(
            OpenSpaceScene.is_coffee_break(
                {"heavy_count": 2, "agents": {"context-optimizer": {"status": "reviewing", "updated_at": iso_fresh}}},
                now=now,
            )
        )
        for bad_upd in (float("nan"), float("inf"), now + 60.0):
            self.assertTrue(
                OpenSpaceScene.is_coffee_break(
                    {"heavy_count": 2, "agents": {"context-optimizer": {"status": "reviewing", "updated_at": bad_upd}}},
                    now=now,
                )
            )
        self.assertTrue(
            OpenSpaceScene.is_coffee_break(
                {"active_conversation_count": "bad", "heavy_count": "bad", "active_agent_count": "bad"},
                now=now,
            )
        )
        self.assertTrue(OpenSpaceScene.is_coffee_break({"packets": [{"ts": "bad"}]}, now=now))

        # verify_layout covers LOUNGE_AGENT_POS and lounge bounds/collisions
        roster = telemetry.load_roster()
        self.assertEqual(len(openspace_iso.LOUNGE_AGENT_POS), 14)
        self.assertEqual(openspace_iso.verify_layout(roster), [])

        # Render in coffee break mode -> alpha == 255 on edges, lounge hit-tests & tooltip bounds
        scene = OpenSpaceScene(roster)
        self.assertEqual(scene.lounge_dirty_rect(), openspace_iso.LOUNGE_DIRTY_RECT)
        surf = cairo.ImageSurface(cairo.FORMAT_ARGB32, scene.width, scene.height)
        cr = cairo.Context(surf)
        cr.set_source_rgba(0, 0, 0, 0)
        cr.paint()
        idle_snap = {
            "demo_mode": False,
            "heavy_count": 2,
            "active_agent_count": 1,
            "active_conversation_count": 0,
            "agents": {"context-optimizer": {"status": "reviewing", "updated_at": 0}},
            "context": {},
            "usage": {},
        }
        scene.render(cr, idle_snap, 2.4, hovered={"type": "agent", "id": "dev-builder"})
        surf.flush()
        buf = surf.get_data()
        stride = surf.get_stride()
        for x in range(0, scene.width, 32):
            self.assertEqual(buf[(scene.height - 1) * stride + x * 4 + 3], 255)
        for y in range(0, scene.height, 32):
            self.assertEqual(buf[y * stride + (scene.width - 1) * 4 + 3], 255)

        for aid in ("ceo", "dev-builder", "qa-verifier"):
            lx, ly = openspace_iso.LOUNGE_AGENT_POS[aid]
            hit = scene.hit_test(lx, ly - 18.0)
            self.assertIsNotNone(hit, f"missing lounge hit for {aid}")
            assert hit is not None
            self.assertEqual((hit["type"], hit["id"]), ("agent", aid))

        tx, _ty, _tw, _th = scene._tooltip_rect("dev-builder")
        self.assertGreaterEqual(tx, 24.0)
        hrect = scene.hover_dirty_rect({"type": "agent", "id": "dev-builder"})
        self.assertIsNotNone(hrect)

        # Back to demo mode -> desk hit-test still intact
        scene.render(cr, {"demo_mode": True, "agents": {}, "context": {}, "usage": {}}, 1.0)
        hit_ceo = scene.hit_test(956, 272)
        self.assertIsNotNone(hit_ceo)
        assert hit_ceo is not None
        self.assertEqual((hit_ceo["type"], hit_ceo["id"]), ("agent", "ceo"))




class TestIssue1Fixes(unittest.TestCase):
    def test_multiprocess_state_and_events_concurrency(self) -> None:
        import os
        from core import hook_fast

        workers = 6
        iters = 35
        with tempfile.TemporaryDirectory() as tmp:
            env = dict(os.environ)
            env["XDG_RUNTIME_DIR"] = tmp
            env["HOME"] = tmp

            worker_code = (
                "import sys\n"
                "from pathlib import Path\n"
                "sys.path.insert(0, sys.argv[1])\n"
                "from core import hook_fast\n"
                "wid = sys.argv[2]\n"
                "iters = int(sys.argv[3])\n"
                "pad = 'x' * 720\n"
                "for i in range(iters):\n"
                "    def _mut(st, i=i):\n"
                "        st.setdefault('sessions', {})[f'w-{wid}'] = {'iter': i}\n"
                "    hook_fast.update_state(_mut)\n"
                "    hook_fast.append_event({'kind': 'tool', 'from': 'ceo', 'to': 'dev-builder', 'label': f'{wid}-{i}:{pad}'})\n"
            )
            procs = [
                subprocess.Popen(
                    [sys.executable, "-c", worker_code, str(ROOT), str(w), str(iters)],
                    env=env,
                    stdout=subprocess.PIPE,
                    stderr=subprocess.PIPE,
                    text=True,
                )
                for w in range(workers)
            ]
            for proc in procs:
                out, err = proc.communicate(timeout=20)
                self.assertEqual(proc.returncode, 0, f"worker failed: {err or out}")

            rdir = Path(tmp) / "agentic"
            state_path = rdir / "state.json"
            events_path = rdir / "events.jsonl"
            self.assertTrue(state_path.is_file())
            self.assertTrue(events_path.is_file())

            state = json.loads(state_path.read_text(encoding="utf-8"))
            self.assertIsInstance(state, dict)
            self.assertIn("sessions", state)

            raw_lines = [ln for ln in events_path.read_text(encoding="utf-8").splitlines() if ln.strip()]
            self.assertGreater(len(raw_lines), 0)
            self.assertLessEqual(len(raw_lines), hook_fast.MAX_EVENTS)
            for idx, ln in enumerate(raw_lines):
                obj = json.loads(ln)
                self.assertIsInstance(obj, dict, f"corrupt line {idx}")

    def test_hook_fast_ast_isolation_and_post_invocation_latency(self) -> None:
        import ast
        import os
        import time

        hook_fast_path = ROOT / "core" / "hook_fast.py"
        tree = ast.parse(hook_fast_path.read_text(encoding="utf-8"))
        top_imports: set[str] = set()
        full_imports: set[str] = set()
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    full_imports.add(alias.name)
                    top_imports.add(alias.name.split(".")[0])
            elif isinstance(node, ast.ImportFrom):
                mod = node.module or ""
                if mod:
                    full_imports.add(mod)
                    top_imports.add(mod.split(".")[0])
                    for alias in node.names:
                        full_imports.add(f"{mod}.{alias.name}")

        for forbidden in ("sqlite3", "subprocess", "urllib"):
            self.assertNotIn(forbidden, top_imports)
        self.assertNotIn("core.telemetry", full_imports)

        with tempfile.TemporaryDirectory() as tmp:
            env = dict(os.environ)
            env["XDG_RUNTIME_DIR"] = tmp
            env["HOME"] = tmp
            payload = json.dumps({
                "hookEventName": "PostInvocation",
                "conversationId": "11111111-2222-3333-4444-555555555555",
                "invocationNum": 2,
                "modelName": "gemini-flash",
            })
            latencies_ms: list[float] = []
            for _ in range(8):
                t0 = time.perf_counter()
                proc = subprocess.run(
                    [sys.executable, str(ROOT / "core" / "hook_handler.py")],
                    input=payload,
                    env=env,
                    text=True,
                    capture_output=True,
                    timeout=5,
                )
                latencies_ms.append((time.perf_counter() - t0) * 1000.0)
                self.assertEqual(proc.returncode, 0)
                self.assertEqual(json.loads(proc.stdout.strip()), {})
            mean_ms = sum(latencies_ms) / len(latencies_ms)
            print(f"\n[QA] hook_handler PostInvocation mean latency: {mean_ms:.1f} ms (n={len(latencies_ms)})")
            self.assertLess(mean_ms, 500.0)

    def test_post_invocation_and_real_vs_inferred_sources(self) -> None:
        from unittest.mock import patch
        from core import hook_fast, hook_handler

        ag_real, k_real, _lbl, src_real = hook_fast.route_tool_to_agent(
            "invoke_subagent", {"Role": "Devil Advocate", "TypeName": "research"}
        )
        self.assertEqual((ag_real, k_real, src_real), ("devil-advocate", "dispatch", "real"))

        ag_type, _, _, src_type = hook_fast.route_tool_to_agent(
            "invoke_subagent", {"TypeName": "qa-verifier"}
        )
        self.assertEqual((ag_type, src_type), ("qa-verifier", "real"))

        ag_heur, _, _, src_heur = hook_fast.route_tool_to_agent(
            "write_file", {"Path": "/tmp/app/main.py"}
        )
        self.assertEqual((ag_heur, src_heur), ("dev-builder", "inferred"))

        ag_fallback, _, _, src_fallback = hook_fast.route_tool_to_agent(
            "invoke_subagent", {"Role": "CustomUnknown", "Prompt": "check css"}
        )
        self.assertEqual(src_fallback, "inferred")
        self.assertTrue(ag_fallback)

        with tempfile.TemporaryDirectory() as tmp:
            rdir = Path(tmp) / "agentic"
            with patch.multiple(
                hook_fast,
                RUNTIME_DIR=rdir,
                STATE_PATH=rdir / "state.json",
                EVENTS_PATH=rdir / "events.jsonl",
                LOCK_PATH=rdir / "state.lock",
            ):
                res_post = hook_handler.handle_payload({
                    "hookEventName": "PostInvocation",
                    "conversationId": "11111111-2222-3333-4444-555555555555",
                    "invocationNum": 1,
                    "modelName": "gemini-flash",
                })
                self.assertEqual(res_post, {})
                st = hook_fast.load_state()
                self.assertEqual(st["agents"]["ceo"]["source"], "inferred")
                self.assertEqual(st["last_event"]["source"], "inferred")

                hook_handler.handle_payload({
                    "hookEventName": "PreToolUse",
                    "conversationId": "11111111-2222-3333-4444-555555555555",
                    "toolCall": {"name": "invoke_subagent", "args": {"Role": "Systems Architect"}},
                })
                st = hook_fast.load_state()
                self.assertEqual(st["agents"]["systems-architect"]["source"], "real")
                self.assertEqual(st["last_event"]["source"], "real")

                hook_handler.handle_payload({
                    "hookEventName": "PreToolUse",
                    "conversationId": "11111111-2222-3333-4444-555555555555",
                    "toolCall": {"name": "read_file", "args": {"Path": "/tmp/demo.py"}},
                })
                st = hook_fast.load_state()
                self.assertEqual(st["agents"]["scout-researcher"]["source"], "inferred")
                self.assertEqual(st["last_event"]["source"], "inferred")

                events = [json.loads(x) for x in (rdir / "events.jsonl").read_text(encoding="utf-8").splitlines() if x.strip()]
                self.assertEqual([e["source"] for e in events], ["inferred", "real", "inferred"])

    def test_privacy_mode_and_auto_compact_default(self) -> None:
        import sqlite3
        from unittest.mock import patch
        from core import hook_fast, hook_handler

        self.assertIs(hook_fast._default_state()["auto_compact"], False)
        self.assertIs(telemetry._default_state()["auto_compact"], False)
        self.assertIs(hook_fast._default_state()["privacy_mode"], False)

        _, _, lbl_w, _ = hook_fast.route_tool_to_agent("write_file", {"Path": "/secret/dir/creds.py"}, privacy_mode=True)
        self.assertNotIn("creds.py", lbl_w)
        self.assertNotIn("secret", lbl_w)
        _, _, lbl_r, _ = hook_fast.route_tool_to_agent("read_file", {"Path": "/home/alice/private.txt"}, privacy_mode=True)
        self.assertNotIn("private.txt", lbl_r)
        _, _, lbl_c, _ = hook_fast.route_tool_to_agent("run_command", {"CommandLine": "cat /etc/passwd", "toolSummary": "secret dump"}, privacy_mode=True)
        self.assertNotIn("secret", lbl_c)
        self.assertNotIn("passwd", lbl_c)
        _, _, lbl_s, _ = hook_fast.route_tool_to_agent("search_web", {"query": "confidential query"}, privacy_mode=True)
        self.assertNotIn("confidential", lbl_s)

        with tempfile.TemporaryDirectory() as tmp:
            tpath = Path(tmp)
            rdir = tpath / "agentic"
            db_path = tpath / "conversation_summaries.db"
            conn = sqlite3.connect(db_path)
            conn.execute(
                "CREATE TABLE conversation_summaries ("
                "conversation_id TEXT, title TEXT, preview TEXT, step_count INTEGER, "
                "last_modified_time TEXT, status TEXT, agent_name TEXT, "
                "parent_conversation_id TEXT, not_fully_idle INTEGER, killed INTEGER)"
            )
            cid = "11111111-2222-3333-4444-555555555555"
            conn.execute(
                "INSERT INTO conversation_summaries VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (cid, "Secret Title /home/alice", "Secret Preview", 5, "2026-12-20T10:00:00Z", "IDLE", "ceo", "", 0, 0),
            )
            conn.commit()
            conn.close()

            with patch.multiple(
                hook_fast,
                RUNTIME_DIR=rdir,
                STATE_PATH=rdir / "state.json",
                EVENTS_PATH=rdir / "events.jsonl",
                LOCK_PATH=rdir / "state.lock",
            ), patch.multiple(
                telemetry,
                RUNTIME_DIR=rdir,
                STATE_PATH=rdir / "state.json",
                EVENTS_PATH=rdir / "events.jsonl",
                LOCK_PATH=rdir / "state.lock",
                SUMMARIES_DB=db_path,
                CONVERSATIONS_DIR=tpath / "convs",
                BRAIN_DIR=tpath / "brain",
                USAGE_CACHE_PATH=rdir / "usage_cache.json",
                USAGE_INCR_PATH=rdir / "usage_incr.json",
                QUOTA_CACHE_PATH=rdir / "quota_cache.json",
                _SNAPSHOT_SLOW_CACHE=None,
            ):
                hook_fast.update_state(lambda st: st.update({"privacy_mode": True}))
                hook_handler.handle_payload({
                    "hookEventName": "PreInvocation",
                    "conversationId": cid,
                    "invocationNum": 0,
                    "lastUserInput": "Prompt ultra confidentiel",
                })
                hook_handler.handle_payload({
                    "hookEventName": "PostInvocation",
                    "conversationId": cid,
                    "invocationNum": 0,
                    "error": "Trace secrète /home/alice/key",
                })
                st = hook_fast.load_state()
                self.assertEqual(st["sessions"][cid]["preview"], "[masqué]")
                self.assertNotIn("confidentiel", st["agents"]["prompt-refiner"]["task"])
                self.assertNotIn("secrète", st["agents"]["ceo"]["task"])

                snap = telemetry.collect_snapshot(force_refresh=True)
                self.assertIs(snap["privacy_mode"], True)
                self.assertIs(snap["auto_compact"], False)
                self.assertEqual(snap["conversations"][0]["title"], "[masqué]")
                self.assertEqual(snap["context"]["focus_title"], "[masqué]")
                self.assertEqual(snap["last_event"]["label"], "[masqué]")
                for ev in snap["events"]:
                    self.assertEqual(ev["label"], "[masqué]")
                for pkt in snap["packets"]:
                    self.assertEqual(pkt["label"], "[masqué]")
                for ag in snap["agents"].values():
                    if ag["task"]:
                        self.assertEqual(ag["task"], "[masqué]")

    def test_compute_quota_pace_all_regimes(self) -> None:
        # Unknown / invalid inputs
        for rem, reset_in, win in [
            (None, "3h", 5.0),
            (80.0, None, 5.0),
            (80.0, "invalid-fmt", 5.0),
            (80.0, "3h", 0.0),
            (True, "3h", 5.0),
            (float("nan"), "3h", 5.0),
        ]:
            res = telemetry.compute_quota_pace(rem, reset_in, win)
            self.assertEqual(res["pace"], "unknown")
            self.assertIsNone(res["projected_used_pct"])

        # Start of window (< 15% elapsed): Bayesian shrinkage prevents false critical spike
        early_ok = telemetry.compute_quota_pace(98.5, "4h57m", 5.0)  # elapsed=1%, used=1.5% (raw=150%)
        self.assertEqual(early_ok["pace"], "ok")
        self.assertLess(early_ok["projected_used_pct"], 105.0)

        early_shrunk = telemetry.compute_quota_pace(90.0, "4h54m", 5.0)  # elapsed=2%, used=10% (raw=500%)
        self.assertEqual(early_shrunk["projected_used_pct"], 147.1)

        # Healthy (ok)
        ok_res = telemetry.compute_quota_pace(70.0, "2h30m", 5.0)
        self.assertEqual(ok_res["pace"], "ok")
        self.assertEqual(ok_res["projected_used_pct"], 60.0)
        self.assertIsNotNone(ok_res["eta_hours"])

        zero_used = telemetry.compute_quota_pace(100.0, "4h00m", 5.0)
        self.assertEqual(zero_used["pace"], "ok")
        self.assertEqual(zero_used["projected_used_pct"], 0.0)

        # Tight (warn): 105% <= projected < 130%
        warn_res = telemetry.compute_quota_pace(40.0, "2h30m", 5.0)
        self.assertEqual(warn_res["pace"], "warn")
        self.assertEqual(warn_res["projected_used_pct"], 120.0)

        # Critical: >= 130% or exhausted
        crit_res = telemetry.compute_quota_pace(20.0, "2h30m", 5.0)
        self.assertEqual(crit_res["pace"], "critical")
        self.assertEqual(crit_res["projected_used_pct"], 160.0)

        exhausted = telemetry.compute_quota_pace(0.0, "2h30m", 5.0)
        self.assertEqual(exhausted["pace"], "critical")
        self.assertEqual(exhausted["eta_hours"], 0.0)

    def test_load_roster_cache_transcript_memo_and_read_events_tail_seek(self) -> None:
        from unittest.mock import patch

        with tempfile.TemporaryDirectory() as tmp:
            tpath = Path(tmp)

            # 1. load_roster cache hit & invalidation on file change
            roster_copy = tpath / "roster.json"
            roster_copy.write_text((ROOT / "config" / "roster.json").read_text(encoding="utf-8"), encoding="utf-8")
            prev_roster_cache = telemetry._ROSTER_CACHE
            try:
                telemetry._ROSTER_CACHE = None
                with patch.object(telemetry, "ROSTER_PATH", roster_copy):
                    r1 = telemetry.load_roster()
                    with patch("core.telemetry.json.load", side_effect=AssertionError("should use cache")):
                        r2 = telemetry.load_roster()
                    self.assertIs(r1, r2)

                    mod = json.loads(roster_copy.read_text(encoding="utf-8"))
                    mod["qa_marker"] = "reloaded"
                    roster_copy.write_text(json.dumps(mod), encoding="utf-8")
                    r3 = telemetry.load_roster()
                    self.assertEqual(r3.get("qa_marker"), "reloaded")
                    self.assertIsNot(r1, r3)
            finally:
                telemetry._ROSTER_CACHE = prev_roster_cache

            # 2. parse_transcript_metrics memoization & invalidation
            tfile = tpath / "transcript.jsonl"
            tfile.write_text(
                json.dumps({
                    "step_index": 1,
                    "type": "PLANNER_RESPONSE",
                    "model": "gemini-flash",
                    "input_tokens": 1000,
                    "cache_read_tokens": 9000,
                    "output_tokens": 100,
                }) + "\n",
                encoding="utf-8",
            )
            prev_tcache = dict(telemetry._TRANSCRIPT_METRICS_CACHE)
            try:
                telemetry._TRANSCRIPT_METRICS_CACHE.clear()
                m1 = telemetry.parse_transcript_metrics("cid-memo", tfile)
                self.assertEqual(m1["input_tokens"], 1000)
                with patch.object(Path, "open", side_effect=AssertionError("should hit memo cache")):
                    m2 = telemetry.parse_transcript_metrics("cid-memo", tfile)
                self.assertEqual(m1, m2)

                with tfile.open("a", encoding="utf-8") as fh:
                    fh.write(json.dumps({
                        "step_index": 2,
                        "type": "PLANNER_RESPONSE",
                        "model": "gemini-flash",
                        "input_tokens": 2500,
                        "cache_read_tokens": 17500,
                        "output_tokens": 200,
                    }) + "\n")
                m3 = telemetry.parse_transcript_metrics("cid-memo", tfile)
                self.assertEqual(m3["last_step_index"], 2)
                self.assertEqual(m3["input_tokens"], 2500)
                self.assertEqual(m3["total_output_tokens"], 300)
            finally:
                telemetry._TRANSCRIPT_METRICS_CACHE.clear()
                telemetry._TRANSCRIPT_METRICS_CACHE.update(prev_tcache)

            # 3. read_events tail seek (> EVENTS_TAIL_BYTES = 65_536)
            ev_path = tpath / "events.jsonl"
            pad = "p" * 512
            with ev_path.open("w", encoding="utf-8") as fh:
                for idx in range(200):
                    fh.write(json.dumps({"seq": idx, "label": pad}) + "\n")
            self.assertGreater(ev_path.stat().st_size, telemetry.EVENTS_TAIL_BYTES)
            with patch.object(telemetry, "EVENTS_PATH", ev_path):
                recent = telemetry.read_events(limit=5)
            self.assertEqual([e["seq"] for e in recent], [199, 198, 197, 196, 195])

    def test_write_waybar_cache_8mb_and_waybar_status_serves_fresh_cache_without_pid(self) -> None:
        import os
        from unittest.mock import patch
        from core import hook_fast
        from ui import waybar_status

        with tempfile.TemporaryDirectory() as tmp:
            rdir = Path(tmp) / "agentic"
            cache_path = rdir / "waybar_cache.json"
            self.assertFalse((rdir / "wallpaper.pid").exists())

            snap = {
                "active_conversation_count": 0,
                "conversation_count": 4,
                "heavy_count": 2,
                "total_size_mb": 21.4,
                "demo_mode": False,
                "active_agent_count": 0,
                "agents": {"ceo": {}},
                "context": {"total_prompt_tokens": 50000, "cache_hit_pct": 80.0, "health_label": "Optimal"},
                "usage": {"quota": {"ok": False}},
            }
            with patch.multiple(
                hook_fast,
                RUNTIME_DIR=rdir,
                STATE_PATH=rdir / "state.json",
                EVENTS_PATH=rdir / "events.jsonl",
                LOCK_PATH=rdir / "state.lock",
            ), patch.multiple(
                telemetry,
                RUNTIME_DIR=rdir,
                WAYBAR_CACHE_PATH=cache_path,
            ), patch.multiple(
                waybar_status,
                RUNTIME_DIR=rdir,
                WAYBAR_CACHE_PATH=cache_path,
            ):
                payload = telemetry.write_waybar_cache(snap)
                self.assertEqual(payload["class"], "heavy")
                self.assertIn("≥ 8 MB", payload["tooltip"])
                self.assertNotIn("10 MB", payload["tooltip"])
                self.assertIn("Fond OpenSpace : Masqué", payload["tooltip"])
                self.assertTrue(cache_path.is_file())
                self.assertFalse((rdir / "wallpaper.pid").exists())

                with patch.object(waybar_status, "collect_snapshot", side_effect=AssertionError("should serve fresh cache")):
                    served = waybar_status._build_payload()
                self.assertEqual(served, payload)

            env = dict(os.environ)
            env["XDG_RUNTIME_DIR"] = tmp
            env["HOME"] = tmp
            proc = subprocess.run(
                [sys.executable, str(ROOT / "ui" / "waybar_status.py")],
                env=env,
                text=True,
                capture_output=True,
                timeout=5,
            )
            self.assertEqual(proc.returncode, 0)
            self.assertEqual(json.loads(proc.stdout.strip()), payload)

    def test_is_expected_pid_and_focus_conversation_window_uuid_validation(self) -> None:
        import os
        from unittest.mock import patch

        self.assertFalse(telemetry.is_expected_pid(0, "python"))
        self.assertFalse(telemetry.is_expected_pid(-42, "python"))
        self.assertFalse(telemetry.is_expected_pid(True, "python"))
        self.assertFalse(telemetry.is_expected_pid(os.getpid(), ""))
        self.assertFalse(telemetry.is_expected_pid(999_999_999, "python"))

        self_cmd = Path(f"/proc/{os.getpid()}/cmdline").read_bytes().replace(b"\x00", b" ").decode("utf-8", errors="replace")
        needle = Path(sys.executable).name
        if needle in self_cmd:
            self.assertTrue(telemetry.is_expected_pid(os.getpid(), needle))
        self.assertFalse(telemetry.is_expected_pid(os.getpid(), "__nonexistent_qa_needle__"))

        with patch("core.telemetry.find_running_agy_processes") as m_procs:
            for bad in ("", "not-a-uuid", "11111111-2222-3333-4444-55555555555", "11111111-2222-3333-4444-555555555555;id"):
                ok, msg = telemetry.focus_conversation_window(bad)
                self.assertFalse(ok)
                self.assertIn("invalide", msg)
            m_procs.assert_not_called()

        valid_cid = "11111111-2222-3333-4444-555555555555"
        with patch("core.telemetry.find_running_agy_processes", return_value={}):
            ok, msg = telemetry.focus_conversation_window(valid_cid)
            self.assertFalse(ok)
            self.assertIn("Aucun processus", msg)

        with (
            patch("core.telemetry.find_running_agy_processes", return_value={valid_cid: [{"pid": 12345}]}),
            patch("core.telemetry._find_hyprland_window_for_pids", return_value="0xdeadbeef"),
            patch("core.telemetry._focus_hyprland_window", return_value=True),
            patch("core.telemetry._launch_kitty", side_effect=AssertionError("should not spawn kitty")),
        ):
            ok, msg = telemetry.focus_conversation_window(valid_cid)
            self.assertTrue(ok)
            self.assertIn(valid_cid[:8], msg)

        with (
            patch("core.telemetry.find_running_agy_processes", return_value={valid_cid: [{"pid": 12345}]}),
            patch("core.telemetry._find_hyprland_window_for_pids", return_value=None),
        ):
            ok, msg = telemetry.focus_conversation_window(valid_cid)
            self.assertFalse(ok)
            self.assertIn("introuvable", msg)



class TestCustomConversationTitles(unittest.TestCase):
    @staticmethod
    def _patch_env(tpath: Path, db_path: Path | None = None):
        from contextlib import ExitStack
        from unittest.mock import patch
        from core import hook_fast

        rdir = tpath / "agentic"
        stack = ExitStack()
        stack.enter_context(
            patch.multiple(
                hook_fast,
                RUNTIME_DIR=rdir,
                STATE_PATH=rdir / "state.json",
                EVENTS_PATH=rdir / "events.jsonl",
                LOCK_PATH=rdir / "state.lock",
            )
        )
        stack.enter_context(
            patch.multiple(
                telemetry,
                RUNTIME_DIR=rdir,
                STATE_PATH=rdir / "state.json",
                EVENTS_PATH=rdir / "events.jsonl",
                LOCK_PATH=rdir / "state.lock",
                SUMMARIES_DB=db_path or (tpath / "conversation_summaries.db"),
                CONVERSATIONS_DIR=tpath / "convs",
                BRAIN_DIR=tpath / "brain",
                USAGE_CACHE_PATH=rdir / "usage_cache.json",
                USAGE_INCR_PATH=rdir / "usage_incr.json",
                QUOTA_CACHE_PATH=rdir / "quota_cache.json",
                _SNAPSHOT_SLOW_CACHE=None,
            )
        )
        stack.enter_context(patch.object(titles, "TITLES_PATH", tpath / "state" / "agentic" / "titles.json"))
        return stack

    def test_set_conversation_title_validation_clamp_reset_and_lock_error(self) -> None:
        from unittest.mock import patch
        from core import hook_fast

        with tempfile.TemporaryDirectory() as tmp:
            tpath = Path(tmp)
            with self._patch_env(tpath):
                for bad in ("", "not-a-uuid", "11111111-2222-3333-4444-55555555555"):
                    ok, msg = telemetry.set_conversation_title(bad, "Titre")
                    self.assertFalse(ok)
                    self.assertIn("invalide", msg)

                raw_cid = "  AABBCCDD-1111-2222-3333-444455556666  "
                norm_cid = "aabbccdd-1111-2222-3333-444455556666"
                long_title = "  Mon   titre   " + ("x" * 100)
                ok, msg = telemetry.set_conversation_title(raw_cid, long_title)
                self.assertTrue(ok)
                self.assertIn("Titre mis à jour", msg)

                saved = titles.load_custom_titles()[norm_cid]
                self.assertEqual(len(saved), telemetry.MAX_TITLE_LEN)
                self.assertTrue(saved.startswith("Mon titre "))

                ok_rst, msg_rst = telemetry.set_conversation_title(raw_cid, "   ")
                self.assertTrue(ok_rst)
                self.assertIn("réinitialisé", msg_rst)
                self.assertNotIn(norm_cid, titles.load_custom_titles())
                self.assertNotIn(norm_cid, hook_fast.load_state().get("custom_titles", {}))

                with patch("core.hook_fast._acquire_flock", return_value=False) as m_lock:
                    ok_err, msg_err = telemetry.set_conversation_title(norm_cid, "Nouveau titre")
                self.assertFalse(ok_err)
                self.assertIn("Verrou", msg_err)
                m_lock.assert_called_once()
                self.assertNotIn(norm_cid, titles.load_custom_titles())

    def test_suggest_conversation_title_compact_polite_and_word_boundary(self) -> None:
        cid = "22222222-3333-4444-5555-666666666666"
        with tempfile.TemporaryDirectory() as tmp:
            tpath = Path(tmp)
            tdir = tpath / "brain" / cid / ".system_generated" / "logs"
            tdir.mkdir(parents=True)
            tfile = tdir / "transcript.jsonl"
            tfile.write_text(
                json.dumps({
                    "type": "USER_INPUT",
                    "content": (
                        "Fiche de reprise\n"
                        "**Objectif** : Finaliser les titres personnalisés sans casser SQLite. "
                        "Le reste du contexte suit ici."
                    ),
                }) + "\n",
                encoding="utf-8",
            )
            with self._patch_env(tpath):
                self.assertEqual(
                    telemetry.suggest_conversation_title(cid),
                    "Finaliser les titres personnalisés sans casser SQLite",
                )

                tfile.unlink()
                polite = telemetry.suggest_conversation_title(
                    cid,
                    fallback_text="Bonjour, est-ce que tu peux corriger le panneau GTK s'il te plaît ?",
                )
                self.assertEqual(polite, "Corriger le panneau GTK")

                long_prompt = "Analyser la latence des requêtes SQLite et nettoyer l'affichage complet"
                cut = telemetry.suggest_conversation_title(cid, fallback_text=long_prompt)
                self.assertLessEqual(len(cut), 56)
                self.assertEqual(cut, "Analyser la latence des requêtes SQLite et nettoyer")

                handoff = (
                    "Reprends ce chantier à partir de cette fiche de reprise.\n\n"
                    "- **Titre court** : `Suppression auto après /compact`\n"
                    "- **Objectif** : Dans le chat intégré AGY OpenSpace HQ"
                )
                self.assertEqual(
                    telemetry.suggest_conversation_title(cid, fallback_text=handoff),
                    "Suppression auto après /compact",
                )
                masked_handoff = (
                    "- **Titre court** : [masqué]\n"
                    "- **Objectif** : Garder ce repli propre."
                )
                self.assertEqual(
                    telemetry.suggest_conversation_title(cid, fallback_text=masked_handoff),
                    "Garder ce repli propre",
                )
                empty_short_handoff = "- **Titre court** :\n- Autre ligne utile"
                self.assertEqual(
                    telemetry.suggest_conversation_title(cid, fallback_text=empty_short_handoff),
                    "Autre ligne utile",
                )

    def test_collect_snapshot_custom_titles_priority_focus_and_privacy(self) -> None:
        import sqlite3
        from unittest.mock import patch
        from core import hook_fast

        cid1 = "11111111-2222-3333-4444-555555555555"
        cid2 = "22222222-3333-4444-5555-666666666666"
        with tempfile.TemporaryDirectory() as tmp:
            tpath = Path(tmp)
            db_path = tpath / "conversation_summaries.db"
            conn = sqlite3.connect(db_path)
            conn.execute(
                "CREATE TABLE conversation_summaries ("
                "conversation_id TEXT, title TEXT, preview TEXT, step_count INTEGER, "
                "last_modified_time TEXT, status TEXT, agent_name TEXT, "
                "parent_conversation_id TEXT, not_fully_idle INTEGER, killed INTEGER)"
            )
            conn.executemany(
                "INSERT INTO conversation_summaries VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                [
                    (cid1, "Titre SQLite Original", "Prev 1", 4, "2026-12-20T12:00:00Z", "IDLE", "ceo", "", 0, 0),
                    (cid2, "Titre Standard", "Prev 2", 2, "2026-12-20T11:00:00Z", "IDLE", "ceo", "", 0, 0),
                ],
            )
            conn.commit()
            conn.close()

            with self._patch_env(tpath, db_path=db_path), patch(
                "core.telemetry.collect_usage_summary", return_value={"quota": {"ok": False}}
            ):
                telemetry.set_conversation_title(cid1, "Titre Custom Prioritaire")
                snap = telemetry.collect_snapshot(force_refresh=True)
                by_id = {c["id"]: c for c in snap["conversations"]}

                self.assertEqual(by_id[cid1]["title"], "Titre Custom Prioritaire")
                self.assertEqual(by_id[cid1]["original_title"], "Titre SQLite Original")
                self.assertIs(by_id[cid1]["is_custom_title"], True)
                self.assertEqual(snap["context"]["focus_id"], cid1)
                self.assertEqual(snap["context"]["focus_title"], "Titre Custom Prioritaire")

                self.assertEqual(by_id[cid2]["title"], "Titre Standard")
                self.assertEqual(by_id[cid2]["original_title"], "Titre Standard")
                self.assertIs(by_id[cid2]["is_custom_title"], False)

                hook_fast.update_state(lambda st: st.update({"privacy_mode": True}))
                priv_snap = telemetry.collect_snapshot(force_refresh=True)
                priv_c1 = {c["id"]: c for c in priv_snap["conversations"]}[cid1]
                self.assertEqual(priv_c1["title"], "[masqué]")
                self.assertEqual(priv_c1["original_title"], "[masqué]")
                self.assertEqual(priv_snap["context"]["focus_title"], "[masqué]")

    def test_delete_conversation_clears_custom_title_only_on_success(self) -> None:
        from unittest.mock import MagicMock, patch
        from core import hook_fast

        cid = "33333333-4444-5555-6666-777777777777"
        with tempfile.TemporaryDirectory() as tmp:
            tpath = Path(tmp)
            with self._patch_env(tpath):
                ok_set, _ = telemetry.set_conversation_title(cid, "Titre à préserver puis supprimer")
                self.assertTrue(ok_set)

                skipped_proc = MagicMock(
                    returncode=0,
                    stdout="No conversations matched.\nSkipped 1 active conversation(s).\n",
                    stderr="",
                )
                sentinel = {"ts": 123.0, "key": ("sentinel",)}
                telemetry._SNAPSHOT_SLOW_CACHE = sentinel
                with patch("core.telemetry.subprocess.run", return_value=skipped_proc):
                    ok_skip, _ = telemetry.delete_conversation(cid)
                self.assertFalse(ok_skip)
                self.assertIs(telemetry._SNAPSHOT_SLOW_CACHE, sentinel)
                self.assertEqual(
                    titles.load_custom_titles().get(cid),
                    "Titre à préserver puis supprimer",
                )

                absent_proc = MagicMock(returncode=0, stdout="No conversations matched.\n", stderr="")
                with patch("core.telemetry.subprocess.run", return_value=absent_proc):
                    ok_abs, msg_abs = telemetry.delete_conversation(cid.upper())
                self.assertFalse(ok_abs)
                self.assertIn("déjà absente", msg_abs)

                # Simulate a stale snapshot refresh finishing after delete increments _SNAPSHOT_CACHE_GEN
                ok_proc = MagicMock(returncode=0, stdout="Deleted 1 conversation(s).\n", stderr="")
                with patch("core.telemetry.subprocess.run", return_value=ok_proc):
                    ok_del, _ = telemetry.delete_conversation(cid.upper())
                self.assertTrue(ok_del)
                self.assertIsNone(telemetry._SNAPSHOT_SLOW_CACHE)
                self.assertNotIn(cid, titles.load_custom_titles())

                stale_gen = telemetry._SNAPSHOT_CACHE_GEN
                with patch("core.telemetry.subprocess.run", return_value=ok_proc):
                    def _slow_list(limit=60, state=None):
                        ok_inner, _ = telemetry.delete_conversation(cid)
                        self.assertTrue(ok_inner)
                        return ([{"id": cid, "size_mb": 1.0, "is_active": False, "title": "Zombie", "modified_ts": 0.0, "step_count": 1, "metrics": {}}], {})
                    with patch.object(telemetry, "_list_conversations_raw", side_effect=_slow_list),                          patch.object(telemetry, "collect_usage_summary", return_value={}):
                        telemetry.collect_snapshot(force_refresh=True)
                self.assertGreater(telemetry._SNAPSHOT_CACHE_GEN, stale_gen)
                self.assertIsNone(telemetry._SNAPSHOT_SLOW_CACHE)

    def test_compact_conversations_preserves_title_and_invalidates_cache(self) -> None:
        from unittest.mock import MagicMock, patch

        cid = "44444444-5555-6666-7777-888888888888"
        with tempfile.TemporaryDirectory() as tmp:
            tpath = Path(tmp)
            with self._patch_env(tpath):
                ok_set, _ = telemetry.set_conversation_title(cid, "Titre exact à conserver")
                self.assertTrue(ok_set)

                sentinel = {"ts": 99.0, "key": ("sentinel",)}
                telemetry._SNAPSHOT_SLOW_CACHE = sentinel
                dry_proc = MagicMock(returncode=0, stdout="Would compact 1 conversation(s).\n", stderr="")
                with patch("core.telemetry.subprocess.run", return_value=dry_proc):
                    ok_dry, _ = telemetry.compact_conversations(cid, dry_run=True)
                self.assertTrue(ok_dry)
                self.assertIs(telemetry._SNAPSHOT_SLOW_CACHE, sentinel)
                self.assertEqual(titles.load_custom_titles().get(cid), "Titre exact à conserver")

                skip_proc = MagicMock(returncode=0, stdout="No conversations matched.\n", stderr="")
                with patch("core.telemetry.subprocess.run", return_value=skip_proc):
                    ok_skip, _ = telemetry.compact_conversations(cid, dry_run=False)
                self.assertFalse(ok_skip)
                self.assertIs(telemetry._SNAPSHOT_SLOW_CACHE, sentinel)
                self.assertEqual(titles.load_custom_titles().get(cid), "Titre exact à conserver")

                gen_before = telemetry._SNAPSHOT_CACHE_GEN
                ok_proc = MagicMock(returncode=0, stdout="Compacted 1 conversation(s).\n", stderr="")
                with patch("core.telemetry.subprocess.run", return_value=ok_proc):
                    ok_cmp, _ = telemetry.compact_conversations(cid, dry_run=False)
                self.assertTrue(ok_cmp)
                self.assertIsNone(telemetry._SNAPSHOT_SLOW_CACHE)
                self.assertGreater(telemetry._SNAPSHOT_CACHE_GEN, gen_before)
                self.assertEqual(titles.load_custom_titles().get(cid), "Titre exact à conserver")

                # Shared account lock busy -> compact & delete fail cleanly without invoking agy
                from contextlib import contextmanager

                @contextmanager
                def _busy_lock():
                    yield False

                with patch("core.telemetry._accounts.try_shared_accounts_lock", _busy_lock), patch(
                    "core.telemetry.subprocess.run"
                ) as m_run:
                    ok_c_busy, msg_c_busy = telemetry.compact_conversations(cid)
                    ok_d_busy, msg_d_busy = telemetry.delete_conversation(cid)
                    m_run.assert_not_called()
                self.assertFalse(ok_c_busy)
                self.assertIn("bascule", msg_c_busy.lower())
                self.assertFalse(ok_d_busy)
                self.assertIn("bascule", msg_d_busy.lower())

    def test_load_titles_strict(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tpath = Path(tmp)
            with self._patch_env(tpath):
                self.assertEqual(titles.load_titles_strict(), {})
                cid = "55555555-6666-7777-8888-999999999999"
                titles.set_title(cid, "Titre strict")
                self.assertEqual(titles.load_titles_strict(), {cid: "Titre strict"})

                titles.TITLES_PATH.write_text("{corrupt json", encoding="utf-8")
                with self.assertRaises(ValueError):
                    titles.load_titles_strict()
                self.assertEqual(titles.TITLES_PATH.read_text(encoding="utf-8"), "{corrupt json")


if __name__ == "__main__":
    unittest.main()
