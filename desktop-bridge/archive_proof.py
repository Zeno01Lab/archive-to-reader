"""Offline evidence from indexed Markdown files. A queue receipt is never evidence.

New source notes use single-line front matter fields phone_delivery_id,
source_url, kind: source, coverage: full|partial, scope (actual read extent),
transfer (relative Markdown path, or "low" with a reason in the body).
The caller separately checks pairing, input identity and version before reuse.
"""
from __future__ import annotations

from functools import lru_cache
from hashlib import sha256
import os
from pathlib import Path
import posixpath
import re
import stat
from urllib.parse import parse_qsl, unquote, urlsplit

from source_keys import identify


_UUID = re.compile(r"(?<![a-z0-9-])[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12}(?![a-z0-9-])", re.I)
_LINK = re.compile(r"(?<!!)\[[^\]\r\n]{0,300}\]\(<?([^()<>\r\n]{1,512}?\.md)(?:#[^)>\r\n]*)?>?\)", re.I)
_URL = re.compile(r"https?://[^\s<>\x60\"'\]\)。，、；！？【】（）「」]+", re.I)
_EXAMPLE = re.compile(r"(?ms)^ {0,3}(```|~~~).*?(?:^ {0,3}\1[^\n]*$|\Z)|<!--.*?(?:-->|\Z)")
_OTHER = re.compile(r"模板|示例|测试投递|投递测试|手机桥接|投递验收|剪报夹维护|投递工程|工程记录|研究迁移|研究构想|brainstorm|template", re.I)
_BRIDGE_ADMIN = re.compile(r"(?:phone|mobile|codex)[-_\s]*bridge|测试|验收|维护|投递|调试|"
                           r"(?<![a-z])(?:test|fixture|demo)(?![a-z])|bridge(?:test|fixture|demo)", re.I)
_LIMITED = re.compile(
    r"部分|仅|抽样|抽读|选读|只读|只看|未|无法|不完整|不确定|尚缺|缺图|缺页|缺失|待补|失败|登录|截断|"
    r"受限|被拦截|需要?(?:验证|认证|解锁)|验证码|总数不明|只(?:有|拿到|见|显示)|正文预览|"
    r"待核(?:对|实|读|听)|(?:还|仍)需核(?:读|对|看|听)|加载中|没(?:看|读|听|打开)|缺少(?:声音|音轨|图片|附件|页面)|"
    r"打不开|不代表全部|没有(?:通读|重新通读|读|听|看完|核读|核听|.{0,6}全文)|partial|unknown|incomplete", re.I)
_SCOPE = re.compile(r"已读|通读|读完|核读了|全文|正文.{0,8}已|逐[图页]|仅读|未读|抽样|只读|读取范围[：:]")
_MATERIAL = re.compile(r"读|文|图|页|贴|帖|视频|音频|字幕|时长|评论|附件|标题|摘要|代码|文件|仓库|章节|PDF|text|page|article|image|video", re.I)
_SKIP = ("99_附件", "90_规范", "attachments", "templates")
_XHS_POST = re.compile(r"https?://(?:www\.)?xiaohongshu\.com/(?:explore|discovery/item)/"
                       r"([a-f0-9]{24})/?(?:[?#].*)?")
_SHARE_PATH = re.compile(
    r"https?://(?:(?:www\.)?xhslink\.(?:cn|com)/(?:[ao]/)?|"
    r"(?:(?:www|m)\.)?xiaohongshu\.com/(?:explore|discovery/item|user/profile)/)"
    r"[\w-]+/?", re.I | re.ASCII)
_SHARE_FIELDS = {"xsec_token", "xsec_source", "share_id", "share_channel", "shareRedId",
                 "app_platform", "app_version", "apptime", "author_share", "share_from_user_hidden",
                 "ignoreEngage", "type", "xhsshare", "appuid", "track_code"}


def _relative(link, base=""):
    """Only local Markdown links. Reject drive, UNC and escaping paths before I/O."""
    link = unquote(link)
    if ":" in link or "\\" in link or link.startswith("/") or any(ord(c) < 32 for c in link):
        return None
    path = posixpath.normpath(posixpath.join(base, link))
    if (not path.lower().endswith(".md") or path.startswith("../")
            or path.split("/")[0] in _SKIP
            or any(p.startswith(".") or p.endswith((" ", ".")) for p in path.split("/"))):
        return None
    return path


def _links(text, base=""):
    return {p for name in _LINK.findall(text) if (p := _relative(name, base))}


def _local(path):
    # lstat also identifies Windows junctions. Do not follow index targets outside the vault.
    info = path.lstat()
    return not (stat.S_ISLNK(info.st_mode) or
                getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT)


def _inside(vault, name):
    path = vault
    for part in Path(name).parts:
        path = path / part
        if not _local(path):
            return False
    return True


@lru_cache(maxsize=4)
def _index(readme, stamp):
    groups = {}
    for name in _links(_EXAMPLE.sub("", readme.read_text(encoding="utf-8-sig"))):
        folder, _, leaf = name.rpartition("/")
        if leaf.lower() != "readme.md":
            groups.setdefault(folder, set()).add(leaf)
    return groups


@lru_cache(maxsize=8192)
def _ids(path, stamp):
    # Keep only candidate UUIDs in memory, never the source text or URLs.
    with path.open("rb") as stream:
        lead = stream.read(16384).decode("utf-8", errors="ignore")
    return frozenset(i.lower() for i in _UUID.findall(lead))


def _candidates(vault, groups, wanted):
    for folder, names in groups.items():
        try:
            if not _inside(vault, folder):
                continue
            # One directory listing avoids a stat per file on Windows.
            with os.scandir(vault / folder) as entries:
                for entry in entries:
                    if entry.name not in names:
                        continue
                    try:
                        info = entry.stat(follow_symlinks=False)
                        if not stat.S_ISREG(info.st_mode) or info.st_size > 4_000_000:
                            continue
                        path = Path(entry.path)
                        if _ids(path, (info.st_mtime_ns, info.st_size)) & wanted:
                            yield path.relative_to(vault).as_posix()
                    except OSError:
                        continue
        except OSError:
            continue


def _note(vault, name):
    path = vault / name
    try:
        if not _inside(vault, name) or not path.is_file() or path.stat().st_size > 4_000_000:
            return {}, ""
        body = path.read_text(encoding="utf-8-sig")
    except (OSError, UnicodeError):
        return {}, ""
    meta = {}
    if body.startswith("---\n"):
        header, sep, body = body[4:].partition("\n---\n")
        if not sep:
            return {}, ""
        for key, value in re.findall(r"^([a-z_][a-z_0-9]*):[ \t]*(.*)$", header, re.M):
            if key in meta:
                return {}, ""
            meta[key] = value.strip().strip("\"'")
    body = _EXAMPLE.sub("", body)
    return meta, re.sub(r"(?m)^\s*>.*$", "", body).strip()


def _delivery(meta, lead):
    declared = {meta[k].lower() for k in ("phone_delivery_id", "delivery_id", "phone_delivery") if k in meta}
    for match in _UUID.finditer(lead):
        prefix = re.split(r"[。\n]", lead[max(0, match.start() - 50):match.start()])[-1]
        if (re.search(r"手机投递(?:编号|ID)?[为是：:\s*`]*$", prefix, re.I)
                and not re.search(r"示例|历史|上次|此前|之前|引用|测试|其他|旧|工程", prefix)):
            declared.add(match.group().lower())
    return next(iter(declared)) if len(declared) == 1 else None


def _substantial(body):
    text = re.sub(r"(?m)^\s*#.*$|^.*(?:投递编号|读取范围[：:]).*$", "", body)
    text = _UUID.sub("", _URL.sub("", _LINK.sub("", text)))
    words = re.sub(r"[\W\d_]", "", text)
    return len(words) >= 70 and len(set(words)) >= 18


def _transfer(vault, name, meta, body, indexed):
    target = meta.get("transfer")
    if target == "low":
        return bool(re.search(r"(?:低相关|相关性低|关联度低|关联较弱|缺乏直接关联)[^\n]{10,}", body))
    base = posixpath.dirname(name)
    links = _links(body, base) & indexed - {name}
    if target:
        links &= {_relative(target, base)}
    for other in sorted(links):
        info, idea = _note(vault, other)
        label = info.get("type", "") + info.get("kind", "") + other + idea[:100]
        if (re.search("迁移|构想|brainstorm|transfer|研究关联", label, re.I)
                and name in _links(idea, posixpath.dirname(other)) and _substantial(idea)):
            return True
    return False


def _scope(meta, lead):
    detail = meta.get("scope") or meta.get("reading_scope")
    coverage = meta.get("coverage", "")
    if not detail and coverage not in ("full", "partial"):
        detail = coverage
    if not detail:
        detail = next((s.strip(" -*") for s in re.split(r"[。\n]", lead)
                       if _SCOPE.search(s) and not s.startswith("#") and "用户目标" not in s), "")
    # Never pass URLs, request IDs or pasted credentials through as status text.
    if (not _MATERIAL.search(detail)
            or re.search(r"://|@|token|password|secret|Bearer|密钥|凭据|[a-z0-9_-]{18,}", detail, re.I)):
        return ""
    return detail


def _known_share_fields(url):
    if "#" in url:
        return False
    if "?" not in url:
        return True
    fields = parse_qsl(urlsplit(url).query, keep_blank_values=True)
    return bool(fields) and all(k in _SHARE_FIELDS for k, _ in fields)


def _source_match(meta, lead, urls):
    """Distinguish exact matches from redacted XHS post references."""
    declared = meta.get("source_url") or meta.get("source")
    sources = [declared] if declared else _URL.findall(lead)
    keys = {identify(url)["key"] or url for url in urls}
    if any((identify(url)["key"] or url) in keys for url in sources):
        return "exact"
    # A public post ID can corroborate an archive even with the access token
    # stripped. This weaker match cannot authorize skipping a new submission.
    ids = {m.group(1) for url in sources if (m := _XHS_POST.fullmatch(url)) and _known_share_fields(url)}
    if not declared:
        ids.add(meta.get("source_id", "").removeprefix("xhs:"))
    if any((m := _XHS_POST.fullmatch(url)) and m.group(1) in ids and _known_share_fields(url)
           for url in urls):
        return "post"
    # Fixed-thread notes strip access and tracking fields. Require the exact
    # same locator and reject unrelated parameters. Never enable reuse here.
    if declared and _SHARE_PATH.fullmatch(declared):
        for url in urls:
            if url.partition("?")[0] == declared and "?" in url and _known_share_fields(url):
                return "redacted"
    return None


# Only exempt an entire optional-work clause. A gap elsewhere still wins.
_OPTIONAL = re.compile(
    r"(?:网址|原链|链接)仅作来源标识|未(?:实际)?(?:运行|执行|复现|实测)\s*"
    r"(?:模型|工具|代码|脚本|软件|实验|仿真)|"
    r"未运行\s*(?!(?:OCR|ASR|STT|VAD|TTS|PDF)\b)[A-Z]{2,8}|"
    r"未访问(?:私人|私有)工作台(?:或运行模型)?|未取得原始(?:仿真|实验|测量)数据|"
    r"(?:公开页|页面)未显示评论正文|(?:帖内|原帖)?未见(?:站内)?(?:附件|文档|音视频|音频|视频)")
_COUNT = re.compile(r"(\d{1,6})\s*[/／]\s*(\d{1,6})")
_MEDIA_TIME = re.compile(r"(?:音频|视频|口播|录音)\s*(?:实听|核听|实看)?\s*" + _COUNT.pattern + r"\s*秒")
# Standalone read counts can contradict metadata. A figure caption such as
# "配图 1/3 是封面" is an ordinal, not a claim to have read one of three.
_MEDIA_COUNT = re.compile(r"(?:配图|图片|图集|附件页数|文档页数)\s*(?:核读|实读|OCR)?\s*[：:]?\s*"
                          + _COUNT.pattern + r"\s*(?:张|页)?(?=$|[。；;]|[，,]\s*(?:另有|缺|尚|未|还有))")
_READ_SIGNAL = re.compile(r"(?:已读|核读|核对|读完|通读|读到|实读|读全|已听|实听|核听|逐张|逐页|逐图|全文已|正文已读|已看完|已展开并读)")
_BODY_GAP = re.compile(
    r"(?:原帖|正文|图片|配图|附件|文档|音频|视频)(?:仍|均)?(?:无法(?:打开|读取|加载)|缺页|缺失|打不开)|"
    r"(?:原帖|正文|图片|配图|音频|视频|字幕|附件)(?:仍|均)?未(?:能)?(?:核读|核听|核看|看|读|听|加载|打开)|"
    r"未(?:能)?(?:核读|读|听|读取)(?:全文|正文|原文|原帖|配图|音频|视频|附件)|缺图|仅有标题|未听全")
_SCOPE_LABEL = re.compile(r"(?:读取|实读)范围(?:\*\*)?[\s：:]+\**")


def _bad_counts(counts):
    return any(int(total) == 0 or int(n) != int(total) for n, total in counts)


def _scope_gap(detail):
    detail = re.sub(r"已登录|登录成功|只读打开(?=原帖|原文|页面)", "", detail)
    for part in re.split(r"[，。；、,;]", detail):
        clause = part.strip()
        if _OPTIONAL.fullmatch(clause):
            continue
        clause = re.sub(r"(证据|数据|回测|模型)未公开在本帖$", r"\1", clause)
        # A reference to a numbered figure is not a count of gallery pages.
        if re.search(r"另核读.*(?:论文|arXiv)", clause):
            clause = re.sub(r"(?<!配)图\s*\d+/\d+\s*说明", "", clause)
        if _LIMITED.search(clause) or _bad_counts(_COUNT.findall(clause)):
            return True
    return False


def _incomplete(scope, body):
    if (re.search(r"登录|分享文案|标题|截断", scope)
            and not re.search(r"正文|全文|全部文字|完整原帖|图文|配图|图片|音频|视频|文档|页面内容", scope)):
        return True
    if (re.search(r"登录|可见|可访问|打开|可阅读", scope)
            and not (_READ_SIGNAL.search(scope) or _COUNT.search(scope))):
        return True
    if _scope_gap(scope):
        return True
    for line in body.splitlines():
        label = _SCOPE_LABEL.search(line)
        if label and _scope_gap(line[label.end():]):
            return True
        # Per-image captions do not state coverage. Explicit gaps and media durations do.
        if (_BODY_GAP.search(line) or _bad_counts(_MEDIA_TIME.findall(line))
                or _bad_counts(_MEDIA_COUNT.findall(line))):
            return True
    return False


def _proof(vault, name, indexed, requests):
    meta, body = _note(vault, name)
    lead = body[:5000]
    delivery = _delivery(meta, lead)
    title = next((s for s in lead.splitlines() if s.startswith("# ")), "")
    # A verified, local phone note may itself describe templates or example domains.
    # Keep the stricter title/filename filter for historical and manually authored notes.
    digest = meta.get("input_sha256")
    stamped = (digest and meta.get("type") == "剪报总结" and meta.get("kind") == "source"
               and delivery and meta.get("phone_delivery_id") == delivery
               and name.endswith("_"+delivery[:8]+"_Codex.md"))
    current = (meta.get("kind") == "source" and meta.get("phone_delivery_id", "").lower() == delivery
               and bool(meta.get("source_url") and meta.get("scope") and meta.get("transfer")))
    descriptor = meta.get("type", "") + meta.get("title", "") + title + name.split("/")[-1]
    if stamped:
        descriptor = re.sub(r"模板|示例|template", "", descriptor, flags=re.I)
    if "bridge" in descriptor.lower() and (not current or _BRIDGE_ADMIN.search(descriptor)):
        return None
    if (delivery not in requests or meta.get("kind", "source") != "source"
            or _OTHER.search(descriptor)
            or meta.get("synthetic") or not _substantial(body)):
        return None
    urls = _URL.findall(requests[delivery])
    if digest and digest != sha256(requests[delivery].encode("utf8")).hexdigest():
        return None
    match = _source_match(meta, lead, urls) if urls else None
    if digest and not match:
        if not urls and meta.get("source_url") == "用户直接投递":
            match = "inline"
        elif urls:
            from short_notes import public_url
            try:
                if meta.get("source_url") and meta["source_url"] == public_url(urls[0]):
                    match = "redacted"
            except ValueError:
                return None
    scope = _scope(meta, lead)
    if not match or not scope:
        return None
    coverage = meta.get("coverage", "")
    whole = (meta.get("source_coverage", "full") == "full"
             and (coverage == "full" or (not current and coverage not in {"partial", "url-only", "excerpt"}
                                         and re.search("完整|全文|全部|全篇|通读", scope))))
    complete = ((len(urls) == 1 or match == "inline") and whole and not _incomplete(scope, body)
                and _transfer(vault, name, meta, body, indexed))
    return delivery, dict(state="archived" if complete else "partial", path=name, scope=scope[:96],
                          reusable=bool(complete and current and coverage == "full" and match == "exact"))


def scan(vault: Path, requests: dict[str, str]) -> dict[str, dict]:
    """Return only corroborated source notes, keyed by the requested UUID."""
    wanted = {key.lower(): key for key in requests if _UUID.fullmatch(key)}
    if not wanted:
        return {}
    readme = vault / "README.md"
    try:
        if not _local(readme):
            return {}
        info = readme.stat()
        groups = _index(readme, (info.st_mtime_ns, info.st_size))
    except (OSError, UnicodeError):
        return {}
    indexed = {posixpath.join(folder, leaf) for folder, names in groups.items() for leaf in names}
    pending = {key: requests[value] for key, value in wanted.items()}
    found = {}
    for name in sorted(_candidates(vault, groups, pending.keys())):
        proof = _proof(vault, name, indexed, pending)
        if proof:
            delivery, result = proof
            key = wanted[delivery]
            if key in found:
                # Keep the first path stable, with the more conservative coverage.
                found[key]["reusable"] = False
                if result["state"] == "partial":
                    found[key]["state"] = "partial"
                    found[key]["scope"] = result["scope"]
                continue
            found[key] = result
    return found
