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
    def test_independent_models_cover_the_complete_pack(self):
        files = sorted((ROOT / "assets/parked-cars").glob("*.glb"))
        self.assertEqual(collections.Counter(p.stem.split("_")[0] for p in files), {"p1": 14, "p2": 14, "p3": 14})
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
        self.assertEqual(91286, triangles)


if __name__ == "__main__":
    unittest.main()
