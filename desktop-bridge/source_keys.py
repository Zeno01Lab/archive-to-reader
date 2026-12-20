"""Conservative offline identities for ordinary shares. Never resolve short links.

The key may contain private query parameters. Keep it local and out of logs.
Compare both key and fingerprint, and only when both submissions are eligible.
"""
import hashlib
import re


# Captions and multi-link shares need routing even when unsafe to deduplicate.
# Require an actual host. Do not route by name, embedded redirect or userinfo.
_XHS_LINK = re.compile(
    r"(?<![a-z0-9+./?&#=%_@\\-])https?://(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)*"
    r"(?:xhslink\.(?:cn|com)|xiaohongshu\.com)/",
    re.I | re.ASCII,
)


def has_xhs_link(text: str) -> bool:
    return bool(_XHS_LINK.search(text))


# Restrict recognition to individual items on known hosts. Keep the original
# spelling, scheme, path, query order, escaping, repeated keys and fragment.
_URL = re.compile(
    r"https?://(?P<host>[a-z0-9.-]+)(?P<path>/[a-z0-9_./~-]+)"
    r"(?:\?(?P<query>[a-z0-9_./~%&=+:,@$!?;-]*))?(?P<fragment>#[a-z0-9_./~%&=+:,@$!?;#-]*)?",
    re.I | re.ASCII,
)
_ITEMS = (
    ("rednote", r"(?:www\.)?xhslink\.(?:cn|com)", r"/(?:[ao]/)?[\w-]+/?"),
    ("rednote", r"(?:www\.)?xiaohongshu\.com", r"/(?:explore|discovery/item)/[\w-]+/?"),
    ("zhihu", r"(?:www\.)?zhihu\.com", r"/(?:question/\d+(?:/answer/\d+)?|answer/\d+|pin/\d+)/?"),
    ("zhihu", r"zhuanlan\.zhihu\.com", r"/p/\d+/?"),
    ("zhihu", r"zhi\.hu", r"/[\w-]+/?"),
    ("wechat", r"mp\.weixin\.qq\.com", r"/s(?:/[\w-]+)?"),
    ("douyin", r"v\.douyin\.com", r"/[\w-]+/?"),
    ("douyin", r"(?:www\.)?douyin\.com", r"/(?:video|note)/\d+/?"),
    ("bili", r"b23\.tv", r"/[\w-]+/?"),
    ("bili", r"(?:www\.|m\.)?bilibili\.com", r"/(?:video/(?:BV\w+|av\d+)|read/cv\d+)/?"),
    ("youtube", r"youtu\.be", r"/[\w-]+/?"),
    ("youtube", r"(?:www\.|m\.)?youtube\.com", r"/(?:watch|shorts/[\w-]+/?)"),
    ("arxiv", r"(?:www\.)?arxiv\.org", r"/(?:abs|pdf)/(?:\d{4}\.\d{4,5}|[a-z.-]+/\d{7})(?:v[1-9]\d*)?(?:\.pdf)?"),
    ("github", r"github\.com", r"/[\w.-]+/[\w.-]+(?:/(?:blob|tree|commit)/[\w.-]+(?:/[\w./~-]+)?)?/?"),
)
_TRACKING = {"utm_source", "utm_medium", "utm_campaign", "utm_content", "utm_term"}
_EXTRA = {"bili": {"spm_id_from", "share_source"}, "youtube": {"si"}}
_SIMPLE = {"rednote": {"xsec_token", "xsec_source"}, "zhihu": set(),
           "wechat": {"__biz", "mid", "idx", "sn", "chksm"}}
_SINGLE = re.compile(r"论文|视频|分析|总结|研究|文献|综述|实验|\b(?:paper|research|video|arxiv)\b", re.I)
_REQUEST = re.compile(
    r"[\r\n\\]|(?<![申邀])请|帮我|帮忙|补读|补看|补全|补充|重读|重跑|重新|强制|复查|重试|核查|"
    r"变更|改动|更正|变化|更新|刷新|重做|再看|再读|评论|归档|整理|对比|翻译|重点|只看|不要|这次|"
    r"附件|快照|\.private|file:|www\.|[a-z]:/[a-z0-9]|"
    r"^(?:总结|分析)(?:一下|这|此|\s|$)|"
    r"\b(?:force|refresh|retry|again|re-?read|update|redo|please|comment|summarize|ocr)\b", re.I)


def _plain_share(site, before, after):
    """Allow a bare link or a short, recognizable app-generated wrapper."""
    before, after = before.strip(), after.strip()
    if not before and not after:
        return True
    if len(before) > 300 or len(after) > 100 or _REQUEST.search(before) or _REQUEST.search(after):
        return False
    if site == "rednote":
        # The app varies its short Chinese invitation. Keep it in the digest.
        if "【小红书】" in after:
            return bool(len(after) <= 38 and not _SINGLE.search(after)
                        and re.fullmatch(r"[。]?[\u4e00-\u9fff，、 ,]*【小红书】(?:App)?"
                                         r"[\u4e00-\u9fff，、 ,]*[。！~～….!]*", after, re.I))
        return bool(re.fullmatch(
            r"[，,。]?\s*(?:复制(?:后|本条信息[，,]?)?打开小红书(?:App)?"
            r"(?:查看(?:笔记|精彩内容|全文))?|Copy (?:the (?:link|text) )?and open "
            r"(?:Rednote|Xiaohongshu|RED)(?: to (?:view|see) the (?:full )?(?:post|note))?)[.!！。]?",
            after, re.I))
    if site == "douyin":
        return bool(re.fullmatch(r"(?:[\d.]+\s+)?复制打开抖音[，,]看看【.+】.*", before)
                    and (not after or re.fullmatch(r"[\w@./: -]+", after, re.ASCII) and ":/" in after))
    if site in ("zhihu", "bili"):
        name = "知乎" if site == "zhihu" else "哔哩哔哩"
        return ((not after and before.endswith(("- " + name, "-" + name + "】")))
                or (not before and after == "- " + name))
    return False


def identify(text: str) -> dict:
    """An ineligible input retains only its exact text digest for diagnostics."""
    result = dict(key=None, fingerprint=hashlib.sha256(text.encode()).hexdigest(),
                  eligible=False, batchable=False, versioned=False)
    if len(text) > 6000 or text.count("://") != 1:
        return result
    match = _URL.search(text)
    if not match:
        return result
    host, path, query, fragment = match.groups()
    site = next((name for name, domain, pattern in _ITEMS
                 if re.fullmatch(domain, host.lower()) and re.fullmatch(pattern, path, re.ASCII)), None)
    before, after = text[:match.start()], text[match.end():]
    if not site or not _plain_share(site, before, after) or re.search(r"/\.{1,2}(?:/|$)", path):
        return result

    # Avoid parse_qs/urlencode: even seemingly equivalent encodings can change
    # signed links. Drop only explicitly listed, simple tracking fields.
    tracking = _TRACKING.union(_EXTRA.get(site, ()))
    if site == "zhihu" and re.fullmatch(r"/(?:question/\d+/answer/\d+|p/\d+)/?", path):
        tracking.update(("share_code", "utm_psn"))
    fields = [] if query is None else query.split("&")
    kept, names = [], set()
    for field in fields:
        name, _, value = field.partition("=")
        if name in tracking and re.fullmatch(r"[\w.~+%-]+", value, re.ASCII):
            continue
        kept.append(field)
        if value:
            names.add(name)
    if ((path == "/s" and site == "wechat" and not {"__biz", "mid", "idx", "sn"} <= names)
            or (path == "/watch" and "v" not in names)):
        return result
    key = match.group()
    if len(kept) != len(fields):
        key = key.partition("?")[0] + ("?" + "&".join(kept) if kept else "") + (fragment or "")
    simple = (site in _SIMPLE and not _SINGLE.search(before)
              and len(names) == len(kept) and names <= _SIMPLE[site]
              and (not fragment or site == "wechat" and fragment == "#wechat_redirect"))
    pinned = ((site == "arxiv" and re.search(r"v[1-9]\d*(?:\.pdf)?$", path)
               and (not fragment or re.fullmatch(r"#page=[1-9]\d*", fragment)))
              or (site == "github" and (not fragment or re.fullmatch(r"#L\d+(?:-L\d+)?", fragment))
                  and re.fullmatch(r"/[^/]+/[^/]+/(?:commit/[0-9a-fA-F]{40}/?|"
                                   r"(?:blob|tree)/[0-9a-fA-F]{40}(?:/.*)?)", path)))
    result.update(key=key, fingerprint=hashlib.sha256((before + key + after).encode()).hexdigest(),
                  eligible=True, batchable=simple, versioned=bool(pinned and not kept))
    return result
