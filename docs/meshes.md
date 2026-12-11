# Meshes

STL, OBJ, 3MF and PLY files import as FreeCAD Mesh objects: triangles, not solids with faces and
edges. The copilot can measure them, repair them, convert them into solids you can edit with the
other CAD tools, and edit them directly as meshes.

Ask in plain language:

- *"How big is bracket.stl, what is its volume, and is it watertight?"*
- *"Repair the mesh and convert it to a solid."*
- *"Convert the STL to a solid and drill a 1/4-20 tapped hole in the middle of the top face."*
- *"This STL was saved in inches; scale it to mm."*
- *"Subtract the cylinder from the mesh."*

## Measuring

`measure` and `check_geometry` on a mesh report:

| Key | Meaning |
|---|---|
| `triangles`, `points`, `components` | size of the mesh and how many separate pieces it has |
| `bbox`, `size` | bounding box in mm, in document coordinates |
| `area` | surface area in mm² |
| `closed` | no boundary edges (no holes) |
| `manifold` | every edge has at most two triangles |
| `consistent_normals`, `flipped_triangles`, `normals_inward` | triangle orientation |
| `self_intersecting` | triangles that cut through each other (checked up to 400,000 triangles; otherwise listed under `not_checked`) |
| `watertight` | closed, manifold, consistently oriented and not self-intersecting |
| `volume`, `center_of_mass` | only when the mesh is closed; the volume is the enclosed volume, whichever way the normals point |
| `problems` | the defects in words |

The properties panel shows the same counts, plus Manifold, Normals and Self-intersections rows.
`set_material` works on closed meshes, and `mass_properties` gives mass, centre of mass and the inertia
tensor of a closed mesh, computed from its triangles. An open mesh gives an error that says to repair it.

A mesh has no faces or edges, so `measure` between a mesh and another object, or of a mesh
sub-element, gives an error that says to convert it to a solid first.

## Repairing: `repair_mesh`

Runs these steps in order (all by default, or the ones given in `steps`) and reports what each changed,
plus the mesh's state before and after:

1. `remove_duplicates`: merge duplicate points and triangles
2. `remove_degenerate`: remove zero-area triangles and bad indices
3. `remove_non_manifolds`: remove triangles on edges shared by more than two triangles
4. `fix_self_intersections`
5. `fill_holes`: close holes up to `max_hole_edges` boundary edges (default 1000)
6. `fix_normals`: make the orientation consistent and point it outwards

`remove_components_below` also deletes loose pieces with fewer triangles than the given number. The
repair changes the mesh in place and is one undo step.

## Converting to a solid: `mesh_to_solid`

Sews the triangles into a shell, makes a solid and refines it, so coplanar triangles merge into planar
faces: a box from an STL becomes 6 faces. The result is checked to be a valid closed solid whose volume
matches the mesh. The new Part solid takes the mesh's label and material, and the mesh is hidden, not
deleted. After that, holes, fillets, chamfers, booleans, materials and STEP export work as on any solid.

- A mesh that is not watertight is refused with its defects named. Run `repair_mesh` first.
- Meshes over 20,000 triangles are refused by default (about a second per 1000 triangles); raise
  `max_triangles` to convert them anyway, or decimate the mesh first.
- Curved areas keep the mesh's flat facets. Holes and booleans work on them; fillets along facets may
  fail. The result has a `note` when the solid has more than 30 faces.
- `tolerance` is the sewing tolerance (default 0.05 mm); `refine=false` keeps one face per triangle.

## Editing meshes: `edit_mesh`

For 3D-print files where conversion is impractical:

- `scale`: by `factor` (25.4 turns an STL saved in inches into mm), or per axis with `factors`, about
  the bounding-box centre or the origin.
- `boolean`: union, difference or intersection with another mesh or solid (`tool`). Both must be
  closed. Up to 20,000 triangles each, the boolean is done on solids and the result is meshed again,
  which is more reliable than FreeCAD's mesh booleans; larger meshes use the mesh boolean, and a result
  that is not closed is refused. The result is a new mesh; both inputs are hidden.
- `decimate`: remove a fraction (`reduction`) of the triangles within `tolerance` mm.

## In the app

Select a whole mesh in the 3D view or the design tree, and the ribbon shows a **Mesh** group:

- **Convert to solid** (with a Refine option) runs `mesh_to_solid` and reports the faces and volume.
- **Repair** runs `repair_mesh`, optionally with hole filling and self-intersection fixes, and reports
  whether the mesh is now watertight.

Measure, Material and Mass also work on a selected mesh. STEP, IGES and BREP downloads can't hold
meshes: download STL, OBJ, 3MF or PLY to keep them, or convert them to solids first.
