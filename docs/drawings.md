# 2D engineering drawings

The copilot makes dimensioned drawings of your parts with FreeCAD's TechDraw workbench and exports
them as PDF, SVG or DXF. This works in the FreeCAD panel and, without a GUI, in the web app and the
CLI.

For a bare 1:1 outline to cut on a laser, waterjet or CNC router, or to import a DXF or SVG as a
sketch, see [2D drawings: DXF and SVG](dxf-svg.md) instead. This page is about drawing sheets with a
title block, views and dimensions.

Ask for what you need, for example:

- *"Make an A3 drawing of the bracket with front, top, right and iso views, overall dimensions and
  hole callouts, and export it as PDF and DXF."*
- *"Add a section through the holes, seen from the right."*
- *"Third angle, please, and put 'S235' in the material field."*

## What you get

- **A standard sheet**: ISO A4 to A0, landscape or portrait, with a frame (ISO 5457) and a title
  block (ISO 7200 layout): title, drawing number, material, drawn by, date, revision, scale, sheet
  size, units and the projection symbol. The copilot fills it in: the title defaults to the part's
  label, the date to today, "drawn by" to FreeCAD's author preference (Preferences → General →
  Document), and the material to the one assigned to the part with `set_material`
  ([materials](materials.md)), if any.
- **Views** of the parts you name, or of every visible solid (an [assembly](assemblies.md) is drawn
  with all its parts in place): front, top, right, left, back and bottom views in a projection group,
  plus an optional isometric view. Hidden edges are dashed. First angle (ISO) or third angle (ASME)
  projection; the default follows FreeCAD's TechDraw preference, which is first angle unless you
  changed it.
- **A scale that fits**: with scale `auto`, the largest ISO 5455 scale (… 2:1, 1:1, 1:2, 1:5 …,
  never above 10:1) at which every view, with room for its dimensions, fits beside the title block
  without overlapping. You can also ask for a fixed scale such as 1:2.
- **Dimensions** (`add_dimensions`, mode `auto`):
  - the overall length, width and height, each once, in the clearest view;
  - a callout for every group of equal holes, in a view that looks along the hole axis, for example
    `4× Ø6.6 THRU ⌴ Ø11 ↧4` (counterbore), `3× Ø3.4 THRU ⌵ Ø6.3 × 90°` (countersink) or `2× M5 ↧8`
    (tapped);
  - the hole positions, measured from the lower-left corner of that view (baseline dimensioning).

  Calling it again adds only what is missing. The copilot can add any other dimension (distance,
  horizontal, vertical, radius, diameter, angle) between view edges and vertices, optionally with
  its own text, such as `2× Ø6 H7`. When dimensions need more room, the views move apart, and with
  an `auto` scale the drawing may move down to the next smaller scale.
- **Section views**: the part cut by a plane, seen from one side, with the cut face hatched and the
  cutting line, arrows and letters (A-A) on the base view.

### Where hole callouts come from

1. `PartDesign::Hole` features: the thread (`M5`, or `M8×1` for fine threads) and the thread depth.
2. The `CopilotHoles` design intent that the [hole tool](holes.md) stores on its feature, for example
   `{"kind": "tapped", "size": "M5", "depth": 10, "positions": [[20, 20, 20]], ...}`. This is how
   tapped holes made in the Part workflow get their thread.
3. The geometry itself: every full cylindrical hole, with its diameter, depth or THRU, and a
   counterbore or countersink at its entry. Holes are grouped when direction, size, depth and head
   are the same.

A tapped hole modelled without one of the first two shows its drill diameter, because nothing in the
geometry says it is threaded.

## Export

| Format | In the FreeCAD panel | Headless (web app, CLI) |
|---|---|---|
| PDF | TechDraw's own export (the page opens in a tab; your workbench and 3D view are restored afterwards) | built-in writer |
| SVG | TechDraw's own export | built-in writer |
| DXF | TechDraw | TechDraw |

The built-in writer redraws the page from the views' projected edges: lines, arcs, the title block
and the dimensions, with symbols such as ⌴ and ↧ drawn as lines so they print with any font. The
PDF uses the standard Helvetica font and needs no font files. DXF files contain the views and the
dimensions (as DXF `DIMENSION` entities), but not the frame or the title block.

In the web app, exported drawings appear in the project's file list. SVG files have a preview
button; PDF and DXF files download.

## Limits

- No GD&T frames, surface-finish symbols or tolerances yet. Write them as dimension text if needed.
- Section planes must be seen edge-on in the base view: the normal runs along the view's horizontal
  or vertical direction. Aligned and offset sections are not supported.
- Hole callouts need a view along the hole axis. If no view looks that way, the result of
  `add_dimensions` says which holes were left out, so the copilot can add a view.
- Dimensions reference the views' projected edges. If the model changes a lot, run `add_dimensions`
  again, or recreate the drawing.

## How it works

The tools are in `cad_copilot/tools/drawing_tools.py`, with the page logic in `drawing_pages.py`,
the geometry in `drawing_geometry.py` and the sheet, layout and SVG/PDF writer (pure Python) in
`drawing_sheet.py`. See [architecture.md](architecture.md#drawings-techdraw) for the design:
why the copilot ships its own title-block template, how views are laid out, and how it waits for
TechDraw's asynchronous projections.
