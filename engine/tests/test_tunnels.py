"""Tunnels ("tunnels through terrain need to be added"): the floor profile, the tube mesh and the
terrain block's holes at the portals."""
import sys
import types
import unittest
from unittest.mock import patch
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "src"))
import geodesy  # noqa: E402
import grading  # noqa: E402
import roadmesh  # noqa: E402
import roads  # noqa: E402
from scenery import ground  # noqa: E402

Spec = roads.Spec


def line(x0, x1, step=4.0, y=0.0):
    xs = np.arange(x0, x1 + 1e-9, step)
    return np.c_[xs, np.full(len(xs), y)]


def face_top(face, y, over=None):
    """The highest point of the triangles `face` (n, 3, 3), all in one plane x = const, over lateral offset y; over: the
    lowest point higher than over instead (the face's inner edge over the floor, not its foot beside it). Pure."""
    zs = []
    for tri in face:
        for p, q in ((tri[0], tri[1]), (tri[1], tri[2]), (tri[2], tri[0])):
            if p[1] != q[1] and (p[1] - y) * (q[1] - y) <= 0.0:
                zs.append(p[2] + (y - p[1]) / (q[1] - p[1]) * (q[2] - p[2]))
    return max(zs) if over is None else min(z for z in zs if z > over)


def hill(xy):
    """A mountain over a 1 km tunnel: steep portal faces (1:1) up to 80 m over the line, the portals at 100 m and
    110 m."""
    x = np.asarray(xy, np.float64)[:, 0]
    return 100.0 + 0.01 * x + np.minimum(80.0, np.minimum(x, 1000.0 - x))


class Profile(unittest.TestCase):
    def test_mountain_tunnel_is_straight_between_the_portals(self):
        ln = line(0, 1000)
        z = roads.tunnel_profile([ln], hill)[0]
        self.assertAlmostEqual(z[0], 100.0, places=3)
        self.assertAlmostEqual(z[-1], 110.0, places=3)
        mid = len(z) // 2
        self.assertLess(abs(z[mid] - 105.0), 0.5)               # the straight line, not the ridge
        self.assertTrue((np.diff(z) > -1e-6).all())             # rising steadily

    def test_split_tunnel_is_one_chain(self):
        a, b = line(0, 500), line(500, 1000)
        za, zb = roads.tunnel_profile([a, b], hill)
        self.assertAlmostEqual(za[-1], zb[0], places=6)        # the joint is not a portal at the ridge's height
        self.assertLess(abs(za[-1] - 105.0), 0.5)

    def test_under_a_hollow_it_dips_no_steeper_than_the_grade(self):
        def bay(xy):            # flat land at 5 m, a 1.5 km bay at -10 m in the middle
            x = np.asarray(xy, np.float64)[:, 0]
            return np.where((x > 300) & (x < 1700), -10.0, 5.0)
        ln = line(0, 2000)
        z = roads.tunnel_profile([ln], bay)[0]
        self.assertAlmostEqual(z[0], 5.0, places=3)
        self.assertLess(z[len(z) // 2], -10.0 - roads.TUNNEL_COVER + 1.0)     # under the bed with cover
        s = np.r_[0, np.cumsum(np.hypot(*np.diff(ln, axis=0).T))]
        self.assertTrue((z >= 5.0 - roads.TUNNEL_GRADE * np.minimum(s, s[-1] - s) - 0.5).all())


class Holes(unittest.TestCase):
    def test_low_arch_sample_holes_are_distinct_from_full_tube_cells(self):
        xy = np.array([[0.0, 0.0], [30.0, 0.0]])
        part = ("low", Spec(7.0, "paved", False, "residential"),
                xy, np.array([10.0, 10.0]), 0.0)
        u = np.full((64, 64), 10.0)
        full, low = roads.tunnel_hole_mask([part], u, 15.0, 0.0, 2.0,
                                           {"low": 4.0}, split=True)
        self.assertFalse(full.any())
        self.assertTrue(low.any())
        cells = low[:-1, :-1] | low[1:, :-1] | low[:-1, 1:] | low[1:, 1:]
        self.assertTrue(cells.any())

    def test_a_cut_into_a_cliff_opens(self):
        # (Malibu Canyon Road): the road at the cliff's foot, the next sample far over the vault: no sample
        # between floor and vault, yet the square from the road up the cliff stood across the opening. The squares
        # crossing the opening are cut, the road in front stays, the rock over the vault stays.
        n, sq = 64, 2.0
        x0 = -n * sq / 2
        xs = x0 + np.arange(n) * sq
        X, Y = np.meshgrid(xs, xs)
        u = np.where(X <= 0, 10.0, 40.0)
        part = ("t", Spec(7.0, "paved", False, "primary", False), line(0, 40), np.full(11, 10.0), 0.0)
        m = roads.tunnel_hole_mask([part], u, 0.0, 0.0, sq)
        ix0 = int(np.flatnonzero(xs == 0.0)[0])
        on = np.abs(xs + sq / 2) <= 3.5          # squares across the carriageway
        self.assertTrue(m[on, ix0].all())         # the square from x 0 (the road) to 2 (the cliff): cut
        self.assertFalse(m[:, :ix0 - 1].any())    # the road in front: kept
        self.assertFalse(m[:, ix0 + 1:].any())    # the rock over the vault: kept

    def test_portal_opening_only(self):
        n, sq = 256, 2.0
        cx = cy = 0.0
        x0 = -n * sq / 2
        xs = x0 + np.arange(n) * sq
        X, Y = np.meshgrid(xs, xs)
        u = np.where(X < 0, 10.0, 10.0 + (X / 2.0))             # flat, then a hillside rising 1 m per 2 m
        part = ("t", Spec(7.0, "paved", False, "primary", False), line(0, 200), np.full(51, 10.0), 0.0)
        m = roads.tunnel_hole_mask([part], u, cx, cy, sq)
        hit = np.argwhere(m)
        self.assertTrue(len(hit) > 0)
        hx = xs[hit[:, 1]] + sq / 2         # (a hole sample cuts the engine square it is the south-west corner of)
        hy = xs[hit[:, 0]] + sq / 2
        self.assertTrue((hx >= -2.0).all() and (hx <= 2 * (roadmesh.TUNNEL_H + 1.0)).all())   # the mouth only
        self.assertTrue((np.abs(hy) <= 7.0 / 2 + roadmesh.TUNNEL_SHOULDER + 1.0).all())        # the tube's width
        self.assertFalse(m[:, xs > 40].any())                    # rock over the vault stays


class Mesh(unittest.TestCase):
    def test_tube_and_portal(self):
        pts = np.c_[line(0, 40), np.full(11, 5.0)]
        ch = roads._chunk({**roads.TUNNEL, "deck": True, "tunnel": True}, 7.0, pts)
        ch.update(fixed=True, deck=True, tunnel=True, portal=[True, False])
        P, T, UV, mats, M = roadmesh.tunnel([ch], (0.0, 0.0, 0.0))
        self.assertEqual(mats, [roadmesh.TUNNEL_SIDE, roadmesh.TUNNEL_LIGHT, roadmesh.TUNNEL_INNER])   # (the inside darker)
        lamp = T[M == 1]
        self.assertGreater(len(lamp), 0)                          # the lamps: on both walls, faced into the tube
        self.assertTrue((P[lamp][:, :, 2] < 5.0 + roadmesh.TUNNEL_WALL_H).all())
        ln = np.cross(P[lamp[:, 1]] - P[lamp[:, 0]], P[lamp[:, 2]] - P[lamp[:, 0]])
        cy = P[lamp].mean(1)[:, 1]
        self.assertTrue((ln[:, 1] * cy < 0).all())               # towards the axis (y = 0)
        self.assertTrue((cy > 0).any() and (cy < 0).any())
        self.assertAlmostEqual(P[:, 2].max(), 5.0 + roadmesh.TUNNEL_H + roadmesh.PORTAL_FRAME, places=3)
        tube = P[P[:, 0] > 1.0]                                   # past the portal face
        self.assertAlmostEqual(tube[:, 2].max(), 5.0 + roadmesh.TUNNEL_H, places=3)
        self.assertAlmostEqual(np.abs(tube[:, 1]).max(), 3.5 + roadmesh.TUNNEL_SHOULDER, places=3)
        # tube faces look inward: towards the axis
        tri = T[(P[T[:, 0], 0] > 1.0) & (P[T[:, 1], 0] > 1.0) & (P[T[:, 2], 0] > 1.0)]
        nrm = np.cross(P[tri[:, 1]] - P[tri[:, 0]], P[tri[:, 2]] - P[tri[:, 0]])
        cen = P[tri].mean(axis=1)
        to_axis = np.c_[np.zeros(len(cen)), -cen[:, 1], 5.0 + roadmesh.TUNNEL_H / 2 - cen[:, 2]]
        self.assertTrue(((nrm * to_axis).sum(1) > -1e-9).all())

    def portal(self):
        """A tube from x 0 on a floor at 5 m with its portal face at x 0: (the chunk, the face's triangles). Pure."""
        pts = np.c_[line(0, 40), np.full(11, 5.0)]
        ch = roads._chunk({**roads.TUNNEL, "deck": True, "tunnel": True}, 7.0, pts)
        ch.update(fixed=True, deck=True, tunnel=True, portal=[True, False], ground_ends=[True, False],
                  end_rows=[[[0.0, 3.5, 5.0], [0.0, -3.5, 5.0]], None])
        P, T, _UV, _mats, _M = roadmesh.tunnel([ch], (0.0, 0.0, 0.0))
        return ch, P[T][(np.abs(P[T][:, :, 0]) < 1e-6).all(1)]               # the portal face: in the plane x = 0

    def test_a_portal_opening_reaches_no_higher_than_its_face(self):
        # Gorges de Daluis: the ground over the bore stood up to 20 m over a face of TUNNEL_H + PORTAL_FRAME at the
        # portal line, and the ground's opening rose with it: the sky showed over the face's top beside its crown.
        from scenery import structurecut
        ch, face = self.portal()
        edges = structurecut.portal_edges([ch], (0.0, 0.0, 0.0))
        openings = structurecut.opening_heights(edges, 2.0, lambda xy: np.full(len(xy), 100.0))   # a cliff over it
        self.assertTrue(len(openings))
        for _x, y, _z, upper in openings:
            self.assertLessEqual(upper, face_top(face, y) + 1e-6, y)
            self.assertGreater(upper, face_top(face, y) - 0.3, y)

    def test_a_portal_opening_reaches_no_lower_than_its_arch(self):
        # Gorges de Daluis (2693 m): the elevation holds the real portal's cutting up to its face, the ground on the
        # portal line 1-2 m over the floor and 6 m higher one metre into the bore. The bore side's rim at that ground
        # stood across the opening under the arch: a wedge of ground in the air over the road. The opening is the
        # tube's: its rim no lower than the arch, where the face begins.
        from scenery import structurecut
        ch, face = self.portal()
        edges = structurecut.portal_edges([ch], (0.0, 0.0, 0.0))
        side = 3.5 + roadmesh.TUNNEL_SHOULDER
        for ground in (6.0, 8.0):                                           # a cutting to the face, a low bank
            openings = structurecut.opening_heights(edges, 2.0, lambda xy: np.full(len(xy), ground))
            self.assertTrue(len(openings))
            for _x, y, _z, upper in openings:
                if abs(y) < side - 0.05:                                    # (at the wall the arch meets the floor)
                    arch = face_top(face, y, over=5.1)
                    self.assertGreater(upper, max(ground, arch) - 0.02, y)
                    self.assertLessEqual(upper, max(ground, arch) + 1e-6, y)

    def test_no_tunnel_no_mesh(self):
        ch = roads._chunk(roads.DECK, 7.0, np.c_[line(0, 40), np.full(11, 5.0)])
        self.assertIsNone(roadmesh.tunnel([ch], (0.0, 0.0, 0.0)))


class OpenUnderpass(unittest.TestCase):
    def chunks(self, elev):
        from test_roads import features, FRAME
        f = features([[(-100, 0), (100, 0)]], ["primary"], flags=[(0, "is_tunnel")])
        tp = roads.TunnelProfiles(FRAME, lambda key: f, elev)
        return roads._tunnel_chunks(tp, [f], (-128.0, -128.0, 128.0, 128.0))

    def test_flat_ground_is_a_road_in_the_open(self):
        # a 'tunnel' under a park bridge in a trench: the ground over it never rises TUNNEL_OPEN_COVER over the road
        ch = self.chunks(lambda la, lo: np.full(np.shape(la), 10.0))
        self.assertTrue(ch)
        self.assertFalse(any(c.get("tunnel") for c in ch), "no tube or portals")
        self.assertFalse(any(c["m"] == roads.LOOK["paved"]["m"] for c in ch), "the ground already carries asphalt")
        with patch.object(roads, "ROADS_IN_GROUND", False):
            ch = self.chunks(lambda la, lo: np.full(np.shape(la), 10.0))
        self.assertTrue(any(c["m"] == roads.LOOK["paved"]["m"] for c in ch), "the separate asphalt ribbon")

    def test_under_a_hill_keeps_its_tube(self):
        from test_roads import LON, M_LON

        def hill(la, lo):
            e = (np.asarray(lo) - LON) * M_LON
            return 10.0 + np.maximum(0.0, 40.0 - np.abs(e) * 0.4)
        ch = self.chunks(hill)
        self.assertTrue(any(c.get("tunnel") for c in ch))


class OpenTwinPortal(unittest.TestCase):
    def test_straddling_the_cover_threshold_keeps_one_shared_portal(self):
        from test_roads import FRAME, features, flat

        f = features([[(-100, -4), (100, -4)], [(100, 4), (-100, 4)]], ["primary", "primary"],
                     widths=[(0, 8.), (1, 8.)], flags=[(0, "is_tunnel"), (1, "is_tunnel")])
        tp = roads.TunnelProfiles(FRAME, lambda _: f, flat)

        def ground(xy):
            x, y = xy.T
            threshold = roads.tunnels.TUNNEL_OPEN_COVER + np.where(y < 0, -.02, .02)
            return np.where(x < 72., 6., np.where(x < 76., threshold, 1.))

        box = (-128., -128., 128., 128.)
        with patch.object(tp, "_ground", ground), \
             patch.object(tp, "_surveyed_floor", side_effect=lambda _k, _pool, xy: np.zeros(len(xy))):
            covered, opened = tp.parts([f], box), tp.open_parts([f], box)
        self.assertEqual(len(covered), 2)
        self.assertEqual(len(opened), 2)
        east = [xy[np.argmax(xy[:, 0])] for _, _, xy, _, _ in covered]
        self.assertAlmostEqual(east[0][0], east[1][0], places=2)
        self.assertGreater(east[0][0], 73., "the shorter bore reaches the longer one")
        for _, _, xy, _, _ in opened:
            self.assertAlmostEqual(xy[:, 0].min(), east[0][0], places=2)


class GalleryTest(unittest.TestCase):
    """An avalanche gallery (osmtags.GALLERY_FLAG) is a tunnel whose covered sections (the elevation data's cover over
    its line) are open roads under a roof (roads.GALLERY_KIND): the map's way runs on past the roof (the Grossglockner
    road's Freiwand gallery: the way from route metre 295, the roof from 575). As a tube it stood in the open with a
    low arch's grass cap across the lanes (a wall: cars crashed into it), its terrain holes and portals in the slope."""

    def feats(self, gallery, level=True):
        import osmtags
        from test_roads import features
        return features([[(-100, 0), (100, 0)]], ["tertiary"], levels=[(0, -1.0, 0.2, 0.8)] if level else [],
                        flags=[(0, osmtags.GALLERY_FLAG, 0.2, 0.8)] if gallery else [])

    def hill(self, la, lo, slope=0.0):
        from test_roads import LAT, LON, M_LAT, M_LON
        e = (np.asarray(lo) - LON) * M_LON
        return 10.0 + np.maximum(0.0, 40.0 - np.abs(e) * 0.4) + slope * (np.asarray(la) - LAT) * M_LAT

    def test_gallery_is_a_tunnel(self):
        for level in (True, False):         # (flagged by OSM alone: Overture's plain road)
            self.assertEqual([k for _, _, k in roads.level_ranges(self.feats(True, level), 0)], ["tunnel"])
        self.assertEqual(roads.level_ranges(self.feats(False, False), 0), [])

    def test_covered_section_an_open_road_under_a_roof(self):
        from test_roads import FRAME
        box = (-128.0, -128.0, 128.0, 128.0)
        f = self.feats(True)
        tp = roads.TunnelProfiles(FRAME, lambda key: f, self.hill)
        ch = roads._tunnel_chunks(tp, [f], box)
        self.assertFalse(any(c.get("tunnel") for c in ch), "no tube, portals or holes")
        self.assertTrue(ch, "markings at the floor")
        self.assertFalse(any(c["m"] == roads.LOOK["paved"]["m"] for c in ch))
        with patch.object(roads, "ROADS_IN_GROUND", False):
            separate = roads._tunnel_chunks(tp, [f], box)
        self.assertTrue(any(c["m"] == roads.LOOK["paved"]["m"] for c in separate))
        g = roads.tile_galleries(FRAME, tp, [f], self.hill, box)
        self.assertTrue(g, "the roof over the covered section")
        z = np.concatenate([q["pts"][:, 2] for q in g])
        self.assertLess(float(np.ptp(z)), 0.5, "the floor straight under it, not over the hill")
        bare = self.feats(False)
        tb = roads.TunnelProfiles(FRAME, lambda key: bare, self.hill)
        self.assertTrue(any(c.get("tunnel") for c in roads._tunnel_chunks(tb, [bare], box)), "without the flag a tube")
        self.assertFalse(roads.tile_galleries(FRAME, tb, [bare], self.hill, box))

    def test_gallery_kinds(self):
        xy = np.c_[np.arange(6.0) * 4.0, np.zeros(6)]
        kinds = np.array([0, 1, 2, 2, 0, 1])
        on = [np.array([[0.0, 0.5], [12.0, 0.5]])]
        self.assertEqual(roads.gallery_kinds(xy, kinds, on).tolist(), [3, 3, 3, 3, 0, 1], "all on the line")
        self.assertEqual(roads.gallery_kinds(xy, kinds, on, kind=0).tolist(), [0, 0, 0, 0, 0, 1])
        self.assertEqual(roads.gallery_kinds(xy, kinds, []).tolist(), kinds.tolist())
        self.assertEqual(roads.gallery_kinds(xy, [-1, 0, 0, 0, 0, 0], on).tolist()[0], roads.UNDER_DECK)

    def test_the_roof_along_all_of_the_map_gallery(self):
        # (no cover over it in the elevation data: a gallery on a cliff, the scan seeing the rock or the road)
        from test_roads import FRAME
        f = self.feats(True)
        flat = lambda la, lo: np.full(np.shape(la), 10.0)      # noqa: E731
        tp = roads.TunnelProfiles(FRAME, lambda key: f, flat)
        g = roads.tile_galleries(FRAME, tp, [f], flat, (-128.0, -128.0, 128.0, 128.0))
        x = np.concatenate([q["pts"][:, 0] for q in g])
        self.assertLess(float(x.min()), -55.0)
        self.assertGreater(float(x.max()), 55.0)

    def gallery(self, x0=0.0, x1=30.0, side=1.0):
        """A gallery piece along x from x0 to x1 (metres along it = x), the road at 10 m, the ground under its pillars
        at 8 m (the slope falling to the valley), a 6 m road."""
        xs = np.arange(x0, x1 + 1e-9, 2.0)
        return {"pts": np.c_[xs, np.zeros(len(xs)), np.full(len(xs), 10.0), xs, np.full(len(xs), 8.0)], "w": 6.0,
                "side": side}

    def test_roof_clears_the_road_and_pillars_stand_on_the_valley_side(self):
        P, T, UV, mats, M = roadmesh.tunnel([], (0.0, 0.0, 0.0), galleries=[self.gallery()])
        under = P[:, 2] < 10.0 + roadmesh.GALLERY_H - 1e-6     # under the roof (y across, z up): beside the road
        self.assertTrue((np.abs(P[under, 1]) > 3.0).all(), "nothing in the road's way")
        self.assertTrue((P[:, 1].min() < -3.0) and (P[:, 1].max() > 3.0), "the roof across it")
        low = P[:, 2] < 10.0 - 1e-6
        self.assertTrue((P[low, 1] < -3.0).any(), "pillars down on the valley side (y < 0: side +1 = left = +y)")
        self.assertAlmostEqual(float(P[:, 2].min()), 8.0 - roadmesh.GALLERY_FOOT_M, msg="down to their ground")
        self.assertTrue((P[P[:, 1] > 3.0, 2] >= 10.0 - roadmesh.GALLERY_FOOT_M - 1e-6).all(), "the wall on the road")
        self.assertEqual(mats[0], roadmesh.TUNNEL_SIDE)

    def pillars(self, mesh):
        P = mesh[0]
        return sorted({round(float(x), 2) for x in P[np.isclose(P[:, 2], 8.0 - roadmesh.GALLERY_FOOT_M), 0]})

    def test_pillars_each_once_across_a_tile_edge(self):
        whole = self.pillars(roadmesh.tunnel([], (0.0, 0.0, 0.0), galleries=[self.gallery()]))
        halves = self.pillars(roadmesh.tunnel([], (0.0, 0.0, 0.0), galleries=[self.gallery(0, 14), self.gallery(14, 30)]))
        self.assertEqual(whole, halves)
        self.assertEqual(len(whole), 2 * 5, "5 pillars, each's two faces along")

    def test_mountain_side_from_the_slope(self):
        from test_roads import FRAME
        f = self.feats(True)
        for slope, side in ((0.5, 1.0), (-0.5, -1.0)):
            elev = lambda la, lo, sl=slope: self.hill(la, lo, sl)     # noqa: E731
            tp = roads.TunnelProfiles(FRAME, lambda key: f, elev)
            g = roads.tile_galleries(FRAME, tp, [f], elev, (-128.0, -128.0, 128.0, 128.0))
            self.assertTrue(g)
            self.assertTrue(all(q["side"] == side for q in g), "the mountain where the ground rises")


class ApproachTest(unittest.TestCase):
    """A tunnel's floor is hulled over its approaches too (roads.approach_floor), the approaches' road held at that hull
    (grading._with_lows): hulled over the tunnel alone its portal stood on the elevation data's one point there (the
    Freiwand gallery's: a 6 m step of the cliff), the road 30 % up to it and 11 % on, a crest."""

    def test_portal_on_a_step_lies_on_the_approach_line(self):
        s = np.arange(0.0, 101.0, 4.0)
        g = 100.0 + 0.11 * s + np.where(s < 6.0, 6.0, 0.0) + np.where(s > 10.0, 8.0, 0.0)     # (a step at the portal)
        sa = np.arange(4.0, 61.0, 4.0)
        before = (sa, 100.0 - 0.10 * sa)
        alone, _ = roads.tunnel_sections(s, g)
        floor, kinds, (hb, ha) = roads.approach_floor(s, g, before, None)
        self.assertGreater(alone[0], 105.0, "alone: on the step")
        self.assertLess(floor[0], 101.0, "with the approach: on its line")
        self.assertIsNone(ha)
        self.assertTrue((hb <= before[1] + 1e-9).all(), "the approach only lowered")
        self.assertEqual(len(floor), len(s))

    def test_surveyed_approaches_anchor_both_portals_above_terrain_dips(self):
        s = np.arange(0., 33., 4.)
        sa = s[1:]
        points = np.c_[sa, np.zeros(len(sa))]
        before = (sa, np.full(len(sa), 82.), points, np.full(len(s), 100.))
        after = (sa, np.full(len(sa), 88.), points, np.full(len(s), 104.))
        floor, kinds, approaches = roads.approach_floor(s, np.full(len(s), 125.), before, after)
        np.testing.assert_allclose(floor, 100. + s / 8)
        np.testing.assert_allclose(approaches[0], 100.)
        np.testing.assert_allclose(approaches[1], 104.)
        self.assertTrue(np.any(kinds > 0))
        self.assertEqual(len(kinds), len(s))

    def test_an_approach_on_the_hull_stays(self):
        s = np.arange(0.0, 201.0, 4.0)
        g = 100.0 + 0.05 * s + np.maximum(0.0, 40.0 - np.abs(s - 100.0) * 0.4)     # (a hill over the tunnel)
        sa = np.arange(4.0, 61.0, 4.0)
        before, after = (sa, 100.0 - 0.02 * sa), (sa, 110.0 + 0.08 * sa)        # (a sag at each portal)
        _f, _k, (hb, ha) = roads.approach_floor(s, g, before, after)
        self.assertTrue(np.allclose(hb, before[1]) and np.allclose(ha, after[1]))

    def test_portal_approaches(self):
        tunnel = np.array([[0.0, 0.0], [100.0, 0.0]])
        on = np.array([[100.5, 0.0], [300.0, 0.0]])          # (the road on, its end at the portal)
        side = np.array([[100.0, 0.0], [100.0, -200.0]])      # (a side road off it there, at right angles)
        back = np.array([[100.0, 0.0], [20.0, 1.0]])          # (one back along the tunnel)
        before, after = roads.portal_approaches(tunnel, [side, back, on], 50.0)
        self.assertIsNone(before)
        self.assertAlmostEqual(float(after[0, 0]), 100.5)
        self.assertAlmostEqual(float(np.hypot(*(after[-1] - after[0]))), 50.0, places=6)

    def test_the_approach_profile_held_at_the_hull(self):
        lows = [(np.array([[0.0, 0.0], [40.0, 0.0]]), np.array([10.0, 14.0]))]
        obs = grading._with_lows(None, lows)
        z = obs(np.array([[20.0, 0.0], [40.0, 0.0], [60.0, 0.0]]), None)
        self.assertAlmostEqual(float(z[0]), 12.0)
        self.assertTrue(np.isnan(z[2]), "past its end: the ground's")
        self.assertTrue(np.isnan(obs(np.array([[20.0, 5.0], [30.0, 5.0]]), None)).all(), "off its line: the ground's")
        self.assertIs(grading._with_lows(None, []), None)

    def test_a_road_crossing_an_approach_is_not_held(self):
        lows = [(np.array([[0.0, 0.0], [40.0, 0.0]]), np.array([10.0, 14.0]))]
        z = roads.approach_heights(np.array([[20.0, -4.0], [20.0, 0.0], [20.0, 4.0]]), lows)
        self.assertTrue(np.isnan(z).all(), "across it: another road at its own height")

    def test_a_road_starting_inside_a_carried_on_tube_is_its_approach(self):
        # (an underpass carried on 8 m past its map end, _clear_portals: the road's way still starts at the map's end)
        tunnel = np.array([[0.0, 0.0], [100.0, 0.0]])
        road = np.array([[92.0, 0.3], [300.0, 0.0]])
        (before, after), (m0, m1) = roads.portal_roads(tunnel, [road], 50.0)
        self.assertIsNone(before)
        self.assertEqual(m0, 0.0)
        self.assertAlmostEqual(float(after[0, 0]), 100.0, places=2)
        self.assertAlmostEqual(m1, 8.0, places=2)
        self.assertAlmostEqual(float(np.hypot(*(after[-1] - after[0]))), 50.0, places=6)

    def test_a_road_ending_inside_without_passing_the_portal_is_none(self):
        tunnel = np.array([[0.0, 0.0], [100.0, 0.0]])
        side = np.array([[92.0, 0.0], [92.0, 200.0]])        # (off to the side over the tube)
        back = np.array([[92.0, 0.0], [20.0, 0.0]])          # (back along it)
        self.assertEqual(roads.portal_roads(tunnel, [side, back], 50.0), ((None, None), (0.0, 0.0)))

    def test_the_road_inside_the_tube_is_held_at_its_floor(self):
        s = np.arange(0.0, 101.0, 4.0)
        xy = np.c_[s, np.zeros(len(s))]
        floor = 100.0 + 0.0 * s
        app = (np.array([4.0, 8.0]), np.array([100.2, 100.2]), np.array([[104.0, 0.0], [108.0, 0.0]]))
        hull = np.array([100.0, 100.0])
        (line, z), = roads.portal_lows(xy, s, floor, (None, app), (None, hull), (0.0, 8.0), 4.0)
        self.assertLessEqual(float(line[0, 0]), 88.0, "back past the road's end inside")
        road = np.array([[92.0, 0.0], [96.0, 0.0], [100.0, 0.0], [104.0, 0.0]])
        self.assertTrue(np.allclose(roads.approach_heights(road, [(line, z)]), 100.0))

    def test_a_road_ending_at_the_portal_is_held_from_there(self):
        s = np.arange(0.0, 101.0, 4.0)
        xy = np.c_[s, np.zeros(len(s))]
        app = (np.array([4.0]), np.array([100.2]), np.array([[104.0, 0.0]]))
        (line, z), = roads.portal_lows(xy, s, 100.0 + 0.0 * s, (None, app), (None, np.array([100.0])), (0.0, 0.0), 4.0)
        self.assertEqual(line.tolist(), [[100.0, 0.0], [104.0, 0.0]])


class LowArch(unittest.TestCase):
    def test_a_park_bridge_is_a_low_stone_arch(self):
        # 5 m of ground over a short 'tunnel' (Central Park's West Drive over the 86th Street Transverse): a tube that
        # fits under it (ground - TUNNEL_SOIL_M), of stone, straight between its portals; no lamps
        from test_roads import features, FRAME, LON, M_LON
        f = features([[(-20, 0), (20, 0)]], ["residential"], flags=[(0, "is_tunnel")])

        def arch(la, lo):
            e = (np.asarray(lo) - LON) * M_LON
            return 10.0 + np.where(np.abs(e) < 15.0, 5.0, 0.0)
        tp = roads.TunnelProfiles(FRAME, lambda key: f, arch)
        ch = roads._tunnel_chunks(tp, [f], (-128.0, -128.0, 128.0, 128.0))
        tube = [c for c in ch if c.get("tunnel")]
        self.assertTrue(tube)
        h = tube[0]["tunnel_h"]
        self.assertAlmostEqual(h, 5.0 - roads.TUNNEL_SOIL_M, delta=0.3)
        zs = np.concatenate([np.asarray(c["n"])[:, 2] for c in tube])
        self.assertLess(np.ptp(zs), 0.1, "straight, no dip")
        for c in tube:
            c["portal"] = [True, True]
        P, T, UV, mats, M = roadmesh.tunnel(tube, (0.0, 0.0, 0.0))
        self.assertIn(roadmesh.TUNNEL_STONE, mats)
        self.assertNotIn(1, set(M.tolist()), "no lamps under an arch")
        # its face to just over the ground over the portal (15 m here), its top stone under that
        self.assertLess(P[:, 2].max(), 15.0 + roads.PORTAL_GROUND_M + 0.01)


    def test_a_motorway_s_low_arch_is_concrete(self):
        # the Gotthard road tunnel's portal at Goeschenen (a cut-and-cover box under a meadow) stood as a park's stone arch
        from test_roads import features, FRAME, LON, M_LON
        f = features([[(-20, 0), (20, 0)]], ["motorway"], flags=[(0, "is_tunnel")])

        def arch(la, lo):
            e = (np.asarray(lo) - LON) * M_LON
            return 10.0 + np.where(np.abs(e) < 15.0, 5.0, 0.0)
        tp = roads.TunnelProfiles(FRAME, lambda key: f, arch)
        tube = [c for c in roads._tunnel_chunks(tp, [f], (-128.0, -128.0, 128.0, 128.0)) if c.get("tunnel")]
        self.assertTrue(tube and all(c.get("concrete") for c in tube))
        for c in tube:
            c["portal"] = [True, True]
        _P, _T, _UV, mats, M = roadmesh.tunnel(tube, (0.0, 0.0, 0.0))
        used = {mats[i] for i in set(M.tolist())}
        self.assertFalse(used & {roadmesh.TUNNEL_STONE, roadmesh.TUNNEL_STONE_IN}, used)


class PortalCover(unittest.TestCase):
    def test_a_major_road_s_shallow_open_end_is_covered_a_park_road_s_is_not(self):
        # the Gotthard road tunnel's north portal: a cut-and-cover box under ~3 m of meadow, then the mountain
        kinds = np.array([0, 0, 0, 0, 2, 2, 2, 2, 0])
        cover = np.array([3.0, 3.0, 2.5, 3.5, 50.0, 80.0, 60.0, 9.0, 0.2])
        s = np.arange(len(kinds)) * 4.0
        trunk = Spec(9.0, "paved", False, "trunk")
        got = roads.portal_cover(kinds, cover, trunk, s)
        self.assertEqual(got[:4].tolist(), [1, 1, 1, 1])
        self.assertEqual(got[-1], 0, "no ground over it: an open approach stays open")
        park = Spec(7.0, "paved", False, "secondary")
        self.assertEqual(roads.portal_cover(kinds, cover, park, s).tolist(), kinds.tolist())
        self.assertEqual(roads.portal_cover(np.zeros(5, np.int64), np.full(5, 3.0), trunk, s[:5]).tolist(), [0] * 5)

    def test_a_short_shallow_end_joins_the_tube_behind_it(self):
        # The Kollmanntunnel's east portal (A2, Griffen): 1.5 m under 3.3 m of ground, then the hill. As a low arch
        # of its own it was a 1.5 m box before the full tube, whose higher vault stood out over the box's face.
        kinds = np.array([0, 0, 0, 2, 2, 2, 2, 2])
        cover = np.array([0.1, 3.3, 3.5, 8.5, 12.0, 13.0, 15.0, 16.0])
        s = np.array([0.0, 0.6, 1.5, 5.4, 9.3, 13.2, 17.0, 20.9])
        got = roads.portal_cover(kinds, cover, Spec(11.6, "paved", False, "motorway"), s)
        self.assertEqual(got.tolist(), [2] * 8)


class ArchRaise(unittest.TestCase):
    def test_ground_over_a_low_arch_stays_over_its_vault(self):
        xy = np.array([[0.0, 0.0], [30.0, 0.0]])
        part = ("a", Spec(7.0, "paved", False, "residential"), xy, np.array([10.0, 10.0]), 0.0)
        px = np.array([1.0, 15.0, 15.0, 15.0, 40.0])
        py = np.array([0.0, 0.0, 4.0, 20.0, 0.0])
        z = np.array([10.0, 12.0, 12.0, 12.0, 12.0])
        out = roads.arch_raise([part], {"a": 4.0}, px, py, z)
        self.assertAlmostEqual(out[0], 9.98, msg="the mouth: flat at the floor (cut away)")
        self.assertAlmostEqual(out[1], 10.0 + 4.0 + roads.ARCH_SOIL_MIN)
        self.assertAlmostEqual(out[2], 10.0 + 4.0 + roads.ARCH_SOIL_MIN, msg="beside the vault too")
        self.assertEqual(out[3], 12.0, "away from it as it was")
        self.assertEqual(out[4], 12.0, "past its portal as it was")
        self.assertTrue(np.array_equal(roads.arch_raise([part], {}, px, py, z), z), "a full tunnel: nothing")

    def test_a_twin_arch_past_the_shared_tube_lies_open(self):
        """(twin_spans) two carriageways under one tube, one mapped 10 m longer: under the shared tube the ground is
        raised over both; on the longer one's 10 m past it (no tube over it) it is cut to its floor, as at a mouth."""
        spec = Spec(11.0, "paved", False, "trunk")
        a = ("a", spec, np.array([[0.0, 0.0], [70.0, 0.0]]), np.array([10.0, 10.0]), 0.0)
        b = ("b", spec, np.array([[70.0, 9.5], [10.0, 9.5]]), np.array([10.0, 10.0]), 0.0)
        px = np.array([6.0, 40.0, 40.0])
        py = np.array([0.0, 0.0, 9.5])
        z = np.full(3, 12.0)
        out = roads.arch_raise([a, b], {"a": 4.0, "b": 4.0}, px, py, z)
        self.assertAlmostEqual(out[0], 9.98, msg="past the shared tube: open at its floor")
        self.assertAlmostEqual(out[1], 10.0 + 4.0 + roads.ARCH_SOIL_MIN, msg="under the tube: over the vault")
        self.assertAlmostEqual(out[2], 10.0 + 4.0 + roads.ARCH_SOIL_MIN, msg="the other twin too")

    def test_far_from_the_anchor_the_ground_meets_the_floor_in_its_frame(self):
        """(block_arch_raise) the callers' ground heights are geodetic, a tunnel's floor lies in the anchor's frame,
        which rises off the ellipsoid by about d²/2R: 13 m at 13 km. Mixed, Grafenstein's A2 underpasses got 13 m pits
        before their portals. In one frame: the mouth at the floor, the vault under its soil, the rest as it was."""
        frame = geodesy.EnuFrame(46.6, 14.5)
        la, lo, _ = frame.enu_to_geodetic(np.array([13001.0, 13015.0, 13015.0]), np.array([0.0, 0.0, 20.0]), 0.0)
        e, _, u0 = frame.geodetic_to_enu(la, lo, 0.0)
        per_m = frame.geodetic_to_enu(la, lo, 1.0)[2] - u0
        h = (432.0 - u0) / per_m                    # the ground 432 m up in the frame, as geodetic heights
        xy = np.array([[e[0] - 1.0, 0.0], [e[0] + 29.0, 0.0]])
        part = ("a", Spec(8.0, "paved", False, "trunk"), xy, np.array([430.0, 430.0]), 0.0)
        tunnels = types.SimpleNamespace(parts=lambda cells, box: [part], heights={"a": 5.0}, mouths={"a": (True, True)})
        out = roads.block_arch_raise(tunnels, lambda key: None, frame, la, lo, h, (12980.0, -30.0, 13040.0, 30.0))
        u = frame.geodetic_to_enu(la, lo, out)[2]
        np.testing.assert_allclose(u[:2], [430.0 - 0.02, 430.0 + 5.0 + roads.ARCH_SOIL_MIN], rtol=0, atol=0.002)
        self.assertEqual(out[2], h[2], "beside it as it was")


class Sections(unittest.TestCase):
    """A long 'tunnel' cut by its cover (Central Park's 79th Street Transverse, 683 m in the map: a sunken road with
    arches and a short rock tunnel, drawn as one concrete tube)."""

    def ground(self):
        s = np.arange(0.0, 400.0 + 1e-9, 4.0)
        g = np.full(len(s), 10.0)
        g[(s > 60) & (s < 100)] = 15.5           # a park bridge: a low arch
        g[(s > 200) & (s < 300)] = 25.0          # a hill: a full tunnel
        return s, g

    def test_kinds(self):
        s, g = self.ground()
        floor, k = roads.tunnel_sections(s, g)
        self.assertTrue(np.allclose(floor, 10.0))
        self.assertTrue((k[(s > 64) & (s < 96)] == 1).all())
        self.assertTrue((k[(s > 204) & (s < 296)] == 2).all())
        self.assertTrue((k[(s < 56) | ((s > 104) & (s < 196)) | (s > 304)] == 0).all())

    def test_short_gaps_merge(self):
        s, g = self.ground()
        g[(s > 240) & (s < 246)] = 11.0          # a dip under a full tunnel's cover: one tunnel still
        _f, k = roads.tunnel_sections(s, g)
        self.assertTrue((k[(s > 204) & (s < 296)] == 2).all())

    def test_one_line_three_parts(self):
        from test_roads import features, FRAME, LON, M_LON
        f = features([[(-200, 0), (200, 0)]], ["residential"], flags=[(0, "is_tunnel")])
        s0, g0 = self.ground()

        def elev(la, lo):
            e = (np.asarray(lo) - LON) * M_LON + 200.0
            return np.interp(e, s0, g0)
        tp = roads.TunnelProfiles(FRAME, lambda key: f, elev)
        box = (-256.0, -256.0, 256.0, 256.0)
        ch = roads._tunnel_chunks(tp, [f], box)
        tube = [c for c in ch if c.get("tunnel")]
        hs = sorted({round(c["tunnel_h"], 2) for c in tube})
        self.assertEqual(len(hs), 2, "a low arch and a full tube")
        self.assertAlmostEqual(hs[0], 5.5 - roads.TUNNEL_SOIL_M, delta=0.3)
        self.assertEqual(hs[1], roadmesh.TUNNEL_H)
        self.assertTrue(any(c["m"] == roads.LOOK["paved"]["m"] for c in ch), "open road between them")
        parts = tp.parts([f], box)
        self.assertEqual(len(parts), 2)
        self.assertTrue(all(tp.mouth(p[0]) == (True, True) for p in parts))

    def test_no_hole_where_an_arch_meets_a_tunnel(self):
        # a low arch running straight on into a full tunnel: no mouth inside the hill
        xy = np.array([[0.0, 0.0], [30.0, 0.0]])
        part = ("a", Spec(7.0, "paved", False, "residential"), xy, np.array([10.0, 10.0]), 0.0)
        sq, n = 1.0, 64
        u = np.full((n, n), 15.0)
        u[:, :] = 10.0 + 0.0 * u                 # ground at the floor: a mouth would be cut
        m_both = roads.tunnel_hole_mask([part], u, 15.0, 0.0, sq, {"a": 4.0})
        m_one = roads.tunnel_hole_mask([part], u, 15.0, 0.0, sq, {"a": 4.0}, {"a": (True, False)})
        xs = 15.0 - n * sq / 2 + np.arange(n) * sq
        # (the squares from the flat mouth band, LOW_HOLE_M, up to the soil: about LOW_HOLE_M in from each portal)
        self.assertTrue(m_both[:, xs > 25].any())
        self.assertFalse(m_one[:, xs > 25].any())
        self.assertTrue(m_one[:, xs < 4].any())

    def test_a_low_arch_s_mouth_cuts_no_square_past_its_portal(self):
        # (Malaga): a portal facing +x had the squares of its last samples cut, reaching a grid step out
        # past the face into the open road in front (a hole cars fell through)
        for sq in (1.0, 2.0):
            xy = np.array([[0.0, 0.0], [30.0, 0.0]])
            part = ("a", Spec(7.0, "paved", False, "residential"), xy, np.array([10.0, 10.0]), 0.0)
            n = 64
            u = np.full((n, n), 10.0)
            m = roads.tunnel_hole_mask([part], u, 15.0, 0.0, sq, {"a": 4.0})
            xs = 15.0 - n * sq / 2 + np.arange(n) * sq
            iy, ix = np.nonzero(m)
            self.assertTrue(len(ix))
            self.assertLessEqual((xs[ix] + sq).max(), 30.0 + 1e-6, sq)      # (a square spans [x, x + sq])
            self.assertGreaterEqual(xs[ix].min(), 0.0 - 1e-6, sq)


class TwinTunnels(unittest.TestCase):
    """two carriageways 9.5 m apart, each an 11 m road in its own tube, the tubes through each other."""

    def parts(self, gap=9.5, length=220.0, dz=0.0):
        a = ("a", Spec(11.0, "paved", False, "trunk"), np.array([[0.0, 0.0], [length, 0.0]]), np.array([10.0, 11.0]), 0.0)
        b = ("b", Spec(11.0, "paved", False, "trunk"), np.array([[length, gap], [0.0, gap]]),
             np.array([11.0 + dz, 10.0 + dz]), 0.0)
        return [a, b]

    def test_found_with_a_midline_and_a_width_round_both(self):
        tw = roads.twin_tunnels(self.parts())
        self.assertEqual(len(tw), 1)
        plan = tw[0]
        mid = plan.mid
        self.assertEqual(plan.indices, [0, 1])
        self.assertTrue(np.allclose(mid[:, 1], 4.75))
        np.testing.assert_allclose(np.linalg.norm(np.diff(plan.outer[:,:,:2], axis=1), axis=2), 9.5 + 11.0)
        self.assertAlmostEqual(float(mid[0, 2]), 10.0, places=6)
        self.assertEqual(roads.twin_tunnels(self.parts(gap=40.0)), [], "apart: two tubes")
        self.assertEqual(roads.twin_tunnels(self.parts(dz=5.0)), [], "one over the other: two tubes")

    def test_shared_front_uses_both_complete_floor_rows_in_any_order(self):
        for start in (0., 3., 25.):
            parts = self.parts(length=100.)
            parts[1][2][-1, 0] = start
            for a in (1, -1):
                for b in (1, -1):
                    ways = [(f, sp, xy[::d], z[::d], lon) for (f,sp,xy,z,lon), d in zip(parts,(a,b))]
                    for ordered in (ways, ways[::-1]):
                        plan, = roads.twin_tunnels(ordered)
                        np.testing.assert_allclose(plan.outer[[0,-1], :, 0], [[start,start],[100.,100.]], atol=1e-8)

    def test_skew_front_supported_across_each_banked_floor_and_tile_seam(self):
        parts = self.parts(gap=12., length=100.)
        parts[1] = ("b", parts[1][1]._replace(width=10.),
                    np.array([[100.,13.],[55.,12.],[12.,10.]]), np.array([11.,10.5,10.]), 0.)
        class Profiles:
            def parts(self, cells, exact):
                return parts
        from unittest.mock import patch
        with patch("roads.tunnels._tunnel_bank", side_effect=lambda _, xy, fid: np.full(len(xy), .04 if xy[0,0]==0 else -.02)):
            tiles = [roads._tunnel_chunks(Profiles(), [], box) for box in
                     ((-50.,-50.,50.,100.), (50.,-50.,150.,100.))]
        for chunks in tiles:
            tube, = [c for c in chunks if c.get("tube_only")]
            floors = [np.asarray(c["floor_rows"]) for c in chunks if c.get("shared_floor")]
            self.assertEqual(len(floors), 2)
            np.testing.assert_allclose(floors[0][:, 0], floors[1][:, -1], atol=1e-8)
            roof = np.asarray(tube["outer_rows"])
            np.testing.assert_allclose(roof[:,0], floors[1][:,0])
            np.testing.assert_allclose(roof[:,1], floors[0][:,-1])
            line = parts[1][2]
            self.assertGreaterEqual(np.min((roof[0,:,:2]-line[-1]) @ (line[-2]-line[-1])), -1e-7)
        t = [next(c for c in chunks if c.get("tube_only")) for chunks in tiles]
        np.testing.assert_allclose(t[0]["outer_rows"][-1], t[1]["outer_rows"][0])
        self.assertEqual(t[0]["portal"], [True,False])
        self.assertEqual(t[1]["portal"], [False,True])

    def test_exported_shared_floor_has_one_support_and_both_road_owners(self):
        from scenery import structurecut
        parts = self.parts(gap=12.5, length=100.)
        parts[1][2][-1,0] = 3.
        class Profiles:
            def parts(self, cells, box):
                return parts
            def cap_m(self, fid):
                return (2.,4.) if fid=="a" else (6.,1.5)
            def portal_ups(self, fid):
                return (3.,4.) if fid=="a" else (6.,2.)
        chunks = roads._tunnel_chunks(Profiles(), [], (-10.,-30.,110.,50.))
        tube, = [c for c in chunks if c.get("tube_only")]
        self.assertEqual(tube["cap_m"], [1.5,4.])
        owners = []
        pos, faces, *_ = roadmesh.deck(chunks,(0.,0.,0.),ownership=owners)
        self.assertEqual({fid for _,_,fid in owners}, {"a","b"})
        support = pos[faces]
        volume, head, _depths, _lays = structurecut.volumes([], chunks)
        vault = volume[np.isfinite(head).all(axis=1)]
        tail = volume[np.isposinf(head).all(axis=1)]
        self.assertAlmostEqual(vault[:,:,0].min(),3.)
        self.assertAlmostEqual(tail[:,:,0].min(),0.)
        self.assertAlmostEqual(tail[:,:,0].max(),3.)
        self.assertAlmostEqual(volume[:,:,0].max(),100.)
        wall, tri, *_ = roadmesh.tunnel(chunks,(0.,0.,0.))
        shell = wall[tri]
        # Probe inside each road, the median halves and both concrete shoulders, away from
        # tessellation edges. Decorations, backs of portals and the vault cannot support wheels.
        floor = np.concatenate((support,shell[shell[:,:,2].max(1)<12.]))
        for x in (3.01,55.1,99.98):
            for y in (-6.1,-3.2,5.71,6.37,12.51,18.7):
                a,b,c = floor[:,:,:2].transpose(1,0,2)
                v,w,d = b-a,c-a,np.array([x,y])-a
                cross = lambda u,v: u[:,0]*v[:,1]-u[:,1]*v[:,0]
                det = cross(v,w)
                u = cross(d,w)/np.where(abs(det)>1e-9,det,1.)
                t = cross(v,d)/np.where(abs(det)>1e-9,det,1.)
                self.assertEqual(((abs(det)>1e-9)&(u>=0)&(t>=0)&(u+t<=1)).sum(),1,(x,y))

    def test_the_front_row_is_straight_across_each_floor_when_its_approaches_arrive_bound(self):
        # Grafenstein's A2 at 545 m: approaches at 6.6 % and 3.3 %; the seam bent each inner edge 10 cm in the front row
        import grading
        spec = Spec(11.6, "paved", False, "motorway", True)
        parts = [("a.0#0", spec, np.array([[0.0, 0.0], [100.0, 0.0]]), np.array([100.37, 100.9]), 0.0),
                 ("b.0#0", spec, np.array([[100.0, 10.4], [0.0, 10.4]]), np.array([100.6, 100.0]), 0.0)]
        x = np.arange(-80.0, 0.1, 2.0)
        a = grading.Plan(np.c_[x, np.zeros(len(x))], np.full(len(x), 100.37), 4.95, (False, False))
        b = grading.Plan(np.c_[x[::-1], np.full(len(x), 10.4)], np.full(len(x), 100.0), 4.95, (False, False))
        a.bank, b.bank = np.full(len(x), -0.066), np.full(len(x), 0.033)
        ends, _ = grading.tunnels.tunnel_boundaries([(f, sp, xy, z, 1) for f, sp, xy, z, _ in parts])
        for fid, plan in (("a", a), ("b", b)):
            grading.tunnels.connect_floor(plan, fid, ends, None)

        class Profiles:
            def parts(self, cells, exact):
                return parts

            def plans_at(self, xy):
                return [a, b]
        chunks = roads._tunnel_chunks(Profiles(), [], (-50.0, -50.0, 150.0, 60.0))
        for c in chunks:
            if c.get("shared_floor"):
                row = np.asarray(c["floor_rows"])[0]
                half = np.linalg.norm(row[[0, 2], :2] - row[1, :2], axis=1)
                slopes = [(row[0, 2] - row[1, 2]) / half[0], (row[1, 2] - row[2, 2]) / half[1]]
                self.assertAlmostEqual(*slopes, delta=0.0002, msg=c["fid"])

    def test_ends_centimetres_apart_leave_no_open_floor(self):
        # Grafenstein's A2 at 900 m: ends 3 cm apart, the seam's sideways step left a sliver of open floor 1 m wide at
        # the front; the terrain cut took the hill over it to the sky, a 5 m needle standing in the mouth
        for stagger in (0.03, 0.3):
            parts = self.parts(length=100.)
            parts[1][2][-1, 0] = -stagger
            plan, = roads.twin_tunnels(parts)
            self.assertTrue(all(t is None for tails in plan.tails for t in tails), stagger)
        parts = self.parts(length=100.)
        parts[1][2][-1, 0] = -3.0
        plan, = roads.twin_tunnels(parts)
        b = [parts[i][0] for i in plan.indices].index("b")
        self.assertTrue(any(t is not None for t in plan.tails[b]), "metres: an open floor")

    def test_three_parallel_carriageways_have_one_vault_and_two_seams(self):
        parts = self.parts()
        f, sp, xy, z, lon = parts[0]
        parts.append(("c", sp, xy+[0.,19.], z, lon))
        for order in (parts, parts[::-1], [parts[2],parts[0],parts[1]]):
            plan, = roads.twin_tunnels(order)
            self.assertEqual([order[i][0] for i in plan.indices], ["a","b","c"])
            np.testing.assert_allclose(plan.rows[:,:-1,0], plan.rows[:,1:,2])

    def test_pieces_of_one_tube_are_no_twins(self):
        # a 1 m low arch at the portal, then the full tube: every point of the short piece lies by the long one
        short = np.array([[0.0, 0.0], [1.1, 0.0]])
        long_ = np.array([[1.1, 0.0], [650.0, 0.0]])
        spec = Spec(11.6, "paved", False, "motorway")
        for fa, fb in (("w.1#0", "w.1#1"), ("w1", "w2")):      # split by its sections / by the map into two ways
            parts = [(fa, spec, short, np.array([10.0, 10.0]), 0.0), (fb, spec, long_, np.array([10.0, 2.0]), 0.0)]
            self.assertEqual(roads.twin_tunnels(parts), [], (fa, fb))
            tubes = [c for c in roads._tunnel_chunks(type("T", (), {"parts": lambda self, c, e: parts})(), [],
                                                     (-50.0, -50.0, 700.0, 50.0)) if c.get("tunnel") and not c.get("no_tube")]
            self.assertGreater(max(np.hypot(*np.diff(np.asarray(c["n"])[:, :2], axis=0).T).sum() for c in tubes), 600.0)
        self.assertEqual(len(roads.twin_tunnels(self.parts())), 1, "two carriageways side by side still are")

    def test_chunks_one_tube_round_both(self):
        class T:
            def __init__(self, parts):
                self._p = parts

            def parts(self, cells, exact):
                return self._p
        ch = roads._tunnel_chunks(T(self.parts()), [], (-50.0, -50.0, 300.0, 300.0))
        tubes = [c for c in ch if c.get("tunnel") and not c.get("no_tube")]
        self.assertTrue(tubes and all(c.get("tube_only") and not c.get("deck") for c in tubes))
        floors = [c for c in ch if c.get("no_tube")]
        self.assertEqual(len({round(c["n"][0][1], 1) for c in floors}), 2, "both carriageways' floors")
        self.assertTrue(all(c.get("deck") for c in floors))
        mesh = roadmesh.tunnel(ch, (0.0, 0.0, 0.0))
        self.assertIsNotNone(mesh)
        P = mesh[0]
        self.assertLess(float(P[:, 1].min()), -5.5)     # the walls outside both carriageways
        self.assertGreater(float(P[:, 1].max()), 9.5 + 5.5)

    def test_holes_round_both_and_their_mouths(self):
        parts = self.parts()
        n, sq = 128, 2.0
        u = np.full((n, n), 30.0)                       # a hill over them: the tubes' insides are not cut ...
        xs = 110.0 - n * sq / 2 + np.arange(n) * sq
        m = roads.tunnel_hole_mask(parts, u, 110.0, 0.0, sq)
        ys = 0.0 - n * sq / 2 + np.arange(n) * sq
        mid_row = int(np.argmin(np.abs(ys - 4.75)))
        self.assertTrue(m[mid_row, (xs > 0) & (xs < 4)].any(), "... but the shared mouth is, between them too")
        self.assertFalse(m[mid_row, (xs > 20) & (xs < 200)].any())


class PortalApron(unittest.TestCase):
    def test_floor_stops_at_the_portal_and_owns_its_road(self):
        class T:
            def parts(self, cells, exact):
                return [("a", Spec(7.0, "paved", False, "trunk"), np.array([[0.0, 0.0], [100.0, 0.0]]),
                         np.array([10.0, 12.0]), 0.0)]

            def mouth(self, fid):
                return (True, False)            # its end runs on into the next piece
        ch = roads._tunnel_chunks(T(), [], (-50.0, -50.0, 300.0, 300.0))
        floors = [c for c in ch if c.get("deck")]
        self.assertTrue(floors)
        self.assertTrue(all(c["fid"] == "a" for c in floors))
        self.assertEqual(min(row[0] for c in floors for row in c["n"]), 0.)
        self.assertEqual(max(row[0] for c in floors for row in c["n"]), 100.)
        self.assertIsNotNone(roadmesh.tunnel(ch, (0.0, 0.0, 0.0)))
        self.assertTrue(all(c.get("tunnel") and not c.get("no_tube") for c in ch if c.get("deck") and not c.get("no_tube")))


class FloorAt(unittest.TestCase):
    def test_in_the_tube_and_beside_it(self):
        # a teleport into a park arch: the car on its floor, not the soil over it
        part = ("a", Spec(7.0, "paved", False, "residential"), np.array([[-20.0, 0.0], [20.0, 0.0]]),
                np.array([10.0, 12.0]), 0.0)
        self.assertAlmostEqual(roads.tunnel_floor_at([part], 0.0, 1.0), 11.0)
        self.assertIsNone(roads.tunnel_floor_at([part], 0.0, 3.5 + roadmesh.TUNNEL_SHOULDER + 0.5))
        self.assertIsNone(roads.tunnel_floor_at([part], 25.0, 0.0), "past its portal")


class SegmentalArch(unittest.TestCase):
    def test_low_vault_is_a_shallow_arc(self):
        sec = roadmesh._tunnel_section(6.0, 5.0, low=True)
        top = sec[:, 1].max()
        self.assertAlmostEqual(top, 5.0)
        vault = sec[2:-2]
        self.assertAlmostEqual(vault[0, 1], 5.0 * (1 - roadmesh.LOW_RISE))
        self.assertAlmostEqual(abs(vault[0, 0]), 6.0)
        # a circular arc: one radius from one centre on the axis
        r = (36 + (5.0 * roadmesh.LOW_RISE) ** 2) / (2 * 5.0 * roadmesh.LOW_RISE)
        d = np.hypot(vault[:, 0], vault[:, 1] - (5.0 - r))
        self.assertTrue(np.allclose(d, r))

class PortalClearTest(unittest.TestCase):
    """an underpass under the E6 in Norway mapped to end 0.7 m off the carriageway: its floor rose to the
    road's level at that end and its portal stood across the lanes."""

    def ends(self, lines, classes, flags):
        from test_roads import features, LAT, LON, M_LAT, M_LON
        f = features(lines, classes, flags=flags)
        out = []
        for ring in roads.tunnel_parts(f, 0):
            out.append([((p[0] - LON) * M_LON, (p[1] - LAT) * M_LAT) for p in (ring[0], ring[-1])])
        return out

    def test_end_under_a_road_carried_past_it(self):
        (a, b), = self.ends([[(0, -40), (0, 1)], [(-200, 0), (200, 0)]], ["service", "trunk"], [(0, "is_tunnel")])
        hw = roads.carriageway("trunk", "paved", False) / 2
        self.assertAlmostEqual(a[1], -40.0, delta=0.1, msg="the far end stays")
        self.assertGreaterEqual(b[1], hw + roads.levels.PORTAL_CLEAR_M - 0.1, "the portal clears the mapped carriageway")
        self.assertLessEqual(b[1], 1.0 + roads.PORTAL_EXTEND_MAX_M + 0.1)
        self.assertAlmostEqual(b[0], 0.0, delta=0.1, msg="straight on")

    def test_road_beside_it_not_over_it(self):
        (a, b), = self.ends([[(0, -60), (0, -10)], [(8, -100), (8, 100)]], ["service", "trunk"], [(0, "is_tunnel")])
        self.assertAlmostEqual(a[1], -60.0, delta=0.1)
        self.assertAlmostEqual(b[1], -10.0, delta=0.1)

    def test_extended_bore_and_split_approach_share_the_same_mapped_end(self):
        from test_roads import features
        # The next map feature is already inside the shifted mouth. The upper road crosses
        # in plan only. The surviving approach curves and is mapped toward the tunnel.
        f = features([[(0,-35),(0,0)], [(0,0),(0,1)], [(3,24),(0,1)],
                      [(-30,-1),(30,-1)]], ["secondary"]*4, flags=[(0,"is_tunnel")])
        floor, = roads.tunnel_parts(f, 0)
        approach, = roads.ground_parts(f, 2)
        self.assertEqual(len(roads.ground_parts(f, 1)), 0)
        np.testing.assert_array_equal(approach[-1], floor[-1])
        np.testing.assert_array_equal(roads.ground_parts(f, 3)[0], f.parts(3)[0][0])


class TwinFrontTest(unittest.TestCase):
    """Two carriageways in one bore whose mapped tunnels end apart (Grafenstein's A2 at 545 m: 4.4 m): the shorter
    one's tube is carried on along its approach to the other's end, so the shared vault starts with both floors and
    no floor of one is left in the open beside the other's approach."""

    def layout(self, stagger, gap=10.4):
        from test_roads import features, LAT, LON, M_LAT, M_LON
        # a northbound at x 0 and b southbound at x gap; b's tunnel mapped from y = stagger, its approach turning 6
        # degrees off at the mapped end (the map's vertices on a curve: 6 degrees at Grafenstein's 545 m)
        f = features([[(0, 0), (0, 200)], [(gap, 200), (gap, stagger)],
                      [(0, -60), (0, 0)], [(gap, stagger), (gap + 0.63, stagger - 6.0), (gap + 3.0, -60)]],
                     ["motorway"] * 4, flags=[(0, "is_tunnel"), (1, "is_tunnel")])
        return f, lambda p: ((p[0] - LON) * M_LON, (p[1] - LAT) * M_LAT)

    def test_the_shorter_tube_reaches_the_other_s_end(self):
        f, m = self.layout(4.4)
        b, = roads.tunnel_parts(f, 1)
        approach, = roads.ground_parts(f, 3)
        self.assertAlmostEqual(m(b[-1])[1], 0.0, delta=0.02)
        self.assertAlmostEqual(m(b[-1])[0], 10.4, delta=1e-6, msg="straight on along its tube: its end row as the other's")
        np.testing.assert_array_equal(approach[0], b[-1])
        a, = roads.tunnel_parts(f, 0)
        self.assertAlmostEqual(m(a[0])[1], 0.0, delta=1e-6, msg="the earlier one stays")
        self.assertAlmostEqual(m(b[0])[1], 200.0, delta=1e-6, msg="the far ends, side by side, stay")
        specs = roads.tunnel_specs(f)
        twin, = roads.twin_tunnels([(str(n), specs[n], np.array([m(p) for p in ring]), np.zeros(len(ring)), 0.0)
                                    for n, ring in ((0, a), (1, b))])
        self.assertLess(self.longest_tail(twin), 0.05, "the shared vault starts with both floors")

    def test_both_end_rows_on_one_line_however_the_map_s_last_points_turn(self):
        # Grafenstein's A2 at 900 m: a's mapped end a cluster of points 0.13 m apart turning 3 degrees, the floor's
        # end leg running to the first point 0.5 m on (BridgeProfiles: decks._dedupe); b's end leg 3 degrees off a's
        from test_roads import features, LAT, LON, M_LAT, M_LON
        gap, stagger = 10.4, 4.4
        f = features([[(0, 0), (0.007, 0.13), (0.01, 0.23), (0, 200)],
                      [(gap, 200), (gap + 0.32, stagger + 6.0), (gap, stagger)],
                      [(0, -60), (0, 0)], [(gap, stagger), (gap + 0.63, stagger - 6.0), (gap + 3.0, -60)]],
                     ["motorway"] * 4, flags=[(0, "is_tunnel"), (1, "is_tunnel")])
        m = lambda p: ((p[0] - LON) * M_LON, (p[1] - LAT) * M_LAT)     # noqa: E731
        specs = roads.tunnel_specs(f)
        parts = [(str(n), specs[n], roads.densify(roads.decks._dedupe(np.array([m(p) for p in ring])), 4.0),
                  None, 0.0) for n in (0, 1) for ring in roads.tunnel_parts(f, n)]
        parts = [(fid, sp, xy, np.zeros(len(xy)), lon) for fid, sp, xy, _, lon in parts]
        twin, = roads.twin_tunnels(parts)
        self.assertLess(self.longest_tail(twin), 0.05)

    @staticmethod
    def longest_tail(twin):
        """The longest open floor before the shared vault, along the road, of any lane, end and column (m). Pure."""
        along = twin.rows[1, :, 1, :2] - twin.rows[0, :, 1, :2]
        along /= np.linalg.norm(along, axis=1)[:, None]
        return max([0.0] + [float(np.abs((tail[-1, :, :2] - tail[0, :, :2]) @ along[lane]).max())
                            for lane, tails in enumerate(twin.tails) for tail in tails if tail is not None])

    def test_apart_or_too_far_short_they_stay(self):
        for stagger, gap in ((4.4, 40.0), (roads.PORTAL_EXTEND_MAX_M + 5.0, 10.4)):
            f, m = self.layout(stagger, gap)
            b, = roads.tunnel_parts(f, 1)
            self.assertAlmostEqual(m(b[-1])[1], stagger, delta=1e-6, msg=(stagger, gap))


class ShallowFullTest(unittest.TestCase):
    def kinds(self, length, cover):
        s = np.arange(0.0, length + 40.0 + 1e-9, 2.0)
        g = np.full(len(s), 10.0)
        g[(s > 20) & (s < 20 + length)] = 10.0 + cover
        return roads.tunnel_sections(s, g)[1][(s > 24) & (s < 16 + length)]

    def test_short_embankment_low_arch(self):
        self.assertTrue((self.kinds(30.0, 9.0) == 1).all(), "under an embankment: a low arch")
        self.assertTrue((self.kinds(80.0, 9.0) == 2).all(), "long: a full tunnel")
        self.assertTrue((self.kinds(30.0, 20.0) == 2).all(), "deep: a full tunnel")


class Underwater(unittest.TestCase):
    """(the Burnley Tunnel, Melbourne): an underwater tunnel split into a dry piece and a wet one is
    left out whole; the dry piece alone was built as a trench ending at the river."""

    def setup(self, wet_from_m):
        from test_roads import features, FRAME, LON, M_LON
        f = features([[(-200, 0), (0, 0)], [(0, 0), (200, 0)]], ["primary", "primary"],
                     flags=[(0, "is_tunnel"), (1, "is_tunnel")])
        tp = roads.TunnelProfiles(FRAME, lambda key: f, lambda la, lo: np.full(np.shape(la), 30.0))
        tp.wet = lambda la, lo: np.where((np.asarray(lo) - LON) * M_LON > wet_from_m, 8.0, 0.0)
        return tp, f

    def fresh(self, tp, f):
        t = roads.TunnelProfiles(tp.frame, lambda key: f, tp.elev)
        t.wet = tp.wet
        return t

    def test_the_dry_piece_of_an_underwater_tunnel_goes_too(self):
        tp, f = self.setup(20.0)                # the second piece is under water from 20 m on
        box = (-256.0, -64.0, 0.0, 64.0)
        self.assertEqual(tp.parts([f], box), [], "no piece of it on land")
        self.assertEqual(tp.open_parts([f], box), [], "no open trench either")
        self.assertTrue(self.fresh(tp, f).drowned((str(f.ids[0]), 0), roads.tunnel_parts(f, 0)[0]),
                        "the grader's question gets the same answer")

    def test_a_dry_tunnel_stays(self):
        tp, f = self.setup(1000.0)              # no water near it
        box = (-256.0, -64.0, 256.0, 64.0)
        self.assertTrue(tp.parts([f], box) or tp.open_parts([f], box))
        self.assertFalse(self.fresh(tp, f).drowned((str(f.ids[0]), 0), roads.tunnel_parts(f, 0)[0]))

    def one_piece(self, wet_fn):
        from test_roads import features, FRAME
        f = features([[(-300, 0), (300, 0)]], ["motorway"], flags=[(0, "is_tunnel")])
        tp = roads.TunnelProfiles(FRAME, lambda key: f, lambda la, lo: np.full(np.shape(la), 30.0))
        tp.wet = wet_fn
        return tp, f

    def test_a_long_tunnel_under_a_river_goes(self):
        # the Burnley Tunnel: 70 m under the Yarra in 3.2 km (2 %): under the share, but under water in its middle
        from test_roads import LON, M_LON
        tp, f = self.one_piece(lambda la, lo: np.where(np.abs((np.asarray(lo) - LON) * M_LON) < 20, 6.0, 0.0))
        box = (-256.0, -64.0, 256.0, 64.0)
        self.assertEqual(tp.parts([f], box) + tp.open_parts([f], box), [])

    def test_a_mountain_lake_far_over_a_deep_tunnel_is_no_river(self):
        # the Gotthard road tunnel: one pond ~900 m over it left all 17 km out
        from test_roads import features, FRAME, LON, M_LON
        f = features([[(-300, 0), (300, 0)]], ["motorway"], flags=[(0, "is_tunnel")])
        mountain = lambda la, lo: 30.0 + np.maximum(0.0, 600.0 - 2.0 * np.abs((np.asarray(lo) - LON) * M_LON))
        tp = roads.TunnelProfiles(FRAME, lambda key: f, mountain)
        tp.wet = lambda la, lo: np.where(np.abs((np.asarray(lo) - LON) * M_LON) < 20, 3.0, 0.0)
        box = (-256.0, -64.0, 256.0, 64.0)
        self.assertTrue(tp.parts([f], box) + tp.open_parts([f], box))

    def test_a_portal_on_a_bank_stays(self):
        # Fort Pitt: one end a little "in" the river, the tunnel itself under the hill
        from test_roads import LON, M_LON
        tp, f = self.one_piece(lambda la, lo: np.where((np.asarray(lo) - LON) * M_LON > 290, 6.0, 0.0))
        box = (-256.0, -64.0, 256.0, 64.0)
        self.assertTrue(tp.parts([f], box) + tp.open_parts([f], box))

    def test_wet_run_inside(self):
        xy = np.c_[np.arange(0, 100, 2.0), np.zeros(50)]
        w = np.zeros(50, bool)
        w[20:30] = True
        self.assertAlmostEqual(roads.wet_run_inside(xy, w), 22.0)       # between the dry points either side
        w = np.zeros(50, bool)
        w[40:] = True
        self.assertEqual(roads.wet_run_inside(xy, w), 0.0)              # at an end: a portal on a bank


class DeckOverOpenTunnel(unittest.TestCase):
    """An open tunnel section under a road's bridge deck plans no ground there (its open plan would cut a cliff
    where the bridge begins)."""

    def setUp(self):
        self.xy = np.stack([np.arange(0.0, 101.0, 2.0), np.zeros(51)], axis=1)
        self.s = self.xy[:, 0].copy()

    def test_under_the_deck(self):
        kinds = roads.cover_decks(self.xy, self.s, np.zeros(51, np.int64), [np.array([[50.0, -30], [50, 30]])], [5.0])
        under = np.flatnonzero(kinds == roads.UNDER_DECK)
        self.assertEqual((self.s[under].min(), self.s[under].max()), (44.0, 56.0))     # 5 m and 2 m clear each side
        self.assertTrue((kinds[(self.s < 43) | (self.s > 57)] == 0).all())

    def test_covered_sections_and_parallel_decks_stay(self):
        kinds = np.zeros(51, np.int64)
        kinds[20:30] = 2
        got = roads.cover_decks(self.xy, self.s, kinds, [np.array([[50.0, -30], [50, 30]])], [5.0])
        self.assertTrue((got[20:30] == 2).all())        # (a full tunnel there already)
        along = [np.array([[0.0, -1], [100, 3]])]       # (a deck beside it, not across)
        self.assertTrue((roads.cover_decks(self.xy, self.s, np.zeros(51, np.int64), along, [5.0]) == 0).all())


class OneSolution(unittest.TestCase):
    """A tunnel's floor is solved once (roads.TunnelProfiles, on the ungraded ground): the planner's sections and the
    approach roads' plans read that solution. Three solutions from three grounds met only as far as the elevation did
    (guillaumes_daluis: the ground 3.8 cm over the floor's road in the tube)."""

    def setup(self, west=((-300, 0), (-100, 0))):
        from test_roads import features, FRAME
        from test_grading import FakeMD
        f = features([list(west), [(-100, 0), (100, 0)], [(100, 0), (300, 0)]],
                     ["primary", "primary", "primary"], flags=[(1, "is_tunnel")])

        def hill(la, lo):           # a ridge over the tunnel, the valley roads rising to its portals
            e, _n, _ = FRAME.geodetic_to_enu(la, lo, 0.0)
            e = np.asarray(e, np.float64)
            return 100.0 + 0.02 * e + np.clip(60.0 - np.abs(e) * 0.5, 0.0, None)
        return f, FRAME, FakeMD(f), hill

    def planner(self, **kw):
        import mapcells
        from test_roads import LAT, LON
        f, frame, md, hill = self.setup(**kw)
        key = mapcells.cell_of(LAT, LON)
        pl = grading.Grader(frame, md, hill).store.planner_of_cell(key)
        return f, pl, key, hill

    def test_the_planner_reads_the_profiles_floor(self):
        f, pl, _key, hill = self.planner()
        secs = [s_ for s_ in pl._tunnel_sections(f) if s_[4]]
        tp = roads.TunnelProfiles(pl.frame, lambda k: f, hill)
        parts = tp.parts([f], (-1e9, -1e9, 1e9, 1e9))
        self.assertTrue(parts)
        self.assertEqual(len(secs), len(parts))
        for (_sub, _spec, xy, z, _lon), sec in zip(parts, secs):
            h = pl.frame.enu_to_geodetic(xy[:, 0], xy[:, 1], z)[2]
            np.testing.assert_allclose(sec[3], h, atol=1e-6)

    def test_the_approach_ends_on_the_floor(self):
        f, pl, key, _hill = self.planner()
        (_fid, _spec, _xy, z, _kind), = [s_ for s_ in pl._tunnel_sections(f) if s_[4]]
        plans = dict(pl._cell_plans(key))
        west, east = plans[str(f.ids[0])], plans[str(f.ids[2])]
        self.assertAlmostEqual(float(west.z[-1]), float(z[0]), places=6, msg="the road's last row is the floor's first")
        self.assertAlmostEqual(float(east.z[0]), float(z[-1]), places=6)

    def test_a_fork_at_the_portal_ends_on_the_floor_too(self):
        # Daluis: two one-way carriageways meet at the portal, one through the tunnel, one round the cliff. The approach
        # goes on in the cliff road's smoothing there (its extension), and was not held: 3.4 cm under the floor's row.
        from test_roads import features, FRAME
        from test_grading import FakeMD
        import mapcells
        from test_roads import LAT, LON
        f = features([[(-300, 0), (-100, 0)], [(-100, 0), (100, 0)], [(100, 0), (300, 0)],
                      [(-100, 0), (0, 25), (100, 0)]],
                     ["primary", "primary", "primary", "primary"], flags=[(1, "is_tunnel")])
        _f, _frame, _md, hill = self.setup()
        key = mapcells.cell_of(LAT, LON)
        pl = grading.Grader(FRAME, FakeMD(f), hill).store.planner_of_cell(key)
        (_fid, _spec, _xy, z, _kind), = [s_ for s_ in pl._tunnel_sections(f) if s_[4]]
        plans = dict(pl._cell_plans(key))
        self.assertAlmostEqual(float(plans[str(f.ids[0])].z[-1]), float(z[0]), places=6)
        self.assertAlmostEqual(float(plans[str(f.ids[2])].z[0]), float(z[-1]), places=6)

    def test_a_road_meeting_the_portal_at_an_angle_ends_on_the_floor_too(self):
        # 60 degrees off the tube: the approach's line does not hold it (roads.APPROACH_ALONG_COS); the map's shared
        # node does (_portal_pins), so the ground's cut at the portal's row meets it.
        f, pl, key, _hill = self.planner(west=((-125.0, -43.3), (-100.0, 0.0)))
        (_fid, _spec, _xy, z, _kind), = [s_ for s_ in pl._tunnel_sections(f) if s_[4]]
        west = dict(pl._cell_plans(key))[str(f.ids[0])]
        self.assertAlmostEqual(float(west.z[-1]), float(z[0]), places=6)
