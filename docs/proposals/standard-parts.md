# Standard parts library: fasteners, bearings and profiles

**Branch:** `feature/standard-parts` · **Area:** tools · **Size:** medium · **Related:**
`feature/hole-tool` (shared size tables, matching holes), `feature/assemblies` (parts as links, BOM),
`feature/materials-mass`

## Problem

Real designs contain screws, nuts, washers, bearings, dowel pins and extrusion profiles. The copilot
has to model each from primitives. That's slow, the sizes are often wrong, and the result has no
part identity: nothing says "ISO 4762 M4×12", so a BOM or a drawing can't use it.

## Goal

One tool inserts dimensionally correct standard parts at a given location (for example "in these
holes"). Each part carries metadata for BOMs, and repeated parts are links.

## Proposed design

### Tool `insert_standard_part` (mutates)

| Parameter | Notes |
|---|---|
| `category` | enum: `screw`, `nut`, `washer`, `bearing`, `pin`, `profile`. |
| `standard` | For example `ISO 4762` (socket head cap screw), `ISO 4017` (hex screw), `ISO 10642` (countersunk), `ISO 4032` (hex nut), `ISO 7089` (washer), `ISO 15` deep-groove ball bearings (`608`, `6201`, …), `ISO 8734` dowel pin. Profiles: generic slot profiles `20x20-6`, `30x30-8`, `40x40-8`. |
| `size` | `M3`, `M4`, …, or a bearing designation. |
| `length` | Screws, pins and profiles (mm). |
| `on` | Optional: a circular edge (`Part:Edge12`) or a hole feature. The part is placed coaxially and seated on the edge's face. With a counterbore, the head sits in it. |
| `position`, `axis` | Alternative to `on`. |
| `count_from_pattern` | Optional: place one at every hole of a hole feature or a pattern. |
| `label` | |

### Geometry sources

1. **Fasteners workbench, if installed** (an add-on): use its parametric objects, which give a full
   catalogue and optional modelled threads. Call it only at runtime when it's importable; don't
   bundle it. Check the add-on's licence before depending on its API.
2. **Built-in fallback (always available):** simplified but dimensionally correct geometry generated
   from tables in `cad_copilot/tools/standards.py` (shared with `feature/hole-tool`):
   - socket head cap screw: head diameter and height, hex socket, shank (no thread geometry, a
     cosmetic thread note in the metadata)
   - hex screw, countersunk screw, hex nut, washer, dowel pin
   - deep-groove ball bearing: outer and inner rings as solids (bore, outer diameter, width, chamfers)
   - slot profiles: a generic outline sketch with slot width and depth from the table, extruded to
     `length`. Use generic names only, not vendor trademarks.

### Metadata and links

- Each inserted part gets properties such as `CopilotStandard`, `CopilotSize`, `CopilotLength` and
  `CopilotPartNumber` (a string like `ISO 4762 M4x12`), plus a material when known.
- Identical parts are created once (hidden, in a `Standard parts` group) and placed as `App::Link`
  instances, which keeps files small and makes BOM counting trivial.

## Acceptance criteria

- [ ] "Put M4×12 socket head screws in the four counterbored holes" places 4 linked screws, seated
      correctly, with heads inside the counterbores.
- [ ] The built-in geometry matches table dimensions within 0.01 mm (head diameter and height,
      shank, bearing outer and inner diameter and width).
- [ ] Works without the Fasteners workbench, and uses it when installed.
- [ ] Metadata is present and readable by `feature/assemblies`' BOM, or by `get_object_details` until
      then.
- [ ] Unsupported standard and size combinations give a `ToolError` that lists the available sizes.

## Tests

- Unit tests: table integrity (monotonic sizes, required fields) and the size lookup.
- FreeCAD integration tests: each category's geometry dimensions, placement on a hole edge, links and
  counts.

## Open questions

- Should imperial sizes (UNC screws, inch bearings) be in v1?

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
