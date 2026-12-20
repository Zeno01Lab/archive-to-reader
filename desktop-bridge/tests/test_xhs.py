"""Static checks only. Real iOS Share Sheet and Shortcut execution require an iPhone."""
from pathlib import Path
import sys
import plistlib
import re
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from phone.ios.build import build
from phone.ios.build_xhs import build_xhs

TEMPLATE = plistlib.loads(plistlib.dumps(build_xhs(), fmt=plistlib.FMT_BINARY))
ACTIONS = TEMPLATE["WFWorkflowActions"]
PARAMS = [action["WFWorkflowActionParameters"] for action in ACTIONS]
LINK_RE = re.compile(PARAMS[1]["WFMatchTextPattern"])


class CompanionTests(unittest.TestCase):
    def test_expected_inputs_and_no_network_or_configuration(self):
        self.assertEqual(TEMPLATE["WFWorkflowNoInputBehavior"]["Name"], "WFWorkflowNoInputBehaviorGetClipboard")
        self.assertFalse(TEMPLATE["WFWorkflowImportQuestions"])
        self.assertEqual([a["WFWorkflowActionIdentifier"].removeprefix("is.workflow.actions.") for a in ACTIONS],
                         ["gettext","text.match","conditional","gettext","runworkflow","conditional","showresult","conditional"])
        self.assertNotRegex(repr(TEMPLATE), r"Bearer |Authorization|mobile/inbox|http://|https://")

    def test_match_only_flows_into_original_shortcut(self):
        self.assertEqual(PARAMS[2]["WFCondition"],100)
        self.assertEqual([PARAMS[i]["WFControlFlowMode"] for i in (2,5,7)], [0,1,2])
        self.assertEqual(len(set(PARAMS[i]["GroupingIdentifier"] for i in (2,5,7))),1)
        matched = PARAMS[1]["UUID"]
        self.assertEqual(PARAMS[2]["WFInput"]["Variable"]["Value"]["OutputUUID"], matched)
        self.assertEqual(PARAMS[3]["WFTextActionText"]["Value"]["attachmentsByRange"]["{0, 1}"]["OutputUUID"],matched)
        self.assertEqual(PARAMS[4]["WFInput"]["Value"]["OutputUUID"],PARAMS[3]["UUID"])
        self.assertEqual(PARAMS[4]["WFWorkflow"]["workflowName"], "Send to Codex")
        self.assertEqual(PARAMS[4]["WFWorkflowName"], "Send to Codex")

    def test_links_with_tokens_and_surrounding_text(self):
        for url in ("https://xhslink.cn/o/EXAMPLE_1", "http://xhslink.com/a/EXAMPLE_2",
                    "https://www.xiaohongshu.com/discovery/item/EXAMPLE_ONLY?xsec_token=example%2B3%3D&xsec_source=app_share",
                    "https://www.xiaohongshu.com/explore/EXAMPLE_ONLY", "https://xiaohongshu.com/user/profile/example_user"):
            self.assertEqual(LINK_RE.findall("私人文字 "+url+"。复制后打开小红书"), [url])

    def test_private_content_never_matches(self):
        for text in ("", "无链接的文字", "https://example.org", "https://xhslink.cn.evil.example/o/1",
                     "https://example.org/?share=https://xhslink.cn/o/fake", "https://www.xiaohongshu.com/login",
                     '{"endpoint":"http://127.0.0.1:8765/mobile/inbox","authorization":"Bearer fake"}'):
            self.assertEqual(LINK_RE.findall(text), [])

    def test_sender_starts_blank_and_sends_only_text(self):
        template = plistlib.loads(plistlib.dumps(build(), fmt=plistlib.FMT_BINARY))
        params = [a["WFWorkflowActionParameters"] for a in template["WFWorkflowActions"]]
        self.assertEqual(template["WFWorkflowName"], "Send to Codex")
        self.assertEqual(template["WFWorkflowImportQuestions"][0]["DefaultValue"], "")
        self.assertEqual(params[0]["WFTextActionText"], "")
        self.assertNotRegex(repr(template), r"Bearer |mobile/inbox|https?://")
        self.assertEqual(params[2]["WFDictionaryKey"], "endpoint")
        self.assertEqual(params[3]["WFDictionaryKey"], "authorization")
        self.assertEqual(params[5]["WFHTTPMethod"], "POST")
        self.assertEqual(params[5]["WFHTTPBodyType"], "JSON")

        def attachment(value):
            return value["Value"]["attachmentsByRange"]["{0, 1}"]

        self.assertEqual(attachment(params[4]["WFTextActionText"]), {"Type": "ExtensionInput"})
        self.assertEqual(attachment(params[5]["WFURL"])["OutputUUID"], params[2]["UUID"])
        for field, name, index in (("WFHTTPHeaders", "Authorization", 3), ("WFJSONValues", "text", 4)):
            item, = params[5][field]["Value"]["WFDictionaryFieldValueItems"]
            self.assertEqual(item["WFKey"]["Value"]["string"], name)
            self.assertEqual(attachment(item["WFValue"])["OutputUUID"], params[index]["UUID"])


if __name__ == "__main__":
    unittest.main()
