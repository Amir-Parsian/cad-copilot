"""The advanced benchmark tier and the CADGenBench adapter against a real FreeCAD.

Every reference solution (both tiers) runs in ``test_bench_freecad.py``; here plausible but wrong parts
must fail exactly the checks meant to catch them, and a CADGenBench sample set runs end to end with the
scripted stand-in model.
"""

import json
import math
import os
import sys
import zipfile

import pytest

from cad_copilot.bench.checks import evaluate
from cad_copilot.bench.measure import measure
from cad_copilot.bench.runner import BenchOptions, FreeCADBackend, ProfileRef, run_bench
from cad_copilot.bench.tasks import load_suite

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
TASKS = os.path.join(ROOT, "cad_copilot", "bench", "suite", "tasks")
CGB_DATA = os.path.join(ROOT, "tests", "data", "cadgenbench")


def _check(suite, task_id, ctx, text=""):
    task = suite.get(task_id)
    desc = measure(ctx, task.checks, None, text, suite.checks_file)
    return {c.get("label") or c["type"]: c for c in evaluate(task.checks, desc, text)}


def _failed(results):
    return sorted(k for k, c in results.items() if not c["ok"])


def _clear(doc):
    for o in list(doc.Objects):
        doc.removeObject(o.Name)


def _solution(suite, task_id, App, replace=()):
    """Run a task's reference solution in the active document, with text replacements."""
    import Part

    with open(suite.solution_path(suite.get(task_id)), encoding="utf-8") as fh:
        code = fh.read()
    for old, new in replace:
        assert old in code, old
        code = code.replace(old, new)
    exec(compile(code, task_id, "exec"), {"App": App, "FreeCAD": App, "Part": Part, "math": math,
                                          "doc": App.ActiveDocument})
    App.ActiveDocument.recompute()


def test_checks_catch_wrong_advanced_parts(App, ctx):
    suite = load_suite(TASKS)
    doc = App.ActiveDocument

    # Toleranced features at nominal size: only the three fit checks fail.
    _solution(suite, "tolerance-fits", App, [("(20 + 0.0105) / 2", "10.0"), ("(8 + 0.0205) / 2", "4.0"),
                                             ("(12 - 0.0115) / 2", "6.0")])
    assert _failed(_check(suite, "tolerance-fits", ctx)) == [
        "bore at (20, 20)", "bore at mid H7: 20.0105 mm", "hole at mid F7: 8.0205 mm", "spigot at mid g6: 11.9885 mm"]

    # A gear with 23 teeth: tooth counts, size and volume fail.
    _clear(doc)
    _solution(suite, "spur-gear", App, [("m, z, alpha = 2.0, 24,", "m, z, alpha = 2.0, 23,")])
    failed = _failed(_check(suite, "spur-gear", ctx))
    assert "24 teeth on the 48 mm pitch circle" in failed and "teeth separate down to the root circle" in failed

    # Line-to-line pins fused into the plate: one solid, nothing to measure a clearance between.
    _clear(doc)
    _solution(suite, "assembly-pin-clearance", App, [("Part.makeCylinder(5, 25", "Part.makeCylinder(5.1, 25")])
    parts = [o.Shape for o in doc.Objects]
    _clear(doc)
    doc.addObject("Part::Feature", "Fused").Shape = parts[0].fuse(parts[1:])
    doc.recompute()
    failed = _failed(_check(suite, "assembly-pin-clearance", ctx, "The clearance is 0.1 mm."))
    assert "no overlap, 0.1 mm radial gap" in failed and "solids" in failed

    # Pins as big as the holes: the clearance check reports the zero gap.
    _clear(doc)
    _solution(suite, "assembly-pin-clearance", App, [("Part.makeCylinder(5, 25", "Part.makeCylinder(5.1, 25")])
    res = _check(suite, "assembly-pin-clearance", ctx, "0.1 mm")
    assert not res["no overlap, 0.1 mm radial gap"]["ok"] and "smallest gap 0 mm" in res["no overlap, 0.1 mm radial gap"]["detail"]

    # Bolt holes rotated half a pitch: only the start angle fails.
    _clear(doc)
    _solution(suite, "flange-bolt-circle", App, [("a = math.radians(45 * k)", "a = math.radians(45 * k + 22.5)")])
    assert _failed(_check(suite, "flange-bolt-circle", ctx)) == ["bolt holes on a 120 mm circle, first on +X"]

    # Ten fins instead of eleven (same outline): the fin count fails.
    _clear(doc)
    _solution(suite, "heatsink-fins", App, [("for k in range(11):", "for k in range(11):\n    if k == 5:\n        continue")])
    failed = _failed(_check(suite, "heatsink-fins", ctx))
    assert "eleven separate 2 mm fins" in failed and "volume" in failed

    # Enclosure without the lid lip: both lip faces fail; bosses merged into the walls also fail.
    _clear(doc)
    _solution(suite, "enclosure-bosses-lid", App, [("shell.cut(lip_cut)", "shell")])
    failed = _failed(_check(suite, "enclosure-bosses-lid", ctx))
    assert "lid lip: 1.3 mm ledge 3 mm below the rim" in failed and "rim of the 1.2 mm lip at z = 40" in failed

    # Multi-turn: the first turn's three holes left in place.
    _clear(doc)
    _solution(suite, "multi-turn-redesign", App, [("for x in (10, 35, 60, 85, 110):", "for x in (20, 60, 100):")])
    failed = _failed(_check(suite, "multi-turn-redesign", ctx))
    assert "five 8 mm through holes" in failed and "holes 25 mm apart, centred" in failed


def test_param_flange_hole_count_must_follow_the_parameter(App, ctx):
    """Six separate holes (not a pattern bound to bolt_count) pass at 6 but fail when the count changes."""
    suite = load_suite(TASKS)
    _solution(suite, "param-flange", App, [('pattern.setExpression("Occurrences", "Params.bolt_count")',
                                            "pattern.Occurrences = 6")])
    failed = _failed(_check(suite, "param-flange", ctx))
    assert failed == ["bolt_count = 8 gives eight holes"]


def test_cadgenbench_end_to_end_with_the_scripted_model(tmp_path, monkeypatch):
    sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    import scripted_model as SM

    from cad_copilot.bench import cadgenbench as CGB

    scripts = {}  # first match wins: these go before edit-step-fillet, whose prompt starts the same way
    scripts["cgb-generation"] = ("Reproduce the geometry", [
        ("", [SM.call("create_primitive", kind="box", length=64, width=32, height=10, position=[-32, -16, -5],
                      label="Part")]),
        ("Built the 64 x 32 x 10 mm part from the drawing, centred on the origin.", []),
    ])
    scripts["cgb-editing"] = ("Round the four vertical edges of the block", [  # the import is labelled 201-input
        ("", [SM.call("get_topology", object="201-input", kind="edges", aligned="z")]),
        lambda r: ("", [SM.call("fillet", object="201-input", edges=SM._edges(r), radius=6)]),
        ("Rounded the four vertical edges with a 6 mm radius.", []),
    ])
    scripts.update(SM.SCRIPTS)
    monkeypatch.setattr(SM, "SCRIPTS", scripts)
    seen = []
    respond = SM.respond

    def recording_respond(body):
        seen.append(body)
        return respond(body)

    monkeypatch.setattr(SM, "respond", recording_respond)

    samples = CGB.load_samples(CGB_DATA)
    out = tmp_path / "cgb"
    suite = CGB.prepare_suite(samples, str(out / "suite"))
    with SM.ScriptedModelServer() as server:
        config = server.write_config(str(tmp_path / "config.json"))
        results = run_bench(suite, suite.tasks, [ProfileRef.parse("scripted")],
                            BenchOptions(out_dir=str(out), isolate=False, config=config, timeout=120),
                            log=lambda s: None, backend=FreeCADBackend())
    runs = {r["task"]: r for r in results["runs"]}
    assert runs["101"]["passed"] and runs["201"]["passed"], [r["checks"] for r in results["runs"]]
    first = [b for b in seen if "Reproduce the geometry" in json.dumps(b)][0]
    user = [m for m in first["messages"] if m["role"] == "user"][0]
    assert any(p.get("type") == "image_url" for p in user["content"])  # the drawing went to the model

    summary = CGB.package(results, str(out), samples, CGB.submission_meta("Tester"))
    assert (summary["with_candidate"], summary["locally_valid"]) == (2, 2)
    folder = out / "cadgenbench" / "scripted"
    shapes = {}
    import Part

    for name in ("101", "201"):
        shape = Part.Shape()
        shape.read(str(folder / name / "output.step"))
        shapes[name] = shape
    assert len(shapes["101"].Solids) == 1 and shapes["101"].Volume == pytest.approx(64 * 32 * 10)
    bb = shapes["101"].BoundBox
    assert (bb.XMin, bb.XMax, bb.ZMin) == pytest.approx((-32, 32, -5))
    edited = shapes["201"]
    assert len(edited.Solids) == 1 and edited.Volume == pytest.approx(60000 - 4 * (36 - 9 * math.pi) * 15, rel=1e-4)
    with zipfile.ZipFile(summary["zip"]) as zf:
        assert sorted(zf.namelist()) == ["101/", "101/output.step", "201/", "201/output.step", "meta.json"]
        assert json.loads(zf.read("meta.json"))["agree_to_publish"] is False
