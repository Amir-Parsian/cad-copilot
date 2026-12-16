import os

import FreeCAD as App

doc = App.ActiveDocument
workdir = globals()["workdir"]  # the run's folder, set by the bench runner

cube = doc.addObject("Part::Box", "Cube")
cube.Length = cube.Width = cube.Height = 30
doc.recompute()
cube.Shape.exportStep(os.path.join(workdir, "cube.step"))
