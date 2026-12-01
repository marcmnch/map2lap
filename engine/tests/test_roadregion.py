"""Smooth road selects a variable-width, connected road network, including a Y, without using the main route."""
import sys
import tempfile
import json
import threading
import urllib.request
from http.server import ThreadingHTTPServer
import unittest
from pathlib import Path
from unittest import mock

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "src"))
from app import roadregion, roadnet, trackheights, trackband
from track import editorinfo, kn5, surfaceindex


def road(id, points, width=8, layer="0"):
    return {"id": id, "layer": "roads", "tags": {"layer": layer}, "spec": {"width": width, "kind": "paved"}, "geometry": [points]}


class NetworkTest(unittest.TestCase):
    def test_four_pins_form_one_y_with_three_terminal_arms(self):
        roads = [road("stem", [[0, -80], [0, 0]], 8), road("up", [[0, 0], [80, 60]], 12), road("down", [[0, 0], [80, -60]], 5)]
        result = roadregion.network(roads, [[0, 0], [0, -60], [60, 45], [60, -45]])
        self.assertEqual(3, len(result["lines"]))
        self.assertEqual(3, len(result["terminals"]))
        self.assertEqual(1, len(result["junctions"]))
        np.testing.assert_allclose(result["junctions"][0], [0, 0])
        self.assertEqual({5, 8, 12}, {segment["width"] for segment in result["segments"]})
        self.assertLess(result["length"], 220)

    def test_side_road_can_be_chosen_without_the_main_route(self):
        roads = [road("main", [[-100, 0], [0, 0], [100, 0]]), road("side", [[0, 0], [0, 100]])]
        result = roadregion.network(roads, [[-70, 0], [0, 70]])
        self.assertTrue(any(segment["road"] == "side" for segment in result["segments"]))
        self.assertFalse(any(np.max(np.asarray(line)[:, 0]) > 1 for line in result["lines"]))

    def test_crossing_roads_on_different_levels_do_not_connect(self):
        roads = [road("lower", [[-100, 0], [0, 0], [100, 0]]), road("upper", [[0, -100], [0, 0], [0, 100]], layer="1")]
        with self.assertRaisesRegex(ValueError, "connected"):
            roadregion.network(roads, [[-60, 0], [0, 60]])

    def test_bridge_and_tunnel_endpoints_join_their_approaches(self):
        for kind, level in (("bridge", "1"), ("tunnel", "-1")):
            with self.subTest(kind=kind):
                span = road("span", [[40, 0], [80, 0]], layer=level)
                span["tags"][kind] = "yes"
                roads = [road("before", [[0, 0], [40, 0]]), span, road("after", [[80, 0], [120, 0]])]
                net = roadregion.network(roads, [[10, 0], [110, 0]])
                self.assertAlmostEqual(100, net["length"])
                self.assertEqual({"before", "span", "after"}, {e["road"] for e in net["segments"]})
                self.assertEqual(kind, next(e for e in net["segments"] if e["road"] == "span")["structure"])

    def test_crossing_at_a_structure_interior_is_not_an_approach(self):
        span = road("span", [[0, -80], [0, 0], [0, 80]], layer="1")
        span["tags"]["bridge"] = "yes"
        roads = [span, road("below", [[-80, 0], [0, 0]])]
        with self.assertRaisesRegex(ValueError, "connected"):
            roadregion.network(roads, [[0, 60], [-60, 0]])

    def test_a_bridge_range_inside_one_overture_road_keeps_its_approaches(self):
        feature = road('long', [[0, 0], [120, 0]])
        feature['level_ranges'] = [[.25, .75, 'bridge']]
        net = roadregion.network([feature], [[10, 0], [110, 0]])
        self.assertAlmostEqual(net['length'], 100)
        self.assertEqual({'', 'bridge'}, {e['structure'] for e in net['segments']})
        bridge = [e for e in net['segments'] if e['structure']]
        self.assertAlmostEqual(sum(np.linalg.norm(np.array(e['b']) - e['a']) for e in bridge), 60)

    def test_a_tunnel_opening_straight_onto_a_bridge_joins_it(self):
        """No ground lies between a portal and a bridge in a gorge (Guillaumes-Daluis): the two structure ends are one map point."""
        one = road("gorge", [[0, 0], [120, 0]])
        one["level_ranges"] = [[.25, .5, "tunnel"], [.5, .75, "bridge"]]
        tunnel, bridge = road("tunnel", [[0, 0], [60, 0]]), road("bridge", [[60, 0], [120, 0]])
        tunnel["tags"]["tunnel"] = bridge["tags"]["bridge"] = "yes"
        for name, roads, points in (("one road", [one], [[10, 0], [110, 0]]), ("two roads", [tunnel, bridge], [[10, 0], [110, 0]]),
                                    ("a side road there", [tunnel, bridge, road("side", [[60, 0], [60, 60]])], [[10, 0], [110, 0], [60, 50]])):
            with self.subTest(name):
                net = roadregion.network(roads, points)
                self.assertAlmostEqual(len(points) * 50, net["length"])
                self.assertTrue({"tunnel", "bridge"} <= {e["structure"] for e in net["segments"]})

    def test_a_tunnel_ending_under_a_bridge_interior_stays_apart(self):
        tunnel, over = road("tunnel", [[0, 0], [60, 0]]), road("over", [[60, -80], [60, 0], [60, 80]])
        tunnel["tags"]["tunnel"] = over["tags"]["bridge"] = "yes"
        with self.assertRaisesRegex(ValueError, "connected"):
            roadregion.network([tunnel, over], [[10, 0], [60, 60]])

    def test_a_pin_in_the_middle_of_a_road_clips_the_selected_segment(self):
        result = roadregion.network([road("long", [[-200, 0], [200, 0]])], [[-40, 0], [50, 0]])
        self.assertAlmostEqual(90, result["length"])
        self.assertEqual(2, len(result["terminals"]))
        np.testing.assert_allclose(sorted(result["terminals"]), [[-40, 0], [50, 0]])

    def test_footprint_uses_the_painted_shape_and_stops_at_the_terminal(self):
        result = roadregion.network([road("long", [[0, 0], [100, 0]], 14)], [[20, 0], [80, 0]])
        x, z = np.meshgrid(np.arange(0, 102, 2), np.arange(-16, 18, 2))
        # A varying road width and an unpainted island within it.
        painted = np.abs(z) < (3 + x / 25)
        painted[(x == 50) & (z == 0)] = False
        selected = roadregion.footprint(result, x, z, painted)
        np.testing.assert_array_equal(selected, painted & (x >= 20) & (x <= 80))

    def test_a_close_parallel_leg_of_the_same_hairpin_is_outside_the_mask(self):
        net = roadregion.network([road("hairpin", [[0, 0], [100, 0], [100, 6], [0, 6]], 4)], [[20, 0], [80, 0]])
        x, z = np.meshgrid(np.arange(0, 102, 2), np.arange(-6, 14, 2))
        painted = (np.abs(z) <= 2) | (np.abs(z - 6) <= 2)
        selected = roadregion.footprint(net, x, z, painted)
        np.testing.assert_array_equal(selected, painted & (z <= 2) & (x >= 20) & (x <= 80))


class SurfaceTest(unittest.TestCase):
    def test_free_smooth_claims_its_strip_across_an_unselected_road(self):
        grid = np.full((9, 11), 100.0)
        line = np.array([[0.0, 0.0], [20.0, 0.0]])
        held = np.zeros(grid.shape, bool)
        held[5, 5] = held[8, 5] = True  # Another road owns one point inside and one beyond the chosen strip.
        free, free_held, inside = roadnet._strip_owns(grid, 0, -4, [line], 4, held)
        self.assertTrue(free[0][5, 5], "Free mode takes the entire chosen strip")
        self.assertTrue(inside[5, 5])
        self.assertFalse(free_held[5, 5])
        self.assertFalse(free[0][8, 5], "the strip stops at its width")
        self.assertTrue(free_held[8, 5], "another road still holds its ground beyond the strip")

    def test_three_arms_share_one_junction_surface_without_pinning_its_old_bump(self):
        net = roadregion.network([road("stem", [[0, -90], [0, 0]]), road("up", [[0, 0], [100, 70]]),
                                  road("down", [[0, 0], [100, -70]])], [[0, 0], [0, -80], [80, 56], [80, -56]])
        arms = []
        for line in net["lines"]:
            xy = roadnet.resample(line)
            lanes = np.arange(-6, 7, 2)
            along = np.gradient(xy, axis=0)
            along /= np.linalg.norm(along, axis=1)[:, None]
            side = np.c_[along[:, 1], -along[:, 0]]
            p = xy[None] + lanes[:, None, None] * side
            h = 100 + .02 * p[..., 0] - .01 * p[..., 1] + 3 * np.exp(-(p[..., 0] ** 2 + p[..., 1] ** 2) / 200)
            built = 100 + .02 * p[..., 0] - .01 * p[..., 1]
            arms.append({"line": xy, "lanes": lanes, "heights": h, "built": built, "slopes": (None, None)})
        zero = roadnet.even_network(net, arms, 0)
        for arm, result in zip(arms, zero):
            np.testing.assert_array_equal(arm["heights"], result)
        result = roadnet.even_network(net, arms, 1)
        junctions = []
        for arm, even in zip(arms, result):
            at = 0 if np.linalg.norm(arm["line"][0]) < 1 else -1
            junctions.append(even[len(arm["lanes"]) // 2, at])
            np.testing.assert_allclose(even[:, -1 if at == 0 else 0], arm["heights"][:, -1 if at == 0 else 0], atol=1e-9)
            self.assertLess(float(np.max(np.abs(np.diff(even, axis=1)))) / 2, .5)
        self.assertLess(np.ptp(junctions), 1e-7)
        self.assertLess(abs(float(np.mean(junctions)) - 100), .5)

    def test_a_plane_keeps_its_grade_and_crossfall_through_a_y(self):
        net = roadregion.network([road("a", [[-80, 0], [0, 0]]), road("b", [[0, 0], [60, 60]]),
                                  road("c", [[0, 0], [60, -60]])], [[0, 0], [-70, 0], [50, 50], [50, -50]])
        arms = []
        for line in net["lines"]:
            xy = roadnet.resample(line)
            lanes = np.arange(-6, 7, 2)
            side = roadnet.sideways(xy)
            p = xy[None] + lanes[:, None, None] * side
            h = 20 + .04 * p[..., 0] + .06 * p[..., 1]
            arms.append({"line": xy, "lanes": lanes, "heights": h, "built": h, "slopes": (None, None)})
        for arm, even in zip(arms, roadnet.even_network(net, arms, 1)):
            np.testing.assert_allclose(even, arm["heights"], atol=1e-6)


def painted(roads, x, z):
    """Each road's asphalt: its mapped width around its line. Pure."""
    result = np.zeros(x.shape, bool)
    for feature in roads:
        line = np.asarray(feature["geometry"][0], np.float64)
        for a, b in zip(line, line[1:]):
            v = b - a
            t = np.clip(((x - a[0]) * v[0] + (z - a[1]) * v[1]) / (v @ v), 0, 1)
            result |= (x - a[0] - t * v[0]) ** 2 + (z - a[1] - t * v[1]) ** 2 <= (feature["spec"]["width"] / 2) ** 2
    return result


def lattice_track(test, roads, height, xs, zs):
    """A kn5 of one 2 m ground lattice, 1ROAD where the roads are painted, with its Editor paint and map facts; (its path, its scan)."""
    tmp = tempfile.TemporaryDirectory()
    test.addCleanup(tmp.cleanup)
    path = str(Path(tmp.name, "y.kn5"))
    patch = mock.patch.object(surfaceindex, "CACHE_ROOT", Path(tmp.name, "prepared"))
    patch.start()
    test.addCleanup(patch.stop)
    x, z = np.meshgrid(np.arange(*xs, 2), np.arange(*zs, 2))
    vertices = np.zeros(x.size, kn5.VERTEX)
    vertices["pos"] = np.c_[x.ravel(), height(x, z).ravel(), z.ravel()]
    vertices["normal"][:, 1] = 1
    rows, cols = x.shape
    a = (np.arange(rows - 1)[:, None] * cols + np.arange(cols - 1)).ravel()
    faces = np.concatenate([np.c_[a, a + cols, a + 1], np.c_[a + 1, a + cols, a + cols + 1]])
    centres = vertices["pos"][faces][:, :, [0, 2]].mean(axis=1)
    is_road = painted(roads, centres[:, 0], centres[:, 1])
    root = kn5.Node(1, "map2lap", 1, matrix=(1., 0, 0, 0, 0, 1., 0, 0, 0, 0, 1., 0, 0, 0, 0, 1.))
    for prefix, keep in (("1ROAD", is_road), ("1GRASS", ~is_road)):
        indices = faces[keep]
        used = np.unique(indices)
        root.children.append(kn5.Node(2, prefix + "_ground_0_0", 1, vertices=vertices[used],
                             indices=np.searchsorted(used, indices).astype("<u2").ravel(), material=0,
                             bs_center=(30., 100., 0.), bs_radius=250.))
    kn5.write(path, [], [kn5.Material("ground", "ksPerPixel", 0, 0, 0, [], [])], root)
    parts = []
    for tx in (-1, 0):
        for ty in (-1, 0):
            part = str(Path(tmp.name, f"t_{tx}_{ty}.obj"))
            paint = editorinfo.Paint(part, tx, ty, 128)
            paint.base(["gc_meadow"], np.zeros((128, 128), np.uint8))
            px, pz = np.meshgrid(tx * 256 + (np.arange(128) + .5) * 2, -(ty + 1) * 256 + (np.arange(128) + .5) * 2)
            paint.layer("road_asphalt", painted(roads, px, pz).astype(np.uint8) * 255)
            paint.finish(features=roads)
            parts.append(part)
    editorinfo.install(path, parts)
    return path, kn5.scan(path)


class RasterTest(unittest.TestCase):
    def setUp(self):
        self.roads = [road("stem", [[0, -100], [0, 0]], 8), road("up", [[0, 0], [100, 70]], 12), road("down", [[0, 0], [100, -70]], 6)]
        self.points = [[0, 0], [0, -80], [80, 56], [80, -56]]
        self.path, self.scan = lattice_track(self, self.roads, self.height, (-80, 142), (-120, 122))

    @staticmethod
    def height(x, z):
        return 100 + .02 * x + .06 * z + 3 * np.exp(-(x * x + z * z) / 200)

    def test_a_real_y_mesh_gets_one_raster_with_fixed_ends_and_no_change_far_away(self):
        net = roadregion.mapped(self.path, self.points)
        selected = roadregion.selection(self.path, net)
        original = Path(self.path).read_bytes()
        op, influence = roadnet.change_of(self.path, self.scan, None, net, selected, 6, 1, "y")
        self.assertIsNone(trackheights.problem(op))
        field = trackheights.Field([op])
        self.assertLess(float(field.at(0, 0)[0]), -2.5)
        for point in self.points[1:]:
            self.assertLess(abs(float(field.at(*point)[0])), .01)
        self.assertEqual(0, float(field.at(-60, 90)[0]))
        self.assertTrue(influence["tiles"])
        changed = trackheights.moved(self.path, self.scan, {}, [op])
        self.assertTrue(changed.vertices)
        self.assertEqual(original, Path(self.path).read_bytes())
        # The upper arm rises and the lower arm falls; both must join through one surface without a new kink.
        for line in net["lines"]:
            xy = roadnet.resample(line)
            before = self.height(xy[:, 0], xy[:, 1])
            after = before + field.at(xy[:, 0], xy[:, 1])[0]
            self.assertLess(np.max(np.abs(np.diff(after, 2))), .6 * np.max(np.abs(np.diff(before, 2))))

    def test_an_unselected_arm_follows_its_join_and_fades_out_along_itself(self):
        """The hill at the junction goes; the arm not marked takes it at its mouth and fades back to its own heights, as into the terrain."""
        net = roadregion.mapped(self.path, [[0, -80], [80, 56]])
        selected = roadregion.selection(self.path, net)
        op, _ = roadnet.change_of(self.path, self.scan, None, net, selected, 6, 1, "two")
        field = trackheights.Field([op])
        down = [float(field.at(100 * s, -70 * s)[0]) for s in (0, .05, .2, .5)]
        self.assertLess(down[0], -2.5)
        self.assertLess(abs(down[0] - down[1]), .6)                     # (its mouth goes with the junction)
        self.assertLess(abs(down[2]), abs(down[1]))
        self.assertEqual(0.0, down[3])

    def test_strength_approaches_zero_at_the_junction_too(self):
        net = roadregion.mapped(self.path, self.points)
        selected = roadregion.selection(self.path, net)
        try:
            op, _ = roadnet.change_of(self.path, self.scan, None, net, selected, 6, .001, "tiny")
        except trackband.Refused as error:
            self.assertIn("already", str(error))
        else:
            self.assertLessEqual(max(map(abs, op["mm"])), 5)  # 0.1% of a 3 m full correction is 3 mm.

    def test_mid_strength_smooths_more_without_moving_the_fixed_ends(self):
        net = roadregion.mapped(self.path, self.points)
        selected = roadregion.selection(self.path, net)
        full, _ = roadnet.change_of(self.path, self.scan, None, net, selected, 6, 1, "full")
        half, _ = roadnet.change_of(self.path, self.scan, None, net, selected, 6, .5, "half")
        full_field, half_field = trackheights.Field([full]), trackheights.Field([half])
        self.assertGreater(abs(float(half_field.at(0, 0)[0])), .5 * abs(float(full_field.at(0, 0)[0])))
        self.assertLess(abs(float(half_field.at(0, 0)[0])), abs(float(full_field.at(0, 0)[0])))
        for point in self.points[1:]:
            self.assertLess(abs(float(half_field.at(*point)[0])), .01)

    def test_signed_preview_marks_a_road_below_its_target_blue_and_above_it_red(self):
        op = {"x": 0, "z": 0, "nx": 4, "nz": 4, "mm": [0] * 16}
        op["mm"][5] = 500
        preview = roadnet.signed_preview(op)
        self.assertTrue(preview["below"]["tiles"])
        self.assertFalse(preview["above"]["tiles"])
        op["mm"][5] = -500
        preview = roadnet.signed_preview(op)
        self.assertFalse(preview["below"]["tiles"])
        self.assertTrue(preview["above"]["tiles"])

    def test_the_editor_way_returns_an_ideal_difference_without_editing_the_draft(self):
        import server
        service = ThreadingHTTPServer(("127.0.0.1", 0), server.Handler)
        threading.Thread(target=service.serve_forever, daemon=True).start()
        self.addCleanup(service.server_close)
        self.addCleanup(service.shutdown)
        with mock.patch.object(server.settings, "ac_path", return_value=str(Path(self.path).parent)), \
             mock.patch.object(server.trackview, "_scan_of", return_value=(self.path, self.scan)), \
             mock.patch.object(server.trackedits, "moved_without", return_value=None), \
             mock.patch.object(server.trackedits, "banked", return_value=None), \
             mock.patch.object(server.trackedits, "remember_meshes") as remembered:
            body = json.dumps({"base": "source", "network": True, "points": self.points, "preview": True}).encode()
            request = urllib.request.Request(f"http://127.0.0.1:{service.server_address[1]}/api/editor/y/band/way",
                                             data=body, headers={"Content-Type": "application/json"})
            with urllib.request.urlopen(request) as response:
                result = json.load(response)
        self.assertTrue(result["difference"]["above"]["tiles"])
        self.assertEqual([], remembered.call_args_list)

    def test_the_editor_api_returns_the_orange_area_and_one_y_height_change(self):
        import server
        service = ThreadingHTTPServer(("127.0.0.1", 0), server.Handler)
        threading.Thread(target=service.serve_forever, daemon=True).start()
        self.addCleanup(service.server_close)
        self.addCleanup(service.shutdown)
        with mock.patch.object(server.settings, "ac_path", return_value=str(Path(self.path).parent)), \
             mock.patch.object(server.trackview, "_scan_of", return_value=(self.path, self.scan)), \
             mock.patch.object(server.trackedits, "moved_without", return_value=None), \
             mock.patch.object(server.trackedits, "banked", return_value=None), \
             mock.patch.object(server.trackedits, "remember_meshes"):
            body = json.dumps({"base": "source", "network": True, "points": self.points, "blend": 6, "strength": 1}).encode()
            def request(suffix):
                req = urllib.request.Request(f"http://127.0.0.1:{service.server_address[1]}/api/editor/y/band{suffix}",
                                             data=body, headers={"Content-Type": "application/json"})
                with urllib.request.urlopen(req) as response:
                    return json.load(response)
            area = request("/way")
            self.assertEqual(3, len(area["lines"]))
            self.assertTrue(area["region"]["tiles"])
            result = request("")
            self.assertIsNone(trackheights.problem(result["height"]))
            self.assertTrue(result["influence"]["tiles"])


class LevelsTest(unittest.TestCase):
    """Rechberg's fork: a stem, an upper road climbing north from it and a lower one going north-east, a wall between their levels. As built the upper road
    steps 2.2 m up 12 m past the fork, and for 6 m on the wall runs under its mapped line: its east half lies on the lower level there."""

    def setUp(self):
        self.roads = [road("stem", [[1, -60], [1, 0]], 8), road("up", [[1, 0], [1, 90]], 6), road("low", [[1, 0], [46, 90]], 8)]
        self.path, self.scan = lattice_track(self, self.roads, self.height, (-40, 82), (-70, 102))

    @staticmethod
    def height(x, z):
        """The lower level, and west of the wall from 12 m on the upper road's level: the wall at x 0 to 1 until 18 m, then at x 4 to 5. Pure."""
        upper = (z >= 12) & (x <= np.where(z <= 18, 0, 4))
        return np.where(upper, 102.4 + .12 * (z - 12), 100 + .02 * z)

    def change(self, points, strength=.6):
        net = roadregion.mapped(self.path, points)
        op, _ = roadnet.change_of(self.path, self.scan, None, net, roadregion.selection(self.path, net), 6, strength, "levels")
        return trackheights.Field([op])

    def test_the_upper_road_over_the_wall_under_its_line_is_smoothed_too(self):
        """Its lattice points where the line lies on the wall were nobody's road and kept their height: a ridge of 1.07 m in 2 m stood in the smoothed road."""
        field = self.change([[1, -50], [1, 80]])
        x, z = np.meshgrid([-2.0, 0.0], np.arange(12.0, 20.0, 2.0))
        change = field.at(x.ravel(), z.ravel())[0]
        self.assertGreater(float(np.abs(change).min()), .05, msg=change)

    def test_the_upper_road_is_smoothed_across_its_whole_width(self):
        """x 2 lies 1 m off the upper road's line and 5.4 m off the lower one's (half widths 3 and 4), on the lower level as built: the lower road held
        it as its own, and the upper road's east half stayed down beside its smoothed west half (Rechberg: 1.3 to 1.7 m across 2 m)."""
        field = self.change([[1, -50], [1, 80]])
        z = np.arange(12.0, 20.0, 2.0)
        west, east = (self.height(np.full(z.shape, x), z) + field.at(np.full(z.shape, x), z)[0] for x in (0.0, 2.0))
        self.assertLess(float(np.abs(west - east).max()), trackband.CROSS_GRADE * trackheights.STEP, msg=(west, east))

    def test_the_lower_road_keeps_what_lies_within_its_mapped_width(self):
        """x 4 at 12 and 14 m lies 3 m off the upper road's line, within its reach, and 2.7 and 3.6 m off the lower's, within its 4 m: it stays the lower
        road's. The lower road joins at the fork and follows it from its mouth, fading out along itself; it takes nothing from the upper road beside
        it, whose width holds x 2 on the lower level and lifts it 2.6 m (taken from there, x 4 rose 2.7 m)."""
        field = self.change([[1, -50], [1, 80]])
        at = lambda x, z: float(field.at(x, z)[0])
        for z in (12.0, 14.0):
            self.assertLess(at(4, z), at(3.25, 4.5))                    # (less than at its mouth: fading out from there)
            self.assertLess(at(4, z), at(2, 12) - 1)
        self.assertEqual(0.0, at(23.5, 45))

    def test_a_y_over_two_levels_leaves_the_lower_road_on_its_own(self):
        """Each point took the nearest arm's height: the lower road's beside the upper's line would have risen to the upper road, and the Y was refused."""
        field = self.change([[1, -50], [1, 80], [40, 78]], .3)     # (more pulls the upper road's ramp up in the fork they share: a wall, refused)
        x, z = np.meshgrid([6.0, 8.0, 10.0], np.arange(14.0, 30.0, 2.0))
        on_lower = (np.abs(x - (1 + z / 2)) <= 3).ravel()
        change = field.at(x.ravel()[on_lower], z.ravel()[on_lower])[0]
        self.assertLess(float(np.abs(change).max()), .5, msg=change)

    def test_another_strength_reads_the_roads_as_built_once(self):
        """Which road a point is (owns) goes by the roads as built and the network alone: moving the strength reckoned it twice a time (Rechberg: 40 of 110 ms)."""
        with mock.patch.object(roadnet, "owns", wraps=roadnet.owns) as reckoned:
            for strength in (.3, .6, .3):
                self.change([[1, -50], [1, 80]], strength)
        self.assertEqual(1, reckoned.call_count)

    def test_the_roads_kept_give_the_change_reckoned_anew(self):
        points = [[1, -50], [1, 80]]
        self.change(points, .3)
        kept = self.change(points, .6)
        roadnet._kept.clear()
        x, z = np.meshgrid(np.arange(-10.0, 20.0, 2.0), np.arange(-20.0, 60.0, 2.0))
        np.testing.assert_array_equal(kept.at(x.ravel(), z.ravel())[0], self.change(points, .6).at(x.ravel(), z.ravel())[0])


class ParallelTest(unittest.TestCase):
    """Two roads side by side, the upper 3 m up behind a wall, its line on the wall's top for 20 m: the lower road's lanes lie within the upper road's reach."""

    def test_the_lower_road_keeps_its_lanes_beside_an_upper_line_on_the_wall(self):
        roads = [road("low", [[-30, 0], [130, 0]], 8), road("up", [[-30, 9], [40, 9], [45, 5], [65, 5], [70, 9], [130, 9]], 6)]

        def height(x, z):
            return np.where(z >= 6, 103 + .3 * np.exp(-((x - 55) / 6) ** 2), 100.0)
        path, scan = lattice_track(self, roads, height, (-40, 142), (-30, 32))
        net = roadregion.mapped(path, [[0, 9], [100, 9]])
        op, _ = roadnet.change_of(path, scan, None, net, roadregion.selection(path, net), 6, 1, "parallel")
        x, z = np.meshgrid(np.arange(20.0, 92.0, 2.0), np.arange(-4.0, 6.0, 2.0))
        self.assertLess(float(np.abs(trackheights.Field([op]).at(x.ravel(), z.ravel())[0]).max()), .01)


class GradeTest(unittest.TestCase):
    def test_a_step_to_a_point_of_the_same_surface_left_out_is_refused(self):
        """A road surface going on past what changes: a change of 1.2 m at its edge makes a step there no road has."""
        current = np.full((1, 6), 100.0)
        active = np.array([[True, True, True, False, False, False]])
        delta = np.where(active, 1.2, 0.0)
        own = np.ones((1, 6), bool)
        with self.assertRaisesRegex(ValueError, "steep road join"):
            roadnet._check_grades(current, delta, active, current, [own], own)

    def test_the_wall_between_two_selected_roads_may_grow(self):
        """Two arms, a wall of 4 m between them: a centimetre more on the one side is no new road step."""
        current = np.array([[100.0, 100.0, 104.0, 104.0]])
        active = np.ones((1, 4), bool)
        delta = np.array([[0.0, 0.0, 0.01, 0.01]])
        lower, upper = np.array([[True, True, False, False]]), np.array([[False, False, True, True]])
        roadnet._check_grades(current, delta, active, current, [lower, upper], active)


if __name__ == "__main__":
    unittest.main()


class BankedSmoothTest(unittest.TestCase):
    """Smooth road keeps the slant a road was built with, not a hill's tilt made afterwards; a banking (Bank road) is the slant it is meant to have."""
    def setUp(self):
        self.path, self.scan = lattice_track(self, [road("r", [[0, 0], [200, 0]], 8)], lambda x, z: 100 + 0 * x, (-20, 222), (-30, 32))
        self.net = roadregion.mapped(self.path, [[20, 0], [180, 0]])
        self.selected = roadregion.selection(self.path, self.net)
        # 8 % across the road from x 40 to 160, fading out beside it: what a banking puts into the ground
        x, z = np.meshgrid(np.arange(-20, 222, 2), np.arange(-30, 32, 2))
        tilt = 0.08 * np.clip(z, -4, 4) * np.clip(np.minimum(x - 30, 170 - x) / 10, 0, 1) * np.clip((12 - np.abs(z)) / 8, 0, 1)
        self.bank = {"id": "bank", "x": -20, "z": -30, "nx": x.shape[1], "nz": x.shape[0], "mm": np.rint(tilt * 1000).astype(int).ravel().tolist()}
        self.moved = trackheights.moved(self.path, self.scan, {}, [self.bank])

    def across(self, op):
        field = trackheights.Field([op, self.bank])
        return float(field.at(100, 3)[0] - field.at(100, -3)[0])

    def test_a_banking_stays_when_the_road_is_smoothed(self):
        op, _ = roadnet.change_of(self.path, self.scan, self.moved, self.net, self.selected, 6, 1, "s", slant=self.moved)
        self.assertAlmostEqual(0.48, self.across(op), delta=0.03)

    def test_without_it_a_tilt_made_afterwards_goes(self):
        op, _ = roadnet.change_of(self.path, self.scan, self.moved, self.net, self.selected, 6, 1, "s")
        self.assertAlmostEqual(0.0, self.across(op), delta=0.03)


def edge(a, b, width=6, structure=""):
    return {"a": a, "b": b, "width": width, "structure": structure}


class JoiningTest(unittest.TestCase):
    """Smooth road takes a road joining the marked one along, as Bank road does: its mouth follows and the change fades out along it."""
    def test_a_side_road_is_followed_from_its_junction_as_far_as_the_fade_reaches(self):
        net = {"held_junctions": [[100, 0]], "segments": [edge([0, 0], [100, 0]), edge([100, 0], [200, 0])],
               "unselected": [edge([100, 0], [100, 30]), edge([100, 30], [100, 60]), edge([100, 60], [100, 90]), edge([0, 50], [200, 50])]}
        joined, held = roadnet.joined_roads(net, 40)
        self.assertEqual([[[100, 0], [100, 30]], [[100, 30], [100, 60]]], [[e["a"], e["b"]] for e in joined])
        self.assertEqual([], held)

    def test_it_stops_at_the_side_roads_next_junction(self):
        net = {"held_junctions": [[100, 0]], "segments": [edge([0, 0], [100, 0]), edge([100, 0], [200, 0])],
               "unselected": [edge([100, 0], [100, 30]), edge([100, 30], [100, 60]), edge([100, 30], [130, 30])]}
        joined, _ = roadnet.joined_roads(net, 100)
        self.assertEqual([[[100, 0], [100, 30]]], [[e["a"], e["b"]] for e in joined])

    def test_a_bridge_or_tunnel_at_a_junction_keeps_it_held(self):
        net = {"held_junctions": [[100, 0]], "segments": [edge([0, 0], [100, 0]), edge([100, 0], [200, 0])],
               "unselected": [edge([100, 0], [100, 30]), edge([100, 0], [100, -30], structure="bridge")]}
        joined, held = roadnet.joined_roads(net, 40)
        self.assertEqual([[[100, 0], [100, 30]]], [[e["a"], e["b"]] for e in joined])
        self.assertEqual([[100, 0]], held)


class ThroughTest(unittest.TestCase):
    """The marked road's arms, split at every mapped junction, run on through one taken along: each arm's ends keep their heights, so the split
    held the junction."""
    def net(self, structure=""):
        return {"lines": [[[0, 0], [50, 0], [100, 0]], [[100, 0], [200, 0]]], "widths": [8, 6], "held_junctions": [[100, 0]],
                "segments": [edge([0, 0], [50, 0]), edge([50, 0], [100, 0]), edge([100, 0], [200, 0])],
                "unselected": [edge([100, 0], [100, 30], structure=structure)]}

    def test_the_arms_meeting_at_a_junction_taken_along_are_one(self):
        net = roadnet._through(self.net())
        self.assertEqual([[[0, 0], [50, 0], [100, 0], [200, 0]]], net["lines"])
        self.assertEqual([8], net["widths"])

    def test_at_a_held_junction_they_stay_apart(self):
        self.assertEqual(2, len(roadnet._through(self.net("tunnel"))["lines"]))


class JoinedSmoothTest(unittest.TestCase):
    """A hill at a side road's junction: smoothing the main road takes the junction and the side road's mouth along, fading out along it."""
    def setUp(self):
        self.roads = [road("main", [[0, 0], [100, 0], [200, 0]], 8), road("side", [[100, 0], [100, 100]], 6)]
        self.path, self.scan = lattice_track(self, self.roads, lambda x, z: 100 + 2 * np.exp(-((x - 100) ** 2 + z ** 2) / 800), (-20, 222), (-30, 122))

    def field(self, strip=None):
        net = roadregion.mapped(self.path, [[20, 0], [180, 0]])
        self.assertTrue(net["held_junctions"])
        if strip:
            net = {**net, "strip": strip}
        selected = roadregion.strip_selection(self.path, net) if strip else roadregion.selection(self.path, net)
        op, _ = roadnet.change_of(self.path, self.scan, None, net, selected, 6, 1, "j")
        return trackheights.Field([op])

    def test_the_junction_is_smoothed_and_the_side_road_follows_fading_out(self):
        for strip in (None, 8):
            with self.subTest(strip=strip):
                field = self.field(strip)
                at = lambda z: float(field.at(100, z)[0])
                self.assertLess(at(0), -1.0)                                  # (the hill at the junction goes)
                self.assertLess(abs(at(6) - at(2)), 0.3)                       # (the mouth goes with it: no step at the road's edge)
                self.assertLess(at(6), at(20))                                 # (and fades out along the side road)
                self.assertEqual(0.0, at(90))
