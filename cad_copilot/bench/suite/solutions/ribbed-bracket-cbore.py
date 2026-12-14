import FreeCAD as App
import Part

doc = App.ActiveDocument

V = App.Vector
bracket = Part.makeBox(80, 50, 8).fuse(Part.makeBox(8, 50, 60))
for y0 in (0, 44):
    rib = Part.Face(Part.makePolygon([V(8, y0, 8), V(48, y0, 8), V(8, y0, 48), V(8, y0, 8)])).extrude(V(0, 6, 0))
    bracket = bracket.fuse(rib)
for y in (15, 35):
    bracket = bracket.cut(Part.makeCylinder(3.3, 8, V(62, y, 0)))
    bracket = bracket.cut(Part.makeCylinder(5.5, 4, V(62, y, 4)))
    bracket = bracket.cut(Part.makeCylinder(3.3, 8, V(0, y, 40), V(1, 0, 0)))
doc.addObject("Part::Feature", "Bracket").Shape = bracket.removeSplitter()
