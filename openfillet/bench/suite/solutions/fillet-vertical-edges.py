import FreeCAD as App
import Part

doc = App.ActiveDocument

box = Part.makeBox(60, 40, 20)
vertical = [e for e in box.Edges if abs(e.BoundBox.ZLength - 20) < 1e-9]
doc.addObject("Part::Feature", "Box").Shape = box.makeFillet(5, vertical)
