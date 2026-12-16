import FreeCAD as App

doc = App.ActiveDocument

sheet = doc.addObject("Spreadsheet::Sheet", "Params")
for row, (name, value) in enumerate((("outer_diameter", "=100 mm"), ("thickness", "=12 mm"), ("bore", "=40 mm"),
                                     ("bolt_count", "=6"), ("bolt_circle", "=75 mm"), ("bolt_hole", "=9 mm")), 1):
    sheet.set("A%d" % row, name)
    sheet.set("B%d" % row, value)
    sheet.setAlias("B%d" % row, name)
doc.recompute()
body = doc.addObject("PartDesign::Body", "Flange")
disc = body.newObject("PartDesign::AdditiveCylinder", "Disc")
disc.setExpression("Radius", "Params.outer_diameter / 2")
disc.setExpression("Height", "Params.thickness")
bore = body.newObject("PartDesign::SubtractiveCylinder", "Bore")
bore.setExpression("Radius", "Params.bore / 2")
bore.setExpression("Height", "Params.thickness")
hole = body.newObject("PartDesign::SubtractiveCylinder", "BoltHole")
hole.setExpression("Radius", "Params.bolt_hole / 2")
hole.setExpression("Height", "Params.thickness")
hole.setExpression(".Placement.Base.x", "Params.bolt_circle / 2")
doc.recompute()
pattern = body.newObject("PartDesign::PolarPattern", "BoltHoles")
pattern.Originals = [hole]
pattern.Axis = (body.Origin.OriginFeatures[2], [""])  # Z axis
pattern.Angle = 360
pattern.setExpression("Occurrences", "Params.bolt_count")
body.Tip = pattern
doc.recompute()
