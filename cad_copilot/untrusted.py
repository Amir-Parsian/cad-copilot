"""Neutralise document-controlled text before it reaches the model.

Labels, descriptions, property values and file names come from CAD files the user opens, which
may have been written by anyone. They are shown to the model as data only: on one line, without
control characters, short, and unable to close or open the ``<freecad_context>`` block.
"""

from __future__ import annotations

import json
import unicodedata
from typing import Any

DEFAULT_LIMIT = 80


def _one_line(text: Any, limit: int) -> str:
    text = "" if text is None else str(text)
    # control/format characters (incl. newlines, bidi overrides) and line/paragraph separators
    text = "".join(" " if unicodedata.category(ch)[0] == "C" or unicodedata.category(ch) in ("Zl", "Zp") else ch
                   for ch in text)
    text = " ".join(text.split())
    if limit > 0 and len(text) > limit:
        text = text[:max(1, limit - 3)].rstrip() + "..."
    return text


def clean(text: Any, limit: int = DEFAULT_LIMIT) -> str:
    """Document text as one short line that cannot open or close a tag ('<' and '>' become '‹' '›')."""
    return _one_line(text, limit).replace("<", "‹").replace(">", "›")


def quote(text: Any, limit: int = DEFAULT_LIMIT) -> str:
    """Document text as a short one-line JSON string literal, with '<' and '>' escaped."""
    literal = json.dumps(_one_line(text, limit), ensure_ascii=False)
    return literal.replace("<", "\\u003c").replace(">", "\\u003e")
