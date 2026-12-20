"""Local route & small usage receipts in the existing private inbox. No model transcript."""
from __future__ import annotations
import contextlib
import json
from pathlib import Path
import sqlite3
import time
import uuid

from source_keys import has_xhs_link


def setup(c):
    c.execute("""CREATE TABLE IF NOT EXISTS archive_mode (
        slot INTEGER PRIMARY KEY CHECK(slot=1), mode TEXT NOT NULL CHECK(mode in ('short','original')))""")
    c.execute("""CREATE TABLE IF NOT EXISTS archive_runs (
        batch_id TEXT PRIMARY KEY, started REAL NOT NULL, finished REAL, model TEXT,
        tier TEXT, tokens_in INTEGER, cached INTEGER, tokens_out INTEGER, error TEXT)""")
    c.execute("""CREATE TABLE IF NOT EXISTS archive_dispatch (
        id TEXT PRIMARY KEY, batch_id TEXT, destination TEXT NOT NULL, manual INTEGER NOT NULL DEFAULT 0)""")
    c.execute("UPDATE archive_runs SET finished=?,error='interrupted' WHERE finished IS NULL",(time.time(),))


@contextlib.contextmanager
def _open(path, write=False):
    c=sqlite3.connect(Path(path).resolve().as_uri()+("?mode=rw" if write else "?mode=ro"),
                      uri=True, timeout=5)
    c.row_factory=sqlite3.Row
    try:
        with c:
            if write:
                c.execute("BEGIN IMMEDIATE")
            yield c
    finally:
        c.close()


def _installed(c):
    return c.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='archive_mode'").fetchone()


def mode(c):
    row=c.execute("SELECT mode FROM archive_mode WHERE slot=1").fetchone()
    return row[0] if row else "original"


def get_mode(db_path):
    with _open(db_path) as c:
        return mode(c) if _installed(c) else "original"


def set_mode(db_path,mode):
    if mode not in ("short","original"):
        raise ValueError("unknown archive mode")
    with _open(db_path,True) as c:
        if not _installed(c):
            raise RuntimeError("请先启动新版接收器")
        c.execute("INSERT OR REPLACE INTO archive_mode VALUES (1,?)",(mode,))


def _desktop_attachment(job, db):
    if job.get("owner") or not db or not job["text"].startswith("请仅按下方 JSON 各项的「快照」"):
        return False
    try:
        from file_actions import ARCHIVE_EXTENSIONS
        rows=json.loads(job["text"].split("\n",1)[1])
        if not isinstance(rows,list) or not 1<=len(rows)<=12:
            return False
        directory=Path(db).resolve().parent/"attachments"/str(uuid.UUID(job["id"]))
        for i,row in enumerate(rows,1):
            path=Path(row["快照"])
            if (path.suffix not in ARCHIVE_EXTENSIONS or path!=directory/f"{i:02}{path.suffix}"
                    or not path.is_file() or path.resolve()!=path):
                return False
        return True
    except (ValueError,IndexError,KeyError,TypeError,RuntimeError,OSError):
        return False


def claim(c,jobs,db=None,*,xhs_chrome=False):
    if not jobs:
        return
    # A pairing only establishes ownership. The computer controls the route.
    for job in jobs:
        if xhs_chrome and has_xhs_link(job.get("text", "")):
            job["xhs_chrome"] = True
    original = (any(j.get("xhs_chrome") for j in jobs) or
                (len(jobs) == 1 and _desktop_attachment(jobs[0], db)))
    destination = "original" if original else mode(c)
    batch_id=str(uuid.uuid4()) if destination=="short" else None
    if batch_id:
        c.execute("INSERT INTO archive_runs(batch_id,started) VALUES (?,?)",(batch_id,time.time()))
    for job in jobs:
        row=c.execute("SELECT manual FROM archive_dispatch WHERE id=?",(job["id"],)).fetchone()
        job.update(destination=destination,batch_id=batch_id,manual=bool(row and row[0]))
        c.execute("INSERT OR REPLACE INTO archive_dispatch(id,batch_id,destination) VALUES(?,?,?)",
                  (job["id"],batch_id,destination))


def finish_run(c,batch_id,metrics=None,error=None):
    if not batch_id:
        return
    m=metrics or {}
    c.execute("""UPDATE archive_runs SET finished=?,model=?,tier=?,tokens_in=?,cached=?,
              tokens_out=?,error=? WHERE batch_id=? AND finished IS NULL""",
              (time.time(),m.get("model"),m.get("tier"),m.get("input"),m.get("cached"),
               m.get("output"),error,batch_id))


def verify_display(c, rows, vault):
    """Recheck completed receipts against the indexed original, including aliases.

    Display only. Never change the durable delivery record or schedule a retry.
    """
    completed = [r for r in rows if r["state"] in ("archived", "reused")]
    if not completed:
        return
    args = [r["id"] for r in completed]
    placeholders = ",".join("?" for _ in args)
    sources = {row[0]: row[1:] for row in c.execute(f"""
        SELECT r.id, j.id, j.text, COALESCE(r.proof, origin.proof)
        FROM routing r JOIN jobs j ON j.id=COALESCE(r.parent,r.id)
        JOIN routing origin ON origin.id=j.id
        WHERE r.id IN ({placeholders})""", args)}
    evidence = {}
    if vault and sources:
        from archive_proof import scan
        try:
            evidence = scan(vault, {key: text for key, text, _ in sources.values()})
        except (OSError, ValueError, RuntimeError):
            # An unavailable vault cannot corroborate a previous success.
            pass
    for row in completed:
        key, _, path = sources.get(row["id"], (None, None, None))
        match = evidence.get(key)
        if not match or not path or path != match["path"]:
            row["state"] = "archive_unverified"
        elif match["state"] != "archived":
            row["state"] = "partial"


def recent(db_path,limit=40,*,query="",offset=0,vault=None,xhs_chrome=False):
    with _open(db_path) as c:
        if not _installed(c):
            return []
        c.create_function("routes_xhs", 1, lambda text: xhs_chrome and has_xhs_link(text))
        rows=c.execute("""SELECT j.id,j.created created_at,
              CASE j.state WHEN 'sending' THEN 'running' WHEN 'uncertain' THEN 'unknown'
                   ELSE j.state END state,
              coalesce(r.proof,parent.proof,'') path, j.error, r.parent IS NOT NULL AS is_alias,
              (r.id IS NULL AND j.state='queued') AS legacy_receipt,
              CASE WHEN j.state IN ('received','held','linked') AND routes_xhs(j.text)
                   THEN 'original' ELSE coalesce(d.destination,a.mode,'original') END mode,d.batch_id
              FROM jobs j LEFT JOIN routing r ON r.id=j.id
              LEFT JOIN routing parent ON parent.id=r.parent
              LEFT JOIN archive_dispatch d ON d.id=coalesce(r.parent,r.id,j.id)
              LEFT JOIN archive_mode a ON a.slot=1 AND j.state IN ('received','held','linked')
              WHERE ?1='' OR instr(lower(j.id),lower(?1))
                OR instr(lower(d.batch_id),lower(?1))
                OR instr(lower(coalesce(r.proof,parent.proof,'')),lower(?1))
              ORDER BY j.created DESC,j.rowid DESC LIMIT ?2 OFFSET ?3""",
              (query.strip()[:256],max(1,min(int(limit),500)),max(0,int(offset))))
        result = [dict(r) for r in rows]
        if vault is not None:
            verify_display(c, result, vault)
        return result


def retry(db_path,request_id):
    """Local, confirmed requeue of a failed short run. Aliases can never launch another job."""
    with _open(db_path,True) as c:
        row=c.execute("""SELECT 1 FROM jobs j JOIN archive_dispatch d USING(id) JOIN routing r USING(id)
            WHERE j.id=? AND d.destination='short' AND j.state IN ('failed','uncertain')
            AND r.parent IS NULL AND r.proof IS NULL""",(request_id,)).fetchone()
        if not row:
            return False
        now=time.time()
        c.execute("UPDATE archive_dispatch SET manual=1 WHERE id=?",(request_id,))
        c.execute("UPDATE jobs SET state='received',error=NULL,updated=? WHERE id=?",(now,request_id))
        c.execute("UPDATE routing SET ready=?,batch=NULL WHERE id=?",(now,request_id))
        c.execute("""UPDATE jobs SET state='linked',error=NULL,updated=? WHERE state IN ('uncertain','failed')
                     AND id IN (SELECT id FROM routing WHERE parent=?)""",(now,request_id))
        return True
