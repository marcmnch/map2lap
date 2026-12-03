"""The shipped car pack has self-contained, grounded models with their original attribution."""
import collections
from pathlib import Path
import sys
import unittest

import numpy as np

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT / "src"), str(ROOT / "engine")]
from app import modeldata


class ParkedCarPackTest(unittest.TestCase):
    def test_paint_changes_only_the_body_material_and_retains_shared_geometry(self):
        from app import builtinobjects
        from scenery import parkedcars
        for key, slot in parkedcars.BODY_MATERIAL.items():
            with self.subTest(model=key):
                _, raw = builtinobjects.vehicle(key)
                meta, painted = builtinobjects.vehicle(key, "Blue")
                before, geometry = modeldata._chunks(raw)
                after, painted_geometry = modeldata._chunks(painted)
                self.assertEqual(geometry, painted_geometry)
                self.assertIn("Blue", meta["name"])
                self.assertEqual([slot], [m["name"] for m, n in zip(before["materials"], after["materials"], strict=True) if m != n])
                self.assertEqual(before["meshes"], after["meshes"])
        self.assertEqual({key[:-2] for key in parkedcars.KEYS}, {key[:-2] for key in parkedcars.BODY_MATERIAL})

    def test_weighted_paint_stays_with_each_stall_across_rebuilds(self):
        from scenery import parkedcars
        spots = [[i * 3.2, 5, 0, 0] for i in range(500)]
        def generated(rows):
            placements = []
            parkedcars.build(rows, None, [1.] * len(rows), placements)
            return {p["at"][0]: (p["key"], p["paint"]) for p in placements}
        choices = generated(spots)
        self.assertEqual(choices, generated(spots[::-1]))
        counts = collections.Counter(paint for _, paint in choices.values())
        self.assertEqual(collections.Counter(parkedcars.PAINT_DRAW),
                         {"White": 15, "Black": 15, "Gray": 15, "Silver": 10, "Blue": 14,
                          "Red": 8, "Green": 8, "Gold": 7, "Beige": 4, None: 4})
        self.assertGreaterEqual(len(counts), 8)

    def test_shipped_models_match_the_parking_catalogue_without_the_pacific(self):
        from scenery import parkedcars
        files = sorted((ROOT / "assets/parked-cars").glob("*.glb"))
        self.assertTrue({"p3_the_pacific_a", "p3_the_pacific_b"}.isdisjoint(parkedcars.KEYS))
        self.assertEqual({p.stem for p in files}, set(parkedcars.KEYS))
        self.assertEqual(collections.Counter(p.stem.split("_")[0] for p in files), {"p1": 14, "p2": 14, "p3": 12})
        triangles = 0
        for path in files:
            with self.subTest(model=path.stem):
                model = modeldata.load(path.read_bytes())
                low, high = np.asarray(model.bounds)
                # +Z is the nose; origin midway between the extremities at tyre contact height.
                np.testing.assert_allclose([low[0] + high[0], low[1], low[2] + high[2]], 0, atol=1e-5)
                self.assertGreater(high[2] - low[2], high[0] - low[0])
                self.assertTrue(model.materials)
                credit = model.document["asset"]["extras"]
                self.assertIn("CC-BY-4.0", credit["license"])
                self.assertIn("ProbablyNotG", credit["author"])
                self.assertIn("source", credit)
                triangles += sum(len(part.indices) for part in model.primitives)
        self.assertEqual(87298, triangles)


if __name__ == "__main__":
    unittest.main()
