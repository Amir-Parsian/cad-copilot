# Toleranced features at the middle of their tolerance zones.
import FreeCAD as App
import Part

doc = App.ActiveDocument

V = App.Vector
bore = (20 + 0.0105) / 2  # 20 H7: +0.021 / 0
hole = (8 + 0.0205) / 2  # 8 F7: +0.028 / +0.013
spigot = (12 - 0.0115) / 2  # 12 g6: -0.006 / -0.017
block = Part.makeBox(60, 40, 20).fuse(Part.makeCylinder(spigot, 8, V(48, 30, 20)))
block = block.cut(Part.makeCylinder(bore, 20, V(20, 20, 0))).cut(Part.makeCylinder(hole, 20, V(48, 10, 0)))
doc.addObject("Part::Feature", "LocatingBlock").Shape = block.removeSplitter()
