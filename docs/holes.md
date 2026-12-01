# Holes

The `hole` tool drills screw holes into a flat face in one step: clearance holes, tapped holes and plain
holes, each optionally counterbored or countersunk. Sizes come from built-in ISO tables, so the copilot
doesn't have to know or guess them. FreeCAD records what each hole is for (for example "M3 clearance,
counterbored for ISO 4762"), so drawings, BOMs and later edits can use that information.

## Asking for holes

Describe the holes the way you would on a drawing:

- *"Add four M3 holes, counterbored for socket head screws, 5 mm from the corners of the top face."*
- *"M5 tapped hole, 10 mm deep, in the center of the top face."*
- *"Two M6 clearance holes with a close fit, 30 mm apart, through the flange."*
- *"Three M4 holes along the front edge, countersunk for flat head screws."*
- *"A 4 mm hole, 6 mm deep, with a drill point."*

If you don't name a fit, clearance holes use the ISO 273 *normal* fit. Tapped holes get a cosmetic
thread. Ask for a "modeled thread" if you need the real thread geometry; it is slower to compute and
only works in PartDesign.

## What gets built

- **PartDesign** (the face belongs to a Body): a sketch on the face with one fully constrained circle
  per hole (`HoleSketch`), and a FreeCAD `PartDesign::Hole` feature. Its thread type, size, fit,
  counterbore or countersink and depth are set, so you can open the feature in FreeCAD and change it
  like any hole you made yourself.
- **Part** (the face belongs to a plain solid, such as an imported STEP file): one revolved tool solid
  per hole, fused into a hidden `HoleTools` object and subtracted from the part with a `Part::Cut`
  named `Holes`.

Either way, the new feature gets a `CopilotHoles` property (group *Copilot*) holding the design
intent as JSON, for example:

```json
{"kind":"clearance","size":"M3","fit":"normal","drill_diameter":3.4,"drill_standard":"ISO 273 normal",
 "head":{"type":"counterbore","diameter":6.5,"depth":3.3,"standard":"ISO 4762"},"depth":"through_all",
 "object":"Body","face":"Face6","axis":[0,0,-1],"positions":[[5,5,8],[55,5,8]]}
```

Depth is measured from the face to the end of the cylindrical part of the hole, counterbore
included. An angled drill point (118°) adds a cone below that depth. Holes run along the face's
inward normal.

## Tool parameters

| Parameter | Meaning |
|---|---|
| `object` | Body, PartDesign feature or Part solid to drill into |
| `face` | Flat face to drill into, for example `Face6` |
| `positions` | Hole centers `[[x, y, z], ...]` on the face (within 0.05 mm of its plane) |
| `size` | `M1.6` … `M24` (coarse threads), or `custom` with `diameter` |
| `kind` | `clearance` (default with a size), `tapped`, or `plain` (default without a size; uses `diameter`) |
| `fit` | Clearance fit per ISO 273: `close`, `normal` (default), `loose` |
| `diameter` | Hole diameter for `plain` holes or `size=custom` |
| `depth` / `through_all` | Blind depth in mm, or through the whole part |
| `head` | `none` (default), `counterbore`, `countersink` |
| `head_diameter`, `head_depth`, `countersink_angle` | Override the standard head dimensions |
| `model_thread` | Model the real thread (PartDesign only, slow) instead of a cosmetic thread |
| `drill_point` | `flat` (default) or `angled` (118°), for blind holes |
| `label` | Label of the new feature |

The copilot gets a clear error if a position is not on the face or a combination doesn't make sense (for
example a counterbore deeper than the hole). Nothing in the document changes in that case. The result
lists the drill and head dimensions, the removed volume and the number of new hole faces, plus warnings
when a counterbore runs past the edge of the face or two holes overlap.

## Size tables

All values in mm. Counterbores are for ISO 4762 socket head cap screws and countersinks for ISO 10642
countersunk socket head screws. For sizes marked "–", give `head_diameter` (and `head_depth` for a
counterbore) yourself. Standard heads apply to clearance and plain holes. A head on a tapped hole needs
explicit dimensions.

| Size | Pitch | Tap drill | Clearance close / normal / loose | Counterbore Ø × depth (ISO 4762) | Countersink Ø (ISO 10642, 90°) |
|---|---|---|---|---|---|
| M1.6 | 0.35 | 1.25 | 1.7 / 1.8 / 2 | 3.5 × 1.9 | – |
| M2 | 0.4 | 1.6 | 2.2 / 2.4 / 2.6 | 4.4 × 2.3 | – |
| M2.5 | 0.45 | 2.05 | 2.7 / 2.9 / 3.1 | 5.5 × 2.8 | – |
| M3 | 0.5 | 2.5 | 3.2 / 3.4 / 3.6 | 6.5 × 3.3 | 7 |
| M3.5 | 0.6 | 2.9 | 3.7 / 3.9 / 4.2 | – | – |
| M4 | 0.7 | 3.3 | 4.3 / 4.5 / 4.8 | 8 × 4.4 | 9.2 |
| M5 | 0.8 | 4.2 | 5.3 / 5.5 / 5.8 | 10 × 5.4 | 11.4 |
| M6 | 1 | 5 | 6.4 / 6.6 / 7 | 11 × 6.4 | 13.7 |
| M8 | 1.25 | 6.8 | 8.4 / 9 / 10 | 15 × 8.6 | 18.2 |
| M10 | 1.5 | 8.5 | 10.5 / 11 / 12 | 18 × 10.6 | 22.6 |
| M12 | 1.75 | 10.2 | 13 / 13.5 / 14.5 | 20 × 12.6 | 27.1 |
| M14 | 2 | 12 | 15 / 15.5 / 16.5 | 24 × 14.8 | 31 |
| M16 | 2 | 14 | 17 / 17.5 / 18.5 | 26 × 16.8 | 33.8 |
| M18 | 2.5 | 15.5 | 19 / 20 / 21 | 30 × 18.8 | – |
| M20 | 2.5 | 17.5 | 21 / 22 / 24 | 33 × 20.8 | 40.6 |
| M22 | 2.5 | 19.5 | 23 / 24 / 26 | 36 × 22.8 | – |
| M24 | 3 | 21 | 25 / 26 / 28 | 40 × 24.8 | – |

Sources (also documented in `cad_copilot/tools/standards.py`):

- Coarse pitch: ISO 261 / ISO 262.
- Tap drill: ISO 2306 (6H), about nominal diameter minus pitch, rounded to a stock drill size.
- Clearance: ISO 273 fine / medium / coarse series.
- Counterbore diameter: DIN 974-1. Depth: the head height (ISO 4762, M18 and M22 per DIN 912) plus
  0.3 to 0.8 mm, so the head sits just below the surface.
- Countersink diameter: the ISO 10642 theoretical maximum head diameter plus 0.2 mm, rounded up to
  0.1 mm.

## Not yet supported

- Inch threads (UNC/UNF), fine metric threads and pipe threads.
- Holes on curved faces (sketch a circle and use `pocket`, or use `run_python`).
- Modeled threads in the Part workflow. The thread is recorded in `CopilotHoles` and the hole is cut at
  the tap drill size.

FreeCAD 1.0 and the latest release are tested in CI, and 0.21 is supported on a best-effort basis.
