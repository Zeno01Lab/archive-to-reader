"""Isolated Markdown fixtures only. No inbox, browser, network or production vault."""
from pathlib import Path
import sys
import tempfile
import unittest
from uuid import uuid4

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from archive_proof import scan


URL = "https://arxiv.org/abs/9913.00002v2"
BODY = ("原作者采用相同输入，分两组分别记录设置变动前后的输出。先固定浇水量，再独立检查温度和光照变化。"
        "文中给出的表格显示光照变化后有两个样本未达标。样本量有限，不能据此推断在其他季节里也有同样的结果。")
IDEA = ("## 研究迁移构想\n用同一批种苗和独立的测量工具比较两种方法，统一设置可用的采样预算。"
        "若两种策略在不同湿度下的达标率没有差异，就不能证明这项改变有价值。实验还需要新的气候数据，当前尚未验证。")


class ProofTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.vault = Path(tmp.name) / "vault"
        self.folder = self.vault / "00_收件箱"
        self.folder.mkdir(parents=True)
        self.delivery = str(uuid4())
        self.main = self.folder / "材料.md"
        self.other = self.folder / "构想 一.md"
        self.index = self.vault / "README.md"
        self.source = f"""---
phone_delivery_id: "{self.delivery}"
kind: source
source_url: '{URL}'
coverage: full
scope: "读完正文和附录共 12 页"
transfer: ./构想%20一.md
---
# 材料
[原文]({URL}) · [研究迁移](<构想%20一.md>)
{BODY}
"""
        self.write(self.main, self.source)
        self.write(self.other, IDEA + "\n[来源](./材料.md#材料)")
        self.write(self.index, "[材料](00_收件箱/材料.md) · [构想](<00_收件箱/构想%20一.md>)")

    def write(self, path, value):
        path.write_text(value, encoding="utf-8-sig")

    def result(self, text=URL):
        return scan(self.vault, {self.delivery: text}).get(self.delivery)

    def assertPartial(self, text=URL):
        result = self.result(text)
        self.assertEqual(result["state"], "partial")
        self.assertFalse(result["reusable"])

    def test_new_indexed_bidirectional_archive(self):
        self.assertEqual(self.result(URL + "?utm_campaign=demo"),
                         dict(state="archived", reusable=True, path="00_收件箱/材料.md",
                              scope="读完正文和附录共 12 页"))
        self.assertEqual(scan(self.vault, {}), {})
        self.assertEqual(scan(self.vault, {"garbage": URL, str(uuid4()): URL}), {})
        self.assertIsNone(self.result("plain text"))
        self.assertIsNone(self.result(URL[:-1] + "1"))
        self.assertIsNone(self.result(URL + "?page=7"))
        self.assertPartial(URL + "\nhttps://example.org/second")

    def test_source_label_and_inline_text_are_not_missing_coverage(self):
        import hashlib
        self.write(self.main, self.source.replace("12 页","12 页。网址仅作来源标识。"))
        self.assertEqual(self.result()["state"], "archived")
        self.write(self.main, self.source.replace("12 页","12 页。网址仅作来源标识。仅看封面"))
        self.assertPartial()
        digest = hashlib.sha256(BODY.encode()).hexdigest()
        self.write(self.main, self.source.replace(f"source_url: '{URL}'",
                 f"source_url: 用户直接投递\ninput_sha256: {digest}").replace(URL,"用户直接投递"))
        self.assertEqual(self.result(BODY)["state"], "archived")
        self.assertFalse(self.result(BODY)["reusable"])
        self.assertIsNone(self.result(BODY+"改"))

    def test_missing_index_or_not_really_linked(self):
        for content in ("[only](00_收件箱/构想%20一.md)", "<!-- [材料](00_收件箱/材料.md) -->",
                        "```markdown\n[材料](00_收件箱/材料.md)\n```"):
            self.write(self.index, content)
            self.assertIsNone(self.result())
        self.index.unlink()
        self.assertIsNone(self.result())

    def test_transfer_must_be_real_indexed_and_bidirectional(self):
        self.write(self.other, IDEA)
        self.assertPartial()
        self.write(self.other, "[来源](材料.md) 尚待撰写")
        self.assertPartial()
        self.write(self.other, IDEA + "\n[来源](材料.md)")
        self.write(self.main, self.source.replace("[研究迁移](<构想%20一.md>)", ""))
        self.assertPartial()
        self.write(self.main, self.source)
        self.write(self.index, "[材料](00_收件箱/材料.md)")
        self.assertPartial()

    def test_low_relevance_requires_reason(self):
        source = self.source.replace("transfer: ./构想%20一.md", "transfer: low")
        self.other.unlink()
        self.write(self.main, source + "低相关。")
        self.assertPartial()
        self.write(self.main, source + "低相关，材料只涉及办理手续和提交期限，没有可迁移的研究机制。")
        self.assertTrue(self.result()["reusable"])

    def test_partial_coverage_and_conflicts(self):
        for changed in (self.source.replace("coverage: full", "coverage: partial"),
                        self.source.replace("读完正文和附录共 12 页", "仅摘要，未读正文"),
                        self.source.replace("读完正文和附录共 12 页", "已读图片 3/5 张"),
                        self.source + "正文已读，视频未听全。",
                        self.source + "读取范围：仅标题可见，正文无法读取。"):
            self.write(self.main, changed)
            self.assertPartial()
        self.write(self.main, self.source.replace(URL, "https://example.org/different", 1))
        self.assertIsNone(self.result())

    def test_successful_access_and_optional_work_do_not_hide_the_source(self):
        for scope in (
            "已登录 Chrome 核对正文 1/1，配图 3/3 逐张 OCR。",
            "登录成功。读完正文和图片 2/2。未运行工具。",
            "已登录 Chrome 只读打开原帖，核读正文 1/1、配图 2/2。未运行 DEMO。",
            "已登录 Chrome，正文 1/1，配图 3/3。未运行 GIS。",
            "全文及全部图片 4/4，未取得原始测量数据。未实测软件。",
            "完整核读正文与 1/1 张图。公开页未显示评论正文。另核读论文图 1/2 说明。",
            "读完正文和配图 2/2。作者的原始数据未公开在本帖。",
        ):
            with self.subTest(scope=scope):
                note = self.source.replace("读完正文和附录共 12 页", scope)
                self.write(self.main, note + "**实读范围**　" + scope)
                self.assertEqual(self.result()["state"], "archived")

    def test_gaps_survive_login_and_exemptions(self):
        for scope in (
            "已登录 Chrome 核对原帖", "登录成功，读到分享文案", "登录后可见正文",
            "已登录，正文 1/1，图片 2/3", "读完标题和截断的分享文案",
            "已读正文，附件打不开。未运行工具。", "已登录，正文读取失败",
            "读完正文，逐图 OCR 1／3。未运行工具。", "已登录 Chrome，配图总数未知",
            "已登录，已读正文，音频 0/207 秒，未运行工具", "读完正文，视频没有听完。",
            "正文 1/1，配图 3/2 张", "已登录，读完正文，缺页", "登录成功，正文未读",
            "未登录，核对正文 1/1", "正文未公开在本帖", "没有通读全文或复现实验",
            "已登录，配图 1/2，另核读论文图 1/2 说明。", "只读标题，正文待补",
            "已登录，正文仅见预览。", "读完正文，附件缺失", "读完正文，视频只看到开头",
            "读完正文，部分图片未公开在本帖。", "已读正文，录音 0/0 秒",
            "读完正文，图片未执行 OCR", "正文 1/1，配图未运行 OCR",
            "读完正文，未运行 OCR。", "正文已读，未运行 ASR。",
            "读完正文。未执行 ASR。", "已登录 Chrome，正文访问受限",
            "正文被拦截，已登录 Chrome", "只拿到标题和正文预览", "已登录，正文需验证",
            "正文完整，配图 2/3，即使附录 1/1。", "已登录，正文 1/1，图片总数不明",
        ):
            with self.subTest(scope=scope):
                self.write(self.main, self.source.replace("读完正文和附录共 12 页", scope))
                self.assertPartial()

    def test_reading_conflicts_in_body_win_over_full_metadata(self):
        for line in ("读取范围：配图 1/3", "**实读范围**　视频 12/18 秒", "音频 0/207 秒。",
                     "实读范围：已登录 Chrome，原帖需要验证。", "附件缺页。", "正文无法打开。",
                     "登录失败，未能读取原文。", "配图未读。", "视频未听全。", "附件未打开。"):
            with self.subTest(line=line):
                self.write(self.main, self.source + line)
                self.assertPartial()

    def test_access_is_not_a_read_and_late_scope_conflicts_count(self):
        for scope in ("登录成功，正文可见", "已登录，可访问图片", "正文预览已打开",
                      "正文 1/1，配图只有封面", "已登录，图片有三张，还需核读"):
            with self.subTest(scope=scope):
                self.write(self.main, self.source.replace("读完正文和附录共 12 页", scope))
                self.assertPartial()
        for line in ("实读范围：配图 2/4", "正文核读完毕，视频未核听。", "配图 2/3，另有一页缺失。"):
            with self.subTest(line=line):
                self.write(self.main, self.source + "正文很长。\n" * 1200 + line)
                self.assertPartial()

    def test_source_coverage_cannot_be_overridden_by_a_full_summary(self):
        for label in ("excerpt", "url-only", "partial"):
            with self.subTest(label=label):
                fields = "coverage: full\nsource_coverage: " + label
                self.write(self.main, self.source.replace("coverage: full", fields))
                self.assertPartial()
        self.write(self.main, self.source.replace("coverage: full", "coverage: full\nsource_coverage: full"))
        self.assertEqual(self.result()["state"], "archived")

    def test_conflicting_archives_for_one_delivery_require_review(self):
        self.write(self.folder / "第二篇.md", self.source.replace("coverage: full", "coverage: partial"))
        self.write(self.index, self.index.read_text(encoding="utf-8-sig") + " [重档](00_收件箱/第二篇.md)")
        self.assertPartial()

    def test_bridge_in_an_article_name_is_not_a_service_log(self):
        note = self.source.replace("# 材料", "# Garden Bridge") + "配图 1/3 是封面，配图 2/3 是花园。"
        self.write(self.main, note)
        self.assertEqual(self.result()["state"], "archived")
        for title in ("Phone-to-Codex-Bridge", "Mobile_Bridge", "Bridge 验收", "Bridge 测试",
                      "工程记录", "投递测试", "手机桥接", "研究迁移"):
            with self.subTest(title=title):
                self.write(self.main, note.replace("Garden Bridge", title))
                self.assertIsNone(self.result())
        self.write(self.main, note.replace("kind: source", "synthetic: true\nkind: source"))
        self.assertIsNone(self.result())
        self.write(self.main, note.replace("kind: source", ""))
        self.assertIsNone(self.result())

    def test_redacted_share_parameters_confirm_only_the_same_post(self):
        for link in ("https://xhslink.cn/o/Ex", "https://m.xiaohongshu.com/explore/Article"):
            self.write(self.main, self.source.replace(URL, link))
            result = self.result("读书会 " + link + "?xsec_token=sample&share_id=example")
            self.assertEqual(result["state"], "archived")
            self.assertFalse(result["reusable"])
            self.assertNotIn("sample", str(result))
            self.assertIsNone(self.result(link + "2?share_id=example"))
            self.assertIsNone(self.result(link + "?content=other"))
            self.assertIsNone(self.result("https://example.org/?u=" + link))

    def test_access_only_and_missing_media_do_not_prove_coverage(self):
        for scope in ("已登录 Chrome，正文待核实", "已登录 Chrome，正文加载中",
                      "登录成功，图片待核对", "已读分享文案，正文无法打开",
                      "预览了正文，配图未知", "图片 1/1，视频 0/100 秒",
                      "已读正文，配图还有两张没看", "网页只显示正文开头",
                      "正文 1/1，图 3/3。视频缺少声音", "已登录 Chrome，读到正文预览"):
            with self.subTest(scope=scope):
                self.write(self.main, self.source.replace("读完正文和附录共 12 页", scope))
                self.assertPartial()

    def test_no_placeholders_quotes_examples_or_engineering_notes(self):
        for changed in (self.source.replace(BODY, "后续补充"), self.source.replace(BODY, "> " + BODY),
                        self.source.replace(BODY, f"```\n{BODY}\n```"), self.source.replace("source\n", "transfer\n"),
                        self.source.replace("# 材料", "# 投递验收"), self.source.replace("# 材料", "# 研究迁移构想"),
                        self.source.replace("kind:", "synthetic: true\nkind:"),
                        self.source.replace("kind:", f"phone_delivery_id: {uuid4()}\nkind:"),
                        self.source.replace("读完正文和附录共 12 页", "正文 token=redacted"),
                        self.source.replace("读完正文和附录共 12 页", "TODO")):
            self.write(self.main, changed)
            self.assertIsNone(self.result())

    def test_legacy_body_or_yaml_but_never_reusable(self):
        legacy = (f"手机投递编号：**{self.delivery}**。\n[原始短链]({URL}) · [构想](构想%20一.md)"
                  f"\n读取范围：全文共 12 页均已读。\n{BODY}")
        self.write(self.main, legacy)
        self.assertEqual(self.result()["state"], "archived")
        self.assertFalse(self.result()["reusable"])
        self.write(self.main, "引用上次" + legacy)
        self.assertIsNone(self.result())
        self.write(self.main, f"---\ndelivery_id: {self.delivery}\nsource: {URL}\ncoverage: 仅正文\n---\n{BODY}")
        self.assertPartial()

    def test_historical_exact_xhs_id_only(self):
        post = "000000000000000000000001"
        self.write(self.main, f"---\ndelivery_id: {self.delivery}\nsource_id: xhs:{post}\n"
                              f"coverage: 只读正文，图未读\n---\n{BODY}")
        self.assertPartial("https://www.xiaohongshu.com/explore/" + post + "?xsec_token=demo")
        self.assertIsNone(self.result("https://bad.example.org/explore/" + post))
        self.assertIsNone(self.result("https://www.xiaohongshu.com/explore/" + post + "0"))

    def test_redacted_post_url_corroborates_without_reuse_or_token_echo(self):
        post = "https://www.xiaohongshu.com/explore/000000000000000000000001"
        self.write(self.main, self.source.replace(URL, post))
        result = self.result(post + "?xsec_token=privatevalue")
        self.assertEqual(result["state"], "archived")
        self.assertFalse(result["reusable"])
        self.assertNotIn("privatevalue", repr(result))
        self.assertIsNone(self.result(post + "a?xsec_token=privatevalue"))

    def test_post_id_alone_cannot_discard_unknown_fields_or_fragments(self):
        post = "https://www.xiaohongshu.com/explore/000000000000000000000001"
        other = post.replace("/explore/", "/discovery/item/")
        self.write(self.main, self.source.replace(URL, post))
        self.assertFalse(self.result(other + "?xsec_token=example&share_id=demo")["reusable"])
        for suffix in ("?page=9", "?xsec_token=example&note=other", "#comments"):
            with self.subTest(suffix=suffix):
                self.write(self.main, self.source.replace(URL, post))
                self.assertIsNone(self.result(other + suffix))
                self.write(self.main, self.source.replace(URL, post + suffix))
                self.assertIsNone(self.result(other))

    def test_only_the_explicit_delivery_is_credited(self):
        reference = str(uuid4())
        self.write(self.main, self.source + f"引用历史手机投递编号：{reference}。")
        self.assertEqual(set(scan(self.vault, {reference: URL, self.delivery: URL})), {self.delivery})
        self.write(self.main, self.source + f"手机投递编号：{reference}。")
        self.assertEqual(scan(self.vault, {reference: URL, self.delivery: URL}), {})

    def test_no_external_paths_or_hidden_files(self):
        self.write(self.vault.parent / "other.md", self.source)
        self.write(self.vault / ".hidden.md", self.source)
        self.write(self.index, "[out](%2E%2E/other.md) [hidden](.hidden.md) [unc](//host/share/file.md)")
        self.assertIsNone(self.result())

    def test_cached_candidates_are_checked_again(self):
        self.assertTrue(self.result()["reusable"])
        self.write(self.main, self.source.replace("coverage: full", "coverage: partial"))
        self.assertPartial()
        self.main.unlink()
        self.assertIsNone(self.result())

    def test_competing_records_disable_reuse(self):
        self.write(self.folder / "第二篇.md", self.source)
        self.write(self.index, self.index.read_text(encoding="utf-8-sig") + " [重档](00_收件箱/第二篇.md)")
        self.assertFalse(self.result()["reusable"])


if __name__ == "__main__":
    unittest.main()
