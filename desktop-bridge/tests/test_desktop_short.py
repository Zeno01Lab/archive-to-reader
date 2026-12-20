"""Desktop actions against a temporary inbox. Never open a real note or connect to a receiver."""
import json
from pathlib import Path
import runpy
import sqlite3
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch
import uuid

BASE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BASE))
import economy
import short_store

desktop = runpy.run_path(str(BASE / "desktop.pyw"))
Panel = desktop["Panel"]
RecentNotes = desktop["RecentNotes"]


class ShortDesktopTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(dir=BASE / "tests")
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        self.db = root / "test.sqlite3"
        self.vault = root / "知识库"
        self.vault.mkdir()
        config = root / "test.json"
        config.write_text(json.dumps({"host": "127.0.0.1", "port": 0, "db_path": str(self.db), "thread_id": str(uuid.uuid4())}),
                          encoding="utf-8")
        self.enterContext(patch.dict(desktop["address"].__globals__, CONFIG=config, VAULT=self.vault))
        self.dialogs = Mock()
        self.enterContext(patch.dict(desktop["address"].__globals__, messagebox=self.dialogs))
        c = self.conn = sqlite3.connect(self.db)
        self.addCleanup(c.close)
        with c:
            c.execute("CREATE TABLE jobs(id TEXT PRIMARY KEY, text, state, created, updated, receipt, error)")
            economy.setup(c)
            short_store.setup(c)
        self.panel = Panel.__new__(Panel)
        self.panel.mode_label = Mock()
        self.panel.status = Mock()
        self.panel.switches = {"original": Mock(), "short": Mock()}
        self.history = RecentNotes.__new__(RecentNotes)
        self.history.db = self.db
        self.history.win = Mock()
        self.history.refresh = Mock()
        self.history.show_selection = Mock()

    def job(self, state, path=None, parent=None):
        key = str(uuid.uuid4())
        with self.conn as c:
            c.execute("INSERT INTO jobs VALUES(?, 'sensitive text', ?, 5, 5, 'receipt', 'secret error')",
                      (key, state))
            c.execute("INSERT INTO routing(id,owner,mode,pinned,ready,proof,parent) "
                      "VALUES(?, 'local', 'normal', 0, 5, ?, ?)", (key, path, parent))
            if not parent:
                short_store.claim(c, [{"id": key}])
        row = short_store.recent(self.db)[0]
        self.history.selection = lambda: row
        return row

    def test_loopback_never_shows_phone_credentials(self):
        self.panel.dialog = None
        self.panel.url = "http://127.0.0.1:8765/mobile"
        self.panel.show_pair()
        self.dialogs.showinfo.assert_called_once()

    def test_explicit_switch_does_not_touch_claimed_or_resend(self):
        original = self.job("queued")
        self.panel.refresh_mode()
        self.assertEqual(short_store.get_mode(self.db), "original")
        self.panel.switches["original"].config.assert_called_with(state="disabled")
        self.panel.refresh_mode("short")
        self.assertEqual(short_store.get_mode(self.db), "short")
        self.panel.switches["original"].config.assert_called_with(state="normal")
        short = self.job("sending")
        self.assertEqual(short["mode"], "short")
        self.assertEqual(short["state"], "running")
        self.panel.refresh_mode("original")
        self.assertEqual(short_store.get_mode(self.db), "original")
        self.assertEqual(short_store.recent(self.db), [short, original])

    def test_offline_panel_and_history_buttons(self):
        tk = desktop["tk"]
        try:
            root = tk.Tk()
        except tk.TclError:
            self.skipTest("Tk display unavailable")
        root.withdraw()
        self.addCleanup(root.destroy)
        with patch.object(Panel, "health", Panel.refresh_mode):
            panel = Panel(root)
        panel.history()
        history = panel.results
        history.win.withdraw()
        self.assertEqual(history.detail["text"], "尚无收件。")
        panel.switches["short"].invoke()
        self.assertIn("按批短对话", panel.mode_label["text"])
        self.job("failed")
        history.refresh()
        self.assertEqual(history.retry_button["state"], "normal")
        self.assertEqual(history.open_button["state"], "disabled")
        panel.switches["original"].invoke()
        self.assertIn("固定原对话", panel.mode_label["text"])
        (self.vault / "笔记.md").write_text("body", encoding="utf-8")
        self.job("archived", "笔记.md")
        history.refresh()
        history.table.selection_set(history.table.get_children()[0])
        history.show_selection()
        self.assertEqual(history.retry_button["state"], "disabled")
        self.assertEqual(history.open_button["state"], "normal")
        self.assertIn("知识库 / 笔记.md", history.detail["text"])
        self.assertIn("无法核实原笔记或索引", history.detail["text"])

    def test_note_open_and_recheck(self):
        name = "分类/笔记.md"
        note = self.vault / name
        note.parent.mkdir()
        note.write_text("body", encoding="utf-8")
        with patch.object(desktop["os"], "startfile", create=True) as launch:
            for state in ("archived", "partial", "reused"):
                row = self.job(state, name)
                values = desktop["history_values"](row)
                self.assertEqual(values[-1], name)
                if state == "partial":
                    self.assertIn("部分读取", values[-2])
                self.history.open_note()
                launch.assert_called_once_with(note)
                launch.reset_mock()
            note.unlink()
            self.history.open_note()
            launch.assert_not_called()

    def test_existing_note_with_missing_index_still_explains_the_warning(self):
        (self.vault / "note.md").write_text("body", encoding="utf-8")
        self.job("archive_unverified", "note.md")
        self.history.open_button = Mock()
        self.history.retry_button = Mock()
        self.history.detail = Mock()
        RecentNotes.show_selection(self.history)
        detail = self.history.detail.config.call_args.kwargs["text"]
        self.assertIn("索引", detail)
        self.assertIn("note.md", detail)
        self.history.open_button.config.assert_called_with(state="normal")
        self.history.retry_button.config.assert_called_with(state="disabled")

    def test_details_are_allowlisted_and_confined_to_vault(self):
        private = self.vault.parent / "outside.md"
        private.write_text("secret", encoding="utf-8")
        (self.vault / "note.md").write_text("body", encoding="utf-8")
        row = self.job("archived", "note.md")
        for bad in ("../outside.md", str(private), "//host/share/note.md", "C:/x.md", ".private/note.md",
                    "note.md:payload.md", "%2e%2e/outside.md", "note.md?token=secret.md", "note.cmd"):
            self.assertIsNone(desktop["note_file"](dict(row, path=bad)))
        self.assertIsNone(desktop["note_file"](dict(row, state="queued")))
        poisoned = dict(row, mode="secret", state="secret", path="https://invalid/?secret.md",
                        id="secret", batch_id="secret")
        for item in (row, poisoned):
            text = " ".join(desktop["history_values"](item))
            for token in ("secret", "sensitive", "receipt", "https://"):
                self.assertNotIn(token, text)
        with patch.object(desktop["archive_proof"], "_local", return_value=False):
            self.assertIsNone(desktop["note_file"](row))

    def test_missing_notes_and_legacy_queue_are_not_reported_as_complete(self):
        row = self.job("archived", "gone.md")
        for state in ("archived", "reused"):
            self.assertIn("待核对", desktop["history_values"](dict(row, state=state))[-2])
        row = self.job("queued")
        with self.conn as c:
            c.execute("DELETE FROM routing WHERE id=?", (row["id"],))
        old = short_store.recent(self.db, query=row["id"])[0]
        self.assertIn("旧版回执", desktop["history_values"](old)[-2])
        self.assertFalse(desktop["can_retry"](old))

    def test_retry_requires_confirmation_and_checks_live_state(self):
        self.assertFalse(desktop["can_retry"](self.job("uncertain")))
        self.panel.refresh_mode("short")
        row = self.job("uncertain")
        self.assertTrue(desktop["can_retry"](row))
        self.dialogs.askokcancel.return_value = False
        self.history.retry()
        self.assertEqual(short_store.recent(self.db)[0], row)
        self.assertEqual(self.dialogs.askokcancel.call_args.kwargs["default"], "cancel")
        self.dialogs.askokcancel.return_value = True
        self.history.retry()
        after = short_store.recent(self.db)[0]
        self.assertEqual((after["id"], after["state"]), (row["id"], "received"))
        self.assertEqual(desktop["history_values"](after)[2:4], ("—", "待领取"))
        self.history.retry()  # stale window must not requeue twice
        self.assertEqual(short_store.recent(self.db)[0], after)
        failed = self.job("failed")
        self.assertTrue(desktop["can_retry"](failed))
        alias = self.job("failed", parent=failed["id"])
        self.assertFalse(desktop["can_retry"](alias))
        for change in ({"path": "missing.md"}, {"state": "running"}):
            self.assertFalse(desktop["can_retry"](dict(row, **change)))
