"""Inch holes and meshes (STL) against a real FreeCAD: measure, repair, convert to a solid, edit."""

import json
import math

import pytest

PI = math.pi
IN = 25.4


def approx(x, rel=1e-6):
    return pytest.approx(x, rel=rel, abs=1e-6)


# ----------------------------------------------------------------------
# inch holes
# ----------------------------------------------------------------------

def _plate(run, workflow, length=60.0, width=40.0, height=20.0):
    if workflow == "PartDesign":
        obj = run("create_body", label="Plate")["created"]["name"]
        sk = run("create_sketch", body=obj, plane="XY",
                 geometry=[{"type": "rectangle", "corner": [0, 0], "width": length, "height": width}])
        run("extrude", profile=sk["created"], length=height)
    else:
        obj = run("create_primitive", kind="box", length=length, width=width, height=height,
                  label="Plate")["created"]["name"]
    top = run("get_topology", object=obj, kind="faces", aligned="+z", at="max_z")["elements"][0]["name"]
    return obj, top


@pytest.mark.parametrize("workflow", ["PartDesign", "Part"])
def test_inch_tapped_hole_with_thread_depth(run, doc, workflow):
    obj, top = _plate(run, workflow)
    out = run("hole", object=obj, face=top, positions=[[30, 20, 20]], size="1/4-20", kind="tapped",
              depth="1/2 in", thread_depth=0.375, units="in")
    assert out["workflow"] == workflow and out["size"] == "1/4-20 UNC" and out["drill"] == "#7"
    assert out["thread"]["designation"] == "1/4-20 UNC-2B" and out["thread"]["tpi"] == 20
    assert out["inch"] == {"drill_diameter": 0.201, "depth": 0.5, "thread_depth": 0.375}
    assert out["callout"] == "Ø.201 ↧.50, 1/4-20 UNC-2B ↧.375"
    rad = 0.201 * IN / 2
    assert out["removed_volume"] == approx(PI * rad * rad * 12.7, rel=1e-3)
    feat = doc.getObject(out["created"]["name"])
    intent = json.loads(feat.CopilotHoles)
    assert intent["size"] == "1/4-20 UNC" and intent["thread_depth"] == approx(9.525)
    if workflow == "PartDesign":
        assert feat.TypeId == "PartDesign::Hole" and feat.ThreadType == "UNC" and feat.ThreadSize == "1/4"
        assert feat.ThreadClass == "2B" and feat.Threaded is True and feat.Diameter.Value == approx(0.201 * IN)
        assert feat.ThreadDepthType == "Dimension" and feat.ThreadDepth.Value == approx(9.525)


@pytest.mark.parametrize("workflow", ["PartDesign", "Part"])
def test_inch_clearance_counterbore_and_countersink(run, doc, workflow):
    obj, top = _plate(run, workflow, height=0.5 * IN)
    z = 0.5 * IN
    out = run("hole", object=obj, face=top, positions=[[10, 10, z], [50, 10, z]], size="#10-32", head="counterbore",
              through_all=True)
    assert out["drill_standard"] == "ASME B18.2.8 normal" and out["drill"] == "#2"
    assert out["head"]["standard"] == "ASME B18.3 socket head cap screw"
    d, D, h = 0.221 * IN, 0.375 * IN, 0.200 * IN
    one = PI * (D / 2) ** 2 * h + PI * (d / 2) ** 2 * (z - h)
    assert out["removed_volume"] == approx(2 * one, rel=1e-3)
    feat = doc.getObject(out["created"]["name"])
    if workflow == "PartDesign":
        assert feat.ThreadType == "UNF" and feat.ThreadSize == "#10" and feat.HoleCutType == "Counterbore"
        assert feat.HoleCutDiameter.Value == approx(D) and feat.Diameter.Value == approx(d)
    target = obj if workflow == "PartDesign" else out["created"]["name"]
    top = run("get_topology", object=target, kind="faces", aligned="+z", at="max_z")["elements"][0]["name"]
    out = run("hole", object=target, face=top, positions=[[30, 30, z]], size="1/4-20 UNC", head="countersink",
              through_all=True)
    assert out["head"]["angle"] == 82 and out["head"]["standard"] == "ASME B18.3 flat head socket cap screw"
    R, r = 0.541 * IN / 2, 0.281 * IN / 2
    hc = (R - r) / math.tan(math.radians(41))
    expected = PI * hc / 3 * (R * R + R * r + r * r) + PI * r * r * (z - hc)
    assert out["removed_volume"] == approx(expected, rel=1e-3)


@pytest.mark.parametrize("workflow", ["PartDesign", "Part"])
def test_drawing_prints_inch_callouts(run, doc, workflow):
    obj, top = _plate(run, workflow, height=1.0 * IN)
    z = 1.0 * IN
    corners = [[6, 6, z], [54, 6, z], [6, 34, z], [54, 34, z]]
    run("hole", object=obj, face=top, positions=corners, size="1/4-20", head="counterbore", through_all=True)
    target = obj if workflow == "PartDesign" else "Holes"
    top = run("get_topology", object=target, kind="faces", aligned="+z", at="max_z")["elements"][0]["name"]
    run("hole", object=target, face=top, positions=[[30, 20, z]], size="1/4-20", kind="tapped", depth=0.5,
        thread_depth=0.38, units="in")
    run("create_drawing", views=["front", "top"])
    dims = run("add_dimensions")
    callouts = sorted(g["callout"] for g in dims["hole_groups"])
    assert callouts == ["4× Ø.281 THRU ⌴ Ø.438 ↧.266", "Ø.201 ↧.50, 1/4-20 UNC-2B ↧.38"], callouts
    assert all(g["status"] == "dimensioned" for g in dims["hole_groups"])


def test_lengths_with_units_reach_the_tools(run, doc):
    box = run("create_primitive", kind="box", length="2 in", width="1 in", height="0.5 in")
    assert box["created"]["size"] == [50.8, 25.4, 12.7]


# ----------------------------------------------------------------------
# meshes
# ----------------------------------------------------------------------

@pytest.fixture
def stl_box(tmp_path):
    """A 40 x 30 x 10 mm box as an STL file (12 triangles)."""
    import Mesh
    import Part

    path = str(tmp_path / "box.stl")
    Mesh.Mesh(Part.makeBox(40, 30, 10).tessellate(0.1)).write(path)
    return path


@pytest.fixture
def stl_plate_with_hole(tmp_path, App):
    import Mesh
    import Part

    shape = Part.makeBox(40, 30, 10).cut(Part.makeCylinder(5, 10, App.Vector(20, 15, 0)))
    path = str(tmp_path / "plate.stl")
    Mesh.Mesh(shape.tessellate(0.05)).write(path)
    return path, shape.Volume


def _import(run, path):
    out = run("import_file", path=path)
    assert out["count"] == 1
    return out["objects"][0]["name"]


def test_measure_and_describe_a_mesh(run, doc, stl_box):
    name = _import(run, stl_box)
    out = run("measure", a=name)
    assert out["kind"] == "mesh" and out["triangles"] == 12 and out["size"] == [40, 30, 10]
    assert out["volume"] == approx(12000) and out["area"] == approx(2 * (1200 + 400 + 300))
    assert out["closed"] and out["manifold"] and out["consistent_normals"] and out["watertight"]
    assert out["self_intersecting"] is False and out["problems"] == [] and out["center_of_mass"] == [20, 15, 5]
    check = run("check_geometry", object=name)
    assert check["ok"] and check["errors"] is None
    details = run("get_object_details", object=name)
    text = json.dumps(details)
    assert '"triangles": 12' in text and '"closed": true' in text
    res = run.raw("measure", a=name + ":Face1")
    assert res.is_error and "triangles, no faces" in res.text
    # material and mass of a closed mesh
    run("set_material", objects=[name], material="PLA")
    out = run("measure", a=name)
    assert out["material"].startswith("PLA") and out["mass_g"] == approx(12000 * 1.24e-3, rel=0.05)
    mass = run("mass_properties", objects=[name], density=1000)
    assert mass["volume_mm3"] == approx(12000) and mass["mass_g"] == approx(12.0)
    assert mass["center_of_mass_mm"] == [20, 15, 5]
    # the inertia of the mesh's solid equals that of the same box made as a solid
    box = run("create_primitive", kind="box", length=40, width=30, height=10)
    solid = run("mass_properties", objects=[box["created"]["name"]], density=1000)
    for key in ("principal_moments_kg_mm2", "inertia_tensor_kg_mm2"):
        flat = (lambda x: [v for row in x for v in row]) if key.startswith("inertia") else list
        assert flat(mass[key]) == pytest.approx(flat(solid[key]), rel=1e-6, abs=1e-9), key


def test_repair_an_open_mesh_then_convert(run, doc, App, stl_box):
    import Mesh

    name = _import(run, stl_box)
    obj = doc.getObject(name)
    broken = obj.Mesh.copy()
    broken.removeFacets([0, 1])  # a hole: one side of the box is open
    broken.addMesh(Mesh.Mesh([[App.Vector(0, 0, 0), App.Vector(40, 0, 0), App.Vector(40, 0, 0)]]))  # degenerate
    obj.Mesh = broken
    doc.recompute()
    out = run("measure", a=name)
    assert not out["closed"] and not out["watertight"] and out["open_edges"] == 4 and "volume" not in out
    assert any("not closed" in p for p in out["problems"])
    check = run("check_geometry", object=name)
    assert not check["ok"] and "repair_mesh" in check["hint"]
    res = run.raw("mesh_to_solid", object=name)
    assert res.is_error and "not watertight" in res.text and "repair_mesh" in res.text
    assert len(doc.Objects) == 1  # nothing was added
    res = run.raw("mass_properties", objects=[name], density=1000)
    assert res.is_error and "not closed" in res.text

    fixed = run("repair_mesh", object=name)
    assert fixed["ok"] and fixed["after"]["watertight"] and fixed["after"]["volume"] == approx(12000)
    steps = {s["step"]: s for s in fixed["steps"]}
    assert steps["fill_holes"]["triangles"] >= 2
    assert fixed["after"]["triangles"] == 12  # the degenerate triangle is gone, the hole is filled
    out = run("mesh_to_solid", object=name)
    assert out["faces"] == 6 and out["valid"] and out["volume"] == approx(12000) and "note" not in out


def test_convert_an_stl_box_and_drill_fillet_and_cut_it(run, doc, App, stl_box):
    name = _import(run, stl_box)
    out = run("mesh_to_solid", object=name, label="Block")
    solid = out["created"]["name"]
    assert out["faces"] == 6 and out["faces_before_refine"] == 12 and out["volume"] == approx(12000)
    assert out["created"]["solids"] == 1 and out["created"]["valid"] and out["created"]["label"] == "Block"
    assert doc.getObject(name).Visibility is False
    # drill an inch hole into the converted STL
    top = run("get_topology", object=solid, kind="faces", aligned="+z", at="max_z")["elements"][0]["name"]
    hole = run("hole", object=solid, face=top, positions=[[20, 15, 10]], size="#10-32", kind="tapped", through_all=True)
    rad = 0.159 * IN / 2
    assert hole["removed_volume"] == approx(PI * rad * rad * 10, rel=1e-3)
    # fillet its vertical edges and cut a pocket with a boolean
    vertical = run("get_topology", object=hole["created"]["name"], kind="edges", aligned="z")["elements"]
    corner_edges = [e["name"] for e in vertical if e.get("type") == "Line"][:4]
    fil = run("fillet", object=hole["created"]["name"], edges=corner_edges, radius=2)
    assert fil["created"]["valid"]
    cyl = run("create_primitive", kind="cylinder", radius=3, height=20, position=[6, 6, -5])
    cut = run("boolean", operation="cut", base=fil["created"]["name"], tools=[cyl["created"]["name"]])
    assert cut["created"]["valid"] and cut["created"]["volume"] < fil["created"]["volume"]
    # and it exports as STEP now
    from cad_copilot.tools.io_tools import export_objects

    assert export_objects(run.ctx, [doc.getObject(cut["created"]["name"])], str(App.getUserAppDataDir()) +
                          "/copilot_test_block.step") > 0


def test_convert_keeps_curved_areas_faceted_and_checks_the_volume(run, doc, stl_plate_with_hole):
    path, volume = stl_plate_with_hole
    name = _import(run, path)
    out = run("mesh_to_solid", object=name)
    assert out["valid"] and out["volume"] == approx(volume, rel=2e-3)
    # the flat faces merge (top, bottom, four sides); the hole's wall keeps the mesh's facets
    assert out["faces"] < out["faces_before_refine"] / 3 and "curved areas keep the mesh's flat facets" in out["note"]
    shape = doc.getObject(out["created"]["name"]).Shape
    big = sorted(shape.Faces, key=lambda f: -f.Area)[:6]
    assert all(type(f.Surface).__name__ == "Plane" for f in big)
    assert sum(f.Area for f in big) == approx(2 * (1200 - PI * 25) + 2 * (400 + 300), rel=1e-3)
    res = run.raw("mesh_to_solid", object=name, max_triangles=10)
    assert res.is_error and "max_triangles" in res.text


def test_edit_mesh_scale_boolean_decimate(run, doc, App, stl_box, tmp_path):
    import Mesh

    name = _import(run, stl_box)
    out = run("edit_mesh", object=name, operation="scale", factor=2)
    assert out["size"] == [80, 60, 20] and out["volume"] == approx(96000) and out["about"] == [20, 15, 5]
    run("undo")
    assert run("measure", a=name)["size"] == [40, 30, 10]
    out = run("edit_mesh", object=name, operation="scale", factor=25.4, about="origin")
    assert out["size"] == approx([1016, 762, 254])
    run("undo")
    # a boolean with a solid tool
    cyl = run("create_primitive", kind="cylinder", radius=5, height=30, position=[20, 15, -10])
    out = run("edit_mesh", object=name, operation="boolean", boolean="difference", tool=cyl["created"]["name"])
    assert out["closed"] and out["watertight"] and out["method"] == "solid"
    assert out["volume"] == approx(12000 - PI * 25 * 10, rel=0.01)
    assert doc.getObject(name).Visibility is False and out["created"]["type"] == "Mesh::Feature"
    # a mesh tool: union with a second box
    other = doc.addObject("Mesh::Feature", "Other")
    other.Mesh = Mesh.Mesh(__import__("Part").makeBox(10, 10, 10, App.Vector(35, 25, 5)).tessellate(0.1))
    doc.recompute()
    out = run("edit_mesh", object=name, operation="boolean", boolean="union", tool="Other")
    assert out["watertight"] and out["volume"] == approx(12000 + 1000 - 5 * 5 * 5, rel=1e-3)
    # decimate a fine sphere
    sphere = doc.addObject("Mesh::Feature", "Ball")
    sphere.Mesh = Mesh.createSphere(10, 60)
    doc.recompute()
    before = sphere.Mesh.CountFacets
    out = run("edit_mesh", object="Ball", operation="decimate", reduction=0.5, tolerance=0.5)
    assert out["triangles"] < before and out["closed"]
    res = run.raw("edit_mesh", object=cyl["created"]["name"], operation="scale", factor=2)
    assert res.is_error and "not a mesh" in res.text
