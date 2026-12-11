import FreeCAD as App

doc = App.ActiveDocument

part = doc.Objects[0]
corner = [e for e in part.Shape.Edges
          if abs(e.BoundBox.XMin - 6) < 1e-9 and abs(e.BoundBox.ZMin - 6) < 1e-9 and e.BoundBox.YLength > 39]
doc.addObject("Part::Feature", "Filleted").Shape = part.Shape.makeFillet(4, corner)
part.Visibility = False
