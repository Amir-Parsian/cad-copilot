import FreeCAD as App
import Part

doc = App.ActiveDocument

V = App.Vector
plate = Part.makeBox(80, 40, 10)
for x in (20, 60):
    plate = plate.cut(Part.makeCylinder(5.1, 10, V(x, 20, 0)))
doc.addObject("Part::Feature", "BasePlate").Shape = plate.removeSplitter()
for i, x in enumerate((20, 60)):
    doc.addObject("Part::Feature", "Pin%d" % (i + 1)).Shape = Part.makeCylinder(5, 25, V(x, 20, -5))
answer = "Each 10 mm pin sits in a 10.2 mm hole: a radial clearance of 0.1 mm (0.2 mm on the diameter)."
