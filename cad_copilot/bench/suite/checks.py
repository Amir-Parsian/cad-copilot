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
