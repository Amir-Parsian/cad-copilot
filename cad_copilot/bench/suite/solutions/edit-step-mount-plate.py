import FreeCAD as App
import Part

doc = App.ActiveDocument

V = App.Vector
part = doc.Objects[0]
plate = part.Shape.copy()
corners = [e for e in plate.Edges if e.Curve.__class__.__name__ == "Line"
           and abs(e.BoundBox.XLength) < 1e-6 and abs(e.BoundBox.YLength) < 1e-6
           and e.BoundBox.XMin in (0, 120) and e.BoundBox.YMin in (0, 80)]
plate = plate.makeFillet(10, corners)
plate = plate.cut(Part.makeCylinder(20, 10, V(60, 40, 0)))
for x, y in ((10, 10), (110, 10), (10, 70), (110, 70)):
    plate = plate.cut(Part.makeCylinder(5.5, 6.5, V(x, y, 3.5)))
for x in (30, 90):
    plate = plate.cut(Part.makeCylinder(4, 10, V(x, 40, 0)))
doc.addObject("Part::Feature", "MountPlate").Shape = plate.removeSplitter()
part.Visibility = False
