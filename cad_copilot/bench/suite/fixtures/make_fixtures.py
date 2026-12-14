"""Regenerate the STEP fixtures used by the edit and measurement tasks.

Run with FreeCAD's Python from the repository root:

    freecadcmd cad_copilot/bench/suite/fixtures/make_fixtures.py
    FREECAD_LIB=/path/to/freecad/lib python cad_copilot/bench/suite/fixtures/make_fixtures.py
"""

import os
import sys

if "FreeCAD" not in sys.modules:
    for d in (os.environ.get("FREECAD_LIB", ""), os.path.join(sys.prefix, "lib")):
        if d and d not in sys.path:
            sys.path.append(d)

import FreeCAD as App  # noqa: E402
import Part  # noqa: E402

V = App.Vector
HERE = os.path.dirname(os.path.abspath(__file__))


def block():
    """80 x 50 x 15 mm block with a corner at the origin."""
    return Part.makeBox(80, 50, 15)


def l_bracket():
    """L bracket: 60 x 40 x 6 mm base, 6 mm thick wall 40 mm tall at x = 0..6; sharp inside corner."""
    base = Part.makeBox(60, 40, 6)
    wall = Part.makeBox(6, 40, 40)
    return base.fuse(wall).removeSplitter()


def measure_part():
    """90 x 40 x 10 mm plate with two 8 mm through holes at (15, 10) and (70, 32)."""
    plate = Part.makeBox(90, 40, 10)
    for x, y in ((15, 10), (70, 32)):
        plate = plate.cut(Part.makeCylinder(4, 10, V(x, y, 0)))
    return plate.removeSplitter()


def mount_plate():
    """120 x 80 x 10 mm plate: four 6.6 mm through holes 10 mm from the edges, a 30 mm bore at the centre."""
    plate = Part.makeBox(120, 80, 10)
    for x, y in ((10, 10), (110, 10), (10, 70), (110, 70)):
        plate = plate.cut(Part.makeCylinder(3.3, 10, V(x, y, 0)))
    plate = plate.cut(Part.makeCylinder(15, 10, V(60, 40, 0)))
    return plate.removeSplitter()


def main():
    for name, make in (("block.step", block), ("l-bracket.step", l_bracket), ("measure-part.step", measure_part),
                       ("mount-plate.step", mount_plate)):
        shape = make()
        path = os.path.join(HERE, name)
        shape.exportStep(path)
        print("%s: volume %.4f, bbox %s" % (name, shape.Volume, shape.BoundBox))


main()
