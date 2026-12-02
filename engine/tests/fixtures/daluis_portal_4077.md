Structure cut at a portal of the Gorges de Daluis (guillaumes_daluis test track, route 4077 m)

Captured 2026-12-02 in-process from the test track's tile 2,0 (make_obj._scenery_tile, structurecut.cut's
arguments as ground.build passed them; built with the arch-bound opening rim of structurecut.opening_heights).
Anchor frame of that build (ENU, m), the portal row's centre near (557.1, 3.3).

`daluis_portal_4077.npz` holds the cut's inputs within 8 m of the portal: the terrain `p` (54, 3) and `faces` (75, 3)
with a centroid there, the floor and vault prisms within 14 m (`floors` (143, 3, 3), `headroom`, `depths`, `lays`),
the opening rims within 12 m (`openings`, pairs of x, y, lower, upper) and the approach faces (`approaches`).
Cut with these alone, the ground kept 23 faces with no area in plan on the portal row between its floor and its rim
(1.341 m2): pieces of ground standing in the opening, as in the whole tile. Elevation: IGN RGE ALTI via the build's
grading; road geometry attribution: Overture Maps Foundation, underlying OpenStreetMap contributors (CREDITS.md).
