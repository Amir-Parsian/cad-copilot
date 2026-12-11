"""The search's matcher in Python (web/search.py, for the FreeCAD add-on) and in the page (static/search.js)."""

import json
import os
import shutil
import subprocess

import pytest

from cad_copilot.web import search
from cad_copilot.web.features import features_public, FEATURES

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SEARCH_JS = os.path.join(ROOT, "cad_copilot", "web", "static", "search.js")


def catalog():
    """Items like the page's and the add-on's: commands, features, objects (search only), an 'always' item."""
    items = [
        {"id": "cmd:new-project", "group": "Commands", "title": "New project",
         "detail": "A project holds one model, its files and a conversation", "keywords": ["create", "add", "start"]},
        {"id": "cmd:new-chat", "group": "Commands", "title": "New conversation",
         "detail": "Start the chat over; the model stays", "keywords": ["reset", "clear", "chat", "start over"]},
        {"id": "cmd:undo", "group": "Commands", "title": "Undo the copilot’s last turn",
         "detail": "Every change from its last reply, in one step", "keywords": ["undo", "revert", "back"],
         "disabled": "The copilot is working"},
        {"id": "cmd:settings", "group": "Commands", "title": "Settings",
         "detail": "Models, API keys and how the copilot behaves", "keywords": ["preferences", "options"]},
        {"id": "ribbon:fillet", "group": "For the selection", "title": "Fillet", "detail": "Round the selected edges",
         "keywords": ["selection", "edges"]},
    ]
    names = [t for f in FEATURES for t in f.tools]
    for f in features_public(names, ["run_python"]):
        items.append({"id": "feature:" + f["id"], "group": "Ask the copilot to…", "title": f["title"],
                      "detail": f["summary"], "keywords": f["keywords"] + [f["category"]],
                      "disabled": "" if f["enabled"] else "Off in Settings"})
    for name, label, typ in (("Pad", "Pad", "PartDesign::Pad"), ("PocketSketch", "PocketSketch", "Sketcher::SketchObject"),
                             ("Sketch001", "Sketch001", "Sketcher::SketchObject"), ("Box", "Bracket base", "Part::Box"),
                             ("Cylinder", "Zylinder Ø20", "Part::Cylinder"), ("Fillet", "Fillet", "Part::Fillet")):
        items.append({"id": "object:" + name, "group": "Objects in the model", "title": label,
                      "detail": typ + (" · " + name if label != name else ""), "keywords": [name], "searchOnly": True})
    items.append({"id": "ask", "group": "", "always": True, "title": "Ask"})
    return items


QUERIES = ["", "fillet", "filet", "chamfre", "np", "new conv", "new  CONV", "pocket sk", "stp", "step", "hole m5",
           "countersunc", "dxf laser", "sketch001", "sketch 1", "zylinder", "Ø20", "ø", "mass", "weigh", "colour",
           "color", "undo", "python", "assembl", "bom", "xyzzy", "é", "draw", "sect", "flt", "rnd edg", "bracket"]


def python_rank(items, query, recent=()):
    out = []
    for g in search.rank(items, query, list(recent)):
        out.append({"group": g["group"], "items": [
            {"id": e["item"]["id"], "match": None if e["match"] is None else
             {"score": round(e["match"]["score"], 6), "title": e["match"]["title"], "detail": e["match"]["detail"]}}
            for e in g["items"]]})
    return out


def js_rank(items, queries, recent=()):
    script = r"""
const fs = require("fs");
const vm = require("vm");
const ctx = { window: {}, console };
vm.createContext(ctx);
vm.runInContext(fs.readFileSync(process.argv[1], "utf8"), ctx);
const S = ctx.window.CopilotSearch;
const input = JSON.parse(fs.readFileSync(0, "utf8"));
const out = input.queries.map((q) => S.rank(input.items, q, input.recent).map((g) => ({
  group: g.group,
  items: g.items.map((e) => ({ id: e.item.id, match: e.match === null ? null : {
    score: Math.round(e.match.score * 1e6) / 1e6, title: e.match.title, detail: e.match.detail } })),
})));
process.stdout.write(JSON.stringify(out));
"""
    res = subprocess.run(["node", "-e", script, SEARCH_JS], input=json.dumps(
        {"items": items, "queries": queries, "recent": list(recent)}).encode(), capture_output=True, timeout=60)
    assert res.returncode == 0, res.stderr.decode()
    return json.loads(res.stdout)


@pytest.mark.skipif(shutil.which("node") is None, reason="needs node to run static/search.js")
def test_python_and_page_rank_alike():
    items = catalog()
    js = js_rank(items, QUERIES, recent=["cmd:settings", "feature:fillet", "ask"])
    for query, expected in zip(QUERIES, js):
        assert python_rank(items, query, ["cmd:settings", "feature:fillet", "ask"]) == expected, query


@pytest.mark.skipif(shutil.which("node") is None, reason="needs node to run static/search.js")
def test_python_and_page_fold_alike():
    texts = ["Ångström Fillet", "PocketSketch_001", "Zylinder Ø20 (ISO)", "naïve “quote” — dash", "emoji 😀 here", "İstanbul"]
    script = r"""
const fs = require("fs"); const vm = require("vm"); const ctx = { window: {} }; vm.createContext(ctx);
vm.runInContext(fs.readFileSync(process.argv[1], "utf8"), ctx);
const texts = JSON.parse(fs.readFileSync(0, "utf8"));
process.stdout.write(JSON.stringify(texts.map((t) => ctx.window.CopilotSearch.fold(t))));
"""
    res = subprocess.run(["node", "-e", script, SEARCH_JS], input=json.dumps(texts).encode(), capture_output=True,
                         timeout=60)
    assert res.returncode == 0, res.stderr.decode()
    assert [search.fold(t) for t in texts] == json.loads(res.stdout)


def test_matching_rules():
    fillet = {"id": "f", "title": "Fillet (round edges)", "keywords": ["round", "radius"], "detail": "Round edges."}
    files = {"id": "x", "title": "Files"}
    assert search.match(fillet, "fillet")["title"] == [[0, 6]]
    assert search.match(fillet, "filet")["score"] > search.match(files, "filet")["score"]  # a letter left out
    assert search.match({"title": "New project"}, "np")["title"] == [[0, 1], [4, 5]]  # initials
    assert search.match({"title": "Hollow"}, "hole") is None  # no typos in short words
    assert search.match({"title": "Chamfer"}, "chamfre") is not None
    assert search.match({"title": "Café"}, "cafe")["title"] == [[0, 4]]  # accents
    assert search.match({"title": "PocketSketch"}, "sketch")["score"] == 85  # a word inside CamelCase
    assert search.match(fillet, "edges xyz") is None  # every word must match
    off = dict(fillet, disabled="Off in Settings")
    assert search.match(off, "fillet")["score"] == pytest.approx(search.match(fillet, "fillet")["score"] * 0.9)


def test_rank_groups_and_recent():
    items = catalog()
    empty = search.rank(items, "", ["cmd:settings", "object:Pad", "ask"])
    assert empty[0]["group"] == "Recent" and [e["item"]["id"] for e in empty[0]["items"]] == ["cmd:settings", "object:Pad"]
    assert not any(e["item"].get("searchOnly") for g in empty[1:] for e in g["items"])
    found = search.rank(items, "fillet")
    assert found[-1]["items"][-1]["item"]["id"] == "ask"  # 'always' last
    assert all(len(g["items"]) <= search.PER_GROUP + 1 for g in found)
    tops = [g["top"] for g in found if "top" in g]
    assert tops == sorted(tops, reverse=True)
    objects = search.rank(items, "sketch 001")
    first = [g for g in objects if g["group"] == "Objects in the model"][0]["items"][0]["item"]
    assert first["id"] == "object:Sketch001"


def test_distance():
    assert search.distance("chamfre", "chamfer", 1) == 1  # a swap is one step
    assert search.distance("abc", "abcdef", 1) == 2
    assert search.distance("kitten", "sitting", 3) == 3
