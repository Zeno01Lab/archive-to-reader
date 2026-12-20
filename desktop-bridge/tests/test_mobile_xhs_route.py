"""Real loopback inboxes, disposable notes and a simulated local queue."""
import http.client
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import threading
import unittest
import uuid

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import economy
from mobile_access import MobileAccess
import register_notes
import server
import short_store
from verify_local import check


POST = "https://xhslink.cn/o/Example"
CAPTION = "园艺读书会 " + POST + "\n复制后打开小红书"


class BrowserRouteTests(unittest.TestCase):
    def setUp(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve(strict=True)
        self.db = root / "test.sqlite3"
        self.vault = root / "知识库"
        self.vault.mkdir()
        (self.vault / "README.md").write_text("# 知识库\n", encoding="utf8")
        self.store = server.Store(self.db, vault=self.vault)
        self.fixed = str(uuid.uuid4())
        self.master = uuid.uuid4().hex
        self.calls = []
        self.temporary = []
        self.access = MobileAccess(self.db)
        self.paired = self.access.exchange(self.access.issue())
        server.initialise_mode(self.store, self.fixed)
        self.app = self.configure(True)
        self.http = self.enterContext(server.Server(("127.0.0.1", 0), self.app, self.access))
        thread = threading.Thread(target=self.http.serve_forever, args=(0.02,), daemon=True)
        thread.start()
        self.addCleanup(thread.join)
        self.addCleanup(self.http.shutdown)

    def configure(self, enabled, thread=True):
        def queue(command, **kwargs):
            self.assertEqual(command[1:5], ["queue", "--thread", self.fixed, "--message"])
            self.assertFalse(kwargs["shell"])
            self.calls.append(command[-1])
            reply = f"Queued message {uuid.uuid4()} for thread {self.fixed}."
            return subprocess.CompletedProcess(command, 0, reply, "")

        def temporary(jobs):
            self.temporary.extend(j["id"] for j in jobs)
            return [], {}

        return server.App(self.store, self.master, "stub", runner=queue, short_run=temporary,
                          thread_id=self.fixed if thread else None, xhs_chrome=enabled)

    def request(self, path, token=None, value=None, *, key=None, expected=200):
        headers = {"Content-Type": "application/json"}
        if token:
            headers["Authorization"] = "Bearer " + token
        if key:
            headers["X-Request-ID"] = key
        conn = http.client.HTTPConnection(*self.http.server_address, timeout=4)
        try:
            data = value if value is None or isinstance(value, bytes) else json.dumps(value).encode()
            if path in ("/mobile/inbox/hold", "/mobile/inbox/force"):
                headers["X-Archive-Mode"] = path.split("/")[-1]
            conn.request("GET" if data is None else "POST", path, data, headers)
            response = conn.getresponse()
            self.assertEqual(response.status, expected)
            return json.loads(response.read())
        finally:
            conn.close()

    def test_both_inboxes_and_real_claims_ignore_caption_and_credentials(self):
        for caption in (POST, CAPTION):
            for path, token in (("/mobile/inbox", self.paired), ("/inbox", self.master)):
                key = self.request(path, token, {"text": caption}, expected=202)["id"]
                self.assertTrue(self.app.process_one())
                self.assertEqual(self.store.status(key)["state"], "queued")
                header, data = self.calls[-1].rsplit("\n", 1)
                self.assertEqual(json.loads(data), {"原始材料": caption})
                self.assertIn(key, header)
                for term in ("Chrome", "OCR", "partial", "register_notes.py", "phone_delivery_id"):
                    self.assertIn(term, header)
                for hidden in (self.paired, self.master, self.fixed):
                    self.assertNotIn(hidden, self.calls[-1])
                self.assertEqual(short_store.recent(self.db, query=key)[0]["mode"], "original")
        self.assertEqual(len(self.calls), 4)
        self.assertFalse(self.temporary)
        self.assertEqual(economy.reconcile(self.store), 0)
        self.assertEqual(short_store.get_mode(self.db), "short")

    def test_normal_sites_and_lookalikes_keep_the_panel_setting(self):
        for text in ("小红书 xhslink.cn", "https://www.zhihu.com/question/1",
                     "https://notxhslink.cn/o/Example", "https://xiaohongshu.com.example.org/post",
                     "https://example.org/?redirect=https://xhslink.cn/o/Example",
                     "https://xhslink.cn@other.example.org/o/Example"):
            for path, token in (("/inbox", self.master), ("/mobile/inbox", self.paired)):
                with self.subTest(path=path, text=text):
                    key = self.request(path, token, {"text": text}, expected=202)["id"]
                    self.assertTrue(self.app.process_one())
                    self.assertIn(key, self.temporary)
        self.assertFalse(self.calls)

    def test_hold_release_force_and_duplicate_keep_one_id(self):
        held = self.request("/mobile/inbox/hold", self.paired, {"text": POST},
                            key=str(uuid.uuid4()), expected=202)
        self.assertEqual(held["state"], "held")
        self.assertFalse(self.app.process_one())
        route = "/mobile/release/" + held["id"]
        self.request(route, self.paired, b"")
        self.assertTrue(self.app.process_one())
        self.request(route, self.paired, b"")
        same = self.request("/mobile/inbox", self.paired, {"text": POST}, expected=202)
        self.assertEqual(same["state"], "grouped")
        self.assertFalse(self.app.process_one())
        forced = self.request("/mobile/inbox/force", self.paired, {"text": POST}, expected=202)
        self.assertTrue(self.app.process_one())
        self.assertEqual(len(self.calls), 2)
        self.assertIn(held["id"], self.calls[0])
        self.assertIn(forced["id"], self.calls[1])
        self.assertIn("强制独立", self.calls[1])

    def test_batch_and_duplicate_leave_other_sites_separate(self):
        self.store.window = 120

        def submit(text):
            return self.request("/mobile/inbox", self.paired, {"text": text}, expected=202)["id"]

        other = submit("https://zhuanlan.zhihu.com/p/123")
        keys = [submit(POST + suffix) for suffix in "ABC"]
        alias = submit(POST + "A")
        self.assertTrue(self.app.process_one())
        self.assertEqual(len(self.calls), 1)
        head, data = self.calls[0].rsplit("\n", 1)
        self.assertIn("Chrome", head)
        self.assertEqual([row["手机投递编号"] for row in json.loads(data)], keys)
        for key in keys + [alias]:
            state = self.request("/mobile/status/" + key, self.paired)["state"]
            self.assertEqual(state, "grouped" if key == alias else "queued")
        self.assertEqual(self.store.status(other)["state"], "received")
        self.store.window = 0
        self.assertTrue(self.app.process_one())
        self.assertEqual(self.temporary, [other])

    def test_only_desktop_can_enable_and_choose_the_route(self):
        self.request("/mobile/inbox", self.paired, {"text": POST, "xhs_chrome": True}, expected=400)
        self.request("/inbox", self.master, {"text": POST, "thread_id": self.fixed}, expected=400)
        self.request("/mobile/inbox", self.master, {"text": POST}, expected=401)
        self.request("/inbox", self.paired, {"text": POST}, expected=401)
        self.assertFalse(self.app.process_one())
        with self.assertRaises(ValueError):
            self.configure(True, thread=False)
        for thread in (True, False):
            app = self.http.app = self.configure(False, thread)
            key = self.request("/inbox", self.master, {"text": CAPTION}, expected=202)["id"]
            self.assertTrue(app.process_one())
            self.assertIn(key, self.temporary)
        self.assertFalse(self.calls)

    def test_mixed_links_uppercase_and_long_shares(self):
        for text in ("原文（http://xiaohongshu.com/explore/abc）", "链接HTTPS://XHSLINK.COM/a/Ex",
                     "https://example.org/\nhttps://m.xiaohongshu.com/discovery/item/abc",
                     "https://www.xiaohongshu.com/user/profile/abc",
                     "https://xhslink.cn/o/Ex\n" + "长" * 6100,
                     "https://xhslink.cn/o/Ex\n" + "\x02" * 4000):
            key = self.request("/inbox", self.master, {"text": text}, expected=202)["id"]
            self.assertTrue(self.app.process_one())
            head, data = self.calls[-1].rsplit("\n", 1)
            self.assertIn("Chrome", head)
            self.assertIn("多链接", head)
            if data.startswith("{"):
                self.assertEqual(json.loads(data)["原始材料"], text)
            else:
                self.assertEqual(Path(data), self.db.parent / "inbox" / (key + ".txt"))
                self.assertEqual(Path(data).read_text(encoding="utf8"), text)

    def test_pending_route_matches_selection_after_hold_and_disabled_mode(self):
        key = self.request("/mobile/inbox/hold", self.paired, {"text": POST}, expected=202)["id"]
        self.assertEqual(short_store.recent(self.db, xhs_chrome=True)[0]["mode"], "original")
        self.assertEqual(short_store.recent(self.db)[0]["mode"], "short")
        self.assertEqual(self.store.status(key)["state"], "held")
        self.assertFalse(self.app.process_one())
        self.request("/mobile/release/" + key, self.paired, b"")
        self.assertTrue(self.app.process_one())
        self.assertEqual(short_store.recent(self.db)[0]["mode"], "original")

    def test_disabled_option_leaves_fixed_mode_alone(self):
        self.http.app = self.configure(False)
        short_store.set_mode(self.db, "original")
        self.request("/inbox", self.master, {"text": POST}, expected=202)
        self.assertTrue(self.http.app.process_one())
        self.assertNotIn("Chrome", self.calls[-1])
        self.assertIn(POST, self.calls[-1])

    def test_health_exposes_route_without_local_identity(self):
        for enabled in (True, False):
            self.http.app = self.configure(enabled)
            status = self.request("/health")
            self.assertEqual(status["routing_version"], 4)
            for key in ("paired_xhs_route", "inbox_xhs_route"):
                self.assertEqual(status[key], "original" if enabled else "panel")
            for value in (self.fixed, self.paired, self.master, str(self.db.parent)):
                self.assertNotIn(value, str(status))
            config = self.db.parent / "config.json"
            config.write_text(json.dumps(dict(host="127.0.0.1", port=self.http.server_port,
                                              thread_id=self.fixed, xhs_chrome=enabled)))
            self.assertTrue(check(config)["ready"])

    def test_receipt_to_verified_note_alias_and_missing_file(self):
        main = self.request("/mobile/inbox", self.paired, {"text": CAPTION}, expected=202)["id"]
        alias = self.request("/mobile/inbox", self.paired, {"text": CAPTION}, expected=202)["id"]
        self.assertTrue(self.app.process_one())

        def states():
            out = []
            for key in (main, alias):
                card = self.request("/mobile/status/" + key, self.paired)
                self.assertEqual(set(card), {"id", "state"})
                self.assertEqual(self.request("/status/" + key, self.master)["state"], card["state"])
                out.append(card["state"])
            return out

        self.assertEqual(states(), ["queued", "grouped"])
        folder = self.vault / "00_收件箱" / "Codex"
        folder.mkdir(parents=True)
        note = folder / "阅读.md"
        content = f"""---
title: 园艺读书会
date: 2000-01-01
phone_delivery_id: "{main}"
source_url: "{POST}"
kind: source
coverage: full
scope: 已登录 Chrome，正文 1/1，图片 2/3。未运行工具。
transfer: low
---
# 园艺读书会
本次读书会介绍了季节对果蔬价格的影响。作者对照了两个不同季节的采购记录，列出了品种、数量、产地和价格。
这组价格只反映实际采购的品种和两处市场的变化，难以推断其他地区或其他年份的情况。
低相关，材料记录了活动内容，没有提供可重复的植物生长实验。
"""
        note.write_text(content, encoding="utf8")
        self.assertEqual(economy.reconcile(self.store), 0)
        self.assertTrue(register_notes.add_notes(self.vault, [note]))
        self.assertEqual(economy.reconcile(self.store), 1)
        self.assertEqual(states(), ["partial"] * 2)
        note.write_text(content.replace("2/3", "3/3"), encoding="utf8")
        self.assertEqual(economy.reconcile(self.store), 1)
        self.assertEqual(states(), ["archived"] * 2)
        def desktop_states():
            return [r["state"] for r in short_store.recent(self.db, vault=self.vault)]
        self.assertEqual(desktop_states(), ["archived"] * 2)
        note.write_text(content, encoding="utf8")
        self.assertEqual(states(), ["partial"] * 2)
        self.assertEqual(desktop_states(), ["partial"] * 2)
        note.write_text(content.replace("2/3", "3/3"), encoding="utf8")
        index = self.vault / "README.md"
        prior = index.read_bytes()
        index.write_text("# Empty\n", encoding="utf8")
        self.assertEqual(states(), ["archive_unverified"] * 2)
        self.assertEqual(desktop_states(), ["archive_unverified"] * 2)
        index.write_bytes(prior)
        self.assertEqual(states(), ["archived"] * 2)
        note.unlink()
        self.assertEqual(states(), ["archive_unverified"] * 2)
        self.assertEqual(desktop_states(), ["archive_unverified"] * 2)
        duplicate = self.request("/mobile/inbox", self.paired, {"text": CAPTION}, key=main)
        self.assertEqual(duplicate["state"], "archive_unverified")
        self.assertTrue(duplicate["duplicate"])
        self.assertEqual(self.store.status(main)["state"], "archived")
        self.assertFalse(self.app.process_one())
        self.assertEqual(len(self.calls), 1)

    def test_old_receipts_are_read_only_and_pair_specific(self):
        key = str(uuid.uuid4())
        owner = self.access.owner("Bearer " + self.paired)
        with self.store.connect() as c:
            c.execute("INSERT INTO jobs VALUES(?, 'private', 'queued', 1, 2, 'receipt', NULL)", (key,))
            c.execute("INSERT INTO mobile_jobs VALUES (?, ?)", (key, owner))
        self.assertEqual(self.request("/mobile/status/" + key, self.paired),
                         {"id": key, "state": "legacy_receipt"})
        self.assertEqual(self.request("/status/" + key, self.master)["state"], "legacy_receipt")
        self.assertTrue(short_store.recent(self.db)[0]["legacy_receipt"])
        self.assertEqual(self.store.status(key)["state"], "queued")
        self.request("/inbox", self.master, {"text": "private"}, key=key, expected=409)
        retry = self.request("/mobile/inbox", self.paired, {"text": "private"}, key=key)
        self.assertTrue(retry["duplicate"])
        self.assertEqual(retry["state"], "legacy_receipt")
        new = self.access.exchange(self.access.issue())
        self.request("/mobile/status/" + key, new, expected=404)
        self.assertFalse(self.app.process_one())

    def test_no_rerouting_if_fixed_queue_fails(self):
        key = self.request("/inbox", self.master, {"text": POST}, expected=202)["id"]
        self.app.runner = lambda *a, **kw: subprocess.CompletedProcess([], 1, "", "")
        self.assertTrue(self.app.process_one())
        self.assertEqual(self.store.status(key)["state"], "uncertain")
        self.assertFalse(self.app.process_one())
        self.assertFalse(short_store.retry(self.db, key))
        self.assertFalse(self.temporary)

    def test_pairing_cannot_access_or_duplicate_an_ordinary_receipt(self):
        key = self.request("/inbox", self.master, {"text": CAPTION}, expected=202)["id"]
        self.request("/mobile/status/" + key, self.paired, expected=404)
        self.request("/mobile/inbox", self.paired, {"text": CAPTION}, key=key, expected=409)
        self.assertTrue(self.app.process_one())
        self.assertFalse(self.app.process_one())
        self.assertEqual(len(self.calls), 1)

    def test_request_ids_do_not_alias_another_inbox(self):
        key = self.request("/mobile/inbox", self.paired, {"text": POST}, expected=202)["id"]
        self.request("/inbox", self.master, {"text": POST}, key=key, expected=409)
        self.assertTrue(self.request("/mobile/inbox", self.paired, {"text": POST}, key=key)["duplicate"])
        self.assertTrue(self.app.process_one())
        self.assertFalse(self.app.process_one())
        self.assertEqual(len(self.calls), 1)

    def test_ordinary_caption_batch_preserves_boundaries(self):
        self.store.window = 120
        shares = [f"园艺活动 {POST}{i} 复制文字，打开【小红书】查看详情。" for i in range(3)]
        keys = [self.request("/inbox", self.master, {"text": share}, expected=202)["id"]
                for share in shares]
        self.assertTrue(self.app.process_one())
        self.assertEqual(len(self.calls), 1)
        head, data = self.calls[0].rsplit("\n", 1)
        self.assertIn("Chrome", head)
        self.assertEqual(json.loads(data), [{"手机投递编号": k, "原始材料": t}
                                            for k, t in zip(keys, shares)])
