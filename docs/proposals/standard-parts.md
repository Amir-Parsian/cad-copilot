# Standard parts library: fasteners, bearings and profiles

**Branch:** `feature/standard-parts` · **Area:** tools · **Size:** medium · **Related:** the hole
tool, assemblies and materials (all on `main`)

## Problem

Real designs contain screws, nuts, washers, bearings, dowel pins and extrusion profiles. The copilot
has to model each from primitives. That's slow, the sizes are often wrong, and the result has no
part identity: nothing says "ISO 4762 M4×12", so a BOM or a drawing can't use it.

## What's on `main` that this builds on

- **Size tables:** `cad_copilot/tools/standards.py` (added with the hole tool, see
  `docs/holes.md`) already has metric coarse pitches (`METRIC_COARSE`), tap drills, ISO 273
  clearances, ISO 4762 socket head dimensions (`SOCKET_HEAD`: head diameter and height), ISO 10642
  countersunk heads (`COUNTERSUNK_HEAD`), counterbore and countersink sizes, and helpers
  (`normalize_size`, `nominal_diameter`, `pitch`). Extend this module; don't start a second one.
- **Holes record their intent:** the `hole` tool (`cad_copilot/tools/hole_tools.py`) stores size,
  fit, head type and positions as JSON in a `CopilotHoles` property (`INTENT_PROPERTY`). That's what
  "put screws in these holes" should read.
- **Assemblies use links:** `add_part` (`cad_copilot/tools/assembly_tools.py`) adds parts as
  `App::Link`, and `bill_of_materials` groups links to the same part, with the columns Item, Qty,
  Part, Object, Material, Mass, Size and Source file.
- **Materials:** `assign_material()` and `resolve()` in `cad_copilot/tools/materials.py` assign a
  material, so inserted parts get a mass.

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
| `on` | Optional: a circular edge (`Part:Edge12`). The part is placed coaxially and seated on the edge's face. |
| `into_holes` | Optional: a feature made by the `hole` tool. Read its `CopilotHoles` property and place one part at every hole, seated by head type (in the counterbore, flush in the countersink, or on the face). Check that the size fits, for example an M4 screw in an M4 clearance hole, and warn otherwise. |
| `position`, `axis` | Alternative to `on` and `into_holes`. |
| `assembly` | Optional: add the parts to this assembly through the same code path as `add_part`, so the BOM groups them. |
| `label` | |

### Geometry sources

1. **Fasteners workbench, if installed** (an add-on): use its parametric objects, which give a full
   catalogue and optional modelled threads. Call it only at runtime when it's importable; don't
   bundle it. Check the add-on's licence before depending on its API.
2. **Built-in fallback (always available):** simplified but dimensionally correct geometry generated
   from tables in `cad_copilot/tools/standards.py`. Reuse `SOCKET_HEAD` and `COUNTERSUNK_HEAD`, and
   add tables for ISO 4017 hex screws, ISO 4032 nuts, ISO 7089 washers, ISO 8734 dowel pins, ISO 15
   deep-groove ball bearings and slot profiles:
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
- Assign a default material (for example steel for property class 8.8, or stainless 304 for A2) with
  `assign_material()`, so `mass_properties` and the BOM's mass column work.
- Add a "Designation" column to `bill_of_materials` (`_BOM_COLUMNS` in `assembly_tools.py`), filled
  from `CopilotPartNumber`, so the BOM reads `ISO 4762 M4x12` and not just the label.

## Acceptance criteria

- [ ] "Put M4×12 socket head screws in the four counterbored holes" places 4 linked screws, seated
      correctly, with heads inside the counterbores.
- [ ] The built-in geometry matches table dimensions within 0.01 mm (head diameter and height,
      shank, bearing outer and inner diameter and width).
- [ ] Works without the Fasteners workbench, and uses it when installed.
- [ ] `bill_of_materials` lists the screws as one row with the right quantity, designation and mass.
- [ ] Unsupported standard and size combinations give a `ToolError` that lists the available sizes.

## Tests

- Unit tests: table integrity (monotonic sizes, required fields) and the size lookup.
- FreeCAD integration tests: each category's geometry dimensions, placement on a hole edge, links and
  counts.

## Open questions

- Should imperial sizes (UNC screws, inch bearings) be in v1?

## Project conventions (apply to every PR on this branch)

These follow how the features already on `main` were delivered (holes, materials, assemblies,
drawings, DXF/SVG, the 3D viewer, context management, the MCP server and the benchmark).

- `cad_copilot/` uses only the Python standard library, because it runs inside FreeCAD's bundled
  Python. It must keep working on Python 3.8.
- Nothing imports FreeCAD at module import time. Tools reach it through `FreeCADContext`
  (`cad_copilot/tools/fc.py`), so everything except the GUI can be unit-tested with plain Python.
- Tool schemas stay within the portable subset that `cad_copilot/tools/registry.py` enforces (no
  union types, no free-form objects). Tools return compact, factual data the model can verify, and
  raise `ToolError` with a message that tells the model how to fix the call.
- Tools that change the document set `mutates=True`: each call becomes one undo step and is rolled
  back automatically if it fails or leaves invalid features. Anything that can cause harm outside the
  document sets `risky=True`, so the user approves it. `requires_gui` now means "needs a 3D view the
  user looks at" (the FreeCAD GUI or the web app's viewer). Headless rendering is available through
  `cad_copilot/scene/` (as `capture_view` uses it).
- The MCP server (`cad_copilot/mcp/server.py`) exposes every registered tool automatically. Check
  the new tool's annotations there: `readOnlyHint`, `DESTRUCTIVE`, and `writes_files()` for tools that
  write files.
- Add the new tools to the guidance in `cad_copilot/agent/prompts.py`. Add benchmark tasks with
  reference solutions (`bench/tasks/`, `bench/solutions/`; see "Adding a task" in
  `docs/benchmark.md`).
- Unit tests go in `tests/` and run without FreeCAD (use `FakeHttp` from `tests/conftest.py` and the
  fakes in `tests/test_web.py`). Integration tests go in `tests/freecad/`; CI runs them on FreeCAD 1.0
  and on the latest release. `python -m pyflakes cad_copilot InitGui.py` must pass.
- Documentation: a section in `README.md`, the design in `docs/architecture.md`, and a user guide
  `docs/<topic>.md` (like `docs/holes.md` or `docs/materials.md`). In the PR that completes the work,
  delete this proposal file; the guide replaces it.
- Before you start, merge the latest `main` into this branch.
