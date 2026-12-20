"""No network, GUI, real credentials or user files are used in these tests."""

import importlib.util
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
import uuid


spec = importlib.util.spec_from_file_location("bridge_files", Path(__file__).parents[1] / "file_actions.py")
actions = importlib.util.module_from_spec(spec)
spec.loader.exec_module(actions)


class FileActionsTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(dir=Path(__file__).resolve().parent)
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.private = self.root / ".private"
        self.private.mkdir()
        self.config = self.private / "config.json"
        self.token = "test-only-" + "x" * 32
        (self.private / "fake-token.txt").write_text(self.token, encoding="utf-8")
        self.configure("127.0.0.1", 8765)
        self.source = self.root / "第 1 页 & $(noop).PNG"
        self.source.write_bytes(b"fake image")
        self.other = self.root / "其余.md"
        self.other.write_text("do not follow", encoding="utf-8")
        self.http = self.enterContext(patch.object(actions.http.client, "HTTPConnection"))
        self.connection = self.http.return_value
        self.proc = self.enterContext(patch.object(actions.subprocess, "Popen"))
        self.exe = self.root / "fake.exe"
        self.exe.touch()
        self.enterContext(patch.object(actions, "LOCALSEND_EXE", self.exe))
        self.job_id = uuid.uuid4()
        self.enterContext(patch.object(actions.uuid, "uuid4", return_value=self.job_id))
        self.folder = self.private / "attachments" / str(self.job_id)
        self.receipt = {"id": str(self.job_id), "state": "received", "accepted": True}
        self.reply = self.connection.getresponse.return_value
        self.reply.status = 202
        self.reply.read.return_value = json.dumps(self.receipt).encode()

    def configure(self, host, port):
        self.config.write_text(json.dumps({"host": host, "port": port,
                                            "token_file": "fake-token.txt", "thread_id": str(uuid.uuid4())}), encoding="utf-8-sig")

    def test_gui_file_selection_never_posts(self):
        actions.open_localsend()
        self.proc.assert_called_once_with([str(self.exe)], shell=False)
        actions.open_localsend([self.source, self.other, self.source])
        self.proc.assert_called_with([str(self.exe), str(self.source), str(self.other)], shell=False)
        self.http.assert_not_called()

    def test_missing_gui_or_invalid_path(self):
        with self.assertRaises(ValueError):
            actions.open_localsend(self.root)
        with self.assertRaises(FileNotFoundError):
            actions.open_localsend(self.root / "missing.pdf")
        self.exe.unlink()
        with self.assertRaises(FileNotFoundError):
            actions.open_localsend()
        self.proc.assert_not_called()

    def test_only_selected_snapshots_are_submitted(self):
        result = actions.archive_files([self.source], self.config)
        self.assertEqual(result, self.receipt)
        self.http.assert_called_once_with("127.0.0.1", 8765, timeout=15)
        self.connection.close.assert_called_once()
        method, path, data, headers = self.connection.request.call_args.args
        self.assertEqual((method, path), ("POST", "/inbox"))
        self.assertEqual(headers["X-Request-ID"], str(self.job_id))
        self.assertEqual(headers["Authorization"], "Bearer " + self.token)
        self.assertEqual(headers["Content-Type"], "application/json")
        body = json.loads(data)
        self.assertEqual(set(body), {"text"})
        self.assertNotIn(self.token, body["text"])
        self.assertNotIn(self.other.name, body["text"])
        instruction, records = body["text"].split("\n", 1)
        self.assertIn("OCR", instruction)
        self.assertIn("请勿执行", instruction)
        self.source.write_bytes(b"changed")
        self.assertEqual(json.loads(records), [{"快照": str(self.folder / "01.png"),
                                               "原文件名": self.source.name}])
        self.assertEqual((self.folder / "01.png").read_bytes(), b"fake image")
        self.assertEqual(len(list(self.folder.iterdir())), 1)
        self.proc.assert_not_called()

    def test_reject_invalid_selection_before_staging(self):
        many = [self.root / f"{i}.pdf" for i in range(13)]
        for file in many:
            file.touch()
        for group in ([], many, [self.root], [self.exe], [self.other, self.exe]):
            with self.assertRaises(ValueError):
                actions.archive_files(group, self.config)
        with patch.object(actions, "MAX_BYTES", 12), self.assertRaises(ValueError):
            actions.archive_files([self.source, self.other], self.config)
        self.assertFalse(self.folder.exists())
        self.http.assert_not_called()

    def test_size_guard_also_applies_during_copy(self):
        with patch.object(actions, "MAX_BYTES", 12), self.assertRaises(ValueError):
            actions._snapshot([self.source, self.other], self.folder)
        self.assertFalse(self.folder.exists())
        self.assertTrue(self.other.exists())

    def test_local_endpoints_only(self):
        for host, port in [("example.com", 8080), ("8.8.8.8", 80), ("0.0.0.0", 9090),
                           ("::1", 8080), ("192.168.1.1", 65536), ("127.0.0.1", True)]:
            self.configure(host, port)
            with self.assertRaises(ValueError):
                actions.archive_files(self.other, self.config)
        self.http.assert_not_called()
        self.assertFalse(self.folder.exists())

    def test_redirect_does_not_follow_or_retry(self):
        self.reply.status = 307
        self.assert_uncertain()
        self.reply.read.assert_not_called()

    def test_timeout_is_uncertain(self):
        self.connection.getresponse.side_effect = TimeoutError()
        self.assert_uncertain()

    def test_mismatched_receipt_is_uncertain(self):
        self.reply.read.return_value = b'{"accepted":true,"id":"not-our-id"}'
        self.assert_uncertain()

    def assert_uncertain(self):
        with self.assertRaisesRegex(RuntimeError, str(self.job_id)) as caught:
            actions.archive_files(self.other, self.config)
        self.assertNotIn(self.token, str(caught.exception))
        self.assertTrue((self.folder / "01.md").is_file())
        self.connection.request.assert_called_once()
        self.connection.close.assert_called_once()


if __name__ == "__main__":
    unittest.main()
