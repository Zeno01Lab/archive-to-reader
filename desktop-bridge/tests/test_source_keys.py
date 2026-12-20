"""Synthetic shares only. No network, device, database, or private data."""
import hashlib
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from source_keys import identify


class SourceKeyTests(unittest.TestCase):
    def assert_separate(self, text):
        self.assertEqual(identify(text), {
            "key": None, "fingerprint": hashlib.sha256(text.encode()).hexdigest(),
            "eligible": False, "batchable": False, "versioned": False,
        })

    def test_exact_and_tracking_only(self):
        url = "https://zhuanlan.zhihu.com/p/121?reply=Ab+c%2F1#p2"
        original = identify(url)
        self.assertTrue(original["eligible"])
        self.assertEqual(original["key"], url)
        self.assertEqual(original["fingerprint"], hashlib.sha256(url.encode()).hexdigest())
        self.assertEqual(original, identify(url.replace("?", "?utm_psn=123&")
                                            .replace("#", "&utm_medium=web&utm_source=phone#")))
        self.assertEqual(identify("https://b23.tv/XyZ"), identify("https://b23.tv/XyZ?share_source=copy"))

    def test_zhihu_tracking_is_path_specific(self):
        params = "?share_code=XyZ_23&utm_psn=123"
        for url in ("https://zhuanlan.zhihu.com/p/123", "https://www.zhihu.com/question/1/answer/2"):
            self.assertEqual(identify(url), identify(url + params))
        for url in ("https://www.zhihu.com/question/1", "https://xhslink.com/a/Ab"):
            self.assertNotEqual(identify(url), identify(url + params))

    def test_rednote_templates_keep_caption_and_link_distinct(self):
        url = "http://xhslink.com/a/Test_42"
        for text in (f"短文 {url}\n复制后打开【小红书】查看笔记！",
                     f"{url} 复制后打开小红书",
                     f"小朋友发布了一篇小红书笔记，快来看吧！ 😆 Abcd 😆 {url}，复制本条信息，打开【小红书】App查看精彩内容！",
                     f"Test shared a note on Rednote. Check it out! {url} Copy and open Rednote to view the full post!",
                     f"{url} Copy and open Rednote"):
            with self.subTest(text=text):
                info = identify(text)
                self.assertEqual(info["key"], url)
                self.assertTrue(info["batchable"])
                self.assertNotEqual(info["fingerprint"], identify(url)["fingerprint"])
                self.assertEqual(info, identify(text.replace(url, url + "?utm_source=phone")))

    def test_rednote_invitations_and_research_titles(self):
        url = "https://xhslink.cn/o/Demo"
        for invitation in ("复制文本并前往【小红书】，直接就能阅读笔记。", "拷走口令，来【小红书】瞅瞅~",
                           "这篇笔记在【小红书】等你来读~", "存下链接，去【小红书】阅读全文~", "跳转【小红书】看看这篇分享！"):
            for title in ("[示例招聘] 申请指南", "新论文发布", "课程总结", "天气分析"):
                with self.subTest(title=title, invitation=invitation):
                    info = identify(f"{title} {url}\n{invitation}")
                    self.assertTrue(info["eligible"])
                    self.assertEqual(info["batchable"], title.startswith("[示例招聘]"))
            self.assert_separate(f"分析一下这篇 {url} {invitation}")
            self.assert_separate(f"{url} {invitation} 补读第三页")
            self.assert_separate(f"{url} {invitation} 换种格式")

    def test_ordinary_posts(self):
        for text in ("https://xhslink.cn/o/AbCd",
                     "https://www.xiaohongshu.com/explore/123?xsec_token=demo%2B3%3D&xsec_source=app_share",
                     "https://www.xiaohongshu.com/discovery/item/123",
                     "一个问题 - 小明的回答 - 知乎\nhttps://www.zhihu.com/question/1/answer/2?share_code=X",
                     "https://mp.weixin.qq.com/s/Fake_123",
                     "https://mp.weixin.qq.com/s?__biz=ZXhh==&mid=1&idx=2&sn=abc&chksm=X%2B#wechat_redirect"):
            with self.subTest(text=text):
                self.assertTrue(identify(text)["eligible"])
                self.assertTrue(identify(text)["batchable"])
                self.assertFalse(identify(text)["versioned"])

    def test_video_or_complex_items_never_batched(self):
        for text in ("https://v.douyin.com/Foo_42/",
                     "7.32 复制打开抖音，看看【小明的作品】小草 https://v.douyin.com/Foo_42/ Xyz:/ 01/02",
                     "https://www.douyin.com/video/123",
                     "【小草-哔哩哔哩】 https://b23.tv/AbC42",
                     "https://www.bilibili.com/video/BV1test7/?p=2&t=95&share_source=copy_web",
                     "https://www.youtube.com/watch?v=abc_12-DEF3&t=183s&list=PL_example",
                     "https://youtu.be/abc_12-DEF3?si=ab_C-9&t=1m23s",
                     "https://www.zhihu.com/question/1/answer/2#comment-66",
                     "https://xhslink.cn/o/AbCd?comment_id=1",
                     "https://www.xiaohongshu.com/explore/123?unknown=yes",
                     "https://github.com/example/repo/blob/main/notes.py#L12"):
            with self.subTest(text=text):
                self.assertTrue(identify(text)["eligible"])
                self.assertFalse(identify(text)["batchable"])
                self.assertFalse(identify(text)["versioned"])

    def test_different_sources_or_meaningful_parameters(self):
        url = "https://xhslink.com/a/AbC"
        urls = [url, url.lower(), url + "/", url.replace(".com", ".cn"),
                url.replace("https:", "http:")] + [url + "?" + q for q in (
                    "xsec_token=ABC", "xsec_token=abc", "xsec_token=abc%2B1",
                    "xsec_token=abc+1", "p=1", "p=2", "t=1", "t=2",
                    "unknown", "unknown=", "unknown=1", "utm_unknown=1",
                    "a=1&b=2", "b=2&a=1", "a=1&a=1", "a=1&", "a=1",
                    "utm_source=phone;p=2", "p=2#reply-1", "p=2#reply-2")]
        for field in ("key", "fingerprint"):
            values = {identify(text)[field] for text in urls}
            self.assertNotIn(None, values)
            self.assertEqual(len(values), len(urls))

    def test_version_pins(self):
        sha = "a0" * 20
        arxiv = "https://arxiv.org/abs/9913.00003"
        for url in (arxiv + "v2", "https://arxiv.org/pdf/9913.00003v12.pdf#page=4",
                    f"https://github.com/example/repo/commit/{sha}",
                    f"https://github.com/example/repo/blob/{sha}/notes.txt#L1"):
            with self.subTest(url=url):
                self.assertTrue(identify(url)["versioned"])
                self.assertFalse(identify(url)["batchable"])
        for url in (arxiv, arxiv + "#v2", arxiv + "?v=1",
                    "https://github.com/example/repo/commit/abcdef0",
                    f"https://github.com/example/repo/commit/{sha}#commitcomment-12",
                    f"https://github.com/example/repo/blob/main/{sha}"):
            self.assertFalse(identify(url)["versioned"])
        self.assertNotEqual(identify(arxiv + "v1")["key"], identify(arxiv + "v2")["key"])

    def test_no_silent_merges_for_commands_private_files_or_mixed_shares(self):
        url = "https://xhslink.cn/o/AbC"
        for text in ("", "同名标题", "同名标题 " + url, url + "\n" + url, url + "," + url,
                     "https://example.org/?target=" + url, "file:///Z:/test.pdf",
                     "https://xhslink.cn.evil.example/o/AbC", "https://user@xhslink.cn/o/AbC",
                     "https://127.0.0.1/mobile", "https://[::1", "https://mp.weixin.qq.com/s",
                     "https://www.youtube.com/watch?list=abc", "https://www.xiaohongshu.com/login",
                     "快照 Z:\\.private\\attachments\\test.pdf " + url, "补读 " + url,
                     "强制重新整理 " + url + " 复制后打开小红书", "更新 " + url,
                     "force " + url + " Copy and open Rednote", url + " 请看评论",
                     url + "\n只看第二页", url + " 复制后打开小红书，再对比旧版"):
            with self.subTest(text=text):
                self.assert_separate(text)


if __name__ == "__main__":
    unittest.main()
