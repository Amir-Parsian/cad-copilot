import FreeCAD as App

doc = App.ActiveDocument

box = doc.addObject("Part::Box", "Box")
box.Length, box.Width, box.Height = 40, 30, 20
