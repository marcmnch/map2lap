"""Editor facts survive the build's mesh merging; the painted RGB and physics stay unchanged."""
import io
import json
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest import mock
from types import SimpleNamespace

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "src"))
import generator  # noqa: E402,F401
import roads  # noqa: E402
from scenery import ground  # noqa: E402
from track import editorinfo, make_obj, objectlist  # noqa: E402
from buildings.build import _listed  # noqa: E402


class BuildFactsTest(unittest.TestCase):
    def test_asphalt_stops_at_oblique_structure_row_and_preserves_crossing_road(self):
        # Pixel and ENU northing run in opposite directions. The deck starts on
        # x = 16 + (pixel_y - 12)/2 and the final approach leg is only one pixel.
        row = [[14., 24., 2.], [18., 16., 3.]]
        deck = {"fid": "bridge", "n": [[16., 20., 2.5], [24., 24., 3.]],
                "ground_ends": [True, False], "end_rows": [row, None]}
        segs = np.array([[2,12,15,12], [15,12,16,12], [19,0,19,32]], np.float64)
        widths = np.array([4., 4., 0.9])
        rings = [("approach", 2), ("lower road", 1)]
        from scenery import roadpaint
        cuts = roadpaint.terminal_cuts(segs, widths, rings, roadpaint.end_rows([deck]), 0., 32., 1.)
        alpha = roadpaint.mask(32, segs, widths, cuts)
        self.assertEqual(0, alpha[10, 16])  # behind the slanted row, inside both approach caps
        self.assertEqual(255, alpha[14, 16])  # road extends to the row on the other side
        self.assertGreater(alpha[11, 19], 0)  # separate road in the same asphalt layer
        self.assertEqual(255, alpha[12, 1])   # ordinary round end at the far end

    def test_repeated_endpoint_and_neighbour_tile_keep_the_same_portal_edge(self):
        from scenery import roadpaint
        row = [[32., 12., 0.], [32., 20., 0.]]
        deck = {"fid": "tube", "tunnel": True, "n": [[32., 16., 0.], [40., 16., 0.]],
                "ground_ends": [True, False], "end_rows": [row, None]}
        for tile_x, expected in ((0, 255), (32, 0)):
            segs = np.array([[16, 16, 32, 16], [32, 16, 32, 16]], np.float64) - [tile_x, 0, tile_x, 0]
            widths = np.array([4., 4.])
            cuts = roadpaint.terminal_cuts(segs, widths, [("approach", 2)], roadpaint.end_rows([deck]),
                                           tile_x, 32., 1.)
            alpha = roadpaint.mask(32, segs, widths, cuts)
            self.assertEqual(expected, alpha[16, 31 if tile_x == 0 else 0])

    def test_asphalt_stops_at_a_shared_bore_row_its_seam_made_lopsided(self):
        # Grafenstein's A2 at 900 m: the seam moved the inner corner 1.4 m, the row's middle 0.7 m off the road's end;
        # unclipped, the approach's round end painted a half disc of asphalt onto the hill over the portal
        from scenery import roadpaint
        deck = {"fid": "tube", "tunnel": True, "n": [[24., 16., 0.], [32., 16., 0.]],
                "ground_ends": [True, False], "end_rows": [[[24., 12., 0.], [24., 21.4, 0.]], None]}
        segs = np.array([[8, 16, 24, 16]], np.float64)
        widths = np.array([4.])
        cuts = roadpaint.terminal_cuts(segs, widths, [("approach", 1)], roadpaint.end_rows([deck]), 0., 32., 1.)
        alpha = roadpaint.mask(32, segs, widths, cuts)
        self.assertEqual(0, alpha[16, 26])      # over the portal, inside the round end
        self.assertEqual(255, alpha[16, 22])

    def test_extended_portal_only_clips_the_ground_piece_that_reaches_its_row(self):
        from scenery import roadpaint
        deck = {"fid": "tube", "tunnel": True, "n": [[12., 16., 0.], [20., 16., 0.]],
                "ground_ends": [True, False], "end_rows": [[[12., 12., 0.], [12., 20., 0.]], None]}
        # The same mapped road emerges after a short tunnel, then continues on the ground.
        segs = np.array([[0,16,14,16], [20,16,27,16]], np.float64)
        widths = np.array([3., 3.])
        cuts = roadpaint.terminal_cuts(segs, widths, [("tube", 1), ("tube", 1)],
                                       roadpaint.end_rows([deck]), 0., 32., 1.)
        alpha = roadpaint.mask(32, segs, widths, cuts)
        self.assertEqual(0, alpha[16, 13])
        self.assertEqual(255, alpha[16, 24])

    def test_bridge_concrete_ids_follow_both_collision_faces_and_numeric_tile(self):
        with tempfile.TemporaryDirectory() as folder:
            part = str(Path(folder) / "t_-1_0.obj")
            obj = make_obj.Obj(part)
            points = np.array([[0., 0., 0.], [1., 0., 0.], [0., 1., 0.],
                               [2., 0., 0.], [3., 0., 0.], [2., 1., 0.]])
            faces = np.array([[0, 1, 2], [3, 4, 5]])
            name = "1WALL_deck_con_02_0_-1_0"
            obj.add(name, "con_02_0", points, np.zeros((6, 2)), faces,
                    source_ids=np.array(["bridge-a", "bridge-b"]))
            obj.close()
            self.assertEqual([["bridge-a", 1], ["bridge-b", 1], ["bridge-a", 1], ["bridge-b", 1]],
                             obj.source_ownership[name])
            archive = Path(folder) / "data" / "map2lap_editor"
            archive.mkdir(parents=True)
            with zipfile.ZipFile(archive / "-1_0.zip", "w") as z:
                z.writestr("tile.json", json.dumps({"schema": editorinfo.SCHEMA, "size": 8,
                           "build": {"source_ownership": obj.source_ownership}}))
            np.testing.assert_array_equal(["bridge-a", "bridge-b", "bridge-a", "bridge-b"],
                                          editorinfo.surface_face_owners(str(Path(folder) / "track.kn5"), name))
            self.assertEqual(obj.source_ownership,
                             editorinfo.source_ownership(str(Path(folder) / "track.kn5"), ["-1_0"]))

    def test_a_bridges_render_only_underside_keeps_its_road_ids(self):
        # Bend road asks every deck-kind mesh for its road IDs; a bridge's nocol_deck_concrete underside has them recorded.
        with tempfile.TemporaryDirectory() as folder:
            name = "nocol_deck_concrete_-1_0"
            archive = Path(folder) / "data" / "map2lap_editor"
            archive.mkdir(parents=True)
            with zipfile.ZipFile(archive / "-1_0.zip", "w") as z:
                z.writestr("tile.json", json.dumps({"schema": editorinfo.SCHEMA, "size": 8,
                           "build": {"source_ownership": {name: [["bridge-a", 2], ["bridge-b", 1]]}}}))
            np.testing.assert_array_equal(["bridge-a", "bridge-a", "bridge-b"],
                                          editorinfo.surface_face_owners(str(Path(folder) / "track.kn5"), name))

    def test_generated_building_dimensions_and_footprint_are_kept(self):
        spec = SimpleNamespace(ring=np.array([[0, 0], [4, 0], [4, 6], [0, 6]]), cls="house", height=9.0, roof="hipped", floors=3)
        item = _listed(7, (spec, 12.0, 12.0), 0, [])
        self.assertEqual(9.0, item["details"]["parameters"]["height"])
        self.assertEqual(spec.ring.tolist(), item["details"]["footprint"])

    def test_mesh_output_keeps_road_and_marking_descriptions(self):
        with tempfile.TemporaryDirectory() as folder:
            chunks = [{"fid": "source-road", "n": [[0, 0, 0], [20, 0, 0]], "w": 7.0, "m": "asphalt"}]
            with mock.patch("roadmesh.write"), mock.patch("roads.build.sound_boxes", return_value=[]):
                roads.write_tile(folder, "", 1, 0, 0, chunks, road_mesh=object())
            data = json.loads((Path(folder) / "roads_1_0_0.json").read_text())
            self.assertEqual([], data["chunks"])  # existing game-facing output stays as it was
            self.assertEqual(chunks, data["editor"]["chunks"])

    def test_original_asset_parameters_survive_the_kn5_object_list(self):
        listed = objectlist.TileList()
        row = [0, 5, 7, 2, 35, 1.2, 0.8, 2.0]
        mesh = (np.array([[5, 7, 2], [6, 7, 2], [5, 8, 2]]), np.zeros((3, 2)), np.array([[0, 1, 2]]))
        make_obj._props_listed(listed, ["bench"], [row], [(0, 0, 0, 0)], mesh, None, None, {})
        with tempfile.TemporaryDirectory() as folder:
            part = str(Path(folder) / "t_0_0.obj")
            listed.note("nocol_props_0_0", [0])
            listed.save(part)
            entry = objectlist.chunk_objects(part, {"nocol_props_0_0": [(2, 1)]})["t_0_0"]
        self.assertEqual("bench", entry["details"][0]["asset"])
        self.assertEqual(row[4:], entry["details"][0]["parameters"])

    def test_paint_capture_reuses_the_actual_road_mask_without_changing_rgb(self):
        with tempfile.TemporaryDirectory() as folder:
            paint = editorinfo.Paint(str(Path(folder) / "t_0_0.obj"), 0, 0, 8)
            paint.base(["gc_meadow"], np.zeros((8, 8), np.uint8))
            img = np.full((8, 8, 3), 60.0, np.float32)
            segs, widths = np.array([[0, 4, 8, 4]], np.float64), np.array([1.0])
            look = np.array([list(ground.ROAD_LOOKS).index("main")], np.uint8)
            wx, wy = np.meshgrid(np.arange(8), np.arange(8))
            with mock.patch.object(ground, "TEX_PX", 8), mock.patch.object(ground, "_texture", return_value=np.full((4, 4, 3), 100, np.uint8)):
                expected = img.copy()
                ground._paint_looks(expected, segs, widths, look, wx, wy, 1.0, folder, False)
                ground._paint_looks(img, segs, widths, look, wx, wy, 1.0, folder, False, paint=paint)
            paint.finish()
            np.testing.assert_array_equal(expected, img)
            with zipfile.ZipFile(paint.path) as z:
                data = json.loads(z.read("tile.json"))
                self.assertEqual("road_asphalt", data["layers"][0]["material"])
                self.assertEqual(4.0, data["layers"][0]["repeat"])
                self.assertGreater(len(z.read(data["layers"][0]["mask"])), 0)


if __name__ == "__main__":
    unittest.main()
