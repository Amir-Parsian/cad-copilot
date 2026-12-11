"""Importing STEP / IGES / BREP files adds real geometry, or reports an error."""

import pytest


def _shapes(doc):
    return [o for o in doc.Objects if hasattr(o, "Shape") and not o.Shape.isNull() and o.Shape.Faces]


@pytest.mark.parametrize("ext", ["igs", "iges", "step", "brep"])
def test_import_cad_adds_shape(run, doc, tmp_path, ext):
    import Part

    box = Part.makeBox(10, 20, 30)
    path = str(tmp_path / ("block." + ext))
    {"igs": box.exportIges, "iges": box.exportIges, "step": box.exportStep, "brep": box.exportBrep}[ext](path)
    out = run("import_file", path=path)
    assert out["count"] >= 1
    shapes = _shapes(doc)
    assert shapes
    assert sum(o.Shape.Volume for o in shapes) == pytest.approx(6000, rel=1e-3)
    assert {o["name"] for o in out["objects"]} >= {o.Name for o in shapes}
    assert all(o.Label == "block" for o in shapes)


@pytest.mark.parametrize("name, content", [
    ("garbage.igs", "this is not an IGES file\n"),
    ("empty.iges", ""),
    ("garbage.step", "hello world\n"),
    ("empty.stp", ""),
    ("garbage.brep", "garbage"),
])
def test_import_cad_unreadable_reports_error(run, doc, tmp_path, name, content):
    path = tmp_path / name
    path.write_text(content)
    res = run.raw("import_file", path=str(path))
    assert res.is_error, res.text
    assert name in res.text
    assert len(doc.Objects) == 0


def test_import_cad_without_faces_reports_error(run, doc, tmp_path):
    import Part

    path = str(tmp_path / "wire.brep")
    Part.makeLine((0, 0, 0), (10, 0, 0)).exportBrep(path)
    res = run.raw("import_file", path=path)
    assert res.is_error and "no solids or surfaces" in res.text
    assert len(doc.Objects) == 0
