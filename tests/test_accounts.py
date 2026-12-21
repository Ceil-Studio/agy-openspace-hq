"""Isolated unit tests for opaque multi-account vault (`core.accounts`)."""

from __future__ import annotations

import contextlib
import fcntl
import importlib.machinery
import importlib.util
import json
import os
import signal
import stat
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from core import accounts, hook_fast, model_router, telemetry  # noqa: E402


class _AccountsTestBase(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.base = Path(self._tmp.name)
        self.runtime_dir = self.base / "runtime"
        self.state_dir = self.base / "state"
        self.accounts_dir = self.state_dir / "accounts"
        self.app_dir = self.base / "appdata"
        self.app_dir.mkdir(parents=True, mode=0o700)
        self.live_token = self.app_dir / "antigravity-oauth-token"
        self.fake_proc = self.base / "proc"
        self.fake_proc.mkdir(parents=True)

        self._stack = contextlib.ExitStack()
        self._stack.enter_context(patch.object(hook_fast, "RUNTIME_DIR", self.runtime_dir))
        self._stack.enter_context(patch.object(hook_fast, "STATE_PATH", self.runtime_dir / "state.json"))
        self._stack.enter_context(patch.object(hook_fast, "LOCK_PATH", self.runtime_dir / "state.lock"))
        self._stack.enter_context(patch.object(hook_fast, "EVENTS_PATH", self.runtime_dir / "events.jsonl"))
        self._stack.enter_context(patch.object(accounts, "ACCOUNTS_DIR", self.accounts_dir))
        self._stack.enter_context(patch.object(accounts, "REGISTRY_PATH", self.accounts_dir / "registry.json"))
        self._stack.enter_context(patch.object(accounts, "LOCK_PATH", self.accounts_dir / "accounts.lock"))
        self._stack.enter_context(patch.object(accounts, "SLOTS_DIR", self.accounts_dir / "slots"))
        self._stack.enter_context(patch.object(accounts, "LIVE_TOKEN_PATH", self.live_token))
        self._stack.enter_context(patch.object(accounts, "LIVE_UNIFIED_TOKEN_PATH", None))
        self._stack.enter_context(patch.object(accounts, "LIVE_UNIFIED_MARKER_PATH", None))
        self._stack.enter_context(patch.object(accounts, "QUOTA_BY_ACCOUNT_DIR", self.runtime_dir / "quota_by_account"))
        self._stack.enter_context(patch.object(accounts, "PROC_ROOT", self.fake_proc))
        self._stack.enter_context(patch.object(accounts, "SLOT_OPTIONAL_FILES", ()))
        self._stack.enter_context(patch.object(model_router, "MODELS_CACHE_PATH", self.runtime_dir / "models_cache.json"))
        self._stack.enter_context(patch.object(model_router, "QUOTA_CACHE_PATH", self.runtime_dir / "quota_cache.json"))
        self._stack.enter_context(patch.object(model_router, "ACCOUNTS_REGISTRY_PATH", self.accounts_dir / "registry.json"))
        self._stack.enter_context(patch.object(telemetry, "RUNTIME_DIR", self.runtime_dir))
        self._stack.enter_context(patch.object(telemetry, "QUOTA_CACHE_PATH", self.runtime_dir / "quota_cache.json"))
        self._stack.enter_context(patch.object(telemetry, "WAYBAR_CACHE_PATH", self.runtime_dir / "waybar_cache.json"))
        model_router.clear_third_party_cooldown()
        telemetry._SNAPSHOT_SLOW_CACHE = None

    def tearDown(self) -> None:
        model_router.clear_third_party_cooldown()
        telemetry._SNAPSHOT_SLOW_CACHE = None
        self._stack.close()
        self._tmp.cleanup()

    def _add_fake_proc(
        self,
        pid: int,
        argv: list[str],
        exe: str | None = None,
        *,
        ppid: int | None = None,
        starttime: str | None = None,
        comm: str | None = None,
    ) -> None:
        pdir = self.fake_proc / str(pid)
        pdir.mkdir(parents=True, exist_ok=True)
        (pdir / "cmdline").write_bytes(b"\x00".join(a.encode("utf-8") for a in argv) + b"\x00")
        if exe is not None:
            (pdir / "exe").symlink_to(exe)
        if ppid is not None:
            (pdir / "status").write_text(f"Name:\t{comm or 'proc'}\nPPid:\t{ppid}\n", encoding="utf-8")
        if starttime is not None:
            proc_comm = comm if comm is not None else (Path(argv[0]).name if argv else "proc")
            (pdir / "stat").write_text(
                f"{pid} ({proc_comm}) S {ppid if ppid is not None else 1} 1 1 0 -1 0 0 0 0 0 0 0 0 0 20 0 1 0 {starttime} 0 0\n",
                encoding="utf-8",
            )

    def _remove_fake_proc(self, pid: int) -> None:
        pdir = self.fake_proc / str(pid)
        if not pdir.exists():
            return
        for child in list(pdir.iterdir()):
            child.unlink(missing_ok=True)
        pdir.rmdir()

    def _fake_subprocess_router(
        self,
        *,
        email: str = "celestin.dupont@gmail.com",
        server_out: str = "Status: inactive\n",
        server_rc: int = 0,
        busctl_out: str = "org.kde.secretservicecompat - - - (activatable) - - -\n",
        busctl_rc: int = 0,
        login_fn=None,
        logout_rc: int = 0,
    ):
        calls: list[list[str]] = []

        def _run(cmd, *args, **kwargs):
            calls.append(list(cmd))
            if cmd[:3] == ["agy", "login", "--status"]:
                return MagicMock(returncode=0 if email else 1, stdout=f"Signed in as {email}\n" if email else "", stderr="")
            if cmd[:3] == ["agy", "server", "status"]:
                return MagicMock(returncode=server_rc, stdout=server_out, stderr="")
            if cmd[:2] == ["busctl", "--user"]:
                return MagicMock(returncode=busctl_rc, stdout=busctl_out, stderr="")
            if cmd[:2] == ["agy", "login"]:
                if login_fn is not None:
                    return login_fn(cmd, *args, **kwargs)
                return MagicMock(returncode=0, stdout="", stderr="")
            if cmd[:2] == ["agy", "logout"]:
                self.live_token.unlink(missing_ok=True)
                return MagicMock(returncode=logout_rc, stdout="", stderr="")
            raise AssertionError(f"Unexpected subprocess call: {cmd}")

        return calls, _run


class TestValidationAndSecurity(_AccountsTestBase):
    def test_validate_slot_id(self) -> None:
        for good in ("a", "perso", "work_2", "acc-01", "a" * 24):
            self.assertEqual(accounts.validate_slot_id(good), good)
        for bad in ("", "../evil", "a/b", "-bad", "_bad", "Perso", "a" * 25, "foo\n", " foo", "foo bar"):
            with self.assertRaises(ValueError, msg=f"Should reject {bad!r}"):
                accounts.validate_slot_id(bad)

    def test_rejects_symlinks_everywhere(self) -> None:
        secret = self.base / "target_secret"
        secret.write_bytes(b"SECRET_TOKEN_BYTES")

        # Symlink LIVE_TOKEN_PATH
        self.live_token.symlink_to(secret)
        ok, msg = accounts.save_current_account("perso", "Perso")
        self.assertFalse(ok)
        self.assertIn("symbolique", msg.lower())
        self.live_token.unlink()

        # Create real live token and save once to populate dirs
        self.live_token.write_bytes(b"OPAQUE_A_123456")
        _, runner = self._fake_subprocess_router(email="alice.martin@gmail.com")
        with patch("core.accounts.subprocess.run", side_effect=runner):
            ok, _ = accounts.save_current_account("perso", "Perso")
        self.assertTrue(ok)

        # Verify directory 0o700 and file 0o600 permissions
        for d in (self.accounts_dir, self.accounts_dir / "slots", self.accounts_dir / "slots" / "perso"):
            self.assertEqual(stat.S_IMODE(os.lstat(d).st_mode), 0o700)
        for f in (
            self.accounts_dir / "registry.json",
            self.accounts_dir / "accounts.lock",
            self.accounts_dir / "slots" / "perso" / "token.opaque",
        ):
            self.assertEqual(stat.S_IMODE(os.lstat(f).st_mode), 0o600)

        # Replace token.opaque with symlink -> switch refuses
        tok_path = self.accounts_dir / "slots" / "perso" / "token.opaque"
        tok_path.unlink()
        tok_path.symlink_to(secret)
        with patch("core.accounts.subprocess.run", side_effect=runner):
            ok_sw, msg_sw = accounts.switch_account("perso")
        self.assertFalse(ok_sw)
        self.assertIn("symbolique", msg_sw.lower())
        self.assertFalse(accounts.list_accounts()["slots"][0]["has_token"])

        # Replace registry.json with symlink -> save refuses
        reg_path = self.accounts_dir / "registry.json"
        reg_path.unlink()
        reg_path.symlink_to(secret)
        with patch("core.accounts.subprocess.run", side_effect=runner):
            ok_reg, msg_reg = accounts.save_current_account("work", "Work")
        self.assertFalse(ok_reg)
        self.assertIn("symbolique", msg_reg.lower())

        # Replace ACCOUNTS_DIR with symlink -> refuses
        reg_path.unlink()
        other_dir = self.base / "other_accounts"
        other_dir.mkdir()
        real_bak = self.base / "real_accounts"
        self.accounts_dir.rename(real_bak)
        self.accounts_dir.symlink_to(other_dir)
        with patch("core.accounts.subprocess.run", side_effect=runner):
            ok_dir, msg_dir = accounts.save_current_account("work", "Work")
        self.assertFalse(ok_dir)
        self.assertTrue("symbolique" in msg_dir.lower() or "symlink" in msg_dir.lower(), msg_dir)

    def test_already_masked_email_skips_hmac(self) -> None:
        self.live_token.write_bytes(b"OPAQUE_MASKED_1")
        _, runner = self._fake_subprocess_router(email="ce***@gmail.com")
        with patch("core.accounts.subprocess.run", side_effect=runner):
            ok, _ = accounts.save_current_account("perso", "Perso")
        self.assertTrue(ok)
        reg = json.loads((self.accounts_dir / "registry.json").read_text(encoding="utf-8"))
        self.assertEqual(reg["slots"]["perso"]["email_masked"], "ce***@gmail.com")
        self.assertEqual(reg["slots"]["perso"]["email_hmac"], "")


class TestGuardsAndProcesses(_AccountsTestBase):
    def test_find_all_agy_processes(self) -> None:
        self._add_fake_proc(101, ["agy"])
        self._add_fake_proc(102, ["/usr/local/bin/agy", "-p", "hi"])
        self._add_fake_proc(103, ["agy", "-c"])
        self._add_fake_proc(104, ["playwright-mcp", "--arg", "agy"])
        self._add_fake_proc(105, ["grep", "agy"])
        self._add_fake_proc(106, ["python3", "script.py", "agy"])
        self._add_fake_proc(107, ["agy", "--agent", "ceo"])
        self._add_fake_proc(108, ["renamed-proc"], exe="/usr/local/bin/agy (deleted)")
        self.assertEqual(accounts.find_all_agy_processes(), [101, 102, 103, 107, 108])
        self.assertEqual(accounts.find_all_agy_processes(exclude_pids={102}), [101, 103, 107, 108])

        # PROC_ROOT unreadable -> fail-closed RuntimeError (never fail-open [])
        with patch.object(accounts.Path, "iterdir", side_effect=OSError("perm denied")):
            with self.assertRaises(RuntimeError):
                accounts.find_all_agy_processes()

    def test_server_and_keyring_guards(self) -> None:
        with patch("core.accounts.subprocess.run", return_value=MagicMock(returncode=0, stdout="Status: inactive\n", stderr="")):
            self.assertEqual(accounts.is_agy_server_active(), (False, "Status: inactive"))
        with patch("core.accounts.subprocess.run", return_value=MagicMock(returncode=0, stdout="Status: active (PID 999)\n", stderr="")):
            self.assertTrue(accounts.is_agy_server_active()[0])
        with patch("core.accounts.subprocess.run", return_value=MagicMock(returncode=1, stdout="", stderr="connection refused")):
            self.assertTrue(accounts.is_agy_server_active()[0])
        with patch("core.accounts.subprocess.run", return_value=MagicMock(returncode=1, stdout="", stderr="server not running")):
            self.assertFalse(accounts.is_agy_server_active()[0])
        with patch("core.accounts.subprocess.run", side_effect=FileNotFoundError("agy")):
            self.assertFalse(accounts.is_agy_server_active()[0])
        with patch("core.accounts.subprocess.run", side_effect=subprocess.TimeoutExpired(["agy"], 5)):
            self.assertTrue(accounts.is_agy_server_active()[0])

        inactive_bus = "org.kde.secretservicecompat - - - (activatable) - - -\n"
        with patch("core.accounts.subprocess.run", return_value=MagicMock(returncode=0, stdout=inactive_bus, stderr="")) as m_bus:
            self.assertFalse(accounts.is_keyring_active()[0])
            self.assertIn("--acquired", m_bus.call_args[0][0])
        active_bus = "org.freedesktop.secrets 1234 gnome-keyring-d arch :1.42 session-1 - -\n"
        with patch("core.accounts.subprocess.run", return_value=MagicMock(returncode=0, stdout=active_bus, stderr="")):
            active, detail = accounts.is_keyring_active()
            self.assertTrue(active)
            self.assertIn("org.freedesktop.secrets", detail)
        # Fail-closed on busctl timeout or non-zero exit
        with patch("core.accounts.subprocess.run", return_value=MagicMock(returncode=1, stdout="", stderr="dbus err")):
            self.assertTrue(accounts.is_keyring_active()[0])
        with patch("core.accounts.subprocess.run", side_effect=subprocess.TimeoutExpired(["busctl"], 3)):
            self.assertTrue(accounts.is_keyring_active()[0])
        with patch("core.accounts.subprocess.run", side_effect=FileNotFoundError("busctl")):
            active, detail = accounts.is_keyring_active()
            self.assertFalse(active)
            self.assertIn("busctl absent", detail)

    def test_try_shared_accounts_lock(self) -> None:
        # Before vault exists -> yields True without creating directory
        with accounts.try_shared_accounts_lock() as ok:
            self.assertTrue(ok)
        self.assertFalse(self.accounts_dir.exists())

        # While LOCK_EX is held -> yields False
        self.accounts_dir.mkdir(parents=True, mode=0o700)
        lock_file = self.accounts_dir / "accounts.lock"
        fd = os.open(str(lock_file), os.O_CREAT | os.O_RDWR, 0o600)
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            with accounts.try_shared_accounts_lock() as ok_busy:
                self.assertFalse(ok_busy)
            with patch.object(telemetry, "list_conversations") as m_list:
                ok_ac, msg_ac = telemetry.maybe_auto_compact()
                self.assertFalse(ok_ac)
                self.assertIn("compte", msg_ac.lower())
                m_list.assert_not_called()
        finally:
            fcntl.flock(fd, fcntl.LOCK_UN)
            os.close(fd)

        with accounts.try_shared_accounts_lock() as ok_free:
            self.assertTrue(ok_free)


class TestAccountWorkflows(_AccountsTestBase):
    def _save_two_accounts(self) -> tuple[bytes, bytes, str, str]:
        tok_a = b"OPAQUE_SECRET_TOKEN_ALPHA_1111"
        tok_b = b"OPAQUE_SECRET_TOKEN_BRAVO_2222"
        email_a = "alice.secret@gmail.com"
        email_b = "bob.private@example.com"

        self.live_token.write_bytes(tok_a)
        _, run_a = self._fake_subprocess_router(email=email_a)
        with patch("core.accounts.subprocess.run", side_effect=run_a):
            self.assertTrue(accounts.save_current_account("perso", "Perso")[0])

        def _login_b(cmd, *args, **kwargs):
            self.live_token.write_bytes(tok_b)
            return MagicMock(returncode=0)

        current_email = {"val": email_a}

        def _dynamic_runner(cmd, *args, **kwargs):
            if cmd[:3] == ["agy", "login", "--status"]:
                return MagicMock(returncode=0, stdout=f"Signed in as {current_email['val']}\n", stderr="")
            if cmd[:2] == ["agy", "login"]:
                current_email["val"] = email_b
                return _login_b(cmd)
            if cmd[:3] == ["agy", "server", "status"]:
                return MagicMock(returncode=0, stdout="Status: inactive\n", stderr="")
            if cmd[:2] == ["busctl", "--user"]:
                return MagicMock(returncode=0, stdout="", stderr="")
            raise AssertionError(f"Unexpected call: {cmd}")

        with patch("core.accounts.subprocess.run", side_effect=_dynamic_runner):
            ok_add, msg_add = accounts.add_account("work", "Travail", no_browser=True)
        self.assertTrue(ok_add, msg_add)
        return tok_a, tok_b, email_a, email_b

    def test_switch_rotation_fail_closed_and_rollback(self) -> None:
        tok_a, tok_b, email_a, email_b = self._save_two_accounts()
        # Seed runtime caches and quota for work
        self.runtime_dir.mkdir(parents=True, exist_ok=True)
        quota_payload = {
            "ok": True,
            "updated_at": 1700000000.0,
            "gemini": {"five_hour_remaining_pct": 80.0},
            "third_party": {"five_hour_remaining_pct": 45.0},
        }
        (self.runtime_dir / "quota_cache.json").write_text(json.dumps(quota_payload), encoding="utf-8")
        (self.runtime_dir / "models_cache.json").write_text('{"models":[]}', encoding="utf-8")
        (self.runtime_dir / "waybar_cache.json").write_text('{"ts":1}', encoding="utf-8")

        # 1. Switch blocked when agy process is active
        self._add_fake_proc(555, ["agy", "-p", "work"])
        _, run_b = self._fake_subprocess_router(email=email_b)
        with patch("core.accounts.subprocess.run", side_effect=run_b):
            ok_blk, msg_blk = accounts.switch_account("perso")
        self.assertFalse(ok_blk)
        self.assertIn("555", msg_blk)
        (self.fake_proc / "555" / "cmdline").unlink()
        (self.fake_proc / "555").rmdir()

        # 2. Switch blocked when server active
        _, run_srv = self._fake_subprocess_router(email=email_b, server_out="Status: active\n")
        with patch("core.accounts.subprocess.run", side_effect=run_srv):
            ok_srv, _ = accounts.switch_account("perso")
        self.assertFalse(ok_srv)

        # 3. Switch blocked when keyring active
        _, run_kr = self._fake_subprocess_router(
            email=email_b,
            busctl_out="org.freedesktop.secrets 777 gnome-keyring arch :1.9 s - -\n",
        )
        with patch("core.accounts.subprocess.run", side_effect=run_kr):
            ok_kr, _ = accounts.switch_account("perso")
        self.assertFalse(ok_kr)

        # 4. Fail-closed on divergent live token with unverified email
        self.live_token.write_bytes(b"UNKNOWN_THIRD_ACCOUNT_TOKEN")
        _, run_unknown = self._fake_subprocess_router(email="stranger@other.org")
        with patch("core.accounts.subprocess.run", side_effect=run_unknown):
            ok_div, msg_div = accounts.switch_account("perso")
        self.assertFalse(ok_div)
        self.assertIn("divergent", msg_div.lower())
        self.assertEqual(self.live_token.read_bytes(), b"UNKNOWN_THIRD_ACCOUNT_TOKEN")

        # 5. OAuth rotation (same email_hmac) updates stored opaque copy of `work` then switches to `perso`
        tok_b_rotated = b"OPAQUE_SECRET_TOKEN_BRAVO_ROTATED_3333"
        self.live_token.write_bytes(tok_b_rotated)
        epoch_before = hook_fast.load_state()["account_epoch"]
        with patch("core.accounts.subprocess.run", side_effect=run_b):
            ok_sw, msg_sw = accounts.switch_account("perso")
        self.assertTrue(ok_sw, msg_sw)
        self.assertEqual(self.live_token.read_bytes(), tok_a)
        self.assertEqual((self.accounts_dir / "slots" / "work" / "token.opaque").read_bytes(), tok_b_rotated)
        self.assertEqual(hook_fast.load_state()["active_account_id"], "perso")
        self.assertGreater(hook_fast.load_state()["account_epoch"], epoch_before)
        # Runtime caches cleared and quota saved for `work`
        for cname in ("quota_cache.json", "models_cache.json", "waybar_cache.json"):
            self.assertFalse((self.runtime_dir / cname).exists())
        saved_q = self.runtime_dir / "quota_by_account" / "work.json"
        self.assertTrue(saved_q.is_file())
        self.assertEqual(stat.S_IMODE(os.lstat(saved_q).st_mode), 0o600)

        # 6. Rollback on write failure during switch (including rotated prev slot token!)
        tok_a_rot = b"OPAQUE_SECRET_TOKEN_ALPHA_ROTATED_4444"
        self.live_token.write_bytes(tok_a_rot)
        _, run_a = self._fake_subprocess_router(email=email_a)
        with patch("core.accounts.subprocess.run", side_effect=run_a), patch(
            "core.accounts._sync_state_account", side_effect=TimeoutError("busy")
        ):
            ok_rb, msg_rb = accounts.switch_account("work")
        self.assertFalse(ok_rb)
        self.assertIn("rollback", msg_rb.lower())
        self.assertEqual(self.live_token.read_bytes(), tok_a_rot)
        self.assertEqual((self.accounts_dir / "slots" / "perso" / "token.opaque").read_bytes(), tok_a)
        reg = json.loads((self.accounts_dir / "registry.json").read_text(encoding="utf-8"))
        self.assertEqual(reg["active_slot_id"], "perso")

        # 7. Zero leakage of raw tokens or raw emails + privacy_mode masks email_masked
        for secret_bytes in (tok_a, tok_b, tok_b_rotated, email_a.encode(), email_b.encode()):
            for path in (
                self.accounts_dir / "registry.json",
                hook_fast.STATE_PATH,
                saved_q,
            ):
                self.assertNotIn(secret_bytes, path.read_bytes(), f"Leak in {path}")

        with patch("core.accounts.subprocess.run", side_effect=run_a):
            ls_norm = accounts.list_accounts(privacy_mode=False)
            st_norm = accounts.get_account_status(privacy_mode=False)
            ls_priv = accounts.list_accounts(privacy_mode=True)
            st_priv = accounts.get_account_status(privacy_mode=True)
        for obj in (ls_norm, st_norm, ls_priv, st_priv):
            blob = json.dumps(obj)
            self.assertNotIn(email_a, blob)
            self.assertNotIn(email_b, blob)
            self.assertNotIn("OPAQUE_SECRET_TOKEN", blob)
        self.assertTrue(st_norm["email_masked"].startswith("al***@"))
        self.assertEqual(st_priv["email_masked"], "")
        self.assertTrue(all(s["email_masked"] == "" for s in ls_priv["slots"]))

    def test_add_account_never_logs_out_and_rolls_back(self) -> None:
        tok_a = b"OPAQUE_INITIAL_TOKEN"
        self.live_token.write_bytes(tok_a)
        calls, run_a = self._fake_subprocess_router(email="alice@gmail.com")
        with patch("core.accounts.subprocess.run", side_effect=run_a):
            self.assertTrue(accounts.save_current_account("perso", "Perso")[0])

        # KeyboardInterrupt during `agy login` restores live token, cleans backup, and re-raises
        seen_cmds: list[list[str]] = []

        def _interrupt_run(cmd, *args, **kwargs):
            seen_cmds.append(list(cmd))
            if cmd[:3] == ["agy", "login", "--status"]:
                return MagicMock(returncode=0, stdout="Signed in as alice@gmail.com\n", stderr="")
            if cmd[:3] == ["agy", "server", "status"]:
                return MagicMock(returncode=0, stdout="Status: inactive\n", stderr="")
            if cmd[:2] == ["busctl", "--user"]:
                return MagicMock(returncode=0, stdout="", stderr="")
            if cmd[:2] == ["agy", "login"]:
                self.assertFalse(self.live_token.exists())
                raise KeyboardInterrupt()
            raise AssertionError(f"Unexpected call: {cmd}")

        with patch("core.accounts.subprocess.run", side_effect=_interrupt_run):
            with self.assertRaises(KeyboardInterrupt):
                accounts.add_account("work", "Travail")
        self.assertEqual(self.live_token.read_bytes(), tok_a)
        self.assertFalse(any(c[:2] == ["agy", "logout"] for c in seen_cmds))
        self.assertEqual(list(self.accounts_dir.glob(".pending_restore.*")), [])

        # _atomic_write_bytes_0600 cleans temp file on KeyboardInterrupt
        target_file = self.accounts_dir / "test_ki.bin"
        with patch("core.accounts.os.replace", side_effect=KeyboardInterrupt()):
            with self.assertRaises(KeyboardInterrupt):
                accounts._atomic_write_bytes_0600(target_file, b"abc")
        self.assertEqual(list(self.accounts_dir.glob(".test_ki.bin.*")), [])

        # Non-zero exit from `agy login` restores live token cleanly
        def _fail_login(cmd, *args, **kwargs):
            seen_cmds.append(list(cmd))
            if cmd[:2] == ["agy", "login"] and "--status" not in cmd:
                return MagicMock(returncode=1)
            return run_a(cmd, *args, **kwargs)

        with patch("core.accounts.subprocess.run", side_effect=_fail_login):
            ok_fail, _ = accounts.add_account("work", "Travail")
        self.assertFalse(ok_fail)
        self.assertEqual(self.live_token.read_bytes(), tok_a)
        self.assertFalse(any(c[:2] == ["agy", "logout"] for c in seen_cmds))

    def test_save_refuses_overwrite_different_identity_and_remove_logout(self) -> None:
        tok_a, tok_b, email_a, email_b = self._save_two_accounts()

        # Refuse overwriting inactive `perso` while `work` is active with different email
        _, run_b = self._fake_subprocess_router(email=email_b)
        with patch("core.accounts.subprocess.run", side_effect=run_b):
            ok_ow, msg_ow = accounts.save_current_account("perso", "Overwrite")
        self.assertFalse(ok_ow)
        self.assertIn("identité", msg_ow.lower())
        self.assertEqual((self.accounts_dir / "slots" / "perso" / "token.opaque").read_bytes(), tok_a)

        # Refuse overwriting ACTIVE slot `work` with a different identity (unless --force)
        _, run_stranger = self._fake_subprocess_router(email="stranger@other.org")
        self.live_token.write_bytes(b"STRANGER_TOKEN_999")
        with patch("core.accounts.subprocess.run", side_effect=run_stranger):
            ok_act_ow, msg_act_ow = accounts.save_current_account("work", "Work")
            self.assertFalse(ok_act_ow)
            self.assertIn("--force", msg_act_ow)
            ok_dup_new, msg_dup = accounts.save_current_account("work", "Work", allow_identity_overwrite=True)
            self.assertTrue(ok_dup_new, msg_dup)
        reg_after_force = json.loads((self.accounts_dir / "registry.json").read_text(encoding="utf-8"))
        self.assertEqual(reg_after_force["slots"]["work"]["email_masked"], "st***@other.org")

        # Anti-duplicate on new slot creation (same email_hmac or token_sha256)
        with patch("core.accounts.subprocess.run", side_effect=run_stranger):
            ok_dup_slot, msg_dup_slot = accounts.save_current_account("dup_slot", "Dup")
            self.assertFalse(ok_dup_slot)
            self.assertIn("work", msg_dup_slot)

        # Rollback save_current_account when _sync_state_account fails
        before_work = (self.accounts_dir / "slots" / "work" / "token.opaque").read_bytes()
        self.live_token.write_bytes(b"NEW_WORK_TOKEN_ROLLBACK")
        with patch("core.accounts.subprocess.run", side_effect=run_stranger), patch(
            "core.accounts._sync_state_account", side_effect=TimeoutError("busy")
        ):
            ok_sv_rb, msg_sv_rb = accounts.save_current_account("work", "Work")
        self.assertFalse(ok_sv_rb)
        self.assertIn("rollback", msg_sv_rb.lower())
        self.assertEqual((self.accounts_dir / "slots" / "work" / "token.opaque").read_bytes(), before_work)
        self.live_token.write_bytes(before_work)

        # Refuse removing active slot `work`
        ok_rm_act, _ = accounts.remove_account("work")
        self.assertFalse(ok_rm_act)

        # Remove inactive slot `perso`
        ok_rm, _ = accounts.remove_account("perso")
        self.assertTrue(ok_rm)
        self.assertFalse((self.accounts_dir / "slots" / "perso").exists())

        # Logout clears active pointer and bumps epoch
        epoch_before = hook_fast.load_state()["account_epoch"]
        _, run_lo = self._fake_subprocess_router(email=email_b)
        with patch("core.accounts.subprocess.run", side_effect=run_lo):
            ok_lo, _ = accounts.logout_current_account()
        self.assertTrue(ok_lo)
        self.assertFalse(self.live_token.exists())
        st = hook_fast.load_state()
        self.assertEqual(st["active_account_id"], "")
        self.assertEqual(st["active_account_label"], "")
        self.assertGreater(st["account_epoch"], epoch_before)
        reg = json.loads((self.accounts_dir / "registry.json").read_text(encoding="utf-8"))
        self.assertEqual(reg["active_slot_id"], "")

    def test_epoch_invalidates_cooldown_and_snapshot_cache_and_waybar(self) -> None:
        # Mark 3P cooldown at epoch 0
        hook_fast.update_state(lambda s: s.update({"account_epoch": 0, "active_account_id": "perso", "active_account_label": "Perso"}))
        model_router.mark_third_party_cooldown(300.0)
        self.assertTrue(model_router.is_third_party_in_cooldown())

        # Bump epoch -> cooldown automatically invalidated
        hook_fast.update_state(lambda s: s.update({"account_epoch": 1, "active_account_id": "work", "active_account_label": "Travail"}))
        self.assertFalse(model_router.is_third_party_in_cooldown())

        # invalidate_models_cache removes cache file
        self.runtime_dir.mkdir(parents=True, exist_ok=True)
        model_router.MODELS_CACHE_PATH.write_text('{"models":[]}', encoding="utf-8")
        model_router.invalidate_models_cache()
        self.assertFalse(model_router.MODELS_CACHE_PATH.exists())

        # collect_snapshot invalidates _SNAPSHOT_SLOW_CACHE when account_epoch changes
        with patch.object(telemetry, "_list_conversations_raw", return_value=([], {})) as m_list, patch.object(
            telemetry, "collect_usage_summary", return_value={"quota": {"ok": False}}
        ):
            s1 = telemetry.collect_snapshot(force_refresh=False)
            s2 = telemetry.collect_snapshot(force_refresh=False)
            self.assertEqual(m_list.call_count, 1)
            hook_fast.update_state(lambda st: st.update({"account_epoch": 2}))
            s3 = telemetry.collect_snapshot(force_refresh=False)
            self.assertEqual(m_list.call_count, 2)
        self.assertEqual(s1["account"]["id"], "work")
        self.assertEqual(s2["account"]["epoch"], 1)
        self.assertEqual(s3["account"]["epoch"], 2)

        # write_waybar_cache includes Compte line only when account configured
        wb_with = telemetry.write_waybar_cache({
            "account": {"id": "work", "label": "Travail", "email_masked": "bo***@example.com"},
            "privacy_mode": False,
        })
        self.assertIn("Compte : Travail (bo***@example.com)", wb_with["tooltip"])
        wb_priv = telemetry.write_waybar_cache({
            "account": {"id": "work", "label": "Travail", "email_masked": "bo***@example.com"},
            "privacy_mode": True,
        })
        self.assertIn("Compte : Travail", wb_priv["tooltip"])
        self.assertNotIn("bo***@", wb_priv["tooltip"])
        wb_empty = telemetry.write_waybar_cache({"account": {"id": "", "label": "", "email_masked": ""}})
        self.assertNotIn("Compte :", wb_empty["tooltip"])

    def test_cross_account_quota_discard_fast_path_and_diagnostics(self) -> None:
        # 1. Cross-account quota poisoning prevention
        hook_fast.update_state(lambda s: s.update({"active_account_id": "perso", "active_account_label": "Perso", "account_epoch": 5}))
        self.assertFalse(accounts.save_quota_snapshot_for_active({"ok": True}, expected_epoch=4))
        self.assertTrue(accounts.save_quota_snapshot_for_active({"ok": True, "updated_at": float("nan")}, expected_epoch=5))

        # Non-finite quota_updated_at sanitized to 0.0 in list_accounts + registry_error exposed
        self.accounts_dir.mkdir(parents=True, exist_ok=True)
        (self.accounts_dir / "registry.json").write_text(
            json.dumps({
                "version": 1,
                "salt_hex": "a" * 64,
                "active_slot_id": "perso",
                "account_epoch": 7,
                "slots": {"perso": {"label": "Perso", "email_masked": "", "email_hmac": "", "token_sha256": "b" * 64}},
            }),
            encoding="utf-8",
        )
        ls_nan = accounts.list_accounts()
        self.assertEqual(ls_nan["slots"][0]["quota_updated_at"], 0.0)

        # Post-reboot model_router epoch fallback reads registry.json when state.json has 0
        hook_fast.update_state(lambda s: s.update({"account_epoch": 0}))
        self.assertEqual(model_router._current_account_epoch(), 7)

        # refresh_account_quota discards stale response if epoch changes mid-command
        usage_json = json.dumps({
            "status": "SUCCESS",
            "command": {"data": {"groups": [{"name": "Gemini", "buckets": [{"window": "5h", "remaining_fraction": 0.5}]}]}},
        })

        def _fake_usage_with_switch(*args, **kwargs):
            hook_fast.update_state(lambda s: s.update({"account_epoch": 9}))
            return MagicMock(returncode=0, stdout=usage_json, stderr="")

        with patch("core.telemetry.subprocess.run", side_effect=_fake_usage_with_switch):
            q_res = telemetry.refresh_account_quota(force=True)
        self.assertFalse(q_res.get("ok"))
        self.assertFalse((self.runtime_dir / "quota_cache.json").exists())

        # 2. switch_account fast-path resyncs stale state.json and runs refresh outside accounts.lock
        tok = b"SAME_TOKEN_FASTPATH"
        self.live_token.write_bytes(tok)
        _, runner = self._fake_subprocess_router(email="alice@gmail.com")
        with patch("core.accounts.subprocess.run", side_effect=runner):
            self.assertTrue(accounts.save_current_account("perso", "Perso", allow_identity_overwrite=True)[0])
        # Simulate tmpfs reboot clearing state.json
        hook_fast.STATE_PATH.unlink(missing_ok=True)
        lock_was_free = {"ok": False}

        def _check_unlocked():
            with accounts.try_shared_accounts_lock() as ok_sh:
                lock_was_free["ok"] = ok_sh
            return " (test refresh)"

        with patch("core.accounts.subprocess.run", side_effect=runner), patch(
            "core.accounts._refresh_after_switch", side_effect=_check_unlocked
        ):
            ok_fp, msg_fp = accounts.switch_account("perso", refresh=True)
        self.assertTrue(ok_fp, msg_fp)
        self.assertTrue(lock_was_free["ok"])
        self.assertEqual(hook_fast.load_state()["active_account_id"], "perso")

        # 3. Diagnostics surface pending_restore_files & registry_error
        (self.accounts_dir / ".pending_restore.abc").write_bytes(b"backup")
        (self.accounts_dir / "registry.json").write_text("{bad json", encoding="utf-8")
        with patch("core.accounts.subprocess.run", side_effect=runner):
            st_diag = accounts.get_account_status()
            ls_diag = accounts.list_accounts()
        self.assertEqual(st_diag["pending_restore_files"], [".pending_restore.abc"])
        self.assertTrue(st_diag["registry_error"])
        self.assertTrue(ls_diag["registry_error"])

    def test_panel_cli_accepts_accounts_tab(self) -> None:
        res = subprocess.run(
            [sys.executable, str(ROOT / "bin" / "agentic"), "panel", "--tab", "accounts", "--help"],
            capture_output=True,
            text=True,
            timeout=10,
            check=False,
        )
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertIn("accounts", res.stdout)

    def test_list_accounts_pending_restore_server_status_and_clean_label(self) -> None:
        self.accounts_dir.mkdir(parents=True, mode=0o700)
        (self.accounts_dir / ".pending_restore.xyz").write_bytes(b"backup")

        # Default include_server_status=False: zero `agy server status` subprocess, honest None
        calls_fast, run_fast = self._fake_subprocess_router(server_out="Status: active (PID 42)\n")
        with patch("core.accounts.subprocess.run", side_effect=run_fast):
            ls_fast = accounts.list_accounts()
        self.assertEqual(ls_fast["pending_restore_files"], [".pending_restore.xyz"])
        self.assertIsNone(ls_fast["server_active"])
        self.assertEqual(ls_fast["server_detail"], "")
        self.assertFalse(any(c[:3] == ["agy", "server", "status"] for c in calls_fast))

        # include_server_status=True: queries `agy server status` and reports bool + detail
        calls_srv, run_srv = self._fake_subprocess_router(server_out="Status: active (PID 42)\n")
        with patch("core.accounts.subprocess.run", side_effect=run_srv):
            ls_srv = accounts.list_accounts(include_server_status=True)
        self.assertEqual(ls_srv["pending_restore_files"], [".pending_restore.xyz"])
        self.assertTrue(ls_srv["server_active"])
        self.assertIn("active", ls_srv["server_detail"].lower())
        self.assertTrue(any(c[:3] == ["agy", "server", "status"] for c in calls_srv))

        # _clean_label strips ANSI escapes and control chars before whitespace normalization
        self.assertEqual(accounts._clean_label("\x1b[31mPerso\x1b[0m\x07\n  Pro\t\x7f\x00"), "Perso Pro")
        self.assertEqual(accounts._clean_label("\x1b[?25l\x00\x07\x7f\x1b[0m", fallback="slot1"), "slot1")

    def test_account_add_accepts_dash_prefixed_label_via_equals(self) -> None:
        res = subprocess.run(
            [sys.executable, str(ROOT / "bin" / "agentic"), "account", "add", "--label=--no-browser", "--help"],
            capture_output=True,
            text=True,
            timeout=10,
            check=False,
        )
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertIn("--label", res.stdout)


class TestUnifiedAuthBundle(_AccountsTestBase):
    def _bundle_paths(self) -> tuple[Path, Path, Path]:
        paths = accounts._live_auth_paths()
        return paths["legacy"], paths["unified"], paths["marker"]

    def test_unified_login_roundtrip_and_gemini_parent_layout(self) -> None:
        # Simulate real ~/.gemini/antigravity-cli layout without modifying ~/.gemini perms (0o755)
        fake_gemini = self.base / ".gemini"
        fake_gemini.mkdir(mode=0o755)
        os.chmod(fake_gemini, 0o755)
        fake_cli_dir = fake_gemini / "antigravity-cli"
        fake_cli_dir.mkdir(mode=0o700)
        legacy_path = fake_cli_dir / "antigravity-oauth-token"
        unified_path = fake_cli_dir / "antigravity-oauth-token-unified"
        marker_path = fake_gemini / "antigravity-unified-session"

        tok_1 = b"L" * 564
        tok_2 = b"U" * 634
        email_1 = "alice.one@gmail.com"
        email_2 = "bob.two@gmail.com"

        with patch.object(accounts, "LIVE_TOKEN_PATH", legacy_path):
            paths = accounts._live_auth_paths()
            self.assertEqual(paths["legacy"], legacy_path)
            self.assertEqual(paths["unified"], unified_path)
            self.assertEqual(paths["marker"], marker_path)

            # Save slot 1 as legacy-only
            legacy_path.write_bytes(tok_1)
            os.chmod(legacy_path, 0o600)
            _, run_1 = self._fake_subprocess_router(email=email_1)
            with patch("core.accounts.subprocess.run", side_effect=run_1):
                ok_s1, msg_s1 = accounts.save_current_account("1", "Compte 1")
            self.assertTrue(ok_s1, msg_s1)

            # Exact production bug reproduction: `agy login` writes unified (634 B) + marker (0 B) only
            cur_email = {"val": email_1}

            def _runner(cmd, *args, **kwargs):
                if cmd[:3] == ["agy", "login", "--status"]:
                    return MagicMock(returncode=0, stdout=f"Signed in as {cur_email['val']}\n", stderr="")
                if cmd[:3] == ["agy", "server", "status"]:
                    return MagicMock(returncode=0, stdout="Status: inactive\n", stderr="")
                if cmd[:2] == ["busctl", "--user"]:
                    return MagicMock(returncode=0, stdout="", stderr="")
                if cmd[:2] == ["agy", "login"]:
                    self.assertFalse(legacy_path.exists())
                    unified_path.write_bytes(tok_2)
                    os.chmod(unified_path, 0o600)
                    marker_path.write_bytes(b"")
                    os.chmod(marker_path, 0o600)
                    cur_email["val"] = email_2
                    return MagicMock(returncode=0)
                raise AssertionError(f"Unexpected call: {cmd}")

            with patch("core.accounts.subprocess.run", side_effect=_runner):
                ok_add, msg_add = accounts.add_account("2", "Compte 2", no_browser=True)
            self.assertTrue(ok_add, msg_add)

            # Slot 2 persisted with unified + empty marker (0o600), active, no pending restore dirs
            s2_dir = self.accounts_dir / "slots" / "2"
            self.assertFalse((s2_dir / "token.opaque").exists())
            self.assertEqual((s2_dir / "token-unified.opaque").read_bytes(), tok_2)
            self.assertEqual((s2_dir / "unified-session.marker").read_bytes(), b"")
            self.assertEqual(stat.S_IMODE(os.lstat(s2_dir / "token-unified.opaque").st_mode), 0o600)
            self.assertEqual(stat.S_IMODE(os.lstat(s2_dir / "unified-session.marker").st_mode), 0o600)
            self.assertEqual(list(self.accounts_dir.glob(".pending_restore.*")), [])
            self.assertEqual(stat.S_IMODE(os.lstat(fake_gemini).st_mode), 0o755)

            reg = json.loads((self.accounts_dir / "registry.json").read_text(encoding="utf-8"))
            self.assertEqual(reg["active_slot_id"], "2")
            self.assertEqual(reg["slots"]["2"]["auth_files"], ["marker", "unified"])
            self.assertEqual(reg["slots"]["1"]["auth_files"], ["legacy"])

            with patch("core.accounts.subprocess.run", side_effect=_runner):
                st2 = accounts.get_account_status()
                ls2 = accounts.list_accounts()
            self.assertTrue(st2["live_token_present"])
            self.assertEqual(st2["live_auth_files"], ["marker", "unified"])
            self.assertTrue(st2["token_matches_active"])
            self.assertTrue(all(s["has_token"] for s in ls2["slots"]))

            # Switch 2 -> 1: unified + marker removed from live, legacy restored
            with patch("core.accounts.subprocess.run", side_effect=_runner):
                ok_21, msg_21 = accounts.switch_account("1")
            self.assertTrue(ok_21, msg_21)
            self.assertEqual(legacy_path.read_bytes(), tok_1)
            self.assertEqual(stat.S_IMODE(os.lstat(legacy_path).st_mode), 0o600)
            self.assertFalse(unified_path.exists())
            self.assertFalse(marker_path.exists())
            with patch("core.accounts.subprocess.run", side_effect=_runner):
                st1 = accounts.get_account_status()
            self.assertEqual(st1["live_auth_files"], ["legacy"])
            self.assertTrue(st1["token_matches_active"])

            # Switch 1 -> 2: legacy removed from live, unified + 0-byte marker restored
            cur_email["val"] = email_1
            with patch("core.accounts.subprocess.run", side_effect=_runner):
                ok_12, msg_12 = accounts.switch_account("2")
            self.assertTrue(ok_12, msg_12)
            self.assertFalse(legacy_path.exists())
            self.assertEqual(unified_path.read_bytes(), tok_2)
            self.assertEqual(marker_path.read_bytes(), b"")
            self.assertEqual(stat.S_IMODE(os.lstat(unified_path).st_mode), 0o600)
            self.assertEqual(stat.S_IMODE(os.lstat(marker_path).st_mode), 0o600)

    def test_add_account_rollback_cleans_orphan_unified_and_marker(self) -> None:
        legacy_path, unified_path, marker_path = self._bundle_paths()
        tok_1 = b"LEGACY_ONE_564"
        tok_new = b"UNIFIED_NEW_634"
        email_1 = "alice.dup@gmail.com"
        legacy_path.write_bytes(tok_1)

        _, run_1 = self._fake_subprocess_router(email=email_1)
        with patch("core.accounts.subprocess.run", side_effect=run_1):
            self.assertTrue(accounts.save_current_account("1", "Compte 1")[0])

        # 1. Duplicate account (same email_hmac) after `agy login` wrote unified + marker
        def _dup_runner(cmd, *args, **kwargs):
            if cmd[:2] == ["agy", "login"] and "--status" not in cmd:
                unified_path.write_bytes(tok_new)
                marker_path.write_bytes(b"")
                return MagicMock(returncode=0)
            return run_1(cmd, *args, **kwargs)

        with patch("core.accounts.subprocess.run", side_effect=_dup_runner):
            ok_dup, msg_dup = accounts.add_account("2", "Compte 2")
        self.assertFalse(ok_dup)
        self.assertIn("al***@gmail.com", msg_dup)
        self.assertIn("slot '1'", msg_dup)
        self.assertIn("--no-browser", msg_dup)
        self.assertEqual(legacy_path.read_bytes(), tok_1)
        self.assertFalse(unified_path.exists())
        self.assertFalse(marker_path.exists())
        self.assertFalse((self.accounts_dir / "slots" / "2").exists())
        self.assertEqual(list(self.accounts_dir.glob(".pending_restore.*")), [])

        # 2. Non-zero exit from `agy login` after writing unified + marker
        # 1b. Duplicate token_sha256 when `agy login --status` returns no email -> uses 'identique'
        def _dup_sha_runner(cmd, *args, **kwargs):
            if cmd[:3] == ["agy", "login", "--status"]:
                return MagicMock(returncode=1, stdout="", stderr="")
            if cmd[:2] == ["agy", "login"]:
                legacy_path.write_bytes(tok_1)
                return MagicMock(returncode=0)
            return run_1(cmd, *args, **kwargs)

        with patch("core.accounts.subprocess.run", side_effect=_dup_sha_runner):
            ok_dup_sha, msg_dup_sha = accounts.add_account("2", "Compte 2")
        self.assertFalse(ok_dup_sha)
        self.assertIn("(identique)", msg_dup_sha)
        self.assertIn("slot '1'", msg_dup_sha)
        self.assertEqual(legacy_path.read_bytes(), tok_1)
        self.assertFalse(unified_path.exists())
        self.assertFalse(marker_path.exists())

        def _fail_runner(cmd, *args, **kwargs):
            if cmd[:2] == ["agy", "login"] and "--status" not in cmd:
                unified_path.write_bytes(tok_new)
                marker_path.write_bytes(b"")
                return MagicMock(returncode=1)
            return run_1(cmd, *args, **kwargs)

        with patch("core.accounts.subprocess.run", side_effect=_fail_runner):
            ok_fail, _ = accounts.add_account("2", "Compte 2")
        self.assertFalse(ok_fail)
        self.assertEqual(legacy_path.read_bytes(), tok_1)
        self.assertFalse(unified_path.exists())
        self.assertFalse(marker_path.exists())
        self.assertEqual(list(self.accounts_dir.glob(".pending_restore.*")), [])

        # 3. KeyboardInterrupt after `agy login` wrote unified + marker
        def _ki_runner(cmd, *args, **kwargs):
            if cmd[:2] == ["agy", "login"] and "--status" not in cmd:
                unified_path.write_bytes(tok_new)
                marker_path.write_bytes(b"")
                raise KeyboardInterrupt()
            return run_1(cmd, *args, **kwargs)

        with patch("core.accounts.subprocess.run", side_effect=_ki_runner):
            with self.assertRaises(KeyboardInterrupt):
                accounts.add_account("2", "Compte 2")
        self.assertEqual(legacy_path.read_bytes(), tok_1)
        self.assertFalse(unified_path.exists())
        self.assertFalse(marker_path.exists())
        self.assertEqual(list(self.accounts_dir.glob(".pending_restore.*")), [])

        # 4. Empty initial live state: failed login still removes orphan unified + marker
        legacy_path.unlink()
        reg_path = self.accounts_dir / "registry.json"
        reg = json.loads(reg_path.read_text(encoding="utf-8"))
        reg["active_slot_id"] = ""
        reg_path.write_text(json.dumps(reg), encoding="utf-8")
        with patch("core.accounts.subprocess.run", side_effect=_fail_runner):
            ok_empty_fail, _ = accounts.add_account("2", "Compte 2")
        self.assertFalse(ok_empty_fail)
        self.assertFalse(legacy_path.exists())
        self.assertFalse(unified_path.exists())
        self.assertFalse(marker_path.exists())

    def test_legacy_slot_compatibility_and_unified_rotation_transition(self) -> None:
        legacy_path, unified_path, marker_path = self._bundle_paths()
        tok_1 = b"LEGACY_EXISTING_SLOT_1"
        tok_1_uni = b"UNIFIED_FOR_SLOT_1"
        email_1 = "alice.legacy@gmail.com"
        salt_hex = "c" * 64
        email_hmac = accounts._compute_email_hmac(email_1, salt_hex)

        # Pre-seed an existing pre-fix slot 1 (token.opaque only, no auth_files key, raw sha256)
        s1_dir = self.accounts_dir / "slots" / "1"
        s1_dir.mkdir(parents=True, mode=0o700)
        os.chmod(self.accounts_dir, 0o700)
        os.chmod(self.accounts_dir / "slots", 0o700)
        (s1_dir / "token.opaque").write_bytes(tok_1)
        os.chmod(s1_dir / "token.opaque", 0o600)
        self.assertEqual(accounts._bundle_sha256({"legacy": tok_1}), accounts._sha256_hex(tok_1))

        reg_data = {
            "version": 1,
            "salt_hex": salt_hex,
            "active_slot_id": "1",
            "account_epoch": 1,
            "slots": {
                "1": {
                    "label": "Compte 1",
                    "email_masked": "al***@gmail.com",
                    "email_hmac": email_hmac,
                    "token_sha256": accounts._sha256_hex(tok_1),
                    "created_at": 1700000000.0,
                    "last_used_at": 1700000000.0,
                }
            },
        }
        (self.accounts_dir / "registry.json").write_text(json.dumps(reg_data), encoding="utf-8")
        os.chmod(self.accounts_dir / "registry.json", 0o600)

        # Live now has legacy + unified + marker for the SAME email_hmac
        legacy_path.write_bytes(tok_1)
        unified_path.write_bytes(tok_1_uni)
        marker_path.write_bytes(b"")
        _, run_1 = self._fake_subprocess_router(email=email_1)

        # Rollback during transition restores slot 1 back to legacy-only (prunes unified + marker)
        with patch("core.accounts.subprocess.run", side_effect=run_1), patch(
            "core.accounts._sync_state_account", side_effect=TimeoutError("busy")
        ):
            ok_rb, msg_rb = accounts.switch_account("1")
        self.assertFalse(ok_rb)
        self.assertIn("rollback", msg_rb.lower())
        self.assertEqual((s1_dir / "token.opaque").read_bytes(), tok_1)
        self.assertFalse((s1_dir / "token-unified.opaque").exists())
        self.assertFalse((s1_dir / "unified-session.marker").exists())

        # Successful transition saves all 3 roles into slot 1 without --force and keeps live intact
        with patch("core.accounts.subprocess.run", side_effect=run_1):
            ok_tr, msg_tr = accounts.switch_account("1")
        self.assertTrue(ok_tr, msg_tr)
        self.assertEqual((s1_dir / "token.opaque").read_bytes(), tok_1)
        self.assertEqual((s1_dir / "token-unified.opaque").read_bytes(), tok_1_uni)
        self.assertEqual((s1_dir / "unified-session.marker").read_bytes(), b"")
        self.assertEqual(legacy_path.read_bytes(), tok_1)
        self.assertEqual(unified_path.read_bytes(), tok_1_uni)
        self.assertEqual(marker_path.read_bytes(), b"")
        reg_after = json.loads((self.accounts_dir / "registry.json").read_text(encoding="utf-8"))
        self.assertEqual(reg_after["slots"]["1"]["auth_files"], ["legacy", "marker", "unified"])
        self.assertEqual(
            reg_after["slots"]["1"]["token_sha256"],
            accounts._bundle_sha256({"legacy": tok_1, "unified": tok_1_uni, "marker": b""}),
        )

    def test_marker_only_not_connected_and_symlinks_rejected_and_pending_dir_detected(self) -> None:
        legacy_path, unified_path, marker_path = self._bundle_paths()
        secret = self.base / "secret_target"
        secret.write_bytes(b"SENSITIVE")

        # Marker alone is NOT considered connected
        marker_path.write_bytes(b"")
        _, runner = self._fake_subprocess_router(email="alice@gmail.com")
        with patch("core.accounts.subprocess.run", side_effect=runner):
            ok_mk, _ = accounts.save_current_account("1", "One")
            st_mk = accounts.get_account_status()
        self.assertFalse(ok_mk)
        self.assertFalse(st_mk["live_token_present"])
        self.assertEqual(st_mk["live_auth_files"], ["marker"])
        marker_path.unlink()

        # Symlink on unified token rejected
        unified_path.symlink_to(secret)
        with patch("core.accounts.subprocess.run", side_effect=runner):
            ok_us, msg_us = accounts.save_current_account("1", "One")
            st_us = accounts.get_account_status()
        self.assertFalse(ok_us)
        self.assertIn("symbolique", msg_us.lower())
        self.assertIn("symbolique", st_us["live_token_error"].lower())
        unified_path.unlink()

        # Symlink on unified session marker rejected
        unified_path.write_bytes(b"VALID_UNIFIED")
        marker_path.symlink_to(secret)
        with patch("core.accounts.subprocess.run", side_effect=runner):
            ok_ms, msg_ms = accounts.save_current_account("1", "One")
        self.assertFalse(ok_ms)
        self.assertIn("symbolique", msg_ms.lower())
        marker_path.unlink()

        # Override constants respected
        alt_uni = self.base / "alt-unified"
        alt_mk = self.base / "alt-marker"
        alt_uni.write_bytes(b"ALT_UNI")
        alt_mk.write_bytes(b"")
        unified_path.unlink()
        with patch.object(accounts, "LIVE_UNIFIED_TOKEN_PATH", alt_uni), patch.object(
            accounts, "LIVE_UNIFIED_MARKER_PATH", alt_mk
        ), patch("core.accounts.subprocess.run", side_effect=runner):
            ok_alt, msg_alt = accounts.save_current_account("1", "One")
        self.assertTrue(ok_alt, msg_alt)
        self.assertEqual((self.accounts_dir / "slots" / "1" / "token-unified.opaque").read_bytes(), b"ALT_UNI")
        self.assertEqual((self.accounts_dir / "slots" / "1" / "unified-session.marker").read_bytes(), b"")

        # Symlink on slot token-unified.opaque causes has_token=False & switch failure
        s1_uni = self.accounts_dir / "slots" / "1" / "token-unified.opaque"
        s1_uni.unlink()
        s1_uni.symlink_to(secret)
        self.assertFalse(accounts.list_accounts()["slots"][0]["has_token"])
        with patch("core.accounts.subprocess.run", side_effect=runner):
            ok_sw_sym, msg_sw_sym = accounts.switch_account("1")
        self.assertFalse(ok_sw_sym)
        self.assertIn("symbolique", msg_sw_sym.lower())

        # _list_pending_restore_files detects directories matching .pending_restore.*
        pending_dir = self.accounts_dir / ".pending_restore.dir123"
        pending_dir.mkdir(mode=0o700)
        self.assertIn(".pending_restore.dir123", accounts._list_pending_restore_files())

        # Symlink on slot unified-session.marker also causes has_token=False
        s1_uni.unlink()
        s1_uni.write_bytes(b"ALT_UNI")
        s1_mk = self.accounts_dir / "slots" / "1" / "unified-session.marker"
        s1_mk.unlink()
        s1_mk.symlink_to(secret)
        self.assertFalse(accounts._slot_token_exists_secure("1"))

    def test_switch_rollback_second_file_failure_and_registry_interrupt(self) -> None:
        legacy_path, unified_path, marker_path = self._bundle_paths()
        tok_1 = b"LEGACY_1_ORIG"
        tok_2 = b"UNIFIED_2_ORIG"
        email_1 = "alice.sw@gmail.com"
        email_2 = "bob.sw@gmail.com"

        legacy_path.write_bytes(tok_1)
        _, run_1 = self._fake_subprocess_router(email=email_1)
        with patch("core.accounts.subprocess.run", side_effect=run_1):
            self.assertTrue(accounts.save_current_account("1", "One")[0])

        # Enroll slot 2 as unified + marker
        cur_email = {"val": email_1}

        def _dyn_runner(cmd, *args, **kwargs):
            if cmd[:3] == ["agy", "login", "--status"]:
                return MagicMock(returncode=0, stdout=f"Signed in as {cur_email['val']}\n", stderr="")
            if cmd[:3] == ["agy", "server", "status"]:
                return MagicMock(returncode=0, stdout="Status: inactive\n", stderr="")
            if cmd[:2] == ["busctl", "--user"]:
                return MagicMock(returncode=0, stdout="", stderr="")
            if cmd[:2] == ["agy", "login"]:
                unified_path.write_bytes(tok_2)
                marker_path.write_bytes(b"")
                cur_email["val"] = email_2
                return MagicMock(returncode=0)
            raise AssertionError(f"Unexpected call: {cmd}")

        with patch("core.accounts.subprocess.run", side_effect=_dyn_runner):
            self.assertTrue(accounts.add_account("2", "Two")[0])
            self.assertTrue(accounts.switch_account("1")[0])
        cur_email["val"] = email_1

        # 1. switch_account legacy -> unified with _sync_state_account failure restores legacy & deletes unified+marker
        with patch("core.accounts.subprocess.run", side_effect=_dyn_runner), patch(
            "core.accounts._sync_state_account", side_effect=TimeoutError("busy")
        ):
            ok_rb, msg_rb = accounts.switch_account("2")
        self.assertFalse(ok_rb)
        self.assertIn("rollback", msg_rb.lower())
        self.assertEqual(legacy_path.read_bytes(), tok_1)
        self.assertFalse(unified_path.exists())
        self.assertFalse(marker_path.exists())
        reg_after = json.loads((self.accounts_dir / "registry.json").read_text(encoding="utf-8"))
        self.assertEqual(reg_after["active_slot_id"], "1")

        # 2. Failure writing 2nd file in _apply_live_auth_bundle restores previous live bundle
        real_atomic = accounts._atomic_write_bytes_0600
        write_calls = {"n": 0}

        def _fail_second_write(path: Path, data: bytes, *, secure_parent: bool = True):
            write_calls["n"] += 1
            if write_calls["n"] == 2:
                raise OSError("disk full")
            return real_atomic(path, data, secure_parent=secure_parent)

        with patch("core.accounts._atomic_write_bytes_0600", side_effect=_fail_second_write):
            with self.assertRaises(OSError):
                accounts._apply_live_auth_bundle({"unified": tok_2, "marker": b""})
        self.assertEqual(legacy_path.read_bytes(), tok_1)
        self.assertFalse(unified_path.exists())
        self.assertFalse(marker_path.exists())

        # 3. Failure writing 2nd file in _write_slot_auth_bundle still fsyncs slot_dir in finally
        s2_dir = self.accounts_dir / "slots" / "2"
        write_calls["n"] = 0
        fsync_targets: list[Path] = []
        real_fsync = accounts._fsync_dir

        def _spy_fsync(path: Path):
            fsync_targets.append(path)
            return real_fsync(path)

        with patch("core.accounts._atomic_write_bytes_0600", side_effect=_fail_second_write), patch(
            "core.accounts._fsync_dir", side_effect=_spy_fsync
        ):
            with self.assertRaises(OSError):
                accounts._write_slot_auth_bundle(s2_dir, {"unified": b"NEW_UNI", "marker": b""})
        self.assertIn(s2_dir, fsync_targets)

        # 4. KeyboardInterrupt after os.replace inside _save_registry triggers registry.json rollback
        reg_before_text = (self.accounts_dir / "registry.json").read_text(encoding="utf-8")
        real_fsync_reg = accounts._fsync_dir
        ki_state = {"armed": False, "fired": False}
        real_replace = accounts.os.replace

        def _arm_on_registry_replace(src, dst):
            res = real_replace(src, dst)
            if Path(dst) == accounts.REGISTRY_PATH and not ki_state["fired"]:
                ki_state["armed"] = True
            return res

        def _ki_on_registry_fsync(path: Path):
            if ki_state["armed"] and not ki_state["fired"] and path == accounts.ACCOUNTS_DIR:
                ki_state["fired"] = True
                raise KeyboardInterrupt()
            return real_fsync_reg(path)

        with patch("core.accounts.subprocess.run", side_effect=_dyn_runner), patch(
            "core.accounts.os.replace", side_effect=_arm_on_registry_replace
        ), patch("core.accounts._fsync_dir", side_effect=_ki_on_registry_fsync):
            with self.assertRaises(KeyboardInterrupt):
                accounts.switch_account("2")
        self.assertTrue(ki_state["fired"])
        self.assertEqual((self.accounts_dir / "registry.json").read_text(encoding="utf-8"), reg_before_text)
        self.assertEqual(legacy_path.read_bytes(), tok_1)
        self.assertFalse(unified_path.exists())
        self.assertFalse(marker_path.exists())

    def test_add_account_real_rotation_marker_only_postcommit_warn_and_logout_remove(self) -> None:
        legacy_path, unified_path, marker_path = self._bundle_paths()
        tok_1_leg = b"L1" * 20
        tok_1_uni = b"U1" * 20
        tok_2_uni = b"U2" * 20
        email_1 = "alice.real@gmail.com"
        email_2 = "bob.real@gmail.com"
        salt_hex = "d" * 64
        hmac_1 = accounts._compute_email_hmac(email_1, salt_hex)

        # Pre-seed slot 1 legacy-only while live already has legacy + unified + marker for same email_hmac
        s1_dir = self.accounts_dir / "slots" / "1"
        s1_dir.mkdir(parents=True, mode=0o700)
        os.chmod(self.accounts_dir, 0o700)
        os.chmod(self.accounts_dir / "slots", 0o700)
        (s1_dir / "token.opaque").write_bytes(tok_1_leg)
        os.chmod(s1_dir / "token.opaque", 0o600)
        reg_init = {
            "version": 1,
            "salt_hex": salt_hex,
            "active_slot_id": "1",
            "account_epoch": 1,
            "slots": {
                "1": {
                    "label": "Compte 1",
                    "email_masked": "al***@gmail.com",
                    "email_hmac": hmac_1,
                    "token_sha256": accounts._sha256_hex(tok_1_leg),
                    "created_at": 1700000000.0,
                    "last_used_at": 1700000000.0,
                }
            },
        }
        (self.accounts_dir / "registry.json").write_text(json.dumps(reg_init), encoding="utf-8")
        os.chmod(self.accounts_dir / "registry.json", 0o600)

        legacy_path.write_bytes(tok_1_leg)
        unified_path.write_bytes(tok_1_uni)
        marker_path.write_bytes(b"")

        # 1. add_account where `agy login` writes only marker (0 B) -> fails, cleans marker, restores full slot 1 bundle
        def _marker_only_runner(cmd, *args, **kwargs):
            if cmd[:3] == ["agy", "login", "--status"]:
                return MagicMock(returncode=0, stdout=f"Signed in as {email_1}\n", stderr="")
            if cmd[:3] == ["agy", "server", "status"]:
                return MagicMock(returncode=0, stdout="Status: inactive\n", stderr="")
            if cmd[:2] == ["busctl", "--user"]:
                return MagicMock(returncode=0, stdout="", stderr="")
            if cmd[:2] == ["agy", "login"]:
                self.assertFalse(legacy_path.exists())
                self.assertFalse(unified_path.exists())
                self.assertFalse(marker_path.exists())
                marker_path.write_bytes(b"")
                return MagicMock(returncode=0)
            raise AssertionError(f"Unexpected call: {cmd}")

        with patch("core.accounts.subprocess.run", side_effect=_marker_only_runner):
            ok_mk, msg_mk = accounts.add_account("2", "Compte 2")
        self.assertFalse(ok_mk)
        self.assertIn("aucun nouveau token", msg_mk.lower())
        # Slot 1 was rotated to legacy + unified + marker and live restored completely
        self.assertEqual((s1_dir / "token.opaque").read_bytes(), tok_1_leg)
        self.assertEqual((s1_dir / "token-unified.opaque").read_bytes(), tok_1_uni)
        self.assertEqual((s1_dir / "unified-session.marker").read_bytes(), b"")
        self.assertEqual(legacy_path.read_bytes(), tok_1_leg)
        self.assertEqual(unified_path.read_bytes(), tok_1_uni)
        self.assertEqual(marker_path.read_bytes(), b"")
        self.assertEqual(list(self.accounts_dir.glob(".pending_restore.*")), [])

        # 2. KeyboardInterrupt in _save_registry after os.replace during add_account rolls back reg & prev_dir rotation
        (s1_dir / "token-unified.opaque").unlink()
        (s1_dir / "unified-session.marker").unlink()
        (self.accounts_dir / "registry.json").write_text(json.dumps(reg_init), encoding="utf-8")
        cur_email = {"val": email_1}

        def _add_2_runner(cmd, *args, **kwargs):
            if cmd[:3] == ["agy", "login", "--status"]:
                return MagicMock(returncode=0, stdout=f"Signed in as {cur_email['val']}\n", stderr="")
            if cmd[:3] == ["agy", "server", "status"]:
                return MagicMock(returncode=0, stdout="Status: inactive\n", stderr="")
            if cmd[:2] == ["busctl", "--user"]:
                return MagicMock(returncode=0, stdout="", stderr="")
            if cmd[:2] == ["agy", "login"]:
                unified_path.write_bytes(tok_2_uni)
                marker_path.write_bytes(b"")
                cur_email["val"] = email_2
                return MagicMock(returncode=0)
            if cmd[:2] == ["agy", "logout"]:
                legacy_path.unlink(missing_ok=True)
                # Simulate agy logout leaving residual unified + marker files!
                return MagicMock(returncode=0, stdout="", stderr="")
            raise AssertionError(f"Unexpected call: {cmd}")

        real_replace = accounts.os.replace
        real_fsync = accounts._fsync_dir
        ki = {"reg_writes": 0, "armed": False, "fired": False}

        def _arm_second_reg_replace(src, dst):
            res = real_replace(src, dst)
            if Path(dst) == accounts.REGISTRY_PATH:
                ki["reg_writes"] += 1
                if ki["reg_writes"] == 2:
                    ki["armed"] = True
            return res

        def _ki_second_reg_fsync(path: Path):
            if ki["armed"] and not ki["fired"] and path == accounts.ACCOUNTS_DIR:
                ki["fired"] = True
                raise KeyboardInterrupt()
            return real_fsync(path)

        with patch("core.accounts.subprocess.run", side_effect=_add_2_runner), patch(
            "core.accounts.os.replace", side_effect=_arm_second_reg_replace
        ), patch("core.accounts._fsync_dir", side_effect=_ki_second_reg_fsync):
            with self.assertRaises(KeyboardInterrupt):
                accounts.add_account("2", "Compte 2")
        self.assertTrue(ki["fired"])
        self.assertEqual(json.loads((self.accounts_dir / "registry.json").read_text(encoding="utf-8")), reg_init)
        self.assertFalse((s1_dir / "token-unified.opaque").exists())
        self.assertFalse((s1_dir / "unified-session.marker").exists())
        self.assertFalse((self.accounts_dir / "slots" / "2").exists())
        self.assertEqual(legacy_path.read_bytes(), tok_1_leg)
        self.assertEqual(unified_path.read_bytes(), tok_1_uni)
        self.assertEqual(marker_path.read_bytes(), b"")

        # 3. Post-commit _remove_dir_secure failure returns True with warning (NOT "rollback effectué")
        cur_email["val"] = email_1
        with patch("core.accounts.subprocess.run", side_effect=_add_2_runner), patch(
            "core.accounts._remove_dir_secure", side_effect=OSError("perm denied")
        ):
            ok_pc, msg_pc = accounts.add_account("2", "Compte 2")
        self.assertTrue(ok_pc, msg_pc)
        self.assertIn(".pending_restore.*", msg_pc)
        self.assertNotIn("rollback", msg_pc.lower())
        # Clean leftover pending dir created during the simulated post-commit failure
        for leftover in list(self.accounts_dir.glob(".pending_restore.*")):
            accounts._remove_dir_secure(leftover)

        # 4. remove_account deletes all 3 files of inactive slot 1
        ok_rm, msg_rm = accounts.remove_account("1")
        self.assertTrue(ok_rm, msg_rm)
        self.assertFalse(s1_dir.exists())

        # 5. logout_current_account removes residual unified + marker after rc=0
        with patch("core.accounts.subprocess.run", side_effect=_add_2_runner):
            ok_lo, msg_lo = accounts.logout_current_account()
        self.assertTrue(ok_lo, msg_lo)
        self.assertFalse(legacy_path.exists())
        self.assertFalse(unified_path.exists())
        self.assertFalse(marker_path.exists())
        self.assertNotIn("avertissement", msg_lo.lower())

        # 5b. logout_current_account reports warning if residual file is a symlink (cannot clean)
        secret = self.base / "sym_logout"
        secret.write_bytes(b"NO")
        unified_path.symlink_to(secret)
        with patch("core.accounts.subprocess.run", side_effect=_add_2_runner):
            ok_lo_w, msg_lo_w = accounts.logout_current_account()
        self.assertTrue(ok_lo_w, msg_lo_w)
        self.assertIn("avertissement", msg_lo_w.lower())
        self.assertTrue(unified_path.is_symlink())
        unified_path.unlink()


class TestForceCloseSessions(_AccountsTestBase):
    def _load_agentic_cli(self):
        cli_path = ROOT / "bin" / "agentic"
        loader = importlib.machinery.SourceFileLoader("agentic_cli_test_mod", str(cli_path))
        spec = importlib.util.spec_from_loader(loader.name, loader)
        assert spec is not None
        module = importlib.util.module_from_spec(spec)
        loader.exec_module(module)
        return module

    def test_read_proc_starttime_and_ancestor_pids(self) -> None:
        self._add_fake_proc(10, ["agy"], ppid=1, starttime="12345", comm="my (agy) proc")
        self.assertEqual(accounts._read_proc_starttime(10), "12345")
        self.assertIsNone(accounts._read_proc_starttime(9999))
        (self.fake_proc / "11").mkdir()
        (self.fake_proc / "11" / "stat").write_text("11 (broken S 1 2 3\n", encoding="utf-8")
        self.assertIsNone(accounts._read_proc_starttime(11))
        (self.fake_proc / "12").mkdir()
        (self.fake_proc / "12" / "stat").write_text("12 (short) S 1 2\n", encoding="utf-8")
        self.assertIsNone(accounts._read_proc_starttime(12))

        # Cycle protection
        self._add_fake_proc(200, ["python3"], ppid=100)
        self._add_fake_proc(100, ["agy"], ppid=200)
        with patch("core.accounts.os.getpid", return_value=200):
            self.assertEqual(accounts._ancestor_pids(), {200, 100})

        # Max 64 levels bound
        for p in range(1000, 1080):
            self._add_fake_proc(p, ["sh"], ppid=p - 1)
        anc = accounts._ancestor_pids(1079)
        self.assertEqual(len(anc), 64)
        self.assertIn(1079, anc)
        self.assertIn(1016, anc)
        self.assertNotIn(1015, anc)

    def test_force_stop_sigterm_only_and_ignores_non_agy(self) -> None:
        self._add_fake_proc(301, ["agy", "-c"], ppid=1, starttime="1001")
        self._add_fake_proc(302, ["python3", "ui/control_panel.py"], ppid=1, starttime="1002")
        self._add_fake_proc(303, ["python3", "ui/openspace_wallpaper.py"], ppid=1, starttime="1003")
        self._add_fake_proc(304, ["kitty"], ppid=1, starttime="1004")

        sent: list[tuple[int, int]] = []

        def _fake_kill(pid: int, sig: int) -> None:
            sent.append((pid, sig))
            if pid == 301 and sig == signal.SIGTERM:
                self._remove_fake_proc(301)

        _, runner = self._fake_subprocess_router(server_out="Status: inactive\n")
        with patch("core.accounts.os.kill", side_effect=_fake_kill), patch(
            "core.accounts.subprocess.run", side_effect=runner
        ):
            ok, msg, killed = accounts.force_stop_agy_sessions(grace_sec=0.5, kill_wait_sec=0.2)
        self.assertTrue(ok, msg)
        self.assertEqual(killed, [301])
        self.assertEqual(sent, [(301, signal.SIGTERM)])
        self.assertEqual(msg, "1 session(s) agy fermée(s).")
        for kept in (302, 303, 304):
            self.assertTrue((self.fake_proc / str(kept)).exists())

    def test_force_stop_escalates_to_sigkill_and_guards_pid_reuse(self) -> None:
        # 401 resists SIGTERM then dies on SIGKILL
        self._add_fake_proc(401, ["agy"], ppid=1, starttime="2001")
        # 402 changes starttime during grace period -> MUST NOT receive SIGKILL
        self._add_fake_proc(402, ["agy"], ppid=1, starttime="2002")
        # 403 has unreadable stat -> MUST NOT receive any signal
        self._add_fake_proc(403, ["agy"], ppid=1)

        sent: list[tuple[int, int]] = []

        def _fake_kill(pid: int, sig: int) -> None:
            sent.append((pid, sig))
            if pid == 402 and sig == signal.SIGTERM:
                self._remove_fake_proc(402)
                self._add_fake_proc(402, ["python3", "reused.py"], ppid=1, starttime="9999")
            elif pid == 401 and sig == signal.SIGKILL:
                self._remove_fake_proc(401)

        _, runner = self._fake_subprocess_router(server_out="Status: inactive\n")
        with patch("core.accounts.os.kill", side_effect=_fake_kill), patch(
            "core.accounts.subprocess.run", side_effect=runner
        ):
            ok, msg, killed = accounts.force_stop_agy_sessions(grace_sec=0.05, kill_wait_sec=0.2)
        self.assertFalse(ok)
        self.assertIn("403", msg)
        self.assertEqual(killed, [401, 402])
        self.assertEqual(
            sent,
            [(401, signal.SIGTERM), (402, signal.SIGTERM), (401, signal.SIGKILL)],
        )

        # Also verify starttime change right BEFORE SIGTERM skips signal completely
        self._remove_fake_proc(403)
        self._add_fake_proc(404, ["agy"], ppid=1, starttime="3004")
        sent_before: list[tuple[int, int]] = []
        orig_read_st = accounts._read_proc_starttime
        st_calls = {"n": 0}

        def _flip_before_term(pid: int):
            if pid == 404:
                st_calls["n"] += 1
                if st_calls["n"] >= 2:
                    return "7777"
            return orig_read_st(pid)

        with patch("core.accounts._read_proc_starttime", side_effect=_flip_before_term), patch(
            "core.accounts.os.kill", side_effect=lambda p, s: sent_before.append((p, s))
        ), patch("core.accounts.subprocess.run", side_effect=runner):
            ok_reuse, msg_reuse, killed_reuse = accounts.force_stop_agy_sessions(grace_sec=0.05)
        self.assertEqual(sent_before, [])
        self.assertEqual(killed_reuse, [])
        self.assertFalse(ok_reuse)
        self.assertIn("404", msg_reuse)

    def test_force_stop_blocks_ancestor_agy_and_stops_server(self) -> None:
        # Ancestor agy PID 500 -> parent shell 501 -> current process 502
        self._add_fake_proc(500, ["agy", "--agent", "ceo"], ppid=1, starttime="5000")
        self._add_fake_proc(501, ["bash"], ppid=500, starttime="5001")
        self._add_fake_proc(502, ["python3", "agentic"], ppid=501, starttime="5002")

        calls_blk: list[list[str]] = []

        def _blk_runner(cmd, *args, **kwargs):
            calls_blk.append(list(cmd))
            if cmd[:3] == ["agy", "server", "status"]:
                return MagicMock(returncode=0, stdout="Status: active\n", stderr="")
            raise AssertionError(f"Unexpected call while ancestor blocked: {cmd}")

        with patch("core.accounts.os.getpid", return_value=502), patch(
            "core.accounts.os.kill"
        ) as m_kill, patch("core.accounts.subprocess.run", side_effect=_blk_runner):
            ok_blk, msg_blk, killed_blk = accounts.force_stop_agy_sessions()
        self.assertFalse(ok_blk)
        self.assertIn("500", msg_blk)
        self.assertIn("héberge la commande en cours", msg_blk)
        self.assertEqual(killed_blk, [])
        m_kill.assert_not_called()
        self.assertFalse(any(c[:3] == ["agy", "server", "stop"] for c in calls_blk))

        # Active server -> calls `agy server stop` (stops cleanly)
        self._remove_fake_proc(500)
        self._remove_fake_proc(501)
        self._remove_fake_proc(502)
        srv_state = {"active": True}
        srv_calls: list[list[str]] = []

        def _srv_runner(cmd, *args, **kwargs):
            srv_calls.append(list(cmd))
            if cmd[:3] == ["agy", "server", "status"]:
                out = "Status: active\n" if srv_state["active"] else "Status: inactive\n"
                return MagicMock(returncode=0, stdout=out, stderr="")
            if cmd[:3] == ["agy", "server", "stop"]:
                srv_state["active"] = False
                return MagicMock(returncode=0, stdout="Stopped\n", stderr="")
            raise AssertionError(f"Unexpected call: {cmd}")

        with patch("core.accounts.os.kill") as m_kill_srv, patch(
            "core.accounts.subprocess.run", side_effect=_srv_runner
        ):
            ok_srv, msg_srv, killed_srv = accounts.force_stop_agy_sessions()
        self.assertTrue(ok_srv, msg_srv)
        self.assertEqual(msg_srv, "Aucune session agy active.")
        self.assertEqual(killed_srv, [])
        m_kill_srv.assert_not_called()
        self.assertIn(["agy", "server", "stop"], srv_calls)

        # Server stop TimeoutExpired handled cleanly -> final check still fails closed
        def _srv_timeout_runner(cmd, *args, **kwargs):
            if cmd[:3] == ["agy", "server", "status"]:
                return MagicMock(returncode=0, stdout="Status: active\n", stderr="")
            if cmd[:3] == ["agy", "server", "stop"]:
                raise subprocess.TimeoutExpired(cmd, 8)
            raise AssertionError(f"Unexpected call: {cmd}")

        with patch("core.accounts.os.kill"), patch(
            "core.accounts.subprocess.run", side_effect=_srv_timeout_runner
        ):
            ok_to, msg_to, _ = accounts.force_stop_agy_sessions()
        self.assertFalse(ok_to)
        self.assertIn("serveur agy actif", msg_to)

        # PermissionError on os.kill handled cleanly
        self._add_fake_proc(601, ["agy"], ppid=1, starttime="6001")
        _, inactive_runner = self._fake_subprocess_router(server_out="Status: inactive\n")
        with patch("core.accounts.os.kill", side_effect=PermissionError("operation not permitted")), patch(
            "core.accounts.subprocess.run", side_effect=inactive_runner
        ):
            ok_perm, msg_perm, killed_perm = accounts.force_stop_agy_sessions()
        self.assertFalse(ok_perm)
        self.assertIn("601", msg_perm)
        self.assertIn("permission", msg_perm.lower())
        self.assertEqual(killed_perm, [])

        # No agy processes and server inactive
        self._remove_fake_proc(601)
        with patch("core.accounts.os.kill") as m_kill_none, patch(
            "core.accounts.subprocess.run", side_effect=inactive_runner
        ):
            ok_none, msg_none, killed_none = accounts.force_stop_agy_sessions()
        self.assertTrue(ok_none)
        self.assertEqual(msg_none, "Aucune session agy active.")
        self.assertEqual(killed_none, [])
        m_kill_none.assert_not_called()

    def test_add_account_force_close_prechecks_and_success(self) -> None:
        tok_a = b"OPAQUE_A_FC"
        tok_b = b"OPAQUE_B_FC"
        email_a = "alice.fc@gmail.com"
        email_b = "bob.fc@gmail.com"
        self.live_token.write_bytes(tok_a)

        _, run_a = self._fake_subprocess_router(email=email_a)
        with patch("core.accounts.subprocess.run", side_effect=run_a):
            self.assertTrue(accounts.save_current_account("perso", "Perso")[0])

        self._add_fake_proc(701, ["agy", "-c"], ppid=1, starttime="7001")

        # 1. force_close=False stays fail-closed and never calls force_stop_agy_sessions or os.kill
        with patch("core.accounts.subprocess.run", side_effect=run_a), patch(
            "core.accounts.force_stop_agy_sessions"
        ) as m_stop, patch("core.accounts.os.kill") as m_kill:
            ok_def, msg_def = accounts.add_account("work", "Work")
        self.assertFalse(ok_def)
        self.assertIn("701", msg_def)
        m_stop.assert_not_called()
        m_kill.assert_not_called()

        # 2. force_close=True with existing slot_id -> never calls force_stop_agy_sessions
        with patch("core.accounts.subprocess.run", side_effect=run_a), patch(
            "core.accounts.force_stop_agy_sessions"
        ) as m_stop:
            ok_ex, msg_ex = accounts.add_account("perso", "Dup", force_close=True)
        self.assertFalse(ok_ex)
        self.assertIn("existe déjà", msg_ex)
        m_stop.assert_not_called()

        # 3. force_close=True with keyring active -> never calls force_stop_agy_sessions
        _, run_kr = self._fake_subprocess_router(
            email=email_a,
            busctl_out="org.freedesktop.secrets 888 gnome-keyring arch :1.1 s - -\n",
        )
        with patch("core.accounts.subprocess.run", side_effect=run_kr), patch(
            "core.accounts.force_stop_agy_sessions"
        ) as m_stop:
            ok_kr, msg_kr = accounts.add_account("work", "Work", force_close=True)
        self.assertFalse(ok_kr)
        self.assertIn("trousseau", msg_kr.lower())
        m_stop.assert_not_called()

        # 4. force_close=True with divergent live bundle -> never calls force_stop_agy_sessions
        self.live_token.write_bytes(b"UNKNOWN_DIVERGENT_TOKEN")
        _, run_stranger = self._fake_subprocess_router(email="stranger@other.org")
        with patch("core.accounts.subprocess.run", side_effect=run_stranger), patch(
            "core.accounts.force_stop_agy_sessions"
        ) as m_stop:
            ok_div, msg_div = accounts.add_account("work", "Work", force_close=True)
        self.assertFalse(ok_div)
        self.assertIn("divergent", msg_div.lower())
        m_stop.assert_not_called()

        # 4b. force_close=True with unregistered live token -> never calls force_stop_agy_sessions
        reg_path = self.accounts_dir / "registry.json"
        reg_orig = reg_path.read_text(encoding="utf-8")
        reg_no_active = json.loads(reg_orig)
        reg_no_active["active_slot_id"] = ""
        reg_path.write_text(json.dumps(reg_no_active), encoding="utf-8")
        with patch("core.accounts.subprocess.run", side_effect=run_stranger), patch(
            "core.accounts.force_stop_agy_sessions"
        ) as m_stop:
            ok_unreg, msg_unreg = accounts.add_account("work", "Work", force_close=True)
        self.assertFalse(ok_unreg)
        self.assertIn("non enregistré", msg_unreg.lower())
        m_stop.assert_not_called()
        reg_path.write_text(reg_orig, encoding="utf-8")
        self.live_token.write_bytes(tok_a)

        # 5. force_close=True with live bundle mutated during shutdown -> refuses after stop
        def _mutating_stop():
            self._remove_fake_proc(701)
            self.live_token.write_bytes(b"MUTATED_MID_SHUTDOWN")
            return True, "1 session(s) agy fermée(s).", [701]

        with patch("core.accounts.subprocess.run", side_effect=run_stranger), patch(
            "core.accounts.force_stop_agy_sessions", side_effect=_mutating_stop
        ):
            ok_mut, msg_mut = accounts.add_account("work", "Work", force_close=True)
        self.assertFalse(ok_mut)
        self.assertIn("divergent", msg_mut.lower())
        self.live_token.write_bytes(tok_a)
        self._add_fake_proc(701, ["agy", "-c"], ppid=1, starttime="7001")

        # 6. force_close=True failure from force_stop_agy_sessions stops immediately
        with patch("core.accounts.subprocess.run", side_effect=run_a), patch(
            "core.accounts.force_stop_agy_sessions", return_value=(False, "Ancêtre bloqué", [])
        ):
            ok_fail, msg_fail = accounts.add_account("work", "Work", force_close=True)
        self.assertFalse(ok_fail)
        self.assertEqual(msg_fail, "Ancêtre bloqué")
        self.assertEqual(self.live_token.read_bytes(), tok_a)

        # 7. force_close=True succeeds when pre-checks pass, closes agy, and enrolls account
        cur_email = {"val": email_a}
        sent: list[tuple[int, int]] = []

        def _fake_kill(pid: int, sig: int) -> None:
            sent.append((pid, sig))
            if pid == 701 and sig == signal.SIGTERM:
                self._remove_fake_proc(701)

        def _dyn_runner(cmd, *args, **kwargs):
            if cmd[:3] == ["agy", "login", "--status"]:
                return MagicMock(returncode=0, stdout=f"Signed in as {cur_email['val']}\n", stderr="")
            if cmd[:3] == ["agy", "server", "status"]:
                return MagicMock(returncode=0, stdout="Status: inactive\n", stderr="")
            if cmd[:2] == ["busctl", "--user"]:
                return MagicMock(returncode=0, stdout="", stderr="")
            if cmd[:2] == ["agy", "login"]:
                self.live_token.write_bytes(tok_b)
                cur_email["val"] = email_b
                return MagicMock(returncode=0)
            raise AssertionError(f"Unexpected call: {cmd}")

        with patch("core.accounts.os.kill", side_effect=_fake_kill), patch(
            "core.accounts.subprocess.run", side_effect=_dyn_runner
        ):
            ok_add, msg_add = accounts.add_account("work", "Travail", force_close=True)
        self.assertTrue(ok_add, msg_add)
        self.assertEqual(sent, [(701, signal.SIGTERM)])
        self.assertIn("1 session(s) agy fermée(s)", msg_add)
        self.assertEqual((self.accounts_dir / "slots" / "work" / "token.opaque").read_bytes(), tok_b)

    def test_cli_account_add_force_close_flag(self) -> None:
        res = subprocess.run(
            [sys.executable, str(ROOT / "bin" / "agentic"), "account", "add", "--force-close", "--help"],
            capture_output=True,
            text=True,
            timeout=10,
            check=False,
        )
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertIn("--force-close", res.stdout)

        cli_mod = self._load_agentic_cli()
        with patch.object(cli_mod._accounts, "add_account", return_value=(True, "ok")) as m_add, patch.object(
            sys, "argv", ["agentic", "account", "add", "work", "--label", "Work", "--force-close"]
        ):
            rc = cli_mod.main()
        self.assertEqual(rc, 0)
        m_add.assert_called_once_with("work", label="Work", no_browser=False, force_close=True)

        with patch.object(cli_mod._accounts, "add_account", return_value=(True, "ok")) as m_add_def, patch.object(
            sys, "argv", ["agentic", "account", "add", "work2"]
        ):
            rc_def = cli_mod.main()
        self.assertEqual(rc_def, 0)
        m_add_def.assert_called_once_with("work2", label="", no_browser=False, force_close=False)


if __name__ == "__main__":
    unittest.main()
