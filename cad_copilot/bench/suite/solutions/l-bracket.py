import FreeCAD as App
import Part

doc = App.ActiveDocument

V = App.Vector
profile = Part.makePolygon([V(0, 0, 0), V(50, 0, 0), V(50, 0, 5), V(5, 0, 5), V(5, 0, 30), V(0, 0, 30), V(0, 0, 0)])
doc.addObject("Part::Feature", "Bracket").Shape = Part.Face(profile).extrude(V(0, 40, 0))
