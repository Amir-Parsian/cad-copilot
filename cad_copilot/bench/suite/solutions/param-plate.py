import FreeCAD as App

doc = App.ActiveDocument

sheet = doc.addObject("Spreadsheet::Sheet", "Params")
sheet.set("A1", "thickness")
sheet.set("B1", "=8 mm")
sheet.setAlias("B1", "thickness")
plate = doc.addObject("Part::Box", "Plate")
plate.Length, plate.Width = 100, 60
plate.setExpression("Height", "Params.thickness")
