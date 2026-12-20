"""Build a source release from an explicit list of distributable files."""
from __future__ import annotations

import argparse
import hashlib
import html
from pathlib import Path
import re
import stat
import unicodedata
from urllib.parse import unquote
from zipfile import ZIP_DEFLATED, ZipFile, ZipInfo


ROOT = Path(__file__).resolve().parent.parent
FILES = (
    ".agents/skills/social-archive/SKILL.md",
    ".github/workflows/check.yml",
    ".gitignore",
    "CHANGELOG.md",
    "LICENSE",
    "LICENSES/HTTP-Shortcuts-MIT.txt",
    "README.md",
    "README.zh-CN.md",
    "Setup.cmd",
    "Start.cmd",
    "THIRD_PARTY_NOTICES.md",
    "THIRD_PARTY_NOTICES.zh-CN.md",
    "bridge/.gitignore",
    "bridge/README.md",
    "bridge/README.zh-CN.md",
    "bridge/configure_local.py",
    "bridge/phone/shortcuts.template.json",
    "bridge/server.py",
    "bridge/tests/test_server.py",
    "capture.py",
    "desktop-bridge/.gitattributes",
    "desktop-bridge/.gitignore",
    "desktop-bridge/ARCHIVE_RULES.md",
    "desktop-bridge/README.md",
    "desktop-bridge/SECURITY.md",
    "desktop-bridge/allow_lan.ps1",
    "desktop-bridge/archive_proof.py",
    "desktop-bridge/configure_local.py",
    "desktop-bridge/create_panel_link.ps1",
    "desktop-bridge/desktop.pyw",
    "desktop-bridge/economy.py",
    "desktop-bridge/economy_report.py",
    "desktop-bridge/file_actions.py",
    "desktop-bridge/install_autostart.ps1",
    "desktop-bridge/mobile_access.py",
    "desktop-bridge/onboarding.py",
    "desktop-bridge/phone/README.md",
    "desktop-bridge/phone/build_import.py",
    "desktop-bridge/phone/ios/build.py",
    "desktop-bridge/phone/ios/build_link.py",
    "desktop-bridge/phone/ios/build_xhs.py",
    "desktop-bridge/phone/mobile.css",
    "desktop-bridge/phone/mobile.html",
    "desktop-bridge/phone/mobile.js",
    "desktop-bridge/phone/shortcuts.template.json",
    "desktop-bridge/register_notes.py",
    "desktop-bridge/remove_autostart.ps1",
    "desktop-bridge/requirements.txt",
    "desktop-bridge/server.py",
    "desktop-bridge/setup_window.py",
    "desktop-bridge/short_dispatch.py",
    "desktop-bridge/short_notes.py",
    "desktop-bridge/short_session.py",
    "desktop-bridge/short_store.py",
    "desktop-bridge/source_keys.py",
    "desktop-bridge/start_bridge.ps1",
    "desktop-bridge/stop_bridge.ps1",
    "desktop-bridge/supervisor.py",
    "desktop-bridge/task_identity.ps1",
    "desktop-bridge/tests/preview_mobile.cjs",
    "desktop-bridge/tests/preview_mobile.py",
    "desktop-bridge/tests/test_archive_proof.py",
    "desktop-bridge/tests/test_clean_install.py",
    "desktop-bridge/tests/test_desktop.py",
    "desktop-bridge/tests/test_desktop_short.py",
    "desktop-bridge/tests/test_economy.py",
    "desktop-bridge/tests/test_file_actions.py",
    "desktop-bridge/tests/test_link_examples.py",
    "desktop-bridge/tests/test_mobile.py",
    "desktop-bridge/tests/test_mobile_options.py",
    "desktop-bridge/tests/test_mobile_xhs_route.py",
    "desktop-bridge/tests/test_onboarding.py",
    "desktop-bridge/tests/test_onboarding_mobile.py",
    "desktop-bridge/tests/test_reader_integration.py",
    "desktop-bridge/tests/test_server.py",
    "desktop-bridge/tests/test_setup_window.py",
    "desktop-bridge/tests/test_short_mode.py",
    "desktop-bridge/tests/test_short_notes.py",
    "desktop-bridge/tests/test_short_session.py",
    "desktop-bridge/tests/test_source_keys.py",
    "desktop-bridge/tests/test_supervisor.py",
    "desktop-bridge/tests/test_xhs.py",
    "desktop-bridge/verify_local.py",
    "examples/vault/Inbox/data-visualization-notes.md",
    "examples/vault/Inbox/drawing-a-trail-map.md",
    "examples/vault/Inbox/learning-roadmap.md",
    "examples/vault/Inbox/one-signal-per-chart.md",
    "examples/vault/Inbox/public-library-walkthrough.md",
    "examples/vault/Inbox/reading-resource-list.md",
    "examples/vault/Summaries/trail-map-notes.md",
    "reader/app.js",
    "reader/index.html",
    "reader/references.py",
    "reader/server.py",
    "reader/styles.css",
    "reader/test_reader.py",
    "reader/topics.py",
    "scripts/build-release.py",
    "scripts/build-windows.py",
    "scripts/install-daily-task.ps1",
    "scripts/open-reader.ps1",
    "scripts/setup-desktop.py",
    "test_capture.py",
    "test_release.py",
    "test_setup_desktop.py",
)

# Repin only after reviewing every added/removed path, including hidden files.
INVENTORY_SHA256 = "571bb219077d6f055ddc77babfe7ef6ee77c89698ab60bb6d6b859053d8da483"

# Hash the reviewed *blank* templates and generic rules, not local exports.
# Changes to these six files require a deliberate review before repinning.
REVIEWED = {
    "bridge/phone/shortcuts.template.json": "c84c23e32613e8c8d6bffdc8ff94f95bdc668350887576f0d017da99f9e4c553",
    "desktop-bridge/phone/shortcuts.template.json": "7c5750c277dbaea4b923869b12c6e61b4e27eddba35958fa8e984dec6c7a400b",
    "desktop-bridge/phone/ios/build.py": "5e82b7a5ae41d0e6729d85ed7e593a225d35370b9ac6a130eaa4b3c408983c6c",
    "desktop-bridge/phone/ios/build_link.py": "e7c3f838575fe683ccdad6512e1e05b4bbe30686655383b4c6de81c2cad8c271",
    "desktop-bridge/phone/ios/build_xhs.py": "d618fc12c88bf1a6ddc39560eb2103915f057f3a839922201e3a6df6cd741f69",
    "desktop-bridge/ARCHIVE_RULES.md": "c98fda918bcb0d3faaa7250b5f6e8fffd6b0b6e215726763b7922958c4a2b93d",
}
PRIVATE = re.compile(
    r"(?i)(?:[a-z]:[\\/](?:users|appdata)|\b[a-z]:[\\/][\w. -]+[\\/]|/(?:users|home)/[\w.-]+/|\.codex[/\\]|"
    r"""https?://[^\s/?#@"'<>]+:[^\s/?#@"'<>]+@|"""
    r"-----BEGIN [A-Z ]*PRIVATE KEY-----|\bbearer\s+[a-z\d._~+/-]{16,}|"
    r"(?:gh[pousr]_|github_pat_|sk-(?:proj-)?|xox[baprs]-)[a-z\d_-]{16,}|"
    r"\b(?:auth|access_token|xsec_token|share_code|share_id|shareRedId|token|password|session|"
    r"sessionid|appuid|pair|api_key|refresh_token|client_secret|private_key)"
    r"""["']?\s*[:=]\s*["']?[a-z\d_+%/-]{20,}|"""
    r"\b[\w.+-]+@(?!(?:other\.example\.org|example\.(?:org|com)|xhslink\.cn)\b)[\w.-]+\.[a-z]{2,}\b)"
)
IDENTIFIER = re.compile(r"(?i)(?<![a-f0-9])[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12}(?![a-f0-9])")
LOCAL_ENDPOINT = re.compile(r"(?i)https?://(?:10\.|172\.(?:1[6-9]|2\d|3[01])\.|192\.168\.|169\.254\.)\d")
INVISIBLE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f\u200b-\u200f\u202a-\u202e\u2066-\u2069\ufeff]")
ESCAPES = re.compile(r"\\(?:x([0-9a-fA-F]{2})|u([0-9a-fA-F]{4}))")


def review(name, data):
    if name in REVIEWED:
        if hashlib.sha256(data.replace(b"\r\n", b"\n")).hexdigest() != REVIEWED[name]:
            raise ValueError(f"Template or public rules changed. Review before packaging: {name}")
    text = data.decode("utf-8-sig")
    if INVISIBLE.search(text):
        raise ValueError(f"Unexpected control or invisible character in {name}")
    for _ in range(5):
        if (PRIVATE.search(text) or (IDENTIFIER.search(text) and name not in REVIEWED)
                or LOCAL_ENDPOINT.search(text)):
            raise ValueError(f"Possible local identifier or private value in {name}")
        decoded = unicodedata.normalize("NFKC", html.unescape(unquote(text)))
        decoded = ESCAPES.sub(lambda m: chr(int(m[1] or m[2], 16)), decoded)
        if decoded == text:
            break
        text = decoded
    else:
        raise ValueError(f"Excessive encoding in {name}")


def build(output: Path) -> None:
    if hashlib.sha256("\n".join(sorted(FILES)).encode("utf-8")).hexdigest() != INVENTORY_SHA256:
        raise ValueError("Release inventory changed. Review all paths before packaging.")
    if len(set(FILES)) != len(FILES) or not set(REVIEWED).issubset(FILES):
        raise ValueError("Duplicate entries or missing reviewed files")
    inputs = []
    for name in FILES:
        source = ROOT / name
        if (not source.is_relative_to(ROOT) or source.resolve() != source or
                not source.is_file() or source.stat().st_nlink != 1 or
                any(getattr(p.lstat(), "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT
                    for p in [source, *source.parents] if p.is_relative_to(ROOT))):
            raise ValueError(f"Missing file or unexpected link: {name}")
        data = source.read_bytes()
        review(name, data)
        inputs.append((name, data))
    with ZipFile(output, "x", compression=ZIP_DEFLATED) as release:
        for name, data in sorted(inputs):
            info = ZipInfo(f"archive-to-reader/{name}", (2026, 1, 1, 0, 0, 0))
            info.create_system = 3
            info.external_attr = 0o100644 << 16
            release.writestr(info, data, compress_type=ZIP_DEFLATED)
    digest = hashlib.sha256(output.read_bytes()).hexdigest()
    print(f"{len(inputs)} source and fixture files")
    print(f"SHA-256 {digest}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path, help="Path to a new release ZIP")
    build(parser.parse_args().output)
