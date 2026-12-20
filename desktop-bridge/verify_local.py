"""Check HTTP readiness without reading a token, creating a job or calling a model."""
import http.client
import json
from pathlib import Path
from configure_local import validate_address, validate_xhs_route


def check(path):
    cfg = json.loads(path.read_text(encoding="utf-8-sig"))
    host = validate_address(cfg["host"], cfg["port"])
    enabled = validate_xhs_route(cfg.get("xhs_chrome", False), cfg.get("thread_id"))
    expected_route = "original" if enabled else "panel"
    for route, expected in [("/health",200),("/mobile",200),("/mobile/check",401)]:
        conn = http.client.HTTPConnection(host,cfg["port"],timeout=5)
        try:
            conn.request("GET",route)
            response = conn.getresponse()
            if response.status != expected:
                raise RuntimeError(f"Unexpected status on {route}: {response.status}")
            if route == "/health":
                state = json.loads(response.read(8192))
                if state.get("service") != "phone-to-codex-bridge" or state.get("worker_stopped") is not False:
                    raise RuntimeError("Receiver is not working.")
                if (state.get("routing_version") != 4 or
                        any(state.get(k) != expected_route for k in ("paired_xhs_route", "inbox_xhs_route"))):
                    raise RuntimeError("Route mismatch. Restart the receiver with this configuration.")
        finally:
            conn.close()
    return {"ready":True,"dry_run":state["dry_run"],"authentication_required":True}


if __name__ == "__main__":
    print(json.dumps(check(Path(__file__).resolve().parent/".private"/"config.json")))
