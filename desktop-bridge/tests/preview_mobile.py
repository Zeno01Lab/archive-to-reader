"""Optional E2E smoke test with local Playwright, Chrome and an isolated profile."""
import json
from pathlib import Path
import secrets
import subprocess
import sys
from tempfile import TemporaryDirectory
from threading import Thread

BASE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BASE))
from mobile_access import MobileAccess
from server import App, Server, Store


def main():
    with TemporaryDirectory(dir=BASE / "tests") as temp:
        store = Store(Path(temp) / "dry.sqlite3")
        slot = MobileAccess(store.path)
        app = App(store, secrets.token_urlsafe(32), "no-live-queue", dry_run=True)
        with Server(("127.0.0.1", 0), app, mobile=slot) as server:
            Thread(target=server.serve_forever, daemon=True).start()
            Thread(target=app.worker, daemon=True).start()
            try:
                subprocess.run(["node", str(BASE / "tests" / "preview_mobile.cjs")],
                               input=json.dumps({"port": server.server_port, "code": slot.issue()}),
                               text=True, timeout=65, check=True)
                with store.connect() as conn:
                    assert conn.execute("SELECT state FROM jobs").fetchall()[0][0] == "simulated"
                    assert conn.execute("SELECT COUNT(*) FROM jobs").fetchone()[0] == 1
                print("One simulated job, no live queue.")
            finally:
                server.shutdown()
                app.stop.set()
                app.wake.set()


if __name__ == "__main__":
    main()
