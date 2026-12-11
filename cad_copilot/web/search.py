"""The search's matching and ranking (Ctrl+K), in Python for the FreeCAD add-on.

A port of the matcher in ``static/search.js``, line for line, so the add-on's search finds and orders
things as the page does: matching ignores case and accents, finds words by their start, initials
("np": New project) and typos ("chamfre"), and reports where it matched. ``tests/test_search.py`` runs
both on the same items and queries and checks that they agree.

Items are dicts like the page's: ``{id, group, title, detail?, keywords?, disabled?, searchOnly?,
always?}`` (``disabled`` is the reason it cannot run, or empty).
"""

from __future__ import annotations

import math
import re
import unicodedata
from typing import Any, Dict, List, Optional, Sequence, Tuple

PER_GROUP = 8  # matches shown per group once something is typed

_SEPARATORS = set("_-/.,:;()[]{}\"'“”‘’")
_SPACES = re.compile(r"\s+")

Ranges = List[List[int]]


def _js_round(x: float) -> int:
    """JavaScript's Math.round (halves go up)."""
    return int(math.floor(x + 0.5))


def fold(text: Any) -> str:
    """One lower-case letter per code point, accents removed, separators (and characters outside the
    Basic Multilingual Plane, such as emoji) as spaces."""
    out = []
    for ch in str(text):
        f = "".join(c for c in unicodedata.normalize("NFD", ch) if not "̀" <= c <= "ͯ").lower()
        c = f[0] if f else ch
        out.append(" " if ord(c) > 0xFFFF or c in _SEPARATORS else c)
    return "".join(out)


def _word_char(c: str) -> bool:
    return unicodedata.category(c)[0] in "LN"


class Prepared:
    """``text`` folded, and where its words start: after a separator, at a capital after a small letter
    ("PocketSketch") and at a number after a letter ("Sketch001")."""

    __slots__ = ("s", "starts")

    def __init__(self, text: Any) -> None:
        raw = str(text)
        s = fold(raw)
        starts = []
        for i, ch in enumerate(raw):
            start = _word_char(s[i]) and (
                i == 0 or not _word_char(s[i - 1])
                or (unicodedata.category(ch) == "Lu" and unicodedata.category(raw[i - 1]) == "Ll")
                or (unicodedata.category(ch)[0] == "N" and unicodedata.category(raw[i - 1])[0] == "L"))
            starts.append(bool(start))
        self.s = s
        self.starts = starts


_prepared: Dict[str, Prepared] = {}


def prepare(text: Any) -> Prepared:
    key = str(text)
    p = _prepared.get(key)
    if p is None:
        if len(_prepared) > 5000:
            _prepared.clear()
        p = _prepared[key] = Prepared(key)
    return p


def _words(p: Prepared) -> List[Tuple[str, int]]:
    out = []
    n = len(p.s)
    for i in range(n):
        if not p.starts[i]:
            continue
        j = i + 1
        while j < n and _word_char(p.s[j]) and not p.starts[j]:
            j += 1
        out.append((p.s[i:j], i))
    return out


def distance(a: str, b: str, limit: int) -> int:
    """Optimal string alignment distance, giving up above ``limit``."""
    if abs(len(a) - len(b)) > limit:
        return limit + 1
    prev2: Optional[List[int]] = None
    prev = list(range(len(b) + 1))
    for i in range(1, len(a) + 1):
        row = [i]
        best = i
        for j in range(1, len(b) + 1):
            cost = 0 if a[i - 1] == b[j - 1] else 1
            v = min(prev[j] + 1, row[j - 1] + 1, prev[j - 1] + cost)
            if prev2 is not None and i > 1 and j > 1 and a[i - 1] == b[j - 2] and a[i - 2] == b[j - 1]:
                v = min(v, prev2[j - 2] + 1)
            row.append(v)
            best = min(best, v)
        if best > limit:
            return limit + 1
        prev2 = prev
        prev = row
    return prev[len(b)]


def _subsequence(a: str, b: str) -> bool:
    j = 0
    for ch in b:
        if j >= len(a):
            break
        if ch == a[j]:
            j += 1
    return j == len(a)


def match_text(token: str, p: Prepared, loose: bool) -> Optional[Dict[str, Any]]:
    """How well ``token`` matches the prepared text: {score, ranges} or None. ``loose``: also initials
    and typos (titles and keywords; not long descriptions)."""
    text = p.s
    if not text:
        return None
    best: Optional[Dict[str, Any]] = None
    # the token as written: at the start, at a word's start, or inside a word
    i = text.find(token)
    while i >= 0:
        if i == 0:
            score = 110 if len(text) == len(token) else 100
        elif p.starts[i]:
            score = 85
        else:
            score = 50 if len(token) >= 3 else 0
        if score and (best is None or score > best["score"]):
            best = {"score": score, "ranges": [[i, i + len(token)]]}
        if score >= 85:
            break
        i = text.find(token, i + 1)
    if best is not None or not loose:
        return best
    # initials and other letters in order ("np": New project, "flt": Fillet), from a word's start
    if len(token) >= 2:
        hits: List[int] = []
        for c in token:
            last = hits[-1] if hits else -1
            at = -1
            if last >= 0 and last + 1 < len(text) and text[last + 1] == c:
                at = last + 1  # the run goes on
            else:
                # the next word starting with the letter, else (not for the first letter) the letter anywhere
                k = text.find(c, last + 1)
                while k >= 0:
                    if p.starts[k]:
                        at = k
                        break
                    k = text.find(c, k + 1)
                if at < 0 and last >= 0:
                    at = text.find(c, last + 1)
            if at < 0:
                hits = []
                break
            hits.append(at)
        if hits:
            starts = sum(1 for h in hits if p.starts[h])
            span = hits[-1] - hits[0] + 1
            if starts == len(token) or span <= len(token) * 2 + 2:
                score = max(10, _js_round(30 + 25 * (starts / len(token)) - min(20, span - len(token))))
                best = {"score": score, "ranges": [[h, h + 1] for h in hits]}
    # a typo in a word, or in the start of one ("filet", "chamfre", "countersunc"); not in shorter words
    if len(token) >= 5:
        limit = 2 if len(token) >= 8 else 1
        for word, at in _words(p):
            d = min(distance(token, word, limit),
                    distance(token, word[:len(token)], limit) if len(word) > len(token) else limit + 1)
            if d <= limit:
                score = 45 - 10 * d + (5 if _subsequence(token, word) else 0)
                if best is None or score > best["score"]:
                    best = {"score": score, "ranges": [[at, at + len(word)]]}
    return best


def tokens(query: str) -> List[str]:
    out: List[str] = []
    for t in _SPACES.split(fold(query)):
        if t and t not in out:
            out.append(t)
    return out


def merge(ranges: Ranges) -> Ranges:
    out: Ranges = []
    for r in sorted(ranges, key=lambda r: r[0]):
        if out and r[0] <= out[-1][1]:
            out[-1][1] = max(out[-1][1], r[1])
        else:
            out.append([r[0], r[1]])
    return out


def match(item: Dict[str, Any], query: Any) -> Optional[Dict[str, Any]]:
    """Score an item for a query (text or tokens): {score, title: ranges, detail: ranges} or None if a
    word of the query matches nowhere. Keywords count a little less than the title, the detail less."""
    toks = list(query) if isinstance(query, (list, tuple)) else tokens(query)
    title = prepare(item.get("title") or "")
    detail = prepare(item.get("detail") or "")
    keys = [prepare(k) for k in item.get("keywords") or []]
    total = 0.0
    title_ranges: Ranges = []
    detail_ranges: Ranges = []
    for t in toks:
        best = 0.0
        in_title = match_text(t, title, True)
        if in_title:
            best = in_title["score"]
            title_ranges.extend(in_title["ranges"])
        for k in keys:
            m = match_text(t, k, True)
            if m:
                best = max(best, m["score"] * 0.75)
        in_detail = match_text(t, detail, False)
        if in_detail:
            best = max(best, in_detail["score"] * 0.55)
            if len(t) >= 2:
                detail_ranges.extend(in_detail["ranges"])
        if not best:
            return None
        total += best
    # the words typed together in the title, spaces aside: "new conv", "pocket sk" for PocketSketch
    if len(toks) > 1 and "".join(toks) in _SPACES.sub("", title.s):
        total += 30
    if item.get("disabled"):
        total *= 0.9
    return {"score": total, "title": merge(title_ranges), "detail": merge(detail_ranges)}


def rank(items: Sequence[Dict[str, Any]], query: str, recent: Sequence[str] = ()) -> List[Dict[str, Any]]:
    """The list to show: [{group, items: [{item, match}]}]. Before anything is typed: the recent items,
    then every group in the items' order; afterwards, groups ordered by their best match."""
    toks = tokens(query)
    groups: Dict[str, List[Dict[str, Any]]] = {}

    def add(name: str, entry: Dict[str, Any]) -> None:
        groups.setdefault(name, []).append(entry)

    if not toks:
        by_id = {it.get("id"): it for it in items}
        shown = set()
        for rid in recent:
            it = by_id.get(rid)
            if it is not None and not it.get("always"):
                add("Recent", {"item": it, "match": None})
                shown.add(rid)
        for it in items:
            if not it.get("searchOnly") and not it.get("always") and it.get("id") not in shown:
                add(it.get("group") or "", {"item": it, "match": None})
        return [{"group": g, "items": lst} for g, lst in groups.items()]
    order = {id(it): i for i, it in enumerate(items)}
    always = []
    for it in items:
        if it.get("always"):
            always.append(it)
            continue
        m = match(it, toks)
        if m:
            add(it.get("group") or "", {"item": it, "match": m})
    out = []
    for g, lst in groups.items():
        lst.sort(key=lambda e: (-e["match"]["score"], order[id(e["item"])]))
        out.append({"group": g, "items": lst[:PER_GROUP], "top": lst[0]["match"]["score"]})
    out.sort(key=lambda g: -g["top"])
    for it in always:
        name = it.get("group") or ""
        g = next((x for x in out if x["group"] == name), None)
        if g is not None:
            g["items"].append({"item": it, "match": None})
        else:
            out.append({"group": name, "items": [{"item": it, "match": None}]})
    return out
