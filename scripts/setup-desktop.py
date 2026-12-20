"""Prepare a fresh Windows source checkout, then hand pairing to its owner."""
from __future__ import annotations

import argparse
import hashlib
from pathlib import Path
import stat
import subprocess
import sys
import venv

ROOT = Path(__file__).resolve().parents[1]
MARK = ".cabinet-setup-v1"
OWNER = b"Clipping Cabinet desktop environment v1\n"


class SetupError(Exception):
    pass


def is_link(path):
    if path.is_symlink():
        return True
    try:
        return bool(getattr(path.lstat(), "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT)
    except FileNotFoundError:
        return False


def fresh(bridge):
    if is_link(bridge) or not bridge.is_dir():
        raise SetupError("Extract the complete source into its own new folder.")
    if any(item.name.casefold() in {".private", "知识库"} or
           item.name.casefold().startswith(".setup-") for item in bridge.iterdir()):
        raise SetupError("Existing or partial setup. Keep it intact. Use Start.cmd for a configured copy.")
    for name in ("desktop.pyw", "onboarding.py", "ARCHIVE_RULES.md", "requirements.txt"):
        if is_link(bridge / name) or not (bridge / name).is_file():
            raise SetupError("Missing or linked file. Use a new full source checkout.")


def run(command):
    subprocess.run(command, check=True, timeout=180)


def make_env(folder):
    venv.EnvBuilder(with_pip=True, symlinks=False).create(folder)


def launch(root):
    pythonw = root / ".venv/Scripts/pythonw.exe"
    subprocess.Popen([str(pythonw), "-E", "-s", "-B", str(root / "desktop-bridge/desktop.pyw")],
                     cwd=root, close_fds=True)


def prepare(root, *, check_only=False):
    bridge = root / "desktop-bridge"
    fresh(bridge)
    env = root / ".venv"
    owner = env / MARK
    ready = env / ".cabinet-ready"
    scripts = env / "Scripts"
    python = scripts / "python.exe"
    files = (env / "pyvenv.cfg", python, scripts / "pythonw.exe", owner)
    if is_link(env):
        raise SetupError("Linked environment. Use a separate fresh folder.")
    if not env.exists():
        env.mkdir()
        print("Creating a private Python environment...", flush=True)
        make_env(env)
        with owner.open("xb") as stream:
            stream.write(OWNER)
    if (not env.is_dir() or is_link(scripts) or is_link(ready)
            or any(is_link(p) or not p.is_file() for p in files) or owner.read_bytes() != OWNER):
        raise SetupError("Unrecognized or incomplete .venv. Use a separate fresh folder.")
    req = bridge / "requirements.txt"
    digest = hashlib.sha256(req.read_bytes()).hexdigest()
    if not ready.is_file() or ready.read_text(encoding="ascii") != digest:
        print("Installing verified QR dependencies inside .venv...", flush=True)
        run([str(python), "-I", "-B", "-m", "pip", "--isolated", "--disable-pip-version-check",
             "--require-virtualenv", "--no-input", "install", "--only-binary=:all:",
             "--require-hashes", "--retries", "2", "--timeout", "15", "-r", str(req)])
    print("Checking QR display and a disposable local receiver...", flush=True)
    run([str(python), "-E", "-s", "-B", str(bridge / "desktop.pyw"), "--check-loopback"])
    fresh(bridge)
    ready.write_text(digest, encoding="ascii")
    print("Local check passed. Phone pairing still requires you.", flush=True)
    if not check_only:
        launch(root)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check-only", action="store_true",
                        help="Prepare dependencies and test locally without launching the wizard.")
    args = parser.parse_args(argv)
    if sys.platform != "win32" or sys.version_info[:2] != (3, 12):
        print("Use Windows with Python 3.12 and Tcl/Tk.", file=sys.stderr)
        return 2
    try:
        import tkinter  # noqa: F401
        prepare(ROOT, check_only=args.check_only)
    except SetupError as error:
        print(error, file=sys.stderr)
        return 2
    except (ImportError, OSError, subprocess.SubprocessError, UnicodeError) as error:
        print("Setup stopped (" + type(error).__name__ + "). See README.zh-CN.md or README.md.",
              file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
