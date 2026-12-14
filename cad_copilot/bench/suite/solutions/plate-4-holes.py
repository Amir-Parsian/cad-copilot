import FreeCAD as App
import Part

doc = App.ActiveDocument

plate = Part.makeBox(80, 50, 6)
for x, y in ((8, 8), (72, 8), (8, 42), (72, 42)):
    plate = plate.cut(Part.makeCylinder(2.5, 6, App.Vector(x, y, 0)))
doc.addObject("Part::Feature", "Plate").Shape = plate.removeSplitter()
