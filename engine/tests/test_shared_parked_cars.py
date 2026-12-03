"""Automatic and library cars keep one model and the same contact plane in AC and the Editor."""
from pathlib import Path
import sys
import unittest

import numpy as np

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT / "engine"), str(ROOT / "src")]


class SharedParkedCarsTest(unittest.TestCase):
    def test_each_car_is_rigid_on_the_crossfall_and_faces_its_mapped_heading(self):
        from scenery import parkedcars
        spots = [[10, 5, 0, 0], [15, 5, 0, 90]]
        ground = lambda x, y: 1 + .21 * x - .13 * y
        placed = []
        points, _, triangles = parkedcars.build(spots, ground, [1, 1], placed)
        self.assertEqual(2, len(placed))
        self.assertEqual(24, len(triangles))
        for i, car in enumerate(placed):
            basis = np.array(car["basis"]).reshape(3, 3)
            np.testing.assert_allclose(basis.T @ basis, np.eye(3), atol=1e-6)
            self.assertGreater(np.linalg.det(basis), .999)
            nose = basis[:, 2]
            self.assertAlmostEqual(0, nose[2 if i == 0 else 0], places=6)
            self.assertGreater(nose[0] if i == 0 else -nose[2], .95)
            foot = car["at"]
            self.assertLess(abs(foot[1] - ground(foot[0], -foot[2])), .05)
            bottom = points[i * 8:i * 8 + 4]
            np.testing.assert_allclose(bottom[:, 2], ground(bottom[:, 0], bottom[:, 1]), atol=.002)

    def test_parking_uses_finished_tile_faces_and_falls_back_beyond_the_tile_edge(self):
        from track import buildscenery
        points = np.array([[0, 0, 3], [10, 0, 4], [0, 10, 3]])
        sample = buildscenery.parking_ground(points, {"1ROAD": np.array([[0, 1, 2]])}, lambda x, y: x * 0 + 1.)
        np.testing.assert_allclose(sample(np.array([2., 12.]), np.array([3., 2.])), [3.2, 1.])


if __name__ == "__main__":
    unittest.main()
