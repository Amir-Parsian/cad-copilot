import FreeCAD as App
import Part

doc = App.ActiveDocument

cup = Part.makeCylinder(25, 60).cut(Part.makeCylinder(22.5, 57.5, App.Vector(0, 0, 2.5)))
doc.addObject("Part::Feature", "Cup").Shape = cup
