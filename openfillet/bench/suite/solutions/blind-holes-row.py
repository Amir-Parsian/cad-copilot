import FreeCAD as App
import Part

doc = App.ActiveDocument

bar = Part.makeBox(100, 20, 10)
for x in (20, 35, 50, 65, 80):
    bar = bar.cut(Part.makeCylinder(3, 5, App.Vector(x, 10, 5)))
doc.addObject("Part::Feature", "Bar").Shape = bar.removeSplitter()
