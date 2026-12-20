"""Build a blank, offline URL collector for the already paired Send to Codex."""
if __package__:
    from .build import action, build, export, output, ref, text, uid
else:
    from build import action, build, export, output, ref, text, uid

TARGET = "Send to Codex"
# Match ordinary web URLs inside copied share blurbs. Do not include IP literals,
# local names, userinfo, surrounding prose or unmatched Markdown punctuation.
# Keep percent escapes, timestamps, signed share parameters and a fragment intact.
LINK = (r"(?i)(?<![a-z0-9+./?&=%_-])https?://"
        r"(?![a-z0-9.-]+\.(?:local|localhost|internal|lan|home|intranet|onion)(?![a-z0-9.-]))"
        r"(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+"
        r"(?:[a-z]{2,63}|xn--[a-z0-9-]{2,59})(?::[0-9]{1,5})?"
        r"(?![a-z0-9_@:%-]|\.[a-z0-9-])"
        r"(?:[/?#](?:[a-z0-9~%_/?#&=+.:;,$!*@-]|\([a-z0-9~%_/?#&=+.:;,$!*@-]*\)"
        r"|(?<=[/=+#_-])[\u3400-\u9fff]+)*(?<![.,;:!?]))?")


def build_link():
    base = build()
    group = uid("link-found")
    base["WFWorkflowName"] = "Link to Codex"
    base["WFWorkflowIcon"]["WFWorkflowIconStartColor"] = 463140863
    base["WFWorkflowImportQuestions"] = []
    base["WFWorkflowNoInputBehavior"] = {"Name": "WFWorkflowNoInputBehaviorGetClipboard",
                                         "Parameters": {}}
    base["WFWorkflowActions"] = [
        action("gettext", "link-source", WFTextActionText=text({"Type": "ExtensionInput"}),
               CustomOutputName="Shared or copied text"),
        action("text.match", "link-urls", WFMatchTextPattern=LINK, WFMatchTextCaseSensitive=False,
               text=text(output("link-source", "Shared or copied text"))),
        action("conditional", "link-if", GroupingIdentifier=group, WFControlFlowMode=0,
               WFCondition=100, WFInput={"Type": "Variable", "Variable": ref("link-urls", "Matches")}),
        action("text.combine", "link-result", text=ref("link-urls", "Matches"),
               WFTextSeparator="New Lines", CustomOutputName="Web links"),
        action("runworkflow", "link-run", WFWorkflowName=TARGET,
               WFWorkflow={"workflowName": TARGET, "isSelf": False},
               WFInput=ref("link-result", "Web links")),
        action("conditional", "link-else", GroupingIdentifier=group, WFControlFlowMode=1),
        action("showresult", "link-missing", Text="没找到网页链接，未发送。请先点「复制链接」再运行。"),
        action("conditional", "link-end", GroupingIdentifier=group, WFControlFlowMode=2),
    ]
    return base


if __name__ == "__main__":
    export(build_link())
