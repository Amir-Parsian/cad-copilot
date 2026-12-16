import FreeCAD as App
import Part

doc = App.ActiveDocument

V = App.Vector
square = Part.makePolygon([V(-20, -20, 0), V(20, -20, 0), V(20, 20, 0), V(-20, 20, 0), V(-20, -20, 0)])
circle = Part.Wire(Part.makeCircle(15, V(0, 0, 50)))
doc.addObject("Part::Feature", "Loft").Shape = Part.makeLoft([square, circle], True)
