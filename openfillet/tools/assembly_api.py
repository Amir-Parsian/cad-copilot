"""Adapter for FreeCAD's Assembly workbench.

The Assembly workbench (FreeCAD 1.0+) has no stable public Python API: its joints are
Python feature objects defined in ``Mod/Assembly/JointObject.py``, and their reference
format changed after 1.0 (1.0 roots a reference at the assembly, with paths such as
``"Link001.Face3"``; later releases root it at the part, with ``"Face3"``). Everything
that touches that API lives here, so the tools in ``assembly_tools.py`` stay
version-independent.

Without the workbench (FreeCAD 0.21), an ``App::Part`` container stands in for an
assembly: parts can be added and checked, but there is no solver, so no joints.

FreeCAD and the workbench modules are imported lazily.
"""

from __future__ import annotations

import importlib
import math
from typing import Any, List, Optional, Tuple

ASSEMBLY_TYPE = "Assembly::AssemblyObject"
JOINT_GROUP_TYPE = "Assembly::JointGroup"
CONTAINER_TYPES = (ASSEMBLY_TYPE, "App::Part")

# tool name -> FreeCAD JointType
JOINT_TYPES = {
    "fixed": "Fixed",
    "revolute": "Revolute",
    "cylindrical": "Cylindrical",
    "slider": "Slider",
    "ball": "Ball",
    "distance": "Distance",
    "parallel": "Parallel",
    "perpendicular": "Perpendicular",
    "angle": "Angle",
    "rack_pinion": "RackPinion",
    "gears": "Gears",
}

# Degrees of freedom each joint type removes (for the Gruebler estimate of what is left).
CONSTRAINED_DOF = {
    "Fixed": 6, "Revolute": 5, "Cylindrical": 4, "Slider": 5, "Ball": 3, "Distance": 1, "Parallel": 2,
    "Perpendicular": 1, "Angle": 1, "RackPinion": 1, "Screw": 1, "Gears": 1, "Belt": 1,
}

# Joints whose two coordinate systems end up parallel, so that 'aligned' / 'opposed' means something,
# and that FreeCAD's "Reverse" flips.
ORIENTED_JOINTS = ("Fixed", "Revolute", "Cylindrical", "Slider")

# Solver return codes (AssemblyObject.solve docstring).
SOLVE_ERRORS = {
    -1: "solver error",
    -2: "redundant constraints",
    -3: "conflicting constraints",
    -4: "over-constrained",
    -5: "malformed constraints",
    -6: "no part is grounded",
}


# Objects in an assembly that are not parts: origins, datums, sketches, spreadsheets.
_NOT_PARTS = ("App::Origin", "App::Line", "App::Plane", "App::Point", "App::LocalCoordinateSystem", "Sketcher::",
              "Spreadsheet::", "Part::Datum", "PartDesign::Plane", "PartDesign::Line", "PartDesign::Point",
              "PartDesign::CoordinateSystem")


def _modules():
    import JointObject  # type: ignore
    import UtilsAssembly  # type: ignore

    return JointObject, UtilsAssembly


def solver_available(doc) -> bool:
    """True if this FreeCAD has the Assembly workbench (an assembly type and its joint module)."""
    try:
        importlib.import_module("AssemblyApp")  # registers the assembly types
        _modules()
        return ASSEMBLY_TYPE in doc.supportedTypes()
    except Exception:
        return False


def supported_joint_types() -> List[str]:
    try:
        return list(_modules()[0].JointTypes)
    except Exception:
        return []


def is_container(obj) -> bool:
    return obj is not None and obj.TypeId in CONTAINER_TYPES


def has_solver(obj) -> bool:
    return obj is not None and obj.TypeId == ASSEMBLY_TYPE


# ----------------------------------------------------------------------
# structure
# ----------------------------------------------------------------------

def create(doc, label: str, gui: bool = False):
    """A new assembly (or, without the workbench, an App::Part container)."""
    if solver_available(doc):
        asm = doc.addObject(ASSEMBLY_TYPE, "Assembly")
        asm.Type = "Assembly"
        asm.newObject(JOINT_GROUP_TYPE, "Joints")
    else:
        asm = doc.addObject("App::Part", "Assembly")
    if label:
        asm.Label = label
    return asm


def joint_group(asm, create: bool = False):
    for o in getattr(asm, "Group", []) or []:
        if o.TypeId == JOINT_GROUP_TYPE:
            return o
    if create and has_solver(asm):
        return asm.newObject(JOINT_GROUP_TYPE, "Joints")
    return None


def is_joint(obj) -> bool:
    return hasattr(obj, "JointType") and hasattr(obj, "Reference1")


def is_ground(obj) -> bool:
    return hasattr(obj, "ObjectToGround")


def components(asm) -> List[Any]:
    """The assembly's direct parts: links, sub-assemblies and shapes (no joints, origins or groups)."""
    out = []
    for o in getattr(asm, "Group", []) or []:
        t = o.TypeId
        if t.startswith("Assembly::") and t.endswith("Group"):
            continue  # joint, view and BOM groups
        if t.startswith(_NOT_PARTS):
            continue
        if is_joint(o) or is_ground(o):
            continue
        if t in CONTAINER_TYPES or t in ("App::Link", "App::LinkGroup") or hasattr(o, "Shape") or t.startswith("Mesh::"):
            out.append(o)
    return out


def grounded(asm) -> List[Any]:
    group = joint_group(asm)
    if group is None:
        return []
    return [o.ObjectToGround for o in group.Group if is_ground(o) and o.ObjectToGround is not None]


def joints(asm) -> List[Any]:
    group = joint_group(asm)
    return [o for o in group.Group if is_joint(o)] if group is not None else []


def joint_type(joint) -> str:
    return str(joint.JointType)


def is_active(joint) -> bool:
    if hasattr(joint, "Suppressed"):
        return not joint.Suppressed
    return bool(getattr(joint, "Activated", True))


# ----------------------------------------------------------------------
# references
# ----------------------------------------------------------------------

def make_ref(asm, part, element: str):
    """A joint reference to ``element`` ("Face3", or "" for the part's origin) of a part of ``asm``."""
    path = "%s.%s" % (part.Name, element)
    _, utils = _modules()
    convert = getattr(utils, "getComponentReference", None)
    if convert is None:  # FreeCAD 1.0: rooted at the assembly, full path
        return [asm, [path, path]]
    comp, sub = convert(asm, asm, path)
    if comp is None:
        raise ValueError("%s is not a part of %s" % (part.Name, asm.Name))
    return [comp, [sub, sub]]


def ref_part(asm, ref) -> Optional[Any]:
    """The part of ``asm`` that a joint reference points into."""
    if not ref or len(ref) != 2 or ref[0] is None:
        return None
    root, subs = ref[0], ref[1]
    if root is not asm and root.Name != asm.Name:
        return root
    sub = subs[0] if subs else ""
    names = {o.Name for o in getattr(asm, "Group", []) or []}
    for name in sub.split("."):
        if name in names:
            return asm.Document.getObject(name)
    return None


def ref_element(ref) -> str:
    if not ref or len(ref) != 2 or not ref[1]:
        return ""
    return str(ref[1][0]).split(".")[-1]


def joint_parts(asm, joint) -> Tuple[Optional[Any], Optional[Any]]:
    return ref_part(asm, joint.Reference1), ref_part(asm, joint.Reference2)


def side_of(asm, joint, part) -> int:
    """1 or 2: which of the joint's references is on ``part`` (FreeCAD may swap them)."""
    a, b = joint_parts(asm, joint)
    if a is part:
        return 1
    if b is part:
        return 2
    return 1


# ----------------------------------------------------------------------
# joints
# ----------------------------------------------------------------------

def ground(asm, part, gui: bool = False):
    JointObject, _ = _modules()
    group = joint_group(asm, create=True)
    g = group.newObject("App::FeaturePython", "GroundedJoint")
    JointObject.GroundedJoint(g, part)
    if gui and getattr(g, "ViewObject", None) is not None:
        try:
            JointObject.ViewProviderGroundedJoint(g.ViewObject)
        except Exception:  # pragma: no cover - cosmetic
            pass
    return g


def new_joint(asm, ftype: str, label: str = "", gui: bool = False):
    JointObject, _ = _modules()
    types = list(JointObject.JointTypes)
    if ftype not in types:
        raise ValueError("this FreeCAD has no %s joint (available: %s)" % (ftype, ", ".join(types)))
    group = joint_group(asm, create=True)
    joint = group.newObject("App::FeaturePython", "Joint")
    JointObject.Joint(joint, types.index(ftype))
    joint.Label = label or ftype
    if gui and getattr(joint, "ViewObject", None) is not None:
        try:
            JointObject.ViewProviderJoint(joint.ViewObject)
        except Exception:  # pragma: no cover - cosmetic
            pass
    return joint


def set_values(joint, distance: Optional[float] = None, angle: Optional[float] = None,
               distance2: Optional[float] = None) -> None:
    """The joint's own parameters: Distance (distance, pitch radius), Distance2, and Angle (degrees)."""
    if distance is not None:
        joint.Distance = float(distance)
    if distance2 is not None:
        joint.Distance2 = float(distance2)
    if angle is not None:
        if hasattr(joint, "Angle"):
            joint.Angle = float(angle)
        else:  # FreeCAD 1.0 keeps the angle joint's value (degrees) in Distance
            joint.Distance = float(angle)


def connect(joint, ref_a, ref_b) -> None:
    """Attach both references; FreeCAD pre-positions the free part and solves."""
    joint.Proxy.setJointConnectors(joint, [ref_a, ref_b])


def set_offset(joint, side: int, offset: float = 0.0, angle: float = 0.0) -> None:
    """Offset (along) and rotate (about) the Z axis of one joint coordinate system."""
    App = _app()
    setattr(joint, "Offset%d" % side, App.Placement(App.Vector(0, 0, float(offset)), App.Rotation(float(angle), 0, 0)))


def flip(joint) -> None:
    """FreeCAD's "Reverse": turn the free part over so the joint axes point the other way."""
    joint.Proxy.flipOnePart(joint)


def solve(asm) -> int:
    return int(asm.solve())


def is_connected(asm, part) -> bool:
    try:
        return bool(asm.isPartConnected(part))
    except Exception:
        return False


def global_placement_of(asm, part):
    """Global placement of a direct part of ``asm``."""
    App = _app()
    try:
        return App.GeoFeature.getGlobalPlacementOf(part, asm, part.Name + ".")
    except Exception:
        base = asm.getGlobalPlacement() if hasattr(asm, "getGlobalPlacement") else asm.Placement
        return base.multiply(part.Placement)


def jcs_global(asm, joint, side: int):
    """Global placement of one joint coordinate system (its Z axis is the joint axis)."""
    part = ref_part(asm, getattr(joint, "Reference%d" % side))
    local = getattr(joint, "Placement%d" % side)
    if part is None:
        return local
    return global_placement_of(asm, part).multiply(local)


def remaining_dof(asm) -> int:
    """Gruebler estimate: 6 per ungrounded part minus what each active joint removes (redundancy ignored)."""
    parts = components(asm)
    fixed = {o.Name for o in grounded(asm)}
    free = [p for p in parts if p.Name not in fixed]
    removed = sum(CONSTRAINED_DOF.get(joint_type(j), 0) for j in joints(asm) if is_active(j))
    return max(0, 6 * len(free) - removed)


def check_joint(asm, joint, tol: float = 1e-3) -> List[str]:
    """Problems with a solved joint: what its coordinate systems should satisfy but don't."""
    jt = joint_type(joint)
    p1, p2 = jcs_global(asm, joint, 1), jcs_global(asm, joint, 2)
    App = _app()
    z1, z2 = p1.Rotation.multVec(App.Vector(0, 0, 1)), p2.Rotation.multVec(App.Vector(0, 0, 1))
    x1, x2 = p1.Rotation.multVec(App.Vector(1, 0, 0)), p2.Rotation.multVec(App.Vector(1, 0, 0))
    problems = []
    if jt in ("Fixed", "Revolute", "Ball"):
        gap = p1.Base.sub(p2.Base).Length
        if gap > tol:
            problems.append("the joint points are %.4g mm apart" % gap)
    if jt in ("Fixed", "Revolute", "Cylindrical", "Slider", "Parallel"):
        if z1.cross(z2).Length > 1e-6:
            problems.append("the joint axes are %.4g deg out of line" % _angle(z1, z2, line=True))
    if jt in ("Cylindrical", "Slider"):
        d = p2.Base.sub(p1.Base)
        off = d.sub(z1 * d.dot(z1)).Length
        if off > tol:
            problems.append("the axes are %.4g mm apart" % off)
    if jt in ("Fixed", "Slider") and abs(abs(x1.dot(x2)) - 1.0) > 1e-6:
        problems.append("the parts are turned %.4g deg about the joint axis" % _angle(x1, x2, line=True))
    if jt == "Perpendicular" and abs(z1.dot(z2)) > 1e-6:
        problems.append("the axes are at %.4g deg instead of 90" % _angle(z1, z2))
    return problems


def _angle(u, v, line: bool = False) -> float:
    c = max(-1.0, min(1.0, u.dot(v) / (u.Length * v.Length or 1.0)))
    a = math.degrees(math.acos(c))
    return min(a, 180.0 - a) if line else a


def _app():
    import FreeCAD  # type: ignore

    return FreeCAD
