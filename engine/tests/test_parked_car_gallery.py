"""A parked car's detailed artwork is shared, with separate physical geometry for each spot."""
from pathlib import Path
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT / "tools"), str(ROOT / "src"), str(ROOT / "engine")]


class ParkedCarGalleryTest(unittest.TestCase):
    def test_two_instances_keep_one_visual_file_and_two_matching_collision_meshes(self):
        import parked_car_gallery as gallery
        from track import kn5
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp)
            places = [("p2_m8_a", -7., 4., 1), ("p2_m8_a", 8., 4., -1)]
            root = gallery.scenery(path, places, "pooled")
            self.assertEqual(["models.kn5"], [p.name for p in (path / "extension/cars").glob("*.kn5")])
            self.assertEqual(2, len(root.children))
            for node, (_, x, z, _) in zip(root.children, places):
                self.assertTrue(node.name.startswith("1WALL_"))
                self.assertFalse(node.renderable)
                self.assertAlmostEqual(node.bs_center[0], x, places=4)
                self.assertAlmostEqual(node.bs_center[2], z, places=4)
            visual = kn5.scan(path / "extension/cars/models.kn5")
            self.assertTrue(all(m["renderable"] for m in visual["meshes"]))
            self.assertEqual(2206, sum(m["indices"] // 3 for m in visual["meshes"]))
            script = (path / "extension/parked_cars.lua").read_text()
            self.assertIn("loadKN5", script)
            self.assertIn("ProbablyNotG", (path / "extension/cars/LICENSE.txt").read_text())


if __name__ == "__main__":
    unittest.main()
