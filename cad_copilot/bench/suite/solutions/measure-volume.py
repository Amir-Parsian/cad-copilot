import FreeCAD as App

doc = App.ActiveDocument

answer = "The volume is %.2f mm³." % doc.Objects[0].Shape.Volume
