"""Use a private, temporary receiver instead of the user's live desktop config."""
import json
import os
from pathlib import Path
import runpy
import sys
import tempfile
import threading
import time
import unittest
from unittest.mock import patch

BASE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BASE))
import server
from mobile_access import MobileAccess
desktop = runpy.run_path(str(BASE / "desktop.pyw"))


class DesktopTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(dir=BASE / "tests")
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)

    def test_desktop_can_render_an_in_memory_pairing_code(self):
        tk = desktop["tk"]
        try:
            import qrcode
            root = tk.Tk()
        except (ImportError, tk.TclError):
            self.skipTest("QR test requires the desktop requirements and a Tk display")
        root.withdraw()
        self.addCleanup(root.destroy)
        link = "http://127.0.0.1:8765/mobile#pair=" + "A" * 43
        canvas = desktop["draw_code"](root, link)
        expected = qrcode.QRCode(border=4)
        expected.add_data(link)
        expected.make(fit=True)
        matrix = expected.get_matrix()
        side = int(canvas["width"])
        self.assertEqual(int(canvas["height"]), side)
        self.assertEqual(side % len(matrix), 0)
        size = side // len(matrix)
        actual = {(int(y / size), int(x / size)) for item in canvas.find_all()
                  for x, y, _, _ in [canvas.coords(item)]}
        self.assertEqual(actual, {(y, x) for y, line in enumerate(matrix)
                                  for x, dark in enumerate(line) if dark})

    def test_old_android_pairing_is_not_reopened_by_service_restart(self):
        nonce = self.root / "code.txt"
        nonce.write_text("example")
        # Timestamp granularity on Windows can otherwise put a just-created file
        # ahead of time.time(). Test a fresh but unambiguously past timestamp.
        fresh = time.time() - 1
        os.utime(nonce, (fresh, fresh))
        config = {"pairing_nonce_file": str(nonce), "pairing_ttl_seconds": 1800}
        self.assertGreater(server.remaining_pairing_ttl(config), 1750)
        for delta in [-2000, 3600]:
            stamp = time.time() + delta
            os.utime(nonce, (stamp, stamp))
            self.assertEqual(server.remaining_pairing_ttl(config), 0)

    def test_desktop_readiness_is_read_only(self):
        db = self.root / "dry.sqlite3"
        app = server.App(server.Store(db), "k"*43, "never-run", dry_run=True)
        with server.Server(("127.0.0.1", 0), app, MobileAccess(db)) as instance:
            thread = threading.Thread(target=instance.serve_forever, args=(0.02,), daemon=True)
            thread.start()
            try:
                cfg = self.root / "pseudo.json"
                cfg.write_text(json.dumps({"host":"127.0.0.1", "port":instance.server_port,
                                           "db_path":str(db)}), encoding="utf-8")
                with patch.dict(desktop["check"].__globals__, CONFIG=cfg):
                    with self.assertRaises(ValueError):
                        desktop["check"]()
                    app.dry_run = False
                    self.assertEqual(desktop["check"](), (f"http://127.0.0.1:{instance.server_port}/mobile",db))
                    self.assertIsNone(app.store.claim())
                    self.assertEqual(instance.mobile.state(), "empty")
            finally:
                instance.shutdown()
                thread.join()
