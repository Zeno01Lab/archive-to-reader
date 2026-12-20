"""Exercise the real release builder in a disposable source tree."""
import os
from pathlib import Path
import runpy
import subprocess
import sys
import tempfile
import unittest
import uuid
import zipfile

ROOT = Path(__file__).resolve().parent
BUILDER = "scripts/build-release.py"
FILES = runpy.run_path(str(ROOT / BUILDER))["FILES"]


class ReleaseTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.temp = Path(temp.name)
        self.tree = self.temp / "source"
        for name in FILES:
            target = self.tree / name
            target.parent.mkdir(exist_ok=True, parents=True)
            target.write_bytes((ROOT / name).read_bytes())
        self.output = self.temp / "build.zip"

    def build(self):
        return subprocess.run([sys.executable, "-B", BUILDER, str(self.output)], cwd=self.tree,
                              capture_output=True, timeout=20)

    def test_archive_only_contains_listed_inputs(self):
        self.assertEqual(len(FILES), len(set(FILES)))
        for name in ("desktop-bridge/.private/config.json", "desktop-bridge/知识库/README.md",
                     "bridge/.private/inbox.sqlite3", "workspace/vault/Inbox/receipt.md",
                     "desktop-bridge/phone/ios/export.shortcut", "client.zip", ".git/config"):
            target = self.tree / name
            target.parent.mkdir(exist_ok=True, parents=True)
            target.write_bytes(b"local-only")
        result = self.build()
        self.assertEqual(result.returncode, 0, result.stderr.decode(errors="replace"))
        with zipfile.ZipFile(self.output) as z:
            self.assertIsNone(z.testzip())
            self.assertEqual(z.namelist(), ["archive-to-reader/" + name for name in sorted(FILES)])
            self.assertFalse(z.comment)
            for info in z.infolist():
                self.assertFalse(info.extra or info.comment)
                self.assertEqual(z.read(info), (self.tree / info.filename.split("/", 1)[1]).read_bytes())
        self.assertNotEqual(self.build().returncode, 0)

    def test_first_run_entry_and_sources_survive_a_clean_rebuild(self):
        before = self.temp / "before.zip"
        result = self.build()
        self.assertEqual(result.returncode, 0, result.stderr.decode(errors="replace"))
        self.output.rename(before)
        for name in (".setup-staging/private/config.json", ".setup-staging/private/bridge-token.txt",
                     ".private/preferences.md", ".private/inbox.sqlite3", "知识库/README.md"):
            item = self.tree / "desktop-bridge" / name
            item.parent.mkdir(parents=True, exist_ok=True)
            item.write_text(str(uuid.uuid4()), encoding="utf-8")
        self.assertEqual(self.build().returncode, 0)
        self.assertEqual(before.read_bytes(), self.output.read_bytes())
        with zipfile.ZipFile(self.output) as bundle:
            for path in ("Setup.cmd", "scripts/setup-desktop.py", "desktop-bridge/requirements.txt",
                         "Start.cmd", "desktop-bridge/setup_window.py", "desktop-bridge/onboarding.py",
                         "desktop-bridge/tests/test_setup_window.py", "scripts/build-windows.py"):
                self.assertIn("archive-to-reader/" + path, bundle.namelist())

    def test_customized_private_templates_are_rejected_before_writing(self):
        for name in ("bridge/phone/shortcuts.template.json", "desktop-bridge/phone/shortcuts.template.json",
                     "desktop-bridge/phone/ios/build.py", "desktop-bridge/phone/ios/build_xhs.py",
                     "desktop-bridge/phone/ios/build_link.py", "desktop-bridge/ARCHIVE_RULES.md"):
            with self.subTest(name=name):
                target = self.tree / name
                original = target.read_bytes()
                try:
                    target.write_bytes(original + b"\ncustom setup\n")
                    self.assertNotEqual(self.build().returncode, 0)
                    self.assertFalse(self.output.exists())
                finally:
                    target.write_bytes(original)

    def test_private_markers_do_not_leak_to_logs_or_zip(self):
        marker = uuid.uuid4().hex
        target = self.tree / "README.md"
        original = target.read_bytes()
        for value in ("Bearer " + marker, "auth%253D" + marker, str(uuid.UUID(marker)),
                      "/home/" + marker + "/file", marker + "@personal.invalid",
                      r"Bearer\x20" + marker, r"token\u003d" + marker, "token&#61;" + marker,
                      "http://" + "192.168." + "77.4:8765/mobile", "http://127.0.0.1/#pair=" + marker,
                      "example" + chr(0x202E) + marker, "appuid=" + marker,
                      "https://example.org/?shareRedId=" + marker, "sessionid=" + marker,
                      "https://example:" + marker + "@example.org/page"):
            with self.subTest(kind=len(value)):
                target.write_bytes(original + b"\n" + value.encode())
                result = self.build()
                self.assertNotEqual(result.returncode, 0)
                self.assertNotIn(value.encode(), result.stdout + result.stderr)
                self.assertFalse(self.output.exists())

    def test_unlisted_folders_and_unsafe_names_cannot_enter_the_manifest(self):
        module = runpy.run_path(str(self.tree / BUILDER))
        build = module["build"]
        for name in ("../private.txt", "desktop-bridge/.private/config.json", "notes/secret.md",
                     "desktop-bridge/phone/export.shortcut", "backup.env", ".git/config", "logs/secret.log"):
            with self.subTest(name=name):
                path = self.tree / name
                path.parent.mkdir(exist_ok=True, parents=True)
                path.write_text("local", encoding="utf8")
                build.__globals__["FILES"] = (*FILES, name)
                with self.assertRaises(ValueError):
                    build(self.output)
                self.assertFalse(self.output.exists())

    def test_redirected_or_hard_linked_source_is_not_packaged(self):
        source = self.tree / "README.md"
        try:
            os.link(source, self.temp / "other.md")
        except PermissionError:
            self.skipTest("This filesystem does not allow creating a test hard link.")
        self.assertNotEqual(self.build().returncode, 0)
        self.assertFalse(self.output.exists())
