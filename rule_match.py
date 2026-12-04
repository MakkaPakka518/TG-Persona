# -*- coding: utf-8 -*-
"""「规则」页关键词匹配。

普通关键词按 ASCII 词边界匹配，并跳过链接、域名和 @用户名片段；
中文关键词仍按短语匹配。正则模式保持用户写的表达式不变。
"""
import re

# 链接/域名/@用户名整体视为一个片段；关键词落在这些片段里不算命中，
# 避免规则里的 epx 误吃 xxx.com/hd...epx... 或 @epx_bot。
URL_SPAN_RE = re.compile(
    r"""(?ix)
    (?:https?://|tg://|www\.)[^\s<>"']+
    |(?<![\w@])(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,}(?:/[^\s<>"']*)?
    |(?<![\w])@[a-z0-9_]{3,}
    """)
ASCII_KW = re.compile(r"^[\x00-\x7f]+$")
KW_EDGE = r"A-Za-z0-9_@./?&=#%+\-"


def url_spans(text):
    return [(m.start(), m.end()) for m in URL_SPAN_RE.finditer(str(text or ""))]


def keyword_hit(keyword, text, spans=None):
    """单词按 ASCII 词边界匹配；中文仍按短语匹配；链接片段内的命中忽略。"""
    kw = str(keyword or "").strip()
    if not kw:
        return False
    if ASCII_KW.match(kw):
        pattern = r"(?<![" + KW_EDGE + r"])" + re.escape(kw) + r"(?![" + KW_EDGE + r"])"
    else:
        pattern = re.escape(kw)
    spans = url_spans(text) if spans is None else spans
    for match in re.finditer(pattern, str(text or ""), re.I):
        if not any(start <= match.start() < end for start, end in spans):
            return True
    return False


def match_rule(rule, text):
    if not text:
        return False
    kws = rule["keywords"]
    if rule["regex"]:
        try:
            return re.search(kws, text, re.I) is not None
        except re.error:
            return False
    spans = url_spans(text)
    return any(keyword_hit(k, text, spans)
               for k in re.split(r"[,，]", kws or "") if k.strip())
