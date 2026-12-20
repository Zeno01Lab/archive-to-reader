"""Each new job is marked from independent local evidence. No queue fallback."""
import logging
import time
import economy
import short_store
from archive_proof import scan

LOG = logging.getLogger("phone_bridge")


def _record(c, key, result=None, error=None, state="failed"):
    if result:
        c.execute("UPDATE routing SET proof=?,scope=?,reusable=? WHERE id=?",
                  (result["path"],result["scope"],int(result["reusable"]),key))
        state=result["state"]
    economy.finish(c,[key],state,error=error)


def recover(store, jobs):
    # Recheck even after a change of destination. An interrupted registration can have completed.
    keys = {j["id"]:j["text"] for j in jobs if j.get("manual")}
    try:
        if not store.vault or not (store.vault/"README.md").is_file():
            raise ValueError
        existing=scan(store.vault,keys)
        trouble=False
    except Exception:
        existing={}
        trouble=True
    pending=[]
    with store.connect() as c:
        c.execute("BEGIN IMMEDIATE")
        for job in jobs:
            key=job["id"]
            if key in existing:
                _record(c,key,existing[key])
            elif trouble and key in keys:
                _record(c,key,error="check_vault",state="uncertain")
            else:
                pending.append(job)
        if not pending:
            short_store.finish_run(c,jobs[0]["batch_id"],{"input":0,"cached":0,"output":0},
                                    "check_vault" if trouble else None)
    return pending


def dispatch(app, jobs):
    store=app.store
    batch=jobs[0]["batch_id"]
    metrics={}
    error=None
    notes={}
    try:
        if not store.vault or not (store.vault/"README.md").is_file():
            raise ValueError
        if app.short_run is None:
            from short_session import run
            output,metrics=run(app.executable,store.vault,jobs,app.stop)
        else:
            output,metrics=app.short_run(jobs)
        wanted={j["id"] for j in jobs}
        for note in output:
            if not isinstance(note,dict) or note.get("id") not in wanted:
                continue
            key=note["id"]
            notes[key]=note if key not in notes else None
    except Exception as exc:
        notes={}
        # Fixed codes only. Never log the prompt, auth error, answer or exception text.
        reason=getattr(exc,"code",None)
        error=reason if reason in ("timeout","not_chatgpt","start_failed","session_rejected",
                                     "turn_failed","invalid_output","cancelled","missing_rules",
                                     "no_ephemeral","unsupported_tier") else "short_failed"
    failed=False
    for job in jobs:
        key=job["id"]
        proof=None
        reason=error
        state="failed"
        if not notes.get(key):
            reason=reason or "missing_entry"
        else:
            try:
                from short_notes import save
                proof=save(store.vault,job,notes[key])
                if not proof:
                    raise ValueError
            except Exception:
                # The program may have committed an index entry before a local interruption.
                try:
                    proof=scan(store.vault,{key:job["text"]}).get(key)
                except Exception:
                    proof=None
                if not proof:
                    reason="check_vault"
                    state="uncertain"
        failed |= not bool(proof)
        with store.connect() as c:
            c.execute("BEGIN IMMEDIATE")
            _record(c,key,proof,reason,state)
    with store.connect() as c:
        short_store.finish_run(c,batch,metrics,error or ("check_entry" if failed else None))
    LOG.info("temporary archive batch size=%d check_required=%s",len(jobs),failed)
