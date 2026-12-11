import FreeCAD as App
import Part
import Sketcher

__import__("PartDesign")  # registers the PartDesign feature types
doc = App.ActiveDocument

V = App.Vector
body = doc.addObject("PartDesign::Body", "Body")
xy = [f for f in body.Origin.OriginFeatures if f.Role == "XY_Plane"][0]


def rectangle_sketch(name, x0, y0, x1, y1, z):
    sketch = body.newObject("Sketcher::SketchObject", name)
    support = "AttachmentSupport" if hasattr(sketch, "AttachmentSupport") else "Support"
    setattr(sketch, support, [(xy, "")])
    sketch.MapMode = "FlatFace"
    sketch.AttachmentOffset = App.Placement(V(0, 0, z), App.Rotation())
    pts = [V(x0, y0, 0), V(x1, y0, 0), V(x1, y1, 0), V(x0, y1, 0)]
    for i in range(4):
        sketch.addGeometry(Part.LineSegment(pts[i], pts[(i + 1) % 4]))
    for i in range(4):
        sketch.addConstraint(Sketcher.Constraint("Coincident", i, 2, (i + 1) % 4, 1))
    return sketch


def pad(name, sketch, length):
    feature = body.newObject("PartDesign::Pad", name)
    feature.Profile = sketch
    feature.Length = length
    sketch.Visibility = False
    return feature


pad("Base", rectangle_sketch("BaseSketch", 0, 0, 60, 40, 0), 10)
doc.recompute()
pad("Step", rectangle_sketch("StepSketch", 0, 0, 30, 40, 10), 10)
