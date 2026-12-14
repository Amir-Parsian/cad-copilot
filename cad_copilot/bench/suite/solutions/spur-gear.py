# Module 2, 24 teeth, 20 degree involute teeth, 12 mm wide, 12 mm bore; one tooth centred on +X.
import math

import FreeCAD as App
import Part

doc = App.ActiveDocument

V = App.Vector
m, z, alpha = 2.0, 24, math.radians(20)
rp = m * z / 2.0
rb, ra, rf = rp * math.cos(alpha), rp + m, rp - 1.25 * m


def inv(a):
    return math.tan(a) - a


half = math.pi / (2 * z) + inv(alpha)  # half the tooth's angular thickness at the base circle


def flank_angle(r):
    return half - inv(math.acos(min(1.0, rb / r)))


def polar(r, a):
    return V(r * math.cos(a), r * math.sin(a), 0)


edges = []
pitch = 2 * math.pi / z
for k in range(z):
    c = k * pitch
    lower = [polar(rb + (ra - rb) * i / 20.0, c - flank_angle(rb + (ra - rb) * i / 20.0)) for i in range(21)]
    upper = [polar(rb + (ra - rb) * i / 20.0, c + flank_angle(rb + (ra - rb) * i / 20.0)) for i in range(20, -1, -1)]
    edges.append(Part.LineSegment(polar(rf, c - half), lower[0]).toShape())
    spline = Part.BSplineCurve()
    spline.interpolate(lower)
    edges.append(spline.toShape())
    edges.append(Part.Arc(lower[-1], polar(ra, c), upper[0]).toShape())
    spline = Part.BSplineCurve()
    spline.interpolate(upper)
    edges.append(spline.toShape())
    edges.append(Part.LineSegment(upper[-1], polar(rf, c + half)).toShape())
    edges.append(Part.Arc(polar(rf, c + half), polar(rf, c + pitch / 2), polar(rf, c + pitch - half)).toShape())
gear = Part.Face(Part.Wire(Part.__sortEdges__(edges))).extrude(V(0, 0, 12))
doc.addObject("Part::Feature", "Gear").Shape = gear.cut(Part.makeCylinder(6, 12))
