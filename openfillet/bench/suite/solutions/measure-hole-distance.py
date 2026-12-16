import math

import FreeCAD as App

doc = App.ActiveDocument

holes = [f.Surface.Center for f in doc.Objects[0].Shape.Faces if f.Surface.__class__.__name__ == "Cylinder"]
answer = "The hole centers are %.3f mm apart." % math.hypot(holes[0].x - holes[1].x, holes[0].y - holes[1].y)
