"""First-run bootstrap tests. No real installs, accounts or network access."""
from pathlib import Path
from unittest import mock
import importlib.util
import subprocess
import sys
import tempfile
import unittest

SOURCE = Path(__file__).resolve().parent
spec = importlib.util.spec_from_file_location("setup_desktop", SOURCE / "scripts/setup-desktop.py")
setup = importlib.util.module_from_spec(spec)
spec.loader.exec_module(setup)


class BootstrapTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name) / "Fresh copy 中文"
        self.bridge = self.root / "desktop-bridge"
        self.bridge.mkdir(parents=True)
        for name in ("desktop.pyw", "onboarding.py", "requirements.txt", "ARCHIVE_RULES.md"):
            (self.bridge / name).touch()
        self.env = self.root / ".venv"
        self.run = self.patch("run")
        self.launch = self.patch("launch")
        self.make = self.patch("make_env")
        self.make.side_effect = self.fake_env

    def patch(self, name):
        patch = mock.patch.object(setup, name)
        self.addCleanup(patch.stop)
        return patch.start()

    def fake_env(self, folder):
        (folder / "Scripts").mkdir(parents=True)
        (folder / "pyvenv.cfg").touch()
        for name in ("python.exe", "pythonw.exe"):
            (folder / "Scripts" / name).touch()

    def test_first_run_uses_only_the_local_environment_for_installs(self):
        setup.prepare(self.root)
        self.make.assert_called_once_with(self.env)
        commands = [call.args[0] for call in self.run.call_args_list]
        installs = [cmd for cmd in commands if "install" in cmd]
        self.assertEqual(len(installs), 1)
        self.assertIn("--require-hashes", installs[0])
        self.assertIn("--only-binary=:all:", installs[0])
        self.assertTrue(all(Path(cmd[0]) == self.env / "Scripts/python.exe" for cmd in commands))
        self.assertIn("--check-loopback", commands[-1])
        self.launch.assert_called_once_with(self.root)
        self.assertFalse((self.bridge / ".private").exists())
        self.assertFalse((self.bridge / "知识库").exists())

    def test_repeated_check_runs_offline_and_does_not_open_the_window(self):
        setup.prepare(self.root, check_only=True)
        self.run.reset_mock()
        setup.prepare(self.root, check_only=True)
        self.make.assert_called_once()
        self.launch.assert_not_called()
        self.assertFalse(any("install" in call.args[0] for call in self.run.call_args_list))
        self.assertIn("--check-loopback", self.run.call_args_list[-1].args[0])

    def test_existing_data_and_unrelated_environments_are_untouched(self):
        for item in (self.bridge / ".private", self.bridge / "知识库",
                     self.bridge / ".setup-leftover", self.env):
            with self.subTest(name=item.name):
                item.mkdir()
                try:
                    with self.assertRaises(setup.SetupError):
                        setup.prepare(self.root)
                finally:
                    item.rmdir()
        self.make.assert_not_called()
        self.run.assert_not_called()
        self.launch.assert_not_called()

    def test_missing_requirements_stop_before_creating_environment(self):
        (self.bridge / "requirements.txt").unlink()
        with self.assertRaises(setup.SetupError):
            setup.prepare(self.root)
        self.make.assert_not_called()
        self.launch.assert_not_called()

    def test_can_retry_after_dependency_download_fails(self):
        self.run.side_effect = subprocess.CalledProcessError(1, "pip")
        with self.assertRaises((setup.SetupError, subprocess.CalledProcessError)):
            setup.prepare(self.root)
        self.launch.assert_not_called()
        self.run.side_effect = None
        setup.prepare(self.root, check_only=True)
        self.make.assert_called_once()
        self.assertIn("--check-loopback", self.run.call_args_list[-1].args[0])

    def test_self_check_is_required_before_launch(self):
        def fail_probe(command):
            if "--check-loopback" in command:
                raise subprocess.CalledProcessError(1, "check")
        self.run.side_effect = fail_probe
        with self.assertRaises((setup.SetupError, subprocess.CalledProcessError)):
            setup.prepare(self.root)
        self.launch.assert_not_called()

    def test_data_that_appears_during_setup_is_preserved(self):
        def concurrent_setup(command):
            if "--check-loopback" in command:
                (self.bridge / ".private").mkdir()
        self.run.side_effect = concurrent_setup
        with self.assertRaises(setup.SetupError):
            setup.prepare(self.root)
        self.launch.assert_not_called()

    def test_bootstrap_refuses_an_unsupported_platform(self):
        with mock.patch.object(setup, "prepare") as prepare:
            with mock.patch.object(sys, "platform", "other"):
                self.assertNotEqual(setup.main(["--check-only"]), 0)
            prepare.assert_not_called()


if __name__ == "__main__":
    unittest.main()
