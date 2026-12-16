import FreeCAD as App
import Part

doc = App.ActiveDocument

V = App.Vector
sink = Part.makeBox(62, 50, 4)
for k in range(11):
    sink = sink.fuse(Part.makeBox(2, 50, 20, V(6 * k, 0, 4)))
for x in (16, 46):
    sink = sink.cut(Part.makeCylinder(1.7, 4, V(x, 25, 0)))
doc.addObject("Part::Feature", "Heatsink").Shape = sink.removeSplitter()
