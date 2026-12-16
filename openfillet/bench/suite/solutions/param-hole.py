import FreeCAD as App

doc = App.ActiveDocument

sheet = doc.addObject("Spreadsheet::Sheet", "Params")
sheet.set("A1", "hole_d")
sheet.set("B1", "=10 mm")
sheet.setAlias("B1", "hole_d")
block = doc.addObject("Part::Box", "Block")
block.Length, block.Width, block.Height = 80, 40, 10
hole = doc.addObject("Part::Cylinder", "Hole")
hole.Height = 10
hole.Placement.Base = App.Vector(40, 20, 0)
hole.setExpression("Radius", "Params.hole_d / 2")
cut = doc.addObject("Part::Cut", "Plate")
cut.Base, cut.Tool = block, hole
block.Visibility = hole.Visibility = False
