"""Build a private Android HTTP Shortcuts ZIP from the blank template.

No network calls. Does not install or invoke any shortcut or Codex command.
"""
from __future__ import annotations

import argparse
import ipaddress
import json
from pathlib import Path
import zipfile

HERE = Path(__file__).resolve().parent
LAN = tuple(map(ipaddress.ip_network, ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16")))


def build(host: str, port: int, token_file: Path, output: Path) -> dict:
    address = ipaddress.ip_address(host)
    if not any(address in network for network in LAN):
        raise ValueError("Use the computer's actual private LAN IPv4 address")
    if not 1 <= port <= 65535:
        raise ValueError("Invalid port")
    token = token_file.read_text(encoding="utf-8").strip()
    if len(token) < 32 or any(c.isspace() for c in token):
        raise ValueError("Bridge token must be at least 32 characters without whitespace")
    data = json.loads((HERE / "shortcuts.template.json").read_text(encoding="utf-8"))
    for variable in data["variables"]:
        if variable["key"] == "pb_endpoint":
            variable["value"] = f"http://{address}:{port}"
        elif variable["key"] == "pb_token":
            variable["value"] = token
    payload = json.dumps(data, ensure_ascii=False, indent=2).encode("utf-8")
    output = output.resolve()
    output.parent.mkdir(parents=True, exist_ok=True)
    # Contains the master token. Never overwrite the supplied key, a template or an old ZIP.
    with zipfile.ZipFile(output, "x", zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("shortcuts.json", payload)
    return {"output": str(output), "shortcut_count": 2, "schema_version": data["version"],
            "contains_pairing_secret": True, "android_import_verified": False}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--host", required=True)
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument("--token-file", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True, help="New private ZIP file")
    args = parser.parse_args()
    print(json.dumps(build(args.host, args.port, args.token_file, args.output), ensure_ascii=False))


if __name__ == "__main__":
    main()
