import FreeCAD as App

doc = App.ActiveDocument

mass = doc.Objects[0].Shape.Volume / 1000.0 * 2.70
answer = "At 2.70 g/cm³ the part weighs about %.1f g." % mass
