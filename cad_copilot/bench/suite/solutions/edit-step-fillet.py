import FreeCAD as App

doc = App.ActiveDocument

part = doc.Objects[0]
vertical = [e for e in part.Shape.Edges if abs(e.BoundBox.ZLength - 15) < 1e-9]
doc.addObject("Part::Feature", "Rounded").Shape = part.Shape.makeFillet(6, vertical)
part.Visibility = False
