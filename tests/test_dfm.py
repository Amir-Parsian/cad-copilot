"""Design-for-manufacturing checks without FreeCAD: ray casting, the rules on hand-built meshes, and the
report the tools return (``cad_copilot/tools/dfm.py``). The checks on real FreeCAD parts are in
``tests/freecad/test_dfm_freecad.py``."""

import json
import math

import pytest

from cad_copilot.tools import build_registry, dfm, standards


def box(x0, y0, z0, x1, y1, z1):
    """Points and outward-wound triangles of a box, two per side (sides: -X +X -Y +Y -Z +Z)."""
    p = [(x0, y0, z0), (x1, y0, z0), (x1, y1, z0), (x0, y1, z0), (x0, y0, z1), (x1, y0, z1), (x1, y1, z1), (x0, y1, z1)]
    sides = [(0, 3, 7, 4), (1, 5, 6, 2), (0, 4, 5, 1), (3, 2, 6, 7), (0, 1, 2, 3), (4, 7, 6, 5)]
    tris = []
    for a, b, c, d in sides:
        tris.append([(a, c, b), (a, d, c)])
    return p, tris


def model(*shapes, faces_per="side", **kw):
    """A Model from boxes (or (points, [triangles per face]) pairs): every side is a face."""
    points, tris, face_of, faces = [], [], [], []
    for pts, groups in shapes:
        base = len(points)
        points.extend(pts)
        for group in groups:
            f = len(faces)
            for t in group:
                tris.append(tuple(i + base for i in t))
                face_of.append(f)
            faces.append({"index": f, "type": "Plane", "area": 0.0, "normal": None})
    mesh = dfm.TriMesh(points, tris, face_of)
    for f in faces:
        ts = mesh.faces[f["index"]]
        f["area"] = sum(mesh.area[t] for t in ts)
        f["normal"] = mesh.normal[ts[0]]
    return dfm.Model(mesh, faces, kw.pop("edges", []), kw.pop("cylinders", []),
                     kw.pop("info", {"solids": 1, "shells": 1, "open_shells": 0, "valid": True, "voids": []}), **kw)


def pyramid_down(cx, cy, top, size, tip):
    """A square pyramid hanging point down: base (size x size) at z=top, tip at z=tip."""
    h = size / 2.0
    p = [(cx - h, cy - h, top), (cx + h, cy - h, top), (cx + h, cy + h, top), (cx - h, cy + h, top), (cx, cy, tip)]
    groups = [[(0, 1, 2), (0, 2, 3)]]  # the base faces up
    for a, b in ((0, 1), (1, 2), (2, 3), (3, 0)):
        groups.append([(b, a, 4)])
    return p, groups


PRINT = {"process": "FDM", "max_overhang_angle": 45.0, "max_bridge": 10.0, "min_feature": 2.0, "nozzle_diameter": 0.4,
         "min_wall": 0.8, "build_volume": [220.0, 220.0, 250.0], "build_direction": "+Z"}


# ----------------------------------------------------------------------
# rays and samples
# ----------------------------------------------------------------------

def test_ray_finds_the_nearest_triangle():
    m = model(box(0, 0, 0, 10, 10, 10)).mesh
    t, tri = m.ray((5, 5, -5), (0, 0, 1))
    assert t == pytest.approx(5) and m.face_of[tri] == 4  # the bottom
    t, tri = m.ray((5, 5, 5), (0, 0, 1))
    assert t == pytest.approx(5) and m.face_of[tri] == 5  # from inside: the top
    assert m.ray((5, 5, 5), (0, 0, 1), t_max=4) is None
    assert m.ray((20, 5, 5), (0, 0, 1)) is None
    t, _ = m.ray((-1, 3, 7), (1, 0, 0), t_min=2)  # skips the near side
    assert t == pytest.approx(11)


def test_ray_through_many_triangles_matches_brute_force():
    # a grid of small boxes: the hierarchy must give the same answers as testing every triangle
    shapes = [box(i * 3, j * 3, 0, i * 3 + 2, j * 3 + 2, 1 + (i + j) % 3) for i in range(6) for j in range(6)]
    m = model(*shapes).mesh
    assert len(m.nodes) > 1
    for i in range(6):
        for j in range(6):
            o = (i * 3 + 1, j * 3 + 1.2, 10)
            t, tri = m.ray(o, (0, 0, -1))
            assert t == pytest.approx(10 - (1 + (i + j) % 3))
    t, _ = m.ray((-5, 1, 0.5), (1, 0, 0))
    assert t == pytest.approx(5)


def test_samples_cover_every_face_evenly():
    m = model(box(0, 0, 0, 100, 10, 1)).mesh
    s = m.samples(400)
    assert {f for _, _, f in s} == set(range(6))
    top = [p for p, n, f in s if f == 5]
    assert len(top) > 100 and all(0 <= p[0] <= 100 and 0 <= p[1] <= 10 and p[2] == 1 for p in top)
    assert max(p[0] for p in top) > 90 and min(p[0] for p in top) < 10


# ----------------------------------------------------------------------
# wall thickness
# ----------------------------------------------------------------------

def test_wall_thickness_between_parallel_faces():
    mdl = model(box(0, 0, 0, 30, 20, 0.5))
    thick = dfm.wall_thickness(mdl)
    assert min(dfm.walls_only(thick)) == pytest.approx(0.5, abs=1e-6)
    issues = dfm.thin_wall_issues(mdl, thick, warn_below=0.8, error_below=0.4)
    walls = [i for i in issues if i["faces"] == ["Face5", "Face6"]]
    assert walls and walls[0]["severity"] == "warning" and walls[0]["value"] == 0.5 and walls[0]["limit"] == 0.8
    errors = dfm.thin_wall_issues(mdl, thick, warn_below=0.8, error_below=0.6)
    assert [i["severity"] for i in errors if i["faces"] == ["Face5", "Face6"]] == ["error"]
    assert dfm.thin_wall_issues(mdl, thick, warn_below=0.4, error_below=0.2) == []


def test_a_sharp_wedge_is_a_note_not_a_thin_wall():
    # a 30 degree wedge (triangular prism): thin near its edge, but that is a sharp edge, not a wall
    L, H = 20.0, 20.0 * math.tan(math.radians(30))
    p = [(0, 0, 0), (L, 0, 0), (0, 0, H), (0, 10, 0), (L, 10, 0), (0, 10, H)]
    groups = [[(0, 3, 4), (0, 4, 1)], [(0, 2, 5), (0, 5, 3)], [(1, 4, 5), (1, 5, 2)], [(0, 1, 2)], [(3, 5, 4)]]
    mdl = model((p, groups))
    issues = dfm.thin_wall_issues(mdl, dfm.wall_thickness(mdl), 0.8, 0.4)
    assert issues and all(i["severity"] == "info" and i["message"].startswith("Sharp") for i in issues)


# ----------------------------------------------------------------------
# printing
# ----------------------------------------------------------------------

def test_overhang_angle():
    up = (0, 0, 1)
    assert dfm.overhang_angle((0, 0, 1), up) == 0
    assert dfm.overhang_angle((1, 0, 0), up) == 0
    assert dfm.overhang_angle((0, 0, -1), up) == pytest.approx(90)
    s = math.sqrt(0.5)
    assert dfm.overhang_angle((s, 0, -s), up) == pytest.approx(45)


def test_a_mushroom_needs_support_and_prints_better_upside_down():
    mdl = model(box(15, 15, 0, 25, 25, 20), box(0, 0, 20, 40, 40, 25))
    st = dfm.orientation_stats(mdl, (0, 0, 1), PRINT)
    assert st["bed_area"] == pytest.approx(100) and st["overhang_area"] == pytest.approx(1600)
    assert st["support_volume"] == pytest.approx(1600 * 20, rel=0.05)
    issues, checks, extra = dfm.check_printability(mdl, dict(PRINT))
    assert [i["faces"] for i in issues if i["check"] == "overhang"] == [["Face11"]]
    assert extra["suggested_orientation"]["build_direction"] == "-Z" and extra["suggested_orientation"]["better"]
    assert extra["suggested_orientation"]["rotation"] == {"axis": [1.0, 0.0, 0.0], "angle": 180.0}
    assert "Print with -Z up" in extra["suggested_orientation"]["text"]
    auto, _, extra = dfm.check_printability(mdl, dict(PRINT, build_direction="auto"))
    assert extra["auto_orientation"] == "-Z" and extra["orientation"]["build_direction"] == "-Z"
    assert not [i for i in auto if i["check"] == "overhang" and i["value"] > 89 and i["faces"] == ["Face11"]]


def test_islands_start_in_mid_air():
    mdl = model(box(0, 0, 0, 30, 30, 2), pyramid_down(15, 15, 20, 6, 8))
    islands = dfm.find_islands(mdl, (0, 0, 1))
    assert len(islands) == 1 and islands[0]["height"] == pytest.approx(8)
    assert islands[0]["location"] == (15, 15, 8)
    # the bottom of a cup faces up: it is not an island
    cup = model(box(0, 0, 0, 20, 20, 1), box(0, 0, 1, 1, 20, 10), box(19, 0, 1, 20, 20, 10))
    assert dfm.find_islands(cup, (0, 0, 1)) == []


def test_build_volume_and_footprint():
    mdl = model(box(0, 0, 0, 230, 100, 10))
    w, d, turn = dfm.footprint(mdl, (0, 0, 1))
    assert (w, d) == (pytest.approx(230), pytest.approx(100))
    assert not dfm.fits((w, d, 10), [220, 220, 250])
    assert dfm.fits((100, 10, 230), [220, 220, 250])
    issues, _, extra = dfm.check_printability(mdl, dict(PRINT))
    vol = [i for i in issues if i["check"] == "build_volume"]
    assert vol and vol[0]["severity"] == "error" and vol[0]["value"] == 230 and vol[0]["limit"] == 220
    assert extra["suggested_orientation"]["fits"] and "fits the build volume" in extra["suggested_orientation"]["text"]
    # a footprint that only fits turned on the bed counts as fitting
    assert dfm.fits((200, 150, 10), [150, 210, 100])


def test_mesh_problems_and_skipped_checks():
    mdl = model(box(0, 0, 0, 10, 10, 10), is_mesh=True,
                info={"mesh": {"closed": False, "non_manifold": True, "components": 2}})
    issues, checks, _ = dfm.check_printability(mdl, dict(PRINT))
    closed = [i for i in issues if i["check"] == "closed"]
    assert [i["severity"] for i in closed] == ["error", "error", "info"]
    status = {c["check"]: c["status"] for c in checks}
    assert status["closed"] == "fail" and status["small_feature"] == "skipped" and status["trapped_volume"] == "skipped"


def test_trapped_volume_depends_on_the_process():
    info = {"solids": 1, "shells": 2, "open_shells": 0, "valid": True, "voids": [{"volume": 1000.0, "faces": [6, 7]}]}
    mdl = model(box(0, 0, 0, 20, 20, 20), info=info)
    sla = dict(PRINT, process="SLA", max_overhang_angle=60.0, min_wall=0.6, min_feature=0.5)
    issues, _, _ = dfm.check_printability(mdl, sla)
    trapped = [i for i in issues if i["check"] == "trapped_volume"]
    assert trapped[0]["severity"] == "error" and "drain" in trapped[0]["fix"] and trapped[0]["faces"] == ["Face7", "Face8"]
    issues, _, _ = dfm.check_printability(mdl, dict(PRINT))
    assert [i["severity"] for i in issues if i["check"] == "trapped_volume"] == ["info"]


def test_small_holes_and_pins_from_cylinders():
    cyl = [
        {"face": 0, "radius": 0.5, "axis": (0, 0, 1), "center": (5, 5, 0), "span": 180.0, "concave": True, "range": [0, 3]},
        {"face": 1, "radius": 0.5, "axis": (0, 0, -1), "center": (5, 5, 3), "span": 180.0, "concave": True, "range": [0, 3]},
        {"face": 2, "radius": 3.0, "axis": (0, 0, 1), "center": (9, 9, 0), "span": 360.0, "concave": False, "range": [0, 8]},
        {"face": 3, "radius": 0.4, "axis": (0, 0, 1), "center": (1, 1, 0), "span": 90.0, "concave": True, "range": [0, 8]},
    ]
    groups = dfm.group_cylinders(cyl)
    hole = [g for g in groups if g["faces"] == [0, 1]][0]
    assert hole["full"] and hole["length"] == pytest.approx(3) and hole["span"] == 360
    mdl = model(box(0, 0, 0, 20, 20, 3), cylinders=cyl)
    issues, _, _ = dfm.check_printability(mdl, dict(PRINT))
    small = [i for i in issues if i["check"] == "small_feature"]
    assert [(i["message"], i["faces"]) for i in small] == [("Hole ⌀1 mm is smaller than 2 mm", ["Face1", "Face2"])]


# ----------------------------------------------------------------------
# machining helpers
# ----------------------------------------------------------------------

def test_reachability_and_setups():
    # a block with a closed cavity under its top: the cavity's faces cannot be reached from anywhere
    mdl = model(box(0, 0, 0, 40, 40, 20))
    reach = dfm.reachability(mdl, dfm.AXIS_NAMES)
    top = [dirs for p, f, dirs in reach if f == 5]
    assert top and all("+Z" in d and "-Z" not in d for d in top)
    # +X sees all but the -X side (the smallest that is left out); the -X side is then seen edge-on from above
    assert dfm.greedy_cover(reach, ["+Z", "-Z", "+X", "-X", "+Y", "-Y"]) == ["+X", "+Z"]
    assert mdl.stock_faces() == set(range(6))
    issues, needed = dfm.undercut_issues(mdl, reach, ["+Z"], "cnc_milling")
    assert issues == [] and needed == []  # the faces of a stock block need no machining


def test_standard_drill_sizes():
    assert standards.standard_hole(5.5) == "M5 clearance (normal)"
    assert standards.standard_hole(6.8) == "M8 tap drill"
    assert standards.standard_hole(15.0) == "M14 clearance (close)"
    assert standards.standard_hole(7.3) == "7.3 mm drill"
    assert standards.standard_hole(16.5) == "M14 clearance (loose)"
    assert standards.standard_hole(5.37) is None and standards.standard_hole(17.2) is None
    assert standards.nearest_drills(5.37) == [5.3, 5.4]
    assert standards.nearest_drills(0.1) == [0.5]
    assert len(set(standards.STOCK_DRILLS)) == len(standards.STOCK_DRILLS) and max(standards.STOCK_DRILLS) == 20.0


def test_sheet_thickness_is_the_most_common_wall():
    thick = [(2.0, (0, 0, 0), 0, 1, 1.0)] * 50 + [(40.0, (0, 0, 0), 2, 3, 1.0)] * 10 + [(0.3, (0, 0, 0), 4, 5, 0.5)] * 30
    assert dfm.sheet_thickness(thick) == pytest.approx(2.0)
    assert dfm.sheet_thickness([]) is None


# ----------------------------------------------------------------------
# reports
# ----------------------------------------------------------------------

def test_issue_and_report_structure():
    issues = [
        dfm.issue("wall_thickness", "warning", "Wall 0.6 mm thick", value=0.6, limit=0.8, faces=[12, 3], location=(1, 2, 3),
                  fix="Thicken it."),
        dfm.issue("overhang", "error", "bad", value=90.0, limit=45.0, unit="deg", faces=[0]),
        dfm.issue("closed", "info", "2 solids"),
    ]
    assert issues[0]["faces"] == ["Face4", "Face13"] and issues[0]["edges"] == [] and issues[0]["unit"] == "mm"
    checks = [dfm.check_status("wall_thickness", "Walls", issues), dfm.check_status("bridge", "Bridges", issues, skipped="FDM only"),
              dfm.check_status("island", "Islands", issues)]
    assert [c["status"] for c in checks] == ["warn", "skipped", "pass"]
    rep = dfm.report("printability", "Box", "My box", "FDM", {"min_wall": 0.8}, issues, checks)
    assert rep["verdict"] == "fail" and rep["counts"] == {"error": 1, "warning": 1, "info": 1}
    assert [i["severity"] for i in rep["issues"]] == ["error", "warning", "info"] and [i["id"] for i in rep["issues"]] == [1, 2, 3]
    assert rep["summary"] == "Not ready for FDM printing: 1 problem and 1 warning in 2 checks."
    assert json.loads(json.dumps(rep)) == rep and "slicer" in rep["note"]
    with pytest.raises(ValueError):
        dfm.issue("x", "fatal", "nope")


def test_verdicts_and_summaries():
    ok = dfm.report("manufacturability", "B", "B", "cnc_milling", {}, [], [dfm.check_status("undercut", "U", [])])
    assert ok["verdict"] == "pass" and ok["summary"] == "Ready for 3-axis CNC milling: 1 checks passed."
    warn = dfm.report("manufacturability", "B", "B", "injection_molding", {},
                      [dfm.issue("draft", "warning", "no draft"), dfm.issue("draft", "warning", "no draft 2")], [])
    assert warn["verdict"] == "warn" and warn["summary"].startswith("Can be made by injection moulding with care: 2 warnings")


def test_alike_issues_are_merged_and_long_lists_cut():
    issues = [dfm.issue("deep_feature", "warning", "Hole ⌀3 mm is 30 mm deep", value=10.0, limit=4.0, faces=[i],
                        group="3 30", plural="%d holes ⌀3 mm are 30 mm deep") for i in range(5)]
    issues += [dfm.issue("overhang", "warning", "Face%d overhangs" % i, faces=[i], rank=-i) for i in range(12)]
    rep = dfm.report("x", "B", "B", "FDM", {}, issues, [])
    deep = [i for i in rep["issues"] if i["check"] == "deep_feature"]
    assert len(deep) == 1 and deep[0]["count"] == 5 and deep[0]["message"] == "5 holes ⌀3 mm are 30 mm deep"
    assert deep[0]["faces"] == ["Face1", "Face2", "Face3", "Face4", "Face5"]
    over = [i for i in rep["issues"] if i["check"] == "overhang"]
    assert len(over) == dfm.MAX_ISSUES_PER_CHECK + 1 and over[0]["faces"] == ["Face12"]  # worst (largest) first
    assert over[-1]["severity"] == "info" and over[-1]["more"] == 4
    assert rep["counts"]["warning"] == 1 + dfm.MAX_ISSUES_PER_CHECK and rep["counts"]["info"] == 0
    assert all("group" not in i and "plural" not in i and "rank" not in i for i in rep["issues"])


def test_format_report_as_text():
    rep = dfm.report("printability", "Box", "Bracket", "FDM", {}, [
        dfm.issue("wall_thickness", "error", "Wall 0.3 mm thick", value=0.3, limit=0.4, faces=[1, 2], edges=[4],
                  fix="Thicken it."),
        dfm.issue("overhang", "warning", "Face1 overhangs", value=90, limit=45, unit="deg", faces=[0])],
        [dfm.check_status("bridge", "Bridges", [], skipped="FDM only")],
        suggested_orientation={"text": "Print with -Z up: less support."})
    text = dfm.format_report(rep)
    assert text.splitlines()[0] == "Bracket: Not ready for FDM printing: 1 problem and 1 warning in 0 checks."
    assert "  1. ERROR wall_thickness: Wall 0.3 mm thick [0.3 mm, limit 0.4 mm] (Face2, Face3, Edge5)" in text
    assert "     fix: Thicken it." in text and "  2. WARNING overhang: Face1 overhangs [90°, limit 45°] (Face1)" in text
    assert "  - Bridges: skipped (FDM only)" in text and text.endswith("Orientation: Print with -Z up: less support.")


def test_rotation_to_put_a_direction_up():
    assert dfm.rotation_to_up((0, 0, 1)) == {"axis": [0.0, 0.0, 1.0], "angle": 0.0}
    r = dfm.rotation_to_up((1, 0, 0))
    assert r["angle"] == 90 and r["axis"] == [0.0, -1.0, 0.0]  # +X turned about -Y comes to +Z
    assert dfm.rotation_to_up((0, 0, -1))["angle"] == 180


# ----------------------------------------------------------------------
# the tools and the web app
# ----------------------------------------------------------------------

def test_tools_are_registered_with_portable_schemas():
    reg = build_registry()
    for name in ("check_printability", "check_manufacturability"):
        t = reg.get(name)
        assert t is not None and not t.mutates and not t.risky and not t.requires_gui and t.category == "inspect"
    props = reg.get("check_printability").parameters["properties"]
    assert props["build_direction"]["enum"] == ["+Z", "-Z", "+X", "-X", "+Y", "-Y", "auto"]
    assert props["process"]["enum"] == ["FDM", "SLA"]
    props = reg.get("check_manufacturability").parameters["properties"]
    assert props["process"]["enum"] == ["cnc_milling", "sheet_metal", "injection_molding"]
    assert props["setups"]["items"]["enum"] == dfm.AXIS_NAMES


def test_the_ribbon_runs_the_checks_and_the_page_shows_them():
    import os

    from cad_copilot.web.features import FEATURES
    from cad_copilot.web.service import COMMAND_TOOLS

    assert {"check_printability", "check_manufacturability"} <= set(COMMAND_TOOLS)
    assert {"check_printability", "check_manufacturability"} <= {t for f in FEATURES for t in f.tools}
    static = os.path.join(os.path.dirname(dfm.__file__), "..", "web", "static")
    with open(os.path.join(static, "index.html")) as fh:
        page = fh.read()
    # dfm.js is loaded before app.js (which starts the ribbon that calls it), its styles with the page's
    assert page.index("/static/dfm.js") < page.index("/static/app.js") and "/static/dfm.css" in page
    with open(os.path.join(static, "dfm.js")) as fh:
        js = fh.read()
    assert "window.CopilotDFM" in js and "setMarks" in js and "http" not in js.replace("https?", "")
    with open(os.path.join(static, "viewer.js")) as fh:
        assert "setMarks(marks)" in fh.read()
