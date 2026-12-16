import FreeCAD as App

doc = App.ActiveDocument

sheet = doc.addObject("Spreadsheet::Sheet", "Params")
for row, (name, value) in enumerate((("length", 50), ("width", 30), ("height", 20)), start=1):
    sheet.set("A%d" % row, name)
    sheet.set("B%d" % row, "=%d mm" % value)
    sheet.setAlias("B%d" % row, name)
box = doc.addObject("Part::Box", "Box")
for prop, name in (("Length", "length"), ("Width", "width"), ("Height", "height")):
    box.setExpression(prop, "Params." + name)
