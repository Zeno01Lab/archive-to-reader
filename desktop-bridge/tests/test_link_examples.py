"""Exercise the exported Match Text pattern locally. No browser, device or HTTP calls."""
from pathlib import Path
import plistlib
import re
import sys
import unittest
from urllib.parse import urlunsplit
from uuid import uuid4


sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from phone.ios.build_link import build_link


class LinkExampleTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        workflow = plistlib.loads(plistlib.dumps(build_link(), fmt=plistlib.FMT_BINARY))
        match = workflow["WFWorkflowActions"][1]
        if match["WFWorkflowActionIdentifier"] != "is.workflow.actions.text.match":
            raise AssertionError("Expected the second action to be Match Text")
        cls.pattern = match["WFWorkflowActionParameters"]["WFMatchTextPattern"]

    def test_copy_and_share_formats(self):
        examples = (
            ("小红书", "https://xhslink.cn/o/EXAMPLE_1", " 复制后打开小红书"),
            ("小红书旧版", "http://xhslink.com/a/EXAMPLE_2", " Copy and open Rednote"),
            ("小红书原文", "https://www.xiaohongshu.com/discovery/item/EXAMPLE_ONLY"
             "?xsec_token=demo%2B3%3D&xsec_source=app_share", "。"),
            ("知乎回答", "https://www.zhihu.com/question/EXAMPLE/answer/DEMO?share_code=XyZ_23", "，请看回答"),
            ("知乎专栏", "https://zhuanlan.zhihu.com/p/EXAMPLE?share_code=demo-1&utm_psn=123", "。"),
            ("哔哩哔哩短链", "https://b23.tv/EXAMPLE", " - 哔哩哔哩"),
            ("B站视频", "https://www.bilibili.com/video/BV1test7/?p=2&t=95&share_source=copy_web", "！"),
            ("YouTube", "https://www.youtube.com/watch?v=abc_12-DEF3&t=183s&list=PL_example", " 🎥"),
            ("YouTube 短链", "https://youtu.be/abc_12-DEF3?si=ab_C-9&t=1m23s", "。"),
            ("微信公众号短文", "https://mp.weixin.qq.com/s/Test-link_002", "」"),
            ("微信公众号原文", "https://mp.weixin.qq.com/s?__biz=ZXhhbXBsZQ==&mid=20001"
             "&idx=1&sn=123abcd&chksm=ab%2Bcd%2Fef%3D#wechat_redirect", "，微信文章"),
        )
        for title, url, suffix in examples:
            with self.subTest(title=title):
                self.assertEqual(re.findall(self.pattern, f"【{title}】 {url}{suffix}"), [url])

    def test_other_public_sites_preserve_path_query_and_fragment(self):
        for url in ("https://arxiv.org/abs/0000.00000v2",
                    "https://arxiv.org/pdf/0000.00000#page=8",
                    "https://github.com/example/project/blob/main/src/sample.py#L20-L34",
                    "https://en.wikipedia.org/wiki/Basil_(plant)",
                    "https://zh.wikipedia.org/wiki/植物",
                    "https://example.org/search?q=阳台种植&lang=zh-CN",
                    "https://example.org/search?q=%E8%8A%B1%E5%8D%89+ABC&lang=zh-CN",
                    "HTTPS://EXAMPLE.ORG/CaseSensitive"):
            with self.subTest(url=url):
                self.assertEqual(re.findall(self.pattern, url), [url])

    def test_only_links_in_source_order_without_wrapping_punctuation(self):
        urls = ["https://b23.tv/EXAMPLE", "https://zhuanlan.zhihu.com/p/EXAMPLE",
                "https://youtu.be/abc_12-DEF3?t=83", "https://arxiv.org/abs/0000.00000"]
        copied = (f"请看这条：『{urls[0]}』。\r\n[第二篇]({urls[1]})\n"
                  f"第三篇 {urls[2]}，第四篇 {urls[3]}。\n不要带上其他文字。")
        self.assertEqual(re.findall(self.pattern, copied), urls)

    def test_no_local_endpoints_credentials_or_unrelated_text(self):
        def with_userinfo(value, path):
            netloc = "@".join((f"reader.example.org:{value}", "other.example.org"))
            return urlunsplit(("https", netloc, path, "", ""))

        for value in ("", "未复制任何链接", "Authorization: Bearer dummy",
                      "shortcuts://run-shortcut?name=Demo", "file:///tmp/example.pdf",
                      "http://localhost:8080/mobile", "https://127.0.0.1/",
                      "http://workstation.local/notes", "http://laptop.home:80/path",
                      with_userinfo(1234, "/"),
                      "https://198.51.100.8/test", "http://203.0.113.5/news",
                      "http://192.0.2.2/mobile/inbox", "http://[::1]:4000/path",
                      with_userinfo(uuid4().hex, "/doc"),
                      "https://account@example.org/private",
                      '{"endpoint":"http://192.0.2.8:8765/mobile/inbox",'
                      '"authorization":"Bearer dummy"}'):
            with self.subTest(value=value):
                self.assertEqual(re.findall(self.pattern, value), [])

    def test_distinct_local_and_public_links(self):
        wanted = "https://mp.weixin.qq.com/s/Demo_X"
        copied = f"http://192.0.2.10:8765/mobile\n{wanted}\nAuthorization: Bearer dummy"
        self.assertEqual(re.findall(self.pattern, copied), [wanted])


if __name__ == "__main__":
    unittest.main()
