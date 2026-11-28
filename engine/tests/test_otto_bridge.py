"""Offline replay of I-80 / Otto Road at 41.10022, -105.06194.

The fixture contains real Overture geometry and captured DEM point samples,
not solved heights. Grading, bridge solving, chunking and meshes run afresh.
"""
import os
import sys
from pathlib import Path
from types import SimpleNamespace
from unittest import TestCase, mock

import numpy as np

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import geodesy
import grading
import mapcells
import mapgeom
import revisit
import roadmesh
import roads

LAT, LON = 41.10022, -105.06194
NEAR_DEG = 2e-4     # ~20 m: the nearest captured sample for points the 1.7.0 capture never asked for (the curve deck
                    # profile's tangent points; the ground between two roads at two levels, grading.profiles
                    # _between_cuts: the twin carriageways here get no wall, 2026-11-03), still real terrain
FAR_M = 600.0       # m from the bridge past which a missing sample takes the nearest (the banking's joined roads reach
                    # further than the 1.7.0 capture; nothing there shapes these decks)
# The decks and the road under them as Map2Lap builds them, which drive well in AC, plus a margin: a guard against them
# getting worse, not BeamNG.Earth's design limits (it wanted a crest under 0.1 m, grades under 0.02, 6 m of headroom).
CREST_M = 0.42          # m the deck rises over the chord between its ends (now 0.39 and 0.18)
DECK_GRADE = 0.06       # its steepest grade (now 0.057)
DECK_BEND = 0.03        # its largest grade change per vertex (now 0.027)
APPROACH_M = 0.026      # m the approaches may move from the capture (now 0.024)
JOIN_GRADE = 0.03       # grade step where deck and approach meet (now 0.028)
HEADROOM_M = 4.1        # m under the girders over Otto Road (now 4.16; US interstates: about 4.9)
LOWER_BEND = 0.045      # the road under it: largest grade change per vertex (now 0.042)
FIDS = ("a4ce4242-6c0c-4f09-af3f-4ef16198fae5", "c055323a-f109-486c-9a9d-ad07f216b366")


def nearest_capture(keys):
    """Index captured integer coordinates; queries preserve the full scan's Chebyshev distance and first-index ties.
    Pure. The fixture has 143,689 points: scanning all of them for every uncaptured planner query costs minutes.
    """
    keys = np.asarray(keys, np.int64)
    def build(ids):
        points = keys[ids]
        low, high = points.min(axis=0), points.max(axis=0)
        # A leaf's two int64 coordinates occupy at most 1 KiB; vectorized scans stay small.
        if len(ids) <= 64:
            return (tuple(low), tuple(high), ids, None, None)
        axis = int(np.argmax(high - low))
        middle = len(ids) // 2
        order = np.argpartition(points[:, axis], middle)
        return (tuple(low), tuple(high), None, build(ids[order[:middle]]), build(ids[order[middle:]]))
    root = build(np.arange(len(keys)))

    def query(point):
        x, y = map(int, point[:2])
        best_index, best_distance = len(keys), float('inf')
        def bound(node):
            low, high = node[:2]
            return max(0, low[0] - x, x - high[0], low[1] - y, y - high[1])
        def visit(node):
            nonlocal best_index, best_distance
            if bound(node) > best_distance:
                return
            ids, left, right = node[2:]
            if ids is not None:
                distance = np.abs(keys[ids] - [x, y]).max(axis=1)
                nearest = int(distance.min())
                index = int(ids[distance == nearest].min())
                if (nearest, index) < (best_distance, best_index):
                    best_distance, best_index = nearest, index
                return
            if bound(right) < bound(left):
                left, right = right, left
            visit(left)
            visit(right)  # Equal-distance bounds must remain eligible: the earlier capture wins a tie.
        visit(root)
        return best_index, best_distance
    return query


class CaptureLookupTest(TestCase):
    def test_index_matches_full_scan_including_ties_duplicates_and_far_queries(self):
        rng = np.random.default_rng(7)
        keys = np.r_[rng.integers(-1000, 1000, (500, 2)), [[0, 1], [1, 0], [0, 1]]]
        query = nearest_capture(keys)
        for point in np.r_[rng.integers(-2000, 2000, (100, 2)), [[0, 0], [0, 1], [1000000, -1000000]]]:
            distances = np.abs(keys - point).max(axis=1)
            expected = int(np.argmin(distances))
            self.assertEqual(query(point), (expected, int(distances[expected])))

    def test_index_matches_original_capture_at_new_query_points(self):
        with np.load(Path(__file__).parent / "fixtures" / "otto_wyoming.npz", allow_pickle=False) as archive:
            keys = archive["sample_keys"][:, :2].astype(np.int64) + archive["sample_origin"][:2]
        query = nearest_capture(keys)
        for point in keys[::max(1, len(keys) // 40)][:40] + [113, -79]:
            distances = np.abs(keys - point).max(axis=1)
            expected = int(np.argmin(distances))
            self.assertEqual(query(point), (expected, int(distances[expected])))


class OttoBridgeTest(TestCase):
    @classmethod
    def setUpClass(cls):
        patch = mock.patch.object(revisit, "ON", False)
        patch.start()
        cls.addClassCleanup(patch.stop)
        with np.load(Path(__file__).parent / "fixtures" / "otto_wyoming.npz", allow_pickle=False) as archive:
            cls.data = {k: archive[k] for k in archive.files}
        cls.frame = geodesy.EnuFrame(LAT, LON)
        cells = {str(key): mapgeom.Features.from_arrays("roads", cls.data, f"cell{i}.")
                 for i, key in enumerate(cls.data["cells"])}
        origin = cls.data["sample_origin"]
        samples = {tuple(k.astype(np.int64) + origin): float(z)
                   for k, z in zip(cls.data["sample_keys"], cls.data["sample_z"])}

        skeys = np.array(list(samples), np.int64)
        svals = np.array(list(samples.values()), np.float64)
        nearest = nearest_capture(skeys[:, :2])

        def sample(la, lo):
            a, b = np.broadcast_arrays(la, lo)
            keys = np.c_[np.rint(a.ravel() * 1e9).astype(np.int64),
                         np.rint(b.ravel() * 1e9).astype(np.int64),
                         np.full(a.size, 16, dtype=np.int64)]
            # Missing queries fail explicitly; no synthetic terrain or network. (Exception: points the 1.7.0 capture
            # never asked for take the nearest captured sample within NEAR_DEG, still real terrain.)
            out = []
            for k in keys:
                z = samples.get(tuple(k))
                if z is None:
                    n, distance = nearest(k[:2])
                    far = max(abs(k[0] / 1e9 - LAT) * 111320.0,
                              abs(k[1] / 1e9 - LON) * 111320.0 * np.cos(np.radians(LAT))) > FAR_M
                    if distance > NEAR_DEG * 1e9 and not far:
                        raise KeyError(tuple(k))
                    z = svals[n]
                out.append(z)
            return np.array(out).reshape(a.shape)

        def cell(key, **kwargs):
            return SimpleNamespace(layers={"roads": cells[str(key)]})

        # (planned in the capture's frame: its DEM samples are those the 1.7.0 planner asked for in it; the planning
        # regions' frames ask at other points)
        md = SimpleNamespace(cell=cell)
        store = grading.PlanStore(md, sample)
        store.frame_of = lambda region: cls.frame
        cls.grader = grading.Grader(cls.frame, md, sample, store=store)

        def elev(la, lo):
            return cls.grader.apply(la, lo, sample(la, lo), grading.ROAD_LIFT)

        cls.elev = staticmethod(elev)
        cls.bridges = roads.BridgeProfiles(cls.frame, lambda k: cells[str(k)], elev)
        cls.parts = cls.bridges.parts([cells[str(mapcells.cell_of(LAT, LON))]], (-300, -300, 300, 300))

    def test_real_spans_meet_approaches_without_clearance_crests(self):
        self.assertEqual(tuple(p[0] for p in self.parts), FIDS)
        for i, (fid, spec, xy, z, lon) in enumerate(self.parts):
            s = np.r_[0.0, np.cumsum(np.linalg.norm(np.diff(xy, axis=0), axis=1))]
            self.assertGreater(s[-1], 30.0)
            self.assertLess(s[-1], 36.0)
            chord = z[0] + (z[-1] - z[0]) * s / s[-1]
            self.assertLess(float(np.max(z - chord)), CREST_M, fid)
            slopes = np.diff(z) / np.diff(s)
            self.assertLess(float(np.abs(slopes).max()), DECK_GRADE, fid)
            self.assertLess(float(np.abs(np.diff(slopes)).max()), DECK_BEND, fid)
            approach = self.bridges._ground(self.data[f"approach{i}.xy"])
            # the motorway approaches are not lifted: within APPROACH_M of the capture
            np.testing.assert_allclose(approach, self.data[f"approach{i}.z"], atol=APPROACH_M, rtol=0)
            np.testing.assert_allclose(z[[0, -1]], approach[[0, 5]], atol=1e-6, rtol=0)
            entering = (approach[0] - approach[1]) / 4.0
            leaving = (approach[6] - approach[5]) / 4.0
            self.assertLess(abs(slopes[0] - entering), JOIN_GRADE)
            self.assertLess(abs(slopes[-1] - leaving), JOIN_GRADE)

    def test_girders_clear_the_full_width_of_otto_road(self):
        points = self.data["footprint_xy"]
        ground = self.bridges._ground(points)
        for fid, spec, xy, z, lon in self.parts:
            ab = np.diff(xy, axis=0)
            t = np.clip(((points[:, None] - xy[None, :-1]) * ab[None]).sum(2)
                        / (ab * ab).sum(1), 0, 1)
            projection = xy[None, :-1] + t[:, :, None] * ab[None]
            distance = np.linalg.norm(points[:, None] - projection, axis=2)
            j = np.argmin(distance, axis=1)
            under = distance[np.arange(len(points)), j] <= spec.width / 2
            top = z[j] + t[np.arange(len(points)), j] * (z[j + 1] - z[j])
            usable = top - ground - roads.deck_depth(roads.geom_span([xy]))   # (its depth from its span)
            self.assertGreater(int(under.sum()), 20)
            self.assertGreaterEqual(float(usable[under].min()), HEADROOM_M, fid)

    def test_connected_lower_road_and_junctions_stay_drivable(self):
        xy = self.data["lower_xy"]
        z = self.bridges._ground(xy)
        s = np.r_[0.0, np.cumsum(np.linalg.norm(np.diff(xy, axis=0), axis=1))]
        slopes = np.diff(z) / np.diff(s)
        self.assertLess(float(np.abs(slopes).max()), grading.UNDER_MAX_GRADE)
        self.assertLess(float(np.abs(np.diff(slopes)).max()), LOWER_BEND)
        # Every road incident at either real Otto Road ramp junction agrees.
        plans = self.grader._cell_plans(mapcells.cell_of(LAT, LON))
        for point in (xy[0], xy[-1]):
            ends = [float(p.z[at]) for _fid, p in plans for at in (0, -1)
                    if np.linalg.norm(p.xy[at] - point) < 0.01]
            self.assertGreaterEqual(len(ends), 3)
            # Original south-junction profiles differ by 2.01 cm. Common
            # lowering must not amplify that existing sampling discrepancy.
            self.assertLess(max(ends) - min(ends), 0.025)

    def test_surface_barriers_and_collision_share_the_solved_profile(self):
        for fid, spec, xy, z, lon in self.parts:
            chunks = roads._deck_chunks([(fid, spec, np.c_[xy, z], lon)], (-100, -100, 100, 150))
            chunks = [c for c in chunks if c.get("deck") and not c.get("ctx")]
            for c in chunks:
                left, right, _, _, _, h = roadmesh.ribbons([c])[0]
                np.testing.assert_allclose(np.linalg.norm(left - right, axis=1), spec.width, atol=0.003)
                self.assertIsNone(roadmesh.build(self.frame, [c], None, (0, 0, 0)))
                collision, *_ = roadmesh.deck([c], (0, 0, 0))
                np.testing.assert_allclose(collision[:len(h), 2], h)
                # (the parapet is a closed jersey solid on the deck's edge, its toe 7 cm in, its top further in,
                # and 4 m sloped ends at a run's ends: the deck at the edge, the full height between the ends)
                run = np.r_[0.0, np.cumsum(np.linalg.norm(np.diff(left, axis=0), axis=1))]
                for edge in (left, right):
                    for pt, height, s in zip(edge, h, run):
                        d = np.linalg.norm(collision[:, :2] - pt, axis=1)
                        self.assertTrue(np.any(np.isclose(collision[d < 0.1, 2], height, rtol=0, atol=1e-6)))
                        if 4.5 < s < run[-1] - 4.5:
                            self.assertTrue(np.any(np.isclose(collision[d < 0.6, 2], height + roadmesh.PARAPET_H,
                                                             rtol=0, atol=0.01)))
