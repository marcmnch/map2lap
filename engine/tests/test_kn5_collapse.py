"""Collapsed faces keep every streamed mesh's number, face order and vertices, so face-indexed build facts stay valid."""
from pathlib import Path
import sys
import tempfile
import unittest

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "src"))
from track import kn5

IDENTITY = (1., 0, 0, 0, 0, 1., 0, 0, 0, 0, 1., 0, 0, 0, 0, 1.)


def mesh(name, positions, indices):
    """A visible mesh node over positions. Pure."""
    vertices = np.zeros(len(positions), kn5.VERTEX)
    vertices["pos"] = positions
    vertices["normal"] = (0, 1, 0)
    return kn5.Node(2, name, 1, visible=1, vertices=vertices, indices=np.asarray(indices, "<u2"),
                    bs_center=(0, 0, 0), bs_radius=10)


class CollapseTest(unittest.TestCase):
    def test_collapsed_faces_keep_meshes_numbers_and_vertices_and_added_meshes_follow(self):
        with tempfile.TemporaryDirectory() as temporary:
            source, target = (Path(temporary, name + ".kn5") for name in ("source", "target"))
            deck = mesh("1ROAD_deck_asphalt_0_0", [(0, 1, 0), (2, 1, 0), (0, 1, -2), (2, 1, -2)], [0, 2, 1, 1, 2, 3])
            ground = mesh("1GRASS_ground_0_0", [(5, 0, 0), (6, 0, 0), (5, 0, -1)], [0, 2, 1])
            material = kn5.Material("asphalt", "ksPerPixel", 0, 0, 0, [], [])
            kn5.write(source, [], [material], kn5.Node(1, "map2lap", 1, matrix=IDENTITY, children=[deck, ground]))
            scan = kn5.scan(source)
            vertices = np.zeros(3, kn5.VERTEX)
            vertices["pos"] = [(0, 1.1, 0), (2, 1.1, 0), (0, 1.1, -2)]
            added = {**scan["meshes"][0], "name": "1ROAD_stitch_2", "data": (vertices, np.array([[0, 2, 1]], "<u2")),
                     "vertices": 3, "indices": 3, "center": [1, 1.1, -1], "radius": 2}

            moved = kn5.without_faces(source, target, {0: np.array([False, True]), 1: np.array([True])},
                                      added=[added], collapse=True)

            self.assertEqual({0: 0, 1: 1, 2: 2}, moved)
            nodes = kn5.read(target)["root"].children
            self.assertEqual(["1ROAD_deck_asphalt_0_0", "1GRASS_ground_0_0", "1ROAD_stitch_2"], [n.name for n in nodes])
            self.assertEqual(deck.vertices.tobytes(), nodes[0].vertices.tobytes())
            self.assertEqual([0, 2, 1, 1, 1, 1], nodes[0].indices.tolist())
            self.assertEqual(ground.vertices.tobytes(), nodes[1].vertices.tobytes())
            self.assertEqual([0, 0, 0], nodes[1].indices.tolist())
            self.assertEqual([0, 2, 1], nodes[2].indices.tolist())


if __name__ == "__main__":
    unittest.main()
