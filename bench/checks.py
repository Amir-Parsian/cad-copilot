"""Custom checks for benchmark tasks ("type": "python").

Each function runs inside FreeCAD after a run, as ``function(env, **args)`` with the task's
``args``. ``env`` has:

* ``App``          the FreeCAD module
* ``doc``          the active document
* ``objects``      the result objects (visible top-level solids)
* ``shape``        their combined shape (global placement), or None
* ``text``         the copilot's final answer
* ``workdir``      the run's working folder (exported files)
* ``description``  the measured description (see ``cad_copilot.bench.checks.empty_description``)

Return ``True``/``False`` or ``(ok, "detail")``. Raised exceptions count as failures. Keep FreeCAD
imports inside the functions: task files are validated without FreeCAD.
"""

import math

_AXES = {"x": (1, 0, 0), "y": (0, 1, 0), "z": (0, 0, 1), "+x": (1, 0, 0), "+y": (0, 1, 0), "+z": (0, 0, 1),
         "-x": (-1, 0, 0), "-y": (0, -1, 0), "-z": (0, 0, -1)}


def _f(x):
    return "%g" % round(x, 4)


def hole_positions(env, radius, positions, tol=0.01):
    """Holes of ``radius`` along Z sit at ``positions`` ([x, y] from the result's bounding-box minimum).

    The order does not matter, and every hole of that radius must be listed.
    """
    desc = env.description
    bb = desc.get("bbox")
    if not bb:
        return False, "no geometry"
    found = []
    for c in desc.get("cylinders") or []:
        if abs(c["radius"] - radius) > 1e-3 or not c.get("hole"):
            continue
        if abs(abs(c["axis"][2]) - 1) > 1e-6:
            continue
        found.append((c["point"][0] - bb["min"][0], c["point"][1] - bb["min"][1]))
    expected = [tuple(p) for p in positions]
    shown = ", ".join("(%s, %s)" % (_f(x), _f(y)) for x, y in sorted(found)) or "none"
    if len(found) != len(expected):
        return False, "%d holes of r=%s at %s; expected %d" % (len(found), _f(radius), shown, len(expected))
    unmatched = list(found)
    for ex, ey in expected:
        hit = next((p for p in unmatched if abs(p[0] - ex) <= tol and abs(p[1] - ey) <= tol), None)
        if hit is None:
            return False, "no hole at (%s, %s); holes at %s" % (_f(ex), _f(ey), shown)
        unmatched.remove(hit)
    return True, "holes at %s" % shown


def planar_face(env, normal, area=None, center=None, rel=0.001, tol=0.01):
    """A planar face whose outward normal is ``normal`` ("+z", "-x", ...), with ``area`` (within ``rel``)
    and/or center of mass ``center`` ([x, y, z] within ``tol``)."""
    if env.shape is None:
        return False, "no geometry"
    App = env.App
    want = App.Vector(*_AXES[normal])
    seen = []
    for face in env.shape.Faces:
        if type(face.Surface).__name__ != "Plane":
            continue
        u0, u1, v0, v1 = face.ParameterRange
        n = face.normalAt((u0 + u1) / 2, (v0 + v1) / 2)
        if n.dot(want) < 1 - 1e-6:
            continue
        com = face.CenterOfMass
        seen.append("area %s at (%s, %s, %s)" % (_f(face.Area), _f(com.x), _f(com.y), _f(com.z)))
        if area is not None and abs(face.Area - area) > rel * area:
            continue
        if center is not None and any(abs(a - b) > tol for a, b in zip((com.x, com.y, com.z), center)):
            continue
        return True, "face with area %s at (%s, %s, %s)" % (_f(face.Area), _f(com.x), _f(com.y), _f(com.z))
    what = " ".join(x for x in ("area %s" % _f(area) if area is not None else "",
                                "at (%s)" % ", ".join(_f(c) for c in center) if center is not None else "") if x)
    return False, "no %s face %s; %s faces: %s" % (normal, what, normal, "; ".join(seen[:8]) or "none")


def surface_count(env, surface, count):
    """Exactly ``count`` faces whose surface type is ``surface`` (Plane, Cylinder, Cone, Sphere, Toroid, ...)."""
    if env.shape is None:
        return False, "no geometry"
    types = {}
    for face in env.shape.Faces:
        name = type(face.Surface).__name__
        types[name] = types.get(name, 0) + 1
    n = types.get(surface, 0)
    detail = "%d %s face(s); faces: %s" % (n, surface, ", ".join("%s %d" % kv for kv in sorted(types.items())))
    return n == count, detail


def distance_between_holes(env, radius, distance, tol=0.01):
    """Two holes of ``radius`` along Z whose axes are ``distance`` apart."""
    holes = [c for c in env.description.get("cylinders") or [] if abs(c["radius"] - radius) <= 1e-3 and c.get("hole")]
    if len(holes) != 2:
        return False, "%d holes of r=%s" % (len(holes), _f(radius))
    (x1, y1, _), (x2, y2, _) = holes[0]["point"], holes[1]["point"]
    d = math.hypot(x2 - x1, y2 - y1)
    return abs(d - distance) <= tol, "holes %s mm apart" % _f(d)


def bolt_circle(env, radius, count, pcd, center=(0, 0), start_angle=None, tol=0.02):
    """``count`` holes of ``radius`` along Z, equally spaced on a circle of diameter ``pcd`` around
    ``center`` ([x, y] in document coordinates). ``start_angle`` (degrees from +X) fixes the first hole."""
    holes = [c for c in env.description.get("cylinders") or []
             if abs(c["radius"] - radius) <= 1e-3 and c.get("hole") and abs(abs(c["axis"][2]) - 1) <= 1e-6]
    cx, cy = center
    pts = [(c["point"][0] - cx, c["point"][1] - cy) for c in holes]
    shown = ", ".join("(%s, %s)" % (_f(x + cx), _f(y + cy)) for x, y in sorted(pts)) or "none"
    if len(pts) != count:
        return False, "%d holes of r=%s at %s; expected %d" % (len(pts), _f(radius), shown, count)
    for x, y in pts:
        if abs(math.hypot(x, y) - pcd / 2.0) > tol:
            return False, "hole at (%s, %s) is %s mm from the centre; expected %s" % (
                _f(x + cx), _f(y + cy), _f(math.hypot(x, y)), _f(pcd / 2.0))
    angles = sorted(math.degrees(math.atan2(y, x)) % 360.0 for x, y in pts)
    step = 360.0 / count
    arc_tol = math.degrees(tol / (pcd / 2.0)) + 1e-6
    for a, b in zip(angles, angles[1:] + [angles[0] + 360.0]):
        if abs((b - a) - step) > arc_tol:
            return False, "holes are not equally spaced (angles %s)" % ", ".join(_f(x) for x in angles)
    if start_angle is not None:
        if not any(abs(((a - start_angle + 180.0) % 360.0) - 180.0) <= arc_tol for a in angles):
            return False, "no hole at %s degrees (angles %s)" % (_f(start_angle), ", ".join(_f(x) for x in angles))
    return True, "%d holes of r=%s on a %s mm circle" % (count, _f(radius), _f(pcd))


def ring_crossings(env, radius, z, count, center=(0, 0), samples=1440):
    """Walking once around the circle of ``radius`` at height ``z`` (around ``center`` [x, y]) passes
    through the material ``count`` separate times: the teeth of a gear, the spokes of a wheel."""
    if env.shape is None:
        return False, "no geometry"
    App = env.App
    solids = env.shape.Solids
    cx, cy = center
    inside = []
    for k in range(samples):
        a = 2 * math.pi * (k + 0.5) / samples
        p = App.Vector(cx + radius * math.cos(a), cy + radius * math.sin(a), z)
        inside.append(any(s.isInside(p, 1e-6, True) for s in solids))
    if all(inside):
        return False, "the circle of r=%s at z=%s is entirely inside the material" % (_f(radius), _f(z))
    runs = sum(1 for k in range(samples) if inside[k] and not inside[k - 1])
    return runs == count, "%d separate pieces of material on the circle r=%s at z=%s" % (runs, _f(radius), _f(z))


def section_faces(env, z, count, area=None, rel=0.002):
    """A horizontal cut at height ``z`` gives ``count`` separate regions (fins, ribs, walls), with total
    ``area`` (within ``rel``) if given."""
    if env.shape is None:
        return False, "no geometry"
    import Part

    App = env.App
    bb = env.shape.BoundBox
    size = 4 * max(bb.XLength, bb.YLength, 1.0)
    plane = Part.makePlane(size, size, App.Vector(bb.Center.x - size / 2, bb.Center.y - size / 2, z))
    faces = []
    for s in env.shape.Solids:
        faces += s.common(plane).Faces
    total = sum(f.Area for f in faces)
    detail = "%d region(s) with area %s at z=%s" % (len(faces), _f(total), _f(z))
    if len(faces) != count:
        return False, detail + "; expected %d" % count
    if area is not None and abs(total - area) > rel * area:
        return False, detail + "; expected area %s" % _f(area)
    return True, detail


def clearance(env, min_gap, max_gap=None, pairs=None):
    """The result's solids do not overlap, and the smallest gap between any two of them (or the
    ``pairs`` of solid indices given) is at least ``min_gap`` (and at most ``max_gap``)."""
    solids = env.shape.Solids if env.shape is not None else []
    if len(solids) < 2:
        return False, "%d solid(s): nothing to check clearance between" % len(solids)
    idx = pairs or [(i, j) for i in range(len(solids)) for j in range(i + 1, len(solids))]
    smallest = None
    for i, j in idx:
        a, b = solids[i], solids[j]
        if a.BoundBox.intersect(b.BoundBox):
            common = a.common(b).Volume
            if common > 1e-6:
                return False, "solids %d and %d overlap by %s mm³" % (i + 1, j + 1, _f(common))
        d = a.distToShape(b)[0]
        if smallest is None or d < smallest[0]:
            smallest = (d, i, j)
    d, i, j = smallest
    detail = "smallest gap %s mm (solids %d and %d)" % (_f(d), i + 1, j + 1)
    ok = d >= min_gap - 1e-6 and (max_gap is None or d <= max_gap + 1e-6)
    return ok, detail if ok else detail + "; expected %s%s" % (
        _f(min_gap), " to %s" % _f(max_gap) if max_gap is not None else " or more")
