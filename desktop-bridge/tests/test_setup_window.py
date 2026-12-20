"""Use real Tk controls and a disposable loopback installation."""
from pathlib import Path
import runpy
import sys
import tempfile
import time
import tkinter as tk
import unittest

BASE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BASE))
from test_onboarding import free_port, pair, call
from onboarding import Trial, launch_state, Receiver
from setup_window import Wizard


def widgets(parent):
    for child in parent.winfo_children():
        yield child
        yield from widgets(child)


def button(root, title):
    return next(control for control in widgets(root)
                if isinstance(control, tk.Button) and control["text"] == title)


class SetupWindowTests(unittest.TestCase):
    def setUp(self):
        import gc
        self.addCleanup(gc.collect)
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = Path(folder.name).resolve(strict=True)
        try:
            import qrcode
            self.root = tk.Tk()
        except (tk.TclError, ImportError):
            self.skipTest("Full UI test needs Tk and qrcode")
        self.root.withdraw()
        self.addCleanup(self.root.destroy)
        self.done = []
        self.wizard = Wizard(self.root, self.path, self.done.append)
        self.addCleanup(self.wizard.close)

    def test_landing_defaults_and_loopback_desktop_fallback(self):
        button(self.root, "生成配对码").invoke()
        self.assertEqual(launch_state(self.path), "new")
        self.assertIsNone(self.wizard.trial)
        self.assertEqual(self.done, [])
        button(self.root, "先在电脑上使用").invoke()
        self.assertEqual(self.wizard.mode.get(), "hold")
        button(self.root, "保存并开始接收").invoke()
        self.assertEqual(self.done, [self.path / ".private" / "config.json"])
        self.assertEqual(launch_state(self.path), "panel")

    def test_visible_scan_to_test_to_save_uses_one_pairing(self):
        # Hand the QR step a real local-only socket instead of exposing a LAN port.
        port = free_port()
        trial = self.wizard.trial = Trial("127.0.0.1", port).__enter__()
        self.wizard.scan()
        self.assertTrue(any(isinstance(c, tk.Canvas) for c in widgets(self.root)))
        auth = pair(port, f"http://127.0.0.1:{port}/mobile#pair={trial.code}")
        self.assertEqual(launch_state(self.path), "new")
        result = call(port, "/mobile/trial", auth, b"")[1]
        deadline = time.monotonic() + 2
        while time.monotonic() < deadline:
            self.root.update()
            if any(isinstance(w, tk.Label) and result["receipt"] in w["text"] for w in widgets(self.root)):
                break
            time.sleep(.03)
        else:
            self.fail("Did not see the phone's receipt on the desktop")
        self.assertEqual(self.done, [])
        button(self.root, "回执一致，继续").invoke()
        button(self.root, "保存并开始接收").invoke()
        self.assertEqual(len(self.done), 1)
        with Receiver(self.done[0]):
            self.assertEqual(call(port, "/mobile/check", auth)[1]["setup"], "hold")

    def test_cancel_scan_stops_receiver_and_writes_nothing(self):
        port = free_port()
        trial = self.wizard.trial = Trial("127.0.0.1", port).__enter__()
        self.wizard.scan()
        button(self.root, "返回").invoke()
        self.assertTrue(trial.app.stop.is_set())
        self.assertEqual(launch_state(self.path), "new")
        self.assertEqual(self.done, [])

    def test_launcher_selects_first_run_then_panel_without_auto_dispatch(self):
        self.wizard.close()
        desktop = runpy.run_path(str(BASE / "desktop.pyw"))
        app = desktop["Desktop"](self.root, self.path)
        self.addCleanup(app.dispose)
        self.assertIsInstance(app.wizard, Wizard)
        button(self.root, "先在电脑上使用").invoke()
        button(self.root, "保存并开始接收").invoke()
        self.assertIsNone(app.wizard)
        self.assertIsNotNone(app.receiver)
        self.assertIsNotNone(app.panel)
        self.assertIsNotNone(button(self.root, "启用 Codex"))
        self.assertIsNotNone(button(self.root, "打开知识库"))
        self.assertFalse(any(isinstance(w, tk.Button) and w["text"] == "选择文件归档"
                             for w in widgets(self.root)))
        link, db = desktop["check"]()
        self.assertTrue(db.is_relative_to(self.path))
        self.assertIn("127.", link)
        app.dispose()
        reopened = desktop["Desktop"](self.root, self.path)
        self.addCleanup(reopened.dispose)
        self.assertIsNone(reopened.wizard)
        self.assertIsNone(reopened.receiver)
        button(self.root, "开始接收").invoke()
        self.assertEqual(desktop["check"](), (link,db))
        button(self.root, "启用 Codex").invoke()
        self.assertIsNone(reopened.receiver)
        self.assertEqual(reopened.wizard.mode.get(), "short")
        button(self.root, "取消").invoke()
        self.assertEqual(desktop["check"](), (link,db))
        self.assertIsNotNone(button(self.root, "启用 Codex"))

    def test_damaged_setup_shows_recovery_help_and_leaves_it_alone(self):
        self.wizard.close()
        desktop = runpy.run_path(str(BASE / "desktop.pyw"))
        private = self.path / ".private"
        private.mkdir()
        (private / "config.json").write_text("{", encoding="utf-8")
        app = desktop["Desktop"](self.root, self.path)
        self.addCleanup(app.dispose)
        self.assertIsNone(app.wizard)
        self.assertIsNone(app.receiver)
        self.assertIsNone(app.panel)
        self.assertEqual((private / "config.json").read_bytes(), b"{")
        self.assertIsNotNone(button(self.root, "重新检查"))

    def test_portable_check_is_offline_and_creates_no_persistent_setup(self):
        self.wizard.close()
        gui = runpy.run_path(str(BASE / "desktop.pyw"))
        self.assertTrue(gui["self_check"](self.root, BASE))
        self.assertEqual(list(self.path.iterdir()), [])

    def test_edit_mode_return_to_hold_and_keep_existing_account_independent(self):
        self.wizard.close()
        gui = runpy.run_path(str(BASE / "desktop.pyw"))
        app = gui["Desktop"](self.root, self.path)
        self.addCleanup(app.dispose)
        button(self.root, "先在电脑上使用").invoke()
        binary = self.path / "codex.exe"
        binary.touch()
        app.wizard.mode.set("short")
        app.wizard.fields()
        app.wizard.exe.set(str(binary))
        app.wizard.preference.set("test preference")
        button(self.root, "保存并开始接收").invoke()
        button(self.root, "归档设置").invoke()
        self.assertEqual(app.wizard.preference.get(), "test preference")
        app.wizard.mode.set("hold")
        app.wizard.fields()
        button(self.root, "保存并开始接收").invoke()
        self.assertTrue(app.panel.hold)
        self.assertFalse((self.path / ".private" / "preferences.md").exists())

    def test_expired_qr_releases_port_and_reissue_starts_from_empty_slot(self):
        port = free_port()
        trial = self.wizard.trial = Trial("127.0.0.1", port).__enter__()
        self.wizard.scan()
        with trial.slot.db() as db:
            db.execute("UPDATE mobile_slot SET issued=0")
        self.root.after(520)
        self.root.update()
        self.assertTrue(trial.app.stop.is_set())
        self.assertEqual(launch_state(self.path), "new")
        with Trial("127.0.0.1",port) as other:
            self.assertFalse(other.paired)

    def test_invalid_fixed_destination_stays_in_wizard_without_writing(self):
        button(self.root, "先在电脑上使用").invoke()
        binary = self.path / "codex.exe"
        binary.touch()
        self.wizard.mode.set("original")
        self.wizard.fields()
        self.assertIsNotNone(button(self.root, "如何填写"))
        self.wizard.exe.set(str(binary))
        self.wizard.thread.set("https://example.org/other")
        button(self.root, "保存并开始接收").invoke()
        self.assertIn("UUID", self.wizard.msg.get())
        self.assertEqual(self.done, [])
        self.assertEqual(launch_state(self.path), "new")

    def test_missing_or_nonlocal_codex_cannot_be_selected(self):
        from onboarding import Destination
        for path in ("", "codex.exe", "//example.invalid/share/codex.exe", str(self.path / "missing.exe")):
            with self.assertRaises(ValueError):
                Destination("short", path).settings("127.0.0.1",8765)

    def test_close_releases_tcl_variables_on_the_window_thread(self):
        import weakref
        variables = [weakref.ref(value) for value in vars(self.wizard).values()
                     if isinstance(value, tk.Variable)]
        self.assertGreater(len(variables), 0)
        self.wizard.close()
        self.assertTrue(all(ref() is None for ref in variables))

    def test_packaged_loopback_smoke_uses_disposable_install(self):
        self.wizard.close()
        gui = runpy.run_path(str(BASE / "desktop.pyw"))
        self.assertTrue(gui["loopback_check"](self.root))
        self.assertEqual(list(self.path.iterdir()), [])

    def test_loopback_accepts_an_alternate_temp_directory_spelling(self):
        # Reproduce a noncanonical TEMP without requiring 8.3 names on this volume.
        from contextlib import contextmanager
        from unittest.mock import patch
        self.wizard.close()
        gui = runpy.run_path(str(BASE / "desktop.pyw"))
        original = tempfile.TemporaryDirectory
        first = True

        @contextmanager
        def alternate(*args, **kwargs):
            nonlocal first
            with original(*args, **kwargs) as folder:
                if first:
                    first = False
                    child = Path(folder) / "alias"
                    child.mkdir()
                    yield str(child / "..")
                else:
                    yield folder

        with patch.object(tempfile, "TemporaryDirectory", alternate):
            self.assertTrue(gui["loopback_check"](self.root))
        self.assertFalse(first)
        self.assertEqual(list(self.path.iterdir()), [])
