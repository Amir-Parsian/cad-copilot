import os

cube = doc.addObject("Part::Box", "Cube")
cube.Length = cube.Width = cube.Height = 30
doc.recompute()
cube.Shape.exportStep(os.path.join(workdir, "cube.step"))
