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
                depths.append(np.full((len(faces), 3), roadmesh.DECK_DEPTH))
                lays.append(np.zeros(len(faces), bool))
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


FACE_PLANE_M = 1.0     # m an opening's point may lie off a portal face's plane and still be the face's: a floor's end row and
                       # the tube's end ring meet the road's end at slightly different angles (a 7 m row 1 degree apart:
                       # 6 cm at its ends). Faces this near are side by side (twin bores), told apart across.


def portal_faces(chunks):
    """Each tube's portal face: (the centre of its end row (x, y, z), unit vector across it to the left, its bank,
    roadmesh.portal_outline, its opening's arch: the tube's section over the floor (lateral offset, height over the
    centre) from wall top to wall top, sorted across). Pure."""
    faces = []
    tubes = [c for c in chunks if c.get("tunnel") and not c.get("no_tube") and any(c.get("portal", ()))]
    for (left, right, _, _, _, z), c in roadmesh.ribbon_pairs(tubes):
        _, mid, u, z, _, th, low, _, _, sections, bank = roadmesh.tube_rows(left, right, z, c, (0., 0., 0.))
        for end, (mouth, up) in enumerate(zip(c["portal"], c.get("portal_up") or (None, None))):
            if mouth:
                at = -1 if end else 0
                sec = np.asarray(sections[:, at] if sections.ndim == 3 else sections, np.float64)
                arch = sec[sec[:, 1] > 0.0]                                 # (the walls' feet left out)
                faces.append((np.r_[mid[at], z[at]], u[at], 0. if bank is None else float(bank[at]),
                              roadmesh.portal_outline(sec, th, low, up), arch[np.argsort(arch[:, 0], kind="stable")]))
    return faces


def face_at(faces, points):
    """The portal face (portal_faces) standing at each point (n, >= 2): its index, -1 where none does, and the point's
    offset across it. Pure."""
    index = np.full(len(points), -1)
    offset = np.zeros(len(points))
    off = np.full(len(points), np.inf)
    for k, (centre, u, _bank, outline, _arch) in enumerate(faces):
        d = np.asarray(points, np.float64)[:, :2] - centre[:2]
        across, along = d @ u, np.abs(d @ [u[1], -u[0]])
        on = ((along <= FACE_PLANE_M) & (along < off) & (across >= outline[:, 0].min())
              & (across <= outline[:, 0].max()))
        index[on], offset[on], off[on] = k, across[on], along[on]
    return index, offset


def face_heights(faces, points):
    """At each point (n, >= 2) of the portal face (portal_faces) standing there: the arch of its opening (-inf beside
    the arch or where no face stands) and the face's top (inf where none stands). Pure."""
    arches, tops = np.full(len(points), -np.inf), np.full(len(points), np.inf)
    index, across = face_at(faces, points)
    for k, (centre, _u, bank, outline, arch) in enumerate(faces):
        on = index == k
        rim = outline[outline[:, 1] > outline[:, 1].min()]              # (its foot under the ground left out)
        rim = rim[np.argsort(rim[:, 0], kind="stable")]
        tops[on] = centre[2] + np.interp(across[on], rim[:, 0], rim[:, 1] + bank * rim[:, 0])
        under = on & (across >= arch[0, 0]) & (across <= arch[-1, 0])
        arches[under] = centre[2] + np.interp(across[under], arch[:, 0], arch[:, 1] + bank * arch[:, 0])
    return arches, tops


def _at_arch_knots(edges, faces):
    """The directed edges (n, 2, 3) split where the arch of the face standing there (portal_faces) bends: between two
    knots the faceted vault is straight, so a height read linearly along a piece is the vault's. Pure."""
    index, across = face_at(faces, edges.mean(axis=1))
    out = []
    for (a, b), k in zip(edges, index):
        points = [a, b]
        if k >= 0:
            centre, u = faces[k][0], faces[k][1]
            ta, tb = (a[:2] - centre[:2]) @ u, (b[:2] - centre[:2]) @ u
            knots = faces[k][4][:, 0]
            inner = knots[(knots > min(ta, tb) + 1e-6) & (knots < max(ta, tb) - 1e-6)]
            if len(inner) and tb != ta:
                points = [a] + [a + f * (b - a) for f in np.sort((inner - ta) / (tb - ta))] + [b]
        out.extend(zip(points, points[1:]))
    return np.asarray(out, np.float64).reshape(-1, 2, 3)


def portal_edges(chunks, origin, terminals=None):
    """Directed, banked floor and shoulder edges at actual terminals, in exported coordinates, split at the arch's
    knots of the portal face standing there, each end with that face's top (inf where none stands) and its opening's
    arch (-inf beside it or where none stands) as its fourth and fifth values: (n, 2, 5). Pure."""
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
    faces = portal_faces(chunks)
    edges = _at_arch_knots(np.asarray(edges, np.float64).reshape(-1, 2, 3), faces)
    arches, tops = face_heights(faces, edges.reshape(-1, 3))
    return np.concatenate([edges, tops.reshape(-1, 2, 1), arches.reshape(-1, 2, 1)], axis=2)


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
    """Lower and upper heights along each directed rim (portal_edges), at terrain sampling density: the upper one
    upper(xy) over the bore, but no higher than the portal face standing there and no lower than its opening's arch.
    The face covers the opening: in the Gorges de Daluis the ground over a bore stood up to 20 m over a face 12.8 m high
    (TUNNEL_H + PORTAL_FRAME), and the opening up to the ground showed the sky over the face beside its crown. The
    opening is the tube's: where the elevation holds the real portal's cutting up to its face (the ground on the portal
    line 1-2 m over the floor, 6 m higher one metre into the bore, Gorges de Daluis), the rim at the ground stood across
    the opening under the arch, a wedge of ground in the air over the road."""
    rows = []
    for a, b in edges:
        count = max(1, int(np.ceil(np.linalg.norm(b[:2]-a[:2]) / cell)))
        t = np.linspace(0., 1., count+1)[:, None]
        points = a[:3] + t * (b[:3] - a[:3])
        top = a[3] + t * (b[3] - a[3]) if np.isfinite(a[3]) and np.isfinite(b[3]) else np.full_like(t, np.inf)
        arch = a[4] + t * (b[4] - a[4]) if np.isfinite(a[4]) and np.isfinite(b[4]) else np.full_like(t, -np.inf)
        points = np.column_stack([points, top, arch])
        rows.append(np.stack([points[:-1], points[1:]], axis=1))
    if not rows:
        return np.empty((0, 4))
    points = np.concatenate(rows).reshape(-1, 5)
    xy, inverse = np.unique(points[:, :2], axis=0, return_inverse=True)
    rim = np.minimum(np.maximum(upper(xy)[inverse], points[:, 4]), points[:, 3])
    return np.column_stack([points[:, :3], rim])


RIM_ON_M = 5e-3        # m a point may lie off a portal's rim and still be on it: the vault cuts its pieces on its own
                       # side, the same row rounded apart (float32 tiles): up to 2 mm off the rim at the Weblinger
                       # Gürtel's underpass
RIM_STEEP = 0.1        # a face standing on a rim: its area in plan under this share of its area (steeper than 84 deg)


def in_openings(points, faces, openings):
    """Which faces (m, 3) over points (n, 3) stand in a portal's opening: steep (RIM_STEEP), every corner on a rim of
    openings (opening_heights: pairs of x, y, lower, upper) and the middle between the rim's lower and upper height.
    Subtracting the vault keeps such pieces where the ground over the bore falls from the rim into the real portal's
    cutting under the vault: ground standing in the opening, a needle in the air over the road (Gorges de Daluis). Pure."""
    tri = np.asarray(points, np.float64)[np.asarray(faces, np.int64)]
    standing = np.zeros(len(tri), bool)
    n = np.cross(tri[:, 1] - tri[:, 0], tri[:, 2] - tri[:, 0])
    cand = np.flatnonzero(np.abs(n[:, 2]) <= RIM_STEEP * np.linalg.norm(n, axis=1))
    if openings is None or not len(openings) or not len(cand):
        return standing
    corners, mid = tri[cand], tri[cand].mean(axis=1)
    on, under = np.zeros((len(cand), 3), bool), np.zeros(len(cand), bool)
    for a, b in np.asarray(openings, np.float64).reshape(-1, 2, 4):
        ab = b[:2] - a[:2]
        if ab @ ab <= 1e-12:
            continue

        def along(q):
            t = ((q[..., :2] - a[:2]) @ ab) / (ab @ ab)
            near = np.linalg.norm(q[..., :2] - a[:2] - t[..., None] * ab, axis=-1) < RIM_ON_M
            reach = RIM_ON_M / np.sqrt(ab @ ab)         # (its ends as well: a corner at the wall, float32 apart)
            return t, near & (t >= -reach) & (t <= 1. + reach)
        on |= along(corners)[1]
        t, hit = along(mid)
        under |= hit & (mid[:, 2] > a[2] + t * (b[2] - a[2]) + .01) & (mid[:, 2] < a[3] + t * (b[3] - a[3]) - .01)
    standing[cand] = on.all(axis=1) & under
    return standing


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


def open_slabs(floors, headroom, lays, ground):
    """headroom, without a top over each laid floor triangle (a bridge's) whose ground over its middle (ground(xy))
    lies under its headroom: the ground over the headroom there is a bank beside the slab, laid with the rest, and the
    strip closes the slab's side. Cut at the headroom, a bank stood over the slab's edge with nothing under it down to
    the slab: a 4.9 m slot to the sky beside a deck in a notch (Gorges de Daluis). Ground over the middle that high is a
    road over an underpass, and keeps its headroom. Pure given ground."""
    headroom = np.array(headroom, np.float64)
    laid = np.flatnonzero(lays) if lays is not None else np.empty(0, np.int64)
    if len(laid):
        middle = np.asarray(floors, np.float64)[laid].mean(axis=1)
        under = np.asarray(ground(middle[:, :2]), np.float64) <= middle[:, 2] + headroom[laid].mean(axis=1)
        headroom[laid[under]] = np.inf
    return headroom


def cut(p, t, floors, headroom, joins=(), borders=(), depths=None, lays=None, *, openings=None, approaches=None,
        ground=None):
    """Terrain after subtracting the structure volumes, with its source triangle indices. depths (n, 3): the cut's depth
    under each floor corner (None: roadmesh.DECK_DEPTH); lays (n,): the floors whose terrain is laid on their bottom
    with a closed rim instead of removed (None: none); ground(xy): the ground's height, for open_slabs (None: every
    floor keeps its headroom). Pure given ground."""
    fast.require(131, "structure_cut with bridge slabs, portal openings, strips facing the deck and welded knots")
    if ground is not None:
        headroom = open_slabs(floors, headroom, lays, ground)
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
        np.ascontiguousarray(joins, np.float64).reshape(-1, 3), roads.LIDAR_HEADROOM_M, openings=openings, approaches=approaches, **more)
    if owned < len(t):
        keep = source < owned
        faces, source = faces[keep], source[keep]
    points = np.concatenate([p, extra])
    if openings is not None and len(faces):
        keep = ~in_openings(points, faces, openings)
        faces, source = faces[keep], source[keep]
    return points, faces, source
