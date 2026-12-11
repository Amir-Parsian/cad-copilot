import FreeCAD as App
import Part

doc = App.ActiveDocument

V = App.Vector
profile = Part.makePolygon([V(0, 0, 0), V(10, 0, 0), V(10, 0, 30), V(6, 0, 30), V(6, 0, 50), V(0, 0, 50), V(0, 0, 0)])
shaft = Part.Face(profile).revolve(V(0, 0, 0), V(0, 0, 1), 360)
doc.addObject("Part::Feature", "Shaft").Shape = Part.Solid(Part.Shell(shaft.Faces)) if not shaft.Solids else shaft
