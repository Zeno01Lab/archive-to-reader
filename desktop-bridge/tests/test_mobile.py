"""Integration tests only against a temporary dry-run 127.0.0.1 receiver."""

from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
import http.client
import importlib.util
import json
from pathlib import Path
import tempfile
import threading
import unittest
from unittest.mock import patch
import uuid
import zipfile


def load(name):
    path = Path(__file__).resolve().parents[1] / (name + ".py")
    spec = importlib.util.spec_from_file_location("test_mobile_" + name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


bridge, mobile, files = map(load, ("server", "mobile_access", "file_actions"))
MASTER = "m" * 43
SAMPLE = {"text": "阅读 ① https://example.org/?a=1&b=2\n笔记"}


class MobileTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(dir=Path(__file__).resolve().parent)
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.store = bridge.Store(self.root / "test.sqlite3")
        self.app = bridge.App(self.store, MASTER, "never-start", dry_run=True,
                              runner=lambda *a, **kw: self.fail("No real queue"))
        self.mobile = mobile.MobileAccess(self.store.path)
        self.server = bridge.Server(("127.0.0.1", 0), self.app, mobile=self.mobile)
        self.origin = f"http://127.0.0.1:{self.server.server_port}"
        thread = threading.Thread(target=self.server.serve_forever, args=(0.03,), daemon=True)
        thread.start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(thread.join)
        self.addCleanup(self.server.shutdown)

    def request(self, path, token=None, body=None, *, method=None, headers=None, key=None):
        fields = {"Content-Type": "application/json"}
        if token:
            fields["Authorization"] = "Bearer " + token
        if key:
            fields["X-Request-ID"] = key
        fields.update(headers or {})
        if body is not None and not isinstance(body, bytes):
            body = json.dumps(body, ensure_ascii=False).encode()
        with closing(http.client.HTTPConnection(*self.server.server_address, timeout=5)) as conn:
            conn.request(method or ("POST" if body is not None else "GET"), path, body, fields)
            resp = conn.getresponse()
            data = resp.read()
            self.assertIsNone(resp.getheader("Access-Control-Allow-Origin"))
            self.assertEqual(resp.getheader("Cache-Control"), "no-store")
            if resp.getheader("Content-Type").startswith("application/json"):
                data = json.loads(data)
            return resp.status, data

    def exchange(self, code, body=b"", **fields):
        return self.request("/mobile/pair", body=body,
                            headers={"Authorization": "Pair " + code, **fields})

    def pair(self):
        code = self.mobile.issue()
        status, result = self.exchange(code, Origin=self.origin)
        self.assertEqual(status, 200)
        self.assertEqual(set(result), {"token"})
        self.assertNotIn(result["token"], (MASTER, code))
        return result["token"]

    def test_one_use_race_over_http(self):
        code = self.mobile.issue()
        self.assertEqual(self.mobile.state(code), "waiting")
        barrier = threading.Barrier(4)

        def race(_):
            barrier.wait(timeout=5)
            return self.exchange(code)

        with ThreadPoolExecutor(max_workers=4) as pool:
            replies = list(pool.map(race, range(4)))
        self.assertEqual(sorted(status for status, _ in replies), [200, 401, 401, 401])
        token = next(data["token"] for status, data in replies if status == 200)
        self.assertEqual(self.exchange(code)[0], 401)
        self.assertEqual(self.mobile.state(), "paired")
        self.assertEqual(self.request("/mobile/check", token),
                         (200, {"ready": True, "dry_run": True}))
        self.assertIsNone(self.store.claim())

    def test_expiry_reissue_and_storage(self):
        with patch.object(mobile.time, "time", return_value=1000):
            rejected = self.mobile.issue()
            pending = self.mobile.issue()
            self.assertEqual(self.exchange(rejected)[0], 401)
        with patch.object(mobile.time, "time", return_value=1000 + mobile.TTL):
            self.assertEqual(self.mobile.state(pending), "empty")
            self.assertEqual(self.exchange(pending)[0], 401)
        active = self.pair()
        new_code = self.mobile.issue()
        self.assertEqual(self.request("/mobile/check", active)[0], 200)
        with self.mobile.db() as db:
            row = db.execute("SELECT pending, active FROM mobile_slot").fetchone()
        self.assertEqual(row, (mobile.digest(new_code), mobile.digest(active)))

    def test_revocation_invalidates_pending_active_and_prevalidated_submission(self):
        token = self.pair()
        pending = self.mobile.issue()
        owner = self.mobile.owner("Bearer " + token)
        self.assertTrue(owner)
        mobile.MobileAccess(self.store.path).revoke()
        self.assertEqual(self.exchange(pending)[0], 401)
        self.assertEqual(self.request("/mobile/check", token)[0], 401)
        self.assertEqual(self.request("/mobile/inbox", token, SAMPLE)[0], 401)
        with self.assertRaises(PermissionError):
            self.store.submit(str(uuid.uuid4()), "test", mobile_owner=owner)
        self.assertIsNone(self.store.claim())
        self.assertEqual(self.request("/inbox", MASTER, SAMPLE)[0], 202)

    def test_master_and_mobile_routes_are_not_interchangeable(self):
        token = self.pair()
        self.assertEqual(self.request("/inbox", token, SAMPLE)[0], 401)
        self.assertEqual(self.request("/mobile/inbox", MASTER, SAMPLE)[0], 401)
        self.assertEqual(self.request("/mobile/inbox", None, SAMPLE)[0], 401)
        key = str(uuid.uuid4())
        self.assertEqual(self.request("/inbox", MASTER, SAMPLE, key=key)[0], 202)
        self.assertEqual(self.request("/status/" + key, token)[0], 401)
        self.assertEqual(self.request("/mobile/status/" + key, token)[0], 404)
        self.assertEqual(self.request("/mobile/inbox", token, SAMPLE, key=key)[0], 409)
        self.assertTrue(self.app.process_one())
        self.assertFalse(self.app.process_one())

    def test_native_shortcut_without_origin_or_request_id(self):
        token = self.pair()
        status, result = self.request("/mobile/inbox", token, SAMPLE)
        self.assertEqual(status, 202)
        key = result["id"]
        self.assertEqual(str(uuid.UUID(key)), key)
        self.assertEqual(result, {"id": key, "accepted": True, "duplicate": False,
                                  "state": "received"})
        with self.store.connect() as db:
            self.assertEqual(db.execute("SELECT text FROM jobs WHERE id=?", (key,)).fetchone()[0],
                             SAMPLE["text"])
        self.assertTrue(self.app.process_one())
        self.assertEqual(self.request("/mobile/status/" + key, token),
                         (200, {"id": key, "state": "simulated"}))

    def test_browser_idempotency_and_pairing_replacement(self):
        token = self.pair()
        key = str(uuid.uuid4())
        headers = {"Origin": self.origin, "Sec-Fetch-Site": "same-origin"}

        def submit(who, payload=SAMPLE):
            return self.request("/mobile/inbox", who, payload, key=key, headers=headers)

        self.assertEqual(submit(token)[0], 202)
        code, result = submit(token)
        self.assertEqual(code, 200)
        self.assertTrue(result["duplicate"])
        self.assertEqual(submit(token, {"text": "different"})[0], 409)
        new = self.pair()
        self.assertEqual(submit(token)[0], 401)
        self.assertEqual(submit(new)[0], 409)
        self.assertEqual(self.request("/mobile/status/" + key, new)[0], 404)
        self.assertEqual(self.request("/mobile/status/" + key, token)[0], 401)
        self.assertTrue(self.app.process_one())
        self.assertFalse(self.app.process_one())

    def test_reject_cross_origin_wrong_host_and_wrong_fetch_context(self):
        token = self.pair()
        code = self.mobile.issue()
        for fields in ({"Origin": "null"}, {"Origin": "https://example.org"},
                       {"Host": "example.org"}, {"Sec-Fetch-Site": "cross-site"}):
            with self.subTest(fields=fields):
                self.assertEqual(self.exchange(code, **fields)[0], 403)
                self.assertEqual(self.request("/mobile", headers=fields)[0], 403)
                self.assertEqual(self.request("/mobile/inbox", token, SAMPLE, headers=fields)[0], 403)
        self.assertEqual(self.request("/inbox", MASTER, SAMPLE, headers={"Origin": self.origin})[0], 403)
        self.assertEqual(self.request("/mobile/inbox", method="OPTIONS")[0], 405)
        self.assertEqual(self.mobile.state(code), "waiting")
        self.assertIsNone(self.store.claim())

    def test_assets_do_not_contain_secrets(self):
        token = self.pair()
        pending = self.mobile.issue()
        for path in ("/mobile", "/mobile.js", "/mobile.css"):
            code, body = self.request(path)
            self.assertEqual(code, 200)
            self.assertTrue(body)
            for value in (MASTER, pending, token):
                self.assertNotIn(value.encode(), body)
        self.assertEqual(self.request("/mobile/../config.json", token)[0], 404)

    def test_no_shortcut_or_credential_downloads(self):
        token = self.pair()
        paths = [
            "/mobile/shortcuts.template.json", "/mobile/ios/build.py",
            "/mobile/codex-phone-shortcuts.zip",
        ]
        for name in ("Send", "XHS", "Link"):
            paths.extend([f"/mobile/{name}%20to%20Codex.shortcut",
                          f"/mobile/{name}-to-Codex.unsigned.shortcut"])
        for url in paths:
            with self.subTest(url=url):
                self.assertIsNone(self.mobile.asset(url))
                self.assertIn(self.request(url)[0], (401, 404))
                self.assertEqual(self.request(url, token)[0], 404)
        self.assertEqual(self.request("/mobile/check", token)[0], 200)
        self.assertIsNone(self.store.claim())

    def test_public_page_offers_manual_setup_without_downloads(self):
        html = self.request("/mobile")[1].decode()
        self.assertIn("Safari", html)
        self.assertIn("Get Contents of URL", html)
        self.assertIn("Shortcut Input", html)
        self.assertNotIn(".shortcut", html)
        self.assertNotIn("download=", html)
        self.assertNotIn("Download", html)

    def test_android_template_and_private_import(self):
        from phone import build_import
        template = build_import.HERE / "shortcuts.template.json"
        before = template.read_bytes()
        blank = {v["key"]: v for v in json.loads(before)["variables"]}
        self.assertEqual(blank["pb_token"]["value"], "")
        self.assertEqual(blank["pb_endpoint"]["value"], "")
        token_file = self.root / "dummy.txt"
        token_file.write_text(MASTER, encoding="utf-8")
        out = self.root / "sample.zip"
        host = "10.0.0.99"
        result = build_import.build(host, 8765, token_file, out)
        self.assertTrue(result["contains_pairing_secret"])
        self.assertFalse(result["android_import_verified"])
        self.assertNotIn(MASTER, str(result))
        self.assertEqual(template.read_bytes(), before)
        with self.assertRaises(FileExistsError):
            build_import.build(host, 8765, token_file, token_file)
        self.assertEqual(token_file.read_text(encoding="utf-8"), MASTER)
        for invalid in ("127.0.0.1", "0.0.0.0", "192.0.2.1", "::1"):
            with self.subTest(host=invalid), self.assertRaises(ValueError):
                build_import.build(invalid, 8765, token_file, self.root / "invalid.zip")
        self.assertFalse((self.root / "invalid.zip").exists())
        with zipfile.ZipFile(out) as archive:
            self.assertEqual(archive.namelist(), ["shortcuts.json"])
            data = json.loads(archive.read("shortcuts.json"))
        variables = {v["key"]: v for v in data["variables"]}
        self.assertEqual(variables["pb_endpoint"]["value"], f"http://{host}:8765")
        self.assertEqual(variables["pb_token"]["value"], MASTER)
        self.assertTrue(variables["pb_token"]["isSecret"])
        self.assertTrue(variables["pb_token"]["isExcludeValueFromExport"])
        self.assertEqual(variables["pb_request_id"]["type"], "uuid")
        shortcuts = data["categories"][0]["shortcuts"]
        self.assertEqual(len(shortcuts), 2)
        ids = [v["id"] for v in [*variables.values(), *shortcuts, *data["categories"]]]
        self.assertEqual(len(set(map(uuid.UUID, ids))), len(ids))
        def ref(key):
            return "{{" + variables[key]["id"] + "}}"
        for item, src in zip(shortcuts, ("pb_share_text", "pb_clipboard")):
            self.assertEqual(item["method"], "POST")
            self.assertEqual(item["url"], ref("pb_endpoint") + "/inbox")
            self.assertEqual(item["bodyContent"], ref(src))
            self.assertFalse(item["followRedirects"])
            self.assertEqual({h["key"]: h["value"] for h in item["headers"]},
                             {"Authorization": "Bearer " + ref("pb_token"),
                              "X-Request-ID": ref("pb_request_id")})

    def test_malformed_payloads_and_limits(self):
        code = self.mobile.issue()
        self.assertEqual(self.exchange(code, body=b"unexpected")[0], 400)
        self.assertEqual(self.exchange(code, Authorization="Bearer " + code)[0], 400)
        self.assertEqual(self.exchange(code)[0], 200)
        token = self.pair()
        for body in (b"{", b"\xff", [], {"text": "a\0b"}, {"text": " "}, {"text": 7},
                     {"text": "hello", "thread_id": "other"}):
            self.assertEqual(self.request("/mobile/inbox", token, body)[0], 400)
        for fields, expected in (({"Content-Type": "text/plain"}, 415),
                                 ({"Content-Length": str(bridge.MAX_BODY + 1)}, 413),
                                 ({"Content-Encoding": "gzip"}, 400),
                                 ({"X-Request-ID": "wrong"}, 400)):
            self.assertEqual(self.request("/mobile/inbox", token, SAMPLE, headers=fields)[0], expected)
        self.assertEqual(self.request("/mobile/status/not-a-uuid", token)[0], 400)
        self.assertIsNone(self.store.claim())
        payload = {"text": "a" * (bridge.MAX_BODY - len(json.dumps({"text": ""})))}
        self.assertEqual(self.request("/mobile/inbox", token, payload)[0], 202)

    def test_worker_stop_rejects_submission(self):
        token = self.pair()
        self.app.stop.set()
        self.assertEqual(self.request("/mobile/check", token)[0], 503)
        self.assertEqual(self.request("/mobile/inbox", token, SAMPLE)[0], 503)
        self.assertIsNone(self.store.claim())

    def test_desktop_archive_uses_original_inbox_not_mobile_slot(self):
        token = self.pair()
        self.app.thread_id = str(uuid.uuid4())
        config = self.root / "temporary.json"
        config.write_text(json.dumps({"host": "127.0.0.1", "port": self.server.server_port,
                                      "thread_id": self.app.thread_id,
                                      "token_file": "test-key.txt"}), encoding="utf-8")
        (self.root / "test-key.txt").write_text(MASTER, encoding="utf-8")
        source = self.root / "阅读笔记.md"
        source.write_text("example only", encoding="utf-8")
        result = files.archive_files([source], config)
        self.assertTrue(result["accepted"])
        key = result["id"]
        snapshot = self.root / "attachments" / key / "01.md"
        self.assertEqual(snapshot.read_bytes(), source.read_bytes())
        with self.store.connect() as db:
            message = db.execute("SELECT text FROM jobs WHERE id=?", (key,)).fetchone()[0]
        self.assertEqual(json.loads(message.split("\n", 1)[1])[0]["快照"], str(snapshot))
        self.assertEqual(self.request("/mobile/status/" + key, token)[0], 404)
        self.assertTrue(self.app.process_one())
        self.assertEqual(self.store.status(key)["state"], "simulated")


if __name__ == "__main__":
    unittest.main()
