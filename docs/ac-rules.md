# Assetto Corsa rules

What AC requires of a track and where Map2Lap follows or leaves BeamNG.Earth. BeamNG.Earth's world is the base: rebuild
it completely and hide nothing. Where AC differs (driving surfaces through mesh names, collision only through meshes, no
terrain with holes, other shaders), deviate on purpose, with a short reason in the code.

## Object names decide the physics

| Prefix | Use | `surfaces.ini` |
|---|---|---|
| `1ROAD_ground_<tx>_<ty>`, `1ROAD_deck_…` | terrain under asphalt/cobbles; bridge and tunnel road | ROAD (0.98) |
| `1GRAVEL_ground_…` | terrain with gravel/dust/rock | GRAVEL (0.75, damping, vibration) |
| `1GRASS_ground_…` | other terrain | GRASS (0.60) |
| `1KERB_walkcol_…` | kerbs/pavements, invisible collision | KERB (0.92) |
| `1KERB_racing_…` | Editor racing kerbs, visible collision and red-white paint | KERB (0.92) |
| `1WALL_` | bridges, tunnels, retaining walls, gate posts, `bldcol`/`guardrailcol` (invisible); double-sided | stays undefined |
| `nocol_` | markings, pavements, houses and rails (visible), guardrails, wires, water, foam, trees, bushes, distant view | – |

## How the ground is built

Where a structure cuts a terrain triangle, both faces sharing its original edge use the same
subdivision of each surviving segment, and each new point there keeps the height the cut gave it (only a portal's rim
has two). This keeps their XYZ endpoints identical after KN5 rounding. Interpolated between its own ends, moved by a
portal or its approach, the face across the edge left a crack up to 7 m behind a portal face (Gorges de Daluis).
At a tile boundary the worker also cuts the incident face from the neighbouring tile as input to
this calculation. Only the tile's own faces are exported, with their original surface materials.

Road parts share a bounded quadratic spline (`roads.levels._curve_part`, `earthfast.road_curve`) before grading,
asphalt painting, markings, bridge decks and tunnel floors consume them. Level ranges are cut on the original map
line first; their boundaries, feature endpoints and mapped interior junctions stay fixed. Rounding stays inside
the corner's control triangle and moves at most one tenth of the carriageway width, capped at 75 cm. A single
90-degree or sharper turn stays mapped: it may be a junction or a reversal rather than a sampled road bend.
Rail geometry is unchanged. The raw feature geometry remains available for map rules and provenance.

Bridge slabs retain the planned centreline as triangle edges so a change in bank preserves the profile
between rows. At a tile cut both pieces take their cross direction from the full bridge axis. The finished
edges and centre use coordinates representable in both tile-local float32 meshes, so the terrain cut follows
a closed slab even on a banked bend. The slab top carries the road material, collision and road ID. Markings follow their own
deck's triangles. At a fork the junction surface fills the space between incident carriageways.
Mapped layers keep crossing decks separate. An Overture level of exactly 1 can describe an approach still on the ground.
It gets a deck only where a bridge flag or independent crossing inference supplies bridge evidence (`roads.tags.tag_level_ranges`).

The ground is clipped against the exported floor and vault geometry. The vertical extent of the cut
preserves other roads with sufficient clearance, including the road over an underpass.
Under a bridge the clipped ground is laid on the bottom of its actual slab instead of removed: the exported underside,
0.49 m under a span up to 20 m, 1.2 m from 48 m (`bridges.deck_split`). It keeps its points, so Bend and Smooth road lift
it, and a vertical strip from the same rim points closes its edge beside the slab (`structurecut.rs`, `Mesh::strip`). The
strip faces where it is seen from: a bank over the deck's top toward the deck, a valley side outward. A
removed one left Perth's crossing roads holes under their decks and the sky showing beside hillside slabs (Heiligenblut).
The cut keeps ground over the slab's headroom (`LIDAR_HEADROOM_M`, 4 m) only where the ground over a top triangle's
middle lies that high, a road over an underpass (`structurecut.open_slabs`). A bank rising over the headroom beside the
slab is laid with the rest, and the strip closes the side. Cut at the headroom, such a bank stood over the slab's edge with nothing
under it: a 4.9 m slot to the sky beside a deck in a notch (Gorges de Daluis).
A laid cut keeps the slab's depth at an end row; the join is the row's side and its snapped points. A tunnel's floor and
vault still remove the ground inside them. At a portal the ground parts along the end row: the approach's side at the
floor, the bore's side at the ground over it, but no higher than the portal face standing there and no lower than the
tube's arch, where the face begins (`roadmesh.portal_outline`, shared by the face and `structurecut.portal_edges`, split
at the arch's knots). Up to the ground, the opening rose to 20 m over a face of 12.8 m (`TUNNEL_H` + `PORTAL_FRAME`) and
the sky showed over the face; down to it, where the elevation holds the real portal's cutting up to its face (1-2 m
over the floor on the row, 6 m higher a metre in), a wedge of ground stood in the opening (both Gorges de Daluis).
Nothing of the ground stands in the opening: subtracting the vault keeps steep pieces on the row (within millimetres of
it) where the ground over the bore falls from the rim into that cutting under the vault; between the floor and the rim
they stood as needles over the road, and the cut drops them (`structurecut.in_openings`).
At bridge abutments and tunnel portals, the approach's asphalt paint ends on the structure's end row.
The last 0.50 m of a matching asphalt approach uses the deck's repeating asphalt material. This covers four
standard ground texels so filtering at close range cannot draw hillside green into that strip. The strip
partitions the existing terrain triangles at their original height and keeps each one's physics prefix.
Each approach is clipped before its paint is combined with crossing roads. This keeps asphalt off the
embankment or rock face while preserving the road colour on a lower crossing. Its draped marks and gravel edges end on a
tunnel's row too (`roadmesh.ends_at_row`): ending square to a road meeting the tube at 19.5 degrees, they ran 1.6 m into
the bore and lay on the hill over it, 15 m over the road. Draped marks hold to the road's level in a lattice cell
holding a step (`FOLLOW_STEP_M`, `FOLLOW_MAX_UP`); a point on a cell's line is held in the cell of the piece it closes,
not the next one (`earthfast.follow_tris`): an edge line's last points on the line 5 cm past a portal row took the hill
over the bore, a white tent 3.4 m high.

Spline samples have at most 5 mm chord error. Render simplification keeps a 1 cm tolerance and ribbon sampling
retains the resulting knots; a coarse two-metre sampling lattice alone would shortcut the curve again. This
smooths horizontal survey chords, not the elevation profile or the terrain grid. Sparse sharp bends and corners
at feature endpoints still require better map geometry; smoothing does not infer a new junction layout.

Utility-pole and pylon meshes share their cable attachment dimensions with the wire layouts (`engine/poleprofile.py`).
Their model heights are estimates where map heights are unavailable. Wooden poles carry two outer insulators on the
cross-arm and the middle one on the pole head, keeping the middle wire clear of the wood. Each ceramic body uses
eight vertices and twelve triangles; painted ribs occupy the last free cell of the existing props atlas.

BeamNG.Earth (`blockworker.build`, `grading.Grader.apply`, `roads/`):
- **You drive on the terrain:** levelled to road height under roads, plus `ROAD_LIFT` 4 cm, without gaps. Surface (grip)
  per 2 m sample: `surface.classify` (land use, slope > 35° = rock), `paint_roads`, `paint_lots`.
- **Roads are painted into the terrain** (`roads.ROADS_IN_GROUND`, the default). `BNGE_ROADS_IN_GROUND=0` draws asphalt as
  a mesh of its own, with asphalt walls, zigzags and holes at seams: leave it on.
- **Collision in its game mod:** `road` (markings) and `wire` visual only; `deck` (bridges and tunnel floor), `tunnel`
  (tubes, portals, retaining walls), `rail` visible with collision; `walk`/`bld` visible, their collision is the invisible
  copy `walkcol`/`bldcol`.
- **Tunnels:** terrain holed only at the portals (`block_tunnel_holes`), raised over flat vaults (`block_arch_raise`);
  inside you drive on the floor slab from `deck`; the portal frame hides the 2 m steps.

For AC (`ground.py`, `make_obj.collision_prefix`):
- SD shifts meadow, scrub and forest-floor colours with regional dryness measured from EOX vegetation or inferred
  from Köppen climate on land, while HD uses the original palette.
- The ground's lattice is normally 2 m. The optional 1 m grid shares its spacing with water and draped
  markings, without changing source elevations or the legacy BeamNG heightmap; see [build options](architecture.md#terrain-and-scenery-build-options).
- One mesh for looks **and** physics per tile. Object name per cell by BeamNG.Earth's surface: asphalt/cobbles →
  `1ROAD_ground_…`, gravel/dust/rock → `1GRAVEL_ground_…`, else `1GRASS_ground_…` (the sample in the SW corner).
- A portal extended under a crossing, or to the mapped end of its twin in a shared bore, follows the ground pieces
  connected to its mapped endpoint. The pieces inside the new bore belong to its floor. Grading, asphalt and markings use the remaining
  approach from the same endpoint. A fork ends the search. Floor and approach meshes identify the
  portal by tunnel section and end, including separate carriageways in a shared bore.
- Where a bridge continues directly from a mapped tunnel mouth, its first driving segment
  meets the tunnel floor at the floor's finished height and grade. Either end can be the join.
  The connected carriageway supplies the profile, including at parallel bores and forks.
- The shared tunnel profile supplies the floor and its approach heights. The exported end row carries
  the road width, height and bank into the terrain cut at the portal.
  Near a portal, longitudinal smoothing follows uniquely connected ground sections across map feature and cell boundaries.
  Each sample uses the survey or solved approach of its source section. A fork ends the smoothing window. Missing
  pavement samples between known road heights are interpolated by road distance within the portal smoothing window.
  At junctions near a portal, the profile that supplies a branch's end height uses the same tunnel approach heights
  as the through road. A pin from uncorrected terrain can hold a branch up on the cliff after the roads rejoin.
  In IGN coverage, matched road heights also take precedence on fine terrain. A surveyed surface road or bridge
  sharing the IGN tunnel endpoint anchors that portal on the local elevation datum. The approach follows the connected
  pavement until the map connection becomes ambiguous. At a unique nearby tunnel endpoint the direction of the
  connected outside road determines the match, including where the tunnel bends at its mouth. Where the survey
  is unavailable the terrain supplies the profile.
- A tunnel part's sections (open, low arch, full tube) end at its portals as one structure: an open end shorter than
  `SECTION_MIN_M` that `portal_cover` covers takes the kind of the section behind it, and a covered run grows along
  roads over it with its own end's kind (`earthfast.tunnel_cover_roads`). As a low arch of 1.5 m, or of one sample, a
  stub took the full tube's portal at the Kollmanntunnel (A2, Griffen): no face and no apron, or a box face the full tube
  stood out over.
- Draped markings and gravel edge decals follow the drawn ground, but over a tunnel's tube (its half width,
  `TUNNEL_SHOULDER` and `LOW_PORTAL_SIDE`) a face of a road planned over the tube's vault keeps its planned height where
  that ground lies more than `LEVEL_DROP_M` (1.8 m) under it (`roadmesh.off_level`). The heights come from the road's
  own chunk, not the graded ground: at the Weblinger Gürtel's underpass (Graz) the grading there mixes the upper road
  with the tunnel's plan, and `arch_raise` lays the mouth at the floor, 6 m under the road over it.
- The soil cap of a low tunnel arch stays a `1WALL_` collision mesh but uses its tile's `ground_<tx>_<ty>` material.
  Its UVs follow world position, so the baked tile image and HD meadow, forest and rock masks continue across the arch;
  the source's 1 m repeating BeamNG grass UVs would sample the tile image at unrelated places.
- A wall between two roads cuts the cells along its cut line apart (`scenery/wallcut.py`): a step at the wall's face. A cut cell
  stays in its cell's object, by the same sample.
- Looks: one texture per tile (`ground_<tx>_<ty>.jpg`, SD 2048 px / HD 4096 px): comic ground, the roads on top in
  BeamNG.Earth's shapes and widths (`surface._road_segments`, `earthfast.paint_lines`). AC samples it repeating, so the
  SD tile fills 1984 px (12.9 cm/px) and its edge pixels repeat 32 px on each side (`ground.GUARD_PX`). Without that ring
  each tile edge mixed in the opposite edge, 256 m away: a thin green line across the roads. It protects through mip 5
  (4 m a pixel): both rings lie side by side in one 64 px gap, at a mip-6 block. The texture lies at the world's phase
  (`ground.phased`, `textures.ring_indices`): a column holds the world pixel of its column modulo 2048, and a ground UV
  is the world position in tiles times 1984/2048 (`groundmaterial.UV_SCALE`; u east, kn5 v south; marked
  `m2lUVGlobal`, `m2lUVScale`). A painted Save samples the build's image itself as one more layer at UV_SCALE a tile, with
  no copy of it. Tracks built before (`m2lUVGuard`, their ring
  at the texture's edge) are built again before painting.
- Real aerial imagery (`BNE_AERIAL`, off unless chosen) replaces that colour with a German state orthophoto where one
  was downloaded (`engine/dop_de.py`) and keeps the drawing where it was not. Lane, edge and junction lines and turn
  arrows are left out where that photo covers the ground, and kept where it does not. Decks and physics stay.
- HD doubles colour sampling on each axis for every painted surface, retaining physical texture scale and all wear/masks.
  Its 64 px guard keeps the same UV scale; baked colour memory is four times SD. Shared original-resolution meadow,
  forest and rock layers are added by `track/groundquality.py`. Standalone road textures avoid the SD reduction; edge
  gravel is redrawn at four times each dimension. Already full-resolution sidewalks/kerbs/ballast stay at source size.
  This changes no collision or vertex positions.
- Tile images go into the KN5 as DDS (`obj_to_kn5.dds_texture`): BC7 on tiles with a `1ROAD_` object to preserve
  road-edge colour and markings, BC1 elsewhere to save memory. The Editor draws BC7 as BPTC
  (`ui/src/editor/scene/texture.ts`).
- Ground materials are CSP's `ksMultilayer_objsp_nm4` itself (`groundmaterial.ground`, written by
  `groundmaterial.classic`): the tile image stays in `txDiffuse` with its UVs, a shared 4 px mask selects one white layer with
  a flat normal map, so the baked colours, ksAmbient/ksDiffuse light and gloss (ksSpecular 0.02, ksSpecularEXP 10, grass)
  stay as they are. It adds no geometry or higher-resolution image.
- The material names its images by the shader's own slots and numbers, t0..t9 as CSP's compiled shader declares them
  (`groundmaterial.NM4_SLOTS`): `txDiffuse` 0, `txMask` 1, `txDetailR`..`txDetailA` 2..5, `txNormalR`..`txNormalA` 6..9; its
  values are KN5 properties: `multR`..`multA` float2, `magicMult`, `multTilingFix` and `tilingFixR`..`A`. AC loads
  the images and per-layer tiling fix from the material. Binding embedded images through `[SHADER_REPLACEMENT]`
  failed in AC, so do not move these inputs into an extension config.
- The shader samples `txDiffuse`, the mask and every layer at one mesh UV, a layer times its multiplier, with no offset; it
  multiplies `txDiffuse` by the layers mixed by the mask. Its gloss is ksSpecular times the mixed alpha
  (`txDiffuse.a` · Σ weight · layer alpha), at one ksSpecularEXP for the whole material.
- `groundmaterial.dual_layer` builds a colour-only `ksPerPixel_dual_layer` material for a square repeating image:
  `txDiffuse` samples the new image at the scaled UV, `txLayer1` retains the existing tile at its original UV,
  and the red channel of `txLayer1_Mask` mixes between them (white keeps the tile). Reflection is disabled in this
  setup. It has no normal maps; the default generator materials still use the neutral setup above.
- `groundmaterial.world_colour` fully replaces an opaque surface using a white base and the shared red mask. Its colour
  repeats in world X/Z metres, independent of the old UVs. This keeps the physical pattern size consistent on a bridge's
  slab and overlaid road strip, whose original UVs have different scales, without changing vertices or collision.
- Editor ground assignments are classic materials the same way: a white `txDiffuse`, an RGBA weight mask and four layers
  per region, colour with gloss alpha and a tangent normal map (RGB, +Y) each. A region copy's UVs are the world in tiles
  over its mask canvas's share (`tracknative._batches`), its mask rolled to the world's phase (`region_mask`), and a layer's
  float2 multiplier is its repeats a tile times that share: every layer lies at the world's phase on every region and tile,
  square and rectangular repeats alike. The tile image is one more layer at UV_SCALE a tile, the build's own (the kn5 holds
  it once); a photo a source's last Save wrote is taken the same way. Collision stays unchanged.
- Gloss: a painted region keeps its ground's ksSpecular and ksSpecularEXP. The source tile image has alpha 1;
  a photo's alpha is 1 - roughness (`tracknative._photo_colour`). A photo therefore shines at most as strongly
  as the ground (ksSpecular 0.02).
- Variation: CSP's tiling fix per layer (`tilingFix?` 1) blends two offsets of the layer, colour and gloss alpha alike, its
  normal map with the same offsets (its own blend weight). The tile image and a source's photos stay at 0: the road image
  never moves. The noise lies in world X/Z (`multTilingFix` 1 everywhere), so patches meet across region and tile borders.
- The editor's RGBA selection channels are independent weights. Their mipmaps average each channel independently and
  retain a unit total; the Editor works on them as lossless RGBA8 DDS, not BC3, whose independent colour/alpha
  quantization changes that total. Save writes them as BC7 (`textures.bc7_weights`, each lossless mip level encoded
  with linear error): a quarter of the size (27 -> 6.8 MiB for a 2304 px tile canvas), weights off by about 0.1/255 on
  average and their sum by a few 255ths at sharp edges, under 2 % brightness. Before that a tile's ring canvas is
  reduced to a texel per 50 cm (`textures.SAVED_WEIGHT_STEP`, 2304 -> 576 px: 6.8 -> 0.42 MiB): the materials keep their
  resolution, only their seams soften over about half a metre. At 1 m a painted edge on asphalt let the tile image under
  it show as a band (2026-11-11). The Editor shows its masks at the same step, and reads a saved mask of any step back at
  its own resolution (`trackdetail._source_image`). Tried in AC with CSP (2026-11-09); a
  track with painted ground needs CSP. The rare RGBA16F region mask stays as it is. The Editor takes masks as lossless
  RGBA8: the server unpacks a saved mask for it (`textures.browser_weights`), a texture in a `txMask` slot only.
- Ground needs no config: shader, images and variation are the kn5 material's own. A managed include in the track's
  `extension/ext_config.ini` holds imported models' replacements only; no global shader files are installed. Map2Lap tracks
  need CSP.
- Collision like the mod: `road`/`wire` → `nocol_`; `deck`, `tunnel`, `rail` → driving surface/wall; `walk`/`bld*` visible
  as `nocol_`, `walkcol` → `1KERB_walkcol_…`, `bldcol` → `1WALL_bldcol_…`, both **invisible** (kn5 `renderable = 0`);
  `rail` likewise with `railcol`.
- **Guardrails** (tile key `guardrails`; in game forest models with collision): comic models (`propsmesh.rails`) as
  `nocol_guardrail_…`, plus one invisible vertical wall `1WALL_guardrailcol_…` per 3 m module.
- **Smoother than BeamNG.Earth** where AC needs it (hard tyres and springs; BeamNG's soft body rolls over centimetre
  bumps): junction ends give way, abutments and the ground under a deck's ends from the lidar, decks meeting their
  approaches at their grade. Each rule's reason is in a comment at its place.

### Shared tunnel bores

Adjacent tunnel carriageways whose individual bores overlap can share a vault. The cross sections in
`engine/roads/sharedtube.py` keep each mapped road axis and its banked outer edge. The opening starts where its
whole width clears the mapped end rows. Where one carriageway's mapped tunnel ends short of the other's, its tube is
carried on first, over its approach and straight along the other's end leg to the other's end row (up to 25 m,
`roads.levels._twin_fronts`; the end legs as the floors take them, after BridgeProfiles' 0.5 m dedupe), so both end
rows lie on one line and the opening starts with both floors: an earlier floor left in the open stood beside the
other's approach at its height and against the cut hill, open to the sky at Grafenstein's A2. Only a longer
stagger, a fork on the approach or a twin in another map cell leaves an earlier floor extending into the open
approach, and only when it reaches 0.5 m along the road (`sharedtube.TAIL_MIN_M`): a shorter one is the seam's
sideways step at the front, and open to the sky its terrain cut stood as a 5 m needle in the mouth. The inner edges meet at one 3D seam, with each adjoining
strip owned by its road. Both approaches reach each end of the bore on one cross slope, the plane through the
carriageway axes there (at most 8 %, `grading.tunnels.front_slope`), run out over the approach like a bank: each
floor takes its approach's cross slope, so the seam then bends no inner edge at the front (Grafenstein's A2:
approaches at 6.6 % and 3.3 % made a 20 cm seam correction within the front row). The outside shoulders start at the
actual floor edges and extend 1.20 m to the walls. The vault, both floors and their seam cross tile boundaries
together. Shared shell vertices use the deck's float32 precision through OBJ export so a common edge stays
coincident in KN5.

The median barrier follows this seam at floor height, using the country's barrier models and their
`1WALL_guardrailcol_` collision faces. The AI corridor reads those faces. The terrain cut takes the same floor and
vault triangles as the road exporter. `tools/measure.py --roof-holes` measures unsupported area below each
exported vault on a world-aligned 0.125 m grid, including physical shoulder support and adjoining OBJ tiles.

When cover changes at the open end of a shared bore, `TunnelProfiles` aligns the covered ends on one transverse row
where both carriageways reach it. This keeps the terrain cut against the vault and preserves the solved floor heights.
Outdoors, the graded ground supplies the open floor's road material and collision in the normal build. A standalone
asphalt ribbon would duplicate that surface. Fence clearance uses the solved open sections along with ground roads
and bridges, keeping fences off the carriageway wherever it is exposed.

## Coordinates

- BeamNG.Earth: a local ENU frame around the anchor (x east, y north, z up). Anchor = middle of the route or area.
- Two kinds of height: elevation, grading and plans are geodetic; bridge and tunnel profiles and every mesh use the
  frame's up, which rises off the ellipsoid by about d²/2R (8 cm at 1 km, 13 m at 13 km from the anchor). Compare
  only one kind, converted at the same lat/lon (`frame.geodetic_to_enu`). Mixed in `roads.block_arch_raise`, the low
  arches of Grafenstein's A2 underpasses, 13 km out, got 13 m pits before their portals.
- OBJ and kn5: Y up, `(x, z_enu, -y_enu)`. kn5 stores UV v negated (like ksEditor).

## AI line

Route and Circuit builds attempt to generate `ai/fast_lane.ai` on the finished track. A failed line calculation is
logged and the track can still be driven solo. Editor Save carries the installed line for display
and updates it in the background when its inputs change. A Race with opponents requires a current or explicitly accepted manual line. Practice,
Hotlap and solo Race skip this step. The Editor can explicitly recalculate the saved track's line.
`data/map2lap_ai.json` fingerprints collision geometry, grid and timing markers, route, mapped road and
ring facts, circuit mode, line-code version and the Move and Redraw corrections from the Editor recipe. A separate file checksum
identifies hand-replaced lines so the driver can choose which line to use. When rebuilding the same track,
the builder reuses the previous generated spline if its checksum and the new input fingerprint match.
It renders the AI hints from the current recipe and the saved samples' route metres.

Tangent arcs and the sampled line need a continuous 2 m strip of
`1ROAD_` or `1GRAVEL_` on the driving level.
At tile boundaries, two ribbon ends with a shared 3D centre and matching widths can have slightly rotated
end rows. The AI counts the joint as supported only where those ends diverge by at most 2 cm.
At a bridge joint the AI can cross a concrete slab lip up to 4 cm above the adjoining road or gravel
terrain. It checks the height along the deck outline against the actual collision triangles, so a skew edge
can be passable near its tip and too high farther along. This allowance requires supporting road on the
outside of the deck. Kerbs, parapets, gaps and roads on another level keep their usual collision checks.
SideLeft and SideRight end at the connected road edge or the nearest `1KERB_walkcol_` or `1WALL_` collision
within car height above it. A raised pavement can cover asphalt terrain. Bridge slabs below the deck and high
tunnel ceilings leave the lane free. Editor racing kerbs are passable over supported road.
At a staggered junction, short route links spanning at most two mapped carriageway widths can share a tangent
arc when one turn dominates a shallow reverse. The car must fit within half the junction road width of the
selected route and every chord, including the straight joins, must clear the collision corridor on the route's
level. Mapped roundabouts and circular roads, including rings recognized from the mapped road geometry,
keep their entry, circulation and exit even on a painted island. Separate fillets remain at distinct direction
changes, when matching road widths are missing, or when the replacement fails.
The racing line minimises squared horizontal curvature by moving samples across the full closed carriageway.
The solver stops each curvature linearisation when both its relative energy change and the possible remaining
gain within the offset bounds are at most 0.1%. A long gentle bend can start on an energy plateau.
Each moved centre needs 1 m for the half-car plus 1.5 m tracking reserve on both sides. On collision terrain,
up to 1 m of that reserve may cross a single inward raster tooth if full-width ground resumes on both sides
within one cell diagonal along the line. The car retains at least 1.5 m of physical floor on the affected side.
The proposal and final sweep apply the same rule. Decks, raised walks and walls keep their full clearance.
For passing, SideLeft and SideRight stop at the visible mapped edge (half the road width plus 0.2 m)
or at an earlier physical limit. At free correction samples the paint comes from the carriageway
containing the car. Where roads overlap, the stroke heading distinguishes a through road from a side
street. Across unmapped ground the collision width on each side is capped by interpolating between
the ends of the stroke. A free runout with only one mapped approach uses that approach at both ends.
Where neither end has map coverage, the measured collision widths at the marks supply the cap.
The 1 m physics-grid allowance belongs to line fitting. Where only
a built deck or stitch supplies a width, its measured edge bounds both. At an abutment, a slab under
the traversed deck can project onto lower ground ahead. A failed car-width sweep excludes only slab
faces whose entire swept footprint lies below the supporting deck. The reference line’s
own measured sides and the selected route legs bound the move through junctions. Grid positions, timing
crossings and circulating lanes stay pinned. Every final chord is checked on its driving level, and widths
are measured again on the resulting line. Where a move fails, the original car-width-checked line resumes
locally with a smooth transition. Curvature measured on the final line sets radius and speed.
If the reference itself fails between two samples, the generator tries small changes in heading
and lateral position over up to 8 m on either side of the blocked segment. Each trial rejoins the
line at both ends. The stored float32 positions must clear the swept car and tracking reserve
on the same road level, inside the selected road band. Fixed samples and grouped junction turns
are protected. If no trial passes, the build reports the blocked route metre.
Manual corrections may change the path through roundabouts and sector splits. The corrected line must cross
each split between its markers in the driving direction on the same level. The grid and finish stay fixed;
the dashed continuation allows a free runout after the finish.
Hand-drawn sections replace the route before checking its floor. Authored samples stay fixed during optimisation
and require 1.1 m of clearance on each side. A free correction can also use grass and kerb surfaces on its level.
Walls and building collision still block it. The recipe keeps invalid corrections for inspection; where possible
the automatic line continues through their sections.
Mapped road widths also limit broad collision strips. At intersections and local width bulges the sides interpolate
along the route, bounded by the free cross section.

On Routes and Circuits, only danger zones marked in the Editor supply `DANGER_n` hints. Each zone sets
`LEFT`, `RIGHT` or both in 0.05 m steps from 0 to 1 m. Where zones overlap, the last explicit value in
recipe order wins on each side. Off leaves that side unset. An explicit 0 m cancels an earlier value.

`data/map2lap_ai.json` binds one route metre per final lane sample to the checksum of `fast_lane.ai`, including
samples inserted by Redraw. The exporter maps zone anchors to fractions of the installed lane’s 3D length,
including a Circuit’s closing chord. It splits sections at effective value changes and at start/finish.
`data/ai_hints.ini` uses nine decimals for `START` and `END` and two for `LEFT` and `RIGHT`. Two zero
reserves produce no DANGER section. Corner speed, Braking and Speed limit export `VALUE` in `HINT_n`,
`BRAKEHINT_n` and `MAXSPEED_n`, respectively. The first two store factors and the third stores km/h.
Each type has its own numbering and overlap rules. See [Marking AI hint zones](editor-tools.md#marking-ai-hint-zones).

In side-by-side racing, AC subtracts `LEFT` and `RIGHT` from the corresponding side widths at the steering
target. It clamps the lateral offset to those reduced limits only when their sum exceeds 4 m. At 4 m or less
it skips this clamp. The associated corner factor is `1 − 0.2 × max(LEFT, RIGHT)` and can also affect
the return from a lateral offset. A car driving alone has the full side widths available.

An A–B Route has an open line behind the last grid slot through the finish. If the road starts at the rear slot, the line
starts there. Beyond the finish it follows the saved runout to the last continuous car-width section on its road
level. If the route ends at the gate, only the supported part of the final approach direction (up to 10 m) is used.
This moves braking into the available runout and keeps the timed line when the road ends early.
A Circuit begins at its timing line and closes without a repeated endpoint. When the path cannot be sampled on the road,
the log gives the reason and, for a surface failure, the route metre. Play keeps the Race dialog open and offers an explicit solo start or cancellation.

## Timing, grid and driving sessions

- AC drives along **+Z** of the start point (`obj_to_kn5.empty`).
- Point-to-point routes get `AC_AB_START_L/R` and `AC_AB_FINISH_L/R` (acs.exe knows them; CSP's rally mode reads them) and
  `"run": "point-to-point"` in `ui_track.json`; circuits and areas keep the lap line `AC_TIME_0_L/R`.
- A point-to-point gate keeps its six-car placement reference. The builder follows the real incoming
  road farther behind pin 1 for extra cars. The nominal pole is 4 m behind the gate. Each
  subsequent car starts another 8 m back along the route and alternates sides.
- At each station, the builder measures the connected collision road across the driving direction.
  Decks and stitches supply their own edges. On terrain, retained carriageway paint bounds the collision
  floor where it continues under pavements or adjoining paved areas. A slice continuing down a second
  mapped junction arm cannot identify the road width. The two columns leave three equal gaps around the 2.6 m painted boxes: on a road of width W,
  each centre sits (W + 2.6) / 6 metres from the measured road midpoint, limited by the outer edge
  of the box. On roads 2.6 m wide or narrower both columns use the midpoint. An unmeasurable
  width uses the route line. The first car takes the positive side (up crossed with forward).
- Each spawn must fit a 5 m by 2.4 m footprint on one drivable level, clear of walls, raised sidewalks
  and neighbouring cars. If a side is blocked, the builder tries the road midpoint at the same station.
  Overlapping footprints on bends can leave an empty station. The grid stops at 20 cars or the usable
  approach limit. Mapped junctions, stacked road levels, road ends and twice-driven Circuit sections
  limit capacity. A junction near pole can leave room for a longer group farther back. A saved
  Circuit timing line keeps its position when fewer than six safe slots fit. The log records capacity
  and the first limiting location.
  Areas use a nearby mapped road when available. The AI and Editor use the KN5 centre guides through the
  grid and its bends. Earlier single-file tracks use their existing start nodes.
- Hotlap uses `SPAWN_SET=HOTLAP_START`. The car starts without race lights and takes a flying start across
  `AC_AB_START` on a Route or `AC_TIME_0` on a Circuit. The builder targets 120 m of run-up along the road
  centre, following the incoming road or wrapping around the Circuit. From the last grid slot it extends the
  run-up only while the same car footprint fits. If the centre there is obstructed, it uses the checked rear slot.
  Rebuilding the KN5 updates the Hotlap point on an existing track.
- Play offers Practice, Hotlap and Race for timed Routes and Circuits. A–B sessions use the default layout and
  measure from the start gate to the finish gate. Race has start lights and one run on a Route, or a lap count on
  a Circuit. A Race can use the installed AI line with up to one fewer opponent than the track has pitboxes.
  The Play dialog starts at five opponents when space permits, 95% strength and 50% aggression. Areas and Routes
  without A–B gates offer Practice. White non-colliding grid brackets follow the road faces at each timed Route and Circuit
  spawn. Their shared pit nodes remain usable. A track-local CSP script hides the stock sign holders there.
  The player starts behind the selected opponents and only their own best time is
  imported into AC's `personalbest.ini`.
- AC parks retired opponents at their pit nodes on the road. Every track loads `retired_cars.lua` to disable
  collisions and hide each retired AI opponent, restoring both when it becomes active again. Use `isRetired`:
  an opponent passing its grid slot at racing speed can also report `isInPit`.
  In an offline Race the script moves each retired AI from its pit to the track's optional off-road
  `AC_TIME_ATTACK_0` spawn with `physics.teleportCarTo`. AC retains the car's retired state.
  The generator, Editor save and first AI Race on an older installation prepare the spawn on the
  installed collision terrain. If no suitable site is found, the car stays hidden at its pit.
  [Track parking and native AC plugins](ac-plugins.md)

  The track grants physics access to track scripts in `surfaces.ini` and disables randomized spawn positioning
  to keep the painted slots and car positions aligned. Loading these tracks without CSP crashes Assetto Corsa.
  [CSP extended physics](https://cup.acstuff.club/docs/csp/tracks/enabling-extended-physics) ·
  [Positioning and script permissions](https://cup.acstuff.club/docs/csp/tracks/general-extended-physics-options)
- Circuit starts with the same grid spacing before its `AC_TIME_0_L/R` line. The converter checks the grid and line on
  a single road level over a once-driven stretch, including the approach from the end of the lap. The timing segment
  must cross the lap exactly once. The search runs up to 300 m forward from pin 1, and a placement refusal leaves an
  existing installation intact.
- Routes and Circuits target three sectors, with invisible `AC_TIME_1_L/R` and `AC_TIME_2_L/R` at one third and
  two thirds of the timed distance. A Route uses its placed start and finish gates. A Circuit measures from its actual
  start/finish line; the split lines also prevent AC from counting the drive from the grid as a full lap.
- The converter keeps split lines ordered and moves them to safe crossings of the driven road on one level. If it
  cannot place both on a Route, it logs the problem and keeps start-to-finish timing. A Circuit build requires both.

## Traps

- `WALL` stays undefined in `surfaces.ini`: defined, every wall turns into ground and you drive through it (Kunos:
  `07WALL006`, no WALL key). Walls are double-sided, because BeamNG winds them inconsistently.
- BeamNG/Torque winds triangles clockwise → flip them (`shape_parts`), else houses turn black.
- `.cdae`: read only the **finest level of detail** per object (buildings have two; both on top of each other flicker).
- Set material values yourself (ksEditor's defaults ksSpecular 1 / ksAmbient 0: white ground, black shadows).
- Scale textures down to the target resolution before sampling them (else a blotchy pattern: asphalt like cobbles).
- Atlases keep an empty margin per image: else a cut-out's edges reach into the neighbouring image at small mip levels, or
  through the repeat into their own bottom row (floating lines).
- Trees and bushes are CSP TreeFX models (`scenery/treefx.py`), not KN5 meshes. Each card face is stored once;
  coarser LODs reuse subsets of one crown. Wood has eight height bands for wind bending. Spruce and larch needle
  triangles remain unsplit at those bands to avoid horizontal lighting lines; their cone normals follow the surface.
- Owned deciduous models share geometry across seasons. Play selects green, autumn or transparent winter foliage
  atlases; snow weather uses winter. Native CSP autumn tint stays zero so evergreen needles remain green. Library
  snapshots and object identities stay unchanged.
- CSP caches TreeFX models and atlases by filename. Runtime names contain species, format, season and content hash;
  `trees_seasonal.txt` changes references while `trees.txt` remains stable. Build, Save and Play give each
  runtime filename at most 1,000 placements, counting library and generated trees together after seasonal
  selection. Further groups use separately named copies of the same model with the same LOD distances.
  CSP 0.2.11 uploads 1,000 instances at a time but draws the entire visible count for each upload. On dense
  slopes a partial upload can then draw shrub leaves at the position and size of a previous tree.
- The terrain casts shadows only at a low sun, through CSP (`CAST_SHADOWS = TERRAIN` in `ext_config.ini`): all day it shadowed
  itself, rings around the camera on the asphalt. Without CSP it casts none.
- Street lamps shine at night through CSP: the glass of each head has its own material (`lamp_glass`, meshes `nocol_props_glass_`),
  and one `LIGHT_SERIES` in `ext_config.ini` makes a light of all glass within 2 m. CSP reads the geometry as the track loads, so a
  lamp moved, copied or deleted in the Editor needs nothing more. No shadows of their own: their light goes through walls and decks.
  Library lamps mark their own glass material `m2lLamp`; Save includes those material names with the same light/emission rule
  (`scenery/lamps.py`). Native library trees are TreeFX instances with portable `.bin` LODs, not collision meshes in the KN5.
  Without CSP they stay dark. A track built before has no such glass.
- Windows light up at night through CSP: `facades.window_glow` draws a mask per look and brightness level into the track's
  `extension` folder with the same geometry as the windows, so frames and crosses stay dark. One window in five is lit. Every window
  of a wall is a piece of its own that takes a bay of its band by chance (`looks.BAND_*`, third value): in one piece per floor whole
  columns would be lit. Separate windows on plain walls and in attic caps also choose bays per window, using the
  building seed, wall, floor and window index; one of their four panel bays is lit at each brightness level.
- Unknown BeamNG materials become wall/concrete (`FALLBACK`); the build reports them → add them to `SURFACE`.
- AC has no vertex colours: `make_obj.BLD_KINDS` gives each building material a comic texture per colour of BeamNG.Earth's
  table, and `bld_split` turns the colour jitter into one of 3 brightness levels.
- Road sign lettering: its texture is flipped, because the sign meshes' v runs the other way.
- Realistic water instead of comic: `[Material_Water] Materials = water, Type = LAKE` in the track's `ext_config.ini`.

## TreeFX needle lighting

Owned trees and bushes use `SUBSCATTERING=0` and `SPECULAR` and `REFLECTIVITY` at 1. `BRIGHTNESS` is 0.8
(`treefx.BRIGHTNESS`) so the crowns keep their ratio to the ground's light values; Play refreshes it in installed tracks.
Rounded leaf crowns, bushes and juniper use `SPHERE=1` to soften card lighting; needle and frond models use
`SPHERE=0`. Owned trees set `AO_OPACITY=0.75` so enclosed trunks remain visible; bushes retain native AO.
Spruce/larch cone normals and fir tips follow their surfaces. Format 16 refreshes owned models before
Play, and content-based runtime names isolate CSP's baked AO and atlases.

Keep spruce and larch needle mantles' triangles and UVs intact. Splitting triangles at wood height bands creates
horizontal lighting lines in CSP even with flat normals; wood may still be subdivided for wind. CSP's exact
lighting mechanism for that line remains unresolved. Compare sun-facing and shaded crowns at fixed exposure
with `tools/rendering_gallery.py` and [the rendering workflow](../tools/rendering_preview.md), then drive a real track.

## Limits

- 65,535 vertices per mesh (16 bit indices) → objects are split (`_<k>`; split names from the front when reading).
- AC loads the whole track at start; nothing streams. A 292 km route (±100 m): 2507 tiles, a 9.9 GB kn5, ~47 GB RAM while
  loading. Beyond ~50 km from the anchor float32 gets coarse (~1–2 cm at 150–250 km).
- The ground road surface uses 2 m terrain cells by default, optionally 1 m. A denser mesh does not smooth the road's centre line or height profile.

## kn5 format (`kn5.py`)

`sc6969`, int32 version (6) + int32 0; textures (active, name, bytes); materials (name, shader, blend, alpha test, depth
mode, parameters {name, A, vec2, vec3, vec4}, texture maps); node tree: class 1 = matrix (16 floats, rows = axes, last row
the position), class 2 = mesh (shadows, visible, transparent, vertices of 44 bytes pos/normal/uv/tangent, uint16 indices,
material, layer, LOD, bounding sphere, renderable).

CSP's Lua docs, matching the installed version: `assettocorsa\extension\internal\lua-sdk\<script type>\README.md`.
