"""Drawings of models with many holes stay fast, and a time budget leaves out what does not fit."""

import time

import pytest


def holed_plate(doc, App, n):
    """A 300 x 300 x 5 plate with an n x n grid of through holes."""
    import Part

    step = 300.0 / n
    holes = [Part.makeCylinder(step * 0.3, 5, App.Vector(step * (i + 0.5), step * (j + 0.5), 0))
             for i in range(n) for j in range(n)]
    obj = doc.addObject("Part::Feature", "Plate")
    obj.Shape = Part.makeBox(300, 300, 5).cut(Part.makeCompound(holes))
    doc.recompute()
    return obj


def test_plate_with_many_holes_is_drawn_and_dimensioned_quickly(run, doc, App, tmp_path):
    holed_plate(doc, App, 15)  # 225 holes; before the fix: about 15 s + 11 s, now about 5 s + 1 s
    t = time.time()
    page = run("create_drawing")
    t_create = time.time() - t
    assert [v["role"] for v in page["views"]] == ["front", "top", "right", "iso"]
    assert page["fits"] and "skipped" not in page
    top = next(v for v in page["views"] if v["role"] == "top")
    assert top["edges"] >= 2 * 225 + 4

    t = time.time()
    dims = run("add_dimensions")
    t_dims = time.time() - t
    by_role = {d["role"]: d for d in dims["added"]}
    assert by_role["overall:X"]["value"] == pytest.approx(300) and by_role["overall:Y"]["value"] == pytest.approx(300)
    (group,) = dims["hole_groups"]
    assert group["callout"] == "225× Ø12 THRU" and group["status"] == "dimensioned"
    # 15 x and 15 y positions are too many to dimension one by one: noted, not stacked around the view
    assert not any(r.startswith("holepos:") for r in by_role)
    assert sum("positions are not dimensioned one by one" in n for n in dims["not_dimensioned"]) == 2
    assert dims["scale"] == page["scale"] and "layout_problems" not in dims and "skipped" not in dims

    info = run("get_drawing_info")
    assert info["fits"] and len(info["dimensions"]) == len(dims["added"])
    moved = {v["name"]: v["center"] for v in info["views"]}
    assert moved != {v["name"]: v["center"] for v in page["views"]}  # views moved apart for the dimensions
    svg = run("export_drawing", path=str(tmp_path / "plate.svg"))
    assert svg["views"] == 4 and svg["dimensions"] == len(dims["added"])

    assert t_create < 15.0, "create_drawing took %.1f s" % t_create
    assert t_dims < 8.0, "add_dimensions took %.1f s" % t_dims


def test_time_budget_leaves_out_the_iso_view_and_hole_dimensions(run, doc, App):
    holed_plate(doc, App, 6)
    page = run("create_drawing", time_budget=1e-6)
    assert [v["role"] for v in page["views"]] == ["front", "top", "right"]
    assert len(page["skipped"]) == 1 and page["skipped"][0].startswith("iso view")
    assert page["time_budget_s"] == 1e-6 and page["fits"]

    dims = run("add_dimensions", time_budget=1e-6)
    assert {d["role"] for d in dims["added"]} == {"overall:X", "overall:Y", "overall:Z"}
    (group,) = dims["hole_groups"]
    assert group["status"] == "not dimensioned"
    assert dims["skipped"] == ["36× Ø30 THRU: not dimensioned, the time_budget is used up"]

    again = run("add_dimensions", time_budget=0)  # no limit
    assert again["hole_groups"][0]["status"] == "dimensioned" and "skipped" not in again
    assert sum(d["role"].startswith("holepos:") for d in again["added"]) == 12


def test_hidden_lines_survive_a_projection_that_started_before_they_were_switched_on(run, doc, App, monkeypatch):
    """A projection group projects a view as soon as it is added, in a thread where Qt runs (the GUI, and
    these tests). On a busy computer that projection can finish before the tool has switched hidden lines
    on; the views must get them all the same."""
    from cad_copilot.tools import drawing_tools

    holed_plate(doc, App, 3)
    real = drawing_tools.set_if_present

    def held_up(obj, prop, value):
        if prop == "HardHidden":
            time.sleep(0.3)  # the projection that is already running finishes meanwhile
        return real(obj, prop, value)

    monkeypatch.setattr(drawing_tools, "set_if_present", held_up)
    page = run("create_drawing", views=["front", "top", "right"])
    assert {v["role"]: v["hidden_edges"] > 0 for v in page["views"]} == {"front": True, "top": True, "right": True}
    # and none when they are not wanted
    page = run("create_drawing", views=["front", "top", "right"], hidden_lines=False)
    assert [v["hidden_edges"] for v in page["views"]] == [0, 0, 0]

