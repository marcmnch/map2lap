"""Clip terrain against the road and vault triangles emitted by the road tile."""
import numpy as np

import fast
import roadmesh
import roads


def volumes(deck_parts, chunks, junction_materials=()):
    """(floor triangles, headroom and depth below them at each corner, whether the terrain inside is laid on their
    bottom) in the anchor frame. A bridge's floors lay it under their slab, a tunnel's remove it. Pure."""
    floors, heads, depths, lays = [], [], [], []
    deck_parts = list(deck_parts)       # (read twice: undersides, then tops; make_obj.shape_parts is a generator)
    under = [p[faces] for material, p, _uv, faces, _col in deck_parts if material == roadmesh.DECK_UNDERSIDE]
    under = np.concatenate(under) if under else np.empty((0, 3, 3))
    for material, p, _uv, faces, _col in deck_parts:
        if material in (roadmesh.DECK_TOP, roadmesh.TUNNEL_FLOOR, roadmesh.DECK_CONCRETE) or material in junction_materials:
            tri = p[faces]
            tunnel = material == roadmesh.TUNNEL_FLOOR
            floors.append(tri)
            # A bridge can cross a separate road. Preserve terrain with room for another vehicle.
            head = roads.LIDAR_HEADROOM_M if not tunnel else roadmesh.DECK_DEPTH
            heads.append(np.full((len(faces), 3), head))
            depths.append(np.full((len(faces), 3), roadmesh.DECK_DEPTH) if tunnel else slab_depths(tri, under))
            lays.append(np.full(len(faces), not tunnel))
    tubes = [c for c in chunks if c.get("tunnel") and not c.get("no_tube")]
    for (left, right, _, _, _, z), chunk in roadmesh.ribbon_pairs(tubes):
        rows, _, _, _, _, _, _, _, _, section, _ = roadmesh.tube_rows(left, right, z, chunk, (0., 0., 0.))
        # Project the actual faceted vault down to its banked floor. This includes a shared tube's median.
        roof = rows[2:-2]
        head = (section[2:-2,:,1] if section.ndim == 3 else
                np.broadcast_to(section[2:-2,1,None], roof.shape[:2]))
        base = roof.copy()
        base[:, :, 2] -= head
        idx = np.arange(head.size).reshape(head.shape)
        a, b, c, d = idx[:-1, :-1], idx[1:, :-1], idx[:-1, 1:], idx[1:, 1:]
        triangles = np.concatenate([np.stack([a,b,d], -1), np.stack([a,d,c], -1)]).reshape(-1, 3)
        floors.append(base.reshape(-1, 3)[triangles])
        heads.append(head.ravel()[triangles])
        depths.append(np.full((len(triangles), 3), roadmesh.DECK_DEPTH))
        lays.append(np.zeros(len(triangles), bool))
    if floors:
        return np.concatenate(floors), np.concatenate(heads), np.concatenate(depths), np.concatenate(lays)
    return np.empty((0, 3, 3)), np.empty((0, 3)), np.empty((0, 3)), np.empty(0, bool)


def slab_depths(tops, undersides):
    """Per corner of the top triangles (n, 3, 3) the depth of the slab under it: down to the highest exported underside
    there; roadmesh.DECK_DEPTH where none lies under it. A short span's slab is thinner than a long one's (0.49 m under
    20 m, bridges.deck_split), and cutting 1.2 m under it opened the ground beside it to the sky (Heiligenblut). Pure."""
    corners = tops.reshape(-1, 3)
    bottom = np.full(len(corners), np.nan)
    if len(undersides):
        low, high = undersides[:, :, :2].min(axis=1), undersides[:, :, :2].max(axis=1)
        for k, q in enumerate(corners):
            for a, b, c in undersides[((low <= q[:2] + 1e-6) & (high >= q[:2] - 1e-6)).all(axis=1)]:
                det = (b[1] - c[1]) * (a[0] - c[0]) + (c[0] - b[0]) * (a[1] - c[1])
                if abs(det) < 1e-12:
                    continue
                u = ((b[1] - c[1]) * (q[0] - c[0]) + (c[0] - b[0]) * (q[1] - c[1])) / det
                v = ((c[1] - a[1]) * (q[0] - c[0]) + (a[0] - c[0]) * (q[1] - c[1])) / det
                z = u * a[2] + v * b[2] + (1 - u - v) * c[2]
                if min(u, v, 1 - u - v) >= -1e-6 and z < q[2] and not z <= bottom[k]:
                    bottom[k] = z
    depth = corners[:, 2] - bottom
    return np.where(np.isfinite(depth) & (depth > 1e-3), depth, roadmesh.DECK_DEPTH).reshape(-1, 3)


def border_faces(p, faces, axis, at):
    """Source faces with a surface edge on the global tile border. Pure."""
    face = faces[(p[:, axis][faces] == at).sum(axis=1) == 2]
    if len(face):
        a, b, c = p[face, :2].transpose(1, 0, 2)
        area = (b[:,0]-a[:,0])*(c[:,1]-a[:,1]) - (b[:,1]-a[:,1])*(c[:,0]-a[:,0])
        face = face[area != 0.]
    return face


def _with_neighbours(p, faces, borders):
    """Add the adjoining face for each matching source edge, for subdivision only. Pure."""
    extra, context = [], []
    for axis, at, adjacent in borders:
        shared = {}
        for face in border_faces(p, faces, axis, at):
            a, b = face[p[face, axis] == at]
            key = tuple(sorted((tuple(p[a]), tuple(p[b]))))
            shared[key] = (a,b) if tuple(p[a]) == key[0] else (b,a)
        for triangle in adjacent:
            on = triangle[:,axis] == at
            tips = sorted(tuple(q) for q in triangle[on])
            edge = shared.get(tuple(tips))
            if edge is None:
                continue
            # Equal XY on opposite sides of a wall can have different heights.
            # Match both full endpoints, then share these *indices* with Rust.
            ids = [len(p) + len(extra)] * 3
            for j in np.flatnonzero(on):
                ids[j] = edge[int(tuple(triangle[j]) == tips[1])]
            extra.append(triangle[~on][0])
            context.append(ids)
    if not context:
        return p, faces
    return np.concatenate([p, extra]), np.concatenate([faces, context])


def cut(p, t, floors, headroom, joins=(), borders=(), depths=None, lays=None):
    """Terrain after subtracting the structure volumes, with its source triangle indices. depths (n, 3): the cut's depth
    under each floor corner (None: roadmesh.DECK_DEPTH); lays (n,): the floors whose terrain is laid on their bottom
    with a closed rim instead of removed (None: none). Pure."""
    fast.require(127 if depths is not None or lays is not None else 126, "structure_cut laid ground")
    owned = len(t)
    p, t = _with_neighbours(p, t, borders)
    more = {}
    if depths is not None:
        more["depths"] = np.ascontiguousarray(depths, np.float64).reshape(-1, 3)
    if lays is not None:
        more["lays"] = np.ascontiguousarray(lays, bool)
    extra, faces, source = fast._ef.structure_cut(np.ascontiguousarray(p, np.float64),
        np.ascontiguousarray(t, np.int64), np.ascontiguousarray(floors.reshape(-1, 3), np.float64),
        np.ascontiguousarray(headroom, np.float64), roadmesh.DECK_DEPTH,
        np.ascontiguousarray(joins, np.float64).reshape(-1, 3), roads.LIDAR_HEADROOM_M, **more)
    if owned < len(t):
        keep = source < owned
        faces, source = faces[keep], source[keep]
    return np.concatenate([p, extra]), faces, source
