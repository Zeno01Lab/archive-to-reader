"""Create a credential-free Apple Shortcut for an existing Send to Codex shortcut."""
if __package__:
    from .build import action, build, export, output, ref, text, uid
else:
    from build import action, build, export, output, ref, text, uid

TARGET = "Send to Codex"
# Match supported post/profile URLs, never surrounding clipboard text or the pairing endpoint.
POST = (r"(?i)(?<![a-z0-9+./?&=%_-])https?://"
        r"(?:(?:www\.)?xhslink\.(?:cn|com)/[a-z0-9_/-]+"
        r"|(?:[a-z0-9-]+\.)*xiaohongshu\.com/(?:explore|discovery/item|user/profile|search_result)/[a-z0-9_-]+)"
        r"(?:[?#][a-z0-9_.~%+=&?/#:@-]+)?")


def build_xhs():
    base = build()
    group = uid("xhs-found")
    base["WFWorkflowName"] = "XHS to Codex"
    base["WFWorkflowIcon"]["WFWorkflowIconStartColor"] = 4282601983
    base["WFWorkflowImportQuestions"] = []
    base["WFWorkflowNoInputBehavior"] = {"Name": "WFWorkflowNoInputBehaviorGetClipboard",
                                         "Parameters": {}}
    base["WFWorkflowActions"] = [
        action("gettext", "xhs-source", WFTextActionText=text({"Type":"ExtensionInput"}),
               CustomOutputName="Shared or copied text"),
        action("text.match", "xhs-links", WFMatchTextPattern=POST, WFMatchTextCaseSensitive=False,
               text=text(output("xhs-source", "Shared or copied text"))),
        action("conditional", "xhs-if", GroupingIdentifier=group, WFControlFlowMode=0,
               WFCondition=100, WFInput={"Type":"Variable", "Variable":ref("xhs-links","Matches")}),
        action("gettext", "xhs-result", WFTextActionText=text(output("xhs-links", "Matches")),
               CustomOutputName="XHS links only"),
        action("runworkflow", "xhs-run", WFWorkflowName=TARGET,
               WFWorkflow={"workflowName":TARGET, "isSelf":False},
               WFInput=ref("xhs-result", "XHS links only")),
        action("conditional", "xhs-else", GroupingIdentifier=group, WFControlFlowMode=1),
        action("showresult", "xhs-missing", Text="没找到小红书链接，未发送。请先点「复制链接」。"),
        action("conditional", "xhs-end", GroupingIdentifier=group, WFControlFlowMode=2),
    ]
    return base


if __name__ == "__main__":
    export(build_xhs())
