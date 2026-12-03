"""Height tools keep a physical structure end and its differently tessellated approach together."""
import sys
import unittest
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "src"))
import generator
from app import trackheights
from track import editorinfo, kn5
from test_trackheights import Base, mesh, raster


def strip(name, xs, zs, height):
    """KN5 mesh on an x/z grid, with an inclined end line. Pure."""
    p = [(x + z / 4, height, z) for x in xs for z in zs]
    a = (np.arange(len(xs) - 1)[:, None] * len(zs) + np.arange(len(zs) - 1)).ravel()
    b = a + len(zs)
    return mesh(name, 0, p, np.r_[np.c_[a, a+1, b], np.c_[b, a+1, b+1]].ravel())


class JointTest(Base):
    def test_strip_and_mark_follow_the_broken_line_of_the_deck_but_lower_road_stays(self):
        self.check_joint([-3, -1.5, 0, 1.5, 3])

    def test_coarser_approach_shares_a_representable_profile_with_the_deck(self):
        self.check_joint([-3, -1.5, 1.5, 3])

    def test_tunnel_approach_uses_both_legs_of_the_actual_floor_edge(self):
        self.check_joint([-3, -1.5, 0, 1.5, 3], tunnel=True)

    def check_joint(self, zs, tunnel=False):
        from app import roadjoints
        deck = strip("1ROAD_deck_asphalt_0_0", [0, 3], [-3, 0, 3], 10)
        band = strip("1ROAD_ground_0_0_1", [-.5, 0], zs, 10)
        approach = strip("1ROAD_ground_0_0", [-4, -2, -.5], zs, 10)
        lower = strip("1ROAD_ground_0_0_2", [-.5, 0], zs, 9.51)
        mark = strip("nocol_road_paint_0_0", [-.5, 0, 3], [1.4, 1.5], 10.02)
        other_mark = strip("nocol_road_paint_0_0_1", [-.5, 0], [1.4, 1.5], 10.02)
        def middle(z):
            return (1 - abs(z)/3) * .5 if tunnel else 0.
        for node in (deck, band, approach, lower, mark, other_mark):
            p = node.vertices["pos"]
            p[:, 0] += middle(p[:, 2])
        self.write(deck, band, approach, lower, mark, other_mark)
        part = Path(self.dir) / "t_0_0.obj"
        paint = editorinfo.Paint(str(part), 0, 0, 4)
        row = [[-.75, 3, 10], [.75, -3, 10]]
        chunk = {"fid": "span", "ground_ends": [True, False], "end_rows": [row, None],
                 "n": [[0, 0, 10], [3, 0, 10]], "deck": True}
        if tunnel:
            floor_row = [row[0], [.5, 0, 10], row[1]]
            chunk.update(tunnel=True, floor_rows=[floor_row, floor_row])
        paint.data["build"] = {"editor": {"chunks": [chunk]}, "source_ownership": {
            deck.name: [["span", 4]], mark.name: [["before", 2], ["span", 2]], other_mark.name: [["crossing", 2]]}}
        paint.finish()
        editorinfo.install(self.path, [part])
        scan = kn5.scan(self.path)
        net = {"segments": [{"road": "span", "structure": "bridge", "a": [0, 0], "b": [3, 0], "width": 6},
                            {"road": "before", "structure": "", "a": [-12, 0], "b": [0, 0], "width": 6}]}
        # A nonlinear correction as in Smooth road. The deck draws a chord between its three knots.
        def height(xy):
            change = .1 * (xy[:, 1] / 3) ** 2 + .05 * xy[:, 1]
            return change * np.clip(1 + (xy[:, 0] - xy[:, 1]/4 - middle(xy[:, 1]))/2, 0, 1)
        op = raster(x=-8, z=-8, nx=10, nz=9, peak=0)
        op["mesh_offsets"] = {"0": [[i, round(float(h)*1000), 0, 0]
                                    for i,h in enumerate(height(deck.vertices["pos"][:, [0, 2]]))]}
        if tunnel:
            net["segments"][0]["structure"] = "tunnel"
        # A stitch or face deletion can have removed the source deck at this end.
        hidden = {**op, "mesh_offsets": op["mesh_offsets"].copy()}
        roadjoints.join(self.path, scan, net, hidden, height, gone={0: np.ones(4, bool)})
        self.assertNotIn("joint_support", hidden)
        self.assertEqual(op["mesh_offsets"], hidden["mesh_offsets"])
        roadjoints.join(self.path, scan, net, op, height)
        self.assertIsNone(trackheights.problem(op))
        saved, _ = self.apply([op])
        deck_y = saved[deck.name].vertices["pos"][:3, 1] - 10
        expected_deck = [-.05, 0, .25] if 0 in zs else [-.05, .1, .25]
        np.testing.assert_allclose(deck_y, expected_deck, atol=.001)
        for node in (band, approach, mark):
            p = node.vertices["pos"]
            from_row = p[:, 0] - p[:, 2]/4 - middle(p[:, 2])
            seam = np.abs(from_row) < 1e-5
            expected = np.interp(p[:, 2], [-3, 0, 3], deck_y)
            dy = saved[node.name].vertices["pos"][:, 1] - p[:, 1]
            np.testing.assert_allclose(dy[seam], expected[seam], atol=.001)
            held = from_row <= -2.
            np.testing.assert_allclose(dy[held], 0, atol=.001)
            self.assertGreater(np.max(dy), .05)
        np.testing.assert_equal(saved[lower.name].vertices["pos"], lower.vertices["pos"])
        np.testing.assert_equal(saved[other_mark.name].vertices["pos"], other_mark.vertices["pos"])
        # The deck half of a road marking used to follow the masked terrain below it.
        deck_back = saved[deck.name].vertices["pos"][-3:, 1] - 10
        expected = 10.02 + np.interp([1.4, 1.5], [-3, 0, 3], deck_back)
        np.testing.assert_allclose(saved[mark.name].vertices["pos"][-2:, 1], expected, atol=.001)
        # A kerb or a stitch added after the height edit still rides the finished road, with its own profile.
        follower = strip("1KERB_racing_7", [-.5, 0], [1.4, 1.5], 10.15)
        follower.vertices["pos"][:, 0] += middle(follower.vertices["pos"][:, 2])
        for name in ("1KERB_racing_7", "1ROAD_stitch_7"):
            added = {**scan["meshes"][4], "name": name, "road_ids": ["before"], "copy": True,
                     "data": (follower.vertices, follower.indices.reshape(-1, 3))}
            extended = {**scan, "meshes": [*scan["meshes"], added]}
            moved = trackheights.moved(self.path, extended, {}, [op])
            self.assertIn(len(scan["meshes"]), moved.vertices)
            added_y = moved.vertices[len(scan["meshes"])]["pos"][:, 1]
            np.testing.assert_allclose(added_y, saved[mark.name].vertices["pos"][:4, 1]+.13, atol=.001)
        # A plain elevation stroke at the same end must still refuse the deck.
        with self.assertRaises(trackheights.InTheWay):
            self.apply([trackheights.brush([[0, 0, 0]], 2, 1., 300, 0, "brush")])


if __name__ == "__main__":
    unittest.main()
