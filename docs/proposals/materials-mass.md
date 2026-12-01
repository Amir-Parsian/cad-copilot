# Materials, mass and inertia

**Branch:** `feature/materials-mass` · **Area:** tools, context · **Size:** small to medium ·
**Related:** `feature/fem-analysis` (elastic properties), `feature/assemblies` (BOM),
`feature/techdraw-drawings` (title block), `feature/design-variants` (mass objective)

## Problem

`measure` (`cad_copilot/tools/inspect_tools.py`) returns volume, area and centre of mass, but no
mass, and objects can't have a material. So:

- The README example "What is the volume and mass of this part in aluminium?" works only if the model
  remembers a density and does the unit conversion itself. Both are common sources of wrong answers
  (mm³ to m³ mistakes, or the wrong alloy).
- Nothing records the material, so later questions, drawings and BOMs can't use it.
- There's no inertia data, which matters for anything that moves or rotates.

## Goal

Objects can have a material. A `mass_properties` tool returns correct mass, centre of mass and inertia
with explicit units, and the material shows in the document context.

## Proposed design

### Material data: `cad_copilot/tools/materials.py`

- A curated built-in table with density (kg/m³), and where known Young's modulus, Poisson's ratio,
  yield strength and thermal expansion (used later by FEM and manufacturability checks). Start with:
  aluminium 6061-T6, 6082, 7075-T6, structural steel S235/S355, 1018 / C15, stainless 304 and 316,
  brass, copper, Ti-6Al-4V, cast iron, ABS, PLA, PETG, ASA, nylon PA12, PC, POM, PEEK, oak, pine and
  MDF. Cite the sources in comments.
- Name lookup that ignores case, punctuation and common aliases ("aluminum", "Al 6061", "stainless
  steel" → 304, with the assumption stated in the result).
- On FreeCAD 1.0+, prefer FreeCAD's own material library when it's available (`import Materials`,
  `Materials.MaterialManager()`), and fall back to the built-in table.

### Tools

- **`set_material`** (mutates): `objects`, plus `material` (name) or `density` (kg/m³, custom).
  Store it in FreeCAD's material property where the object has one (Part features on 1.0+; verify the
  property name, for example `ShapeMaterial`). Otherwise add custom properties `CopilotMaterial` and
  `CopilotDensity`, which are saved in the FCStd file. Return the material used and its density, and
  any assumption made ("aluminium" → 6061-T6).
- **`mass_properties`** (read-only): `objects` (one or many) and an optional `material` or `density`
  override. For each object and in total:
  - volume (mm³ and cm³), mass (g and kg), density used and its source (assigned, override or
    assumed)
  - centre of mass (mm), combined for several objects
  - inertia tensor about the centre of mass in kg·mm² (`shape.MatrixOfInertia` is for unit density;
    scale it by density and convert units), principal moments and axes
    (`shape.PrincipalProperties`), and radii of gyration
  - global placements applied, and links in assemblies counted once per instance
- `measure`: when the object has a material, add `mass_g` to the single-reference output. Keep the
  schema unchanged.

### Context

`document_context()` (`cad_copilot/agent/context.py`) appends the material to object lines, for
example `... size 100 x 50 x 10 mm [Aluminium 6061-T6]`.

## Acceptance criteria

- [ ] A 100 × 50 × 10 mm block of aluminium 6061 (2,700 kg/m³) reports 135 g. The inertia tensor
      matches the analytic box formula within 0.1%.
- [ ] Materials survive saving and reopening the FCStd, including in the web app after a restart.
- [ ] An unknown material gives a `ToolError` that lists the closest matches.
- [ ] Mass of several objects or an assembly: the total mass and combined centre of mass are correct.
- [ ] Works on FreeCAD 0.21 (custom properties) and 1.0+ (FreeCAD material system).

## Tests

- Unit tests: table integrity (positive densities, plausible ranges), name matching and aliases, and
  the unit conversion helpers.
- FreeCAD integration tests: box and cylinder mass and inertia against analytic values, persistence
  through save and load, and multi-object totals.

## Open questions

- Should the web app show material and mass in a small properties panel?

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
