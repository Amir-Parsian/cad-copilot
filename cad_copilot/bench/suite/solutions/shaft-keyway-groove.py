import FreeCAD as App
import Part

doc = App.ActiveDocument

V = App.Vector
shaft = Part.makeCylinder(15, 80).fuse(Part.makeCylinder(10, 40, V(0, 0, 80)))
ends = [e for e in shaft.Edges if e.Curve.__class__.__name__ == "Circle" and abs(e.BoundBox.ZMax - e.BoundBox.ZMin) < 1e-9
        and (abs(e.BoundBox.ZMin) < 1e-6 or abs(e.BoundBox.ZMin - 120) < 1e-6)]
shaft = shaft.makeChamfer(1, ends)
shaft = shaft.cut(Part.makeBox(10, 8, 50, V(11, -4, 15)))  # keyway: floor at x = 15 - 4
groove = Part.makeCylinder(10, 1.3, V(0, 0, 113.7)).cut(Part.makeCylinder(9.5, 1.3, V(0, 0, 113.7)))
doc.addObject("Part::Feature", "Shaft").Shape = shaft.cut(groove).removeSplitter()
