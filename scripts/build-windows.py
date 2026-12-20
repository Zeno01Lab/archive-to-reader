"""Build the Windows desktop-only ZIP from an isolated, reviewed source export."""
import argparse
import hashlib
import importlib.metadata as metadata
import os
from pathlib import Path
import runpy
import shutil
import subprocess
import sys
import tempfile
from zipfile import ZIP_DEFLATED, ZipFile

ROOT = Path(__file__).resolve().parents[1]
APP = "ClippingCabinet"
ASSETS = ("mobile.html", "mobile.css", "mobile.js")
LICENSES = (("qrcode", "LICENSE"), ("colorama", "LICENSE.txt"),
            ("pyinstaller", "COPYING.txt"), ("packaging", "LICENSE.APACHE"))


def notices(folder):
    folder.mkdir()
    runtime = Path(sys.base_prefix)
    shutil.copyfile(runtime / "LICENSE.txt", folder / "Python.txt")
    shutil.copyfile(runtime / "tcl/tk8.6/license.terms", folder / "Tk.txt")
    for package, filename in LICENSES:
        match = next(item for item in metadata.files(package) if item.name == filename)
        name = "Apache-2.0" if package == "packaging" else package
        shutil.copyfile(match.locate(), folder / (name + ".txt"))
    (folder / "runtime.txt").write_text(
        "Clipping Cabinet desktop, Windows x64. See LICENSE for the project's MIT license.\n"
        "Runtime: CPython " + sys.version.split()[0] + ", Tcl/Tk, SQLite, libffi, zlib, OpenSSL, "
        "and the Visual C++ runtime supplied with Python.\n"
        "OpenSSL is Copyright The OpenSSL Project Authors. Apache License 2.0, see Apache-2.0.txt.\n"
        "For Python, Tcl/Tk and libffi notices see Python.txt and Tk.txt. SQLite is public domain.\n"
        "The PyInstaller bootloader is distributed under the terms and exception in pyinstaller.txt.\n"
        "Bundled components and tools:\n" +
        "".join(f"{pkg} {metadata.version(pkg)}\n" for pkg, _ in LICENSES),
        encoding="utf-8")


def build(output):
    if sys.platform != "win32" or sys.version_info[:2] != (3, 12) or sys.maxsize <= 2**32:
        raise RuntimeError("Build in a clean 64-bit Windows Python 3.12 environment.")
    if output.exists() or output.suffix.lower() != ".zip":
        raise ValueError("Choose a new output ZIP path.")
    with tempfile.TemporaryDirectory(prefix="clipping-win-") as directory:
        tmp = Path(directory)
        export = tmp / "sources.zip"
        runpy.run_path(str(ROOT / "scripts/build-release.py"))["build"](export)
        with ZipFile(export) as package:
            package.extractall(tmp)
        clean = tmp / "archive-to-reader"
        src = clean / "desktop-bridge"
        env = dict(os.environ, PYINSTALLER_CONFIG_DIR=str(tmp / "cache"),
                   PYTHONDONTWRITEBYTECODE="1", PYTHONHASHSEED="0")
        args = [sys.executable, "-B", "-m", "PyInstaller", "--noconfirm", "--windowed",
                "--onedir", "--noupx", "--name", APP, "--log-level", "WARN",
                "--distpath", str(tmp / "dist"), "--workpath", str(tmp / "build"),
                "--specpath", str(tmp), "--paths", str(src)]
        for item in ASSETS:
            args.extend(["--add-data", str(src / "phone" / item) + os.pathsep + "phone"])
        for module in ("PIL", "numpy", "matplotlib", "zxingcpp", "IPython", "pytest"):
            args.extend(["--exclude-module", module])
        subprocess.run([*args, str(src / "desktop.pyw")], check=True, cwd=src, env=env)
        release = tmp / "dist" / APP
        bridge = release / "desktop-bridge"
        bridge.mkdir()
        shutil.copyfile(clean / "LICENSE", release / "LICENSE")
        for name in ("ARCHIVE_RULES.md", "SECURITY.md"):
            shutil.copyfile(src / name, bridge / name)
        guide = (src / "README.md").read_text(encoding="utf-8")
        how = guide.split("<!-- portable:start -->")[1].split("<!-- portable:end -->")[0].strip()
        (release / "开始使用.txt").write_text(how + "\n", encoding="utf-8-sig")
        notices(release / "licenses")
        subprocess.run([str(release / (APP + ".exe")), "--check"], cwd=tmp,
                       timeout=45, check=True, creationflags=subprocess.CREATE_NO_WINDOW)
        files = []
        for source in sorted(release.rglob("*")):
            if source.is_symlink() or source.resolve() != source or source.is_junction():
                raise ValueError("Do not ship linked files")
            if source.is_dir():
                continue
            name = source.relative_to(release)
            if (set(name.parts) & {".private", "知识库", ".git", "__pycache__"}
                    or source.suffix.lower() in (".sqlite3", ".log", ".shortcut", ".pem", ".key", ".lnk")
                    or source.name in {"config.json", "bridge-token.txt", "preferences.md"}):
                raise ValueError("Private runtime data detected")
            if name.parts[0] not in {"_internal","licenses","desktop-bridge","LICENSE","开始使用.txt",APP+".exe"}:
                raise ValueError("Unexpected output file")
            files.append((source, APP + "/" + name.as_posix()))
        with ZipFile(output, "x", compression=ZIP_DEFLATED, compresslevel=9) as package:
            for source, name in files:
                package.write(source, name)
        print("Windows ZIP", len(files), "files", hashlib.sha256(output.read_bytes()).hexdigest())


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    build(parser.parse_args().output.resolve())
