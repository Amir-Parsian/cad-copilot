"""Markdown -> HTML for the chat transcript (Qt rich-text subset).

The same rules as the web app's renderer (``web/static/markdown.js``): paragraphs (a single newline
is a line break), ATX and setext headings, fenced code blocks, block quotes, rules, tables and lists.
Lists keep their numbers (``<ol start>``; a list interrupted by a code block continues with the right
number), allow blank lines between items, nest by indentation and hold paragraphs and code blocks.
Inline: code spans, bold, italics, strike-through, links and bare web addresses, backslash escapes.
Everything is HTML-escaped first.

Preformatted blocks use ``white-space:pre-wrap`` so a long line wraps inside the
narrow dock instead of widening the whole transcript.
"""

from __future__ import annotations

import html
import json
import re
from typing import Any, List, Optional, Tuple

_PH = "\x00"
_SAFE_URL = re.compile(r"^(https?://|mailto:)", re.I)
_CODE_SPAN = re.compile(r"(`+)([^`]|[^`][\s\S]*?[^`])\1(?!`)")
_ESCAPE = re.compile(r"\\([!\"#$%&'()*+,\-./:;<=>?@\[\\\]^_`{|}~])")
_LINK = re.compile(r"!?\[([^\]]*)\]\(\s*<?((?:[^()\s<>]|\([^()\s]*\))+)>?(?:\s+\"[^\"]*\")?\s*\)")
_AUTOLINK = re.compile(r"<((?:https?://|mailto:)[^\s<>]+)>", re.I)
_BARE_URL = re.compile(r"\bhttps?://[^\s<>\"\x00]+", re.I)
_EMPHASIS = [
    (re.compile(r"\*\*\*(?=\S)([\s\S]*?\S)\*\*\*"), r"<b><i>\1</i></b>"),
    (re.compile(r"\*\*(?=\S)([\s\S]*?\S)\*\*"), r"<b>\1</b>"),
    (re.compile(r"(^|[^\w])__(?=\S)([\s\S]*?\S)__(?!\w)"), r"\1<b>\2</b>"),
    (re.compile(r"(^|[^*\w])\*(?=[^\s*])([\s\S]*?[^\s*])\*(?![*\w])"), r"\1<i>\2</i>"),
    (re.compile(r"(^|[^\w])_(?=[^\s_])([\s\S]*?[^\s_])_(?!\w)"), r"\1<i>\2</i>"),
    (re.compile(r"~~(?=\S)([\s\S]*?\S)~~"), r"<s>\1</s>"),
]

_FENCE = re.compile(r"^( {0,3})(`{3,}|~{3,})\s*([^`\s]*)[^`]*$")
_FENCE_CLOSE = re.compile(r"^\s*(`{3,}|~{3,})[ \t]*$")
_HEADING = re.compile(r"^ {0,3}(#{1,6})(?:[ \t]+(.*?))?(?:[ \t]+#+)?[ \t]*$")
_RULE = re.compile(r"^ {0,3}([-*_])(?:[ \t]*\1){2,}[ \t]*$")
_QUOTE = re.compile(r"^ {0,3}> ?(.*)$")
_ITEM = re.compile(r"^(\s*)([-*+]|(\d{1,9})([.)]))(?:([ \t]+)(.*)|[ \t]*)$")
_SETEXT = re.compile(r"^ {0,3}(=+|-+)[ \t]*$")
_TABLE_SEP = re.compile(r"^\s*\|?\s*:?-+:?\s*(\|\s*:?-+:?\s*)*\|?\s*$")


def _esc(text: str) -> str:
    return html.escape(text, quote=True)


def _emphasis(text: str) -> str:
    for pattern, repl in _EMPHASIS:
        text = pattern.sub(repl, text)
    return text


def inline(text: str, code_bg: str) -> str:
    stash: List[str] = []

    def keep(markup: str) -> str:
        stash.append(markup)
        return "%s%d%s" % (_PH, len(stash) - 1, _PH)

    def code(m) -> str:
        c = m.group(2).replace("\n", " ")
        if re.match(r"^ .*[^ ].* $", c):
            c = c[1:-1]
        return keep('<code style="background-color:%s;">%s</code>' % (code_bg, _esc(c)))

    def anchor(url: str, label: str) -> str:
        return '<a href="%s">%s</a>' % (_esc(url), label)

    def md_link(m) -> str:
        if not _SAFE_URL.match(m.group(2)):
            return m.group(0)
        return keep(anchor(m.group(2), _emphasis(_esc(m.group(1) or m.group(2)))))

    def bare(m) -> str:
        found = url = m.group(0)
        while url:  # punctuation at the end belongs to the sentence; ")" only closes a "(" in the address
            c = url[-1]
            if c in ".,:;!?'*_]" or (c == ")" and url.count("(") < url.count(")")):
                url = url[:-1]
            else:
                break
        return keep(anchor(url, _esc(url))) + found[len(url):]

    s = text.replace(_PH, "")
    s = _CODE_SPAN.sub(code, s)
    s = _ESCAPE.sub(lambda m: keep(_esc(m.group(1))), s)
    s = _LINK.sub(md_link, s)
    s = _AUTOLINK.sub(lambda m: keep(anchor(m.group(1), _esc(m.group(1)))), s)
    s = _BARE_URL.sub(bare, s)
    s = _emphasis(_esc(s))
    for _ in range(2):  # a link's label can hold code spans
        s = re.sub("\x00(\\d+)\x00", lambda m: stash[int(m.group(1))], s)
    return s


def _blank(line: str) -> bool:
    return not line.strip()


def _indent(line: str) -> int:
    lead = line[: len(line) - len(line.lstrip(" \t"))]
    return len(lead.replace("\t", "    "))


def _strip_indent(line: str, n: int) -> str:
    i = col = 0
    while i < len(line) and col < n and line[i] in " \t":
        col += 4 - (col % 4) if line[i] == "\t" else 1
        i += 1
    return line[i:]


class _Item:
    def __init__(self, indent: int, ordered: bool, start: int, offset: int, text: str) -> None:
        self.indent, self.ordered, self.start, self.offset, self.text = indent, ordered, start, offset, text


def _parse_item(line: str) -> Optional[_Item]:
    m = _ITEM.match(line)
    if not m:
        return None
    indent = _indent(m.group(1))
    ordered = m.group(3) is not None
    gap = len(m.group(5).replace("\t", "    ")) if m.group(5) else 1
    offset = indent + len(m.group(2)) + (1 if gap > 4 else gap)
    text = "" if m.group(6) is None else (" " * (gap - 1) if gap > 4 else "") + m.group(6)
    return _Item(indent, ordered, int(m.group(3)) if ordered else 1, offset, text)


def _starts_block(line: str) -> bool:
    return bool(_FENCE.match(line) or _HEADING.match(line) or _RULE.match(line) or _QUOTE.match(line)
                or _parse_item(line))


def _is_table_start(lines: List[str], i: int) -> bool:
    if "|" not in lines[i] or i + 1 >= len(lines):
        return False
    sep = lines[i + 1]
    return bool(_TABLE_SEP.match(sep)) and "-" in sep and ("|" in sep or lines[i].strip().startswith("|"))


def _split_row(line: str) -> List[str]:
    s = line.strip()
    if s.startswith("|"):
        s = s[1:]
    if s.endswith("|") and not s.endswith("\\|"):
        s = s[:-1]
    cells, cur, ticks, i = [], "", False, 0
    while i < len(s):
        c = s[i]
        if c == "\\" and s[i + 1:i + 2] == "|":
            cur += "|"
            i += 2
            continue
        if c == "`":
            ticks = not ticks
        if c == "|" and not ticks:
            cells.append(cur)
            cur = ""
        else:
            cur += c
        i += 1
    cells.append(cur)
    return [c.strip() for c in cells]


class _Renderer:
    def __init__(self, code_bg: str) -> None:
        self.code_bg = code_bg

    def inline(self, text: str) -> str:
        return inline(text, self.code_bg)

    def table(self, lines: List[str], i: int, out: List[str]) -> int:
        head = _split_row(lines[i])
        align = []
        for c in _split_row(lines[i + 1]):
            left, right = c.startswith(":"), c.endswith(":")
            align.append("center" if left and right else "right" if right else "left" if left else "")

        def cell(tag: str, text: str, k: int) -> str:
            a = ' align="%s"' % align[k] if k < len(align) and align[k] else ""
            return "<%s%s>%s</%s>" % (tag, a, self.inline(text or ""), tag)

        j = i + 2
        rows = []
        while j < len(lines) and not _blank(lines[j]) and "|" in lines[j] and not _starts_block(lines[j]):
            rows.append(_split_row(lines[j]))
            j += 1
        body = "".join("<tr>%s</tr>" % "".join(cell("td", r[k] if k < len(r) else "", k) for k in range(len(head)))
                       for r in rows)
        out.append('<table border="1" cellspacing="0" cellpadding="3"><tr>%s</tr>%s</table>'
                   % ("".join(cell("th", c, k) for k, c in enumerate(head)), body))
        return j

    @staticmethod
    def take_fence(lines: List[str], i: int, opener: str, target: List[str], strip: int) -> int:
        f = _FENCE.match(opener)
        if not f:
            return i
        while i < len(lines):
            target.append(_strip_indent(lines[i], strip))
            close = _FENCE_CLOSE.match(lines[i])
            i += 1
            if close and close.group(1)[0] == f.group(2)[0] and len(close.group(1)) >= len(f.group(2)):
                break
        return i

    def list(self, lines: List[str], i: int, out: List[str], first: _Item) -> int:
        items: List[Tuple[int, List[str], int]] = []  # (offset, lines, start)
        loose = gap = False
        while i < len(lines):
            line = lines[i]
            if _blank(line):
                if items:
                    items[-1][1].append("")
                gap = True
                i += 1
                continue
            it = _parse_item(line)
            ind = _indent(line)
            if (it is not None and it.ordered == first.ordered and it.indent <= first.indent + 3
                    and (not items or it.indent < items[-1][0])):
                if items and gap:
                    loose = True
                items.append((it.offset, [it.text], it.start))
                gap = False
                i = self.take_fence(lines, i + 1, it.text, items[-1][1], it.offset)
                continue
            offset, cur, _ = items[-1]
            if ind >= offset or (ind > first.indent and (it is not None or _FENCE.match(line))):
                if gap and it is None:
                    loose = True
                strip = min(ind, offset)
                content = _strip_indent(line, strip)
                cur.append(content)
                gap = False
                i = self.take_fence(lines, i + 1, content, cur, strip)
                continue
            if (not gap and not _starts_block(line) and not _is_table_start(lines, i)
                    and not re.match(r"^\s*(`{3,}|~{3,})", cur[-1])):
                cur.append(line.strip())
                i += 1
                continue
            break
        for _, cur, _ in items:
            while cur and _blank(cur[-1]):
                cur.pop()
        tag = "ol" if first.ordered else "ul"
        start = ' start="%d"' % items[0][2] if first.ordered and items[0][2] != 1 else ""
        out.append("<%s%s>" % (tag, start))
        for _, cur, _ in items:
            out.append("<li>%s</li>" % self.blocks(cur, not loose))
        out.append("</%s>" % tag)
        return i

    def blocks(self, lines: List[str], tight: bool = False) -> str:
        out: List[str] = []
        para: List[str] = []

        def flush() -> None:
            if para:
                text = "<br>".join(self.inline(p.strip()) for p in para)
                out.append(text if tight else "<p>%s</p>" % text)
                del para[:]

        i = 0
        while i < len(lines):
            line = lines[i]
            if _blank(line):
                flush()
                i += 1
                continue
            fence = _FENCE.match(line)
            if fence:
                flush()
                pad, mark = len(fence.group(1)), fence.group(2)
                code = []
                i += 1
                while i < len(lines):
                    close = re.match(r"^ {0,3}(`{3,}|~{3,})[ \t]*$", lines[i])
                    if close and close.group(1)[0] == mark[0] and len(close.group(1)) >= len(mark):
                        i += 1
                        break
                    code.append(_strip_indent(lines[i], pad))
                    i += 1
                out.append('<pre style="background-color:%s; padding:4px; white-space:pre-wrap;">%s</pre>'
                           % (self.code_bg, html.escape("\n".join(code), quote=False)))
                continue
            if len(para) == 1 and _SETEXT.match(line):
                level = 3 if line.strip()[0] == "=" else 4
                out.append("<h%d>%s</h%d>" % (level, self.inline(para[0].strip()), level))
                del para[:]
                i += 1
                continue
            m = _HEADING.match(line)
            if m:
                flush()
                level = min(len(m.group(1)) + 2, 6)
                out.append("<h%d>%s</h%d>" % (level, self.inline(m.group(2) or ""), level))
                i += 1
                continue
            if _RULE.match(line):
                flush()
                out.append("<hr>")
                i += 1
                continue
            if _QUOTE.match(line):
                flush()
                inner: List[str] = []
                while i < len(lines):
                    q = _QUOTE.match(lines[i])
                    if q:
                        inner.append(q.group(1))
                    elif (not _blank(lines[i]) and inner and not _blank(inner[-1])
                          and not _starts_block(lines[i])):
                        inner.append(lines[i])
                    else:
                        break
                    i += 1
                out.append("<blockquote>%s</blockquote>" % self.blocks(inner))
                continue
            if _is_table_start(lines, i):
                flush()
                i = self.table(lines, i, out)
                continue
            it = _parse_item(line)
            if it is not None and not (para and it.text == ""):
                flush()
                i = self.list(lines, i, out, it)
                continue
            para.append(line)
            i += 1
        flush()
        return ("" if tight else "\n").join(out)


def markdown_to_html(md: str, code_bg: str = "#f0f0f0") -> str:
    lines = (md or "").replace("\r\n", "\n").replace("\r", "\n").split("\n")
    return _Renderer(code_bg).blocks(lines)


def format_tool_text(data: Any, limit: int = 6000) -> str:
    """Readable text for a tool call's arguments or result in the transcript.

    Tool results arrive as one-line JSON; it is re-indented so each key gets its
    own short line. Text that is not JSON is kept as is. Anything longer than
    ``limit`` characters is cut, with a note saying how much was left out.
    """
    if isinstance(data, str):
        try:
            data = json.loads(data)
        except ValueError:
            return _clip(data, limit)
    return _clip(_pretty_json(data), limit)


def _pretty_json(value: Any, pad: str = "") -> str:
    """Indented JSON that keeps lists of plain values (sizes, points, names) on one line."""
    inner = pad + " "
    if isinstance(value, dict) and value:
        rows = ["%s%s: %s" % (inner, json.dumps(str(k), ensure_ascii=False), _pretty_json(v, inner))
                for k, v in value.items()]
        return "{\n%s\n%s}" % (",\n".join(rows), pad)
    if isinstance(value, list) and any(isinstance(v, (dict, list)) and v for v in value):
        return "[\n%s\n%s]" % (",\n".join(inner + _pretty_json(v, inner) for v in value), pad)
    return json.dumps(value, ensure_ascii=False, default=str)


def _clip(text: str, limit: int) -> str:
    if len(text) <= limit:
        return text
    return text[:limit] + "\n… (%d more characters)" % (len(text) - limit)
