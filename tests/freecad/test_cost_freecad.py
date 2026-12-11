"""Cost control on real FreeCAD: the document fingerprint the loop guard reads, and the token
measurement behind docs/cost.md (bench/cost_breakdown.py)."""

import importlib.util
import json
import os

from conftest import ROOT


def test_document_fingerprint_follows_the_model(doc):
    from cad_copilot.tools.fc import FreeCADContext

    ctx = FreeCADContext(gui=False)
    empty = ctx.document_fingerprint()
    assert ctx.document_fingerprint() == empty
    doc.openTransaction("box")
    box = doc.addObject("Part::Box", "Box")
    doc.recompute()
    doc.commitTransaction()
    made = ctx.document_fingerprint()
    assert made != empty
    doc.recompute()
    assert ctx.document_fingerprint() == made  # recomputing changes nothing
    box.Length = 25
    doc.recompute()
    longer = ctx.document_fingerprint()
    assert longer != made
    box.Length = 10
    doc.recompute()
    assert ctx.document_fingerprint() == made  # back to an earlier state: what oscillation looks for
    box.Label = "Renamed"
    assert ctx.document_fingerprint() != made


def test_cost_breakdown_measures_real_requests(tmp_path):
    spec = importlib.util.spec_from_file_location("cost_breakdown", os.path.join(ROOT, "bench", "cost_breakdown.py"))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    out = tmp_path / "costs.json"
    assert mod.main(["--json", str(out)]) == 0
    data = json.loads(out.read_text())
    enc = data["enclosure"]
    assert enc["info"]["tool_errors"] == 0 and [t["status"] for t in enc["info"]["turns"]] == ["done", "done"]
    for name in ("anthropic", "openai", "gemini"):
        before, after, lean = (enc[v][name]["totals"] for v in ("before", "after", "lean"))
        assert lean["input_tokens"] < after["input_tokens"] < before["input_tokens"]
        assert after["cost"] < after["cost_without_cache"]
    steps = enc["after"]["anthropic"]["steps"]
    # the tool definitions are the same in every request, and every request repeats the one before it
    assert len({s["components"]["tools"] for s in steps}) == 1
    assert all(b["total"] > a["total"] for a, b in zip(steps, steps[1:]))
    assert any(s["components"]["images"] for s in steps)  # the capture_view screenshot
    assert data["cassettes"] and all(c["passed"] for c in data["cassettes"])
