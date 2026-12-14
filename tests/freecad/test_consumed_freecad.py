"""A Part object that a later feature replaced (Box -> Fillet, Box -> hole cut) must not be modified again.

Targeting the hidden base by its label used to create a second feature on it, so the export held two
overlapping solids. The tools now refuse and name the object to use instead.
"""


def _step_solids(path):
    import Part

    return len(Part.read(str(path)).Solids)


def _top_face(run, obj):
    top = run("get_topology", object=obj, kind="faces", aligned="+z", at="max_z")
    return top["elements"][0]["name"]


def test_fillet_consumed_box_again_is_refused(run, doc, tmp_path):
    run("create_primitive", kind="box", length=20, width=20, height=10)
    first = run("fillet", object="Box", all_edges=True, radius=1)["created"]["name"]
    n_before = len(doc.Objects)
    res = run.raw("fillet", object="Box", all_edges=True, radius=2)
    assert res.is_error
    assert first in res.text and "Box" in res.text
    assert len(doc.Objects) == n_before
    out = run("export_file", path=str(tmp_path / "model.step"))
    assert out["objects"] == [first]
    assert _step_solids(tmp_path / "model.step") == 1


def test_hole_in_consumed_box_is_refused(run, doc, tmp_path):
    run("create_primitive", kind="box", length=20, width=20, height=10)
    run("fillet", object="Box", all_edges=True, radius=1)
    n_before = len(doc.Objects)
    res = run.raw("hole", object="Box", face="Face6", positions=[[10, 10, 10]], diameter=4, through_all=True)
    assert res.is_error and "Fillet" in res.text
    assert len(doc.Objects) == n_before
    # the result itself can still be drilled
    out = run("hole", object="Fillet", face=_top_face(run, "Fillet"), positions=[[10, 10, 10]], diameter=4,
              through_all=True)
    cut = out["created"]["name"]
    # ... and then both earlier steps point to the hole cut, the end of the chain
    for ref in ("Box", "Fillet"):
        res = run.raw("chamfer", object=ref, all_edges=True, size=0.2)
        assert res.is_error and cut in res.text
    run("export_file", path=str(tmp_path / "model.step"))
    assert _step_solids(tmp_path / "model.step") == 1


def test_other_tools_refuse_consumed_part_objects(run, doc):
    run("create_primitive", kind="box", length=20, width=20, height=10)
    run("create_primitive", kind="cylinder", radius=2, height=10, position=[10, 10, 0], label="Pin")
    run("boolean", operation="cut", base="Box", tools=["Pin"], label="Plate")
    n_before = len(doc.Objects)
    for name, args in [
        ("fillet", dict(object="Box", all_edges=True, radius=1)),
        ("shell", dict(object="Box", faces=["Face6"], thickness=1)),
        ("boolean", dict(operation="union", base="Box", tools=["Plate"])),
        ("pattern", dict(object="Box", kind="linear", count=2, spacing=30, direction="x")),
    ]:
        res = run.raw(name, **args)
        assert res.is_error, name
        assert "Plate" in res.text, (name, res.text)
    assert len(doc.Objects) == n_before
    # a cutting tool may be reused: it adds no material to the cut's result
    run("create_primitive", kind="box", length=20, width=20, height=10, position=[30, 0, 0], label="Other")
    out = run("boolean", operation="cut", base="Other", tools=["Pin"])
    assert out["created"]["solids"] == 1


def test_consumed_object_is_reported(run, doc):
    run("create_primitive", kind="box", length=20, width=20, height=10)
    fil = run("fillet", object="Box", all_edges=True, radius=1)["created"]["name"]
    run("hole", object=fil, face=_top_face(run, fil), positions=[[10, 10, 10]], diameter=4, through_all=True)
    cut = run("get_document_info")["objects"]
    by_name = {o["name"]: o for o in cut}
    assert by_name["Box"]["replaced_by"] == "Holes"
    assert by_name[fil]["replaced_by"] == "Holes"
    assert "replaced_by" not in by_name["Holes"] and "replaced_by" not in by_name["HoleTools"]


def test_export_skips_consumed_base_even_if_visible(run, doc, tmp_path):
    run("create_primitive", kind="box", length=20, width=20, height=10)
    fil = run("fillet", object="Box", all_edges=True, radius=1)["created"]["name"]
    doc.getObject("Box").Visibility = True
    out = run("export_file", path=str(tmp_path / "a.step"))
    assert out["objects"] == [fil]
    assert _step_solids(tmp_path / "a.step") == 1
    # naming both explicitly also writes the result only
    out = run("export_file", path=str(tmp_path / "b.step"), objects=["Box", fil])
    assert out["objects"] == [fil]
    assert _step_solids(tmp_path / "b.step") == 1


def test_partdesign_body_used_by_boolean_can_still_be_edited(run, doc):
    """Editing a Body upstream of a Part boolean changes the boolean's result: no duplicate, so allowed."""
    body = run("create_body", label="Plate")["created"]["name"]
    sk = run("create_sketch", body=body, plane="XY",
             geometry=[{"type": "rectangle", "corner": [0, 0], "width": 20, "height": 20}])
    run("extrude", profile=sk["created"], length=10)
    run("create_primitive", kind="cylinder", radius=2, height=10, position=[10, 10, 0], label="Pin")
    cut = run("boolean", operation="cut", base=body, tools=["Pin"])["created"]
    out = run("chamfer", object=body, all_edges=False, edges=["Edge1"], size=0.5)
    assert out["created"]["valid"]
    assert doc.getObject(cut["name"]).Shape.Volume < cut["volume"]


def test_tools_of_a_multi_tool_cut_can_be_reused(run, doc):
    """The tools of a cut are fused into a helper object first; they are still cutters, not replaced."""
    run("create_primitive", kind="box", length=20, width=20, height=10)
    run("create_primitive", kind="cylinder", radius=2, height=10, position=[5, 5, 0], label="P1")
    run("create_primitive", kind="cylinder", radius=2, height=10, position=[15, 15, 0], label="P2")
    run("boolean", operation="cut", base="Box", tools=["P1", "P2"])
    run("create_primitive", kind="box", length=20, width=20, height=10, label="Other")
    out = run("boolean", operation="cut", base="Other", tools=["P1", "P2"])
    assert out["created"]["solids"] == 1
