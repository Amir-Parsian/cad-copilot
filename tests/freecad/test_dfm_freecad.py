"""Printability and manufacturability checks on real FreeCAD parts: for every rule a part that breaks it
and one that does not (``check_printability`` and ``check_manufacturability``)."""

import pytest
import test_web_freecad

web = test_web_freecad.web  # the web app fixture, with a real FreeCAD


def part(doc, name, shape):
    obj = doc.addObject("Part::Feature", name)
    obj.Shape = shape
    doc.recompute()
    return obj


def issues(res, check=None, severity=None):
    return [i for i in res["issues"] if (check is None or i["check"] == check)
            and (severity is None or i["severity"] == severity)]


def status(res):
    return {c["check"]: c["status"] for c in res["checks"]}


@pytest.fixture
def V(App):
    return App.Vector


@pytest.fixture
def Part():
    import Part

    return Part


# ----------------------------------------------------------------------
# printing
# ----------------------------------------------------------------------

def test_plain_block_prints(run, doc, Part):
    part(doc, "Block", Part.makeBox(40, 30, 10))
    res = run("check_printability", object="Block")
    assert res["verdict"] == "pass" and res["issues"] == [] and res["process"] == "FDM"
    assert res["summary"].startswith("Ready for FDM printing")
    assert set(status(res).values()) == {"pass"} and res["orientation"]["build_direction"] == "+Z"
    assert res["orientation"]["support_volume"] == 0 and res["orientation"]["height"] == pytest.approx(10)
    assert res["parameters"]["min_wall"] == pytest.approx(0.8) and "slicer" in res["note"]


def test_tunnel_ceiling_overhang_and_bridge(run, doc, Part, V):
    part(doc, "Short", Part.makeBox(40, 20, 20).cut(Part.makeBox(8, 20, 10, V(16, 0, 0))))
    part(doc, "Long", Part.makeBox(40, 20, 20).cut(Part.makeBox(20, 20, 10, V(10, 0, 0))))
    short = run("check_printability", object="Short")
    assert short["verdict"] == "pass"  # an 8 mm ceiling bridges
    res = run("check_printability", object="Long")
    assert res["verdict"] == "warn"
    over = issues(res, "overhang")
    assert len(over) == 1 and over[0]["value"] == 90 and over[0]["limit"] == 45 and over[0]["unit"] == "deg"
    bridge = issues(res, "bridge")
    assert bridge[0]["value"] == pytest.approx(20, abs=0.5) and bridge[0]["faces"] == over[0]["faces"]
    assert len(bridge[0]["edges"]) == 2  # the two edges it is held by
    # the ceiling is the face of the cut 10 mm up, facing down
    top = run("get_topology", object="Long", kind="faces", limit=50)
    face = [f for f in top["elements"] if f["name"] == over[0]["faces"][0]][0]
    assert face["center"][2] == pytest.approx(10) and face["normal"] == pytest.approx([0, 0, -1])
    # upside down, the ceiling becomes the floor of a slot
    sug = res["suggested_orientation"]
    assert sug["build_direction"] == "-Z" and sug["better"] and sug["rotation"]["angle"] == 180
    flipped = run("check_printability", object="Long", build_direction="-Z")
    assert flipped["verdict"] == "pass"
    auto = run("check_printability", object="Long", build_direction="auto")
    assert auto["orientation"]["build_direction"] == "-Z" and auto["verdict"] == "pass"


def test_horizontal_holes(run, doc, Part, V):
    part(doc, "Small", Part.makeBox(30, 20, 20).cut(Part.makeCylinder(3, 20, V(15, 0, 10), V(0, 1, 0))))
    part(doc, "Large", Part.makeBox(30, 20, 20).cut(Part.makeCylinder(8, 20, V(15, 0, 10), V(0, 1, 0))))
    assert run("check_printability", object="Small")["verdict"] == "pass"  # a ⌀6 hole prints unsupported
    res = run("check_printability", object="Large")
    over = issues(res, "overhang", "warning")
    assert over and over[0]["value"] > 80
    assert res["suggested_orientation"]["build_direction"] in ("+Y", "-Y")


def test_islands(run, doc, Part, V):
    plate = Part.makeBox(40, 40, 5, V(0, 0, 20)).fuse(Part.makeBox(10, 40, 20))
    part(doc, "Hanging", plate.fuse(Part.makeCone(0, 5, 10, V(28, 20, 10))))
    res = run("check_printability", object="Hanging")
    island = issues(res, "island")
    assert len(island) == 1 and island[0]["value"] == pytest.approx(10, abs=0.01)
    assert island[0]["location"] == pytest.approx([28, 20, 10], abs=0.01)
    assert status(res)["island"] == "warn"
    assert issues(run("check_printability", object="Hanging", build_direction="-Z"), "island") == []


def test_thin_walls(run, doc, Part, V):
    part(doc, "Thin", Part.makeBox(30, 30, 10).cut(Part.makeBox(29.5, 29.5, 9, V(0.25, 0.25, 1))))
    part(doc, "Thick", Part.makeBox(30, 30, 10).cut(Part.makeBox(26, 26, 9, V(2, 2, 1))))
    res = run("check_printability", object="Thin")
    walls = issues(res, "wall_thickness", "error")
    assert walls and walls[0]["value"] == pytest.approx(0.25, abs=0.01) and walls[0]["limit"] == 0.8
    assert len(walls[0]["faces"]) == 2 and res["verdict"] == "fail"
    assert issues(run("check_printability", object="Thick"), "wall_thickness") == []
    # SLA resolves thinner walls
    sla = run("check_printability", object="Thin", process="SLA", min_wall=0.2)
    assert issues(sla, "wall_thickness") == []


def test_sharp_edges_are_not_thin_walls(run, doc, Part, V):
    wedge = Part.Face(Part.makePolygon([V(10, 0, 5), V(25, 0, 20), V(10, 0, 20), V(10, 0, 5)])).extrude(V(0, 20, 0))
    part(doc, "Gusset", Part.makeBox(30, 20, 5).fuse(Part.makeBox(10, 20, 20)).fuse(wedge).removeSplitter())
    res = run("check_printability", object="Gusset")
    assert res["verdict"] == "pass"
    assert [i["severity"] for i in issues(res, "wall_thickness")] == ["info"]


def test_small_pins_and_holes(run, doc, Part, V):
    base = Part.makeBox(30, 30, 3)
    part(doc, "Fine", base.fuse(Part.makeCylinder(0.5, 5, V(10, 10, 3))).cut(Part.makeCylinder(0.5, 3, V(20, 20, 0))))
    part(doc, "Coarse", base.fuse(Part.makeCylinder(2, 5, V(10, 10, 3))).cut(Part.makeCylinder(1.5, 3, V(20, 20, 0))))
    res = run("check_printability", object="Fine")
    small = sorted(i["message"] for i in issues(res, "small_feature", "warning"))
    assert small == ["Hole ⌀1 mm is smaller than 2 mm", "Pin ⌀1 mm is smaller than 2 mm"]
    assert issues(run("check_printability", object="Coarse"), "small_feature") == []
    assert issues(run("check_printability", object="Fine", process="SLA"), "small_feature") == []


def test_build_volume(run, doc, Part):
    part(doc, "Long", Part.makeBox(230, 100, 10))
    res = run("check_printability", object="Long")
    vol = issues(res, "build_volume", "error")
    assert vol and vol[0]["value"] == 230 and vol[0]["limit"] == 220
    assert res["suggested_orientation"]["build_direction"] in ("+X", "-X") and res["suggested_orientation"]["fits"]
    assert issues(run("check_printability", object="Long", build_volume=[300, 300, 300]), "build_volume") == []


def test_trapped_volume_sla_only(run, doc, Part, V):
    part(doc, "Hollow", Part.makeBox(20, 20, 20).cut(Part.makeBox(10, 10, 10, V(5, 5, 5))))
    sla = run("check_printability", object="Hollow", process="SLA")
    trapped = issues(sla, "trapped_volume", "error")
    assert trapped and trapped[0]["value"] == pytest.approx(1000, rel=1e-3) and len(trapped[0]["faces"]) == 6
    fdm = run("check_printability", object="Hollow")
    assert [i["severity"] for i in issues(fdm, "trapped_volume")] == ["info"]
    part(doc, "Solid", Part.makeBox(20, 20, 20))
    assert run("check_printability", object="Solid", process="SLA")["verdict"] == "pass"


def test_meshes(run, doc, Part, V):
    import Mesh
    import MeshPart

    tee = Part.makeBox(10, 10, 20, V(15, 15, 0)).fuse(Part.makeBox(40, 40, 5, V(0, 0, 20)))
    m = doc.addObject("Mesh::Feature", "Tee")
    m.Mesh = MeshPart.meshFromShape(Shape=tee, LinearDeflection=0.1)
    doc.recompute()
    res = run("check_printability", object="Tee")
    over = issues(res, "overhang")
    assert over and over[0]["faces"] == []  # a mesh has no named faces
    assert status(res)["closed"] == "pass" and status(res)["small_feature"] == "skipped"
    assert run("check_printability", object="Tee", build_direction="auto")["verdict"] == "pass"
    # an open mesh
    open_mesh = Mesh.Mesh([V(0, 0, 0), V(10, 0, 0), V(0, 10, 0), V(0, 0, 0), V(0, 10, 0), V(0, 0, 10)])
    o = doc.addObject("Mesh::Feature", "Open")
    o.Mesh = open_mesh
    doc.recompute()
    res = run("check_printability", object="Open")
    assert res["verdict"] == "fail" and issues(res, "closed", "error")
    # meshes cannot be checked for machining
    err = run.raw("check_manufacturability", object="Tee")
    assert err.is_error and "mesh" in err.text


# ----------------------------------------------------------------------
# CNC milling
# ----------------------------------------------------------------------

def _pocket(Part, V, r):
    p = Part.makeBox(30, 20, 10, V(15, 10, 10))
    if r:
        p = p.makeFillet(r, [e for e in p.Edges if abs(e.tangentAt(0).z) > 0.99])
    return Part.makeBox(60, 40, 20).cut(p)


def test_plain_part_mills(run, doc, Part, V):
    part(doc, "Plate", Part.makeBox(40, 30, 10).cut(Part.makeCylinder(2.75, 10, V(20, 15, 0))))
    res = run("check_manufacturability", object="Plate")
    assert res["verdict"] == "pass" and res["process"] == "cnc_milling" and res["setups_needed"] == ["+Z"]
    assert res["parameters"]["tool_diameter"] == 6


def test_pocket_corner_radius(run, doc, Part, V):
    part(doc, "R2", _pocket(Part, V, 2))
    part(doc, "R4", _pocket(Part, V, 4))
    res = run("check_manufacturability", object="R2")
    corner = issues(res, "internal_corner", "error")
    assert len(corner) == 1 and corner[0]["count"] == 4 and len(corner[0]["faces"]) == 4
    assert corner[0]["value"] == 2 and corner[0]["limit"] == 3
    assert run("check_manufacturability", object="R4")["verdict"] == "pass"
    # a 4 mm tool fits the 2 mm corners
    assert issues(run("check_manufacturability", object="R2", tool_diameter=4), "internal_corner") == []


def test_sharp_corners_and_undercuts(run, doc, Part, V):
    block = Part.makeBox(60, 40, 20)
    part(doc, "Through", block.cut(Part.makeBox(60, 6, 10, V(0, 17, 10))).cut(Part.makeBox(60, 16, 5, V(0, 12, 5))))
    part(doc, "Blind", block.cut(Part.makeBox(40, 6, 10, V(10, 17, 10))).cut(Part.makeBox(40, 16, 5, V(10, 12, 5))))
    through = run("check_manufacturability", object="Through")
    assert issues(through, "undercut") == []  # milled from the end
    sharp = issues(through, "internal_corner", "error")
    assert sharp and sharp[0]["value"] == 0 and sharp[0]["edges"]
    blind = run("check_manufacturability", object="Blind")
    under = issues(blind, "undercut", "error")
    assert under and len(under[0]["faces"]) >= 4 and status(blind)["undercut"] == "fail"


def test_setups(run, doc, Part, V):
    part(doc, "Side", Part.makeBox(40, 40, 20).cut(Part.makeCylinder(2.75, 15, V(0, 20, 10), V(1, 0, 0))))
    res = run("check_manufacturability", object="Side", setups=["+Z"])
    under = issues(res, "undercut", "warning")
    assert under and "-X" in under[0]["message"] and res["setups_needed"] == ["-X"]
    assert issues(run("check_manufacturability", object="Side", setups=["+Z", "-X"]), "undercut") == []


def test_deep_and_non_standard_holes(run, doc, Part, V):
    part(doc, "Deep", Part.makeBox(30, 30, 40).cut(Part.makeCylinder(1.5, 30, V(15, 15, 10))))
    res = run("check_manufacturability", object="Deep")
    deep = issues(res, "deep_feature", "warning")
    assert deep and deep[0]["value"] == pytest.approx(10) and deep[0]["limit"] == 4
    assert issues(run("check_manufacturability", object="Deep", max_depth_ratio=12), "deep_feature") == []
    part(doc, "Odd", Part.makeBox(30, 30, 10).cut(Part.makeCylinder(5.37 / 2, 10, V(15, 15, 0))))
    odd = issues(run("check_manufacturability", object="Odd"), "hole_size")
    assert odd and "5.37" in odd[0]["message"] and "5.3" in odd[0]["fix"] and "5.4" in odd[0]["fix"]
    part(doc, "Tapped", Part.makeBox(30, 30, 10).cut(Part.makeCylinder(4.2 / 2, 10, V(15, 15, 0))))
    assert issues(run("check_manufacturability", object="Tapped"), "hole_size") == []


def test_thin_wall_for_milling(run, doc, Part, V):
    part(doc, "Fin", Part.makeBox(40, 30, 5).fuse(Part.makeBox(40, 0.6, 15, V(0, 15, 5))))
    walls = issues(run("check_manufacturability", object="Fin"), "wall_thickness")
    assert walls and walls[0]["value"] == pytest.approx(0.6, abs=0.01) and walls[0]["limit"] == 1


def test_open_shells_are_refused(run, doc, Part):
    part(doc, "Sheet", Part.makePlane(10, 10))
    err = run.raw("check_manufacturability", object="Sheet")
    assert err.is_error and "not a solid" in err.text


# ----------------------------------------------------------------------
# injection moulding and sheet metal
# ----------------------------------------------------------------------

def test_moulding_draft_and_undercut(run, doc, Part, V):
    t = 20 * 0.0524  # 3 degrees over 20 mm
    lo = Part.makePolygon([V(0, 0, 0), V(40, 0, 0), V(40, 30, 0), V(0, 30, 0), V(0, 0, 0)])
    hi = Part.makePolygon([V(t, t, 20), V(40 - t, t, 20), V(40 - t, 30 - t, 20), V(t, 30 - t, 20), V(t, t, 20)])
    part(doc, "Drafted", Part.makeLoft([lo, hi], True))
    part(doc, "Straight", Part.makeBox(40, 30, 20))
    part(doc, "Holed", Part.makeBox(40, 30, 20).cut(Part.makeCylinder(3, 40, V(0, 15, 10), V(1, 0, 0))))
    mould = dict(process="injection_molding")
    assert run("check_manufacturability", object="Drafted", **mould)["verdict"] == "pass"
    draft = issues(run("check_manufacturability", object="Straight", **mould), "draft", "warning")
    assert draft and draft[0]["count"] == 4 and draft[0]["value"] == 0 and draft[0]["limit"] == 1
    holed = run("check_manufacturability", object="Holed", **mould)
    assert issues(holed, "undercut") and status(holed)["undercut"] == "warn"
    # pulled along X, the hole is in line with the mould opening
    assert issues(run("check_manufacturability", object="Holed", pull_direction="+X", **mould), "undercut") == []


def test_sheet_metal(run, doc, Part, V):
    def bracket(inner):
        outer = inner + 2
        flat = Part.makeBox(40, 30, 2)
        up = Part.makeBox(2, 30, 27, V(-outer, 0, outer))
        tube = Part.makeCylinder(outer, 30, V(0, 0, outer), V(0, 1, 0)).cut(
            Part.makeCylinder(inner, 30, V(0, 0, outer), V(0, 1, 0)))
        bend = tube.common(Part.makeBox(outer, 30, outer, V(-outer, 0, 0)))
        return flat.fuse(up).fuse(bend).removeSplitter()

    bad = bracket(1).cut(Part.makeCylinder(2, 2, V(36, 15, 0))).cut(Part.makeCylinder(0.75, 2, V(20, 22, 0)))
    good = bracket(2).cut(Part.makeCylinder(2, 2, V(25, 15, 0)))
    part(doc, "Bad", bad)
    part(doc, "Good", good)
    res = run("check_manufacturability", object="Bad", process="sheet_metal")
    assert status(res)["sheet"] == "pass"
    bend = issues(res, "bend_radius", "warning")
    assert bend and bend[0]["value"] == pytest.approx(1) and bend[0]["limit"] == pytest.approx(2)
    assert issues(res, "hole_size") and issues(res, "hole_edge_distance")
    good_res = run("check_manufacturability", object="Good", process="sheet_metal")
    assert good_res["verdict"] == "pass", good_res["issues"]


# ----------------------------------------------------------------------
# the web app's ribbon commands
# ----------------------------------------------------------------------

def test_ribbon_commands_check_without_changing_the_model(web, tmp_path, Part, V):
    svc, worker, provider, _ = web
    path = str(tmp_path / "tunnel.step")
    Part.makeBox(40, 20, 20).cut(Part.makeBox(20, 20, 10, V(10, 0, 0))).exportStep(path)
    pid = svc.create_project("Tunnel")["id"]
    obj = test_web_freecad.upload(svc, pid, path)["imported"]["objects"][0]
    before = svc.mesh(pid).etag
    versions = svc.history(pid)["count"]
    res = svc.run_command(pid, "check_printability", {"object": obj, "process": "FDM", "build_direction": "+Z"})
    assert res["changed"] is False and res["result"]["verdict"] == "warn"
    assert {i["check"] for i in res["result"]["issues"]} == {"overhang", "bridge"}
    res = svc.run_command(pid, "check_manufacturability", {"object": obj, "tool_diameter": "6"})
    assert res["changed"] is False and res["result"]["process"] == "cnc_milling"
    assert svc.mesh(pid).etag == before and svc.history(pid)["count"] == versions  # no new version
