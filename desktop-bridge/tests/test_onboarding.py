"""Exercise the actual wizard HTTP server without using a LAN or any account."""
import http.client
from ipaddress import IPv4Address
import json
from pathlib import Path
import socket
import sqlite3
import sys
import tempfile
import unittest
from urllib.parse import parse_qs, urlsplit
import uuid
import onboarding
import short_store

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from onboarding import Trial, Receiver
from server import load_config


def free_port():
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


def call(port, path, authorization="", body=None, **extra):
    headers = {"Authorization": authorization, **extra}
    if body is not None:
        headers["Content-Type"] = "application/json"
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=3)
    try:
        conn.request("GET" if body is None else "POST", path, body, headers)
        reply = conn.getresponse()
        return reply.status, json.loads(reply.read().decode("utf-8"))
    finally:
        conn.close()


def pair(port, link):
    url = urlsplit(link)
    code = parse_qs(url.fragment)["pair"][0]
    status, response = call(port, "/mobile/pair", "Pair " + code, b"")
    if status != 200:
        raise AssertionError("Pairing did not succeed")
    return "Bearer " + response["token"]


class FirstRunTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.port = free_port()

    def test_scan_then_trial_receipt_is_not_a_job(self):
        with Trial("127.0.0.1", self.port) as trial:
            url = trial.issue()
            self.assertEqual(urlsplit(url).path, "/mobile")
            self.assertFalse(urlsplit(url).query)
            self.assertEqual(call(self.port, "/mobile/trial", "", b"")[0], 401)
            auth = pair(self.port, url)
            self.assertTrue(trial.paired)
            self.assertIsNone(trial.receipt)
            self.assertEqual(call(self.port, "/mobile/check", auth)[1]["setup"], "trial")
            for route in ("inbox", "inbox/hold", "inbox/force", "release/" + str(uuid.uuid4())):
                self.assertEqual(call(self.port, "/mobile/" + route, auth, b'{"text":"example"}')[0], 403)
            self.assertEqual(call(self.port, "/mobile/trial", auth, b"data")[0], 400)
            self.assertIsNone(trial.receipt)
            result = call(self.port, "/mobile/trial", auth, b"")
            self.assertEqual(result, (200, {"receipt": trial.receipt}))
            self.assertRegex(trial.receipt, r"^\d{6}$")
            self.assertEqual(call(self.port, "/mobile/trial", auth, b""), result)
            self.assertEqual(call(self.port, "/mobile/held", auth)[1]["items"], [])
        with self.assertRaises(OSError):
            call(self.port, "/health")
        self.assertEqual(list(self.root.iterdir()), [])

    def test_wrong_host_origin_old_qr_cannot_confirm_and_explicit_consent_required(self):
        with Trial("127.0.0.1", self.port) as trial:
            link = trial.issue()
            auth = pair(self.port, link)
            with self.assertRaises(AssertionError):
                pair(self.port, link)
            for headers in ({"Origin":"https://example.org"}, {"Host":"example.org"},
                            {"Sec-Fetch-Site":"cross-site"}, {"Authorization":"invalid"}):
                status, _ = call(self.port, "/mobile/trial", auth, b"", **headers)
                self.assertIn(status, (401,403))
            self.assertFalse(trial.receipt)
            self.assertEqual(call(self.port, "/health")[1]["archive_mode"], "trial")
            call(self.port, "/mobile/trial", auth, b"")
            self.assertEqual(onboarding.launch_state(self.root), "new")
            config = trial.finish(self.root)
        with Receiver(config):
            self.assertEqual(call(self.port, "/health")[1]["archive_mode"], "hold")
            self.assertEqual(call(self.port, "/mobile/trial", auth, b"")[0],409)

    def test_early_rejection_returns_a_readable_result_for_regular_submissions(self):
        with Trial("127.0.0.1", self.port) as trial:
            auth = pair(self.port, trial.issue())
            for content in (b"small", b"ordinary sharing text" * 2400):
                for _ in range(5):
                    status, body = call(self.port, "/mobile/inbox", auth, content)
                    self.assertEqual((status, body), (403, {"error":"archive_disabled"}))
            self.assertFalse(trial.receipt)
            self.assertIsNone(trial.app.store.claim())

    def test_local_mode_never_claims_a_job_after_restart_and_incomplete_stays_blocked(self):
        from server import Store
        config = onboarding.install(self.root, onboarding.Destination().settings("127.0.0.1",self.port))
        db = Path(load_config(config)["db_path"])
        store = Store(db)
        item = str(uuid.uuid4())
        store.submit(item,"pending")
        with Receiver(config) as receiver:
            self.assertFalse(receiver.server.app.process_one())
        self.assertEqual(store.status(item)["state"],"received")
        with self.assertRaises(ValueError):
            onboarding.change_network(config, "127.0.0.1", free_port())
        self.assertEqual(load_config(config)["port"],self.port)
        (config.parent / "bridge-token.txt").write_bytes(b"truncated")
        self.assertEqual(onboarding.launch_state(self.root),"incomplete")

    def test_network_choice_validates_local_endpoint_and_offers_free_port(self):
        with socket.socket() as busy:
            busy.bind(("127.0.0.1", self.port))
            busy.listen()
            alternative = onboarding.choose_port("127.0.0.1", self.port)
            self.assertNotEqual(alternative, self.port)
            with self.assertRaises(ValueError):
                onboarding.check_network("127.0.0.1", str(self.port), True)
        self.assertEqual(onboarding.check_network("127.0.0.1", str(self.port), True),
                         ("127.0.0.1", self.port))
        # Construct protocol fixtures, independent of the network running these tests.
        a, b, link_local, docs = [str(IPv4Address(bytes(parts))) for parts in
                                 ((10,1,2,3), (172,17,0,9), (169,254,50,10), (203,0,113,7))]
        for addr, port, trust in ((str(IPv4Address(0)), "8888", True), (docs, "12345", True),
                                  ("localhost", "8081", True), ("127.0.0.1", "-10", True),
                                  ("127.0.0.1", "port", True), (a, "12345", False)):
            with self.assertRaises(ValueError):
                onboarding.check_network(addr, port, trust)
        self.assertEqual(onboarding.private_candidates(["::1", "127.0.0.1", str(IPv4Address(0)),
                                                        a, link_local, a, b]), [a, b])

    def test_edit_route_cannot_redirect_pending_material(self):
        binary = self.root / "codex.exe"
        binary.touch()
        initial = onboarding.Destination("short", str(binary), preferences="short version")
        with Trial("127.0.0.1", self.port) as trial:
            auth = pair(self.port, trial.issue())
            call(self.port, "/mobile/trial", auth, b"")
            config = trial.finish(self.root, initial)
        with Receiver(config):
            self.assertEqual(onboarding.read_destination(config), initial)
        updated = onboarding.Destination("original", str(binary), str(uuid.uuid4()), True)
        onboarding.edit_destination(config, updated)
        with Receiver(config):
            self.assertEqual(onboarding.read_destination(config), updated)
            self.assertEqual(call(self.port, "/mobile/check", auth)[0], 200)
        onboarding.edit_destination(config, onboarding.Destination())
        with Receiver(config):
            self.assertEqual(call(self.port, "/mobile/check", auth)[1]["setup"], "hold")
        onboarding.enable_codex(config, initial)
        settings = load_config(config)
        with Receiver(config):
            self.assertEqual(onboarding.read_destination(config), initial)
        from server import Store
        store = Store(Path(settings["db_path"]))
        store.submit(str(uuid.uuid4()), "pending example")
        old = config.read_bytes()
        with self.assertRaises(ValueError):
            onboarding.edit_destination(config, updated)
        self.assertEqual(old, config.read_bytes())
        self.assertEqual(onboarding.read_destination(config), initial)

    def test_settings_keep_held_material_and_unrelated_preferences_until_explicit_change(self):
        binary = self.root / "codex.exe"
        binary.touch()
        original = onboarding.Destination("short", str(binary), str(uuid.uuid4()), False, "my preference")
        with Trial("127.0.0.1", self.port) as trial:
            auth = pair(self.port,trial.issue())
            call(self.port, "/mobile/trial", auth, b"")
            config = trial.finish(self.root, original)
        with Receiver(config):
            call(self.port, "/mobile/inbox/hold", auth, b'{"text":"example"}', **{"X-Archive-Mode":"hold"})
            short_store.set_mode(load_config(config)["db_path"], "original")
        restored = onboarding.read_destination(config)
        self.assertEqual(restored.mode, "original")
        self.assertEqual(restored.preferences, original.preferences)
        onboarding.edit_destination(config, onboarding.Destination())
        external = config.parent / "preferences.md"
        external.write_text("external preferences", encoding="utf-8")
        with self.assertRaises(ValueError):
            onboarding.enable_codex(config, original)
        self.assertEqual(external.read_bytes(), b"external preferences")
        with Receiver(config):
            self.assertEqual(len(call(self.port, "/mobile/held", auth)[1]["items"]), 1)

    def test_existing_or_broken_setup_never_offers_a_destructive_reset(self):
        self.assertEqual(onboarding.launch_state(self.root), "new")
        private = self.root / ".private"
        private.mkdir()
        self.assertEqual(onboarding.launch_state(self.root), "incomplete")
        config = private / "config.json"
        config.write_text("{", encoding="utf-8")
        self.assertEqual(onboarding.launch_state(self.root), "incomplete")
        config.write_text("{}", encoding="utf-8")
        self.assertEqual(onboarding.launch_state(self.root), "incomplete")
        other = self.root / "another"
        other.mkdir()
        from configure_local import configure
        binary = self.root / "codex.exe"
        binary.touch()
        configure(other, "127.0.0.1", self.port, binary)
        self.assertEqual(onboarding.launch_state(other), "legacy")
        (other / ".private" / "bridge-token.txt").unlink()
        self.assertEqual(onboarding.launch_state(other), "incomplete")

    def test_loopback_can_be_reconfigured_without_overwriting_moved_or_legacy_state(self):
        other = free_port()
        while other == self.port:
            other = free_port()
        with Trial("127.0.0.1", self.port) as trial:
            auth = pair(self.port, trial.issue())
            call(self.port, "/mobile/trial", auth, b"")
            config = trial.finish(self.root)
        self.assertEqual(onboarding.launch_state(self.root), "panel")
        with Receiver(config):
            with self.assertRaises(OSError):
                onboarding.change_network(config, "127.0.0.1", other)
        onboarding.change_network(config, "127.0.0.1", other)
        self.assertEqual(load_config(config)["port"], other)
        with Receiver(config):
            self.assertEqual(call(other, "/mobile/check", auth)[0], 401)

    def test_trial_to_local_vault_preserves_phone_without_repairing(self):
        with Trial("127.0.0.1", self.port) as trial:
            auth = pair(self.port, trial.issue())
            call(self.port, "/mobile/trial", auth, b"")
            config = trial.finish(self.root)
        self.assertEqual(config, self.root / ".private" / "config.json")
        settings = load_config(config)
        self.assertNotIn("codex_executable", settings)
        self.assertFalse(settings["xhs_chrome"])
        self.assertIsNone(settings["thread_id"])
        self.assertTrue((self.root / "知识库" / "README.md").is_file())
        self.assertNotIn(auth[7:].encode(), Path(settings["db_path"]).read_bytes())
        self.assertNotIn(auth[7:], config.read_text(encoding="utf-8"))
        with Receiver(config):
            self.assertEqual(call(self.port, "/mobile/check", auth)[1]["setup"], "hold")
            payload = b'{"text":"first clipping"}'
            for route in ("inbox", "inbox/force", "release/" + str(uuid.uuid4()), "trial"):
                self.assertIn(call(self.port, "/mobile/" + route, auth, payload)[0], (403, 409))
            master = "Bearer " + Path(settings["token_file"]).read_text(encoding="utf-8")
            self.assertEqual(call(self.port, "/inbox", master, payload)[0], 403)
            status, result = call(self.port, "/mobile/inbox/hold", auth, payload,
                                  **{"X-Archive-Mode": "hold"})
            self.assertEqual((status, result["state"]), (202, "held"))
        with Receiver(config):
            held = call(self.port, "/mobile/held", auth)[1]["items"]
            self.assertEqual([item["id"] for item in held], [result["id"]])
        with sqlite3.connect(settings["db_path"]) as conn:
            self.assertEqual(conn.execute("SELECT state FROM jobs").fetchall(), [("held",)])
        conn.close()

    def test_requires_signal_and_current_phone_and_preserves_existing_files(self):
        with Trial("127.0.0.1", self.port) as trial:
            old = pair(self.port, trial.issue())
            with self.assertRaises(ValueError):
                trial.finish(self.root)
            call(self.port, "/mobile/trial", old, b"")
            link = trial.issue()
            self.assertIsNone(trial.receipt)
            self.assertFalse(trial.paired)
            self.assertEqual(call(self.port, "/mobile/trial", old, b"")[0], 401)
            auth = pair(self.port, link)
            call(self.port, "/mobile/trial", auth, b"")
            earlier = self.root / ".private"
            earlier.mkdir()
            token = earlier / "bridge-token.txt"
            token.write_bytes(b"already here")
            with self.assertRaises(FileExistsError):
                trial.finish(self.root)
            self.assertEqual(token.read_bytes(), b"already here")
            self.assertFalse((self.root / "知识库").exists())

    def test_personal_choices_are_validated_before_writing_and_only_opt_in(self):
        binary = self.root / "codex.exe"
        binary.touch()
        fixed = str(uuid.uuid4())
        with Trial("127.0.0.1", self.port) as trial:
            auth = pair(self.port, trial.issue())
            call(self.port, "/mobile/trial", auth, b"")
            for option in ({"mode":"bad"}, {"mode":"original"}, {"mode":"short","chrome":True},
                           {"mode":"short","thread":"broken"}, {"mode":"short","chrome":"false"},
                           {"mode":"hold"}, {"mode":"short","preferences":"p"*1201}):
                with self.subTest(option=list(option)), self.assertRaises(ValueError):
                    trial.finish(self.root, onboarding.Destination(executable=str(binary), **option))
                self.assertFalse((self.root / ".private").exists())
            config = trial.finish(self.root, onboarding.Destination(
                "short", str(binary), "codex://threads/" + fixed, True, "Use bullet points"))
        cfg = load_config(config)
        self.assertEqual(cfg["thread_id"], fixed)
        self.assertIs(cfg["xhs_chrome"], True)
        self.assertNotIn("Use bullet points", config.read_text(encoding="utf-8"))
        self.assertEqual((config.parent / "preferences.md").read_text(encoding="utf-8"), "Use bullet points")
        with Receiver(config):
            self.assertEqual(short_store.get_mode(cfg["db_path"]), "short")
            self.assertNotIn("setup", call(self.port, "/mobile/check", auth)[1])
            self.assertEqual(call(self.port, "/mobile/trial", auth, b"")[0], 409)

    def test_enable_codex_later_preserves_holds_token_and_mode_after_restart(self):
        binary = self.root / "codex.exe"
        binary.touch()
        fixed = str(uuid.uuid4())
        with Trial("127.0.0.1", self.port) as trial:
            auth = pair(self.port, trial.issue())
            call(self.port, "/mobile/trial", auth, b"")
            config = trial.finish(self.root)
        choice = onboarding.Destination("original", str(binary), fixed.upper())
        cfg = load_config(config)
        earlier = Path(cfg["token_file"]).read_bytes()
        with Receiver(config):
            call(self.port, "/mobile/inbox/hold", auth, b'{"text":"stay here"}', **{"X-Archive-Mode":"hold"})
            with self.assertRaises(OSError):
                onboarding.enable_codex(config, choice)
        onboarding.enable_codex(config, choice)
        with self.assertRaises(ValueError):
            onboarding.enable_codex(config, choice)
        self.assertEqual(earlier, Path(cfg["token_file"]).read_bytes())
        self.assertEqual(load_config(config)["thread_id"], fixed)
        self.assertIs(load_config(config)["xhs_chrome"], False)
        with Receiver(config):
            self.assertEqual(short_store.get_mode(cfg["db_path"]), "original")
            self.assertEqual(call(self.port, "/mobile/held", auth)[1]["items"][0]["preview"], "stay here")
            short_store.set_mode(cfg["db_path"], "short")
        with Receiver(config):
            self.assertEqual(short_store.get_mode(cfg["db_path"]), "short")
