"""Road surfaces and markings as a mesh (roadmesh.py): ribbons laid on the ground, facing up, lifted by
layer, one material per chunk material, written as a cdae."""
import os
import sys
import tempfile
import unittest
import unittest.mock

import numpy as np

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", "src"))
import cdae  # noqa: E402
import roadmesh  # noqa: E402
import math  # noqa: E402
from test_roads import FRAME, LAT, LON, M_LAT, M_LON  # noqa: E402


def chunk(m, w, pts, tl=10.0):
    return {"m": m, "w": w, "tl": tl, "p": 20, "n": [list(p) for p in pts]}


def slope(la, lo):
    """A 5 % slope east (via the frame): heights from the points' ENU x."""
    e, _, _ = FRAME.geodetic_to_enu(np.asarray(la), np.asarray(lo), 0.0)
    return 10.0 + 0.05 * e


class RoadMeshTest(unittest.TestCase):
    def test_ground_markings_keep_their_mapped_road_ids(self):
        first = chunk("line_white", 0.15, [(0, 0, 0), (20, 0, 0)])
        second = chunk("line_white", 0.15, [(0, 8, 0), (20, 8, 0)])
        first["surface_id"], second["surface_id"] = "road-a", "road-b"
        owners = []
        mesh = roadmesh.build(FRAME, [first, second], slope, (0., 0., 0.), face_owners=owners)
        self.assertEqual(len(mesh[1]), len(owners))
        self.assertEqual({"road-a", "road-b"}, set(owners))
        self.assertEqual("road-a", owners[0])
        self.assertEqual("road-b", owners[-1])

    def test_ribbons_drape_face_up_and_lift(self):
        chunks = [chunk("road_asphalt_2lane", 6.0, [(0, 0, 0), (40, 0, 0), (80, 20, 0)]),
                  chunk("line_yellow", 0.12, [(0, 0.12, 0), (40, 0.12, 0)])]
        P, T, UV, mats, M = roadmesh.build(FRAME, chunks, slope, (0.0, 0.0, 0.0))
        self.assertEqual(mats, ["road_asphalt_2lane", "line_yellow"])
        n = np.cross(P[T[:, 1]] - P[T[:, 0]], P[T[:, 2]] - P[T[:, 0]])
        self.assertTrue((n[:, 2] > 0).all(), "counter-clockwise seen from above")
        base = P[np.unique(T[M == 0])]
        want = 10.0 + 0.05 * base[:, 0] + roadmesh.LIFT["base"]
        self.assertLess(np.abs(base[:, 2] - want).max(), 0.01, "on the ground, lifted (frame curvature ~mm)")
        mark = P[np.unique(T[M == 1])]
        self.assertGreater((mark[:, 2] - (10.0 + 0.05 * mark[:, 0])).min(), roadmesh.LIFT["base"] + 0.005,
                           "markings above the asphalt")
        self.assertLessEqual(np.diff(np.unique(np.round(base[:, 0], 3))).max(), roadmesh.DRAPE_STEP + 1e-6)
        self.assertTrue(set(np.unique(UV[:, 0])) <= {0.0, 1.0}, "u across the width")

    def test_writes_one_primitive_per_material(self):
        chunks = [chunk("road_asphalt_2lane", 6.0, [(0, 0, 0), (30, 0, 0)]),
                  chunk("gutter1", 0.5, [(0, 3, 0), (30, 3, 0)]),
                  chunk("road_asphalt_2lane", 6.0, [(10, -20, 0), (10, 20, 0)])]
        mesh = roadmesh.build(FRAME, chunks, lambda la, lo: np.zeros(np.shape(la)), (0.0, 0.0, 0.0))
        with tempfile.TemporaryDirectory() as d:
            roadmesh.write(os.path.join(d, "r.cdae"), mesh)
            shape = cdae.read(os.path.join(d, "r.cdae"))
        self.assertEqual([m["name"] for m in shape["materials"]], ["road_asphalt_2lane", "gutter1"])
        self.assertEqual(roadmesh.layer_of({"m": "line_white"}), "mark")
        self.assertIsNone(roadmesh.build(FRAME, [], lambda la, lo: la, (0, 0, 0)))


    def test_an_approach_s_marks_end_on_the_portal_row(self):
        # Gorges de Daluis (2778 m): the approach meets the tube at 19.5 degrees. Its edge lines and gravel edges end
        # square to it and ran up to 1.6 m past the tube's square end row into the bore, draped on the hill over it:
        # 15 m over the road. An approach's marks end on the row; a road's marks over the bore stay.
        def hill(la, lo):
            e, _, _ = FRAME.geodetic_to_enu(np.asarray(la), np.asarray(lo), 0.0)
            return 5.0 + 10.0 * np.maximum(e, 0.0)
        tube = chunk("road_asphalt_2lane", 8.0, [(0, 0, 5), (30, 0, 5)])
        tube.update(tunnel=True, deck=True, fixed=True, tunnel_h=6.8, portal=[True, False], ground_ends=[True, False],
                    end_rows=[[[0.0, 4.0, 5.0], [0.0, -4.0, 5.0]], None])
        a = np.radians(20.0)
        d, n = np.array([np.cos(a), np.sin(a)]), np.array([-np.sin(a), np.cos(a)])
        marks = [chunk(m, w, [(*(-30.0 * d + off * n), 5.0), (*(off * n), 5.0)])
                 for m, w, off in (("line_white", 0.15, 3.85), ("line_white", 0.15, -3.85),
                                   ("ECA_road_edge_dirt", 1.6, 4.4), ("ECA_road_edge_dirt", 1.6, -4.4))]
        # (2500 m: a line whose last 0.3 m come back out of the bore onto the row, a hook at its end)
        marks.append(chunk("line_white", 0.15, [(-30.0, 2.0, 5.0), (0.3, 2.0, 5.0), (0.0, 2.05, 5.0)]))
        over = chunk("line_white", 0.15, [(5.0, -20.0, 55.0), (5.0, 20.0, 55.0)])      # a road over the bore
        P, T, UV, mats, M = roadmesh.build(FRAME, [tube] + marks + [over], hill, (0., 0., 0.), follow=True,
                                           q=1 / 32, drawn=hill)
        used = P[np.unique(T)]
        past = used[(used[:, 0] > 1e-6) & (np.abs(used[:, 0] - 5.0) > 0.1)]
        self.assertEqual(len(past), 0, past[:5])
        self.assertTrue((np.abs(used[:, 0] - 5.0) <= 0.1).any(), "the road's marks over the bore stay")
        self.assertLess(used[used[:, 0] < 1e-6, 2].max(), 5.0 + 0.1)

    def test_clipped_to_the_tile(self):
        """Two tiles' ribbons each reach roads.OVERLAP past their edge; overlapping at one height they flickered along
        every seam: each is cut exactly at its tile's edge, the two together cover the road
        once."""
        flat = lambda la, lo: np.zeros(np.shape(la))     # noqa: E731
        area = 0.0
        for box in ((0.0, 0.0, 256.0, 256.0), (256.0, 0.0, 512.0, 256.0)):
            chunks = [chunk("road_asphalt_2lane", 6.0, [(box[0] - 2, 98, 0), (box[2] + 2, 130, 0)])]  # oblique
            P, T, UV, mats, M = roadmesh.build(FRAME, chunks, flat, (box[0], box[1], 0.0), clip=box)
            xy = P[:, :2] + box[:2]
            used = xy[np.unique(T)]
            self.assertTrue((used[:, 0] >= box[0] - 1e-6).all() and (used[:, 0] <= box[2] + 1e-6).all())
            self.assertTrue(np.isfinite(UV).all())
            a = xy[T]
            e1, e2 = a[:, 1] - a[:, 0], a[:, 2] - a[:, 0]
            area += float(np.abs(e1[:, 0] * e2[:, 1] - e1[:, 1] * e2[:, 0]).sum() / 2)
        L = np.hypot(512.0 - 0.0 + 4.0, 32.0) * 512.0 / 516.0       # the road's length over both tiles
        self.assertAlmostEqual(area, 6.0 * L, delta=6.0 * L * 0.01)

    def test_slanted_road_covered_at_the_seam(self):
        """A road crossing the seam at 50 degrees (the E6 in Norway): no triangle of it left uncovered between the
        two tiles' square ribbon ends."""
        flat = lambda la, lo: np.zeros(np.shape(la))     # noqa: E731
        k = 1.2                                          # y = k x
        area = 0.0
        for box in ((0.0, -1000.0, 256.0, 1000.0), (256.0, -1000.0, 512.0, 1000.0)):
            a, b = box[0] - 2.0, box[2] + 2.0           # cut roads.OVERLAP past the tile, as roads.build_tile does
            chunks = [chunk("road_asphalt_2lane", 11.0, [(a, k * a, 0), (b, k * b, 0)])]
            P, T, UV, mats, M = roadmesh.build(FRAME, chunks, flat, (box[0], 0.0, 0.0), clip=box)
            xy = P[:, :2] + [box[0], 0.0]
            t = xy[T]
            e1, e2 = t[:, 1] - t[:, 0], t[:, 2] - t[:, 0]
            area += float(np.abs(e1[:, 0] * e2[:, 1] - e1[:, 1] * e2[:, 0]).sum() / 2)
        L = 512.0 * np.hypot(1.0, k)
        self.assertAlmostEqual(area, 11.0 * L, delta=1.0)


class FollowTest(unittest.TestCase):
    def test_an_upper_road_s_marks_keep_its_level_over_a_lowered_tunnel_mouth(self):
        # The Weblinger Gürtel's underpass (Graz): the road over it, 6 m over the floor, crosses its last metres,
        # where the ground is laid at the floor (roads.arch_raise's mouth). Its graded ground there is a mix of both
        # plans (2.7 m here); draped, its line and gravel edge lay on the lower road's floor.
        tube = chunk("road_asphalt_2lane", 8.6, [(0, 0, 0), (10, 0, 0)])
        tube.update(tunnel=True, deck=True, fixed=True, tunnel_h=5.0)
        line = chunk("line_white", 0.15, [(2, -1, 6), (8, 1, 6)])
        edge = chunk("ECA_road_edge_dirt", 1.6, [(2, 0, 6), (8, 2, 6)])
        mixed = lambda la, lo: np.full(np.shape(la), 2.7)
        for floor, want in ((0.0, 6.0), (5.5, 5.5)):    # (a ground 0.5 m under it still carries it)
            drawn = lambda la, lo, f=floor: np.full(np.shape(la), f)
            p, t, _, mats, mt = roadmesh.build(FRAME, [tube, line, edge], mixed, (0., 0., 0.), follow=True, drawn=drawn)
            for material in ("line_white", "ECA_road_edge_dirt"):
                with self.subTest(floor=floor, material=material):
                    z = p[t[mt == mats.index(material)], 2]
                    self.assertGreater(z.min(), want - 0.01)
                    self.assertLess(z.max(), want + 0.1)

    def test_the_same_steep_cutting_is_capped_on_one_and_two_metre_grids(self):
        for cell in (1., 2.):
            with self.subTest(cell=cell):
                # A 60 % cutting, steeper than a real road: its white line stays near the lower ground.
                grid = np.tile(np.arange(5) * cell * .6, (5, 1))
                points = np.array([[.7, .1], [.9, .1], [.7, .3]])
                p, _, faces, _ = roadmesh.follow_ground(points, np.zeros_like(points), np.array([[0, 1, 2]]), grid, 0, 0, cell=cell)
                self.assertLessEqual(p[np.unique(faces), 2].max(), roadmesh.FOLLOW_MAX_UP + 1e-9)

    """The road surface on the terrain block's own triangles (the tyres sank into a road
    drawn 5 cm over the ground)."""

    def bumpy(self):
        def elev(la, lo):
            e = (np.asarray(lo) - LON) * M_LON
            n = (np.asarray(la) - LAT) * M_LAT
            return 10.0 + 0.8 * np.sin(e / 3.1) * np.cos(n / 2.3) + 0.05 * e
        return elev

    def test_drawn_ground_is_the_road_surfaces_ground(self):
        # the sidewalks' curbs on the ground the road surfaces lie on: drawn_ground at every
        # point follow_ground (the kernel the road mesh uses) cuts the triangles into is the height it gives them,
        # on the cells' edges, diagonals and corners too
        rng = np.random.default_rng(7)
        P = np.r_[rng.uniform(-30, 30, (80, 2)), rng.integers(-15, 16, (20, 2)) * 2.0]
        T = np.array([rng.choice(len(P), 3, replace=False) for _ in range(60)], np.int64)
        grid, i0, j0 = roadmesh._height_grid(FRAME, self.bumpy(), P, 1 / 32)
        fP, _, fT, _ = roadmesh.follow_ground(P, np.zeros((len(P), 2)), T, grid, i0, j0)
        self.assertGreater(len(fP), len(P), "cut along the ground's triangles")
        z = roadmesh.drawn_ground(FRAME, self.bumpy(), fP[:, :2], 1 / 32)
        self.assertTrue(np.isfinite(z).all())
        np.testing.assert_allclose(z, fP[:, 2], rtol=0, atol=1e-6)

    def test_with_filled_polygons(self):
        """A tile with corner asphalt (a filled polygon) follows the ground too: the polygon's points once took the
        name of the height quantum and every such road tile failed (a Steam Deck in Baltimore)."""
        chunks = [chunk("road_asphalt_2lane", 9.0, [(3.3, 1.7, 0), (61.9, 40.2, 0)]),
                  {"m": "road_asphalt_2lane", "tl": 10.0, "poly": [(0.0, 0.0, 0), (8.0, 0.0, 0), (8.0, 6.0, 0)], "n": []}]
        P, T, UV, mats, M = roadmesh.build(FRAME, chunks, self.bumpy(), (0.0, 0.0, 0.0), 0.015, follow=True,
                                           q=1 / 32)
        self.assertGreater(len(T), 0)

    def test_on_the_ground_everywhere(self):
        elev = self.bumpy()
        chunks = [chunk("road_asphalt_2lane", 9.0, [(3.3, 1.7, 0), (61.9, 40.2, 0), (90.0, 20.0, 0)])]
        P, T, UV, mats, M = roadmesh.build(FRAME, chunks, elev, (0.0, 0.0, 0.0), 0.015, follow=True, q=1 / 32)
        # Independent sampler of the chosen terrain lattice, rounded to 1/32 m, cut south-west to north-east.
        cell = roadmesh.GRID_M
        def ground(x, y):
            i, j = math.floor(x / cell), math.floor(y / cell)
            def s(a, b):
                la_, lo_, _ = FRAME.enu_to_geodetic(np.array([cell * a]), np.array([cell * b]), 0.0)
                return round(float(FRAME.geodetic_to_enu(la_, lo_, elev(la_, lo_))[2][0]) * 32) / 32
            u, v = x / cell - i, y / cell - j
            if v > u:
                return s(i, j) + v * (s(i, j + 1) - s(i, j)) + u * (s(i + 1, j + 1) - s(i, j + 1))
            return s(i, j) + u * (s(i + 1, j) - s(i, j)) + v * (s(i + 1, j + 1) - s(i + 1, j))
        rng = np.random.default_rng(2)
        worst = 0.0
        for t in T[rng.choice(len(T), 300)]:
            w = rng.dirichlet((1, 1, 1))
            p = (P[t] * w[:, None]).sum(0)
            worst = max(worst, abs(p[2] - 0.015 - ground(p[0], p[1])))
        self.assertLess(worst, roadmesh.FOLLOW_TOL + 1e-6, "the surface is the drawn ground + the lift")
        a = P[T][:, :, :2]
        e1, e2 = a[:, 1] - a[:, 0], a[:, 2] - a[:, 0]
        self.assertTrue((e1[:, 0] * e2[:, 1] - e1[:, 1] * e2[:, 0] > 0).all(), "facing up")

    def test_driveway_clears_visible_ground_between_mapped_roads(self):
        """A generated house access crosses grass without a road plan's ground lift."""
        drive = chunk("road_asphalt_2lane", 3.2, [(4, 5, 0), (4, 19, 0)])
        drive["layer"] = "driveway"
        P, T, *_ = roadmesh.build(FRAME, [drive], slope, (0., 0., 0.), follow=True, q=1 / 32,
                                  drawn=slope)
        centres = P[T].mean(axis=1)
        ground = roadmesh.drawn_ground(FRAME, slope, centres[:, :2], 1 / 32)
        self.assertGreater((centres[:, 2] - ground).min(), 0.02,
                           "leave room for the drape tolerance and terrain quantization")


    def test_no_climbing_a_step(self):
        """A strip beside a cutting's wall: in the lattice cells holding the step it stays at the road's level instead
        of climbing the lattice's teeth (FOLLOW_STEP_M / FOLLOW_MAX_UP), elsewhere it follows the ground."""
        grid = np.zeros((10, 10))
        grid[:, 5:] = 4.0                                   # a 4 m step after the fifth column
        grid[:, :5] += np.arange(5) * 0.1                   # a gentle slope before it (followed)
        T = np.array([[0, 1, 2], [0, 2, 3]])
        UV = np.zeros((4, 2))
        for cell in (1.0, 2.0):
            with self.subTest(cell=cell):
                P = np.array([[.5, .5], [4.75, .5], [4.75, 7.5], [.5, 7.5]]) * cell
                Q, _, U, _ = roadmesh.follow_ground(P, UV, T, grid, 0, 0, cell=cell)
                step = Q[:, 0] > 4.0 * cell
                self.assertTrue(step.any())
                self.assertLessEqual(Q[step, 2].max(), 0.4 + roadmesh.FOLLOW_MAX_UP + 1e-9, "held down at the step")
                flat = Q[:, 0] < 3.95 * cell
                self.assertGreater(Q[flat, 2].max(), 0.25, "the slope before it followed")

    def test_a_point_on_a_cell_line_is_held_by_both_cells(self):
        # Gorges de Daluis (2501 m): an edge line ending at a portal, its last points on the lattice line 5 cm past the
        # portal row. The cell past that line, all on the hill over the bore, holds no step: those points took its
        # height, 3.4 m over the road, a white tent at the portal. Held by its own piece's cell alone, the piece on the
        # bank beside it rose onto the bank instead (SH16, Auckland: a lower road's verge 7 m up). A point on a cell's
        # line is held by every cell it touches: one height in both pieces, at the road's level.
        T, UV = np.array([[0, 1, 2], [3, 4, 5]]), np.zeros((6, 2))
        for axis in (0, 1):
            for cell in (1.0, 2.0):
                with self.subTest(axis=axis, cell=cell):
                    grid = np.zeros((10, 10))
                    # a piece in the step's cell, its last point on the line y = 5, and one on the bank past it
                    pieces = np.array([[1.2, 4.5], [1.6, 4.5], [1.6, 5.0], [1.6, 5.0], [1.6, 5.5], [1.2, 5.5]])
                    if axis:
                        grid[5:, :] = 4.0                                        # the bank from the sixth row
                    else:
                        grid[:, 5:] = 4.0                                        # ... from the sixth column
                        pieces = pieces[:, ::-1]
                    Q, _, U, src = roadmesh.follow_ground(pieces * cell, UV, T, grid, 0, 0, cell=cell)
                    self.assertLessEqual(Q[np.unique(U[src == 0]), 2].max(), roadmesh.FOLLOW_MAX_UP + 1e-9)
                    on = np.abs(Q[:, axis] - 5.0 * cell) < 1e-9
                    self.assertTrue(on.any())
                    self.assertLessEqual(Q[on, 2].max(), roadmesh.FOLLOW_MAX_UP + 1e-9, "one height in both pieces")

    def test_the_strip_before_a_portal_row_lies_on_its_approach_faces(self):
        # Gorges de Daluis (2484 m): the ground before a portal row is the approach's faces (roads.approach_faces), from
        # the floor at the row back to the terrain; the lattice's corners in the bore stay on the hill over it. Draped
        # on the lattice, the edge line rose to 17 cm over the road at the row. Laid on the faces, cut along their edges.
        cell = 2.0
        grid = np.tile(np.r_[np.arange(5) * .1, np.full(5, .7)], (10, 1))     # (a slope, the hill from x = 10 m)
        back = .25                                                          # the terrain at x = 5 m
        row = [(9., 2., 0.), (9., 4., 0.), (9., 6., 0.)]                    # the floor's end row at x = 9 m, level
        rear = [(5., 2., back), (5., 4., back), (5., 6., back)]
        faces = []
        for k in (0, 1):
            faces.extend((row[k], row[k + 1], rear[k + 1], row[k], rear[k + 1], rear[k]))
        P = np.array([[3., 3.], [9., 3.], [9., 5.], [3., 5.]])
        T = np.array([[0, 1, 2], [0, 2, 3]])
        Q, _, U, _ = roadmesh.follow_ground(P, np.zeros((4, 2)), T, grid, 0, 0, cell=cell,
                                            patches=np.asarray(faces))

        def built(x):                                                       # the ground as structurecut builds it
            return np.where(x >= 5., back * (9. - x) / 4., np.interp(x, np.arange(10) * cell, grid[0]))
        w = np.random.default_rng(3).dirichlet((1, 1, 1), 400)
        tri = Q[U[np.arange(400) % len(U)]]
        p = (tri * w[:, :, None]).sum(axis=1)
        np.testing.assert_allclose(p[:, 2], built(p[:, 0]), rtol=0, atol=1e-6)


class TrimOverlapsTest(unittest.TestCase):
    """A ramp leaving its mainline lower, their decks overlapping in plan: each ends halfway between their centre
    lines (US-101's exit 1E over the Los Angeles River: the mainline's side stood in the ramp's lanes)."""

    def ribbon(self, y, half, z, fid):
        x = np.arange(0.0, 50.0, 5.0)
        mid = np.c_[x, np.full(len(x), y)]
        left, right = mid + [0, half], mid - [0, half]
        return ((left, right, x / 10, "m", "base", np.full(len(x), z)), {"fid": fid})

    def test_halfway_between_decks_at_another_height(self):
        main = self.ribbon(10.0, 9.4, 95.0, "main")
        ramp = self.ribbon(0.0, 5.8, 92.6, "ramp")
        (m, _), (r, _) = roadmesh.trim_overlaps([main, ramp])
        np.testing.assert_allclose(m[1][:, 1], 5.0 + roadmesh.TRIM_GAP_M)     # the mainline's right edge
        np.testing.assert_allclose(r[0][:, 1], 5.0 - roadmesh.TRIM_GAP_M)     # the ramp's left edge
        np.testing.assert_allclose(m[0][:, 1], 19.4)                            # the far edges as they were
        np.testing.assert_allclose(r[1][:, 1], -5.8)

    @unittest.mock.patch.object(roadmesh, "TRIM_DZ", (0.3, 4.5))   # (the 0.3 m threshold)
    def test_one_surface_or_stacked_kept(self):
        for dz in (0.1, 6.0):            # (one surface at a split; an upper roadway over a lower one)
            main = self.ribbon(10.0, 9.4, 95.0, "main")
            ramp = self.ribbon(0.0, 5.8, 95.0 - dz, "ramp")
            (m, _), (r, _) = roadmesh.trim_overlaps([main, ramp])
            np.testing.assert_allclose(m[1], main[0][1])
            np.testing.assert_allclose(r[0], ramp[0][0])


    def test_a_trimmed_tilted_deck_turns_about_its_line(self):
        """(Waterview, Auckland) twin decks 10.6 m apart, 15.2 m wide, so trimmed on one side, one 5 % across: on its line it
        keeps its height (about the trimmed middle it stood 5.5 cm over its road at both ends)."""
        def deck(y, z, bank, fid, x=(0.0, 25.0, 50.0, 75.0, 100.0)):
            return {"m": "m", "w": 15.2, "tl": 10.0, "p": 20, "n": [[a, y, z] for a in x], "fixed": True, "deck": True,
                    "fid": fid, "bank": bank}
        east = deck(0.0, 100.0, [-0.05] * 5, "east")
        west = deck(-10.6, 99.0, None, "west", (100.0, 75.0, 50.0, 25.0, 0.0))
        (trimmed, _c), _w = roadmesh.trim_overlaps(roadmesh.ribbon_pairs([east]) + roadmesh.ribbon_pairs([west]))
        off = roadmesh._row_off(east, trimmed[0], trimmed[1])
        self.assertGreater(float(off.min()), 0.5, "its middle moved to its left, away from the twin")
        P, T, _uv, mats, M = roadmesh.deck([east, west], (0.0, 0.0, 0.0))
        top = T[M == mats.index(roadmesh.DECK_TOP)]

        def height(x, y):
            for a, b, c in P[top]:
                d = (b[0] - a[0]) * (c[1] - a[1]) - (c[0] - a[0]) * (b[1] - a[1])
                if abs(d) < 1e-9:
                    continue
                u = ((x - a[0]) * (c[1] - a[1]) - (c[0] - a[0]) * (y - a[1])) / d
                v = ((b[0] - a[0]) * (y - a[1]) - (x - a[0]) * (b[1] - a[1])) / d
                z = a[2] + u * (b[2] - a[2]) + v * (c[2] - a[2])
                if u >= 0 and v >= 0 and u + v <= 1 and abs(z - 100.0) < 0.5:
                    return float(z)
            return None
        self.assertAlmostEqual(height(50.0, 0.0), 100.0, places=2)
        self.assertAlmostEqual(height(50.0, 4.0), 99.8, places=2, msg="its left, 5 % lower")

    def opposite(self, r):
        (left, right, v, m, layer, z), c = r
        return (right[::-1], left[::-1], v[::-1], m, layer, z[::-1]), c

    def test_carriageways_a_little_apart_are_trimmed(self):
        """Two carriageways' decks (opposite ways) overlapping 0.29 m apart: both
        end halfway; 2 cm apart they stay one surface."""
        main = self.ribbon(10.0, 9.4, 95.0, "main")
        other = self.opposite(self.ribbon(0.0, 5.8, 94.71, "other"))
        (m, _), (r, _) = roadmesh.trim_overlaps([main, other])
        np.testing.assert_allclose(m[1][:, 1], 5.0 + roadmesh.TRIM_GAP_M)
        np.testing.assert_allclose(r[1][:, 1], 5.0 - roadmesh.TRIM_GAP_M)     # (its right edge: it runs the other way)
        other = self.opposite(self.ribbon(0.0, 5.8, 94.98, "other"))
        (m, _), (r, _) = roadmesh.trim_overlaps([main, other])
        np.testing.assert_allclose(m[1], main[0][1])

    def test_a_ramp_a_little_apart_keeps_beamng_earths_threshold(self):
        """A ramp (the same way) 0.29 m under its mainline: one surface."""
        main = self.ribbon(10.0, 9.4, 95.0, "main")
        ramp = self.ribbon(0.0, 5.8, 94.71, "ramp")
        (m, _), (r, _) = roadmesh.trim_overlaps([main, ramp])
        np.testing.assert_allclose(m[1], main[0][1])
        np.testing.assert_allclose(r[0], ramp[0][0])

    def along(self, start, heading, length, half, z, fid):
        """A straight deck ribbon from start along heading (degrees from +x), a row every metre."""
        d = np.array([np.cos(np.radians(heading)), np.sin(np.radians(heading))])
        mid = np.asarray(start, np.float64) + np.arange(0.0, length + 1e-9, 1.0)[:, None] * d
        left = np.array([-d[1], d[0]])
        return ((mid + half * left, mid - half * left, np.arange(len(mid)) / 10, "m", "base", np.full(len(mid), z)),
                {"fid": fid})

    def test_a_side_road_forking_back_sharply_is_trimmed(self):
        """Guillaumes-Daluis: a side bridge leaves the main bridge's end back at 147 degrees, 0.2 m higher, the two 7 m decks
        overlapping by their sides alone. Neither ran the same way (no one surface) nor quite opposite: the side bridge's
        slab stood 1.8 m from the main road's line and the AI line found no room for a car."""
        main = self.along((-20.0, 0.0), 0.0, 20.0, 3.5, 800.0, "main")         # (ending at x 0, as Daluis' main bridge)
        side = self.along((3.0, 4.4), 147.0, 8.0, 3.5, 800.2, "side")          # (starting past that end, running back)
        (m, _), (s, _) = roadmesh.trim_overlaps([main, side])
        d = np.array([np.cos(np.radians(147.0)), np.sin(np.radians(147.0))])
        dc = abs(3.0 * d[1] - 4.4 * d[0])                           # the main road's last row to the side's line
        self.assertAlmostEqual(float(m[0][-1, 1]), dc / 2 - roadmesh.TRIM_GAP_M, places=6)
        self.assertLess(float(np.linalg.norm(s[0][4] - s[1][4])), 7.0 - 0.1)   # (its row 4 m along, beside the main deck's end)
        np.testing.assert_allclose(s[0][:4], side[0][0][:4])                   # (its first rows lie past that end: item 2)
        np.testing.assert_allclose(m[1], main[0][1])                # (its far side as it was)

    def test_a_row_between_trimmed_rows_is_trimmed_with_them(self):
        """(Daluis) one row of the side bridge 2-3 cm off the main one's height between rows 5-20 cm off: left whole, its
        slab side ran out between theirs, 1.9 m from the main road's line."""
        main = self.along((-20.0, 0.0), 0.0, 40.0, 3.5, 800.0, "main")
        (left, right, v, m, layer, z), c = self.along((0.0, 5.0), 147.0, 8.0, 3.5, 800.2, "side")
        z = z.copy()
        z[1] = 800.02
        (_m, _), (s, _) = roadmesh.trim_overlaps([main, ((left, right, v, m, layer, z), c)])
        width = np.linalg.norm(s[0] - s[1], axis=1)
        self.assertLess(float(width[1]), 7.0 - 0.5, msg=np.round(width, 2))
        self.assertLess(float(width[1]), float(width[0]) + 0.6, msg=np.round(width, 2))

    def test_a_ramp_bending_at_a_joint_keeps_its_width(self):
        """Two parts of one ramp climbing 6 %, meeting at a node with a 40 degree bend: rows 3.5-7 m before the joint are
        nearest to the other part's end, 0.21-0.42 m lower; they lie past it, not beside it, and stay whole (one side
        lost a metre there)."""
        a = self.along((-20.0, 0.0), 0.0, 20.0, 3.5, 800.0, "a")
        b = self.along((0.0, 0.0), 40.0, 20.0, 3.5, 801.2, "b")
        (left, right, v, m, layer, _z), c = a
        a = ((left, right, v, m, layer, 800.0 + 0.06 * (left[:, 0] + 20.0)), c)
        (left, right, v, m, layer, _z), c = b
        b = ((left, right, v, m, layer, 801.2 + 0.06 * np.arange(len(left))), c)
        for (new, _), (old, _) in zip(roadmesh.trim_overlaps([a, b]), (a, b)):
            np.testing.assert_allclose(new[0], old[0])
            np.testing.assert_allclose(new[1], old[1])

    def test_a_deck_starting_beside_a_foreign_ground_road_is_trimmed(self):
        """Guillaumes-Daluis: past the main bridge's end the main road runs on the ground; the side bridge starts in the
        junction beside it, 4 cm above it, its slab corner 0.7 m from the main road's line, where the AI line found no
        room. Only the deck is trimmed, to halfway between the lines; the road's pieces count as one road."""
        side = self.along((3.0, 4.4), 147.0, 8.0, 3.5, 800.04, "side")
        whole = [self.on_ground(self.along((-20.0, 0.0), 0.0, 40.0, 3.5, 800.0, "main"))]
        pieces = [self.on_ground(self.along((-20.0, 0.0), 0.0, 23.0, 3.5, 800.0, "main")),
                  self.on_ground(self.along((3.0, 0.0), 0.0, 17.0, 3.5, 800.0, "main"))]
        for name, ground in (("one piece", whole), ("two pieces", pieces)):
            with self.subTest(name):
                (s, _), = roadmesh.trim_overlaps([side], ground=ground)
                width = np.linalg.norm(s[0] - s[1], axis=1)
                self.assertAlmostEqual(float(width[0]), 3.5 + 4.4 / 2 - roadmesh.TRIM_GAP_M, places=6)
                np.testing.assert_allclose(s[1], side[0][1])            # (its far side as it was)

    def on_ground(self, r):
        """A ribbon as a ground carriageway: build_tile's cover chunk carries its road's id as "fid"."""
        ribbon, c = r
        return ribbon, {"fid": c["fid"]}

    def test_a_deck_by_a_ground_road_it_does_not_stand_in_is_kept(self):
        """Not trimmed against its own road beside it, a road it crosses at grade, a road beside it 0.2 m over it (the
        deck lies under the road's surface) or 5 m under it (it passes over)."""
        deck = self.along((0.0, 0.0), 0.0, 20.0, 3.5, 800.0, "deck")
        cases = {"its own road": self.along((-20.0, 5.0), 0.0, 60.0, 3.5, 800.0, "deck"),
                 "crossed at grade": self.along((10.0, -20.0), 90.0, 40.0, 3.5, 800.0, "cross"),
                 "0.2 m over it": self.along((-20.0, 5.0), 0.0, 60.0, 3.5, 800.2, "beside"),
                 "5 m under it": self.along((-20.0, 5.0), 0.0, 60.0, 3.5, 795.0, "beside")}
        for name, road in cases.items():
            with self.subTest(name):
                (d, _), = roadmesh.trim_overlaps([deck], ground=[self.on_ground(road)])
                np.testing.assert_allclose(d[0], deck[0][0])
                np.testing.assert_allclose(d[1], deck[0][1])

    def test_the_deck_mesh_is_trimmed_against_the_tiles_ground_roads(self):
        """roadmesh.deck takes the tile's ground carriageways (build_tile cover_out, with their road's id) into the trim."""
        side = {"m": "m", "w": 7.0, "tl": 10.0, "p": 20, "fixed": True, "deck": True, "fid": "side",
                "n": [[3.0 - 0.839 * s, 4.4 + 0.545 * s, 800.04] for s in range(0, 9, 2)]}
        main = {"m": "m", "w": 7.0, "tl": 10.0, "p": 20, "fid": "main", "n": [[x, 0.0, 800.0] for x in range(-20, 21, 4)]}

        def nearest(ground):
            P = roadmesh.deck([side], (0.0, 0.0, 0.0), ground=ground)[0]
            return float(np.min(np.abs(P[:, 1])))
        self.assertGreater(nearest([main]), nearest([]) + 1.0)

    def test_a_side_road_joining_square_keeps_its_width(self):
        """A T-junction on a bridge, the side road 0.1 m higher: its end on the main deck is the junction, not a side
        overlap; the rows near it keep both decks whole."""
        main = self.along((-20.0, 0.0), 0.0, 40.0, 3.5, 800.0, "main")
        side = self.along((0.0, 2.0), 90.0, 20.0, 3.5, 800.1, "side")
        (m, _), (s, _) = roadmesh.trim_overlaps([main, side])
        np.testing.assert_allclose(m[0], main[0][0])
        np.testing.assert_allclose(s[0], side[0][0])
        np.testing.assert_allclose(s[1], side[0][1])


class BridgeCurbSelectionTest(unittest.TestCase):
    def test_low_curb_is_limited_to_decks_with_mapped_support(self):
        chunks = [
            {"m": "road_asphalt_2lane", "w": 8.0, "tl": 11.0, "p": 20,
             "deck": True, "fixed": True, "fid": "supported",
             "n": [[0.0, 0.0, 20.0], [50.0, 0.0, 20.0]]},
            {"m": "road_asphalt_2lane", "w": 8.0, "tl": 11.0, "p": 30,
             "deck": True, "fixed": True, "fid": "unsupported",
             "n": [[100.0, 0.0, 30.0], [150.0, 0.0, 30.0]]},
        ]
        P, T, UV, mats, M = roadmesh.deck(chunks, (0.0, 0.0, 0.0), low_parapet_decks={0})
        low = P[(P[:, 0] >= 0.0) & (P[:, 0] <= 50.0)]
        high = P[(P[:, 0] >= 100.0) & (P[:, 0] <= 150.0)]
        self.assertAlmostEqual(float(low[:, 2].max() - 20.0), roadmesh.BRIDGE_CURB_H, places=6)
        self.assertAlmostEqual(float(high[:, 2].max() - 30.0), roadmesh.PARAPET_H, places=6)

if __name__ == "__main__":
    unittest.main()


class BridgeTest(unittest.TestCase):
    def test_deck_heights_straight_between_abutments(self):
        import roads
        parts = [np.array([[0.0, 0], [60, 0], [100, 0]]), np.array([[100.0, 0], [200, 0]])]
        z = roads.deck_heights(parts, lambda xy: 10.0 + 0.1 * xy[:, 0])     # abutments at x 0 and 200
        self.assertTrue(np.allclose(z[0], [10.0, 16.0, 20.0]), z[0])
        self.assertTrue(np.allclose(z[1], [20.0, 30.0]), z[1])
        loop = [np.array([[0.0, 0], [10, 0]]), np.array([[10.0, 0], [0, 0]])]
        self.assertTrue(np.isnan(roads.deck_heights(loop, lambda xy: xy[:, 0])[0]).all(), "no abutment known")

    def test_deck_slab_collides_and_closes(self):
        deck = {"m": "road_asphalt_2lane", "w": 8.0, "tl": 11.0, "p": 20, "deck": True, "fixed": True,
                "n": [[0, 0, 20.0], [50, 0, 22.0]]}
        P, T, UV, mats, M = roadmesh.deck([deck], (0.0, 0.0, 0.0))
        self.assertEqual(mats, [roadmesh.DECK_SIDE, roadmesh.DECK_TOP, roadmesh.DECK_UNDERSIDE], "an opaque slab, a plain asphalt top")
        n = np.cross(P[T[:, 1]] - P[T[:, 0]], P[T[:, 2]] - P[T[:, 0]])
        n /= np.linalg.norm(n, axis=1)[:, None]
        flat = np.abs(n[:, 2]) > 0.5
        c = P[T].mean(1)
        high = c[:, 2] > 20.0 + 0.04 * c[:, 0] - roadmesh.DECK_DEPTH / 2   # the top rises 20 -> 22 m
        # (the parapets are closed solids since: their undersides, on the slab's edge, face down)
        road = np.abs(c[:, 1]) < 4.0
        self.assertTrue((n[flat & high & road, 2] > 0).all() and (flat & high & road).any(), "the top faces up")
        self.assertTrue((n[flat & ~high, 2] < 0).all() and (flat & ~high).any(), "the underside faces down")
        self.assertAlmostEqual(P[:, 2].max(), 22.0 + roadmesh.PARAPET_H, msg="a parapet on each edge")
        self.assertAlmostEqual(P[:, 2].min(), 20.0 - roadmesh.DECK_DEPTH - roadmesh.GIRDER_D, msg="girders under it")
        self.assertIsNone(roadmesh.build(FRAME, [deck], None, (0, 0, 0)))


class BridgeLookTest(unittest.TestCase):
    """Girders, parapets and piers ("Bridges need a lot of work in general")."""

    def deck(self, y, fid, z=20.0):
        return {"m": "road_asphalt_2lane", "w": 8.0, "tl": 11.0, "p": 20, "deck": True, "fixed": True, "fid": fid,
                "n": [[0, y, z], [50, y, z]]}

    def parapet_tops(self, P):
        return P[np.abs(P[:, 2] - (20.0 + roadmesh.PARAPET_H)) < 1e-6]

    def test_parapet_runs_are_the_drawn_concrete_wall_lines(self):
        runs = roadmesh.parapet_runs([self.deck(0.0, "a")])
        self.assertEqual(len(runs), 2)
        ys = sorted(float(np.mean(run["line"][:, 1])) for run in runs)
        offset = 4.0 + roadmesh.PARAPET_W / 2
        np.testing.assert_allclose(ys, [-offset, offset], atol=0.02)

    def test_deck_accepts_xy_outward_normals_for_generated_parapets(self):
        deck = self.deck(0.0, "a")
        runs = roadmesh.parapet_runs([deck])
        self.assertTrue(runs)
        self.assertEqual(runs[0]["out"].shape[1], 2, "parapet runs store horizontal normals")
        P, T, UV, mats, M = roadmesh.deck([deck], (0.0, 0.0, 0.0), parapets=runs)
        self.assertEqual(P.shape[1], 3)
        self.assertGreater(len(T), 0)

    def test_parapet_runs_exclude_the_centre_between_adjacent_decks(self):
        runs = roadmesh.parapet_runs([self.deck(0.0, "a"), self.deck(8.0, "b")])
        self.assertEqual(len(runs), 2)
        ys = sorted(float(np.mean(run["line"][:, 1])) for run in runs)
        self.assertLess(ys[0], -4.0)
        self.assertGreater(ys[1], 12.0)

    def test_no_parapet_between_decks_side_by_side(self):
        P = roadmesh.deck([self.deck(0.0, "a"), self.deck(8.0, "b")], (0.0, 0.0, 0.0))[0]
        ys = np.unique(np.round(self.parapet_tops(P)[:, 1], 2))
        self.assertTrue(ys.min() < -4.0 and ys.max() > 12.0, "the outer edges have one")
        self.assertFalse(((ys > 0.5) & (ys < 7.5)).any(), "none between them: %s" % ys)

    def test_no_parapets_across_a_median(self):
        """A divided road's two decks a narrow median apart (3 m): no parapets facing each other across it (two walls and
        a dark gap stood in the median), the slabs meet in its middle; the outer edges keep theirs."""
        P = roadmesh.deck([self.deck(0.0, "a"), self.deck(11.0, "b")], (0.0, 0.0, 0.0))[0]
        ys = np.unique(np.round(self.parapet_tops(P)[:, 1], 2))
        self.assertTrue(ys.min() < -4.0 and ys.max() > 15.0, "the outer edges have one")
        self.assertFalse(((ys > 0.5) & (ys < 10.5)).any(), "none in the median: %s" % ys)
        top = P[np.abs(P[:, 2] - 20.0) < 1e-6]
        self.assertTrue(((top[:, 1] > 5.3) & (top[:, 1] < 5.7)).any(), "the slabs reach the median's middle")

    def test_no_median_past_the_other_decks_end(self):
        """Twin bridges ending staggered (A2 Völkermarkt, 1736 m): past the other deck's end there is no median, so the
        slab keeps its own edge. Measured to the other deck's end corner, the "median" there grew to 4.4 m and the slab
        reached 2.2 m across into the other carriageway."""
        short = {**self.deck(11.0, "b"), "n": [[0, 11.0, 20.0], [25, 11.0, 20.0]]}
        P = roadmesh.deck([self.deck(0.0, "a"), short], (0.0, 0.0, 0.0))[0]
        top = P[np.abs(P[:, 2] - 20.0) < 1e-6]
        beside = top[(top[:, 0] < 24.0) & (top[:, 1] > 4.0) & (top[:, 1] < 7.0)]
        self.assertTrue(((beside[:, 1] > 5.3) & (beside[:, 1] < 5.7)).any(), "beside it the slab meets the median's middle")
        past = top[(top[:, 0] > 26.0) & (top[:, 1] > 0.0) & (top[:, 1] < 9.0)]
        self.assertLessEqual(past[:, 1].max(), 4.0 + roadmesh.PARAPET_W + 0.01,
                             "past the other deck's end its own edge: %s" % np.unique(np.round(past[:, 1], 2)))

    def test_parapets_beside_a_deck_well_apart(self):
        P = roadmesh.deck([self.deck(0.0, "a"), self.deck(20.0, "b")], (0.0, 0.0, 0.0))[0]
        ys = np.unique(np.round(self.parapet_tops(P)[:, 1], 2))
        self.assertTrue(((ys > 4.0) & (ys < 5.0)).any() and ((ys > 15.0) & (ys < 16.0)).any(),
                        "12 m apart: each keeps its own: %s" % ys)

    def test_parapet_where_a_deck_runs_under(self):
        P = roadmesh.deck([self.deck(0.0, "a"), self.deck(8.0, "b", z=12.0)], (0.0, 0.0, 0.0))[0]
        ys = np.unique(np.round(self.parapet_tops(P)[:, 1], 2))
        self.assertTrue(((ys > 3.0) & (ys < 5.0)).any(), "over a lower deck the edge is free")

    def test_no_parapet_across_a_road_at_grade(self):
        """a ramp's deck at grade over a road stood its parapets across the road's lanes; over a road well
        under it the parapets stay."""
        road = lambda z: {"m": "road_asphalt_2lane", "w": 10.0, "tl": 11.0, "p": 10,
                          "n": [[25.0, -30.0, z], [25.0, 30.0, z]]}
        def tops_over_road(z_road):
            P = roadmesh.deck([self.deck(0.0, "a"), road(z_road)], (0.0, 0.0, 0.0))[0]
            t = self.parapet_tops(P)
            return ((t[:, 0] > 21.0) & (t[:, 0] < 29.0)).sum()
        self.assertEqual(tops_over_road(19.5), 0, "at grade: no wall across the road")
        self.assertGreater(tops_over_road(12.0), 0, "a road 8 m below: the parapets stay")
        # the roads painted into the ground (no ground chunks drawn): the carriageway comes as ground=
        P = roadmesh.deck([self.deck(0.0, "a")], (0.0, 0.0, 0.0), ground=[road(19.5)])[0]
        t = self.parapet_tops(P)
        self.assertEqual(((t[:, 0] > 21.0) & (t[:, 0] < 29.0)).sum(), 0, "ground=: no wall across the road either")

    def test_tunnel_floor_has_only_the_driving_face(self):
        d = self.deck(0.0, "a")
        d["tunnel"] = True
        P, T, _, mats, M = roadmesh.deck([d], (0.0, 0.0, 0.0))
        self.assertAlmostEqual(P[:, 2].max(), 20.0)
        self.assertAlmostEqual(P[:, 2].min(), 20.0)
        from track.make_obj import SURFACE
        physics = np.array([SURFACE[mats[i]][0] for i in M])
        top = (P[T, 2] == 20.0).all(axis=1)
        self.assertTrue(np.all(physics[top] == "1ROAD"))
        self.assertTrue(top.all())

    def test_piers_reach_the_ground(self):
        p = (25.0, 0.0, 1.0, 0.0, 17.8, 3.0, 8.0)
        P, T, UV, mats, M = roadmesh.deck([], (0.0, 0.0, 0.0), [p])
        self.assertAlmostEqual(P[:, 2].max(), 17.8)
        self.assertAlmostEqual(P[:, 2].min(), 3.0)
        c = P[T].mean(1)
        n = np.cross(P[T[:, 1]] - P[T[:, 0]], P[T[:, 2]] - P[T[:, 0]])
        out = c - np.array([25.0, 0.0, 10.0])
        self.assertTrue(((n * out).sum(1) > 0).all(), "faces outward")
        wide = roadmesh.deck([], (0.0, 0.0, 0.0), [(25.0, 0.0, 1.0, 0.0, 17.8, 3.0, 24.0)])[0]
        self.assertGreater(len(wide), len(P), "a wide deck: a bent of columns")


class PierSitesTest(unittest.TestCase):
    def test_spacing_roads_and_low_decks(self):
        import roads
        xy = np.c_[np.arange(0.0, 200.1, 4.0), np.zeros(51)]
        z = np.full(51, 20.0)
        flat = lambda q: np.zeros(len(q))          # noqa: E731
        ps = roads.pier_sites(xy, z, 10.0, flat)
        self.assertGreaterEqual(len(ps), 3)
        xs = sorted(p[0] for p in ps)
        self.assertTrue(all(b - a > 20.0 for a, b in zip(xs, xs[1:])))
        self.assertAlmostEqual(ps[0][4], 20.0 - roadmesh.DECK_DEPTH - roadmesh.GIRDER_D)
        # a road under the deck at x = 100: no pier on it
        road = [np.array([[100.0, -50.0], [100.0, 50.0]])]
        ps2 = roads.pier_sites(xy, z, 10.0, flat, road)
        self.assertTrue(all(abs(p[0] - 100.0) > roads.PIER_ROAD_M for p in ps2))
        # a deck lying on the ground: none
        self.assertEqual(roads.pier_sites(xy, np.full(51, 1.0), 10.0, flat), [])
        # a short bridge: none
        self.assertEqual(roads.pier_sites(xy[:6], z[:6], 10.0, flat), [])


class DeckRulesTest(unittest.TestCase):
    def test_upper_deck_over_the_lower_one(self):
        # two roadways on one line, levels 2 and 3 (the Queensboro Bridge): the upper clears the lower
        import roads
        xy = np.c_[np.arange(0.0, 600.1, 4.0), np.zeros(151)]
        flat = lambda q: np.full(len(q), 2.0)      # noqa: E731
        zs = roads.deck_profile([xy, xy + [0.0, 3.0]], flat, levels=[2.0, 3.0], widths=[10.0, 10.0])
        mid = slice(40, 110)
        self.assertTrue((zs[1][mid] - zs[0][mid] >= roads.DECK_ROAD_CLEAR - 0.6).all(),
                        float((zs[1][mid] - zs[0][mid]).min()))

    def test_ramp_of_a_higher_level_starts_at_the_fork(self):
        # I-83, Baltimore: a ramp (level 2) leaving the mainline (level 1) overlaps it from the fork on; it
        # was lifted to clear it there and started 2.2 m over the fork, a ledge across the lanes
        import roads
        flat = lambda q: np.full(len(q), 2.0)      # noqa: E731
        main_in = np.c_[np.zeros(51), np.arange(-200.0, 0.1, 4.0)]
        main_on = np.c_[np.zeros(51), np.arange(0.0, 200.1, 4.0)]
        t = np.arange(0.0, 200.1, 4.0)
        ramp = np.c_[0.0004 * t ** 2, t]            # diverging slowly: 4 m apart after 100 m
        zs = roads.deck_profile([main_in, main_on, ramp], flat, [(0, 100.0, 2.0)], levels=[1.0, 1.0, 2.0],
                                widths=[11.0, 11.0, 6.0])
        self.assertLess(abs(zs[2][0] - zs[0][-1]), 0.3, (zs[0][-1], zs[1][0], zs[2][0]))
        self.assertLess(abs(zs[1][0] - zs[0][-1]), 0.3)

    def test_no_step_onto_a_steep_abutment(self):
        # Lombard Street, Baltimore: the map's bridge line ends down its east embankment, whose top stands
        # over the deck's climb cap from that end; the deck met it in a 0.86 m step in 4 m and cars stopped dead there
        import roads
        s = np.arange(0.0, 164.1, 4.0)
        xy = np.c_[s, np.zeros_like(s)]
        g = np.interp(s, [0, 20, 24, 128, 133, 137, 164], [20.4, 22.0, 18.4, 18.4, 25.0, 24.7, 22.2])
        zs = roads.deck_profile([xy], lambda q: np.interp(q[:, 0], s, g))
        z = zs[0]
        self.assertTrue((z >= g - 1e-6).all(), "never under the ground")
        top = int(np.argmax(z))
        self.assertAlmostEqual(s[top], 132.0, delta=4.0)
        self.assertTrue((np.diff(z[top - 8:top + 1]) >= -1e-6).all(), f"no dip before the top: {z[top - 8:top + 1]}")
        self.assertLess(abs(np.diff(z[top - 3:top + 4], 2)).max(), 0.4, "rounded over the embankment's top (1.06 before)")

    def test_water_clearance(self):
        import roads
        self.assertEqual(roads.water_clear(10.0), roads.WATER_CLEAR_MIN)
        self.assertAlmostEqual(roads.water_clear(250.0), 37.5)
        self.assertEqual(roads.water_clear(5000.0), roads.WATER_CAUSEWAY_CLEAR, "a causeway")


class BridgeProfilesTest(unittest.TestCase):
    @unittest.mock.patch("railways.COARSE_AT", lambda la, lo: True)    # (6 m of clearance: the coarse model's)
    def test_chain_across_cells_and_clearance(self):
        import mapcells
        import roads
        from test_roads import features
        # a bridge in two parts (two features) over a street at x = 0; the ground is flat at 10 m
        f = features([[(-300, 0), (0, 0)], [(0, 0), (300, 0)], [(0, -200), (0, 200)]],
                     ["primary", "primary", "residential"],
                     flags=[(0, "is_bridge", 0.5, 1.0), (1, "is_bridge", 0.0, 0.5)], ids=["a", "b", "street"])
        calls = []

        def cell_fn(key):
            calls.append(str(key))
            return f
        flat = lambda la, lo: np.full(np.shape(la), 10.0)
        bp = roads.BridgeProfiles(FRAME, cell_fn, flat)
        got1 = {fid: (xy, z) for fid, spec, xy, z, lon in bp.parts([f], (-256, -128, 0, 128))}
        self.assertEqual(set(got1), {"a", "b"}, "both halves of the chain")
        za = got1["a"][1]
        self.assertAlmostEqual(za[0], 10.0, delta=0.2, msg="an abutment on the ground")
        k = int(np.argmin(np.abs(got1["a"][0][:, 0] - 0.0)))
        self.assertGreaterEqual(za[k], 10.0 + roads.DECK_ROAD_CLEAR - 0.6, "headroom over the street")
        bp2 = roads.BridgeProfiles(FRAME, cell_fn, flat)        # another tile asking first: same deck
        got2 = {fid: (xy, z) for fid, spec, xy, z, lon in bp2.parts([f], (0, -128, 256, 128))}
        self.assertTrue(np.allclose(got2["a"][1], got1["a"][1]) and np.allclose(got2["b"][1], got1["b"][1]))
        ea, eb = got1["a"], got1["b"]
        self.assertAlmostEqual(float(ea[1][-1]), float(eb[1][0]), places=6, msg="the halves meet")

    @unittest.mock.patch("railways.COARSE_AT", lambda la, lo: True)    # (6 m of clearance: the coarse model's)
    def test_crossing_decks_stack_by_level(self):
        import roads
        from test_roads import features
        # two bridges crossing at (0, 0): level 1 east-west, level 2 north-south; ground flat at 10 m
        f = features([[(-300, 0), (300, 0)], [(0, -300), (0, 300)]], ["primary", "motorway"],
                     flags=[(0, "is_bridge", 0.2, 0.8), (1, "is_bridge", 0.2, 0.8)],
                     levels=[(0, 1.0, 0.2, 0.8), (1, 2.0, 0.2, 0.8)], ids=["low", "high"])
        flat = lambda la, lo: np.full(np.shape(la), 10.0)
        bp = roads.BridgeProfiles(FRAME, lambda key: f, flat)
        got = {fid: (xy, z, spec) for fid, spec, xy, z, lon in bp.parts([f], (-128, -128, 128, 128))}
        lo_xy, lo_z, _ = got["low"]
        hi_xy, hi_z, hi_spec = got["high"]
        zl = lo_z[int(np.argmin(np.abs(lo_xy[:, 0])))]
        zh = hi_z[int(np.argmin(np.abs(hi_xy[:, 1])))]
        # (the upper deck's own depth: roads.deck_depth of its span)
        self.assertGreaterEqual(zh - zl, roads.deck_road_clear(hi_spec.depth) - 0.6, (zl, zh))

    def test_a_decks_depth_does_not_hang_on_what_was_solved_before(self):
        """Two bridges on one map road, 20 m and 40 m: each its own depth, whichever tile came first (the concrete under an
        A2 deck lay 38 cm lower in a third of the builds, when its process had built a tile of the road's other bridge)."""
        import roads
        from test_roads import features
        flat = lambda la, lo: np.full(np.shape(la), 10.0)     # noqa: E731
        short, long_ = (-2600, -50, -2560, 50), (2550, -50, 2590, 50)
        f = features([[(-3000, 0), (3000, 0)]], ["primary"],
                     flags=[(0, "is_bridge", 400 / 6000, 420 / 6000),
                            (0, "is_bridge", 5550 / 6000, 5590 / 6000)], ids=["road"])

        def depths(bp, box):
            return {c["dd"] for c in roads.deckmesh._bridge_chunks(FRAME, None, flat, box, bp, [f]) if c.get("deck") and "dd" in c}
        first = roads.BridgeProfiles(FRAME, lambda key: f, flat)
        alone = depths(first, short)
        self.assertEqual(len(alone), 1)
        self.assertLess(max(alone), max(depths(first, long_)), "the longer span's deck is the deeper")
        self.assertEqual(depths(first, short), alone)
        other = roads.BridgeProfiles(FRAME, lambda key: f, flat)
        depths(other, long_)
        self.assertEqual(depths(other, short), alone)

    def test_a_decks_depth_and_piers_are_those_of_the_solve_it_keeps(self):
        """Another thread solving a chain with the same part, its other depth, just before this one keeps its heights."""
        import roads
        from test_roads import features
        flat = lambda la, lo: np.full(np.shape(la), 10.0)     # noqa: E731
        f = features([[(-300, 0), (300, 0)]], ["primary"], flags=[(0, "is_bridge", 0.3, 0.7)], ids=["deck"])

        class Overlapped(roads.BridgeProfiles):
            def _solve(self, comp, pool, ground):
                got = super()._solve(comp, pool, ground)
                self._depth = lambda lines: 2.0
                super()._solve(comp, pool, ground)
                return got
        bp = Overlapped(FRAME, lambda key: f, flat)
        bp._depth = lambda lines: 1.0
        real, piers = roads.bridges.pier_sites, []

        def noted(*a, **k):
            piers.append(a[-1])
            return real(*a, **k)
        with unittest.mock.patch.object(roads.bridges, "pier_sites", noted):
            got = bp.parts([f], (-128, -128, 128, 128))
        self.assertEqual([spec.depth for _fid, spec, _xy, _z, _lon in got], [1.0])
        self.assertEqual(piers, [1.0])

    def test_lidar_headroom(self):
        """On lidar a deck over a street leaves LIDAR_HEADROOM_M (4 m) under it, not 6 m: lower than
        on the coarse model, still clear of the street."""
        import railways
        import roads
        from test_roads import features
        f = features([[(-300, 0), (300, 0)], [(0, -200), (0, 200)]], ["primary", "residential"],
                     flags=[(0, "is_bridge", 0.3, 0.7)], ids=["deck", "street"])
        flat = lambda la, lo: np.full(np.shape(la), 10.0)     # noqa: E731

        def solve():
            bp = roads.BridgeProfiles(FRAME, lambda key: f, flat)
            got = {fid: (xy, z, spec) for fid, spec, xy, z, lon in bp.parts([f], (-128, -128, 128, 128))}
            xy, z, spec = got["deck"]
            return float(z[int(np.argmin(np.abs(xy[:, 0])))]), spec.depth
        z_lidar, depth = solve()
        with unittest.mock.patch.object(railways, "COARSE_AT", lambda la, lo: True):
            z_coarse, _ = solve()
        self.assertGreaterEqual(z_lidar, 10.0 + roads.deck_road_clear(depth, roads.LIDAR_HEADROOM_M) - 0.6, z_lidar)
        self.assertLess(z_lidar, z_coarse - 0.5, (z_lidar, z_coarse))

    def test_short_bridge_no_wall_and_splits_merge(self):
        import roads
        flat = lambda xy: np.full(len(xy), 10.0)
        # a 60 m bridge over a road at its middle: capped at 6 % from each abutment, not 6.5 m high
        ln = np.c_[np.arange(0.0, 61.0, 4.0), np.zeros(16)]
        (z,) = roads.deck_profile([ln], flat, [(0, 30.0, 10.0)])
        s = ln[:, 0]
        self.assertLessEqual(np.abs(np.diff(z) / np.diff(s)).max(), roads.DECK_MAX_GRADE + 0.02)
        self.assertLess(z.max(), 10.0 + 0.06 * 30 + 0.1)
        # a ramp starting in the intersection it climbs from (Queens Plaza, report #55): flush with the cross street
        (z,) = roads.deck_profile([ln], flat, [(0, 6.0, 10.0), (0, 30.0, 10.0)])
        self.assertLess(float(np.interp(6.0, s, z)), 10.0 + 0.15, "no hump across the cross street")
        self.assertGreater(z.max(), 10.0 + 0.06 * 18 - 0.3, "the crossing farther on still lifts the deck")
        # abutments 3.5 m apart in height over 44 m (8 %), the roads meeting them listed as crossings at its ends: both
        # ends keep their ground, no step onto the deck (the I-20 bridge near Temple, GA, its approaches raised)
        ln3 = np.c_[np.arange(0.0, 44.1, 4.0), np.zeros(12)]
        slope = lambda xy: 10.0 + 3.5 * (np.asarray(xy)[:, 0] > 22.0)
        (z3,) = roads.deck_profile([ln3], slope, [(0, 0.0, 10.0), (0, 20.0, 5.0), (0, 44.0, 13.5)])
        self.assertAlmostEqual(float(z3[0]), 10.0, places=6)
        self.assertAlmostEqual(float(z3[-1]), 13.5, places=6)
        # no sag between two crossings 120 m apart (the Queensboro Bridge over Roosevelt Island)
        ln2 = np.c_[np.arange(0.0, 401.0, 4.0), np.zeros(101)]
        (z2,) = roads.deck_profile([ln2], flat, [(0, 140.0, 10.0, 20.0), (0, 260.0, 10.0, 20.0)])
        mid = float(np.interp(200.0, ln2[:, 0], z2))
        self.assertGreater(mid, min(float(np.interp(140.0, ln2[:, 0], z2)), float(np.interp(260.0, ln2[:, 0], z2))) - 0.5)
        # a mainline at 18 m with a ramp leaving it at a shallow angle: heights match where they overlap
        main = np.c_[np.arange(0.0, 201.0, 4.0), np.zeros(51)]
        ramp = np.c_[np.arange(100.0, 301.0, 4.0), (np.arange(100.0, 301.0, 4.0) - 100.0) * 0.12]
        zs = [np.full(len(main), 18.0), np.linspace(18.0, 10.0, len(ramp))]
        out = roads._merge_overlaps([main, ramp], zs, [12.0, 6.0], [1.0, 1.0])
        k = 5                                   # ramp point 20 m from the split, 2.4 m off the mainline
        j = int(np.argmin(np.abs(main[:, 0] - ramp[k, 0])))
        self.assertLess(abs(out[1][k] - out[0][j]), abs(zs[1][k] - zs[0][j]) / 2 + 1e-9)
