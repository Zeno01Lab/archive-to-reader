"""Public installation checks. No credentials, installed Codex or mobile device needed."""
from pathlib import Path
import json
import sys
import tempfile
import threading
import unittest
import uuid

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from configure_local import configure, validate_address
from mobile_access import MobileAccess
from server import App, Server, Store, initialise_mode, load_config
from verify_local import check
import short_store
import short_session


class CleanInstallation(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.exe = self.root/"stub.exe"
        self.exe.touch()
        self.private = self.root/".private"
        self.config = self.private/"config.json"
        self.token = self.private/"bridge-token.txt"

    def test_local_state_is_new_unpaired_and_cannot_overwrite(self):
        configure(self.root, "127.0.0.1", 8765, self.exe)
        cfg = load_config(self.config)
        self.assertIsNone(cfg["thread_id"])
        self.assertNotIn("pairing_file",cfg)
        self.assertGreaterEqual(len(self.token.read_text()),32)
        self.assertNotIn(self.token.read_text(),self.config.read_text())
        self.assertTrue((self.root/"知识库"/"README.md").is_file())
        original = self.token.read_bytes(),self.config.read_bytes()
        with self.assertRaises(FileExistsError):
            configure(self.root,"127.0.0.1",9876,self.exe)
        self.assertEqual(original,(self.token.read_bytes(),self.config.read_bytes()))

    def test_bad_hosts_ports_and_ids_fail_before_write(self):
        for ip, port in [("0.0.0.0",8765),("203.0.113.15",8765),("localhost",80),
                         ("127.0.0.1",False),("127.0.0.1",0),("127.0.0.1",65536)]:
            with self.assertRaises(ValueError):
                configure(self.root,ip,port,self.exe)
        with self.assertRaises(ValueError):
            configure(self.root,"127.0.0.1",8765,self.exe,"bad-id")
        self.assertFalse(self.config.exists())
        self.assertFalse(self.token.exists())
        self.assertEqual(validate_address("10.0.0.1",8765),"10.0.0.1")

    def test_destination_opt_in_cannot_enable_queue_on_fresh_setup(self):
        fixed = str(uuid.uuid4())
        configure(self.root,"127.0.0.1",8765,self.exe,fixed)
        cfg = load_config(self.config)
        self.assertEqual(cfg["thread_id"],fixed)
        store = Store(Path(cfg["db_path"]))
        initialise_mode(store,fixed)
        self.assertEqual(short_store.get_mode(store.path),"short")
        short_store.set_mode(store.path,"original")
        initialise_mode(store,fixed)
        self.assertEqual(short_store.get_mode(store.path),"original")
        initialise_mode(store,None)
        self.assertEqual(short_store.get_mode(store.path),"short")

    def test_browser_routing_is_a_separate_local_choice(self):
        fixed = str(uuid.uuid4())
        for value in (True, False):
            root = self.root / str(value)
            root.mkdir()
            kwargs = {"xhs_chrome": True} if value else {}
            configure(root, "127.0.0.1", 8765, self.exe, fixed, **kwargs)
            path = root / ".private" / "config.json"
            self.assertIs(load_config(path)["xhs_chrome"], value)
            cfg = json.loads(path.read_text(encoding="utf8"))
            del cfg["xhs_chrome"]
            path.write_text(json.dumps(cfg), encoding="utf8")
            self.assertIs(load_config(path)["xhs_chrome"], False)

    def test_browser_routing_requires_fixed_destination_and_boolean(self):
        for option in (True, "false", 1, None):
            with self.subTest(option=option), self.assertRaises(ValueError):
                configure(self.root, "127.0.0.1", 8765, self.exe, xhs_chrome=option)
            self.assertFalse(self.config.exists())
            self.assertFalse(self.token.exists())
        configure(self.root, "127.0.0.1", 8765, self.exe)
        cfg = json.loads(self.config.read_text(encoding="utf8"))
        for option in (True, "false", 1, None):
            cfg["xhs_chrome"] = option
            self.config.write_text(json.dumps(cfg), encoding="utf8")
            with self.subTest(option=option), self.assertRaises(ValueError):
                load_config(self.config)

    def test_readiness_does_not_submit_or_bind_devices(self):
        configure(self.root,"127.0.0.1",8765,self.exe)
        cfg = load_config(self.config)
        store = Store(Path(cfg["db_path"]))
        initialise_mode(store,None)
        app = App(store,self.token.read_text(),str(self.exe),dry_run=True)
        with Server(("127.0.0.1",0),app,MobileAccess(store.path)) as server:
            temp_config = self.root/"check.json"
            temp_config.write_text(json.dumps(dict(host="127.0.0.1",port=server.server_port)))
            thread = threading.Thread(target=server.serve_forever,args=(0.02,),daemon=True)
            thread.start()
            try:
                self.assertEqual(check(temp_config),dict(ready=True,dry_run=True,authentication_required=True))
                temp_config.write_text(json.dumps(dict(host="127.0.0.1", port=server.server_port,
                                                       thread_id=str(uuid.uuid4()), xhs_chrome=True)))
                with self.assertRaisesRegex(RuntimeError, "Route mismatch"):
                    check(temp_config)
                self.assertEqual(server.mobile.state(),"empty")
                self.assertIsNone(store.claim())
            finally:
                server.shutdown()
                thread.join()

    def test_generic_policy_avoids_unrelated_local_data(self):
        configure(self.root,"127.0.0.1",8765,self.exe)
        vault = self.root/"知识库"
        (self.root/"ARCHIVE_RULES.md").write_bytes((ROOT/"ARCHIVE_RULES.md").read_bytes())
        prompt = short_session.build_prompt(vault,[dict(id="one",text="单条合成资料")])
        self.assertIn("单条合成资料",prompt)
        self.assertNotIn(self.token.read_text(),prompt)
        self.assertNotIn(str(self.root),prompt)
        self.assertNotIn("thread_id",prompt)
