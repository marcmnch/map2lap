"""Auto-Stitch: full-width stitches at bridge and tunnel ends along a built route, written into the finished kn5.

The build option (app/buildoptions.py) runs it once after the converter. Each structure end the route crosses, grouped with
short open road and short structures, gets one Stitch road (app/trackstitch.py) between ten clean metres on each side,
when its measured driving surface gets better and no check refuses it. The stitched road is the built track: the Editor
has no auto stitches to select, delete or undo. The cut source faces stay as zero-area triangles, so every source mesh
keeps its number, face order and vertices, and the Editor's face-indexed build facts (road owners, object list) still hold.
The new surfaces and cut remainders are appended meshes, as an Editor Save writes them; the build facts name their roads
(editorinfo.stitch_roads), so the Editor's road tools read and move them as those roads' surface.
tools/auto_stitch.py proposes the same stitches on an installed track without writing it.
"""
import json
import os

import numpy as np

from app import builtroad, trackstitch
from track import editorinfo, kn5, objectlist

# Distances along the driven carriageway, in metres. At the limit a 25 m gap joins;
# a 50 m structure supplies its own clean endpoint. Consecutive shorter structures may form one repair.
CLEAN_M = 10
GROUND_GAP_M = 25
SHORT_STRUCTURE_M = 50
DEFECT_M = 0.03         # a 3 cm departure from the line between neighbours 1 m away: a short step on a grade
# Across the road, measured like tools/measure.py: a lane height off the least-squares line across the carriageway.
# A stitch that deepens that warp by more than the along-road defect, or adds rows over measure's 10 cm limit,
# twists a car across its track (Royal View Road: 12 -> 19 cm) and is refused.
EDGE_M = 0.10
# Terrain over the new surface, measured like tools/measure.py's ground over a deck: a terrain point at most 1 m above
# the driving surface under it (further above it is a hillside beside another level). A stitch is refused where it leaves
# terrain standing higher than over the old deck: inside its surface more than 2 cm, terrain through the road (Rechberg
# at 356 m: the ground under the span 54 cm over a lowered deck end); on its cut edge more than 10 cm, a step at the road
# edge (Friedensbrücke at 313 m: 16.5 cm, Auckland at 1050 m: 42 cm). Up to measure's 10 cm limit across the carriageway,
# below a kerb's height, such a step is ridden over like a verge lip; the measured test tracks have many of 2-9 cm.
OVER_M = 0.02
STEP_M = 0.10
OVER_NEAR_M = 1.0
EDGE_BAND_M = 0.1       # terrain corners this close to the cut edge belong to the step there
ON_EDGE_M = 0.01        # split corners on the cut edge, written in float32, move about a millimetre on a distant tile
# End options only lengthen the range, so what refuses one inside it stays: refused for the very same reason (its
# value too) this often in a row, the rest of a join's up to 31 options are not tried (Daluis 2439 m: 21 options, all
# "terrain stands 13 cm over the new surface's edge").
SAME_REFUSALS = 3


def crossings(route, row):
    """Route distances where the horizontal route crosses the built end row in its road direction. Pure."""
    def cross(a, b):
        return a[..., 0] * b[..., 1] - a[..., 1] * b[..., 0]

    a, b = row[:, :2]
    edge = b - a
    legs = np.diff(route, axis=0)
    lengths = np.linalg.norm(legs, axis=1)
    den = cross(legs, edge)
    with np.errstate(divide="ignore", invalid="ignore"):
        t = cross(a - route[:-1], edge) / den
        u = cross(a - route[:-1], legs) / den
    # An end row spans the carriageway. A route running mostly along the row is crossing the road sideways.
    aligned = abs(den) > lengths * np.linalg.norm(edge) / np.sqrt(2)
    k = np.flatnonzero((t >= 0) & (t < 1) & (u >= 0) & (u <= 1) & aligned)
    return (trackstitch._distances(route)[k] + t[k] * lengths[k]).tolist()


def candidates(tiles, route):
    """Ground-facing end rows crossing route, deduplicated across tiles. tiles: the build's tiles folder; route: its
    anchor route (x east, y north)."""
    found, seen = [], set()
    distances = trackstitch._distances(route)
    for path in sorted(tiles.glob("roads_*.json")):
        for chunk in json.loads(path.read_bytes()).get("editor", {}).get("chunks", []):
            for end, terminal in enumerate(chunk.get("ground_ends", [])):
                if not terminal:
                    continue
                row = np.asarray(chunk["end_rows"][end])
                centre = np.mean(row, axis=0)
                key = (chunk["fid"], *centre.round(3))
                if key in seen:
                    continue
                seen.add(key)
                for station in crossings(route, row):
                    k = min(np.searchsorted(distances, station, side="right") - 1, len(route) - 2)
                    line = np.asarray(chunk["n"])[:, :2]
                    inward = line[-2] - line[-1] if end else line[1] - line[0]
                    entering = bool((route[k + 1] - route[k]) @ inward > 0)
                    found.append(dict(m=station, entering=entering, fid=chunk["fid"], height=float(centre[2]),
                                      kind="tunnel" if chunk.get("tunnel") else "bridge"))
    return sorted(found, key=lambda item: item["m"])


def defects(heights, step=1.):
    """Faulty rows of driving heights (rows, lanes) sampled every step metres. Pure."""
    # Sharp intentional crests can also trigger this, hence the structure-end and improvement checks.
    bad = ~np.isfinite(heights).all(axis=1)
    stride = round(1 / step)
    residual = np.abs(heights[stride:-stride] - (heights[:-2 * stride] + heights[2 * stride:]) / 2)
    bad[stride:-stride] |= np.any(residual > DEFECT_M, axis=1)
    return bad


def warp(heights):
    """Per row of lane heights (rows, equally spaced lanes) the largest departure from their least-squares line across;
    0 for a row with fewer than two finite lanes. Pure."""
    out = np.zeros(len(heights))
    lanes = np.arange(heights.shape[1], dtype=np.float64)
    for i, row in enumerate(heights):
        ok = np.isfinite(row)
        if ok.sum() >= 2:
            fit = np.polyval(np.polyfit(lanes[ok], row[ok], 1), lanes[ok])
            out[i] = float(np.abs(row[ok] - fit).max())
    return out


def warp_worse(before, after):
    """Whether the lane heights after (rows, lanes) warp across more than before on the same rows. Pure."""
    old, new = warp(before), warp(after)
    return bool(new.max(initial=0) > old.max(initial=0) + DEFECT_M or (new > EDGE_M).sum() > (old > EDGE_M).sum())


def structure_groups(ends):
    """Group ordered route crossings connected by short open road or a short bridge/tunnel. Pure."""
    groups = []
    for end in ends:
        if groups:
            previous = groups[-1][-1]
            length = end["m"] - previous["m"]
            ground = not previous["entering"] and end["entering"] and length <= GROUND_GAP_M
            structure = (previous["entering"] and not end["entering"] and previous["kind"] == end["kind"]
                         and length < SHORT_STRUCTURE_M)
            if ground or structure:
                groups[-1].append(end)
                continue
        groups.append([end])
    return groups


class NoCleanEnds(ValueError):
    """The current sample window lacks the required run of clean road."""


def anchors(bad, seams, step=1., *, all_joins=False):
    """Sample indices enclosing seams and at least ten metres of clean approach on each side; None when no fault lies near
    a seam and not all_joins. Pure."""
    faults = np.flatnonzero(bad)
    # A skewed deck end can put a wheel-track defect a few metres from the centre crossing.
    near = faults[np.any(np.abs(step * faults[:, None] - np.asarray(seams)) <= 4, axis=1)]
    first, last = int(np.floor(min(seams) / step)), int(np.ceil(max(seams) / step))
    if len(near):
        first, last = min(first, near[0]), max(last, near[-1])
    elif not all_joins:
        return None
    # Both end samples must also be clean, so ten metres require eleven samples at 1 m spacing.
    intervals = round(CLEAN_M / step)
    if len(bad) <= intervals:
        raise NoCleanEnds("insufficient built approach")
    runs = np.flatnonzero(np.convolve(bad.astype(int), np.ones(intervals + 1, int), "valid") == 0)
    left = runs[runs + intervals <= first]
    right = runs[runs >= last]
    if not len(left) or not len(right):
        raise NoCleanEnds("no ten continuous clean metres on both sides")
    return int(left[-1]), int(right[0] + intervals)


def end_options(ends, bad, step):
    """Endpoint pairs, extending either or both clean approaches within one additional clean run. Pure."""
    yield ends
    a, b = ends
    # Move the cut by metre rows. Stop at the first faulty row on each side; the next structure
    # is chosen by the 25 m grouping rule, so limit this local adjustment to one clean run.
    for metres in range(1, CLEAN_M + 1):
        n = round(metres / step)
        left = a >= n and not bad[a-n:a].any()
        right = b+n < len(bad) and not bad[b+1:b+n+1].any()
        if not left and not right:
            break
        if left and right:
            yield a-n, b+n
        if left:
            yield a-n, b
        if right:
            yield a, b+n


def at_station(route, distances, stations):
    """Route x/z coordinates for distances along the route. Pure."""
    return np.column_stack([np.interp(stations, distances, axis) for axis in route.T])


def checked_net(path, scan, points, group):
    """Mapped carriageway between points, rejecting a nearby parallel or crossing structure."""
    net = builtroad.pick(path, scan, points.tolist(), join_near=True)
    if any(end["fid"] not in builtroad.road_ids(net, end["kind"]) for end in group):
        raise ValueError("selected carriageway misses this structure")
    return net


def _edge_spans(edge, triangles, match_height):
    """Intervals along an XYZ edge supported by triangle planes, optionally at its height. Pure."""
    if not len(triangles):
        return []
    a, b, c = triangles.transpose(1, 0, 2)
    # Barycentric weights vary linearly along the edge. Clipping these gives the entire supported
    # interval, including a narrow slit between wheel samples or a crossing with all vertices outside.
    ab, ac = b - a, c - a
    det = ab[:, 0] * ac[:, 2] - ab[:, 2] * ac[:, 0]
    good = np.abs(det) > 1e-12
    a, ab, ac, det = a[good], ab[good], ac[good], det[good]
    p = edge[:, None, :] - a
    u = (p[:, :, 0] * ac[:, 2] - p[:, :, 2] * ac[:, 0]) / det
    v = (ab[:, 0] * p[:, :, 2] - ab[:, 2] * p[:, :, 0]) / det
    constraints = [u, v, 1 - u - v]
    if match_height:
        delta = u * ab[:, 1] + v * ac[:, 1] - p[:, :, 1]
        # A height step at the joined edge counts as a defect from the same 3 cm.
        constraints.extend([DEFECT_M + delta, DEFECT_M - delta])
    lo, hi = np.zeros(len(a)), np.ones(len(a))
    for start, end in constraints:
        slope = end - start
        crossing = np.divide(-start, slope, out=np.zeros_like(start), where=slope != 0)
        lo = np.where(slope > 0, np.maximum(lo, crossing), lo)
        hi = np.where(slope < 0, np.minimum(hi, crossing), hi)
        hi[(slope == 0) & (start < 0)] = -1
    keep = hi > lo
    return sorted(zip(lo[keep], hi[keep]))


def edge_joined(edge, original, remains):
    """Whether the leftover collision supports every formerly covered interval along edge at its new height. Pure."""
    required = _edge_spans(edge, original, False)
    if not required:
        return True
    # A split corner is written back in KN5 float32. On distant tiles that moves even an exactly
    # coincident edge by about a millimetre. Compare interval lengths in those same coordinate units.
    extent = np.max(np.abs(edge[:, [0, 2]])).astype(np.float32)
    length = np.linalg.norm((edge[1] - edge[0])[[0, 2]])
    tolerance = 2 * float(np.spacing(extent)) / max(length, 1e-12) + 1e-10
    covered = _edge_spans(edge, remains, True)
    for start, end in required:
        for lo, hi in covered:
            if lo > start + tolerance:
                break
            start = max(start, hi)
            if start >= end - tolerance:
                break
        if start < end - tolerance:
            return False
    return True


def stitch_cut(path, scan, stitch):
    """(frame, hidden, remainders) of a stitch: its road coordinates and trackstitch._cut's faces and leftovers."""
    rows = np.asarray(stitch["rows"])
    frame = trackstitch.Frame(rows, trackstitch._widths(rows, stitch["width"]))
    return (frame, *trackstitch._cut(path, scan, stitch, frame, set(stitch["road_ids"])))


def _hidden_masks(scan, hidden):
    """{mesh number: bool per face, True for a cut face} of trackstitch's (mesh, first, count) ranges. Pure."""
    masks = {}
    for number, first, count in hidden:
        masks.setdefault(number, np.zeros(scan["meshes"][number]["indices"] // 3, bool))[first:first + count] = True
    return masks


def checked_deck_edges(path, scan, stitch, cut):
    """Check the outside collision of each foreign deck actually clipped by the full-width stitch. cut: stitch_cut's."""
    rows = np.asarray(stitch["rows"])
    own = set(stitch["road_ids"])
    _frame, hidden, remainders = cut
    deck_faces = {}
    for number, first, count in hidden:
        if scan["meshes"][number]["name"].startswith("1ROAD_deck"):
            deck_faces.setdefault(number, []).extend(range(first, first + count))
    vertices, _ = trackstitch.surface_mesh(stitch)[0]  # (at most 1 km: fewer rows than one surface mesh's CHUNK_ROWS)
    grid = vertices["pos"].astype(float).reshape(len(rows), trackstitch.COLUMNS, 3)
    rim = np.concatenate([grid[0], grid[1:, -1], grid[-1, -2::-1], grid[-2::-1, 0]])
    with open(path, "rb") as source:
        for number, faces in deck_faces.items():
            mesh = scan["meshes"][number]
            owners = trackstitch.roadsurfaces._face_owners(path, mesh["name"])
            if owners is not None:
                faces = [f for f in faces if str(owners[f]) not in own]
            if not faces:
                continue
            v, t = trackstitch._mesh_arrays(source, path, number, mesh)
            original = v["pos"][t[faces]].astype(float)
            remains = np.empty((0, 3, 3))
            if number in remainders:
                v, t = remainders[number]
                remains = v["pos"][t].astype(float)
            for a, b in zip(rim, rim[1:]):
                dx, _, dz = b - a
                # Probe 2 mm outside the exported boundary: across the join at KN5 float precision.
                outward = np.array([dz, 0., -dx]) / max(np.hypot(dx, dz), 1e-12)
                if not edge_joined(np.array([a, b]) + outward * 0.002, original, remains):
                    raise ValueError("neighbouring deck has a gap or height step at the cut edge")


def _inside(frame, points):
    """(in the footprint, cut edges and ends included; on its edge band; s; t) of [x, z] points. Pure."""
    s, t = frame.coords(points)
    half, length = frame.half_width(s), frame.s[-1]
    footprint = (s >= -ON_EDGE_M) & (s <= length + ON_EDGE_M) & (np.abs(t) <= half + ON_EDGE_M)
    edge = footprint & ((np.abs(t) >= half - EDGE_BAND_M) | (s <= EDGE_BAND_M) | (s >= length - EDGE_BAND_M))
    return footprint, edge, s, t


def _standing(over):
    """The most terrain stands over a surface, up to OVER_NEAR_M, else 0. Pure."""
    over = over[np.isfinite(over) & (over > 0) & (over <= OVER_NEAR_M)]
    return float(over.max()) if len(over) else 0.0


def terrain_over(frame, heights, before, after, deck):
    """(old, inside, edge): the most terrain standing over the old own deck in the footprint, and over the new surface
    inside it and on its cut edge. before/after: terrain triangle corners (n, 3) there before and after the cut; deck: the
    road's own deck triangles. Pure."""
    footprint, _edge, _s, _t = _inside(frame, before[:, [0, 2]])
    old = before[footprint]
    old_over = old[:, 1] - trackstitch._height_on(deck, old[:, [0, 2]])
    footprint, edge, s, t = _inside(frame, after[:, [0, 2]])
    new_over = after[:, 1] - trackstitch._heights_at(frame, heights, s, t)
    return _standing(old_over), _standing(new_over[footprint & ~edge]), _standing(new_over[edge])


def terrain_refusal(old, inside, edge):
    """Why terrain standing inside or on the edge of a new surface refuses its stitch (old: over the old deck), else None.
    Pure."""
    slack = 0.005                           # (float32 corners of the same terrain point)
    if inside > max(old, OVER_M) + slack:
        return f"terrain stands {inside * 100:.0f} cm over the new surface"
    if edge > max(old, STEP_M) + slack:
        return f"terrain stands {edge * 100:.0f} cm over the new surface's edge"
    return None


def checked_terrain(path, scan, stitch, cut):
    """Refuse a stitch that leaves terrain standing higher over its new surface than over the old deck. cut: stitch_cut's."""
    frame, hidden, remainders = cut
    rows = np.asarray(stitch["rows"])
    reach = max(stitch["width"]) / 2 + 2
    bounds = np.array([rows.min(axis=0) - reach, rows.max(axis=0) + reach])
    kinds = tuple(sorted({m["name"].split("_ground_")[0] + "_ground_" for m in scan["meshes"]
                          if "_ground_" in m["name"] and m["name"][:1] == "1"}))
    masks = _hidden_masks(scan, hidden)
    before, after = [np.zeros((0, 3))], [np.zeros((0, 3))]
    for number, _name, vertices, faces in (trackstitch._faces(path, scan, bounds, kinds) if kinds else ()):
        corners = vertices["pos"][faces].astype(np.float64)
        before.append(corners.reshape(-1, 3))
        kept = corners[~masks[number]] if number in masks else corners
        after.append(kept.reshape(-1, 3))
        if number in remainders:
            v, t = remainders[number]
            after.append(v["pos"][t].astype(np.float64).reshape(-1, 3))
    deck = trackstitch._tops(path, scan, bounds, stitch["road_ids"])[0]
    if reason := terrain_refusal(*terrain_over(frame, stitch["heights"], np.concatenate(before), np.concatenate(after), deck)):
        raise ValueError(reason)


def sample_group(path, scan, route, distances, group, limits, step, all_joins):
    """Read the built carriageway and locate each route crossing on the selected road."""
    xy = at_station(route, distances, limits)
    pins = np.column_stack([xy, [group[0]["height"], group[-1]["height"]]])
    net = checked_net(path, scan, pins, group)
    line = trackstitch.line_of(net)
    along = trackstitch._distances(line[:, :2])
    steps = np.arange(0, along[-1], step)
    if len(steps) <= round(CLEAN_M / step):
        raise NoCleanEnds("insufficient built approach")
    sampled = at_station(line[:, :2], along, steps)
    widths = trackstitch._widths(sampled, trackstitch.auto_width(net, line)[0])
    rows = np.column_stack([sampled, widths])
    deck, ground, _, _ = trackstitch._sample(path, scan, net, rows, widths)
    measured = np.where(np.isfinite(deck), deck, ground)
    crossings_xy = at_station(route, distances, [end["m"] for end in group])
    frame = trackstitch.Frame(sampled, widths)
    seams, lateral = frame.coords(crossings_xy)
    if np.any(np.diff(seams) <= 0) or np.any(abs(lateral) > frame.half_width(seams)):
        raise ValueError("mapped carriageway misses a route crossing")
    for seam, end in zip(seams, group):
        k = np.clip(round(seam / step), 0, len(measured) - 1)
        if abs(measured[k, 4] - end["height"]) > 1.0:
            raise ValueError("end row and driving surface on different levels")
    if len(group) > 1:
        levels = trackstitch._levels(net, frame)
        for i, (a, b) in enumerate(zip(seams, seams[1:])):
            expected = group[i]["kind"] if group[i]["entering"] else ""
            middle = (a + b) / 2
            level = next((kind for lo, hi, kind in levels if lo <= middle <= hi), None)
            if level != expected:
                raise ValueError("mapped road level differs between structure ends")
    ends = anchors(defects(measured[:, 1:-1], step), seams, step, all_joins=all_joins)
    return sampled, measured, ends


def propose(path, scan, route, distances, group, *, all_joins=False):
    """(stitch or None, details) for a connected group read from the kn5, extending the search until clean endpoints are
    measured. ValueError: the group is skipped, for the reason it says."""
    outer = np.array([group[0]["m"], group[-1]["m"]])
    # A longer group shifts the sampling origin. Interleave metre profiles on the 0.25 m grid
    # so that a slit seen at one end is less likely to fall between stations after grouping.
    step = 0.25 if len(group) > 1 else 1.0
    margin = 30  # initial sample window only; a rough approach may require a longer search
    while True:
        limits = np.clip(outer + [-margin, margin], 0., distances[-1])
        try:
            sampled, measured, ends = sample_group(path, scan, route, distances, group, limits, step, all_joins)
            break
        except NoCleanEnds:
            if limits[0] == 0 and limits[1] == distances[-1]:
                raise
            if limits[1] - limits[0] >= trackstitch.MAX_LENGTH_M:
                raise
            margin *= 2
    if ends is None:
        return None, {"status": "clean"}
    bad = defects(measured[:, 1:-1], step)
    choices = end_options(ends, bad, step) if all_joins else [ends]
    last, same = None, 0
    for pair in choices:
        try:
            return prepare_range(path, scan, route, distances, limits, group, sampled, measured, pair, step, all_joins)
        except ValueError as error:
            if pair == ends:
                original_error = error
            same = same + 1 if str(error) == last else 1
            last = str(error)
            if same >= SAME_REFUSALS:
                break
    raise original_error


def prepare_range(path, scan, route, distances, limits, group, sampled, measured, ends, step, all_joins):
    """Build one candidate strip and check its driving surface, its neighbouring collision and the terrain over it."""
    idx = list(ends)
    pins = np.column_stack([sampled[idx], measured[idx, 4]])
    selected = checked_net(path, scan, pins, group)
    stitch, _ = trackstitch.prepare(path, scan, selected)
    new_rows = np.asarray(stitch["rows"])
    new_s = trackstitch._distances(new_rows)
    if np.max(np.linalg.norm(new_rows[[0, -1]] - pins[:, :2], axis=1)) > 1:
        raise ValueError("selected range exceeds local bounds")
    source = measured[ends[0]:ends[1] + 1, 1:-1]
    at = np.linspace(0, new_s[-1], len(source))
    repaired = np.column_stack([np.interp(at, new_s, col) for col in np.asarray(stitch["heights"]).T])[:, 1:-1]
    if np.nanmax(np.abs(source - repaired)) > 0.6:
        raise ValueError("large or ambiguous height change")
    old_bad, new_bad = int(defects(source, step).sum()), int(defects(repaired, step).sum())
    if new_bad >= old_bad and (new_bad or not all_joins):
        raise ValueError("no reduction in faulty metre rows")
    if warp_worse(source, repaired):
        raise ValueError("more warp across the carriageway")
    cut = stitch_cut(path, scan, stitch)
    checked_deck_edges(path, scan, stitch, cut)
    checked_terrain(path, scan, stitch, cut)
    # Project onto the local part of the driving route, including curves and repeated visits.
    route_part_s = np.unique(np.r_[limits[0], distances[(distances > limits[0]) & (distances < limits[1])], limits[1]])
    route_part = at_station(route, distances, route_part_s)
    stations, _ = trackstitch.Frame(route_part, np.ones(len(route_part))).coords(new_rows[[0, -1]])
    return stitch, dict(status="selected", sample_m=step, length=round(float(new_s[-1]), 2), before=old_bad, after=new_bad,
                        start_m=round(float(limits[0] + stations[0]), 1), end_m=round(float(limits[0] + stations[1]), 1))


def _proposed(job):
    """propose for one group, in a pool worker: (stitch or None, details), a refusal as status "skipped"."""
    path, scan, route, distances, group, all_joins = job
    try:
        with trackstitch.meshes_kept(path):
            return propose(path, scan, route, distances, group, all_joins=all_joins)
    except ValueError as error:
        return None, dict(status="skipped", reason=str(error))


def proposals(path, scan, tiles, log=print, *, all_joins=True, jobs=1):
    """(stitches, report) for the kn5 at path with its scan, built from the tiles folder (a pathlib.Path); none for an area.
    report: per structure group its first end, the ends and the result ("selected", "clean" or "skipped" with a reason).
    jobs: processes for the groups (None: track.parallel.workers'); each group is proposed on its own, the overlap
    between their stitches is judged afterwards in route order."""
    route = json.loads((tiles / "anchor.json").read_bytes()).get("route")
    if not route:
        return [], []
    route = np.asarray(route, np.float64)
    found = candidates(tiles, route)
    route = route * [1., -1.]               # (AC: z = -north)
    distances = trackstitch._distances(route)
    groups = list(structure_groups(found))
    work = [(path, scan, route, distances, group, all_joins) for group in groups]
    from track import parallel
    n = parallel.workers(len(groups)) if jobs is None else jobs
    if n > 1 and len(groups) > 1:
        with parallel.pool(n) as pool:
            results = list(pool.map(_proposed, work))
    else:
        results = [_proposed(job) for job in work]
    stitches, report = [], []
    for group, (stitch, details) in zip(groups, results):
        if stitch:
            if any(trackstitch.meets(stitch, old) for old in stitches):
                details = dict(status="skipped", reason="overlapping proposal needs joint evaluation")
            else:
                stitch["id"] = f"auto-{len(stitches) + 1}"
                stitches.append(stitch)
        report.append({**group[0], "ends": group, **details})
        log(f"Auto-Stitch {group[0]['m']:.0f} m {group[0]['kind']}: {details.get('reason', details['status'])}")
    return stitches, report


def _object_list(kn5_path):
    """(objects, TreeFX section) of the object list bound to this state of the kn5, None without one."""
    try:
        with open(os.path.join(os.path.dirname(kn5_path), objectlist.FILE), encoding="utf-8") as f:
            listed = json.load(f)
    except FileNotFoundError:
        return None
    return (listed["objects"], listed.get("treefx")) if listed.get("kn5") == objectlist.state_of(kn5_path) else None


def written(kn5_path, scan, stitches, parts):
    """Rewrite the kn5 at kn5_path (scan: its scan) with stitches: their cut faces collapsed, their meshes appended, and its
    object list and Editor build facts bound to the new file. parts: the converter's part files."""
    extended = scan
    for first in range(0, len(stitches), trackstitch.MAX_STITCHES):     # (an Editor draft's limit; a long route has more)
        extended = trackstitch.extend(kn5_path, extended, stitches[first:first + trackstitch.MAX_STITCHES])
    listed = _object_list(kn5_path)
    added = extended["meshes"][len(scan["meshes"]):]
    temporary = os.path.join(os.path.dirname(kn5_path), ".map2lap_autostitch.tmp")
    try:
        kn5.without_faces(kn5_path, temporary, _hidden_masks(scan, extended["wall_hidden"]), added=added, collapse=True)
        os.replace(temporary, kn5_path)
    finally:
        if os.path.exists(temporary):
            os.remove(temporary)
    if listed is not None:
        objectlist.write(kn5_path, *listed)
    # The Editor's road tools read and move the stitched surfaces as their roads' own (editorinfo.stitch_roads).
    editorinfo.install(kn5_path, parts, {mesh["name"]: list(mesh["road_ids"]) for mesh in added})


def bake(kn5_path, tiles, parts, log=print):
    """Auto-Stitch the finished kn5 at kn5_path, built from the tiles folder (a pathlib.Path) and part files parts.
    Returns proposals' report."""
    scan = kn5.scan(kn5_path)
    stitches, report = proposals(kn5_path, scan, tiles, log, jobs=None)
    if stitches:
        written(kn5_path, scan, stitches, parts)
    log(f"Auto-Stitch: {len(stitches)} stitches at {len(report)} structure joins")
    return report
