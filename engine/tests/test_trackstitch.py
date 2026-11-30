"""Editor Stitch road's range union and generated driving surface."""
import os
import sys
import unittest
from unittest import mock

import numpy as np

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "..", "src"))
from app import builtroad, trackstitch


def stitch(name, start, end, road="main"):
    """A level stitch descriptor between two points on a straight road. Pure."""
    return {"id": name, "road_ids": [road], "rows": [[start, 0], [end, 0]],
            "width": [8, 8], "heights": [[2] * trackstitch.COLUMNS for _ in range(2)], "marks": []}


class StitchTest(unittest.TestCase):
    def test_approach_at_b_follows_last_road_segment(self):
        rows = np.array([[0., 0., 8.], [10., 0., 8.], [10., 10., 8.]])
        recorded = []
        def heights(triangles, points):
            recorded.append(points.copy())
            return np.zeros(len(points))
        net = {"segments": [{"a": [0, 0], "b": [10, 0], "road": "one"}]}
        with mock.patch.object(trackstitch, "_tops", return_value=(None,) * 3), mock.patch.object(trackstitch, "_height_on", side_effect=heights):
            trackstitch._sample(None, {}, net, rows, np.full(3, 8.))
        np.testing.assert_allclose(recorded[-1][trackstitch.COLUMNS // 2], [10., 12.])

    def terrain_cut(self, name, triangle, structure="", roof=None, preview=None):
        edit = stitch("portal", 0, 10)
        frame = trackstitch.Frame(edit["rows"], edit["width"])
        meshes = []
        for mesh_name, points in [(name, triangle), ("1WALL_tunnel_tub_0", roof)]:
            if points is None:
                continue
            vertices = np.zeros(3, trackstitch.kn5.VERTEX)
            vertices["pos"], vertices["normal"] = points, [0, 1, 0]
            meshes.append({"name": mesh_name, "data": (vertices, np.array([[0, 1, 2]])),
                           "center": [5, 2, 0], "radius": 30})
        if structure is not None:
            edit["levels"] = [[0, 10, structure]]
        hidden, remains = trackstitch._cut(__file__, {"meshes": meshes}, edit, frame, {"main"}, preview=preview)
        return hidden, remains.get(0)

    def test_high_ground_is_cut_to_the_edge_including_a_corner_of_a_grass_triangle(self):
        for name in ("1ROAD_ground_0_0", "1GRASS_ground_0_0", "1GRAVEL_ground_0_0"):
            with self.subTest(mesh=name):
                hidden, remain = self.terrain_cut(name, [[2, 10, 3], [2, 10, 8], [8, 10, 8]])
                self.assertEqual([[0, 0, 1]], hidden)
                vertices, faces = remain
                old = vertices["pos"][faces]
                self.assertTrue(np.isnan(trackstitch._height_on(old, [[2.3, 3.8]])[0]))
                self.assertTrue(np.isfinite(trackstitch._height_on(old, [[3, 6]])[0]))

    def slab_cut(self, *, side_owner="next", deck_y=2.3, side_offset=0., parapet=False, collapsed=False, preview=None):
        """A slightly inclined, double-sided slab edge crossing the stitch boundary at z=4."""
        edit = stitch("join", 0, 10)
        frame = trackstitch.Frame(edit["rows"], edit["width"])
        a, b = [3., deck_y, 2.], [3., deck_y, 6.]
        bottom = [3.1, deck_y - 0.5, 6.]
        wall = np.array([a, b, bottom])
        if parapet:
            wall[2, 1] = deck_y + 0.18
        wall[:, 0] += side_offset
        meshes = []
        for name, points, triangles in [
                ("1WALL_deck_con_0", wall, [[0, 1, 2], [2, 1, 0]]),
                ("1ROAD_deck_asphalt_0", [a, b, [6., deck_y, 2.]], [[0, 0, 0] if collapsed else [0, 1, 2]])]:
            vertices = np.zeros(3, trackstitch.kn5.VERTEX)
            vertices["pos"] = points
            meshes.append({"name": name, "data": (vertices, np.array(triangles)), "center": [4, 2, 4], "radius": 6})
        owners = {meshes[0]["name"]: [side_owner] * 2, meshes[1]["name"]: ["next"]}
        with mock.patch.object(trackstitch.roadsurfaces, "_face_owners", side_effect=lambda _, name: owners[name]):
            return trackstitch._cut(__file__, {"meshes": meshes}, edit, frame, {"main"}, preview=preview)

    def test_both_sides_of_a_cut_foreign_slab_keep_their_outside_shape_and_winding(self):
        hidden, remains = self.slab_cut(side_offset=0.004)
        self.assertEqual([[0, 0, 2], [1, 0, 1]], hidden)
        vertices, faces = remains[0]
        q = vertices["pos"][faces]
        self.assertGreaterEqual(q[:, :, 2].min(), 4.)
        normals = np.cross(q[:, 1] - q[:, 0], q[:, 2] - q[:, 0])
        self.assertEqual(2, np.count_nonzero(normals[:, 1] > 0))
        self.assertEqual(2, np.count_nonzero(normals[:, 1] < 0))
        # The new boundary interpolates the old wall from 2.05 to 2.30 m; the stitch is at 2 m.
        np.testing.assert_allclose(np.unique(q[:, :, 1][q[:, :, 2] == 4]), [2.05, 2.3], atol=1e-6)

    def test_only_sides_attached_to_the_cut_deck_of_the_same_foreign_owner_are_removed(self):
        for options in [dict(parapet=True), dict(side_owner="third"), dict(side_owner="main"),
                        dict(side_owner=None), dict(side_offset=0.006), dict(deck_y=4.)]:
            with self.subTest(options=options):
                hidden, remains = self.slab_cut(**options)
                self.assertEqual([] if options.get("deck_y") else [[1, 0, 1]], hidden)
                self.assertNotIn(0, remains)

    def test_foreign_slabs_do_not_appear_in_the_terrain_preview(self):
        preview = []
        self.assertEqual(([], {}), self.slab_cut(preview=preview))
        self.assertEqual([], preview)

    def test_deck_face_already_collapsed_by_auto_stitch_cannot_claim_a_slab_side(self):
        hidden, _ = self.slab_cut(collapsed=True)
        self.assertFalse(any(i == 0 for i, _, _ in hidden))

    def test_unowned_concrete_tunnel_floor_still_has_to_be_flush(self):
        with mock.patch.object(trackstitch.roadsurfaces, "_face_owners", return_value=[None]):
            for y, expected in [(2.01, [[0, 0, 1]]), (2.2, [])]:
                with self.subTest(height=y):
                    hidden, _ = self.terrain_cut("1WALL_deck_con_0", [[2, y, -1], [2, y, 1], [5, y, 0]], "tunnel")
                    self.assertEqual(expected, hidden)

    def test_a_built_auto_stitch_and_its_remainders_are_cut_like_the_road_they_replaced(self):
        # An Auto-Stitch build's kn5 holds these meshes as source: a new Editor stitch over one replaces it.
        for name in ("1ROAD_stitch_7", "1ROAD_stitchcut_8", "nocol_stitch_paint_9", "nocol_stitch_skirt_10",
                     "nocol_stitchcut_11", "1GRASS_stitchcut_12", "1GRAVEL_stitchcut_13"):
            with self.subTest(mesh=name):
                hidden, remain = self.terrain_cut(name, [[2, 2, 3], [2, 2, 8], [8, 2, 8]], structure="")
                self.assertEqual([[0, 0, 1]], hidden)
                self.assertTrue(np.isfinite(trackstitch._height_on(remain[0]["pos"][remain[1]], [[3, 6]])[0]))

    def test_a_drafts_own_stitch_meshes_are_not_cut_by_another_stitch(self):
        edit = stitch("new", 0, 10)
        vertices = np.zeros(3, trackstitch.kn5.VERTEX)
        vertices["pos"] = [[2, 2, -1], [2, 2, 1], [5, 2, 0]]
        draft = {"name": "1ROAD_stitch_7", "copy": True, "data": (vertices, np.array([[0, 1, 2]])),
                 "center": [3, 2, 0], "radius": 5}
        frame = trackstitch.Frame(edit["rows"], edit["width"])
        self.assertEqual(([], {}), trackstitch._cut(__file__, {"meshes": [draft]}, edit, frame, {"main"}))

    def test_an_auto_stitch_surface_is_the_roads_ground_for_a_new_stitch(self):
        vertices = np.zeros(3, trackstitch.kn5.VERTEX)
        vertices["pos"] = [[0, 3, -4], [10, 3, 4], [10, 3, -4]]
        surface = {"name": "1ROAD_stitch_7", "data": (vertices, np.array([[0, 1, 2]])), "center": [5, 3, 0], "radius": 8}
        deck, floor, ground = trackstitch._tops(__file__, {"meshes": [surface]}, np.array([[-1, -5], [11, 5]]), {"main"})
        self.assertEqual((0, 0, 1), (len(deck), len(floor), len(ground)))
        self.assertEqual(3., trackstitch._height_on(ground, [[8, -2]])[0])

    def test_bridge_underpass_and_tunnel_cover_survive_but_ground_inside_the_vault_goes(self):
        def face(y):
            return [[2, y, -1], [2, y, 1], [5, y, 0]]
        roof = [[0, 8, -4], [10, 8, 0], [0, 8, 4]]
        for y, structure, vault, cut in [(0, "bridge", None, False), (12, "tunnel", None, False),
                                         (5, "tunnel", roof, True), (12, "tunnel", roof, False),
                                         (12, "", roof, False), (12, "", None, True), (12, None, None, False)]:
            with self.subTest(y=y, structure=structure, roof=bool(vault)):
                hidden, _ = self.terrain_cut("1ROAD_ground_0_0", face(y), structure, vault)
                self.assertEqual(cut, bool(hidden))

    def test_preview_highlights_only_the_overlapping_obstruction_inside_the_road(self):
        preview = []
        self.terrain_cut("1GRASS_ground_0_0", [[2, 10, 3], [2, 10, 8], [8, 10, 8]], preview=preview)
        points = np.asarray(preview).reshape(-1, 3)
        self.assertGreaterEqual(len(points), 3)
        self.assertLessEqual(points[:, 2].max(), 4)
        np.testing.assert_allclose(points[:, 1], 10)

    def test_portal_changes_level_at_the_mapped_end_in_either_click_order(self):
        net = {"segments": [{"a": [0, 0], "b": [4.25, 0], "structure": ""},
                            {"a": [4.25, 0], "b": [10, 0], "structure": "tunnel"}]}
        for ends, expected in [([0, 10], [[0, 4.25, ""], [4.25, 10, "tunnel"]]),
                               ([10, 0], [[0, 5.75, "tunnel"], [5.75, 10, ""]])]:
            frame = trackstitch.Frame([[x, 0] for x in ends], [8, 8])
            self.assertEqual(expected, trackstitch._levels(net, frame))

    def test_large_terrain_face_spans_a_dip_between_its_corners(self):
        frame = trackstitch.Frame([[0, 0], [5, 0], [10, 0]], [8] * 3)
        heights = np.repeat([[12], [2], [12]], trackstitch.COLUMNS, axis=1)
        record = [np.array([s, t, s, 10, t, 0, 1, 0, 0, 0, 0], dtype=float)
                  for s, t in [(0, -2), (0, 2), (10, 0)]]
        preview = []
        trackstitch._terrain_parts(record, frame, heights, [[0, 10, ""]], [], trackstitch._strip_planes(frame, 10), preview)
        self.assertTrue(preview, "The middle rises eight metres above the proposed road")

    def test_nearby_ranges_on_one_road_merge_but_other_roads_do_not(self):
        existing = stitch("old", 0, 10)
        self.assertTrue(trackstitch.meets(stitch("new", 11, 20), existing))
        self.assertFalse(trackstitch.meets(stitch("new", 13, 20), existing))
        self.assertFalse(trackstitch.meets(stitch("new", 8, 20, "crossing"), existing))

    def test_a_new_range_inside_an_old_one_grows_to_both_outer_ends(self):
        old = stitch("old", 0, 20)
        calls = []

        def prepare(_path, _scan, net, _width):
            calls.append(net["pins"])
            result = stitch("proposal", net["pins"][0][0], net["pins"][1][0])
            return result, {"rows": len(result["rows"])}

        def pick(_path, _scan, pins, join_near=False):
            self.assertTrue(join_near)
            return {"pins": pins}

        with mock.patch.object(trackstitch, "prepare", side_effect=prepare), mock.patch.object(builtroad, "pick", side_effect=pick):
            result, info = trackstitch.union(None, {}, {"pins": [[8, 0, 2], [12, 0, 2]]}, None, [old])
        self.assertEqual(["old"], info["replaces"])
        self.assertEqual([[0, 0], [20, 0]], result["rows"])
        self.assertEqual(2, len(calls))

    def test_surface_is_upward_collision_geometry_across_the_chosen_width(self):
        vertices, faces = trackstitch.surface_mesh(stitch("one", 0, 10))[0]
        self.assertEqual(2 * trackstitch.COLUMNS, len(vertices))
        self.assertEqual(2 * (trackstitch.COLUMNS - 1), len(faces))
        self.assertAlmostEqual(8, float(np.ptp(vertices["pos"][:, 2])))
        self.assertTrue(np.all(vertices["normal"][:, 1] > 0.99))
        self.assertLess(faces.max(), len(vertices))


if __name__ == "__main__":
    unittest.main()
