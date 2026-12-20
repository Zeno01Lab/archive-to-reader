"""Pair in a disposable receiver first. No account or existing installation is needed."""
from contextlib import ExitStack, closing
from dataclasses import dataclass
import ipaddress
import json
from pathlib import Path
import secrets
import socket
import sqlite3
import tempfile
import threading

from configure_local import settings_for, validate_address
from mobile_access import MobileAccess
from server import App, Server, Store, canonical_id, instance_lock, load_config, running
from supervisor import can_bind


def private_candidates(addresses):
    values = []
    for address in addresses:
        try:
            address = validate_address(address, 8765)
        except ValueError:
            continue
        if not ipaddress.IPv4Address(address).is_loopback and address not in values:
            values.append(address)
    return values


def interfaces():
    try:
        rows = socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET, socket.SOCK_STREAM)
        return private_candidates(row[4][0] for row in rows)
    except OSError:
        return []


def choose_port(host, preferred=8765):
    host = validate_address(host, preferred)
    if can_bind(host, preferred):
        return preferred
    with socket.socket() as sock:
        sock.bind((host, 0))
        return sock.getsockname()[1]


def check_network(address, value, trusted):
    try:
        port = int(value)
        host = validate_address(address.strip(), port)
    except (AttributeError, TypeError, ValueError):
        raise ValueError("请选择本机的私网 IPv4 地址和 1 到 65535 之间的端口。") from None
    if not host.startswith("127.") and trusted is not True:
        raise ValueError("请确认两端在同一个可信的专用网络上。")
    if not can_bind(host, 0):
        raise ValueError("这台电脑没有该地址。请刷新并选择正在使用的网卡。")
    if not can_bind(host, port):
        raise ValueError("端口不可用，请点「自动选端口」后重试。")
    return host, port


def launch_state(root):
    private = root / ".private"
    path = private / "config.json"
    vault = root / "知识库"
    try:
        if any(p.is_symlink() or getattr(p, "is_junction", lambda: False)() for p in (private, path, vault)):
            return "incomplete"
        if not private.exists() and not vault.exists():
            return "new"
        cfg = load_config(path)
        validate_address(cfg["host"], cfg["port"])
        if not Path(cfg["token_file"]).is_file() or not cfg["db_path"]:
            return "incomplete"
        if cfg.get("delivery", "archive") == "archive" and not cfg.get("codex_executable"):
            return "incomplete"
        if "panel_receiver" not in cfg:
            return "legacy"
        if (cfg["panel_receiver"] is not True or cfg.get("delivery", "archive") not in ("archive", "hold")
                or not (vault / "README.md").is_file() or path.stat().st_nlink != 1
                or (vault / "README.md").resolve() != (vault / "README.md").absolute()):
            return "incomplete"
        for key, name in (("db_path", "inbox.sqlite3"), ("token_file", "bridge-token.txt")):
            target = private / name
            if (Path(cfg[key]) != target or target.resolve() != target.absolute()
                    or not target.is_file() or target.stat().st_nlink != 1):
                return "incomplete"
        if not 32 <= Path(cfg["token_file"]).stat().st_size <= 512:
            return "incomplete"
        if cfg.get("thread_id") is not None:
            canonical_id(cfg["thread_id"])
        if cfg.get("delivery") == "hold" and (cfg.get("thread_id") or cfg["xhs_chrome"]):
            return "incomplete"
        if cfg.get("delivery") != "hold" and cfg.get("initial_mode") not in ("short", "original"):
            return "incomplete"
        if cfg.get("initial_mode") == "original" and not cfg["thread_id"]:
            return "incomplete"
        if not all(type(cfg.get(k)) is int for k in ("batch_seconds","queue_timeout_seconds")):
            return "incomplete"
        return "panel"
    except (OSError, ValueError, KeyError, TypeError, RuntimeError, AttributeError):
        return "incomplete"


def change_network(config, address, port):
    if launch_state(config.parent.parent) != "panel":
        raise ValueError("请保留原配置，仅向导创建的安装支持更改网络。")
    private = config.parent
    with instance_lock(private / "inbox.lock"):
        host, port = check_network(address, port, True)
        cfg = json.loads(config.read_text(encoding="utf-8"))
        if (cfg["host"], cfg["port"]) == (host, port):
            return
        cfg.update(host=host, port=port)
        with tempfile.TemporaryDirectory(dir=private) as tmp:
            new = Path(tmp) / "config.json"
            new.write_text(json.dumps(cfg, ensure_ascii=False, indent=2), encoding="utf-8")
            slot = MobileAccess(private / "inbox.sqlite3")
            with slot.db() as conn:
                if (cfg.get("delivery") == "hold"
                        and conn.execute("SELECT 1 FROM sqlite_master WHERE name='jobs'").fetchone()
                        and conn.execute("SELECT 1 FROM jobs WHERE state IN ('received','sending')").fetchone()):
                    raise ValueError("仅暂存收件箱存在意外的待投递记录，请先检查原目录。")
                conn.execute("UPDATE mobile_slot SET active=NULL,pending=NULL,issued=NULL")
                new.replace(config)


@dataclass(frozen=True)
class Destination:
    mode: str = "hold"
    executable: str = ""
    thread: str = ""
    chrome: bool = False
    preferences: str = ""

    def settings(self, host, port):
        if self.mode not in ("hold", "short", "original"):
            raise ValueError("请选择处理方式。")
        executable = self.executable.strip().strip('"')
        thread = self.thread.strip().removeprefix("codex://threads/")
        if self.mode == "hold":
            if executable or thread or self.chrome or self.preferences:
                raise ValueError("仅暂存无需配置 Codex。")
            return settings_for(host, port, None, hold=True)
        if not Path(executable).is_absolute() or Path(executable).name.lower() != "codex.exe" or executable.startswith(("\\\\", "//")):
            raise ValueError("请选择本机可信的 codex.exe。")
        from file_actions import _local_path
        try:
            executable = str(_local_path(executable))
        except (OSError, RuntimeError, ValueError):
            raise ValueError("找不到本机程序。请直接选择可信的 codex.exe 文件。") from None
        if thread:
            try:
                thread = canonical_id(thread)
            except ValueError:
                raise ValueError("请粘贴完整的对话 UUID 或 codex://threads/ 链接。") from None
        if (self.mode == "original" or self.chrome) and not thread:
            raise ValueError("固定对话和 Chrome 核读都需要对话编号。")
        if len(self.preferences) > 1200 or "\0" in self.preferences or (self.preferences and self.mode != "short"):
            raise ValueError("仅按批短对话支持偏好，最多 1200 字。")
        settings = settings_for(host, port, executable, thread or None, xhs_chrome=self.chrome)
        return dict(settings, initial_mode=self.mode)


def serve(stack, server):
    thread = threading.Thread(target=server.serve_forever, args=(0.08,), daemon=True)
    thread.start()
    stack.callback(thread.join)
    stack.callback(server.shutdown)


class Trial:
    """Listen only for pairing and an empty, authenticated test signal."""
    def __init__(self, host, port):
        self.host, self.port = validate_address(host, port), port
        self.stack = ExitStack()

    def __enter__(self):
        with ExitStack() as stack:
            path = Path(stack.enter_context(tempfile.TemporaryDirectory())) / "trial.sqlite3"
            self.slot = MobileAccess(path)
            self.app = App(Store(path), secrets.token_urlsafe(32), "", delivery="trial")
            serve(stack, stack.enter_context(Server((self.host, self.port), self.app, self.slot)))
            self.stack = stack.pop_all()
        return self

    def issue(self):
        with self.app.trial_lock:
            self.slot.revoke()
            self.app.receipt = None
            self.code = self.slot.issue()
            return f"http://{self.host}:{self.port}/mobile#pair={self.code}"

    @property
    def receipt(self):
        return self.app.receipt

    @property
    def paired(self):
        return self.slot.active() is not None

    def finish(self, root, destination=Destination()):
        if not self.receipt or not self.paired:
            raise ValueError("Send a test signal first.")
        settings = destination.settings(self.host, self.port)
        return install(root, settings, self.slot.active(), destination.preferences)

    def close(self):
        self.app.stop.set()
        self.stack.close()

    def __exit__(self, *args):
        self.close()


def install(root, settings, verifier=None, preferences=""):
    """Stage the private directory on the same volume. Never merge personal state."""
    private, vault = root / ".private", root / "知识库"
    if any(p.exists() or p.is_symlink() for p in (private, vault)):
        raise FileExistsError("Use a fresh folder.")
    with tempfile.TemporaryDirectory(dir=root, prefix=".setup-") as workspace:
        pending = Path(workspace) / "private"
        pending.mkdir(mode=0o700)
        settings = dict(settings, panel_receiver=True, managed_preferences=bool(preferences))
        (pending / "config.json").write_text(json.dumps(settings, ensure_ascii=False, indent=2), encoding="utf-8")
        (pending / "bridge-token.txt").write_text(secrets.token_urlsafe(32), encoding="ascii")
        if preferences:
            (pending / "preferences.md").write_text(preferences, encoding="utf-8")
        slot = MobileAccess(pending / "inbox.sqlite3")
        if verifier is not None:
            with slot.db() as conn:
                conn.execute("UPDATE mobile_slot SET active=? WHERE slot=1", (verifier,))
        template = Path(workspace) / "notes"
        template.mkdir()
        index = template / "README.md"
        index.write_text("# 知识库\n\n", encoding="utf-8")
        original = index.stat()
        template.rename(vault)
        try:
            pending.rename(private)
        except OSError:
            current = vault / "README.md"
            if (current.stat().st_ino == original.st_ino and current.stat().st_mtime_ns == original.st_mtime_ns
                    and list(vault.iterdir()) == [current]):
                vault.rename(template)
            raise
    return private / "config.json"


def read_destination(config):
    cfg = load_config(config)
    if cfg.get("delivery") == "hold":
        return Destination()
    try:
        with closing(sqlite3.connect(Path(cfg["db_path"]).as_uri() + "?mode=ro", uri=True, timeout=2)) as conn:
            row = conn.execute("SELECT mode FROM archive_mode WHERE slot=1").fetchone()
        mode = row[0] if row else cfg.get("initial_mode", "short")
    except (OSError, sqlite3.Error):
        mode = cfg.get("initial_mode", "short")
    if not cfg.get("thread_id"):
        mode = "short"
    preferences = config.parent / "preferences.md"
    text = ""
    if cfg.get("managed_preferences") and preferences.is_file():
        if preferences.resolve() != preferences.absolute() or preferences.stat().st_nlink != 1:
            raise ValueError("请先检查本地偏好文件。")
        text = preferences.read_text(encoding="utf-8")
    return Destination(mode, cfg["codex_executable"], cfg.get("thread_id") or "", cfg["xhs_chrome"], text)


def enable_codex(config, destination):
    """Only upgrade a wizard install whose first choice was local storage."""
    if destination.mode == "hold":
        raise ValueError("请选择归档方式。")
    edit_destination(config, destination, from_hold=True)


def edit_destination(config, destination, *, from_hold=False):
    private = config.parent
    if config.name != "config.json" or private.name != ".private" or launch_state(private.parent) != "panel":
        raise ValueError("仅向导创建的本机配置支持更改。")
    with instance_lock(private / "inbox.lock"):
        old = json.loads(config.read_text(encoding="utf-8"))
        if from_hold and old.get("delivery") != "hold":
            raise ValueError("仅支持向导创建的本机暂存配置。")
        updated = destination.settings(old["host"], old["port"])
        updated.update(panel_receiver=True, managed_preferences=bool(destination.preferences))
        for key in ("batch_seconds", "queue_timeout_seconds"):
            updated[key] = old[key]
        with tempfile.TemporaryDirectory(dir=private) as tmp:
            new = Path(tmp) / "config.json"
            new.write_text(json.dumps(updated, ensure_ascii=False, indent=2), encoding="utf-8")
            prior = Path(tmp) / "previous.json"
            prior.write_bytes(config.read_bytes())
            preference = private / "preferences.md"
            existing = preference.exists()
            if (preference.is_symlink() or
                    (existing and (not old.get("managed_preferences") or not preference.is_file()
                                   or preference.stat().st_nlink != 1 or preference.stat().st_size > 5000))):
                raise ValueError("已有外部偏好文件，请先保留或移开，向导不会覆盖。")
            saved = Path(tmp) / "previous.md"
            staged = Path(tmp) / "new.md"
            if destination.preferences:
                staged.write_text(destination.preferences, encoding="utf-8")
            # Preserve the previous configuration until both the route and files are committed.
            published = moved = written = False
            conn = sqlite3.connect(private / "inbox.sqlite3", timeout=2)
            try:
                with conn:
                    conn.execute("BEGIN IMMEDIATE")
                    if conn.execute("SELECT 1 FROM sqlite_master WHERE name='jobs'").fetchone():
                        if conn.execute("SELECT 1 FROM jobs WHERE state IN ('received','sending','linked') LIMIT 1").fetchone():
                            raise ValueError("还有待处理的材料。请先用原设置完成投递，再更改对话。")
                        conn.execute("DELETE FROM archive_mode")
                        if destination.mode != "hold":
                            conn.execute("INSERT INTO archive_mode VALUES(1,?)", (destination.mode,))
                    if existing:
                        preference.rename(saved)
                        moved = True
                    if destination.preferences:
                        staged.rename(preference)
                        written = True
                    new.replace(config)
                    published = True
            except (OSError, ValueError, sqlite3.Error):
                if published:
                    prior.replace(config)
                if written:
                    preference.rename(staged)
                if moved:
                    saved.rename(preference)
                raise
            finally:
                conn.close()


class Receiver:
    """An owned receiver, bounded by the desktop window's lifetime."""
    def __init__(self, config):
        self.config = Path(config)
        self.stack = ExitStack()

    def __enter__(self):
        with ExitStack() as stack:
            vault = self.config.parent.parent / "知识库"
            self.server = stack.enter_context(running(self.config, vault=vault))
            serve(stack, self.server)
            self.stack = stack.pop_all()
        return self

    def close(self):
        self.stack.close()

    def can_stop(self):
        if self.server.app.delivery == "hold":
            return True
        with self.server.app.store.connect() as conn:
            return conn.execute("SELECT 1 FROM jobs WHERE state='sending' LIMIT 1").fetchone() is None

    def __exit__(self, *args):
        self.close()
