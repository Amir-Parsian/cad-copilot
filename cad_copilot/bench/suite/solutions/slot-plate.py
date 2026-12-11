import FreeCAD as App
import Part

doc = App.ActiveDocument

V = App.Vector
plate = Part.makeBox(60, 30, 5)
slot = Part.makeBox(20, 8, 5, V(20, 11, 0))
slot = slot.fuse([Part.makeCylinder(4, 5, V(20, 15, 0)), Part.makeCylinder(4, 5, V(40, 15, 0))])
doc.addObject("Part::Feature", "SlotPlate").Shape = plate.cut(slot).removeSplitter()
