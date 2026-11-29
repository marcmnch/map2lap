"""Auto-Stitch chooses measurable road defects at actual route crossings and writes them into the finished kn5."""
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest import mock

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "src"))
from app import autostitch as trial
from track import kn5, objectlist

IDENTITY = (1., 0, 0, 0, 0, 1., 0, 0, 0, 0, 1., 0, 0, 0, 0, 1.)


class AutoStitchTest(unittest.TestCase):
    def test_edge_checks_the_remaining_collision_along_the_whole_join(self):
        # A diagonal deck triangle crosses the side of a level stitch. A narrow split in the remainder
        # and a step at the join must both refuse it. A second road below cannot fill the missing piece.
        edge = np.array([[0., 2., 4.], [10., 2., 4.]])
        def deck(lo, hi, y):
            return [[[lo, y, 3.], [hi, y, 3.], [hi, y, 5.]],
                    [[lo, y, 3.], [hi, y, 5.], [lo, y, 5.]]]
        original = np.array(deck(1., 9., 2.1))
        self.assertTrue(trial.edge_joined(edge, original, np.array(deck(1., 9., 2.))))
        slit = deck(1., 6.12, 2.) + deck(6.17, 9., 2.) + deck(1., 9., -2.)
        self.assertFalse(trial.edge_joined(edge, original, np.array(slit)))
        self.assertFalse(trial.edge_joined(edge, original, np.array(deck(1., 9., 2.15))))

    def test_edge_intersection_rounding_on_a_distant_kn5_tile(self):
        edge = np.array([[10000., 2., 0.], [10001., 2., 0.]])
        original = np.array([[[10000.3004, 2., -1.], [10000.3004, 2., 1.], [10002., 2., 0.]]])
        rounded = original.astype(np.float32).astype(float)
        self.assertTrue(trial.edge_joined(edge, original, rounded))

    def test_group_sampling_keeps_a_defect_between_whole_metre_rows(self):
        # Moving the origin to encompass a neighbouring bridge must not phase a portal slit out of the grid.
        metres = np.arange(0., 100., .25)
        heights = np.zeros((len(metres), 7))
        heights[metres == 62.5, 2] = np.nan
        bad = trial.defects(heights, .25)
        a, b = trial.anchors(bad, [20., 40., 62.5], .25)
        self.assertEqual((metres[a], metres[b]), (10., 72.75))
        # Keep measuring a metre-scale bump when checking the interleaved samples.
        heights[:, 2] = .04 * np.maximum(1 - abs(metres - 62.5), 0.)
        self.assertTrue(trial.defects(heights, .25)[metres == 62.5].item())

    def test_banked_grade_is_clean(self):
        heights = np.arange(61)[:, None] * 0.1 + np.arange(7)[None, :] * 0.04
        self.assertIsNone(trial.anchors(trial.defects(heights), [30]))

    def test_all_joins_rebuilds_a_clean_join_between_ten_clean_metres(self):
        clean = np.zeros(61, bool)
        self.assertEqual(trial.anchors(clean, [30], all_joins=True), (20, 40))

    def test_end_options_grow_each_side_within_its_clean_run(self):
        bad = np.zeros(30, bool)
        bad[[8, 23]] = True
        # Left stops at the fault at 8 after one metre, right at the fault at 23 after two.
        self.assertEqual(list(trial.end_options((10, 20), bad, 1.)), [(10, 20), (9, 21), (9, 20), (10, 21), (10, 22)])

    def test_foreign_deck_crosses_full_width_and_stacked_deck_survives(self):
        api = trial.trackstitch
        rows = [[0., 0.], [10., 0.]]
        stitch = {"rows": rows, "width": [8., 8.], "heights": [[2.] * 9] * 2, "road_ids": ["route"]}
        vertices = np.zeros(6, api.kn5.VERTEX)
        vertices["pos"] = [[3, 2, -7], [3, 2, 7], [9, 2, 7], [3, 7, -7], [3, 7, 7], [9, 7, 7]]
        faces = np.arange(6).reshape(2, 3)
        mesh = {"name": "1ROAD_deck_asphalt", "data": (vertices, faces), "center": [6, 2, 0], "radius": 15}
        scan = {"meshes": [mesh]}
        with mock.patch.object(api.roadsurfaces, "_face_owners", return_value=["parallel", "upper"]):
            trial.checked_deck_edges(__file__, scan, stitch, trial.stitch_cut(__file__, scan, stitch))
            cut, remainders = api._cut(__file__, scan, stitch, api.Frame(rows, [8., 8.]), {"route"})
        self.assertEqual(cut, [[0, 0, 1]])
        remaining, triangles = remainders[0]
        samples = api._height_on(remaining["pos"][triangles], [[4., 3.], [4., 5.]])
        self.assertTrue(np.isnan(samples[0]))
        self.assertEqual(samples[1], 2.)

    def test_close_faults_share_clean_ends(self):
        faults = np.zeros(61, bool)
        faults[[29, 30, 34]] = True
        self.assertEqual(trial.anchors(faults, [30]), (18, 45))
        faults[:30] = True
        with self.assertRaises(ValueError):
            trial.anchors(faults, [30])

    def test_chain_includes_clean_25_m_gap_and_short_structure_in_both_directions(self):
        # 100 m tunnel, 25 m ground, 49 m bridge, 24 m ground, 50 m bridge, then a 25.01 m gap.
        positions = [0, 100, 125, 174, 198, 248, 273.01, 293.01]
        ends = [dict(m=m, entering=i % 2 == 0, kind="tunnel" if i < 2 else "bridge")
                for i, m in enumerate(positions)]
        def groups(items):
            return [[e["m"] for e in g] for g in trial.structure_groups(items)]
        self.assertEqual(groups(ends), [[0], [100, 125, 174, 198], [248], [273.01, 293.01]])
        reverse = [dict(e, m=-e["m"], entering=not e["entering"]) for e in reversed(ends)]
        self.assertEqual(groups(reverse), [[-m for m in reversed(g)] for g in reversed(groups(ends))])

    def test_one_fault_requires_ten_continuous_clean_metres_beyond_both_outer_ends(self):
        bad = np.zeros(160, bool)
        bad[40] = True
        bad[91] = True  # restarts the right-hand clean run just beyond the last structure end
        self.assertEqual(trial.anchors(bad, [40.3, 64.5, 89.2]), (29, 102))
        bad[:] = False
        self.assertIsNone(trial.anchors(bad, [40.3, 64.5, 89.2]))

    def test_only_an_aligned_crossing_of_the_end_row_counts(self):
        row = np.array([[10., -4., 2.], [10., 4., 2.]])
        route = np.array([[0., 0.], [20., 0.], [20., 5.], [0., 5.]])
        self.assertEqual(trial.crossings(route, row), [10.])
        self.assertEqual(trial.crossings(route[:, ::-1], row), [])

    def test_a_deeper_twist_across_or_more_rows_over_ten_cm_is_worse(self):
        crowned = np.tile([0., .03, .06, .08, .06, .03, 0.], (20, 1))      # a 2 % crown, 8 cm high
        self.assertFalse(trial.warp_worse(crowned, crowned))
        self.assertFalse(trial.warp_worse(crowned, crowned + np.linspace(0, .2, 7)))     # banked, not warped
        twisted = crowned.copy()
        twisted[5, 0] = -.06                                                # one edge sunk 6 cm: 4.3 -> 6.9 cm
        self.assertFalse(trial.warp_worse(crowned, twisted))
        twisted[5, 0] = -.10                                                # sunk 10 cm: 4.3 -> 9.1 cm
        self.assertTrue(trial.warp_worse(crowned, twisted))
        old = np.tile([0., 0., 0., 0., 0., 0., .26], (20, 1))              # 11.1 cm off the line
        new = old.copy()
        new[0, 6] = .24                                                     # one row less, 10.3 cm
        self.assertFalse(trial.warp_worse(old, new))
        flat = np.zeros((20, 7))
        flat[3] = old[0]
        more = flat.copy()
        more[4] = old[0]                                                    # the same 11 cm on a second row
        self.assertTrue(trial.warp_worse(flat, more))

    def test_terrain_over_counts_points_in_the_footprint_and_on_its_cut_edge_up_to_a_metre(self):
        frame = trial.trackstitch.Frame([[0., 0.], [20., 0.]], [8., 8.])
        heights = [[1.] * 9] * 2
        deck = np.array([[[0., 1., -4.], [20., 1., -4.], [20., 1., 4.]], [[0., 1., -4.], [20., 1., 4.], [0., 1., 4.]]])
        before = np.array([[10., 1.01, 0.], [10., 1.04, 3.5], [10., 3., 1.]])       # 1 cm, 4 cm, a slope above
        np.testing.assert_allclose(trial.terrain_over(frame, heights, before, before[:0], deck), (.04, 0., 0.))
        # Friedensbrücke at 313 m: cut remainders on the stitch's edge stood 16.5 cm over it, a step at the road edge.
        edge = np.array([[11.2, 1.165, -4.003], [11.2, 1.165, 4.]])
        through = np.array([[5., 1.12, 1.]])                                        # 12 cm through the road
        beyond = np.array([[10., 1.3, 4.5], [8., 2.5, 0.]])                         # past the edge, a slope above
        np.testing.assert_allclose(trial.terrain_over(frame, heights, before[:0], np.r_[edge, through, beyond], deck),
                                   (0., .12, .165))

    def test_terrain_through_the_road_or_a_kerb_high_step_at_its_edge_refuses_unless_it_stood_so_before(self):
        self.assertIsNone(trial.terrain_refusal(0., .02, .09))
        self.assertIn("54 cm over the new surface", trial.terrain_refusal(0., .54, 0.))           # Rechberg at 356 m
        self.assertIn("16 cm over the new surface's edge", trial.terrain_refusal(.023, 0., .164))  # Friedensbrücke
        self.assertIsNone(trial.terrain_refusal(.2, .1, .165))

    def test_proposals_of_an_area_are_none(self):
        with tempfile.TemporaryDirectory() as temporary:
            tiles = Path(temporary)
            (tiles / "anchor.json").write_text(json.dumps({"area": [0, 0, 1, 1]}))
            self.assertEqual(trial.proposals("unused.kn5", {}, tiles, log=lambda line: None), ([], []))

    def test_written_collapses_cut_faces_appends_meshes_and_rebinds_build_facts(self):
        with tempfile.TemporaryDirectory() as temporary:
            path = str(Path(temporary, "track.kn5"))
            vertices = np.zeros(4, kn5.VERTEX)
            vertices["pos"] = [(0, 1, 0), (2, 1, 0), (0, 1, -2), (2, 1, -2)]
            deck = kn5.Node(2, "1ROAD_deck_asphalt_0_0", 1, visible=1, vertices=vertices,
                            indices=np.array([0, 2, 1, 1, 2, 3], "<u2"), bs_center=(1, 1, -1), bs_radius=2)
            kn5.write(path, [], [kn5.Material("asphalt", "ksPerPixel", 0, 0, 0, [], [])],
                      kn5.Node(1, "map2lap", 1, matrix=IDENTITY, children=[deck]))
            objects = {"0_0": {"kinds": ["lamp"], "at": [[0, 0, 0]], "parents": [-1], "faces": [[]]}}
            objectlist.write(path, objects)
            scan = kn5.scan(path)
            surface = np.zeros(3, kn5.VERTEX)
            surface["pos"] = [(0, 1.1, 0), (2, 1.1, 0), (0, 1.1, -2)]
            added = {**scan["meshes"][0], "name": "1ROAD_stitch_1", "data": (surface, np.array([[0, 2, 1]], "<u2")),
                     "vertices": 3, "indices": 3, "center": [1, 1.1, -1], "radius": 2, "road_ids": ["bridge"]}
            extended = {**scan, "meshes": scan["meshes"] + [added], "wall_hidden": [[0, 1, 1]]}
            with mock.patch.object(trial.trackstitch, "extend", return_value=extended) as extend, \
                    mock.patch.object(trial.editorinfo, "install") as install:
                trial.written(path, scan, [{"id": "auto-1"}], ["t_0_0.obj"])
            extend.assert_called_once()
            install.assert_called_once_with(path, ["t_0_0.obj"], {"1ROAD_stitch_1": ["bridge"]})
            nodes = kn5.read(path)["root"].children
            self.assertEqual(["1ROAD_deck_asphalt_0_0", "1ROAD_stitch_1"], [n.name for n in nodes])
            self.assertEqual([0, 2, 1, 1, 1, 1], nodes[0].indices.tolist())
            self.assertEqual((objects, None), trial._object_list(path))
            self.assertEqual([], [p.name for p in Path(temporary).iterdir() if p.name.startswith(".")])


if __name__ == "__main__":
    unittest.main()
