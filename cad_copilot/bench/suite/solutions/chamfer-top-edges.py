import FreeCAD as App
import Part

doc = App.ActiveDocument

block = Part.makeBox(50, 50, 20)
top = [e for e in block.Edges if e.BoundBox.ZMin > 20 - 1e-9]
doc.addObject("Part::Feature", "Block").Shape = block.makeChamfer(3, top)
