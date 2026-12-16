import FreeCAD as App
import Part

doc = App.ActiveDocument

V = App.Vector
shell = Part.makeBox(100, 60, 40).cut(Part.makeBox(95, 55, 37, V(2.5, 2.5, 3)))
for x, y in ((8, 8), (92, 8), (8, 52), (92, 52)):
    boss = Part.makeCylinder(4, 32, V(x, y, 3)).cut(Part.makeCylinder(1.25, 12, V(x, y, 23)))
    shell = shell.fuse(boss)
lip_cut = Part.makeBox(100, 60, 3, V(0, 0, 37)).cut(Part.makeBox(97.4, 57.4, 3, V(1.3, 1.3, 37)))
doc.addObject("Part::Feature", "EnclosureBase").Shape = shell.cut(lip_cut).removeSplitter()
