cube = Part.makeBox(40, 40, 40)
sphere = Part.makeSphere(12, App.Vector(20, 20, 40))
doc.addObject("Part::Feature", "Cube").Shape = cube.cut(sphere)
