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

from core import chat_client, telemetry  # noqa: E402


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
        proc = subprocess.run(
            [sys.executable, str(ROOT / "ui" / "waybar_status.py")],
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


if __name__ == "__main__":
    unittest.main()
