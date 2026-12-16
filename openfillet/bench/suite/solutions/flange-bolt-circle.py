import math

import FreeCAD as App
import Part

doc = App.ActiveDocument

V = App.Vector
disc = Part.makeCylinder(75, 16)
top_edge = [e for e in disc.Edges if e.Curve.__class__.__name__ == "Circle" and abs(e.BoundBox.ZMin - 16) < 1e-6][0]
flange = disc.makeChamfer(2, [top_edge])
flange = flange.fuse(Part.makeCylinder(45, 2, V(0, 0, 16)))
flange = flange.cut(Part.makeCylinder(30, 18))
for k in range(8):
    a = math.radians(45 * k)
    flange = flange.cut(Part.makeCylinder(9, 18, V(60 * math.cos(a), 60 * math.sin(a), 0)))
doc.addObject("Part::Feature", "Flange").Shape = flange.removeSplitter()
