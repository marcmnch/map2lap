"""A structure owns the driven top and the boundary shared with its approach."""
import unittest

import numpy as np

from test_bridge_surfaces import roadmesh, top_at


class StructureSurface(unittest.TestCase):
    def test_shared_shoulder_keeps_the_exported_deck_edge_at_kn5_precision(self):
        import tempfile
        from pathlib import Path
        from track import make_obj, obj_to_kn5
        # The same local float32 CDAE vertex belongs to both meshes. At Weblinger
        # rounding only the shoulder to millimetres reopened a 0.25 mm slit.
        origin = np.array([-256., 0., 0.])
        edges = np.array([[[-23.43762,56.56239,340.1],[-23.43762,38.81231,340.1]],
                          [[-10.12347,56.54,340.2],[-10.12347,38.79,340.2]]])
        chunk = dict(outer_rows=edges.tolist(),n=edges.mean(1).tolist(),fixed=True,tunnel=True,
                     tube_only=True,w=18.,m="road_asphalt_2lane",portal=[True,True],tunnel_h=5.)
        xyz = (edges[:,0]-origin).astype(np.float32).astype(float)+origin
        points = np.vstack([xyz, xyz[0]+[1.,1.,0.]])
        faces = np.array([[0,1,2]])
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp)/"t_-1_0.obj"
            writer = make_obj.Obj(path)
            try:
                exact = make_obj.shared_shell_xy([chunk], origin)
                for name in ("1ROAD_deck_asphalt", "1WALL_tunnel_tub_00_1"):
                    writer.add(name,"asphalt",points,np.zeros((3,2)),faces,exact_xy=exact)
            finally:
                writer.close()
            meshes = obj_to_kn5.read_obj(path)
            np.testing.assert_array_equal(meshes["1ROAD_deck_asphalt"][1][:2],
                                          meshes["1WALL_tunnel_tub_00_1"][1][:2])

    def test_cut_ground_shares_the_exported_diagonal(self):
        from scenery import structurecut
        # Heiligenblut: only the north-west triangle gets cut. Its neighbour used
        # the whole diagonal, missing the float32 split by 0.21 mm across the road.
        p = np.array([[-2914.,1490.,2143.49756], [-2912.,1490.,2143.45679],
                      [-2912.,1492.,2143.5332], [-2914.,1492.,2143.5708]])
        floor = np.array([[[-2913.6033782958984,1492.343505859375,2143.58447265625],
                           [-2911.590087890625,1496.00390625,2143.7021484375],
                           [-2914.674591064453,1493.9604187011719,2143.680908203125]]])
        faces = np.array([[0,1,2], [0,2,3]])
        pos, tris, owners = structurecut.cut(p, faces, floor, np.full((1,3),4.))
        def rim(owner):
            segments = set()
            for tri in pos[tris[owners == owner]]:
                for a, b in zip(tri, np.roll(tri, -1, axis=0)):
                    if all(abs(v[0]-v[1]+4404.) < 1e-8 for v in (a,b)):
                        segments.add(tuple(sorted(tuple(v.astype(np.float32)) for v in (a,b))))
            return segments
        self.assertGreater(len(rim(1)), 1)
        self.assertEqual(rim(0), rim(1))
        # Exactly one triangle on either side, also in the actual oblique AI section.
        xy = np.array([-2912.83923455,1491.00152966])
        side = np.array([-.87953417,-.47583573])
        intervals = []
        for tri in pos.astype(np.float32).astype(float)[tris, :2] - xy:
            along = tri @ [-side[1], side[0]]
            cuts = []
            for i, j in ((0,1),(1,2),(2,0)):
                if (along[i] < 0) != (along[j] < 0):
                    k = along[i] / (along[i]-along[j])
                    cuts.append((tri[i] + k*(tri[j]-tri[i])) @ side)
            if cuts:
                intervals.append(sorted(cuts))
        intervals.sort()
        self.assertGreater(len(intervals), 1)
        np.testing.assert_allclose(np.asarray(intervals)[:-1,1], np.asarray(intervals)[1:,0], atol=1e-10, rtol=0)

    def test_independent_tiles_share_all_only_retained_border_segments(self):
        from scenery import structurecut
        # The first prism splits only the west remnant. The other two remove
        # a strip across both tiles. Each worker exports only its own material.
        west = np.array([[0.,0.,10.], [0.,2.,10.2], [-2.,2.,10.]])
        east = np.array([[0.,0.,10.], [2.,0.,10.], [0.,2.,10.2]])
        floor = np.array([[[-1.95,2.34,10.],[-3.59,6.,10.],[-4.63,3.96,10.]],
                          [[-2.,.3,10.],[2.,.3,10.],[2.,.5,10.]],
                          [[-2.,.3,10.],[2.,.5,10.],[-2.,.5,10.]]])
        def rim(own, other=None):
            pos, tris, source = structurecut.cut(own, np.array([[0,1,2]]), floor,
                np.full((3,3),4.), borders=[] if other is None else [(0,0.,other[None])])
            self.assertEqual(set(source), {0})
            edges = []
            for tri in pos.astype(np.float32)[tris]:
                for a,b in zip(tri, np.roll(tri,-1,axis=0)):
                    if a[0] == b[0] == 0:
                        edges.append(tuple(sorted((tuple(a), tuple(b)))))
            return sorted(edges)
        segments = rim(west, east)
        self.assertEqual(segments, rim(east, west))
        self.assertNotEqual(segments, rim(east))
        self.assertGreater(len(segments), 2)
        self.assertFalse(any(a[1] < .4 < b[1] for a,b in segments))
        # Across a retaining wall, edges at the same XY have distinct elevations.
        self.assertEqual(rim(east, west + [0.,0.,.0005]), rim(east))

    def slab(self, tunnel):
        return dict(n=[[0., 0., 10.], [8., 0., 10.]], w=8., m='road_asphalt_2lane',
                    deck=True, fixed=True, tunnel=tunnel, fid='mapped-road', bank=[.04, .04])

    def test_visible_surface_and_physics_share_top(self):
        for tunnel in [False, True]:
            with self.subTest(tunnel=tunnel):
                slab = self.slab(tunnel)
                self.assertIsNone(roadmesh.build(None, [slab], None, (0, 0, 0)))
                mesh = roadmesh.deck([slab], (0, 0, 0), parapets=[])
                material = roadmesh.TUNNEL_FLOOR if tunnel else roadmesh.DECK_TOP
                np.testing.assert_allclose(top_at(mesh, material, [[4., 3.]]), [10.12])
                p, t, _, mats, indices = mesh
                below = p[t][:, :, 2].max(1) < 9.5
                if tunnel:
                    self.assertFalse(below.any())
                else:
                    horizontal = np.abs(np.cross(p[t[:, 1]]-p[t[:, 0]], p[t[:, 2]]-p[t[:, 0]])[:, 2]) > 1e-6
                    self.assertEqual(set(np.array(mats)[indices[below & horizontal]]), {roadmesh.DECK_UNDERSIDE})

    def test_terrain_shares_oblique_banked_row_and_preserves_other_levels(self):
        from scenery import structurecut
        # The diagonal of the square is the terminal row. Both vertices already coincide in XY.
        p = np.array([[0., 0., 9.5], [2., 0., 9.5], [0., 2., 9.5], [2., 2., 9.5]])
        t = np.array([[0, 1, 3], [0, 3, 2]])
        floor = np.array([[[0., 0., 10.], [2., 0., 10.], [2., 2., 10.2]]])
        for dz in [0., -8., 12.]:
            pos = p + [0, 0, dz]
            result, faces, _ = structurecut.cut(pos, t, floor, np.array([[4., 4., 4.]]), floor[:, [0, 2]])
            triangles = result[faces]
            if dz:
                np.testing.assert_allclose(triangles, pos[t])
            else:
                np.testing.assert_allclose(triangles[:, :, :2], p[[[0, 3, 2]], :2])
                np.testing.assert_allclose(triangles[:, :, 2], [[10., 10.2, 9.5]])

    def test_only_marked_row_binds_even_beyond_slab_depth(self):
        from scenery import structurecut
        floor = np.array([[[0., 0., 10.], [2., 0., 10.], [2., 2., 10.2]]])
        row = floor[:, [0, 2]]
        p = np.array([[-1., 0., 8.5], [2., 0., 8.5], [2., 3., 8.5]])
        result, faces, _ = structurecut.cut(p, np.array([[0, 1, 2]]), floor, np.full((1, 3), 4.), row)
        v = result[faces].reshape(-1, 3)
        seam = v[np.isclose(v[:, 0], v[:, 1]) & (v[:, 0] >= 0.)]
        self.assertGreater(len(seam), 0)
        np.testing.assert_allclose(seam[:, 2], 10. + .1 * seam[:, 0])

    def test_independently_quantized_cut_welds_back_to_the_marked_row(self):
        from scenery import structurecut
        row = np.array([[[0., 0., 10.], [0., 2., 10.2]]])
        floor = np.array([[[0., 0., 10.], [2., 1., 10.], [0., 2., 10.2]]])
        shell = floor - [0.00002, 0., 0.]
        p = np.array([[-1., .5, 9.4], [1., 1., 9.4], [-1., 1.5, 9.4]])
        pos, faces, _ = structurecut.cut(p, np.array([[0, 1, 2]]), np.concatenate([shell, floor]),
                                         np.full((2, 3), 4.), row)
        used = pos[np.unique(faces)]
        rim = used[np.abs(used[:, 0]) < .0001]
        self.assertGreater(len(rim), 1)
        np.testing.assert_allclose(rim[:, 0], 0., atol=1.e-10)
        np.testing.assert_allclose(rim[:, 2], 10. + .1 * rim[:, 1])

    def test_obj_round_trips_the_shared_edge_at_kn5_precision(self):
        from pathlib import Path
        from tempfile import TemporaryDirectory
        from track.make_obj import Obj
        p = np.array([[4.0001264, .0001235, 17.1235467], [5., 2., 17.], [6., 0., 17.]])
        for name in ['1ROAD_deck_asphalt_1_2', '1GRASS_ground_1_2']:
            with TemporaryDirectory() as directory:
                file = Path(directory) / 'tile.obj'
                obj = Obj(str(file))
                obj.add(name, 'material', p, np.zeros((3, 2)), np.array([[0, 1, 2]]))
                obj.close()
                verts = np.array([line.split()[1:] for line in file.read_text().splitlines()
                                  if line.startswith('v ')], dtype=np.float32)
                np.testing.assert_array_equal(verts, (p[:, [0, 2, 1]] * [1., 1., -1.]).astype(np.float32))

    def test_short_row_on_a_long_grid_edge_is_split_in_both_terrain_tiles(self):
        from scenery import structurecut
        row = np.array([[[0., .5, 10.], [0., 1.5, 10.1]]])
        floor = np.array([[row[0, 0], [2., 1., 10.], row[0, 1]]])
        p = np.array([[0., 0., 9.5], [0., 2., 9.5], [-2., 1., 9.5]])
        pos, faces, _ = structurecut.cut(p, np.array([[0,1,2]]), floor, np.full((1, 3), 4.), row)
        used = pos[np.unique(faces)]
        for q in row[0]:
            self.assertTrue(np.any(np.all(np.isclose(used, q), axis=1)))
        for point in p:
            self.assertTrue(np.any(np.all(np.isclose(used, point), axis=1)))

    def test_banked_bridge_has_one_full_width_row_across_a_tile_cut(self):
        import roads
        spec = roads.Spec(6.5, 'paved', False, 'primary')
        # A bend on the tile border, then a cut inside a curved span's leg.
        for seam_x in (256., 256.75):
            axis = np.array([[239., 42., 15.], [seam_x, 49.12, 16.],
                             [263., 52.38, 16.5], [277., 63., 17.]])
            shared = []
            for x0 in (0., 256.):
                origin = np.array([x0, 0., 0.])
                chunks = roads._deck_chunks([('bridge', spec, axis, 0.)], (x0, 0., x0+256., 256.),
                                            banks=[np.array([.02, .035, .04, .05])])
                deck, = [c for c in chunks if c.get('deck') and not c.get('ctx')]
                p, t, _, mats, mi = roadmesh.deck([deck], origin, parapets=[])
                # The terrain cutter reads float32 CDAE in each tile's own frame.
                top = p[t[mi == mats.index(roadmesh.DECK_TOP)]].astype(np.float32).astype(float) + origin
                shared.append(set(map(tuple, top.reshape(-1, 3))))
            with self.subTest(seam_x=seam_x):
                row = sorted(shared[0] & shared[1])
                self.assertEqual(len(row), 3)
                self.assertGreater(np.linalg.norm(np.subtract(row[0][:2], row[-1][:2])), spec.width)
                self.assertGreater(abs(row[0][2] - row[-1][2]), .2)

    def test_deck_exports_two_actual_edge_segments_per_bank_row(self):
        import roads
        spec = roads.Spec(8., 'paved', False, 'primary')
        axis = np.array([[.00123, .00456, 10.12345], [2., 1., 10.2], [12., 1., 10.4]])
        chunks = roads._deck_chunks([('way', spec, axis, 0.)], (-1., -2., 8., 9.),
                                    lambda xy: np.full(len(xy), 10.), [np.full(3, .045)])
        chunks = [c for c in chunks if c.get('deck') and not c.get('ctx')]
        joins = []
        mesh = roadmesh.deck(chunks, (0., 0., 0.), joins=joins, parapets=[])
        self.assertEqual(len(joins), 2)
        p, t, _, mats, mi = mesh
        tri = p[t[mi == mats.index(roadmesh.DECK_TOP)]].astype(np.float32)
        for a, b in np.asarray(joins, np.float32):
            self.assertEqual(sum(np.any(np.all(face == a, axis=1)) and np.any(np.all(face == b, axis=1))
                                 for face in tri), 1)
        np.testing.assert_allclose(joins[0][1], axis[0], atol=1e-6)

    def test_lamps_and_arch_caps_follow_the_same_bank_as_the_shell(self):
        for height, mat in [(roadmesh.TUNNEL_H, roadmesh.TUNNEL_LIGHT), (4., roadmesh.TUNNEL_SOIL)]:
            ch = dict(self.slab(True), n=[[0., 0., 10.], [60., 0., 10.]], tunnel_h=height, portal=[True, True])
            for bank in [0., .04]:
                ch['bank'] = [bank, bank]
                p, t, _, mats, mi = roadmesh.tunnel([ch], (0., 0., 0.))
                pts = p[np.unique(t[mi == mats.index(mat)])]
                self.assertGreater(len(pts), 0)
                if bank:
                    np.testing.assert_allclose(pts[:, 2], flat[:, 2] + bank * pts[:, 1])
                else:
                    flat = pts

class JunctionGeometry(unittest.TestCase):
    def test_pad_fills_only_the_gap_and_matches_both_banked_rims(self):
        ring = np.array([[-6., -4., 10.], [6., -4., 10.], [6., 4., 10.], [-6., 4., 10.]])
        def slab(x0, x1, z):
            v = np.array([[x0, -6., z-.24], [x1, -6., z-.24], [x1, 6., z+.24], [x0, 6., z+.24]])
            return v[[[0,1,2], [0,2,3]]]
        occupied = np.concatenate([slab(-9., -2., 10.), slab(2., 8., 10.4), slab(-2., 2., 17.)])
        mesh = roadmesh.deck([], (0,0,0), pads=[(ring, [0.,0.,10.], [])], occupied=occupied)
        p, t, _, mats, m = mesh
        faces = p[t[m == mats.index(roadmesh.DECK_TOP)]]
        area = np.cross(faces[:,1]-faces[:,0], faces[:,2]-faces[:,0])[:,2].sum() / 2
        self.assertAlmostEqual(area, 32.)
        for x, z in [(-2., 10.), (2., 10.4)]:
            pts = faces.reshape(-1,3)
            edge = pts[np.isclose(pts[:,0], x)]
            self.assertGreater(len(edge), 1)
            np.testing.assert_allclose(edge[:,2], z + .04*edge[:,1])

    def test_bent_continuation_uses_one_common_top_row_across_ids(self):
        import roads
        spec = roads.Spec(8., "paved", False, "primary")
        a = np.array([[-10.,0.,9.], [0.,0.,10.]])
        b = np.array([[0.,0.,10.], [10.,3.,11.]])
        chunks = roads._deck_chunks([("first",spec,a,0.), ("second",spec,b,0.)], (-20.,-20.,20.,20.),
                                    lambda xy: np.full(len(xy),10.), [np.full(2,.04),np.full(2,.05)])
        chunks = [c for c in chunks if c.get("deck") and not c.get("ctx")]
        def rim(c):
            p, t, _, mats, mi = roadmesh.deck([c], (0.,0.,0.), parapets=[])
            top = np.unique(p[t[mi == mats.index(roadmesh.DECK_TOP)]].reshape(-1,3), axis=0)
            return {tuple(q) for q in top.round(8)}
        self.assertEqual(len(rim(chunks[0]) & rim(chunks[1])), 3)
        # The surface, markings and attachments must read the same end slope on either arm.
        self.assertAlmostEqual(chunks[0]['bank'][-1], chunks[1]['bank'][0])

    def test_offset_bridge_ends_share_one_row_only_for_a_continuation(self):
        import roads
        spec = roads.Spec(8., "paved", False, "primary")
        axis = np.array([[-10., 0., 10.], [0., 0., 10.]])
        for direction, z, shared in [([10., 0.], 10., True), ([0., 10.], 10., False),
                                     ([10., 0.], 10.7, False)]:
            other = np.array([[.6, 0., z], [*direction, z]])
            chunks = roads._deck_chunks([("first", spec, axis, 0.), ("second", spec, other, 0.)],
                                        (-20., -20., 20., 20.), lambda xy: np.full(len(xy), 10.))
            a, b = [c for c in chunks if c.get("deck") and not c.get("ctx")]
            with self.subTest(direction=direction, z=z):
                self.assertEqual((a["ground_ends"][-1], b["ground_ends"][0]), (not shared, not shared))
                self.assertIsNotNone(a["end_rows"][-1])
                self.assertIsNotNone(b["end_rows"][0])
                if shared:
                    np.testing.assert_array_equal(a["end_rows"][-1], b["end_rows"][0])

    def test_offset_pair_meets_across_tile_boundary_in_both_orders(self):
        import roads
        spec = roads.Spec(8., "paved", False, "primary")
        a = ("a", spec, np.array([[-10., 0., 10.], [-.3, 0., 10.]]), 0.)
        b = ("b", spec, np.array([[10., 0., 10.], [.3, 0., 10.]]), 0.)
        rims = []
        for decks, tile in [([a,b], (-20.,-10.,0.,10.)), ([b,a], (0.,-10.,20.,10.))]:
            chunks = roads._deck_chunks(decks, tile, lambda xy: np.full(len(xy), 10.))
            chunks = [c for c in chunks if c.get("deck") and not c.get("ctx")]
            p, t, _, mats, mi = roadmesh.deck(chunks, (0.,0.,0.), parapets=[])
            top = np.unique(p[t[mi == mats.index(roadmesh.DECK_TOP)]].reshape(-1,3), axis=0)
            rims.append(top[top[:,0] == 0.])
        self.assertEqual(len(rims[0]), 3)
        np.testing.assert_array_equal(*rims)

    def test_junction_exports_each_free_face_with_an_incident_roads_material_and_id(self):
        from tempfile import TemporaryDirectory
        from pathlib import Path
        from unittest.mock import patch
        import json
        import roads
        from roads.build import _editor_value
        from track import make_obj
        spec = roads.Spec(4., "paved", False, "primary")
        arms = [("west", spec._replace(surf="concrete"), [[0., 0.], [-20., 0.]], 10.),
                ("east", spec, [[0., 0.], [20., 0.]], 10.),
                ("over", spec, [[0., 0.], [0., 20.]], 17.)]
        decks = [(fid, sp, np.array(xy), np.full(2, z)) for fid, sp, xy, z in arms]
        ground = [("south", spec, np.array([[0., 0.], [0., -20.]]), None)]
        pads = roads.deck_pads(decks, ground, (-40., -40., 40., 40.), lambda xy: np.full(len(xy), 10.))
        self.assertEqual(len(pads), 1)
        with TemporaryDirectory() as tmp:
            Path(tmp, "roads_test_0_0.json").write_text(json.dumps(_editor_value({"junctions": pads})))
            none = (np.empty((0, 3, 3)), np.empty((0, 3)), np.empty((0, 3)), np.empty(0, bool))
            with patch.object(make_obj, "_deck_floors", return_value=none):
                _, parts, labels, _ = make_obj._structure_tile(tmp, "test", 0, 0)
            seen = set()
            for mat, _, _, faces, _ in parts:
                if mat not in (roadmesh.DECK_CONCRETE, roadmesh.DECK_TOP):
                    continue
                self.assertEqual(len(labels[mat]), len(faces))
                for fid in labels[mat]:
                    self.assertIn(fid, ("west", "east", "south"))
                    self.assertEqual(mat == roadmesh.DECK_CONCRETE, fid == "west")
                    seen.add(fid)
            self.assertIn("west", seen)
            self.assertIn("east", seen)

    def test_through_road_across_map_id_keeps_width_at_sloping_node(self):
        def road(fid, nodes):
            return dict(fid=fid, n=nodes, deck=True, fixed=True, w=8., m='m',
                        ends=roadmesh.part_ends(np.array(nodes)))
        roads = [road('a', [[-10.,0.,9.], [0.,0.,10.]]), road('b', [[0.,0.,10.], [10.,1.,11.]])]
        pairs = roadmesh.ribbon_pairs(roads)
        for (new, _), (original, _) in zip(roadmesh.trim_overlaps(pairs), pairs):
            np.testing.assert_allclose(new[0], original[0])
            np.testing.assert_allclose(new[1], original[1])

class SharedProfile(unittest.TestCase):
    def test_build_workers_read_the_same_tunnel_solution(self):
        from tempfile import TemporaryDirectory
        from roads import tunnels
        with TemporaryDirectory() as directory:
            calls = []
            def solve():
                calls.append(True)
                return {"floor": [2., 3.], "lows": [[1., 2.]]}
            first = tunnels.shared_solution(directory, "shared", solve)
            second = tunnels.shared_solution(directory, "shared", solve)
            self.assertEqual(first, second)
            self.assertEqual(len(calls), 1)


def surface_at(pos, tris, x, y):
    """The highest terrain face over plan point (x, y), NaN where none. Pure."""
    best = np.nan
    for a, b, c in pos[tris]:
        det = (b[1] - c[1]) * (a[0] - c[0]) + (c[0] - b[0]) * (a[1] - c[1])
        if abs(det) < 1e-12:
            continue
        u = ((b[1] - c[1]) * (x - c[0]) + (c[0] - b[0]) * (y - c[1])) / det
        v = ((c[1] - a[1]) * (x - c[0]) + (a[0] - c[0]) * (y - c[1])) / det
        if min(u, v, 1 - u - v) >= -1e-9:
            z = u * a[2] + v * b[2] + (1 - u - v) * c[2]
            best = z if np.isnan(best) else max(best, z)
    return best


def open_edges(pos, tris, reach):
    """The edges of the terrain faces used by one face only, both ends less than `reach` from the plan's origin on
    either axis (the grid's own border left out), rounded to mm. Pure."""
    count = {}
    for t in tris:
        for i in range(3):
            a, b = (tuple(np.round(pos[t[k]] * 1000).astype(int)) for k in (i, (i + 1) % 3))
            count[min(a, b), max(a, b)] = count.get((min(a, b), max(a, b)), 0) + 1
    return [e for e, k in count.items() if k == 1 and (np.abs(np.array(e)[:, :2]) < reach * 1000).all()]


class LaidGroundTest(unittest.TestCase):
    def ground(self):
        """A 20 x 20 m terrain at 10 m in two faces and a 10 x 6 m bridge top over it at 10.3 m in two triangles.
        Pure."""
        p = np.array([[0., -10., 10.], [20., -10., 10.], [20., 10., 10.], [0., 10., 10.]])
        a, b, c, d = ([x, y, 10.3] for x, y in ((5., -3.), (15., -3.), (15., 3.), (5., 3.)))
        return p, np.array([[0, 1, 2], [0, 2, 3]]), np.array([[a, b, c], [a, c, d]])

    def test_ground_under_a_bridge_lies_under_its_slab_with_a_closed_rim(self):
        # Removed ground left holes under bridges (Perth: the crossing road; Heiligenblut: sky beside a slab on a hill)
        # and gave Bend road nothing to lift. Laid under the slab it stays out of the concrete and keeps its points.
        from scenery import structurecut
        p, faces, floor = self.ground()
        heads = np.full((2, 3), 4.)
        pos, tris, _ = structurecut.cut(p, faces, floor, heads)                  # a tunnel's: the ground goes
        self.assertTrue(np.isnan(surface_at(pos, tris, 10., 0.)))
        pos, tris, _ = structurecut.cut(p, faces, floor, heads, depths=np.full((2, 3), .5), lays=np.ones(2, bool))
        for x, y in ((10., 0.), (6., -2.5), (14.9, 2.9)):
            self.assertAlmostEqual(9.8, surface_at(pos, tris, x, y))             # under the 0.5 m slab
        for x, y in ((2., 0.), (10., 5.), (18., -8.)):
            self.assertAlmostEqual(10., surface_at(pos, tris, x, y))             # outside: as it was
        tri = pos[tris]
        n = np.cross(tri[:, 1] - tri[:, 0], tri[:, 2] - tri[:, 0])
        wall = tri[np.abs(n[:, 2]) <= 1e-9 * np.linalg.norm(n, axis=1)]
        on_rim = lambda t: (np.abs(t[:, 0] - 5.) < 1e-6).all()                   # the slab's west edge
        self.assertTrue(any(on_rim(t) and t[:, 2].min() < 9.81 and t[:, 2].max() > 9.99 for t in wall))
        across = lambda t: (np.abs(t[:, 1] - (.6 * t[:, 0] - 6.)) < 1e-6).all()  # the deck's own diagonal
        self.assertFalse(any(across(t) for t in wall))
        self.assertTrue(np.isfinite([surface_at(pos, tris, x, y) for x in np.arange(.5, 20., 1.3)
                                     for y in np.arange(-9.5, 10., 1.3)]).all())

    def test_ground_beside_a_slab_over_its_headroom_closes_at_the_side(self):
        # Gorges de Daluis: a deck in a notch, the ground at its edges 4 m and more over its top. Cut at the headroom,
        # it stood over the slab's edge and lay under the slab with nothing between: a 4.9 m slot to the sky beside it.
        from scenery import structurecut
        g = np.arange(-10., 10.5, 1.)
        X, Y = np.meshgrid(g, g)
        n = len(g)
        a = (np.arange(n - 1)[:, None] * n + np.arange(n - 1)).ravel()
        faces = np.vstack([np.c_[a, a + 1, a + n + 1], np.c_[a, a + n + 1, a + n]])
        deck = np.array([[[-20., -3., 0.], [20., -3., 0.], [20., 3., 0.]], [[-20., -3., 0.], [20., 3., 0.], [-20., 3., 0.]]])
        # the ground at the slab's edges: under its top (a valley beside it), over it under and over its 4 m headroom
        for edge in (-.5, 3.5, 4.5):
            with self.subTest(edge=edge):
                valley = lambda xy: edge + .5 * (np.abs(np.asarray(xy)[:, 1]) - 3.)     # noqa: E731
                p = np.c_[X.ravel(), Y.ravel(), valley(np.c_[X.ravel(), Y.ravel()])]
                pos, tris, _ = structurecut.cut(p, faces, deck, np.full((2, 3), 4.), depths=np.full((2, 3), 1.),
                                                lays=np.ones(2, bool), ground=valley)
                self.assertEqual([], open_edges(pos, tris, 9.99))
                self.assertAlmostEqual(-1., surface_at(pos, tris, 0., 2.9))     # under the 1 m slab
                self.assertAlmostEqual(edge + 1., surface_at(pos, tris, 0., 5.))   # beside it: as it was
                # the strip on the slab's side faces where it is seen from: a bank over the deck's top from the deck,
                # a valley side from outside (the slab's own side hides the rest)
                tri = pos[tris]
                n = np.cross(tri[:, 1] - tri[:, 0], tri[:, 2] - tri[:, 0])
                wall = (np.abs(np.abs(tri[:, :, 1]) - 3.).max(1) < 1e-6) & (np.abs(n[:, 2]) <= 1e-9 * np.linalg.norm(n, axis=1))
                self.assertTrue(wall.any())
                toward = n[wall, 1] * np.sign(tri[wall, 0, 1])                  # < 0: toward the deck (y = 0)
                self.assertTrue((toward < 0).all() if edge > 0 else (toward > 0).all(), toward)

    def test_a_portal_s_approach_leaves_the_ground_whole_off_its_rim(self):
        # Gorges de Daluis: an oblique approach's edges, carried on past the portal row, split the ground over the bore
        # where it crossed a lattice edge; the face over it interpolated that point between its own moved ends: a crack
        # behind the face's top, up to 7 m, the sky through it. Only the rim itself has two heights.
        from scenery import structurecut
        g = np.arange(-6., 6.5, 2.)
        X, Y = np.meshgrid(g, g)
        n = len(g)
        a = (np.arange(n - 1)[:, None] * n + np.arange(n - 1)).ravel()
        faces = np.vstack([np.c_[a, a + 1, a + n + 1], np.c_[a, a + n + 1, a + n]])
        p = np.c_[X.ravel(), Y.ravel(), 2. + 3. * np.clip(Y.ravel(), 0., None)]   # flat outside, a bank over the bore
        row = np.array([[-3.1, .3, 0.], [-.1, .3, 0.], [2.9, .3, 0.]])            # the portal row, the bore to its north
        openings = np.array([[*row[0], 4.], [*row[1], 4.], [*row[1], 4.], [*row[2], 4.]])
        rear = np.array([[-2.5, -3.7, 2.], [.7, -3.7, 2.], [3.9, -3.7, 2.]])     # the approach, its edges leaning
        approach = np.array([[row[0], row[1], rear[1]], [row[0], rear[1], rear[0]],
                             [row[1], row[2], rear[2]], [row[1], rear[2], rear[1]]]).reshape(-1, 3)
        pos, tris, _ = structurecut.cut(p, faces, np.empty((0, 3, 3)), np.empty((0, 3)), openings=openings,
                                        approaches=approach)
        heights = {}
        for q in pos[tris].reshape(-1, 3):
            heights.setdefault((round(q[0], 4), round(q[1], 4)), set()).add(round(q[2], 3))
        on_rim = lambda k: abs(k[1] - .3) < 1e-6 and -3.1 - 1e-6 <= k[0] <= 2.9 + 1e-6     # noqa: E731
        self.assertEqual({}, {k: v for k, v in heights.items() if len(v) > 1 and not on_rim(k)})

    def test_no_ground_stands_in_a_portal_s_opening(self):
        # Gorges de Daluis (4077 m, the cut's own inputs there: fixtures/daluis_portal_4077.md): over the bore the
        # elevation falls from the rim into the real portal's cutting, under the vault. Subtracting the vault kept pieces
        # with no area in plan on the portal row, their points between the floor and the rim: ground standing in the
        # opening, a needle in the air over the road. Nothing of the ground stands between a rim's floor and its top.
        from pathlib import Path
        from scenery import structurecut
        d = np.load(Path(__file__).resolve().parent / "fixtures" / "daluis_portal_4077.npz")
        pos, tris, _ = structurecut.cut(d["p"], d["faces"], d["floors"], d["headroom"], depths=d["depths"],
                                        lays=d["lays"], openings=d["openings"], approaches=d["approaches"])
        self.assertGreater(len(tris), 50)
        tri = pos[tris]
        # (seen: over 5 cm2 and a corner over 5 cm from the floor and the rim; pieces along the rim within a few cm are
        # the rim's own, its height read linearly between its samples)
        area = np.linalg.norm(np.cross(tri[:, 1] - tri[:, 0], tri[:, 2] - tri[:, 0]), axis=1) / 2
        standing = np.zeros(len(tri), bool)
        for a, b in d["openings"].reshape(-1, 2, 4):
            ab = b[:2] - a[:2]
            t = ((tri[:, :, :2] - a[:2]) @ ab) / (ab @ ab)
            on = (np.hypot(*(tri[:, :, :2] - a[:2] - t[..., None] * ab).transpose(2, 0, 1)) < 1e-3) & (abs(t - .5) <= .5)
            under = (tri[:, :, 2] > a[2] + t * (b[2] - a[2]) + .05) & (tri[:, :, 2] < a[3] + t * (b[3] - a[3]) - .05)
            standing |= on.all(1) & (on & under).any(1) & (area > 5e-4)
        self.assertEqual(0, standing.sum(), tri[standing][:3])

    def test_a_piece_at_a_rim_s_end_or_beside_it_stands_in_the_opening(self):
        # Gorges de Daluis (4804 m): pieces at the tube's wall, their corners on the rim's end at float32 rounding,
        # 0.01 mm past it, stood in the opening beside the road. The Weblinger Gürtel's underpass: a piece cut on the
        # vault's side, 1-2 mm off the rim, stood in its middle.
        from scenery import structurecut
        openings = np.array([[0., 0., 0., 6.], [4.7, 0., 0., 5.]])
        face = np.array([[0, 1, 2]])
        at_end = np.array([[4.7 + 1e-5, 0., 1.], [4.34, 0., 2.], [4.7 + 1e-5, 0., 2.5]])
        beside = np.array([[1.0, -.0008, .4], [1.0, -.0019, .8], [1.05, -.0012, 1.3]])
        for points in (at_end, beside):
            self.assertTrue(structurecut.in_openings(points, face, openings)[0], points)
        self.assertFalse(structurecut.in_openings(at_end + [0., 0., 4.], face, openings)[0])     # over the rim
        flat = np.array([[1.0, 0., .3], [2.0, 0., .3], [1.5, -.004, .3]])                       # lying, not standing
        self.assertFalse(structurecut.in_openings(flat, face, openings)[0])

    def test_ground_over_a_slab_s_headroom_stays_over_it(self):
        # a road on the ground over a deck in a cutting: the ground over the deck's middle is the road over the underpass
        from scenery import structurecut
        p, faces, floor = self.ground()
        pos, tris, _ = structurecut.cut(p + [0., 0., 6.], faces, floor, np.full((2, 3), 4.), depths=np.full((2, 3), .5),
                                        lays=np.ones(2, bool), ground=lambda xy: np.full(len(xy), 16.))
        for x, y in ((10., 0.), (6., -2.5), (14.9, 2.9)):
            self.assertAlmostEqual(16., surface_at(pos, tris, x, y))

    def test_tunnel_void_and_bridge_slab_in_one_tile(self):
        from scenery import structurecut
        p, faces, bridge = self.ground()
        # The west half of the bridge covers a passage. Only the east half has
        # soil to lay beneath its slab. Both volumes can arrive in either order.
        tunnel = bridge.copy()
        tunnel[:, :, 0] = 5. + (tunnel[:, :, 0] - 5.) / 2.
        tunnel[:, :, 2] -= 1.
        for order in ([0, 1, 2, 3], [2, 3, 0, 1]):
            floors = np.concatenate((bridge, tunnel))[order]
            lays = np.array([True, True, False, False])[order]
            pos, tris, _ = structurecut.cut(p, faces, floors, np.full((4, 3), 4.),
                                            depths=np.full((4, 3), .5), lays=lays)
            self.assertTrue(np.isnan(surface_at(pos, tris, 7., 0.)))
            self.assertAlmostEqual(surface_at(pos, tris, 12., 0.), 9.8)

    def test_a_bridge_cut_reaches_its_exported_slab_and_a_tunnel_floor_still_goes(self):
        from scenery import structurecut
        import roadmesh
        top = np.array([[0., 0., 10.3], [10., 0., 10.3], [0., 6., 10.3]])
        parts = [(roadmesh.DECK_TOP, top, None, np.array([[0, 1, 2]]), None),
                 (roadmesh.DECK_UNDERSIDE, top - [0., 0., .5], None, np.array([[0, 1, 2]]), None),
                 (roadmesh.TUNNEL_FLOOR, top + [20., 0., 0.], None, np.array([[0, 1, 2]]), None)]
        floors, heads, depths, lays = structurecut.volumes(iter(parts), ())     # (make_obj.shape_parts: a generator)
        np.testing.assert_allclose(depths, [[.5, .5, .5], [roadmesh.DECK_DEPTH] * 3])
        self.assertEqual([True, False], lays.tolist())
