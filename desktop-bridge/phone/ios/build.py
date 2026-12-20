"""Generate an unsigned, unconfigured Apple Shortcuts template offline."""
import argparse
from pathlib import Path
from uuid import NAMESPACE_DNS, uuid5
import plistlib


def uid(label):
    return str(uuid5(NAMESPACE_DNS, "clipping-cabinet-public-v1." + label)).upper()


def action(name, label, **params):
    return {"WFWorkflowActionIdentifier": "is.workflow.actions." + name,
            "WFWorkflowActionParameters": {"UUID": uid(label), **params}}


def output(label, name):
    return {"Type": "ActionOutput", "OutputUUID": uid(label), "OutputName": name}


def ref(label, name):
    return {"WFSerializationType": "WFTextTokenAttachment", "Value": output(label, name)}


def text(part):
    value = ({"string": part} if isinstance(part, str) else
             {"string": "\ufffc", "attachmentsByRange": {"{0, 1}": part}})
    return {"WFSerializationType": "WFTextTokenString", "Value": value}


def dictionary_field(name, variable):
    field = {"WFItemType": 0, "WFKey": text(name), "WFValue": text(variable)}
    return {"WFSerializationType": "WFDictionaryFieldValue",
            "Value": {"WFDictionaryFieldValueItems": [field]}}


def read_key(key):
    return action("getvalueforkey", key, WFDictionaryKey=key, WFGetDictionaryValueType="Value",
                  WFInput=ref("settings", "Dictionary"), CustomOutputName=key)


def build():
    actions = [
        action("gettext", "setup", WFTextActionText="", CustomOutputName="Setup"),
        action("detect.dictionary", "settings", WFInput=ref("setup", "Setup")),
        read_key("endpoint"),
        read_key("authorization"),
        action("gettext", "shared", WFTextActionText=text({"Type": "ExtensionInput"}),
               CustomOutputName="Shared Text"),
        action("downloadurl", "post", WFURL=text(output("endpoint", "endpoint")),
               WFHTTPMethod="POST", WFHTTPBodyType="JSON",
               WFHTTPHeaders=dictionary_field("Authorization", output("authorization", "authorization")),
               WFJSONValues=dictionary_field("text", output("shared", "Shared Text"))),
        action("showresult", "result", Text=text(output("post", "Contents of URL"))),
    ]
    return {
        "WFWorkflowName": "Send to Codex",
        "WFWorkflowClientVersion": "4018.0.4",
        "WFWorkflowMinimumClientVersion": 900,
        "WFWorkflowMinimumClientVersionString": "900",
        "WFWorkflowIcon": {"WFWorkflowIconStartColor": 431817727, "WFWorkflowIconGlyphNumber": 61440},
        "WFWorkflowTypes": ["ActionExtension"],
        "WFQuickActionSurfaces": [],
        "WFWorkflowInputContentItemClasses": ["WFStringContentItem", "WFURLContentItem"],
        "WFWorkflowOutputContentItemClasses": [],
        "WFWorkflowHasOutputFallback": False,
        "WFWorkflowHasShortcutInputVariables": True,
        "WFWorkflowNoInputBehavior": {
            "Name": "WFWorkflowNoInputBehaviorAskForInput",
            "Parameters": {"ItemClass": "WFStringContentItem"},
        },
        "WFWorkflowImportQuestions": [{
            "Category": "Parameter", "ActionIndex": 0, "ParameterKey": "WFTextActionText",
            "Text": "Paste the setup copied from your paired device. 请粘贴配对页复制的完整配置。",
            "DefaultValue": "",
        }],
        "WFWorkflowActions": actions,
    }


def export(workflow):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True, help="New file outside the repository")
    target = parser.parse_args().output
    if target.resolve().is_relative_to(Path(__file__).resolve().parents[2]):
        parser.error("Choose a location outside the repository")
    with target.open("xb") as handle:
        plistlib.dump(workflow, handle, fmt=plistlib.FMT_BINARY)
    print("Wrote a blank unsigned template. It requires separate signing for installation.")


if __name__ == "__main__":
    export(build())
