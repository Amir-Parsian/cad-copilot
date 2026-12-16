import FreeCAD as App
import Part

doc = App.ActiveDocument

box = Part.makeBox(60, 40, 20)
top = [f for f in box.Faces if f.BoundBox.ZMin > 20 - 1e-9]
doc.addObject("Part::Feature", "Tray").Shape = box.makeThickness(top, -2, 1e-3)
