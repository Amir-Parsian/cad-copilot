# The state after all three turns: 15 mm thick, five holes 25 mm apart, R6 corners, 1 mm hole chamfers.
import FreeCAD as App
import Part

doc = App.ActiveDocument

V = App.Vector
bar = Part.makeBox(120, 40, 15)
corners = [e for e in bar.Edges if abs(e.BoundBox.XLength) < 1e-6 and abs(e.BoundBox.YLength) < 1e-6]
bar = bar.makeFillet(6, corners)
for x in (10, 35, 60, 85, 110):
    bar = bar.cut(Part.makeCylinder(4, 15, V(x, 20, 0)))
    bar = bar.cut(Part.makeCone(4, 5, 1, V(x, 20, 14)))  # 1 x 45 degree chamfer at the top of the hole
doc.addObject("Part::Feature", "Bar").Shape = bar.removeSplitter()
