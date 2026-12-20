"""Publish one structured, untrusted response from a read-only short session.

Only this process chooses paths, provenance, front matter, links and index entries.
The existing index is the commit point. A retry may finish publishing identical
bytes, but never replaces a note (including one edited after a previous save).
"""
from __future__ import annotations

from datetime import datetime
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import tempfile
from urllib.parse import parse_qsl, unquote, urlsplit, urlunsplit
from uuid import UUID

import archive_proof as proof


# Atomic no-replace publication. Windows rename fails on existing targets,
# while POSIX rename would replace them. Both paths are on the same volume.
_publish = os.rename if os.name == "nt" else os.link
_FIELDS = {"id", "title", "scope", "coverage", "body", "transfer_title", "transfer_body", "tags"}
_CONTROL = re.compile(r"[\x00-\x08\x0b-\x1f\x7f-\x9f\u2028-\u202e\u2066-\u2069\ud800-\udfff\ufeff]")
_SECRET = re.compile(
    r"""(?ix) (?:authorization|cookie|(?:access|xsec|refresh|auth)?[_-]?token|password|passwd|
        api[_-]?key|client[_-]?secret|secret|密钥|密码|口令) ["']?\s*[:=：]\s*\S
        | bearer\s+[a-z0-9._~+/-]{4,} | -----BEGIN\ [A-Z\ ]*PRIVATE\ KEY-----
        | (?:sk-(?:proj-)?|gh[pousr]_|github_pat_|xox[baprs]-)[\w-]{10,}
        | AKIA[A-Z0-9]{16} | eyJ[\w-]{10,}\.[\w-]{8,}\.[\w-]{8,} """
)
_PRIVATE_KEY = re.compile(r"token|auth|api.?key|password|secret|sign|credential|cookie|session|chksm|ticket", re.I)
_ACTIVE = re.compile(
    r"""(?im) !\s*\[ | \[\[ | <(?:[!/?%]|[a-z][\w:.-]*(?:[\s/][^<>]*)?>)
        | ^[ \t]*\[[^\]\n]+\]: | \]\s*\((?!https?://)
        | (?:obsidian|javascript|vbscript|file|data)\s*:(?:/|text/|image/|alert\()
        | ^[ \t]*(?:`{3,}|~{3,})\s*(?:dataview|meta-bind|query|tasks|button|execute)
        | `(?:\$?=) | \.private[/\\] | \b[a-z]:[\\/] """, re.X
)


def public_url(url: str) -> str:
    """Keep the locator, never arbitrary query strings, credentials or fragments."""
    parts = urlsplit(url)
    host = parts.hostname or ""
    if (parts.scheme not in ("https", "http") or not re.fullmatch(r"[\w.-]+", host)
            or parts.username is not None or parts.port is not None
            or parts.netloc.lower() != host or re.search(r"""[\s<>"'`\\\[\]()]""", url)):
        raise ValueError("来源链接格式不安全")
    keep = {}
    fragment = ""
    if host in ("youtube.com", "www.youtube.com", "m.youtube.com") and parts.path == "/watch":
        keep = {"v": r"[\w-]{1,32}"}
    elif host in ("bilibili.com", "www.bilibili.com", "m.bilibili.com"):
        keep = {"p": r"\d{1,6}"}
    elif host == "mp.weixin.qq.com" and parts.path == "/s":
        keep = {"__biz": r"(?:[\w+=/-]|%[0-9a-fA-F]{2}){1,96}", "mid": r"\d{1,24}",
                "idx": r"\d{1,5}", "sn": r"[a-fA-F0-9]{1,64}"}
    elif host in ("arxiv.org", "www.arxiv.org") and re.fullmatch(r"page=\d{1,6}", parts.fragment):
        fragment = parts.fragment
    elif host == "github.com" and re.fullmatch(r"L\d{1,8}(?:-L\d{1,8})?", parts.fragment):
        fragment = parts.fragment
    fields = []
    for field in parts.query.split("&"):
        key, _, value = field.partition("=")
        if key in keep and re.fullmatch(keep[key], value, re.ASCII):
            fields.append(field)
    clean = urlunsplit((parts.scheme, parts.netloc, parts.path, "&".join(fields), fragment))
    decoded = unquote(clean)
    if _SECRET.search(decoded) or _CONTROL.search(decoded) or "\n" in decoded or "\t" in decoded:
        raise ValueError("来源可能包含凭据")
    return clean


def _check_echo(urls, files):
    # A generated title or paragraph can repeat a raw share token without its
    # parameter name. Check those values once more after sanitizing citations.
    output = unquote(b"\n".join(files.values()).decode("utf8"))
    for url in urls:
        parts = urlsplit(url)
        for field, value in parse_qsl(parts.query + "&" + parts.fragment):
            if len(value) >= 6 and _PRIVATE_KEY.search(field) and value in output:
                raise ValueError("稿件可能包含投递凭据")


def _text(value, limit, *, body=False):
    if not isinstance(value, str) or len(value) > limit:
        raise ValueError("稿件字段类型或长度不符")
    value = value.replace("\r\n", "\n")
    if _CONTROL.search(value) or (not body and ("\n" in value or "\t" in value or "://" in value)):
        raise ValueError("稿件含不安全的换行或属性")
    value = value.strip()
    if _ACTIVE.search(value):
        raise ValueError("正文只接受普通 Markdown 和公开网页引用")
    if body:
        if value.startswith("---") or re.search(r"(?m)^ {0,3}#(?:\s|$)", proof._EXAMPLE.sub("", value)):
            raise ValueError("正文不应包含 YAML 或一级标题")
        value = proof._URL.sub(lambda m: public_url(m.group()), value)
        visible = re.sub(r"(?m)^\s*>.*$", "", proof._EXAMPLE.sub("", value))
        if value and not proof._substantial(visible):
            raise ValueError("需要可独立理解的实质正文")
    if _SECRET.search(unquote(value)):
        raise ValueError("稿件可能包含凭据")
    return value


def _markdown(meta, body, links):
    # JSON strings/arrays are safe single-line YAML scalars/sequences.
    header = "\n".join(f"{k}: {json.dumps(v, ensure_ascii=False)}" for k, v in meta.items())
    return (f"---\n{header}\n---\n\n# {meta['title']}\n\n"
            f"投递日期　{meta['date']} · {links}\n\n{body}\n").encode("utf8")


def _render(job, note):
    if (not isinstance(job, dict) or not isinstance(job.get("id"), str)
            or not isinstance(job.get("text"), str) or not job["text"].strip()
            or type(job.get("created")) not in (int, float)
            or not isinstance(note, dict) or set(note) != _FIELDS):
        raise ValueError("缺少投递或归档字段")
    key = str(UUID(job["id"]))
    if job["id"] != key or note["id"] != key or note["coverage"] not in ("full", "partial"):
        raise ValueError("投递编号或读取状态不符")
    try:
        when = datetime.fromtimestamp(job["created"])
    except (OverflowError, OSError) as exc:
        raise ValueError("投递日期无效") from exc
    text = job["text"]
    original = proof._URL.findall(text)
    urls = [public_url(url) for url in original]
    title = _text(note["title"], 140)
    scope = _text(note["scope"], 600)
    body = _text(note["body"], 300_000, body=True)
    idea_title = _text(note["transfer_title"], 140)
    idea = _text(note["transfer_body"], 300_000, body=True)
    if (not title or not body or not proof._scope({"scope": scope}, "")
            or bool(idea_title) != bool(idea) or (idea and idea == body)
            or not isinstance(note["tags"], list) or len(note["tags"]) > 24):
        raise ValueError("检查标题、正文、实读范围、标签及研究迁移")
    tags = [_text(tag, 48) for tag in note["tags"]]
    if not all(tags):
        raise ValueError("标签不能为空")

    def filename(label, suffix=""):
        slug = re.sub(r"[^\w-]", "", label)[:32] or "剪报"
        return f"{when:%Y-%m-%d_%H%M%S}_{slug}{suffix}_{key[:8]}_Codex.md"

    source = filename(title)
    target = filename(idea_title, "_研究迁移") if idea else "low"
    meta = dict(date=when.date().isoformat(), status="待审核", agent="Codex", tags=tags,
                phone_delivery_id=key, input_sha256=sha256(text.encode("utf8")).hexdigest(),
                source_url=urls[0] if urls else "用户直接投递")
    coverage = note["coverage"]
    if len(urls) > 1 or proof._incomplete(scope, body):
        coverage = "partial"
    links = " · ".join(f"[投递来源 {i}]({url})" for i, url in enumerate(urls, 1)) or "用户直接投递"
    files = {}
    if idea:
        files[target] = _markdown(dict(title=idea_title, type="研究迁移构想", kind="transfer", **meta),
                                  idea, f"[来源总结]({source}) · 待验证构想")
        links += f" · [研究迁移构想]({target})"
    main = dict(title=title, type="剪报总结", kind="source", **meta,
                coverage=coverage, scope=scope, transfer=target)
    # Reader is opened at the generated Codex notes directory, never the whole install.
    if target != "low":
        main["summary_path"] = target
    if coverage == "partial":
        main["source_coverage"] = "excerpt"
    files[source] = _markdown(main, f"**实读范围**　{scope}\n\n{body}", links)
    _check_echo(original, files)
    return source, files


def _regular(path):
    if not proof._local(path) or not path.is_file():
        raise ValueError("拒绝通过链接或特殊文件写入")


def _verify(folder, files):
    for name, data in files.items():
        path = folder / name
        _regular(path)
        if path.stat().st_size != len(data) or path.read_bytes() != data:
            raise ValueError("已有稿件与本次内容不符，保留原件")


def save(vault: Path, job: dict, note: dict) -> dict:
    """Return the evidence read back from the index, never a model-reported result."""
    import register_notes

    source, files = _render(job, note)
    key = job["id"]
    request = {key: job["text"]}
    if not proof._local(vault):
        raise ValueError("知识库目录不能是链接")
    vault = vault.resolve(strict=True)
    index = vault / "README.md"
    _regular(index)
    for name in (".phone-notes.lock", ".readme-index.lock"):
        lock = vault / name
        if os.path.lexists(lock):
            _regular(lock)
            if lock.stat().st_nlink != 1:
                raise ValueError("索引锁不能是硬链接")
    with register_notes.instance_lock(vault / ".phone-notes.lock"), \
            tempfile.TemporaryDirectory(dir=vault, prefix=".phone-stage-") as tmp:
        stage = Path(tmp)
        for name, data in files.items():
            with (stage / name).open("xb") as stream:
                stream.write(data)
                stream.flush()
                os.fsync(stream.fileno())
        meta, body = proof._note(stage, source)
        if (not proof._proof(stage, source, set(files), request)
                or not proof._transfer(stage, source, meta, body, set(files))):
            raise ValueError("主档、来源、研究迁移互链或低相关理由未通过验收")

        folder = vault
        for name in ("00_收件箱", "Codex"):
            folder /= name
            folder.mkdir(exist_ok=True)
            if not proof._local(folder) or not folder.is_dir():
                raise ValueError("拒绝写入重定向的收件箱")
        main = folder / source
        rel = main.relative_to(vault).as_posix()
        created = []
        try:
            # Publish the source last, after its companion.
            for name in files:
                path = folder / name
                identity = (stage / name).stat()
                try:
                    _publish(stage / name, path)
                    created.append((path, identity))
                except FileExistsError:
                    pass
            _verify(folder, files)
            register_notes.add_notes(vault, [main])
        except Exception:
            # A post-commit exception or concurrent edit must not break user links.
            indexed = proof._links(index.read_text(encoding="utf-8-sig"))
            for path, identity in reversed(created):
                if (path.relative_to(vault).as_posix() not in indexed and path.exists()
                        and proof._local(path) and os.path.samestat(path.stat(), identity)
                        and path.read_bytes() == files[path.name]):
                    path.unlink()
            raise
        _verify(folder, files)
        result = proof.scan(vault, request).get(key)
        if not result or result["path"] != rel:
            raise ValueError("登记后未能核实本次归档，请按编号核查")
        return result
