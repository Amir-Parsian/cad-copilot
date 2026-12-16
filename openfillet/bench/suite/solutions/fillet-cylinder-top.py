import FreeCAD as App
import Part

doc = App.ActiveDocument

cylinder = Part.makeCylinder(20, 25)
top = [e for e in cylinder.Edges if e.BoundBox.ZMin > 25 - 1e-9 and e.Curve.__class__.__name__ == "Circle"]
doc.addObject("Part::Feature", "Cylinder").Shape = cylinder.makeFillet(4, top)
