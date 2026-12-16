import FreeCAD as App
import Part

doc = App.ActiveDocument

V = App.Vector
part = doc.Objects[0]
gusset = Part.Face(Part.makePolygon([V(6, 17.5, 6), V(36, 17.5, 6), V(6, 17.5, 36), V(6, 17.5, 6)])).extrude(V(0, 5, 0))
shape = part.Shape.fuse(gusset)
for y in (10, 30):
    shape = shape.cut(Part.makeCylinder(3.3, 6, V(45, y, 0)))
    shape = shape.cut(Part.makeCylinder(3.3, 6, V(0, y, 28), V(1, 0, 0)))
doc.addObject("Part::Feature", "Bracket").Shape = shape.removeSplitter()
part.Visibility = False
