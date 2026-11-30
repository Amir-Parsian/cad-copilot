"""Tiny Markdown -> HTML converter for the chat transcript (Qt rich-text subset).

Handles fenced code blocks, headings, bullet / numbered lists, bold, italics,
inline code and links. Everything is HTML-escaped first.

Preformatted blocks use ``white-space:pre-wrap`` so a long line wraps inside the
narrow dock instead of widening the whole transcript.
"""

from __future__ import annotations

import html
import json
import re
from typing import Any, List

_INLINE_CODE = re.compile(r"`([^`]+)`")
_BOLD = re.compile(r"\*\*(.+?)\*\*")
_ITALIC = re.compile(r"(?<![\*\w])\*(?!\s)(.+?)(?<!\s)\*(?![\*\w])")
_LINK = re.compile(r"\[([^\]]+)\]\((https?://[^)\s]+)\)")
_HEADING = re.compile(r"^(#{1,4})\s+(.*)$")
_BULLET = re.compile(r"^\s*[-*+]\s+(.*)$")
_NUMBERED = re.compile(r"^\s*(\d+)[.)]\s+(.*)$")


def inline(text: str, code_bg: str) -> str:
    text = html.escape(text, quote=False)
    codes: List[str] = []

    def stash(m):
        codes.append(m.group(1))
        return "\x00%d\x00" % (len(codes) - 1)

    text = _INLINE_CODE.sub(stash, text)
    text = _LINK.sub(lambda m: '<a href="%s">%s</a>' % (m.group(2), m.group(1)), text)
    text = _BOLD.sub(r"<b>\1</b>", text)
    text = _ITALIC.sub(r"<i>\1</i>", text)
    return re.sub(
        "\x00(\\d+)\x00",
        lambda m: '<code style="background-color:%s;">%s</code>' % (code_bg, codes[int(m.group(1))]),
        text,
    )


def markdown_to_html(md: str, code_bg: str = "#f0f0f0") -> str:
    out: List[str] = []
    lines = md.replace("\r\n", "\n").split("\n")
    i = 0
    para: List[str] = []
    list_kind = None

    def flush_para():
        if para:
            out.append("<p>%s</p>" % "<br>".join(inline(p, code_bg) for p in para))
            del para[:]

    def close_list():
        nonlocal list_kind
        if list_kind:
            out.append("</%s>" % list_kind)
            list_kind = None

    while i < len(lines):
        line = lines[i]
        if line.strip().startswith("```"):
            flush_para()
            close_list()
            i += 1
            code = []
            while i < len(lines) and not lines[i].strip().startswith("```"):
                code.append(lines[i])
                i += 1
            i += 1
            out.append(
                '<pre style="background-color:%s; padding:4px; white-space:pre-wrap;">%s</pre>'
                % (code_bg, html.escape("\n".join(code), quote=False))
            )
            continue
        if not line.strip():
            flush_para()
            close_list()
            i += 1
            continue
        m = _HEADING.match(line)
        if m:
            flush_para()
            close_list()
            level = min(len(m.group(1)) + 2, 6)
            out.append("<h%d>%s</h%d>" % (level, inline(m.group(2), code_bg), level))
            i += 1
            continue
        mb, mn = _BULLET.match(line), _NUMBERED.match(line)
        if mb or mn:
            flush_para()
            kind = "ul" if mb else "ol"
            if list_kind != kind:
                close_list()
                out.append("<%s>" % kind)
                list_kind = kind
            out.append("<li>%s</li>" % inline((mb or mn).group(mb and 1 or 2), code_bg))
            i += 1
            continue
        close_list()
        para.append(line)
        i += 1
    flush_para()
    close_list()
    return "\n".join(out)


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
