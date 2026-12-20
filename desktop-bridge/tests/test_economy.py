"""Use isolated local stores and fake queue receipts. No real messages."""
from concurrent.futures import ThreadPoolExecutor
import http.client
import json
from pathlib import Path
import sqlite3
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from unittest.mock import patch
import uuid

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import server
import economy
import economy_report
import register_notes
from mobile_access import MobileAccess


def rid():
    return str(uuid.uuid4())


POST = "https://xhslink.cn/o/OddsAndEnds"
PAPER = "https://arxiv.org/abs/9913.00004v1"


class EconomyTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve(strict=True)
        self.vault = self.root / "知识库"
        self.vault.mkdir()
        self.db = self.root / "jobs.db"
        self.store = server.Store(self.db, vault=self.vault, window=120)
        self.calls = []

        def simulate(command, **kwargs):
            self.calls.append(command[-1])
            self.assertEqual(command[3], self.fixed)
            return subprocess.CompletedProcess(command, 0, f"Queued message {rid()} for thread {command[3]}.", "")

        self.fixed = str(uuid.uuid4())
        self.app = server.App(self.store, "x"*45, "fake", thread_id=self.fixed, runner=simulate)
        self.mobile = MobileAccess(self.db)
        self.token = self.mobile.exchange(self.mobile.issue())
        self.owner = self.mobile.owner("Bearer " + self.token)

    def submit(self, text=POST, mode="normal", owner=None):
        record, _ = self.store.submit(rid(), text, mode=mode, mobile_owner=owner)
        return record["id"]

    def state(self, key):
        return self.store.status(key)["state"]

    def send(self):
        self.assertTrue(self.app.process_one())

    def test_retry_burst_race_parallel_and_restart(self):
        with ThreadPoolExecutor(8) as pool:
            keys = list(pool.map(lambda _: self.submit(), range(14)))
        self.assertEqual(sum(self.state(k)=="received" for k in keys),1)
        self.assertFalse(self.app.process_one())
        with patch("time.time",return_value=time.time()+121):
            self.send()
            late=self.submit()
        self.assertEqual(self.state(late),"received")
        self.assertEqual(sum(self.state(k)=="grouped" for k in keys),13)
        self.assertEqual(len({self.store.status(k)["receipt"] for k in keys}),1)
        self.assertEqual(len(self.calls),1)
        self.assertEqual(server.Store(self.db).status(late)["state"],"received")

    def test_duplicate_during_send_and_uncertain(self):
        first=self.submit(PAPER)
        self.store.claim()
        b=self.submit(PAPER)
        self.assertEqual(self.state(b),"linked")
        server.Store(self.db)
        c=self.submit(PAPER)
        self.assertEqual([self.state(k) for k in (first,b,c)],["uncertain"]*3)
        self.assertFalse(self.app.process_one())
        self.submit(PAPER,mode="force")
        self.send()
        self.assertEqual(len(self.calls),1)

    def test_batch_3_members_1_delivery_with_each_id_and_text(self):
        keys=[self.submit(POST+s) for s in "123"]
        self.send()
        prompt=self.calls[0]
        for i,k in enumerate(keys,1):
            self.assertIn(k,prompt)
            self.assertIn(POST+str(i),prompt)
            self.assertEqual(self.state(k),"queued")
        linked=self.submit(POST+"3")
        self.assertEqual(self.state(linked),"grouped")
        self.assertFalse(self.app.process_one())
        totals=economy_report.report(self.db)["dispatch"]
        self.assertEqual(totals["confirmed_messages"],1)
        self.assertEqual(totals["joined_with_receipt"],1)
        self.assertEqual(totals["batched_savings"],2)

    def test_two_wait_max_and_single_priority(self):
        stamp=time.time()
        with patch("time.time",return_value=stamp):
            a=self.submit()
        with patch("time.time",return_value=stamp+111):
            b=self.submit(POST+"2")
            c=self.submit("补读评论 "+POST)
            self.send()
            self.assertEqual(self.state(c),"queued")
            self.assertFalse(self.app.process_one())
        with patch("time.time",return_value=stamp+120):
            self.send()
        self.assertEqual([self.state(k) for k in (a,b)],["queued"]*2)

    def test_batch_timeout_all_members_no_resend(self):
        keys=[self.submit(POST+s) for s in "1231"]
        self.app.runner=lambda *a,**kw: (_ for _ in ()).throw(subprocess.TimeoutExpired("cmd",1))
        self.send()
        self.assertEqual([self.state(k) for k in keys],["uncertain"]*4)
        self.assertFalse(self.app.process_one())

    def test_three_different_groups_never_mix_and_no_cross_owner(self):
        keys=[self.submit(),self.submit(owner=self.owner),self.submit("招聘 "+POST+" 复制后打开小红书查看全文")]
        self.assertFalse(self.app.process_one())
        with patch("time.time",return_value=time.time()+125):
            for _ in keys:
                self.send()
        self.assertEqual(len(self.calls),3)
        self.assertEqual([self.state(k) for k in keys],["queued"]*3)

    def test_same_id_different_mode_conflict_and_release_once(self):
        key=self.submit(mode="hold",owner=self.owner)
        self.assertEqual(self.state(key),"held")
        self.assertFalse(self.app.process_one())
        self.assertEqual(len(self.store.held(self.owner)),1)
        with self.assertRaises(server.Conflict):
            self.store.submit(key,POST,mobile_owner=self.owner)
        self.assertIsNone(self.store.release(key,"x"))
        self.store.release(key,self.owner)
        self.assertEqual(self.store.held(self.owner),[])
        with patch("time.time",return_value=time.time()+121):
            self.send()
        self.assertEqual(self.store.release(key,self.owner)["state"],"queued")
        self.assertFalse(self.app.process_one())

    def create_note(self, key, url, coverage="full"):
        path=self.vault/"原文.md"
        path.write_text(f"""---
phone_delivery_id: "{key}"
source_url: "{url}"
kind: source
coverage: {coverage}
scope: 全文和所有附图共 4 页
transfer: low
---
# 阅读笔记
原文采用同一组输入条件，比较各组获得的测量结果。只有前三组在完整样本上做了复核，最后一组限于图片材料。
原始记录保留输入条件、检验过程和主要限制，不能推断在其他条件下仍可得到相同的数值。
低相关，本次只演示本地收集机制，与具体植物种植方向没有明确的联系。
""", encoding="utf-8")
        (self.vault/"README.md").write_text("- [阅读笔记](原文.md)",encoding="utf-8")
        return path

    def test_true_reuse_requires_pinned_intact_proof(self):
        key=self.submit(PAPER)
        self.send()
        self.assertEqual(economy.reconcile(self.store),0)
        self.assertEqual(self.state(key),"queued")
        p=self.create_note(key,PAPER)
        self.assertEqual(economy.reconcile(self.store),1)
        self.assertEqual(self.state(key),"archived")
        same=self.submit(PAPER)
        self.send()
        self.assertEqual(self.state(same),"reused")
        self.assertEqual(self.store.display_status(same)["state"], "reused")
        self.assertEqual(len(self.calls),1)
        p.unlink()
        self.assertEqual(self.store.display_status(same)["state"], "archive_unverified")
        another=self.submit(PAPER)
        self.send()
        self.assertEqual(self.state(another),"queued")
        self.assertEqual(len(self.calls),2)

    def test_mutable_or_partial_is_queued_even_if_indexed(self):
        for url,coverage in ((PAPER,"partial"),("https://v.douyin.com/testX/","full")):
            key=self.submit(url)
            self.send()
            self.create_note(key,url,coverage)
            self.assertGreaterEqual(economy.reconcile(self.store),1)
            self.assertEqual(self.state(key),"partial" if coverage=="partial" else "archived")
            again=self.submit(url)
            self.send()
            self.assertIn("原文.md",self.calls[-1])
            self.assertEqual(self.state(again),"queued")

    def test_legacy_rows_and_local_rollback(self):
        k=rid()
        with self.store.connect() as conn:
            conn.execute("INSERT INTO jobs VALUES (?,?,'queued',?,?,?,NULL)",(k,POST,1,2,"old"))
        self.store=server.Store(self.db,window=120,enabled=False)
        self.app.store=self.store
        self.submit()
        self.submit()
        self.send()
        self.send()
        self.assertEqual(self.store.status(k)["receipt"],"old")
        self.assertEqual(len(self.calls),2)
        self.assertEqual(economy_report.report(self.db,simulate=True)["replay_offline_no_archive_or_cost_inference"][0]["jobs"],1)

    def test_historical_hint_is_read_only_separate_by_owner_and_never_skips(self):
        old=rid()
        with self.store.connect() as conn:
            conn.execute("INSERT INTO jobs VALUES (?,?,'queued',?,?,?,NULL)",(old,PAPER,1,2,"old"))
        self.create_note(old,PAPER)
        self.store.hints=economy.historical_hints(self.store)
        self.submit(PAPER)
        self.send()
        self.assertIn("原文.md",self.calls[-1])
        self.assertEqual(self.state(old),"queued")
        self.submit(PAPER, owner=self.owner)
        self.send()
        self.assertNotIn("原文.md",self.calls[-1])
        self.submit(PAPER, mode="force")
        self.send()
        self.assertNotIn("原文.md",self.calls[-1])
        self.assertEqual(len(self.calls),3)

    def test_index_registration_idempotent_with_unicode_and_spaces(self):
        key=self.submit(PAPER)
        self.send()
        p=self.create_note(key,PAPER)
        folder=self.vault/"00_收件箱"
        folder.mkdir()
        target=folder/"阅读 备忘(1).md"
        target.write_text(p.read_text("utf8").replace("kind: source",
            'title: "阅读[测试]"\ndate: 2000-01-01\nkind: source'),encoding="utf8")
        index=self.vault/"README.md"
        index.write_bytes("# 测试\r\n\r\n# 原内容\r\n".encode())
        self.assertTrue(register_notes.add_notes(self.vault,[target]))
        self.assertFalse(register_notes.add_notes(self.vault,[target]))
        self.assertTrue(index.read_bytes().endswith("# 原内容\r\n".encode()))
        self.assertEqual(economy.reconcile(self.store),1)
        self.assertEqual(self.state(key),"archived")
        with self.assertRaises(ValueError):
            register_notes.add_notes(self.vault,[p])

    def test_guard_against_lost_index_update(self):
        index=self.vault/"README.md"
        index.write_bytes(b"# Original\n")
        def concurrent(data):
            index.write_bytes(data+b"other\n")
            return data+b"incorrect"
        with self.assertRaises(RuntimeError):
            register_notes.locked_change(self.vault,concurrent)
        self.assertEqual(index.read_bytes(),b"# Original\nother\n")

    def test_two_independent_archives_in_same_batch(self):
        first,second=self.submit(),self.submit(POST+"2")
        with patch("time.time",return_value=time.time()+121):
            self.send()
        self.create_note(first,POST)
        self.assertEqual(economy.reconcile(self.store),1)
        self.assertEqual(self.state(first),"archived")
        self.assertEqual(self.state(second),"queued")

    def test_mobile_over_http(self):
        with server.Server(("127.0.0.1",0),self.app,self.mobile) as svc:
            thread=threading.Thread(target=svc.serve_forever,args=(.02,),daemon=True)
            thread.start()

            def request(path,body=None,mode=None,token=None):
                connection=http.client.HTTPConnection("127.0.0.1",svc.server_port,timeout=5)
                try:
                    headers={"Authorization":"Bearer "+(token or self.token),"Content-Type":"application/json"}
                    if mode: headers["X-Archive-Mode"]=mode
                    connection.request("GET" if body is None else "POST","/mobile/"+path,body,headers)
                    reply=connection.getresponse()
                    return reply.status,json.load(reply)
                finally:
                    connection.close()
            try:
                msg=json.dumps({"text":POST})
                self.assertEqual(request("inbox/hold",msg)[0],400)
                self.assertEqual(request("inbox/hold",msg,"force")[0],400)
                status,reply=request("inbox/hold",msg,"hold")
                key=reply["id"]
                self.assertEqual((status,reply["state"]),(202,"held"))
                self.assertEqual(request("held")[1]["items"][0]["preview"],POST)
                self.assertEqual(request("release/"+key,b"x")[0],400)
                self.assertEqual(request("release/"+key,b"")[1]["state"],"received")
                self.assertEqual(request("held")[1]["items"],[])
                self.assertEqual(request("inbox/force",msg,"force")[1]["state"],"received")
                self.send()
                self.assertEqual(self.state(key),"received")
                secret=request("inbox/hold",msg,"hold")[1]["id"]
                new=self.mobile.exchange(self.mobile.issue())
                self.assertEqual(request("held")[0],401)
                self.assertEqual(request("held",token=new)[1]["items"],[])
                self.assertEqual(request("release/"+secret,b"",token=new)[0],404)
                self.assertTrue(economy.release_local(self.db,secret))
                self.assertFalse(economy.release_local(self.db,secret))
                self.assertEqual(self.state(secret),"linked")
            finally:
                svc.shutdown()
                thread.join()
