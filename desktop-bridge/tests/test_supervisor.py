"""Offline supervisor tests: no real network, subprocess, credentials or Codex."""
import importlib.util
import io
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
try:
    spec = importlib.util.spec_from_file_location("bridge_supervisor", ROOT / "supervisor.py")
    supervisor = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(supervisor)
finally:
    sys.path.pop(0)


class SupervisorTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.folder = Path(self.tmp.name).resolve(strict=True)
        self.config_path = self.folder / "config.json"
        self.config = {"host": "127.0.0.1", "port": 8765}
        self.config_path.write_text(json.dumps(self.config), encoding="utf-8")
        self.monitor = supervisor.Supervisor(self.config_path, self.config)
        self.health = self.patch("health", return_value="unhealthy")
        self.bind = self.patch("can_bind", return_value=True)
        self.popen = self.patch("subprocess.Popen")
        self.child = self.popen.return_value
        self.child.pid = 12345
        self.child.poll.return_value = None
        self.clock = self.patch("time.monotonic", return_value=0)
        self.patch("time.sleep", side_effect=AssertionError("test must not sleep"))

    def patch(self, name, **kwargs):
        owner, attribute = supervisor, name
        if "." in name:
            module_name, attribute = name.split(".")
            owner = getattr(supervisor, module_name)
        patcher = mock.patch.object(owner, attribute, **kwargs)
        result = patcher.start()
        self.addCleanup(patcher.stop)
        return result

    def start(self):
        self.assertEqual(self.monitor.step(), 5)
        self.assertIs(self.monitor.child, self.child)

    def test_defaults_and_invalid_bind_addresses(self):
        default = supervisor.Supervisor(self.config_path, {})
        self.assertEqual((default.host, default.port), ("127.0.0.1", 8765))
        for host in ("0.0.0.0", "example.com", "192.0.2.1", "::1", "255.255.255.255"):
            with self.subTest(host=host), self.assertRaises(ValueError):
                supervisor.Supervisor(self.config_path, {"host": host})
        for port in (0, True, 65536, "8765", 8765.5):
            with self.subTest(port=port), self.assertRaises(ValueError):
                supervisor.Supervisor(self.config_path, {"port": port})

    def test_missing_interface_waits_without_starting(self):
        self.bind.return_value = False
        self.assertEqual(self.monitor.step(), 15)
        self.bind.assert_called_once_with("127.0.0.1", 0)
        self.health.assert_not_called()
        self.popen.assert_not_called()

    def test_lost_interface_prevents_health_requests(self):
        self.start()
        self.health.reset_mock()
        self.bind.return_value = False
        self.monitor.step()
        self.health.assert_not_called()

    def test_existing_healthy_server_is_observed_without_pid_adoption(self):
        self.health.return_value = "healthy"
        (self.folder / "server.pid").write_text("9876", encoding="ascii")
        self.assertEqual(self.monitor.step(), 5)
        self.monitor.stop_child()
        self.popen.assert_not_called()
        self.bind.assert_called_once_with("127.0.0.1", 0)
        self.assertEqual((self.folder / "server.pid").read_text(), "9876")
        self.child.terminate.assert_not_called()

    def test_unhealthy_unowned_listener_is_never_killed_or_overwritten(self):
        self.health.return_value = "stopped"
        self.bind.side_effect = [True, False]
        (self.folder / "server.pid").write_text("9876", encoding="ascii")
        self.assertEqual(self.monitor.step(), 15)
        self.popen.assert_not_called()
        self.child.terminate.assert_not_called()
        self.assertEqual((self.folder / "server.pid").read_text(), "9876")

    def test_launch_uses_python_exe_absolute_paths_no_shell_and_appends_logs(self):
        (self.folder / "server.out.log").write_bytes(b"old stdout\n")
        (self.folder / "server.err.log").write_bytes(b"old stderr\n")
        with mock.patch.object(supervisor.sys, "platform", "win32"), \
                mock.patch.object(supervisor.sys, "executable", str(ROOT / "pythonw.exe")):
            self.start()
        args, kwargs = self.popen.call_args
        self.assertEqual(args[0], [str(ROOT / "python.exe"), str(ROOT / "server.py"),
                                   "--config", str(self.config_path.resolve())])
        self.assertIs(kwargs["shell"], False)
        self.assertEqual(kwargs["stdin"], subprocess.DEVNULL)
        self.assertEqual(kwargs["stdout"].mode, "ab")
        self.assertEqual(kwargs["stderr"].mode, "ab")
        self.assertEqual((self.folder / "server.out.log").read_bytes(), b"old stdout\n")
        self.assertEqual((self.folder / "server.err.log").read_bytes(), b"old stderr\n")
        self.assertEqual((self.folder / "server.pid").read_text(), "12345")

    def test_startup_grace_then_three_consecutive_failures_restart_owned_child(self):
        self.start()
        self.clock.return_value = 19
        self.assertEqual(self.monitor.step(), 5)
        self.assertEqual(self.monitor.failures, 0)
        for now in (20, 25):
            self.clock.return_value = now
            self.assertEqual(self.monitor.step(), 5)
            self.child.terminate.assert_not_called()
        self.clock.return_value = 30
        self.assertEqual(self.monitor.step(), 15)
        self.child.terminate.assert_called_once()
        self.child.wait.assert_called_once_with(timeout=5)
        self.assertIsNone(self.monitor.child)
        self.assertFalse((self.folder / "server.pid").exists())

    def test_healthy_check_resets_failure_streak(self):
        self.start()
        self.clock.return_value = 20
        self.monitor.step()
        self.health.return_value = "healthy"
        self.monitor.step()
        self.assertEqual(self.monitor.failures, 0)
        self.health.return_value = "unhealthy"
        self.monitor.step()
        self.monitor.step()
        self.child.terminate.assert_not_called()

    def test_worker_stopped_restarts_only_owned_process(self):
        self.start()
        self.health.return_value = "stopped"
        self.assertEqual(self.monitor.step(), 15)
        self.child.terminate.assert_called_once()

    def test_exited_child_is_reaped_and_retried_without_termination(self):
        self.start()
        self.child.poll.return_value = 1
        self.assertEqual(self.monitor.step(), 15)
        self.child.terminate.assert_not_called()
        self.assertIsNone(self.monitor.child)
        self.start()
        self.assertEqual(self.popen.call_count, 2)

    def test_launch_error_is_retried_without_logging_exception_material(self):
        self.popen.side_effect = OSError("private config token body")
        with self.assertLogs(supervisor.LOG, level="ERROR") as captured:
            self.assertEqual(self.monitor.step(), 15)
        self.assertNotIn("private config token body", " ".join(captured.output))
        self.assertIsNone(self.monitor.child)

    def test_stubborn_owned_child_is_killed_using_only_its_handle(self):
        self.start()
        self.child.wait.side_effect = [subprocess.TimeoutExpired("mock", 5), 0]
        (self.folder / "server.pid").write_text("9876", encoding="ascii")
        self.monitor.stop_child()
        self.child.kill.assert_called_once()
        self.assertEqual((self.folder / "server.pid").read_text(), "9876")

    def test_run_cleanup_stops_owned_child_when_interrupted(self):
        self.start()
        with mock.patch.object(supervisor.time, "sleep", side_effect=KeyboardInterrupt):
            with self.assertRaises(KeyboardInterrupt):
                self.monitor.run()
        self.child.terminate.assert_called_once()
        self.assertFalse((self.folder / "supervisor.active").exists())

    def test_stale_request_ignored_and_matching_request_stops_only_owned_child(self):
        active = self.folder / "supervisor.active"
        request = self.folder / "supervisor.stop"
        request.write_bytes(b"x" * 32)

        def request_stop(_delay):
            session = active.read_bytes()
            self.assertRegex(session, rb"^[0-9a-f]{32}$")
            request.write_bytes(session)

        with mock.patch.object(supervisor.time, "sleep", side_effect=request_stop) as sleep:
            self.monitor.run()
        sleep.assert_called_once_with(5)
        self.child.terminate.assert_called_once()
        self.assertFalse(active.exists())
        self.assertFalse(request.exists())

    def test_main_uses_supervisor_lock_and_does_not_read_token(self):
        with mock.patch.object(supervisor.server, "instance_lock") as lock, \
                mock.patch.object(supervisor.Supervisor, "run") as run:
            self.assertEqual(supervisor.main(["--config", str(self.config_path)]), 0)
        lock.assert_called_once_with(self.folder / "supervisor.lock")
        run.assert_called_once()

    def test_contended_supervisor_lock_does_not_start_monitor(self):
        with mock.patch.object(supervisor.server, "instance_lock") as lock, \
                mock.patch.object(supervisor.Supervisor, "run") as run:
            lock.return_value.__enter__.side_effect = PermissionError(13, "test lock held")
            self.assertEqual(supervisor.main(["--config", str(self.config_path)]), 0)
        run.assert_not_called()
        self.popen.assert_not_called()


class HelperTests(unittest.TestCase):
    def test_health_only_gets_health_without_proxy_credentials_or_body(self):
        payload = {"service": "phone-to-codex-bridge", "dry_run": False, "worker_stopped": False}
        response = mock.MagicMock()
        response.__enter__.return_value = response
        response.status = 200
        response.read.return_value = json.dumps(payload).encode()
        with mock.patch.object(supervisor.urllib.request, "build_opener") as build:
            build.return_value.open.return_value = response
            self.assertEqual(supervisor.health("127.0.0.1", 8765), "healthy")
            build.return_value.open.assert_called_once_with("http://127.0.0.1:8765/health", timeout=2)
            self.assertEqual(build.call_args.args[0].proxies, {})
            self.assertIsInstance(build.call_args.args[1], supervisor.NoRedirects)
            self.assertIsNone(build.call_args.args[1].redirect_request(None))
            payload["worker_stopped"] = True
            response.read.return_value = json.dumps(payload).encode()
            self.assertEqual(supervisor.health("127.0.0.1", 8765), "stopped")
            for data in (b"garbage", b"[]", b"x" * 4097,
                         b'{"service":"other"}',
                         b'{"service":"phone-to-codex-bridge","dry_run":true,"worker_stopped":false}'):
                response.read.return_value = data
                self.assertEqual(supervisor.health("127.0.0.1", 8765), "unhealthy")
            build.return_value.open.side_effect = TimeoutError("mock")
            self.assertEqual(supervisor.health("127.0.0.1", 8765), "unhealthy")

    def test_network_probe_only_binds_local_socket_without_connecting(self):
        with mock.patch.object(supervisor.socket, "socket") as socket_factory:
            probe = socket_factory.return_value.__enter__.return_value
            self.assertTrue(supervisor.can_bind("127.0.0.1", 0))
            probe.bind.assert_called_once_with(("127.0.0.1", 0))
            probe.connect.assert_not_called()
            probe.listen.assert_not_called()
            probe.bind.side_effect = OSError("mock unavailable")
            self.assertFalse(supervisor.can_bind("127.0.0.1", 0))

    def test_poll_and_retry_lower_bound_rejects_nonfinite_values(self):
        for value in ("0", "-1", "0.5", "nan", "inf", "text"):
            with self.assertRaises(supervisor.argparse.ArgumentTypeError):
                supervisor.seconds(value)
        self.assertEqual(supervisor.seconds("1"), 1)
        with mock.patch.object(sys, "stderr", io.StringIO()):
            with self.assertRaises(SystemExit):
                supervisor.main(["--config", "unused", "--retry-seconds", "0"])


if __name__ == "__main__":
    unittest.main()
