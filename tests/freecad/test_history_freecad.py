"""Undo and redo of whole turns in FreeCAD's own undo stack (the FreeCAD add-on's panel)."""


def turn(run, *steps):
    run.ctx.begin_turn()
    for name, args in steps:
        run(name, **args)


def names(doc):
    return sorted(o.Name for o in doc.Objects)


def test_undo_turn_goes_back_turn_by_turn_and_redo_turn(run, doc):
    ctx = run.ctx
    turn(run, ("create_primitive", {"kind": "box", "length": 10, "width": 10, "height": 10}))
    turn(run, ("create_primitive", {"kind": "cylinder", "radius": 2, "height": 10}),
         ("create_primitive", {"kind": "sphere", "radius": 3}))
    turn(run, ("create_primitive", {"kind": "cone", "radius1": 3, "radius2": 0, "height": 5}))
    assert len(doc.Objects) == 4

    assert ctx.undo_turn() == 1 and len(doc.Objects) == 3
    assert ctx.undo_turn() == 2 and len(doc.Objects) == 1
    assert ctx.redo_turn() == 2 and len(doc.Objects) == 3
    assert ctx.redo_turn() == 1 and len(doc.Objects) == 4
    assert ctx.redo_turn() == 0

    # undo again, then a new turn: the undone turn cannot be redone any more
    assert ctx.undo_turn() == 1 and len(doc.Objects) == 3
    turn(run, ("create_primitive", {"kind": "torus", "radius1": 5, "radius2": 1}))
    assert ctx.redo_turn() == 0 and len(doc.Objects) == 4
    assert ctx.undo_turn() == 1 and ctx.undo_turn() == 2 and ctx.undo_turn() == 1
    assert doc.Objects == [] and ctx.undo_turn() == 0


def test_undo_turn_stops_at_changes_of_the_user(run, doc):
    ctx = run.ctx
    turn(run, ("create_primitive", {"kind": "box", "length": 10, "width": 10, "height": 10}))
    turn(run, ("create_primitive", {"kind": "sphere", "radius": 3}))
    ctx.undo_turn()
    doc.openTransaction("by hand")
    doc.addObject("Part::Box", "Mine")
    doc.commitTransaction()
    assert ctx.redo_turn() == 0  # FreeCAD dropped the redo step
    assert ctx.undo_turn() == 0  # the user's own change is on top: leave it
    assert "Mine" in names(doc)
