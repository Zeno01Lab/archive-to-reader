"""One local, explicit write for a batch of finished sources; no watcher or model.
Run from workspace root: python -B register_notes.py SOURCE.md [...]
"""
import contextlib
import datetime
import os
from pathlib import Path
import re
import tempfile
from urllib.parse import quote

import archive_proof as proof
from server import canonical_id, instance_lock

VAULT = Path(__file__).resolve().parent / "知识库"


def locked_change(vault, transform):
    index = vault / "README.md"
    with contextlib.ExitStack() as stack:
        stack.enter_context(instance_lock(vault / ".readme-index.lock"))
        raw = index.read_bytes()
        updated = transform(raw)
        if updated == raw:
            return False
        with tempfile.NamedTemporaryFile(dir=vault, prefix=".phone-index-", delete=False) as tmp:
            stack.callback(Path(tmp.name).unlink, missing_ok=True)
            tmp.write(updated)
            tmp.flush()
            os.fsync(tmp.fileno())
        if index.read_bytes() != raw:
            raise RuntimeError("索引已并发更新，请重试本次登记")
        os.replace(tmp.name, index)
        return True


def link(label, rel):
    label = re.sub(r'[\[\]<>\\\x00-\x1f]', '', label).strip()
    if not label:
        raise ValueError("标题为空")
    target = "".join(quote(c, safe="") if c in ' ()%?#<>[]\\' else c for c in rel)
    return f"[{label}]({target})"


def prepend(raw, lines):
    if not lines:
        return raw
    head, sep, tail = raw.partition(b"\n")
    if not sep or not head.lstrip(b"\xef\xbb\xbf").startswith(b"# "):
        raise ValueError("无法识别知识库标题")
    nl = b"\r\n" if head.endswith(b"\r") else b"\n"
    chunk = nl + (nl+nl).join(line.encode("utf8") for line in lines) + nl
    return head + sep + chunk + tail


def add_notes(vault, paths):
    sources = []
    for path in paths:
        rel = path.resolve(strict=True).relative_to(vault).as_posix()
        if not rel.startswith("00_收件箱/") or not rel.endswith(".md"):
            raise ValueError("仅登记收件箱中的 Markdown 主档")
        meta, body = proof._note(vault, rel)
        key = canonical_id(meta.get("phone_delivery_id", ""))
        if (meta.get("kind") != "source" or not meta.get("scope")
                or not meta.get("title") or not meta.get("source_url")
                or not meta.get("transfer") or meta.get("coverage") not in ("full","partial")
                or not proof._substantial(body)):
            raise ValueError("检查主档字段与实质正文，不因登记改写证据")
        date = datetime.date.fromisoformat(meta["date"]).isoformat()
        idea = None
        if meta["transfer"] != "low":
            idea = proof._relative(meta["transfer"], rel.rpartition("/")[0])
            if not idea or not idea.startswith("00_收件箱/"):
                raise ValueError("构想路径应在收件箱内")
        if not proof._transfer(vault, rel, meta, body, {rel, idea}):
            raise ValueError("请检查互链和正文或低相关理由")
        line = "- " + date + " " + link(meta["title"], rel)
        if idea:
            line += " · " + link("研究迁移", idea)
        marker = f"<!-- phone-archive:{key} -->"
        sources.append((marker, rel, idea, line + " " + marker))

    def updated(raw):
        text = raw.decode("utf-8-sig")
        lines = []
        seen = set()
        for marker, rel, idea, entry in sources:
            if marker in seen:
                raise ValueError("批内投递编号重复")
            seen.add(marker)
            target = {rel, idea} if idea else {rel}
            if marker in text or target & proof._links(text):
                if any(target.issubset(proof._links(x)) and (marker not in text or marker in x)
                       for x in text.splitlines() if x.startswith("-")):
                    continue
                raise ValueError("索引已有冲突记录，保留原件待核对")
            lines.append(entry)
        return prepend(raw, lines)

    return locked_change(vault, updated)


if __name__ == "__main__":
    import argparse
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("sources", type=Path, nargs="+")
    args = p.parse_args()
    print("已登记" if add_notes(VAULT,args.sources) else "已存在")
