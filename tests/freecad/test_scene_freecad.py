"""Tessellation, colours and server-side rendering with a real FreeCAD (headless)."""

import base64
import json
import math
import os

from cad_copilot.scene.appearance import COLOR_PROPERTY
from cad_copilot.scene.png import decode_png
from cad_copilot.scene.raster import Camera, render
from cad_copilot.scene.tessellate import get_scene

DATA = os.path.join(os.path.dirname(os.path.dirname(__file__)), "data")


def test_faces_and_edges_keep_their_names(doc, ctx, App):
    import Part

    box = doc.addObject("Part::Box", "Box")
    box.Length, box.Width, box.Height = 40, 30, 10
    box.Placement = App.Placement(App.Vector(100, 0, 0), App.Rotation(App.Vector(0, 0, 1), 90))
    cyl = doc.addObject("Part::Cylinder", "Shaft")
    doc.recompute()
    scene = get_scene(ctx)
    o = scene.object("Box")
    assert (o.faces, o.edges, o.kind, o.closed) == (len(box.Shape.Faces), len(box.Shape.Edges), "shape", True)
    assert len(o.face_tris) == o.faces + 1 and o.face_tris[-1] == o.triangles
    assert len(o.face_verts) == o.faces + 1 and o.face_verts[-1] == len(o.positions) // 3
    assert len(o.edge_verts) == o.edges + 1 and o.edge_verts[-1] == len(o.edge_positions) // 3
    # every face's triangles lie on that face, in global coordinates
    for i, face in enumerate(box.Shape.Faces):
        for t in range(o.face_tris[i], o.face_tris[i + 1]):
            for k in range(3):
                v = o.indices[t * 3 + k]
                p = App.Vector(*o.positions[v * 3:v * 3 + 3])
                assert face.distToShape(Part.Vertex(p))[0] < 1e-3
    for i, edge in enumerate(box.Shape.Edges):
        start = o.edge_verts[i]
        p = App.Vector(*o.edge_positions[start * 3:start * 3 + 3])
        assert edge.distToShape(Part.Vertex(p))[0] < 1e-3
    bounds = o.bounds()
    assert abs(bounds[0] - 70) < 1e-3 and abs(bounds[4] - 40) < 1e-3  # rotated 90 degrees about Z at x=100
    assert scene.object("Shaft").faces == 3 and scene.triangles == o.triangles + scene.object("Shaft").triangles
    json.dumps(scene.payload())


def test_bodies_assemblies_and_meshes(doc, ctx, App):
    import Mesh
    import Part

    body = doc.addObject("PartDesign::Body", "Body")
    body.Placement.Base = App.Vector(0, 50, 0)
    pad = doc.addObject("PartDesign::AdditiveBox", "PBox")
    body.addObject(pad)
    part = doc.addObject("App::Part", "Assembly")
    part.Placement.Base = App.Vector(0, 0, 200)
    inner = doc.addObject("Part::Feature", "Inner")
    inner.Shape = Part.makeBox(1, 1, 1)
    part.addObject(inner)
    mesh = doc.addObject("Mesh::Feature", "Scan")
    mesh.Mesh = Mesh.Mesh(Part.makeBox(2, 2, 2, App.Vector(-10, 0, 0)).tessellate(0.1))
    doc.recompute()
    scene = get_scene(ctx)
    assert sorted(o.name for o in scene.objects) == ["Body", "Inner", "Scan"]  # the Body, not its features
    b = scene.object("Body").bounds()
    assert abs(b[1] - 50) < 1e-6 and abs(b[4] - 60) < 1e-6
    assert abs(scene.object("Inner").bounds()[2] - 200) < 1e-6  # the assembly's placement applies
    scan = scene.object("Scan")
    assert scan.kind == "mesh" and scan.triangles == 12 and scan.faces == 0


def test_cache_reuse_and_change_detection(doc, ctx):
    box = doc.addObject("Part::Box", "Box")
    other = doc.addObject("Part::Sphere", "Ball")
    other.Placement.Base.x = 50
    doc.recompute()
    first = get_scene(ctx)
    assert get_scene(ctx) is first
    # a change that FreeCAD gives the same hash code still shows up (shape hashes get reused)
    for length in (11, 12, 13, 11):
        box.Length = length
        doc.recompute()
        scene = get_scene(ctx)
        assert abs(scene.object("Box").bounds()[3] - length) < 1e-6
        assert scene.object("Ball").positions is first.object("Ball").positions  # untouched: not tessellated again
    # a colour change keeps the triangles but changes the key
    before = get_scene(ctx)
    from cad_copilot.scene.appearance import store_appearance

    store_appearance(other, (1, 0, 0))
    after = get_scene(ctx)
    assert after.key != before.key and after.object("Ball").color == (1.0, 0.0, 0.0)
    assert after.object("Ball").positions is before.object("Ball").positions
    # hidden objects leave the scene
    box.Visibility = False
    assert [o.name for o in get_scene(ctx).objects] == ["Ball"]


def test_triangle_limit_coarsens_the_tessellation(doc, ctx):
    doc.addObject("Part::Torus", "Torus")
    doc.recompute()
    fine = get_scene(ctx)
    capped = get_scene(ctx, max_triangles=fine.triangles // 3)
    assert capped.coarsened and 0 < capped.triangles <= fine.triangles // 3 and not capped.skipped
    assert json.loads(json.dumps(capped.payload()))["coarsened"] is True
    tiny = get_scene(ctx, max_triangles=4)
    assert tiny.objects == [] and "too many triangles" in tiny.skipped[0]["reason"]


def test_box_rendered_from_the_top_is_a_filled_square(doc, ctx):
    doc.addObject("Part::Box", "Box")
    doc.recompute()
    w = h = 100
    rgb = render(get_scene(ctx), Camera.standard("top"), w, h)
    px = lambda x, y: rgb[(y * w + x) * 3:(y * w + x) * 3 + 3]  # noqa: E731
    inside = sum(1 for y in range(20, 80) for x in range(20, 80) if px(x, y) != px(0, y))  # vs the background row
    assert inside == 60 * 60
    assert px(50, 2) == px(0, 2) and px(2, 50) == px(0, 50)


def test_capture_view_and_colours_without_gui(doc, ctx, run, App):
    body = doc.addObject("PartDesign::Body", "Body")
    pad = doc.addObject("PartDesign::AdditiveCylinder", "Cyl")
    body.addObject(pad)
    doc.recompute()
    # set_appearance keeps the colour on the object (on the Body for one of its features)
    assert run("set_appearance", objects=["Cyl"], color=[0.9, 0.1, 0.1], transparency=20) == {"updated": ["Body"]}
    assert COLOR_PROPERTY in body.PropertiesList and abs(body.CopilotColor[0] - 0.9) < 1e-6
    o = get_scene(ctx).object("Body")
    assert abs(o.color[0] - 0.9) < 1e-6 and abs(o.opacity - 0.8) < 1e-6

    res = run.raw("capture_view", view="top", width=320, height=256)
    assert not res.is_error, res.text
    assert json.loads(res.text)["rendered"] == "on the server"
    width, height, rgb = decode_png(base64.b64decode(res.images[0].data))
    assert (width, height) == (320, 256)
    r, g, b = rgb[(128 * 320 + 160) * 3:(128 * 320 + 160) * 3 + 3]
    assert r > 2 * g and r > 2 * b  # the red cylinder seen from the top, in the middle

    empty = App.newDocument("Empty")
    try:
        App.setActiveDocument(empty.Name)
        res = run.raw("capture_view")
        assert res.is_error and "empty" in res.text
    finally:
        App.closeDocument(empty.Name)
        App.setActiveDocument(doc.Name)
    assert "set_view" not in [s.name for s in run.reg.specs(gui_available=ctx.view_available)]


def test_import_keeps_colours_of_desktop_files(doc, ctx, run):
    res = run("import_file", path=os.path.join(DATA, "colored.FCStd"))
    assert res["count"] >= 4
    scene = get_scene(ctx)
    box, cyl, body = scene.object("Box"), scene.object("Cyl"), scene.object("Body")
    assert [round(c, 2) for c in box.color] == [0.8, 0.2, 0.1] and abs(box.opacity - 0.7) < 1e-6
    assert [round(c, 2) for c in cyl.color] == [0.1, 0.6, 0.2]
    assert [round(c, 2) for c in body.color] == [0.2, 0.3, 0.9]
    assert math.isclose(sum(scene.object("Box").bounds()[3:]), 30, abs_tol=1e-6)
