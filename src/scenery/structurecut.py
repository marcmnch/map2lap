"""Clip terrain against the road and vault triangles emitted by the road tile."""
import numpy as np

import fast
import roadmesh
import roads


def volumes(deck_parts, chunks, junction_materials=()):
    """Floor triangles and headroom at each corner, in the anchor frame. Pure."""
    floors, heads = [], []
    for material, p, _uv, faces, _col in deck_parts:
        if material in (roadmesh.DECK_TOP, roadmesh.TUNNEL_FLOOR, roadmesh.DECK_CONCRETE) or material in junction_materials:
            floors.append(p[faces])
            # A bridge can cross a separate road. Preserve terrain with room for another vehicle.
            head = roads.LIDAR_HEADROOM_M if material != roadmesh.TUNNEL_FLOOR else roadmesh.DECK_DEPTH
            heads.append(np.full((len(faces), 3), head))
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
    for c in chunks:
        if c.get("floor_rows") and not c.get("shared_floor"):
            rows = np.asarray(c["floor_rows"])
            for left, right in ((0, 1), (1, 2)):
                a, b = rows[:-1, left], rows[:-1, right]
                d, e = rows[1:, left], rows[1:, right]
                faces = np.concatenate([np.stack([a, b, e], axis=1), np.stack([a, e, d], axis=1)])
                floors.append(faces)
                # The tail has no vault. Its excavation is open to the sky.
                heads.append(np.full((len(faces), 3), np.inf))
    if floors:
        return np.concatenate(floors), np.concatenate(heads)
    return np.empty((0, 3, 3)), np.empty((0, 3))


def portal_edges(chunks, origin, terminals=None):
    """Directed, banked floor and shoulder edges at actual terminals, in exported coordinates. Pure."""
    edges = []

    def add(row, inside):
        # The deck writer stores vertices relative to its tile in float32.
        row = (np.asarray(row) - origin).astype(np.float32).astype(np.float64) + origin
        for a, b in zip(row, row[1:]):
            dx, dy = b[:2] - a[:2]
            side = dx * inside[1] - dy * inside[0]
            if side:
                edges.append((a, b) if side > 0 else (b, a))

    for c in chunks:
        if not c.get("tunnel"):
            continue
        for end, terminal in enumerate(c.get("ground_ends", ())):
            if terminal:
                at = -1 if end else 0
                a, b = np.asarray(c["end_rows"][end])
                row = c["floor_rows"][at] if c.get("floor_rows") else [a, (a+b)/2, b]
                inside = np.subtract(c["n"][-2 if end else 1], c["n"][at])[:2]
                add(row, inside)
                if terminals is not None:
                    key = c.get("portal_keys", (None, None))[end]
                    terminals.append((key, (np.asarray(row)-origin).astype(np.float32).astype(np.float64)+origin))
    tubes = [c for c in chunks if c.get("tunnel") and not c.get("no_tube") and any(c.get("portal", ()))]
    for (left, right, _, _, _, z), c in roadmesh.ribbon_pairs(tubes):
        rows, mid, *_ = roadmesh.tube_rows(left, right, z, c, (0., 0., 0.))
        for end, mouth in enumerate(c["portal"]):
            if mouth:
                at = -1 if end else 0
                # Include the shoulders out to the side walls. A common roof may begin
                # beyond one lane's terminal, where the other lane is still an open floor.
                add(rows[[1, -2], at], mid[-2 if end else 1] - mid[at])
    return np.asarray(edges, np.float64).reshape(-1, 2, 3)


def approach_faces(rows, plans, cell, terrain, keys=None):
    """Join each exported banked floor row to the actual width of its approach on the terrain."""
    surfaces = []
    for i, row in enumerate(rows):
        centre = row[1, :2]
        best = None
        for plan in plans:
            for end, edge in enumerate(plan.portals):
                if edge is None or (keys is not None and keys[i] is not None and keys[i] != plan.portal_keys[end]):
                    continue
                error = min(np.max(np.linalg.norm(e-row[[0, 2], :2], axis=1)) for e in (edge, edge[::-1]))
                line = plan.xy[::-1] if end else plan.xy
                gap = np.linalg.norm(line[0] - centre)
                if max(error, gap) <= roads.APPROACH_JOIN_M and (best is None or error+gap < best[0]):
                    best = error+gap, line, plan.road_half
        if best is None:
            continue
        _, line, half = best
        arc = np.r_[0., np.cumsum(np.linalg.norm(np.diff(line, axis=0), axis=1))]
        across = row[2, :2] - row[0, :2]
        width = np.linalg.norm(across)
        if width == 0. or arc[-1] == 0.:
            continue
        normal = np.array([-across[1], across[0]]) / width
        # Span the terrain triangle reaching the rim and the run needed for an
        # oblique cross-section to clear it across the whole road width.
        direction = roads.end_leg(line, 0)
        if direction is None:
            continue
        side = np.array([-direction[1], direction[0]])
        run = (np.sqrt(2.)*cell + half*abs(normal @ side)) / max(abs(normal @ direction), 1e-9)
        run = min(run, max(width, 2*half) + np.sqrt(2.)*cell, arc[-1] / 2)
        at = min(np.searchsorted(arc, run, side="right")-1, len(line)-2)
        direction = roads.end_leg(line[at:], 0)
        if direction is None:
            continue
        back = line[at] + (run-arc[at])*direction
        side = np.array([-direction[1], direction[0]]) * half
        if side @ across < 0.:
            side = -side
        rear_xy = np.stack([back-side, back, back+side])
        # If this short approach ends before an oblique row clears its rim,
        # clip the rear points at the portal plane to avoid overlapping the floor.
        outward = normal if (line[1]-centre) @ normal >= 0. else -normal
        depths = (rear_xy-centre) @ outward
        for k in np.flatnonzero(depths < 0.):
            rear_xy[k] = row[k, :2]
        surfaces.append((row, rear_xy))
    if not surfaces:
        return np.empty((0, 3))
    points = np.concatenate([xy for _, xy in surfaces])
    rear = np.column_stack([points, terrain(points)]).reshape(-1, 3, 3)
    faces = []
    for (row, _), back in zip(surfaces, rear):
        clipped = np.all(back[:, :2] == row[:, :2], axis=1)
        back[clipped] = row[clipped]
        for k in (0, 1):
            faces.extend((row[k], row[k+1], back[k+1], row[k], back[k+1], back[k]))
    return np.asarray(faces)


def opening_heights(edges, cell, upper):
    """Lower and upper heights along each directed rim, at terrain sampling density."""
    rows = []
    for a, b in edges:
        count = max(1, int(np.ceil(np.linalg.norm(b[:2]-a[:2]) / cell)))
        points = np.linspace(a, b, count+1)
        rows.append(np.stack([points[:-1], points[1:]], axis=1))
    if not rows:
        return np.empty((0, 4))
    points = np.concatenate(rows).reshape(-1, 3)
    xy, inverse = np.unique(points[:, :2], axis=0, return_inverse=True)
    return np.column_stack([points, upper(xy)[inverse]])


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


def cut(p, t, floors, headroom, joins=(), borders=(), openings=None, approaches=None):
    """Terrain after subtracting the structure volumes, with its source triangle indices. Pure."""
    fast.require(127, "structure_cut portal openings")
    owned = len(t)
    p, t = _with_neighbours(p, t, borders)
    extra, faces, source = fast._ef.structure_cut(np.ascontiguousarray(p, np.float64),
        np.ascontiguousarray(t, np.int64), np.ascontiguousarray(floors.reshape(-1, 3), np.float64),
        np.ascontiguousarray(headroom, np.float64), roadmesh.DECK_DEPTH,
        np.ascontiguousarray(joins, np.float64).reshape(-1, 3), roads.LIDAR_HEADROOM_M, openings, approaches)
    if owned < len(t):
        keep = source < owned
        faces, source = faces[keep], source[keep]
    return np.concatenate([p, extra]), faces, source
