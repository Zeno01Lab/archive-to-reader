"""A single independently revocable mobile slot. No master token in the browser."""
import hashlib
import hmac
from pathlib import Path
import secrets
import sqlite3
import time
from contextlib import contextmanager

TTL = 300
# Only the three public browser resources are served, never shortcut files.
ASSETS = {
    "/mobile": ("mobile.html", "text/html"),
    "/mobile.js": ("mobile.js", "text/javascript"),
    "/mobile.css": ("mobile.css", "text/css"),
}


def digest(value):
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


class MobileAccess:
    """The desktop can issue/revoke without instantiating Store or resetting live jobs."""
    def __init__(self, db_path):
        self.path = Path(db_path)
        with self.db() as conn:
            conn.execute("""CREATE TABLE IF NOT EXISTS mobile_slot (
                slot INTEGER PRIMARY KEY CHECK(slot=1), pending TEXT,
                issued REAL, active TEXT)""")
            conn.execute("INSERT OR IGNORE INTO mobile_slot(slot) VALUES(1)")
            conn.execute("""CREATE TABLE IF NOT EXISTS mobile_jobs (
                id TEXT PRIMARY KEY, owner TEXT NOT NULL)""")

    @contextmanager
    def db(self):
        conn = sqlite3.connect(self.path, timeout=5)
        try:
            with conn:
                yield conn
        finally:
            conn.close()

    def issue(self):
        code = secrets.token_urlsafe(32)
        with self.db() as conn:
            conn.execute("UPDATE mobile_slot SET pending=?,issued=? WHERE slot=1",
                         (digest(code), time.time()))
        return code

    def revoke(self):
        with self.db() as conn:
            conn.execute("UPDATE mobile_slot SET active=NULL,pending=NULL,issued=NULL")

    def active(self):
        """Only the verifier moves from a temporary pairing to the user's new installation."""
        with self.db() as conn:
            return conn.execute("SELECT active FROM mobile_slot WHERE slot=1").fetchone()[0]

    def state(self, code=None):
        with self.db() as conn:
            active, pending, issued = conn.execute(
                "SELECT active,pending,issued FROM mobile_slot WHERE slot=1").fetchone()
        if code and pending == digest(code) and 0 <= time.time() - issued < TTL:
            return "waiting"
        return "paired" if active else "empty"

    def exchange(self, code):
        if len(code) != 43:
            return None
        token = secrets.token_urlsafe(32)
        now = time.time()
        with self.db() as conn:
            changed = conn.execute("""UPDATE mobile_slot SET active=?,pending=NULL,issued=NULL
                WHERE slot=1 AND pending=? AND issued>? AND issued<=?""",
                (digest(token), digest(code), now - TTL, now)).rowcount
        return token if changed == 1 else None

    def owner(self, header):
        if not header.startswith("Bearer ") or len(header) != 50:
            return None
        with self.db() as conn:
            active = conn.execute("SELECT active FROM mobile_slot WHERE slot=1").fetchone()[0]
        if active and hmac.compare_digest(active, digest(header[7:])):
            return active
        return None

    def owns(self, request_id, owner):
        with self.db() as conn:
            return conn.execute("SELECT 1 FROM mobile_jobs WHERE id=? AND owner=?",
                                (request_id, owner)).fetchone() is not None

    @staticmethod
    def asset(url):
        if url not in ASSETS:
            return None
        name, mime = ASSETS[url]
        return (Path(__file__).resolve().parent / "phone" / name).read_bytes(), mime
