"""German orthophoto catalogue and the tile composite. No network."""
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest import mock

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import dop_de
import imagery
import netfetch
import revisit


class CatalogueTest(unittest.TestCase):
    def test_every_state_has_a_verified_service(self):
        states = {s["state"] for s in dop_de.services()}
        self.assertEqual(len(states), 16)
        self.assertIn("Saarland", states)
        self.assertIn("Thuringia", states)

    def test_entries_name_an_https_service_and_a_credit(self):
        ids = []
        for s in dop_de.services():
            ids.append(s["id"])
            self.assertTrue(s["endpoint"].startswith("https://"), s["id"])
            self.assertIn("{bbox}", dop_de.service_url(s))
            self.assertIn("{size}", dop_de.service_url(s))
            self.assertLess(s["bounds"][0], s["bounds"][2])
            self.assertLess(s["bounds"][1], s["bounds"][3])
            self.assertTrue(s["attribution"])
            self.assertIn(s["license"], ("dl-de/by-2.0", "dl-de/zero-2.0", "CC BY 4.0", "CC BY", "HVGG §18"))
            self.assertGreater(s["resolution_m"], 0)
        self.assertEqual(len(ids), len(set(ids)))

    def test_city_states_are_tried_before_the_land_around_them(self):
        order = [s["id"] for s in dop_de.services()]
        self.assertLess(order.index("de_be"), order.index("de_bb"))
        self.assertLess(order.index("de_hh"), order.index("de_ni"))
        self.assertLess(order.index("de_hb"), order.index("de_ni"))

    def test_hamburg_asks_for_the_open_year(self):
        hh = next(s for s in dop_de.services() if s["id"] == "de_hh")
        self.assertIn("TIME=2025", dop_de.service_url(hh))
        self.assertIn("LAYERS=dop_zeitreihe_unbelaubt", dop_de.service_url(hh))


class MarkTest(unittest.TestCase):
    def test_a_line_on_the_photo_goes_and_the_tunnel_floor_and_the_gap_stay(self):
        cover = np.array([[1, 0], [1, 0]], np.uint8)
        vertices = np.array([
            [1, 4, 5], [1.2, 4, 5], [1, 4.2, 5],
            [6, 4, 5], [6.2, 4, 5], [6, 4.2, 5],
            [1, 4, 0], [1.2, 4, 0], [1, 4.2, 0],
        ], np.float64)
        triangles = np.arange(9).reshape(3, 3)
        ground = np.full((3, 3), 5.0)
        kept = dop_de.kept_marks(vertices, triangles, cover, 0, 0, 8, ground)
        self.assertEqual(kept.tolist(), [[3, 4, 5], [6, 7, 8]])

    def test_no_photo_keeps_every_line(self):
        triangles = np.array([[0, 1, 2]])
        self.assertTrue(np.array_equal(dop_de.kept_marks(np.zeros((3, 3)), triangles, None, 0, 0, 8, None), triangles))

    def test_coverage_cells_mark_a_block_only_when_most_of_it_is_photo(self):
        mask = np.zeros((4, 4), bool)
        mask[:, :2] = True
        self.assertEqual(dop_de.coverage_cells(mask, 2).tolist(), [[1, 0], [1, 0]])


class PaintTest(unittest.TestCase):
    def test_photo_replaces_only_the_covered_pixels(self):
        base = np.full((4, 4, 3), 7, np.float32)
        photo = np.zeros((4, 4, 3), np.uint8)
        photo[:, :2] = (10, 20, 30)
        photo[:, 2:] = (100, 89, 69)
        out, ids = dop_de.paint(base, photo, (100, 89, 69), {"de_sl": 8, "none": 8})
        self.assertEqual(ids, ["de_sl"])
        self.assertTrue(np.all(out[:, :2] == (10, 20, 30)))
        self.assertTrue(np.all(out[:, 2:] == 7))
        self.assertTrue(np.all(base == 7), "the drawn image is left as it was")

    def test_no_photo_keeps_the_drawn_ground(self):
        base = np.full((2, 2, 3), 3, np.uint8)
        out, ids = dop_de.paint(base, np.full_like(base, 9), (1, 2, 3), {"none": 4})
        self.assertEqual(ids, [])
        self.assertTrue(np.array_equal(out, base))

    def test_a_shape_mismatch_keeps_the_drawn_ground(self):
        base = np.zeros((2, 2, 3), np.uint8)
        out, ids = dop_de.paint(base, np.zeros((3, 3, 3), np.uint8), (0, 0, 0), {"de_sl": 1})
        self.assertEqual(ids, [])
        self.assertTrue(np.array_equal(out, base))


class CoverTest(unittest.TestCase):
    def test_a_failed_download_keeps_the_image_and_writes_no_credit(self):
        base = np.full((2, 2, 3), 4, np.uint8)
        with tempfile.TemporaryDirectory() as folder:
            side = os.path.join(folder, "ground.jpg.aerial.json")

            def boom(*_a, **_k):
                raise imagery.ImageryError("down")

            out = dop_de.cover(base, None, 0, 0, 256, folder, side, render=boom)
            self.assertIs(out, base)
            self.assertFalse(os.path.exists(side))
            self.assertFalse(os.path.exists(dop_de.coverage_path(side)))

    def test_a_photo_is_baked_and_its_source_is_recorded(self):
        base = np.full((2, 2, 3), 4, np.float32)
        photo = np.zeros((2, 2, 3), np.uint8)
        photo[0] = (9, 8, 7)
        with tempfile.TemporaryDirectory() as folder:
            side = os.path.join(folder, "ground.jpg.aerial.json")

            def ok(*_a, **_k):
                return photo, {"de_by": 2, "none": 2}, (0, 0, 0)

            out = dop_de.cover(base, None, 0, 0, 256, folder, side, render=ok)
            self.assertTrue(np.all(out[0] == (9, 8, 7)))
            self.assertTrue(np.all(out[1] == 4))
            with open(side, encoding="utf-8") as f:
                self.assertEqual(json.load(f)["sources"], ["de_by"])
            grid = np.load(dop_de.coverage_path(side))
            self.assertEqual(grid.shape, (2, 2))
            self.assertEqual(int(grid[0, 0]), 1)
            self.assertEqual(int(grid[1, 0]), 0)
            self.assertIn("Bayern", dop_de.credit_line(folder))

    def test_two_bremen_tiles_share_one_credit(self):
        with tempfile.TemporaryDirectory() as folder:
            for name, src in (("a.aerial.json", "de_hb"), ("b.aerial.json", "de_hbh")):
                with open(os.path.join(folder, name), "w", encoding="utf-8") as f:
                    json.dump({"sources": [src]}, f)
            self.assertEqual(dop_de.credits(folder), [dop_de._by_id()["de_hb"]["attribution"]])

    def test_a_quiet_fetch_does_not_mark_the_build(self):
        fetcher = dop_de._QuietFetcher()
        before = revisit.faults()

        def fail(self, url, *, kind="demand", headers=None, lane=None):
            raise netfetch.FetchError("orthophoto down")

        with mock.patch.object(netfetch.Fetcher, "get", fail):
            with self.assertRaises(netfetch.FetchError):
                fetcher.get("https://geoportal.saarland.de/freewms/dop2020")
        self.assertEqual(revisit.faults(), before)
