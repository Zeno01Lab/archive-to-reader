"""Use the real reader catalog with disposable notes and no remote calls."""
import importlib.util
import sys
import tempfile
import unittest
import uuid
from pathlib import Path
from unittest.mock import patch

BASE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BASE))
import short_notes


def load_reader():
    directory = BASE.parent / "reader"
    spec = importlib.util.spec_from_file_location("archive_catalog", directory / "server.py")
    reader = importlib.util.module_from_spec(spec)
    with patch.object(sys, "path", [str(directory), *sys.path]):
        spec.loader.exec_module(reader)
    return reader


class ReaderIntegration(unittest.TestCase):
    def setUp(self):
        self.reader = load_reader()
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        (self.root / "README.md").write_text("# Test\n\n", encoding="utf-8")
        self.reader.VAULT = self.root / "00_收件箱" / "Codex"

    def card(self, partial=False, paired=True):
        key = str(uuid.uuid4())
        url = "https://example.org/plant"
        job = dict(id=key, text=url, created=1000000000)
        body = ("观察者在固定时间记录窗台两盆植物的土壤湿度，按周比较阳光照射时间与叶片数量的变化。"
                "原材料描述了测量时间、花盆规格以及浇水规律。由于两盆植物的生长阶段不同，观察到的差异还有其他可能的解释。")
        idea = ("可验证问题是定时浇水能否改善土壤湿度的稳定性。以等量的按需浇水方案作对照，保持种子、土壤与光照一致。"
                "比较两组湿度在目标范围内的天数与总耗水量。仍需更多独立样本和跨季节的观测。")
        note = dict(id=key, title="窗台植物观察", tags=["观察"],
                    scope="仅读正文，未读图" if partial else "已读全部正文与图片",
                    coverage="partial" if partial else "full",
                    body=body if paired else body+"\n低相关，单次日常观察没有提供可迁移到其他任务的检验依据。",
                    transfer_title="浇水对照" if paired else "",transfer_body=idea if paired else "")
        result = short_notes.save(self.root,job,note)
        self.assertEqual(result["state"],"partial" if partial else "archived")
        catalog = self.reader.make_catalog()
        self.assertEqual(catalog["count"],1)
        card = catalog["items"][0]
        self.assertEqual(card["source"],url)
        self.assertEqual(card["path"],Path(result["path"]).name)
        return card

    def test_companion_appears_with_source_only(self):
        card = self.card()
        self.assertEqual(card["summaryTitle"],"浇水对照")
        self.assertTrue((self.reader.VAULT/card["summaryPath"]).is_file())
        self.assertEqual(card["coverage"],"full")

    def test_partial_keeps_reader_warning_and_actual_scope(self):
        card = self.card(partial=True,paired=False)
        self.assertFalse(card["summaryPath"])
        self.assertEqual(card["coverage"],"excerpt")
        self.assertIn("仅读正文", (self.reader.VAULT/card["path"]).read_text(encoding="utf-8"))

    def test_fixed_thread_partial_without_short_session_metadata(self):
        self.reader.VAULT.mkdir(parents=True)
        (self.reader.VAULT / "garden.md").write_text(
            "---\nkind: source\ncoverage: partial\ntitle: Garden\n---\n# Garden\n配图 2/3\n",
            encoding="utf8")
        self.assertEqual(self.reader.make_catalog()["items"][0]["coverage"], "excerpt")
