import FreeCAD as App
import Part

doc = App.ActiveDocument

V = App.Vector
block = Part.makeBox(40, 40, 12)
hole = Part.makeCylinder(3.3, 12, V(20, 20, 0)).fuse(Part.makeCylinder(5.5, 6.5, V(20, 20, 5.5)))
doc.addObject("Part::Feature", "Block").Shape = block.cut(hole).removeSplitter()
