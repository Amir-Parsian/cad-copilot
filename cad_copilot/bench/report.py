"""Benchmark reports: ``results.json``, ``report.md`` and a self-contained ``report.html``.

Costs are estimated only when a profile defines prices in its ``options`` (US dollars per million
tokens): ``price_in_per_mtok``, ``price_out_per_mtok`` and, optionally, ``price_cached_per_mtok``
(cache reads) and ``price_cache_write_per_mtok``. Missing cache prices fall back to the input price.
"""

from __future__ import annotations

import html
import json
import os
from typing import Any, Dict, List, Optional, Sequence, Tuple

PRICE_KEYS = {
    "input": "price_in_per_mtok",
    "cached": "price_cached_per_mtok",
    "cache_write": "price_cache_write_per_mtok",
    "output": "price_out_per_mtok",
}


def run_cost(tokens: Dict[str, Any], prices: Dict[str, Any]) -> Optional[float]:
    """Estimated cost of one run in dollars, or None without prices."""
    try:
        p_in = float(prices[PRICE_KEYS["input"]])
        p_out = float(prices[PRICE_KEYS["output"]])
    except (KeyError, TypeError, ValueError):
        return None
    p_cached = float(prices.get(PRICE_KEYS["cached"], p_in))
    p_write = float(prices.get(PRICE_KEYS["cache_write"], p_in))
    total = (tokens.get("input", 0) * p_in + tokens.get("cached", 0) * p_cached
             + tokens.get("cache_write", 0) * p_write + tokens.get("output", 0) * p_out)
    return round(total / 1e6, 6)


def _rate(passed: int, total: int) -> Optional[float]:
    return passed / total if total else None


def _avg(values: Sequence[float]) -> float:
    return sum(values) / len(values) if values else 0.0


def finish_results(results: Dict[str, Any]) -> Dict[str, Any]:
    """Add costs and the ``summary`` block (per profile, per category, per task) to ``results``."""
    prices = {p["label"]: p.get("prices") or {} for p in results.get("profiles", [])}
    runs = [r for r in results.get("runs", []) if r]
    for r in runs:
        r["cost"] = run_cost(r.get("tokens") or {}, prices.get(r.get("profile"), {}))
    labels = [p["label"] for p in results.get("profiles", [])]
    for r in runs:
        if r.get("profile") not in labels:
            labels.append(r.get("profile"))
    categories = sorted({r.get("category", "") for r in runs})
    task_ids = [t["id"] for t in results.get("tasks", [])] or sorted({r["task"] for r in runs})
    summary: Dict[str, Any] = {"profiles": {}, "categories": {}, "tasks": {}}
    for label in labels:
        rs = [r for r in runs if r.get("profile") == label]
        passed = sum(1 for r in rs if r.get("passed"))
        costs = [r["cost"] for r in rs if r.get("cost") is not None]
        statuses: Dict[str, int] = {}
        for r in rs:
            statuses[r.get("status", "?")] = statuses.get(r.get("status", "?"), 0) + 1
        summary["profiles"][label] = {
            "runs": len(rs),
            "passed": passed,
            "pass_rate": _rate(passed, len(rs)),
            "tasks_solved": sum(1 for t in task_ids if any(r.get("passed") for r in rs if r["task"] == t)),
            "statuses": statuses,
            "avg_steps": _avg([r.get("steps", 0) for r in rs]),
            "avg_tool_calls": _avg([r.get("tool_calls", 0) for r in rs]),
            "avg_tool_errors": _avg([r.get("tool_errors", 0) for r in rs]),
            "avg_run_python": _avg([r.get("run_python", 0) for r in rs]),
            "runs_using_python": sum(1 for r in rs if r.get("run_python")),
            "avg_tokens": {k: _avg([(r.get("tokens") or {}).get(k, 0) for r in rs])
                           for k in ("input", "cached", "cache_write", "output")},
            "avg_seconds": _avg([r.get("seconds", 0.0) for r in rs]),
            "cost": round(sum(costs), 6) if costs and len(costs) == len(rs) else None,
        }
    for cat in categories:
        summary["categories"][cat] = {}
        for label in labels:
            rs = [r for r in runs if r.get("profile") == label and r.get("category", "") == cat]
            passed = sum(1 for r in rs if r.get("passed"))
            summary["categories"][cat][label] = {"runs": len(rs), "passed": passed, "pass_rate": _rate(passed, len(rs))}
    for tid in task_ids:
        summary["tasks"][tid] = {}
        for label in labels:
            rs = [r for r in runs if r.get("profile") == label and r["task"] == tid]
            summary["tasks"][tid][label] = {"runs": len(rs), "passed": sum(1 for r in rs if r.get("passed"))}
    total = len(runs)
    passed = sum(1 for r in runs if r.get("passed"))
    summary["overall"] = {"runs": total, "passed": passed, "pass_rate": _rate(passed, total)}
    results["summary"] = summary
    return results


# ----------------------------------------------------------------------
# formatting helpers
# ----------------------------------------------------------------------

def fmt_pct(rate: Optional[float]) -> str:
    return "-" if rate is None else "%d%%" % round(rate * 100)


def fmt_tokens(n: float) -> str:
    if n >= 1e6:
        return "%.2fM" % (n / 1e6)
    if n >= 1e3:
        return "%.1fk" % (n / 1e3)
    return "%d" % round(n)


def fmt_cost(c: Optional[float]) -> str:
    if c is None:
        return "-"
    return "$%.2f" % c if c >= 0.1 else "$%.4f" % c


def fmt_seconds(s: float) -> str:
    return "%d s" % round(s) if s >= 10 else "%.1f s" % s


def anchor(r: Dict[str, Any]) -> str:
    raw = "fail-%s-%s-%s" % (r.get("profile"), r.get("task"), r.get("repeat"))
    return "".join(ch if ch.isalnum() or ch in "-_" else "-" for ch in raw).lower()


def _md(text: Any) -> str:
    """Escape text for a Markdown table cell or line."""
    s = " ".join(str(text).split())
    for ch in ("\\", "|", "*", "`", "[", "]", "<", ">"):
        s = s.replace(ch, "\\" + ch)
    return s


def _profile_meta(results: Dict[str, Any]) -> Dict[str, Dict[str, Any]]:
    return {p["label"]: p for p in results.get("profiles", [])}


def _failures(results: Dict[str, Any]) -> List[Dict[str, Any]]:
    return [r for r in results.get("runs", []) if r and not r.get("passed")]


def _header_lines(results: Dict[str, Any]) -> List[Tuple[str, str]]:
    opts = results.get("options") or {}
    started = (results.get("started") or "").replace("T", " ")
    finished = (results.get("finished") or "").replace("T", " ")
    when = started + (" to " + finished[11:] if finished[:10] == started[:10] else (" to " + finished if finished else ""))
    python = {"allow": "auto-approved", "deny": "declined", "off": "not offered"}.get(opts.get("python"), opts.get("python"))
    return [
        ("Date", when),
        ("FreeCAD", results.get("freecad") or "?"),
        ("cad-copilot", results.get("cad_copilot") or "?"),
        ("Mode", results.get("mode") or "live"),
        ("Tasks", "%d, %d repeat(s)" % (len(results.get("tasks") or []), opts.get("repeat") or 1)),
        ("run_python", python or "?"),
    ]


# ----------------------------------------------------------------------
# Markdown
# ----------------------------------------------------------------------

def render_markdown(results: Dict[str, Any]) -> str:
    summary = results.get("summary") or finish_results(results)["summary"]
    meta = _profile_meta(results)
    labels = list(summary["profiles"])
    out = ["# CAD Copilot benchmark", ""]
    out.append(" · ".join("**%s:** %s" % (k, _md(v)) for k, v in _header_lines(results)))
    overall = summary.get("overall") or {}
    out += ["", "Overall pass rate: **%s** (%d of %d runs)." % (
        fmt_pct(overall.get("pass_rate")), overall.get("passed", 0), overall.get("runs", 0)), ""]

    out += ["## Summary", "",
            "| Profile | Model | Pass rate | Tasks solved | Steps | Tool calls | Tool errors | run_python "
            "| Tokens in / cached / out | Time | Cost |",
            "|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|"]
    n_tasks = len(results.get("tasks") or [])
    for label in labels:
        s = summary["profiles"][label]
        t = s["avg_tokens"]
        out.append("| %s | %s | **%s** (%d/%d) | %d/%d | %.1f | %.1f | %.1f | %.1f | %s / %s / %s | %s | %s |" % (
            _md(label), _md(meta.get(label, {}).get("model") or "-"), fmt_pct(s["pass_rate"]), s["passed"], s["runs"],
            s["tasks_solved"], n_tasks, s["avg_steps"], s["avg_tool_calls"], s["avg_tool_errors"], s["avg_run_python"],
            fmt_tokens(t["input"]), fmt_tokens(t["cached"]), fmt_tokens(t["output"]), fmt_seconds(s["avg_seconds"]),
            fmt_cost(s["cost"])))
    out += ["", "Steps, tool calls, errors, tokens and time are averages per run. *Tasks solved*: passed in at least "
            "one repeat. Cost is estimated from the profile's `price_*` options and shown only when they are set.", ""]
    statuses = {label: summary["profiles"][label]["statuses"] for label in labels}
    if any(set(st) - {"done"} for st in statuses.values()):
        out += ["Run endings: " + "; ".join("%s: %s" % (_md(label), ", ".join("%s %d" % (_md(k), v) for k, v in sorted(st.items())))
                                          for label, st in statuses.items()), ""]

    out += ["## Pass rate by category", "", "| Category | Tasks | " + " | ".join(_md(lb) for lb in labels) + " |",
            "|---|---:|" + "---:|" * len(labels)]
    tasks_per_cat: Dict[str, int] = {}
    for t in results.get("tasks") or []:
        tasks_per_cat[t["category"]] = tasks_per_cat.get(t["category"], 0) + 1
    for cat, per in sorted(summary["categories"].items()):
        cells = ["%s (%d/%d)" % (fmt_pct(per[lb]["pass_rate"]), per[lb]["passed"], per[lb]["runs"]) if per[lb]["runs"] else "-"
                 for lb in labels]
        out.append("| %s | %d | %s |" % (_md(cat), tasks_per_cat.get(cat, 0), " | ".join(cells)))

    first_failure: Dict[Tuple[str, str], str] = {}
    for r in _failures(results):
        first_failure.setdefault((r["profile"], r["task"]), anchor(r))
    cat_of = {t["id"]: t["category"] for t in results.get("tasks") or []}
    out += ["", "## Tasks", "", "| Task | Category | " + " | ".join(_md(lb) for lb in labels) + " |",
            "|---|---|" + "---:|" * len(labels)]
    for tid, per in summary["tasks"].items():
        cells = []
        for lb in labels:
            c = per[lb]
            if not c["runs"]:
                cells.append("-")
            elif c["passed"] == c["runs"]:
                cells.append("%d/%d" % (c["passed"], c["runs"]))
            else:
                cells.append("[%d/%d](#%s)" % (c["passed"], c["runs"], first_failure.get((lb, tid), "")))
        out.append("| %s | %s | %s |" % (_md(tid), _md(cat_of.get(tid, "")), " | ".join(cells)))

    failures = _failures(results)
    out += ["", "## Failures", ""]
    if not failures:
        out += ["None.", ""]
    for r in failures:
        out += ['<a id="%s"></a>' % anchor(r), "",
                "### %s · %s #%s: %s" % (_md(r["profile"]), _md(r["task"]), r.get("repeat"), _md(r.get("status")))]
        out.append("")
        if r.get("error"):
            out += ["%s" % _md(r["error"])[:1500], ""]
        for c in r.get("checks") or []:
            if not c.get("ok"):
                out.append("- ✗ **%s**: %s" % (_md(c.get("label") or c.get("type")), _md(c.get("detail", ""))[:800]))
        if any(not c.get("ok") for c in r.get("checks") or []):
            out.append("")
        links = []
        for key, name in (("transcript", "transcript"), ("model_file", "model.FCStd")):
            if r.get(key):
                links.append("[%s](%s)" % (name, r[key]))
        if r.get("dir"):
            links.append("[run folder](%s/)" % r["dir"])
        if links:
            out += [" · ".join(links), ""]
    return "\n".join(out).rstrip() + "\n"


# ----------------------------------------------------------------------
# HTML
# ----------------------------------------------------------------------

_CSS = """
body{font:14px/1.45 system-ui,-apple-system,"Segoe UI",sans-serif;margin:2rem auto;max-width:1200px;padding:0 1rem;
color:#1f2328;background:#fff}
h1{font-size:1.6rem}h2{font-size:1.2rem;margin-top:2rem;border-bottom:1px solid #d0d7de;padding-bottom:.3rem}
h3{font-size:1rem;margin:1.2rem 0 .3rem}
table{border-collapse:collapse;margin:.5rem 0;font-variant-numeric:tabular-nums}
th,td{border:1px solid #d0d7de;padding:.3rem .6rem;text-align:right;white-space:nowrap}
th:first-child,td:first-child,td.l{text-align:left}th{background:#f6f8fa}
.meta span{margin-right:1.2rem;color:#59636e}.meta b{color:#1f2328}
.r0{background:#ffebe9}.r1{background:#fff8c5}.r2{background:#dafbe1}
ul.checks{margin:.2rem 0 .4rem;padding-left:1.2rem}ul.checks li{margin:.1rem 0}
.err{color:#82071e}.muted{color:#59636e}a{color:#0969da}
@media (prefers-color-scheme:dark){body{background:#0d1117;color:#e6edf3}th{background:#161b22}
th,td{border-color:#30363d}.meta b{color:#e6edf3}.r0{background:#4b1d1d}.r1{background:#4a3c10}.r2{background:#123d24}
a{color:#4493f8}.err{color:#ff8182}}
"""


def _cls(rate: Optional[float]) -> str:
    if rate is None:
        return ""
    return "r2" if rate >= 0.999 else ("r1" if rate >= 0.5 else "r0")


def render_html(results: Dict[str, Any]) -> str:
    e = html.escape
    summary = results.get("summary") or finish_results(results)["summary"]
    meta = _profile_meta(results)
    labels = list(summary["profiles"])
    overall = summary.get("overall") or {}
    parts = ["<!DOCTYPE html><html lang=\"en\"><head><meta charset=\"utf-8\">",
             "<meta name=\"viewport\" content=\"width=device-width,initial-scale=1\">",
             "<title>CAD Copilot benchmark</title><style>%s</style></head><body>" % _CSS,
             "<h1>CAD Copilot benchmark</h1>",
             "<p class=\"meta\">%s</p>" % "".join("<span>%s: <b>%s</b></span>" % (e(k), e(str(v)))
                                                  for k, v in _header_lines(results)),
             "<p>Overall pass rate: <b>%s</b> (%d of %d runs).</p>" % (
                 e(fmt_pct(overall.get("pass_rate"))), overall.get("passed", 0), overall.get("runs", 0))]
    n_tasks = len(results.get("tasks") or [])
    parts.append("<h2>Summary</h2><table><tr><th>Profile</th><th>Model</th><th>Pass rate</th><th>Tasks solved</th>"
                 "<th>Steps</th><th>Tool calls</th><th>Tool errors</th><th>run_python</th><th>Tokens in</th>"
                 "<th>Cached</th><th>Out</th><th>Time</th><th>Cost</th></tr>")
    for label in labels:
        s = summary["profiles"][label]
        t = s["avg_tokens"]
        parts.append("<tr><td>%s</td><td class=\"l\">%s</td><td class=\"%s\"><b>%s</b> (%d/%d)</td><td>%d/%d</td>"
                     "<td>%.1f</td><td>%.1f</td><td>%.1f</td><td>%.1f</td><td>%s</td><td>%s</td><td>%s</td>"
                     "<td>%s</td><td>%s</td></tr>" % (
                         e(label), e(meta.get(label, {}).get("model") or "-"), _cls(s["pass_rate"]),
                         fmt_pct(s["pass_rate"]), s["passed"], s["runs"], s["tasks_solved"], n_tasks, s["avg_steps"],
                         s["avg_tool_calls"], s["avg_tool_errors"], s["avg_run_python"], fmt_tokens(t["input"]),
                         fmt_tokens(t["cached"]), fmt_tokens(t["output"]), fmt_seconds(s["avg_seconds"]),
                         fmt_cost(s["cost"])))
    parts.append("</table><p class=\"muted\">Averages per run. Cost is estimated from the profile's "
                 "<code>price_*</code> options.</p>")

    head = "".join("<th>%s</th>" % e(lb) for lb in labels)
    parts.append("<h2>Pass rate by category</h2><table><tr><th>Category</th>%s</tr>" % head)
    for cat, per in sorted(summary["categories"].items()):
        cells = "".join("<td class=\"%s\">%s (%d/%d)</td>" % (_cls(per[lb]["pass_rate"]), fmt_pct(per[lb]["pass_rate"]),
                                                             per[lb]["passed"], per[lb]["runs"]) if per[lb]["runs"]
                        else "<td>-</td>" for lb in labels)
        parts.append("<tr><td>%s</td>%s</tr>" % (e(cat), cells))
    parts.append("</table>")

    first_failure: Dict[Tuple[str, str], str] = {}
    for r in _failures(results):
        first_failure.setdefault((r["profile"], r["task"]), anchor(r))
    cat_of = {t["id"]: t["category"] for t in results.get("tasks") or []}
    parts.append("<h2>Tasks</h2><table><tr><th>Task</th><th>Category</th>%s</tr>" % head)
    for tid, per in summary["tasks"].items():
        cells = []
        for lb in labels:
            c = per[lb]
            if not c["runs"]:
                cells.append("<td>-</td>")
                continue
            text = "%d/%d" % (c["passed"], c["runs"])
            if c["passed"] < c["runs"]:
                text = "<a href=\"#%s\">%s</a>" % (e(first_failure.get((lb, tid), "")), text)
            cells.append("<td class=\"%s\">%s</td>" % (_cls(c["passed"] / c["runs"]), text))
        parts.append("<tr><td>%s</td><td class=\"l\">%s</td>%s</tr>" % (e(tid), e(cat_of.get(tid, "")), "".join(cells)))
    parts.append("</table><h2>Failures</h2>")
    failures = _failures(results)
    if not failures:
        parts.append("<p>None.</p>")
    for r in failures:
        parts.append("<h3 id=\"%s\">%s · %s #%s: %s</h3>" % (e(anchor(r)), e(str(r["profile"])), e(str(r["task"])),
                                                             e(str(r.get("repeat"))), e(str(r.get("status")))))
        if r.get("error"):
            parts.append("<p class=\"err\">%s</p>" % e(str(r["error"])[:1500]))
        bad = [c for c in r.get("checks") or [] if not c.get("ok")]
        if bad:
            parts.append("<ul class=\"checks\">%s</ul>" % "".join(
                "<li>✗ <b>%s</b>: %s</li>" % (e(str(c.get("label") or c.get("type"))), e(str(c.get("detail", ""))[:800]))
                for c in bad))
        links = []
        for key, name in (("transcript", "transcript"), ("model_file", "model.FCStd")):
            if r.get(key):
                links.append("<a href=\"%s\">%s</a>" % (e(r[key]), name))
        if r.get("dir"):
            links.append("<a href=\"%s/\">run folder</a>" % e(r["dir"]))
        if links:
            parts.append("<p>%s</p>" % " · ".join(links))
    parts.append("</body></html>\n")
    return "\n".join(parts)


def write_reports(out_dir: str, results: Dict[str, Any]) -> List[str]:
    """Write results.json, report.md and report.html; returns their paths."""
    if "summary" not in results:
        finish_results(results)
    os.makedirs(out_dir, exist_ok=True)
    paths = []
    for name, text in (("results.json", json.dumps(results, ensure_ascii=False, indent=1, default=str) + "\n"),
                       ("report.md", render_markdown(results)),
                       ("report.html", render_html(results))):
        path = os.path.join(out_dir, name)
        tmp = path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as fh:
            fh.write(text)
        os.replace(tmp, path)
        paths.append(path)
    return paths
