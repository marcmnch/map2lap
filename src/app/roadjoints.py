"""Keep a height edit continuous across the built driving edges of bridge ends and tunnel portals."""
import functools
from pathlib import Path

import numpy as np

from app import roadsurfaces, trackband, trackheights, tracksurfaces
from track import editorinfo, kn5, objectlist


@functools.lru_cache(maxsize=64)
def _tile_rows(path, stamp):
    """Built ground-facing rows in one KN5-bound tile archive, including a shared floor's centre knot."""
    from scenery import roadpaint
    archive, tile = editorinfo._read_archive(path)
    with archive:
        chunks = tile.get("build", {}).get("editor", {}).get("chunks", ())
        return roadpaint.end_rows([chunk for chunk in chunks if chunk.get("end_rows")])


def _rows(path, net, op):
    """Selected structure ends within the height edit, in AC coordinates."""
    selected = {}
    for e in net["segments"]:
        if e.get("structure") in ("bridge", "tunnel"):
            selected.setdefault(str(e["road"]), []).append(e)
    if not selected:
        return
    lo = np.array([op["x"], op["z"]])
    hi = lo + trackheights.STEP * np.array([op["nx"], op["nz"]])
    seen = set()
    for archive in editorinfo.archives(path):
        tx, ty = map(int, Path(archive).stem.split("_"))
        corner = np.array([tx, -ty-1]) * editorinfo.TILE_M
        # The neighbouring tile can own the deck, with the approach ending right on the tile cut.
        if (corner > hi + editorinfo.TILE_M).any() or (corner + 2*editorinfo.TILE_M < lo).any():
            continue
        for fid, centre, inward, _, edge in _tile_rows(archive, editorinfo._stamp(archive)):
            segments = selected.get(str(fid))
            if not segments:
                continue
            row = edge[:, [0, 2, 1]] * [1, 1, -1]
            xy = row[:, [0, 2]]
            margin = np.linalg.norm(xy[-1]-xy[0])
            if (xy.min(0) > hi + margin).any() or (xy.max(0) < lo - margin).any():
                continue
            # One mapped way may contain several separate spans, even across a nearby hairpin.
            # Only the selected part whose carriageway reaches this physical row can claim it.
            centre = centre * [1, -1]
            starts = np.asarray([s["a"] for s in segments])
            legs = np.asarray([s["b"] for s in segments]) - starts
            t = np.clip(np.sum((centre-starts)*legs, axis=1) / np.sum(legs*legs, axis=1), 0, 1)
            distance = np.linalg.norm(centre-starts-t[:, None]*legs, axis=1)
            if not (distance <= np.array([s["width"] for s in segments])/2 + trackheights.STEP).any():
                continue
            key = (fid, tuple(row.ravel()))
            if key not in seen:
                seen.add(key)
                yield str(fid), row, inward * [1, -1]


def _nearby(f, scan, low, high, gone, paint_only=False):
    """Source vertices and surviving triangles of relevant meshes near one end row."""
    for i, m in enumerate(scan["meshes"]):
        name = m["name"]
        if paint_only and not name.startswith("nocol_road_"):
            continue
        if not (objectlist.kind_of(name) == "ground" or name.startswith(("1ROAD_deck_", "nocol_road_"))):
            continue
        centre = np.asarray(m["center"])[[0, 2]]
        if (centre + m["radius"] < low).any() or (centre - m["radius"] > high).any():
            continue
        vertices, faces = kn5.mesh_arrays(f, m)
        if gone and i in gone:
            faces = faces[~gone[i]]
        yield i, name, vertices, faces


class EndSegment:
    """One straight piece of the physical end row in source AC coordinates."""

    def __init__(self, a, b, inward, width, reach, tol):
        self.a, self.b, self.width = a, b, width
        self.across = (b[[0, 2]] - a[[0, 2]]) / width
        normal = np.array([-self.across[1], self.across[0]])
        self.normal = -np.sign(normal @ inward) * normal
        self.reach, self.tol = reach, tol

    def coordinates(self, xy):
        """Distances across the row and out onto the approach for AC x/z points. Pure."""
        delta = xy - self.a[[0, 2]]
        return delta @ self.across, delta @ self.normal

    def on_rim(self, points, along, depth):
        """Source vertices on the built 3D end segment, excluding coincident plan levels. Pure."""
        y = self.a[1] + (self.b[1] - self.a[1]) * along / self.width
        return ((abs(depth) <= self.tol) & (along >= -self.tol) & (along <= self.width + self.tol)
                & (abs(points[:, 1] - y) <= self.tol))


def _deck_runs(meshes, path, fid, edge, op, gone):
    """Contiguous surviving edges and their tool displacements. A cut/stitched-away face owns no edge."""
    tol = edge.tol
    intervals = []
    for i, name, vertices, faces in meshes:
        if not name.startswith("1ROAD_deck_") or not len(faces):
            continue
        pos = vertices["pos"].astype(float)
        along, depth = edge.coordinates(pos[:, [0, 2]])
        rim = edge.on_rim(pos, along, depth)
        near = np.flatnonzero((rim[faces].sum(1) == 2) & (depth[faces].min(1) < -tol))
        if not len(near):
            continue
        owners = editorinfo.surface_face_owners(path, name)
        if gone and i in gone:
            owners = owners[~gone[i]]
        faces = faces[near[owners[near] == fid]]
        tri = pos[faces]
        faces = faces[np.cross(tri[:,1]-tri[:,0], tri[:,2]-tri[:,0])[:,1] > 0]
        delta = np.zeros(len(pos))
        for k, mm, _, _ in op["mesh_offsets"].get(str(i), ()):
            delta[k] = mm / 1000
        for face in faces:
            pair = face[rim[face]]
            l, r = pair[np.argsort(along[pair])]
            intervals.append((along[l], along[r], delta[l], delta[r], i, l, r))
    knots, vertices = [], []
    for left, right, y0, y1, i, l, r in sorted(intervals):
        if knots and left > knots[-1][0] + tol:
            if len(knots) > 1:
                stations, lifts = np.array(knots).T
                yield stations, lifts, vertices
            knots, vertices = [], []
        if not knots:
            knots.append((left, y0))
        if right > knots[-1][0] + tol:
            knots.append((right, y1))
        vertices.extend([(i, l, left, y0), (i, r, right, y1)])
    if len(knots) > 1:
        stations, lifts = np.array(knots).T
        yield stations, lifts, vertices


def _approach(meshes, edge, knots):
    """Connected upward terrain triangles meeting the road side of the rim, across material and tile splits."""
    tol, reach = edge.tol, edge.reach
    triangles, refs = [], []
    for i, name, vertices, faces in meshes:
        if objectlist.kind_of(name) != "ground" or not len(faces):
            continue
        pos = vertices["pos"].astype(float)
        along, depth = edge.coordinates(pos[:, [0, 2]])
        box = ((along >= knots[0]-reach) & (along <= knots[-1]+reach) &
               (depth >= -tol) & (depth <= reach))
        numbers = np.flatnonzero(box[faces].any(1))
        faces = faces[numbers]
        p = pos[faces]
        n = np.cross(p[:,1]-p[:,0], p[:,2]-p[:,0])
        ok = (np.hypot(n[:,0], n[:,2]) <= trackband.MAX_GRADE*n[:,1]) & (n[:,1] > 0) & (depth[faces].max(1) > tol)
        triangles.extend(p[ok])
        refs.extend((i, number, face) for number, face in zip(numbers[ok], faces[ok]))
    if not triangles:
        return [], None
    p = np.array(triangles).reshape(-1, 3)
    faces = np.arange(len(p)).reshape(-1, 3)
    along, depth = edge.coordinates(p[:, [0, 2]])
    rim = edge.on_rim(p, along, depth) & (along >= knots[0]-edge.tol) & (along <= knots[-1]+edge.tol)
    # Both points of a physical edge must meet the floor. A bank or lower road touching one corner is no approach.
    seeds = rim[faces].sum(1) >= 2
    if not seeds.any():
        return [], None
    boundary = np.where(rim[faces[seeds]], along[faces[seeds]], np.nan)
    left, right = np.nanmin(boundary, axis=1), np.nanmax(boundary, axis=1)
    # A ground edge spanning a deck knot can only draw a straight chord across it. Both meshes
    # can represent a change of slope only at the knots shared by their physical edges.
    shared = ~((left[:, None] + tol < knots) & (right[:, None] - tol > knots)).any(0)
    shared[[0,-1]] = True
    selected = np.zeros(len(p), bool)
    for indices in roadsurfaces._components(p, faces):
        if seeds[indices//3].any():
            selected[indices] = True
    return [refs[k] for k in np.flatnonzero(selected[::3])], shared


def _fade(t):
    """Unit weight falling to zero with level ends. Pure."""
    t = np.clip(t, 0, 1)
    return 1-t*t*(3-2*t)


def _surface(points, edge, knots, lifts, ideal, current):
    """Tool displacement on the connected approach, constrained to the deck's piecewise-linear edge. Pure."""
    reach = edge.reach
    along, depth = edge.coordinates(points)
    at = np.clip(along, knots[0], knots[-1])
    on_row = edge.a[[0, 2]] + at[:, None]*edge.across
    distance = np.hypot(along-at, depth)
    stencil = np.sqrt(2.) * trackheights.STEP  # a bilinear sample can see the masked deck across a cell diagonal
    weight = _fade((distance-stencil)/(reach-stencil))
    # The unmasked tool field already has its ends, slopes and transitions. Only its difference from the
    # actual deck chord is carried out onto the approach, fading into the existing edit away from the cut.
    target, rim = ideal(points), ideal(on_row)
    # A Bend pin or a Smooth terminal fixes its approach. Its tool field falls to zero there;
    # the small difference between a deck chord and that field must fade with it as well.
    share = np.minimum(1., np.divide(abs(target), abs(rim), out=np.ones_like(rim), where=abs(rim)>1e-9))
    wanted = target + share * _fade(abs(depth)/reach) * (np.interp(at, knots, lifts)-rim)
    return weight*(wanted-current), distance


def _apply_run(meshes, edge, knots, lifts, ideal, field, op, refs, best):
    """Record the nearest rim's local correction and its shading gradients for the connected road and its paint."""
    by_mesh = {}
    for i, _, face in refs:
        by_mesh.setdefault(i, []).append(face)
    ground_tri, ground_dy = [], []
    for i, name, vertices, _ in meshes:
        if i not in by_mesh:
            continue
        faces = np.array(by_mesh[i])
        ids, inverse = np.unique(faces.ravel(), return_inverse=True)
        pos = vertices["pos"][ids].astype(float)
        xy = pos[:, [0, 2]]
        original = np.column_stack(field.at(*xy.T)) + _offsets(op, i, len(vertices))[ids]
        current = original[:, 0]
        change, distance = _surface(xy, edge, knots, lifts, ideal, current)
        tri = pos[inverse].reshape(-1, 3, 3)
        # Sample the deformation as for kerb shading. A cut sliver can be micrometres wide; dividing
        # rounded vertex offsets by its width made the normal almost horizontal at a Daluis portal.
        grad = np.empty((len(ids), 2))
        for axis, step in enumerate(np.eye(2)*.05):
            rise = original[:, axis+1] * .05
            plus = _surface(xy+step, edge, knots, lifts, ideal, current+rise)[0]
            minus = _surface(xy-step, edge, knots, lifts, ideal, current-rise)[0]
            grad[:, axis] = (plus-minus)/.1
        for k, d, dy, g in zip(ids, distance, change, grad):
            if d < edge.reach:
                _keep(best, i, k, d, dy, g)
        ground_tri.extend(tri)
        ground_dy.extend((current+change)[inverse].reshape(-1, 3))
    return np.asarray(ground_tri), np.asarray(ground_dy)


def _bind_rim(meshes, edge, knots, lifts, field, op, best):
    """Keep coincident copies along the rim together, including the upper edge of the vertical cut wall."""
    for i, name, vertices, faces in meshes:
        if objectlist.kind_of(name) != "ground" or not len(faces):
            continue
        p = vertices["pos"].astype(float)
        along, depth = edge.coordinates(p[:, [0, 2]])
        on = edge.on_rim(p, along, depth) & (along >= knots[0]-edge.tol) & (along <= knots[-1]+edge.tol)
        ids = np.flatnonzero(on)
        if not len(ids):
            continue
        base = _offsets(op, i, len(p))[ids, 0] + field.at(p[ids, 0], p[ids, 2])[0]
        dy = np.interp(along[ids], knots, lifts) - base
        for k, delta in zip(ids, dy):
            key = i, int(k)
            grad = best[key][2] if key in best else np.zeros(2)
            best[key] = 0., delta, grad


def _offsets(op, i, count):
    """Explicit source offsets in metres and gradients before the joint correction. Pure."""
    result = np.zeros((count, 3))
    for k, mm, gx, gz in op["mesh_offsets"].get(str(i), ()):
        result[k] = mm/1000, gx, gz
    return result


def _keep(best, i, k, distance, delta, gradient):
    """Keep the nearest connected joint once where patches meet."""
    key = i, int(k)
    if key not in best or distance < best[key][0]:
        best[key] = distance, delta, gradient


def _paint(path, meshes, triangles, heights, edge, knots, field, op, best, roads, gone):
    """Move draped paint by its supporting triangle's displacement, keeping the original clearance."""
    import roadmesh
    if not len(triangles):
        return
    xz = triangles[:, :, [0, 2]]
    lo, hi = xz.min(1), xz.max(1)
    for i, name, vertices, faces in meshes:
        if not name.startswith("nocol_road_"):
            continue
        pos = vertices["pos"].astype(float)
        xy = pos[:, [0, 2]]
        if edge is None:
            ids = np.flatnonzero(((lo.min(0) <= xy) & (xy <= hi.max(0))).all(1))
            distance = np.zeros(len(pos))
        else:
            along, depth = edge.coordinates(xy)
            distance = np.hypot(along - np.clip(along, knots[0], knots[-1]), depth)
            ids = np.flatnonzero((distance < edge.reach) & (depth >= -edge.tol))
        if not len(ids):
            continue
        owners = editorinfo.surface_face_owners(path, name)
        if gone and i in gone:
            owners = owners[~gone[i]]
        ids = np.intersect1d(ids, faces[np.isin(owners, roads)])
        if not len(ids):
            continue
        offsets = _offsets(op, i, len(pos))
        sag = trackheights._sag(vertices, faces, field)
        for k in ids:
            xy = pos[k, [0, 2]]
            candidates = np.flatnonzero(((lo-.001 <= xy) & (hi+.001 >= xy)).all(1))
            for j in candidates:
                tri = triangles[j]
                inside, y = roadsurfaces._plane(tri, *xy)
                # The deck's own mapped ribbons can deviate from the deck plane along a long
                # chord. The original clearance survives; another grade-separated level stays independent.
                clearance = trackband.CUT_M if edge is None else max(roadmesh.LIFT.values()) + .001
                if not inside or abs(y-pos[k, 1]) > clearance:
                    continue
                sample = tri.copy()
                sample[:, 1] = heights[j]
                dy = roadsurfaces._plane(sample, *xy)[1]
                base = field.at(*xy)[0] + offsets[k, 0] + sag[k]
                _keep(best, i, k, distance[k], dy-base, np.zeros(2))
                break


def _deck_paint(file, path, scan, road_ids, op, field, best, support, gone):
    """Draped markings on the moving deck follow the same physical triangles through the whole span."""
    for number in op["mesh_offsets"]:
        i = int(number)
        m = scan["meshes"][i]
        if not m["name"].startswith("1ROAD_deck_"):
            continue
        vertices, faces = kn5.mesh_arrays(file, m)
        pos = vertices["pos"].astype(float)
        owners = editorinfo.surface_face_owners(path, m["name"])
        own = np.isin(owners, road_ids)
        if gone and i in gone:
            own &= ~gone[i]
        numbers = np.flatnonzero(own)
        tri = pos[faces[numbers]]
        top = np.cross(tri[:,1]-tri[:,0], tri[:,2]-tri[:,0])[:,1] > 0
        delta = _offsets(op, i, len(pos))[:, 0]
        for k in np.unique(faces[numbers[top]]):
            if (i, int(k)) in best:
                delta[k] += best[i, int(k)][1]
        numbers = numbers[top & (delta[faces[numbers]] != 0).any(1)]
        if not len(numbers):
            continue
        tri = pos[faces[numbers]]
        xy = tri[:, :, [0, 2]].reshape(-1, 2)
        meshes = _nearby(file, scan, xy.min(0), xy.max(0), gone, paint_only=True)
        _paint(path, meshes, tri, delta[faces[numbers]], None, None, field, op, best, road_ids, gone)
        if gone and i in gone:
            numbers = np.searchsorted(np.flatnonzero(~gone[i]), numbers)
        support.setdefault(i, set()).update(numbers.tolist())


def _support_faces(support, refs, deck, meshes):
    """Record approach triangles and the driveable faces touching their deck knots."""
    for i, number, _ in refs:
        support.setdefault(i, set()).add(int(number))
    rim_ids = {}
    for i, k, _, _ in deck:
        rim_ids.setdefault(i, set()).add(int(k))
    for i, _, vertices, faces in meshes:
        ids = rim_ids.get(i)
        if not ids:
            continue
        numbers = np.flatnonzero(np.isin(faces, list(ids)).any(1))
        p = vertices["pos"][faces[numbers]].astype(float)
        top = np.cross(p[:,1]-p[:,0], p[:,2]-p[:,0])[:,1] > 0
        support.setdefault(i, set()).update(numbers[top].tolist())


def join(path, scan, net, op, ideal, gone=None):
    """Constrain a scoped height operation to its built structure ends. ideal(xz) is the tool's full height change."""
    field = trackheights.Field([op])
    road_ids = [str(e["road"]) for e in net["segments"] if e.get("road") is not None]
    best, support = {}, {}
    with open(path, "rb") as file:
        for fid, row, inward in _rows(path, net, op):
            # Two terrain cells cover the interpolation stencil at the cut. Allow a full half-width at a skew
            # approach so the masking of the road underneath fades out across the approach instead of its asphalt strip.
            reach = np.sqrt(2.) * trackheights.STEP + max(2*trackheights.STEP, np.linalg.norm(row[-1]-row[0])/2)
            xy = row[:, [0, 2]]
            meshes = list(_nearby(file, scan, xy.min(0)-reach, xy.max(0)+reach, gone))
            # The export combines tile-local and world float32 vertices. Allow their rounding and the mm of
            # retained row coordinates, but never a separate level (even the thin slab at a stream crossing).
            tol = max(.002, 2*float(np.spacing(np.float32(np.abs(row).max()))))
            for a, b in zip(row, row[1:]):
                width = np.linalg.norm(b[[0, 2]] - a[[0, 2]])
                if width <= tol:
                    continue
                edge = EndSegment(a, b, inward, width, reach, tol)
                for knots, lifts, deck in _deck_runs(meshes, path, fid, edge, op, gone):
                    refs, shared = _approach(meshes, edge, knots)
                    if not refs:
                        continue
                    _support_faces(support, refs, deck, meshes)
                    if not shared.all():
                        common = lifts[shared].copy()
                        if "bank" in op:
                            # The bank pivots on the road axis. Keep the centre height as well as the
                            # cross slope when the approach has a single edge across that axis.
                            middle = width / 2
                            common += np.interp(middle, knots, lifts) - np.interp(middle, knots[shared], common)
                        knots, lifts = knots[shared], common
                        for i, k, at, old in deck:
                            _keep(best, i, k, 0., np.interp(at, knots, lifts)-old, np.zeros(2))
                    ground, lifts_on_ground = _apply_run(meshes, edge, knots, lifts, ideal, field, op, refs, best)
                    _paint(path, meshes, ground, lifts_on_ground, edge, knots, field, op, best, road_ids, gone)
                    _bind_rim(meshes, edge, knots, lifts, field, op, best)
        if support:
            _deck_paint(file, path, scan, road_ids, op, field, best, support, gone)
    _store(op, best, support, scan, road_ids, gone)


def _store(op, best, support, scan, road_ids, gone):
    """Merge each source vertex once and keep compact face runs for future attached kerbs and stitches."""
    grouped = {}
    for (i, k), (_, dy, grad) in best.items():
        if abs(dy) >= .0005 or np.max(np.abs(grad)) > 1e-6:
            grouped.setdefault(i, {})[k] = (dy, grad)
    for i, edits in grouped.items():
        rows = {r[0]:r for r in op["mesh_offsets"].get(str(i), [])}
        for k, (dy, grad) in edits.items():
            _, mm, gx, gz = rows.get(k, [k, 0, 0, 0])
            rows[k] = [k, mm + round(float(dy)*1000), round(gx+float(grad[0]), 7), round(gz+float(grad[1]), 7)]
        op["mesh_offsets"][str(i)] = [rows[k] for k in sorted(rows)]
    if grouped:
        # A kerb or stitch can be added after this edit. Retain its supporting source faces by
        # number, so Save can sample the same piecewise planar displacement without the build files.
        surfaces = []
        for i, numbers in support.items():
            faces = sorted(numbers)
            if gone and i in gone:
                faces = np.flatnonzero(~gone[i])[faces].tolist()
            surfaces.append({"mesh": scan["meshes"][i]["name"],
                             "faces": tracksurfaces._joined((k, 1) for k in faces)})
        op["joint_support"] = {"roads": sorted(set(road_ids)), "surfaces": surfaces}


def follower(path, scan, op, ordinary):
    """Extra displacement above the raster at a kerb or stitch, from its supporting source triangle."""
    field = trackheights.Field([op])
    by_name = {m["name"]: i for i, m in enumerate(scan["meshes"])}
    triangles, shifts = [], []
    with open(path, "rb") as file:
        for entry in op["joint_support"]["surfaces"]:
            i = by_name.get(entry["mesh"])
            if i is None:
                raise trackheights.InTheWay("The road surface changed: mark the road again")
            vertices, faces = kn5.mesh_arrays(file, scan["meshes"][i])
            pos = vertices["pos"].astype(float)
            delta = _offsets(op, i, len(pos))[:, 0]
            if objectlist.kind_of(entry["mesh"]) == "ground":
                delta += field.at(pos[:, 0], pos[:, 2])[0]
            for start, count in entry["faces"]:
                if start + count > len(faces):
                    raise trackheights.InTheWay("The road surface changed: mark the road again")
                part = faces[start:start+count]
                triangles.extend(pos[part])
                shifts.extend(delta[part])
    source = np.asarray(triangles)
    if not len(source):
        return lambda xy, y: ordinary(xy)
    lo, hi = source[:, :, [0,2]].min(1), source[:, :, [0,2]].max(1)
    low, high = lo.min(0), hi.max(0)
    displacement = source.copy()
    displacement[:, :, 1] = shifts

    def at(xy, y):
        result = ordinary(xy)
        reached = np.flatnonzero(((low <= xy) & (xy <= high)).all(1))
        raster = field.at(*xy[reached].T)[0]
        for k, base in zip(reached, raster):
            nearest = trackband.CELL_LEVELS_M  # room for the raised kerb profile, away from a lower crossing
            for j in np.flatnonzero(((lo <= xy[k]) & (xy[k] <= hi)).all(1)):
                inside, floor = roadsurfaces._plane(source[j], *xy[k])
                if inside and abs(y[k]-floor) < nearest:
                    nearest = abs(y[k]-floor)
                    result[k] = roadsurfaces._plane(displacement[j], *xy[k])[1] - base
        return result
    return at
