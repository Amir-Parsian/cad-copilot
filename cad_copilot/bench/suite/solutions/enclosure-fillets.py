import FreeCAD as App
import Part

doc = App.ActiveDocument

# Fillet the outside vertical edges, then shell (the inner corners get 1 mm radii).
box = Part.makeBox(60, 40, 20)
vertical = [e for e in box.Edges if abs(e.BoundBox.ZLength - 20) < 1e-9]
rounded = box.makeFillet(3, vertical)
top = [f for f in rounded.Faces if f.BoundBox.ZMin > 20 - 1e-9]
doc.addObject("Part::Feature", "Enclosure").Shape = rounded.makeThickness(top, -2, 1e-3)
