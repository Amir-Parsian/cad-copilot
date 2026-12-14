import FreeCAD as App
import Part

doc = App.ActiveDocument

plate = Part.makeBox(70, 50, 4)
holes = [Part.makeCylinder(3, 4, App.Vector(x, y, 0)) for x in (12.5, 27.5, 42.5, 57.5) for y in (10, 25, 40)]
doc.addObject("Part::Feature", "Plate").Shape = plate.cut(Part.makeCompound(holes)).removeSplitter()
