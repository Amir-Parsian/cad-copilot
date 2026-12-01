# Hole tool: clearance, counterbore, countersink and tapped holes

**Branch:** `feature/hole-tool` · **Area:** tools · **Size:** medium · **Related:**
`feature/standard-parts` (shares the size tables), `feature/techdraw-drawings` (hole callouts),
`feature/export-macro`

## Problem

There's no hole tool. To make holes, the model sketches circles (`create_sketch`) and cuts them
(`pocket`, in `cad_copilot/tools/modeling_tools.py`). That's how the README example "Add four M3
mounting holes 5 mm from each corner" is done today. This has several drawbacks:

- The model has to know or guess standard sizes: M3 clearance (3.2 / 3.4 / 3.6 mm), tap drill
  (2.5 mm), counterbore for an ISO 4762 screw (6.5 mm, 3.3 mm deep).
- Counterbores and countersinks need several features or a revolved profile, which means more steps
  and more ways to fail.
- Design intent is lost. Nothing records that a hole is "M3 tapped", so drawings, BOMs and later
  edits can't use it.
- FreeCAD's PartDesign Hole feature, which models exactly this, isn't used.

## Goal

One `hole` tool that creates standard and custom holes at given positions on a face. In PartDesign
it creates a real `PartDesign::Hole`; in the Part (CSG) workflow it cuts an equivalent solid. Size
data comes from built-in tables.

## Proposed design

### Tool `hole` (mutates, category `modify`)

Parameters (portable schema):

| Parameter | Type | Notes |
|---|---|---|
| `object` | string | Target: a Body or a Part solid. |
| `face` | string | Planar face to drill into, for example `Face6`. The hole axis is the face's inward normal. |
| `positions` | array of [x, y, z] | Global points on the face. The model gets them from `measure` or `get_topology`, and they're projected onto the face. |
| `size` | string | `M1.6` … `M24`, or `custom`. UNC/UNF can come in v2. |
| `kind` | enum | `clearance`, `tapped`, `plain` (plain uses `diameter`). |
| `fit` | enum | Clearance fit per ISO 273: `close`, `normal` (default), `loose`. |
| `diameter` | number | For `plain` or `custom`. |
| `depth` / `through_all` | number / boolean | Like `pocket`. |
| `head` | enum | `none`, `counterbore`, `countersink`. Defaults come from the size, for example ISO 4762 counterbore and ISO 10642 countersink. |
| `head_diameter`, `head_depth`, `countersink_angle` | number | Optional overrides. |
| `model_thread` | boolean | Model the thread geometry (slow) instead of a cosmetic thread. Default false. |
| `drill_point` | enum | `flat` or `angled` (118°) for blind holes. |
| `label` | string | |

### Implementation

- **PartDesign:** create a sketch on `face` with one circle per position (convert global positions
  into sketch coordinates through the sketch's placement). Then create a `PartDesign::Hole` with that
  profile and set `ThreadType`, `ThreadSize`, `ThreadFit`, `Threaded`, `ModelThread`, `HoleCutType`,
  `HoleCutDiameter`, `HoleCutDepth`, `HoleCutCountersinkAngle`, `DepthType`, `Depth`, `DrillPoint`
  and `DrillPointAngle`. Property names and enum values differ between FreeCAD 0.21, 1.0 and later.
  Set them through the existing `_set_if` helper, and check the enum values with
  `getEnumerationsOfProperty` before assigning.
- **Part (CSG):** build one tool solid per position (a cylinder, plus a counterbore cylinder or a
  countersink cone, plus an optional drill-point cone). Fuse them and cut them from the target with
  `Part::Cut`, as `pocket` does outside a Body. Store the design intent in custom properties on the
  result, for example `CopilotHoles` as JSON text, so drawings and BOMs can read it.
- Check that each position lies on the face (`face.isInside(point, tol, True)`). Otherwise raise
  `ToolError`, saying which point is off and giving the face's bounding box.
- The result lists the holes created, the drill diameter used, the thread (if any), the head
  dimensions and the depth, plus the usual `describe()` summary. Verify the result by counting the
  new cylindrical faces with the expected radius.

### Size tables: `cad_copilot/tools/standards.py`

Pure data: metric coarse pitch, tap drill (ISO 2306 / common practice), clearance per ISO 273
(close, normal, loose), counterbore diameter and depth for ISO 4762, and countersink diameter for
ISO 10642. Document the sources in comments. `feature/standard-parts` will reuse this module.

### Prompt

Add the tool to the guidance in `SYSTEM_PROMPT`, for example: "Use `hole` for screw holes, tapped
holes, counterbores and countersinks instead of sketch-and-pocket."

## Acceptance criteria

- [ ] "Add four M3 holes, counterbored for socket head screws, 5 mm from the corners of the top face"
      works in both workflows. The removed volume matches the analytic value within 0.1%.
- [ ] "M5 tapped hole, 10 mm deep" creates a `PartDesign::Hole` with `ThreadSize = M5` and a 4.2 mm
      drill, and the thread is cosmetic by default.
- [ ] A position off the face produces a clear `ToolError`, and the document is unchanged.
- [ ] Works on FreeCAD 0.21 (best effort), 1.0 and the latest release. CI covers 1.0 and latest.

## Tests

- Unit tests for `standards.py` lookups and the fit and size validation.
- FreeCAD integration tests in `tests/freecad/test_tools_freecad.py`: clearance, counterbore,
  countersink, tapped, through-all and blind holes, in both PartDesign and Part workflows.

## Open questions

- Include UNC/UNF and pipe threads in v1 or v2?

## Project conventions (apply to every PR on this branch)

- `cad_copilot/` uses only the Python standard library, because it runs inside FreeCAD's bundled
  Python. It must keep working on Python 3.8.
- Nothing imports FreeCAD at module import time. Tools reach it through `FreeCADContext`
  (`cad_copilot/tools/fc.py`), so everything except the GUI can be unit-tested with plain Python.
- Tool schemas stay within the portable subset that `cad_copilot/tools/registry.py` enforces (no
  union types, no free-form objects), so every provider accepts them. Tools return compact, factual
  data the model can verify, and raise `ToolError` with a message that tells the model how to fix the
  call.
- Tools that change the document set `mutates=True`: each call becomes one undo step and is rolled
  back automatically if it fails or leaves invalid features. Anything that can cause harm outside the
  document sets `risky=True`, so the user approves it.
- Unit tests go in `tests/` and run without FreeCAD (use `FakeHttp` from `tests/conftest.py` and the
  fakes in `tests/test_web.py`). Integration tests go in `tests/freecad/`; CI runs them on FreeCAD 1.0
  and on the latest release. `python -m pyflakes cad_copilot InitGui.py` must pass.
- Update `README.md` and `docs/architecture.md` for user-visible or architectural changes.
- This file describes the work. In the PR that completes it, delete the file or turn it into user
  documentation.
