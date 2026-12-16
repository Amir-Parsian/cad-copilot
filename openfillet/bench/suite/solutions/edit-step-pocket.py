import FreeCAD as App
import Part

doc = App.ActiveDocument

part = doc.Objects[0]
pocket = Part.makeBox(40, 20, 5, App.Vector(20, 15, 10))
doc.addObject("Part::Feature", "Pocketed").Shape = part.Shape.cut(pocket).removeSplitter()
part.Visibility = False
