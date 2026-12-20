"""Keep the local receiver available; never submit or retry inbox messages."""
from __future__ import annotations

import argparse
import contextlib
import errno
import ipaddress
import json
import logging
import math
from pathlib import Path
import secrets
import socket
import subprocess
import sys
import time
import urllib.request

import server

ROOT = Path(__file__).resolve().parent
LOG = logging.getLogger("phone_bridge_supervisor")
STARTUP_GRACE_SECONDS = 20
HEALTH_TIMEOUT_SECONDS = 2
LAN_NETWORKS = tuple(map(ipaddress.IPv4Network, ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16")))


class NoRedirects(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


def can_bind(host, port):
    """Probe a local interface/port without listening or contacting another host."""
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
            if hasattr(socket, "SO_EXCLUSIVEADDRUSE"):
                probe.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
            probe.bind((host, port))
        return True
    except OSError:
        return False


def health(host, port):
    """Return healthy/stopped/unhealthy using only the credential-free health GET."""
    try:
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), NoRedirects())
        with opener.open(f"http://{host}:{port}/health",
                         timeout=HEALTH_TIMEOUT_SECONDS) as response:
            raw = response.read(4097)
            if response.status != 200 or len(raw) > 4096:
                return "unhealthy"
            data = json.loads(raw)
        if not isinstance(data, dict) or data.get("service") != "phone-to-codex-bridge":
            return "unhealthy"
        if data.get("worker_stopped") is True:
            return "stopped"
        if data.get("worker_stopped") is False and data.get("dry_run") is False:
            return "healthy"
    except (OSError, ValueError):
        pass
    return "unhealthy"


class Supervisor:
    def __init__(self, config_path, config, poll_seconds=5, retry_seconds=15):
        self.config_path = Path(config_path).resolve()
        self.folder = self.config_path.parent
        address = ipaddress.IPv4Address(str(config.get("host", "127.0.0.1")))
        if not (address.is_loopback or any(address in net for net in LAN_NETWORKS)):
            raise ValueError("expected a loopback or private LAN IPv4 address")
        self.host = str(address)
        self.port = config.get("port", 8765)
        if type(self.port) is not int or not 1 <= self.port <= 65535:
            raise ValueError("invalid receiver port")
        self.poll_seconds, self.retry_seconds = poll_seconds, retry_seconds
        self.child = None
        self.started_at = 0
        self.failures = 0
        self.pid_file = self.folder / "server.pid"

    def start_child(self):
        # Keep the receiver on python.exe for the optional single-phone rule.
        executable = Path(sys.executable)
        if sys.platform == "win32":
            executable = executable.with_name("python.exe")
        with (self.folder / "server.out.log").open("ab", buffering=0) as out, \
                (self.folder / "server.err.log").open("ab", buffering=0) as err:
            self.child = subprocess.Popen(
                [str(executable), str(ROOT / "server.py"), "--config", str(self.config_path)],
                cwd=str(ROOT), stdin=subprocess.DEVNULL, stdout=out, stderr=err,
                shell=False, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        self.started_at, self.failures = time.monotonic(), 0
        temporary = self.pid_file.with_suffix(".pid.tmp")
        temporary.write_text(str(self.child.pid), encoding="ascii")
        temporary.replace(self.pid_file)
        LOG.info("Started owned receiver (PID %s).", self.child.pid)

    def clear_child(self):
        try:
            if self.pid_file.read_text(encoding="ascii").strip() == str(self.child.pid):
                self.pid_file.unlink(missing_ok=True)
        except OSError:
            LOG.warning("Could not clear owned receiver PID record.")
        self.child = None
        self.failures = 0

    def stop_child(self):
        """Only the Popen handle created here can ever be terminated."""
        if self.child is None:
            return
        if self.child.poll() is None:
            try:
                self.child.terminate()
            except OSError:
                if self.child.poll() is None:
                    raise
            try:
                self.child.wait(timeout=5)
            except subprocess.TimeoutExpired:
                self.child.kill()
                self.child.wait(timeout=5)
        self.clear_child()

    def step(self):
        # A LAN address can belong to another device after a network change.
        local = can_bind(self.host, 0)
        if self.child is None:
            if not local:
                LOG.info("Waiting for the configured local interface.")
                return self.retry_seconds
            status = health(self.host, self.port)
            if status == "healthy":
                return self.poll_seconds  # Observe an existing server; do not adopt its PID.
            if not can_bind(self.host, self.port):
                LOG.warning("Unowned listener is not healthy; leaving it untouched.")
                return self.retry_seconds
            try:
                self.start_child()
            except OSError:
                LOG.error("Receiver launch failed; retrying later.")
                self.stop_child()
                return self.retry_seconds
            return self.poll_seconds
        exit_code = self.child.poll()
        if exit_code is not None:
            LOG.warning("Owned receiver exited (code %s); retrying later.", exit_code)
            self.clear_child()
            return self.retry_seconds
        status = health(self.host, self.port) if local else "unhealthy"
        if status == "healthy":
            self.failures = 0
        elif status == "stopped":
            LOG.warning("Owned receiver worker stopped; restarting.")
            self.stop_child()
            return self.retry_seconds
        elif time.monotonic() - self.started_at >= STARTUP_GRACE_SECONDS:
            self.failures += 1
            if self.failures >= 3:
                LOG.warning("Owned receiver failed three health checks; restarting.")
                self.stop_child()
                return self.retry_seconds
        return self.poll_seconds

    def run(self):
        # Only the lock owner publishes a session. A stale stop request from a
        # previous launch can never stop this session, even after PID reuse.
        active = self.folder / "supervisor.active"
        request = self.folder / "supervisor.stop"
        session = secrets.token_hex(16).encode("ascii")
        temporary = active.with_suffix(".tmp")
        temporary.write_bytes(session)
        temporary.replace(active)
        try:
            while True:
                if request.is_file() and request.read_bytes() == session:
                    LOG.info("Local stop requested.")
                    break
                time.sleep(self.step())
        finally:
            self.stop_child()
            active.unlink(missing_ok=True)
            request.unlink(missing_ok=True)


def seconds(value):
    try:
        number = float(value)
    except ValueError as error:
        raise argparse.ArgumentTypeError("seconds must be a number") from error
    if not math.isfinite(number) or number < 1:
        raise argparse.ArgumentTypeError("seconds must be finite and at least 1")
    return number


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", required=True)
    parser.add_argument("--poll-seconds", type=seconds, default=5)
    parser.add_argument("--retry-seconds", type=seconds, default=15)
    args = parser.parse_args(argv)
    config_path = Path(args.config).resolve()
    handler = logging.FileHandler(config_path.parent / "supervisor.log", encoding="utf-8")
    handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(message)s"))
    LOG.setLevel(logging.INFO)
    LOG.propagate = False
    LOG.addHandler(handler)
    try:
        with contextlib.ExitStack() as stack:
            try:
                stack.enter_context(server.instance_lock(config_path.parent / "supervisor.lock"))
            except OSError as error:
                if error.errno in (errno.EACCES, errno.EAGAIN):
                    LOG.info("Supervisor lock unavailable; leaving its owner untouched.")
                    return 0
                raise
            config = server.load_config(config_path)
            Supervisor(config_path, config, args.poll_seconds, args.retry_seconds).run()
    except KeyboardInterrupt:
        LOG.info("Supervisor stopped.")
    except Exception as error:
        # Exception messages may contain private paths, configuration or material.
        LOG.error("Supervisor stopped after %s.", type(error).__name__)
        return 1
    finally:
        LOG.removeHandler(handler)
        handler.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
