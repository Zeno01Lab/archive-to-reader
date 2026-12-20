"""Offline tests only: no installed Codex process is ever executed."""
import importlib.util
import json
from pathlib import Path
import subprocess
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
import uuid

spec = importlib.util.spec_from_file_location("bridge_server", Path(__file__).parents[1] / "server.py")
bridge = importlib.util.module_from_spec(spec)
spec.loader.exec_module(bridge)
TOKEN = "test-" + uuid.uuid4().hex


class BridgeTests(unittest.TestCase):
    def setUp(self):
        self.test_root = Path(__file__).resolve().parent
        self.tmp = tempfile.TemporaryDirectory(dir=self.test_root)
        self.store = bridge.Store(Path(self.tmp.name) / "inbox.sqlite")
        self.calls = []

        def runner(command, **kwargs):
            self.calls.append((command, kwargs))
            return subprocess.CompletedProcess(command, 0,
                f"Queued message {uuid.uuid4()} for thread {self.fixed}.\n", "")

        self.fixed = str(uuid.uuid4())
        self.app = bridge.App(self.store, TOKEN, "not-a-real-codex.exe", thread_id=self.fixed, runner=runner)
        self.server = bridge.Server(("127.0.0.1", 0), self.app)
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.base = f"http://127.0.0.1:{self.server.server_port}"

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join()
        self.assertTrue(Path(self.tmp.name).resolve().is_relative_to(self.test_root))
        self.tmp.cleanup()

    def request(self, text="hello", request_id=None, auth=TOKEN, origin=None,
                path="/inbox", content_type="text/plain; charset=utf-8"):
        headers = {"Content-Type": content_type}
        if request_id is not None:
            headers["X-Request-ID"] = request_id
        elif content_type.startswith("text/plain"):
            headers["X-Request-ID"] = str(uuid.uuid4())
        if auth is not None:
            headers["Authorization"] = "Bearer " + auth
        if origin is not None:
            headers["Origin"] = origin
        request = urllib.request.Request(self.base + path, data=text.encode(), headers=headers)
        try:
            with urllib.request.urlopen(request, timeout=5) as response:
                return response.status, json.load(response)
        except urllib.error.HTTPError as error:
            return error.code, json.load(error)

    def test_auth_and_browser_origin_do_not_enqueue(self):
        self.assertEqual(self.request(auth=None)[0], 401)
        self.assertEqual(self.request(auth="incorrect")[0], 401)
        self.assertEqual(self.request(origin="http://untrusted.example")[0], 403)
        self.assertIsNone(self.store.claim())

    def test_unicode_body_is_preserved_and_command_uses_argument_array(self):
        text = "整理：例行测试 https://example.com/?a=1&b=2\n`$() & literal"
        code, job = self.request(text)
        self.assertEqual(code, 202)
        self.assertEqual(job["state"], "received")
        self.assertNotIn("text", job)
        self.assertTrue(self.app.process_one())
        command, kwargs = self.calls[0]
        self.assertIs(kwargs["shell"], False)
        self.assertEqual(command[:5], ["not-a-real-codex.exe", "queue", "--thread",
                                      self.fixed, "--message"])
        self.assertIn(text, command[5])
        self.assertEqual(self.store.status(job["id"])["state"], "queued")
        self.assertFalse(self.app.process_one())

    def test_shortcut_json_receipt_and_fixed_thread_delivery(self):
        text = "虚构的分享节选\nhttps://example.org/demo/iphone"
        code, job = self.request(json.dumps({"text": text}, ensure_ascii=False),
                                 content_type="application/json; charset=utf-8")
        self.assertEqual(code, 202)
        self.assertTrue(job["accepted"])
        self.assertEqual(bridge.canonical_id(job["id"]), job["id"])
        self.assertNotIn("text", job)
        self.assertTrue(self.app.process_one())
        command, _ = self.calls[0]
        self.assertEqual(command[3], self.fixed)
        self.assertIn(text, command[5])

    def test_shortcut_json_guards_and_deduplicates(self):
        body = '{"text":"fictional item"}'
        options = {"content_type": "application/json"}
        self.assertEqual(self.request(body, auth=None, **options)[0], 401)
        self.assertEqual(self.request(body, origin="http://untrusted.example", **options)[0], 403)
        self.assertEqual(self.request(body, request_id="", **options)[0], 400)
        self.assertEqual(self.request('{"text":"fictional item","thread_id":"other"}', **options)[0], 400)
        self.assertEqual(self.request(r'{"text":"\ud800"}', **options)[0], 400)
        self.assertIsNone(self.store.claim())
        request_id = str(uuid.uuid4())
        self.assertEqual(self.request(body, request_id=request_id, **options)[0], 202)
        code, receipt = self.request(body, request_id=request_id, **options)
        self.assertEqual(code, 200)
        self.assertEqual(receipt["id"], request_id)
        self.assertTrue(receipt["duplicate"])

    def test_same_id_is_idempotent_and_changed_content_conflicts(self):
        request_id = str(uuid.uuid4())
        self.assertEqual(self.request("one", request_id)[0], 202)
        code, duplicate = self.request("one", request_id)
        self.assertEqual(code, 200)
        self.assertTrue(duplicate["duplicate"])
        self.assertEqual(self.request("two", request_id)[0], 409)
        self.app.process_one()
        self.app.process_one()
        self.assertEqual(len(self.calls), 1)

    def test_invalid_and_oversized_bodies(self):
        self.assertEqual(self.request(" ")[0], 400)
        self.assertEqual(self.request("nul\x00text")[0], 400)
        self.assertEqual(self.request(request_id="../../arbitrary")[0], 400)
        self.assertEqual(self.request("x" * (bridge.MAX_BODY + 1))[0], 413)
        self.assertIsNone(self.store.claim())

    def test_oversize_receipt_reaches_the_sender_without_enqueuing(self):
        for extra in (1, 1024, bridge.MAX_BODY):
            for _ in range(6):
                status, data = self.request("x" * (bridge.MAX_BODY + extra))
                self.assertEqual((status, data), (413, {"error": "body_exceeds_64_kib"}))
        self.assertIsNone(self.store.claim())
        self.assertEqual(self.request("x" * bridge.MAX_BODY)[0], 202)

    def test_timeout_stays_uncertain_and_is_not_automatically_retried(self):
        def timeout(command, **kwargs):
            raise subprocess.TimeoutExpired(command, kwargs["timeout"])
        self.app.runner = timeout
        _, job = self.request()
        self.app.process_one()
        self.assertEqual(self.store.status(job["id"])["error"], "queue_timeout")
        self.assertEqual(self.store.status(job["id"])["state"], "uncertain")
        self.assertFalse(self.app.process_one())

    def test_exit_zero_without_correct_receipt_is_uncertain(self):
        self.app.runner = lambda *a, **k: subprocess.CompletedProcess(a, 0, "OK", "")
        _, job = self.request()
        self.app.process_one()
        self.assertEqual(self.store.status(job["id"])["state"], "uncertain")

    def test_restart_recovers_received_but_does_not_repeat_inflight(self):
        one, two = str(uuid.uuid4()), str(uuid.uuid4())
        self.store.submit(one, "claimed")
        self.assertEqual(self.store.claim()["id"], one)
        self.store.submit(two, "still waiting")
        recovered = bridge.Store(self.store.path)
        self.assertEqual(recovered.status(one)["state"], "uncertain")
        self.assertEqual(recovered.claim()["id"], two)
        self.assertIsNone(recovered.claim())

    def test_dry_run_never_calls_codex(self):
        self.app.dry_run = True
        _, job = self.request()
        self.app.process_one()
        self.assertEqual(self.store.status(job["id"])["state"], "simulated")
        self.assertEqual(self.calls, [])

    def test_long_text_uses_a_saved_source_not_an_oversized_command(self):
        text = "测" * 7000
        _, job = self.request(text)
        self.app.process_one()
        source = Path(self.tmp.name) / "inbox" / (job["id"] + ".txt")
        self.assertEqual(source.read_text(encoding="utf-8"), text)
        self.assertLess(len(self.calls[0][0][5]), 1000)

    def test_fixed_destination_requires_valid_local_id(self):
        with self.assertRaises(ValueError):
            bridge.App(self.store, TOKEN, "fake", thread_id="invalid")
        _, job = self.request("offline sample")
        app = bridge.App(self.store, TOKEN, "fake", runner=lambda *a, **k: self.fail("unconfigured queue"))
        app.process_one()
        self.assertEqual(self.store.status(job["id"])["state"],"failed")

    def test_health_and_authenticated_status(self):
        _, job = self.request("private body")
        with urllib.request.urlopen(self.base + "/health", timeout=5) as response:
            self.assertNotIn(TOKEN, response.read().decode())
        request = urllib.request.Request(self.base + "/status/" + job["id"],
                                        headers={"Authorization": "Bearer " + TOKEN})
        with urllib.request.urlopen(request, timeout=5) as response:
            result = json.load(response)
        self.assertEqual(result["id"], job["id"])
        self.assertNotIn("text", result)

    def test_pairing_download_is_fixed_private_and_expires(self):
        with self.assertRaises(urllib.error.HTTPError) as disabled:
            urllib.request.urlopen(self.base + "/pair/anything", timeout=5)
        self.assertEqual(disabled.exception.code, 404)
        pairing_file = Path(self.tmp.name) / "import.json"
        pairing_file.write_bytes(b'{"configuration":"example"}')
        self.app.pairing_file = pairing_file
        self.app.pairing_nonce = b"random-test-nonce-" + b"x" * 32
        for suffix in ("", "wrong", "../../import.json"):
            with self.assertRaises(urllib.error.HTTPError) as missing:
                urllib.request.urlopen(self.base + "/pair/" + suffix, timeout=5)
            self.assertEqual(missing.exception.code, 404)
        url = self.base + "/pair/" + self.app.pairing_nonce.decode()
        with urllib.request.urlopen(url, timeout=5) as response:
            self.assertEqual(response.read(), pairing_file.read_bytes())
            self.assertIn("attachment", response.headers["Content-Disposition"])
        self.app.pairing_started_at -= 601
        with self.assertRaises(urllib.error.HTTPError) as expired:
            urllib.request.urlopen(url, timeout=5)
        self.assertEqual(expired.exception.code, 404)


if __name__ == "__main__":
    unittest.main()
