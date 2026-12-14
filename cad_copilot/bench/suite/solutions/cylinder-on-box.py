import FreeCAD as App
import Part

doc = App.ActiveDocument

base = Part.makeBox(50, 50, 10, App.Vector(-25, -25, 0))
post = Part.makeCylinder(7.5, 30, App.Vector(0, 0, 10))
doc.addObject("Part::Feature", "Part").Shape = base.fuse(post).removeSplitter()
