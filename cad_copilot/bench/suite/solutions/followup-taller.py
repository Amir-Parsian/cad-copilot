import FreeCAD as App
import Part

doc = App.ActiveDocument

# The state after both turns: the block is 20 mm tall and the hole still goes through.
block = Part.makeBox(40, 40, 20).cut(Part.makeCylinder(5, 20, App.Vector(20, 20, 0)))
doc.addObject("Part::Feature", "Block").Shape = block.removeSplitter()
