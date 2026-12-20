"""Read-only summary. --replay runs routing in RAM, never invoking Codex or writing jobs."""
import argparse
from collections import Counter
import json
from pathlib import Path
import sqlite3
import time

import economy

BASE = Path(__file__).resolve().parent


def replay(rows, window):
    # jobs.text in this disposable in-memory simulation intentionally remains empty.
    mem = sqlite3.connect(":memory:")
    mem.row_factory = sqlite3.Row
    mem.execute("""CREATE TABLE jobs(id TEXT PRIMARY KEY,text TEXT,state TEXT,
                  created REAL,updated REAL,receipt TEXT,error TEXT)""")
    economy.setup(mem)
    groups = Counter()
    waits = []

    def dispatch(now):
        while jobs := economy.pending_batch(mem, now, window):
            groups[len(jobs)] += 1
            waits.extend(min(window, max(0, now - j["submitted"])) for j in jobs)
            economy.finish(mem, [j["id"] for j in jobs], "queued", "offline")
            mem.executemany("UPDATE routing SET batch=? WHERE id=?",
                            [(jobs[0]["id"], j["id"]) for j in jobs])

    for record in rows:
        now = record["created"]
        dispatch(now)
        mode = record["mode"]
        state = "held" if mode == "hold" else "received"
        mem.execute("INSERT INTO jobs VALUES (?,'',?,?,?,NULL,NULL)", (record["id"],state,now,now))
        economy.register(mem, record["id"], record["text"], mode, record["owner"], now, True)
        dispatch(now)
    if rows:
        dispatch(rows[-1]["created"] + window + 1)
    coalesced = mem.execute("SELECT COUNT(*) FROM routing WHERE parent IS NOT NULL").fetchone()[0]
    eligible = mem.execute("SELECT COUNT(*) FROM routing WHERE src IS NOT NULL").fetchone()[0]
    mem.close()
    assert sum(size*n for size,n in groups.items()) + coalesced + sum(
        r["mode"] == "hold" for r in rows) == len(rows)
    return {"window": window, "jobs": len(rows), "recognized": eligible, "linked": coalesced,
            "messages":sum(groups.values()), "batch_sizes":dict(groups),
            "batched_savings": sum((k-1)*v for k,v in groups.items())}


def report(path, *, simulate=False):
    db = sqlite3.connect(path.resolve().as_uri()+"?mode=ro", uri=True, timeout=5)
    db.row_factory = sqlite3.Row
    try:
        db.execute("PRAGMA query_only=1")
        db.execute("BEGIN")
        tables = {x[0] for x in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        result = {"history": dict(db.execute("SELECT state,count(*) FROM jobs GROUP BY state"))}
        if "routing" in tables:
            result["new"] = dict(db.execute("""SELECT state,count(*) FROM jobs JOIN routing
                                            USING(id) GROUP BY state"""))
            result["dispatch"] = dict(db.execute("""SELECT count(*) routed,
                count(distinct j.receipt) confirmed_messages,
                count(distinct CASE WHEN j.state='uncertain' THEN r.batch END) uncertain_groups,
                coalesce(sum(r.parent IS NOT NULL AND j.state='reused'),0) checked_reuses,
                coalesce(sum(r.parent IS NOT NULL AND j.receipt IS NOT NULL),0) joined_with_receipt,
                coalesce(sum(j.receipt IS NOT NULL AND r.parent IS NULL),0)
                   - count(distinct j.receipt) batched_savings,
                coalesce(sum(j.state IN ('queued','grouped') AND j.updated<?),0) pending_over_24h
                FROM jobs j JOIN routing r USING(id)""", (time.time()-86400,)).fetchone())
        if {"archive_runs","archive_dispatch","routing"}.issubset(tables):
            totals = dict(db.execute("""SELECT
                count(CASE WHEN tokens_in>0 THEN 1 END) measured,
                count(CASE WHEN finished IS NULL THEN 1 END) active,
                count(CASE WHEN finished IS NOT NULL AND tokens_in IS NULL THEN 1 END) unmeasured,
                coalesce(sum(tokens_in),0) tokens_in, coalesce(sum(cached),0) cached,
                coalesce(sum(tokens_out),0) tokens_out
                FROM archive_runs""").fetchone())
            totals.update(dict(db.execute("""SELECT
                coalesce(sum(r.parent IS NOT NULL AND j.state<>'reused' AND own.id IS NULL),0) aliases,
                coalesce(sum(r.parent IS NULL),0) -
                  count(distinct case when r.parent IS NULL THEN d.batch_id END) group_savings
                FROM jobs j JOIN routing r ON j.id=r.id
                LEFT JOIN archive_dispatch own ON own.id=j.id
                JOIN archive_dispatch d ON d.id=coalesce(r.parent,r.id)
                JOIN archive_runs a ON a.batch_id=d.batch_id
                WHERE d.destination='short' AND a.tokens_in>0""").fetchone()))
            result["short"]=totals
        if simulate:
            # Original, pre-rollout submissions only. Their queue receipt is NOT an archive result.
            old = "AND NOT EXISTS(SELECT 1 FROM routing r WHERE r.id=j.id)" if "routing" in tables else ""
            owner = "LEFT JOIN mobile_jobs m USING(id)" if "mobile_jobs" in tables else ""
            name = "m.owner" if owner else "''"
            rows = db.execute(f"""SELECT j.id,j.text,j.created,{name} owner,'normal' mode
                FROM jobs j {owner} WHERE state='queued' {old} ORDER BY j.created,j.rowid""").fetchall()
            result["replay_offline_no_archive_or_cost_inference"] = [
                replay(rows, window) for window in (0,60,120,300)]
        return result
    finally:
        db.close()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--replay", action="store_true")
    args = parser.parse_args()
    cfg = BASE / ".private/config.json"
    name = json.loads(cfg.read_text("utf-8-sig"))["db_path"]
    print(json.dumps(report(cfg.parent / name, simulate=args.replay), indent=2))
