"""Tests for durable custom conversation titles (core/titles.py)."""

from __future__ import annotations

import json
import os
import shutil
import stat
import sys
import tempfile
import unittest
from contextlib import ExitStack
from pathlib import Path
from unittest.mock import MagicMock, patch

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from core import hook_fast, telemetry, titles  # noqa: E402

CID = "834427b3-8a82-4802-aea2-480493941a55"
CID2 = "aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee"


class TestDurableTitles(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.tpath = Path(self._tmp.name)
        self.rdir = self.tpath / "run" / "agentic"
        self.titles_path = self.tpath / "state" / "agentic" / "titles.json"
        self._stack = ExitStack()
        self._stack.enter_context(
            patch.multiple(
                hook_fast,
                RUNTIME_DIR=self.rdir,
                STATE_PATH=self.rdir / "state.json",
                EVENTS_PATH=self.rdir / "events.jsonl",
                LOCK_PATH=self.rdir / "state.lock",
            )
        )
        self._stack.enter_context(
            patch.multiple(
                telemetry,
                RUNTIME_DIR=self.rdir,
                STATE_PATH=self.rdir / "state.json",
                EVENTS_PATH=self.rdir / "events.jsonl",
                LOCK_PATH=self.rdir / "state.lock",
                CONVERSATIONS_DIR=self.tpath / "convs",
                _SNAPSHOT_SLOW_CACHE=None,
            )
        )
        self._stack.enter_context(patch.object(titles, "TITLES_PATH", self.titles_path))

    def tearDown(self) -> None:
        self._stack.close()
        self._tmp.cleanup()

    def _durable_raw(self) -> dict:
        return json.loads(self.titles_path.read_text(encoding="utf-8"))

    def test_default_path_honours_xdg_state_home(self) -> None:
        with patch.dict(os.environ, {"XDG_STATE_HOME": str(self.tpath / "xdg")}):
            self.assertEqual(titles._default_state_home(), self.tpath / "xdg" / "agentic")
        with patch.dict(os.environ, {"XDG_STATE_HOME": "relative/ignored"}):
            self.assertEqual(titles._default_state_home(), Path.home() / ".local" / "state" / "agentic")

    def test_set_reset_format_and_permissions(self) -> None:
        ok, msg = telemetry.set_conversation_title(CID.upper(), "  Pause   café  ")
        self.assertTrue(ok)
        self.assertEqual(msg, "Titre mis à jour : Pause café")
        self.assertEqual(self._durable_raw(), {"version": 1, "titles": {CID: "Pause café"}})
        self.assertEqual(stat.S_IMODE(self.titles_path.stat().st_mode), 0o600)
        self.assertEqual(stat.S_IMODE(self.titles_path.parent.stat().st_mode), 0o700)
        self.assertEqual(stat.S_IMODE(self.titles_path.with_name("titles.lock").stat().st_mode), 0o600)
        # Never mirrored into the runtime state.
        self.assertEqual(hook_fast.load_state().get("custom_titles"), {})

        ok_rst, msg_rst = telemetry.set_conversation_title(CID, "")
        self.assertTrue(ok_rst)
        self.assertEqual(msg_rst, "Titre réinitialisé.")
        self.assertEqual(titles.load_custom_titles(), {})
        self.assertEqual(self._durable_raw()["titles"], {})

    def test_title_survives_simulated_reboot(self) -> None:
        telemetry.set_conversation_title(CID, "Pause café & bouton quitter")
        hook_fast.update_state(lambda st: st.update({"demo_mode": True}))
        self.assertTrue((self.rdir / "state.json").exists())
        shutil.rmtree(self.rdir)  # tmpfs wiped at reboot
        self.assertEqual(titles.load_custom_titles(), {CID: "Pause café & bouton quitter"})

    def test_legacy_state_migration_durable_wins_and_legacy_cleared(self) -> None:
        telemetry.set_conversation_title(CID2, "Titre durable")
        hook_fast.update_state(
            lambda st: st.update(
                {
                    "custom_titles": {
                        CID.upper(): "  Pause café & bouton quitter ",
                        CID2: "Ancien titre runtime",
                        "not-a-uuid": "ignoré",
                        "bbbbbbbb-bbbb-cccc-dddd-eeeeeeeeeeee": "   ",
                    }
                }
            )
        )
        loaded = titles.load_custom_titles()
        self.assertEqual(loaded, {CID: "Pause café & bouton quitter", CID2: "Titre durable"})
        self.assertEqual(self._durable_raw()["titles"], loaded)
        legacy_left = hook_fast.load_state().get("custom_titles")
        self.assertNotIn(CID.upper(), legacy_left)
        self.assertNotIn(CID2, legacy_left)

        # A reset after migration must not be resurrected by the legacy copy.
        telemetry.set_conversation_title(CID, "")
        self.assertNotIn(CID, titles.load_custom_titles())

    def test_set_before_any_read_still_migrates_and_reset_is_not_resurrected(self) -> None:
        hook_fast.update_state(lambda st: st.update({"custom_titles": {CID: "Legacy"}}))
        ok, _msg = telemetry.set_conversation_title(CID, "")
        self.assertTrue(ok)
        self.assertEqual(titles.load_custom_titles(), {})
        self.assertEqual(hook_fast.load_state().get("custom_titles"), {})

    def test_corrupt_or_invalid_file_fails_open(self) -> None:
        self.titles_path.parent.mkdir(parents=True)
        for content in ("{not json", "[]", '{"version": 1, "titles": "oops"}', ""):
            self.titles_path.write_text(content, encoding="utf-8")
            self.assertEqual(titles.load_custom_titles(), {})
        self.titles_path.write_text(
            json.dumps({"version": 1, "titles": {CID: "x" * 200, "bad": "t", CID2: ""}}), encoding="utf-8"
        )
        self.assertEqual(titles.load_custom_titles(), {CID: "x" * titles.MAX_TITLE_LEN})
        self.assertEqual(list(self.titles_path.parent.glob("titles.json.corrupt.*")), [])

    def test_corrupt_file_is_backed_up_before_rewrite(self) -> None:
        self.titles_path.parent.mkdir(parents=True)
        self.titles_path.write_bytes(b"{garbage \xff")
        ok, _ = telemetry.set_conversation_title(CID2, "Neuf")
        self.assertTrue(ok)
        self.assertEqual(titles.load_custom_titles(), {CID2: "Neuf"})
        backups = list(self.titles_path.parent.glob("titles.json.corrupt.*"))
        self.assertEqual(len(backups), 1)
        self.assertEqual(backups[0].read_bytes(), b"{garbage \xff")
        self.assertEqual(stat.S_IMODE(backups[0].stat().st_mode), 0o600)

    def test_unreadable_file_is_never_overwritten(self) -> None:
        telemetry.set_conversation_title(CID, "Précieux")
        before = self.titles_path.read_bytes()
        with patch.object(titles, "_read_raw", side_effect=PermissionError("denied")):
            ok, msg = telemetry.set_conversation_title(CID2, "Autre")
            self.assertFalse(ok)
            self.assertIn("Écriture des titres impossible", msg)
            # Migration path also refuses to write, but still displays legacy titles.
            hook_fast.update_state(lambda st: st.update({"custom_titles": {CID2: "Legacy"}}))
            self.assertEqual(titles.load_custom_titles(), {CID2: "Legacy"})
        self.assertEqual(self.titles_path.read_bytes(), before)
        self.assertEqual(hook_fast.load_state()["custom_titles"], {CID2: "Legacy"})

    def test_stale_state_snapshot_does_not_resurrect_reset_title(self) -> None:
        telemetry.set_conversation_title(CID, "Ancien")
        telemetry.set_conversation_title(CID, "")
        stale = {"custom_titles": {CID: "Ancien"}}
        self.assertEqual(titles.load_custom_titles(stale), {})
        self.assertEqual(self._durable_raw()["titles"], {})

    def test_concurrent_legacy_write_is_not_purged(self) -> None:
        hook_fast.update_state(lambda st: st.update({"custom_titles": {CID: "Ancien", "junk": "x"}}))
        real_update = hook_fast.update_state
        raced = {"done": False}

        def racing_update(mutator, strict=False):
            if not raced["done"]:
                raced["done"] = True
                real_update(lambda st: st["custom_titles"].__setitem__(CID, "Nouveau"))
            return real_update(mutator, strict=strict)

        with patch.object(hook_fast, "update_state", side_effect=racing_update):
            self.assertEqual(titles.load_custom_titles(), {CID: "Ancien"})
        self.assertTrue(raced["done"])
        self.assertEqual(hook_fast.load_state()["custom_titles"], {CID: "Nouveau"})  # junk purged
        # Next pass migrates it (durable wins on conflict, then legacy is cleared).
        self.assertEqual(titles.load_custom_titles(), {CID: "Ancien"})
        self.assertEqual(hook_fast.load_state()["custom_titles"], {})

    def test_preexisting_lock_permissions_are_tightened(self) -> None:
        self.titles_path.parent.mkdir(parents=True, mode=0o700)
        lock = self.titles_path.with_name("titles.lock")
        lock.touch()
        os.chmod(lock, 0o644)
        telemetry.set_conversation_title(CID, "T")
        self.assertEqual(stat.S_IMODE(lock.stat().st_mode), 0o600)

    def test_lock_timeout_reports_error_without_writing(self) -> None:
        with patch("core.hook_fast._acquire_flock", return_value=False):
            ok, msg = telemetry.set_conversation_title(CID, "Titre")
        self.assertFalse(ok)
        self.assertIn("Verrou", msg)
        self.assertFalse(self.titles_path.exists())

    def test_delete_conversation_removes_durable_title(self) -> None:
        telemetry.set_conversation_title(CID, "À supprimer")
        telemetry.set_conversation_title(CID2, "À garder")
        ok_proc = MagicMock(returncode=0, stdout="Deleted 1 conversation(s).\n", stderr="")
        with patch("core.telemetry.subprocess.run", return_value=ok_proc):
            ok, _msg = telemetry.delete_conversation(CID.upper())
        self.assertTrue(ok)
        self.assertEqual(titles.load_custom_titles(), {CID2: "À garder"})


if __name__ == "__main__":
    unittest.main()
