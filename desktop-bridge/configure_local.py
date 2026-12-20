"""Initialise an isolated installation. Existing configurations are never overwritten."""
import argparse
import ipaddress
import json
from pathlib import Path
import secrets
import shutil
import uuid

ROOT = Path(__file__).resolve().parent


def validate_address(host, port):
    ip = ipaddress.IPv4Address(str(host))
    if not any(ip in ipaddress.ip_network(net) for net in
               ("127.0.0.0/8", "10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16")):
        raise ValueError("Use loopback or the computer's private IPv4 address.")
    if type(port) is not int or not 1 <= port <= 65535:
        raise ValueError("Invalid TCP port.")
    return str(ip)


def validate_xhs_route(enabled, thread_id):
    """Only a local, explicit boolean can opt in to signed-in browser routing."""
    if type(enabled) is not bool:
        raise ValueError("Set xhs_chrome to a JSON boolean.")
    if enabled:
        if not isinstance(thread_id, str) or str(uuid.UUID(thread_id)) != thread_id.lower():
            raise ValueError("Provide a local --thread-id before enabling --xhs-chrome.")
    return enabled


def settings_for(host, port, executable, thread_id=None, *, xhs_chrome=False, hold=False):
    host = validate_address(host, port)
    validate_xhs_route(xhs_chrome, thread_id)
    settings = dict(host=host, port=port, token_file="bridge-token.txt", db_path="inbox.sqlite3",
                    thread_id=None, xhs_chrome=xhs_chrome, queue_timeout_seconds=30, batch_seconds=120)
    if hold:
        if thread_id is not None or executable is not None or xhs_chrome:
            raise ValueError("Local storage has no Codex destination.")
        return dict(settings, delivery="hold")
    binary = Path(executable).resolve(strict=True)
    if not binary.is_file() or binary.suffix.lower() != ".exe":
        raise ValueError("Select a local Codex executable (.exe).")
    if thread_id is not None:
        if str(uuid.UUID(thread_id)) != thread_id.lower():
            raise ValueError("Use a canonical thread UUID.")
        settings["thread_id"] = thread_id.lower()
    return dict(settings, codex_executable=str(binary))


def configure(root, host, port, executable, thread_id=None, *, xhs_chrome=False):
    settings = settings_for(host, port, executable, thread_id, xhs_chrome=xhs_chrome)
    private, vault = root/".private", root/"知识库"
    for folder in (private, vault):
        if folder.is_symlink() or getattr(folder,"is_junction",lambda:False)():
            raise ValueError("Choose local directories without redirects.")
    private.mkdir(mode=0o700, exist_ok=True)
    config, token = private/"config.json", private/"bridge-token.txt"
    if any(p.exists() for p in (config,token,private/"inbox.sqlite3")):
        raise FileExistsError("Already configured. Keep your existing settings or use a fresh folder.")
    vault.mkdir(exist_ok=True)
    if not (vault/"README.md").exists():
        with (vault/"README.md").open("x",encoding="utf-8") as out:
            out.write("# 知识库\n\n")
    with token.open("x",encoding="utf-8") as out:
        out.write(secrets.token_urlsafe(32))
    with config.open("x",encoding="utf-8") as out:
        json.dump(settings,out,ensure_ascii=False,indent=2)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--host",default="127.0.0.1")
    parser.add_argument("--port",type=int,default=8765)
    parser.add_argument("--codex-executable",type=Path,default=shutil.which("codex.exe"))
    parser.add_argument("--thread-id",help="Optional local destination for the fixed queue")
    parser.add_argument("--xhs-chrome", action="store_true",
                        help="Send Xiaohongshu links to --thread-id for read-only Chrome review")
    args = parser.parse_args()
    if args.codex_executable is None:
        parser.error("Provide --codex-executable with the path of your native codex.exe.")
    try:
        configure(ROOT,args.host,args.port,args.codex_executable,args.thread_id,
                  xhs_chrome=args.xhs_chrome)
    except (ValueError,OSError) as error:
        parser.error(str(error))
    print("Created local configuration. Keep .private and the notes folder private.")


if __name__ == "__main__":
    main()
