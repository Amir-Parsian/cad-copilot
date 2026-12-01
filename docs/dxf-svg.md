# 2D drawings: DXF and SVG

The copilot reads DXF and SVG drawings as sketch-ready 2D geometry, and writes faces, sections and
projections as DXF or SVG files for laser, waterjet, plasma and CNC-router cutting. It works the same in
the FreeCAD panel, the CLI and the web app, with or without the FreeCAD GUI.

## Import a drawing

Ask for it (*"import outline.dxf and pad it 3 mm"*), or upload the file in the web app. The copilot's
`import_file` tool creates a **sketch** on the XY plane, named after the file. Closed outlines become the
profile and closed loops inside them become holes, so `extrude` (Pad) and `pocket` work straight away.

| Option | Meaning |
|---|---|
| `plane` | `XY` (default), `XZ` or `YZ`, with the same axes as `create_sketch` |
| `layers` | import only these layers (by default, all layers that are switched on) |
| `scale` | millimetres per drawing unit, if the file's unit is missing or wrong (25.4 for inches) |
| `as_sketch` | `false` creates a plain wire shape instead of a sketch |
| `body` | put the sketch in a PartDesign Body, for Pad and Pocket features |
| `label` | name of the new sketch |

The result tells the copilot (and you) what was read:

- **size and position** in millimetres, and **the unit assumed**: from `$INSUNITS` in DXF, and from
  `width`, `height` and `viewBox` in SVG. A file without a unit is read as millimetres (DXF) or CSS pixels
  at 96 dpi (SVG; points for Adobe Illustrator files, whose "px" is 1/72 in), with a warning that gives the
  resulting size, so a wrong guess is easy to spot.
- **closed and open contours.** Open contours can't be extruded. End points closer than 0.01 mm are
  joined automatically. Larger gaps are listed with their coordinates, and the copilot can close them with
  a line.
- **layers** with how many curves each has, and anything left out (text, dimensions, hatches, points,
  layers that are off or frozen).

Arcs and circles stay arcs and circles, ellipses stay ellipses and splines become exact B-splines. Sketches
with up to 1000 curves get coincident constraints at their joints, so they behave like hand-drawn
sketches when you edit them. Drawings with more than 5000 curves are imported as a wire shape unless you
ask for a sketch.

### What is read

- **DXF** (ASCII, any version): LINE, ARC, CIRCLE, ELLIPSE, LWPOLYLINE and POLYLINE (with arc segments),
  SPLINE, and block references (INSERT, including nested, scaled, rotated, mirrored and arrayed blocks).
  Mirrored entities (extrusion direction −Z) are handled. Paper-space entities, text, dimensions,
  hatches and 3D entities are skipped and counted.
- **SVG**: `path` (all commands), `line`, `polyline`, `polygon`, `rect` (also rounded), `circle`,
  `ellipse` and `use`, with nested `transform`s. Inkscape layers, or top-level groups, become layers.
  Hidden elements (`display:none`), text and images are skipped. The bottom-left corner of the page
  becomes the origin, with y pointing up.

Not supported: binary DXF (save as ASCII DXF), DWG, and text or engraving layers. Text is listed as
skipped. Ask the copilot to model engraving another way, for example as pockets.

## Export a cutting file

Ask for it: *"export the top face as DXF for laser cutting"*, *"give me an SVG of the section through
the middle"*. The copilot's `export_2d` tool writes the file. In the web app it goes into the project's
file list, ready to download.

Modes:

- **face**: a planar face (`Pad:Face6`), a sketch, or another flat object, as the outer outline plus
  its holes. This is the usual choice for plates and brackets.
- **section**: the cut through an object at a plane, given by a point (`origin`) and a `normal`.
- **projection**: the outline seen along a `direction` (default: from the top). Hidden edges can be
  added on a separate, dashed `HIDDEN` layer.

The drawing is seen from outside the part: x points right and y up (global Z up, or global Y for views
from above or below). The lower-left corner of the drawing is placed at (0, 0) unless you ask to keep the
original coordinates. For a sketch, those are the sketch's own coordinates.

What the files contain:

- **DXF**: R12 (`AC1009`), which cutting software reads most reliably. Units are millimetres
  (`$INSUNITS = 4`). Lines, arcs and round holes are written as true `LINE`, `ARC` and `CIRCLE` entities
  on the layer `CUT` (or another name you choose).
- **SVG**: millimetres (`width`/`height` in mm, one user unit = 1 mm), one Inkscape layer per layer,
  and connected curves joined into closed paths with exact arcs.
- **Splines and ellipses** are replaced by connected chains of arcs (and lines) that stay within
  0.01 mm of the curve by default (the `tolerance`), which is what CAM software handles best. With `approximate_splines` set to false,
  SVG keeps them as exact Bézier curves. DXF R12 has no spline entity, so there they become fine
  polylines.

The result lists the entity counts, the diameters of the round holes, the size, and whether every
contour is closed, so the copilot can check the file before handing it to you.
