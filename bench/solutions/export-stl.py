import os

import Mesh
import MeshPart

cylinder = doc.addObject("Part::Cylinder", "Cylinder")
cylinder.Radius, cylinder.Height = 10, 30
doc.recompute()
mesh = MeshPart.meshFromShape(Shape=cylinder.Shape, LinearDeflection=0.05, AngularDeflection=math.radians(5), Relative=False)
Mesh.Mesh(mesh).write(os.path.join(workdir, "part.stl"))
