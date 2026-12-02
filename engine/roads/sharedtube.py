"""Common vaults and their floors, before tile clipping, in the anchor frame."""

from dataclasses import dataclass
from itertools import combinations

import numpy as np
import roadmesh

from .decks import _EndJoin
from .rows import continuations
from .walks import clip_polyline


@dataclass
class SharedTube:
    indices: list  # carriageways from right to left in the common drawing direction
    reversed: list  # input line runs against that direction
    rows: np.ndarray  # station, carriageway, left/axis/right, ENU
    tails: list  # open floor rows before and after the vault, per carriageway
    spans: list  # covered arc on the original line, in its own direction
    limits: list  # carriageways whose mapped end determines each portal

    @property
    def outer(self):
        return self.rows[:, [-1, 0], [0, 2]]

    @property
    def mid(self):
        return self.outer.mean(1)


def _arc(line):
    """Horizontal arc lengths of the line vertices. Pure."""
    return np.r_[0.0, np.linalg.norm(np.diff(line[:, :2], axis=0), axis=1).cumsum()]


def _unit(v):
    """Unit vectors along the last axis, zero for zero-length vectors. Pure."""
    return v / np.maximum(np.linalg.norm(v, axis=-1, keepdims=True), 1e-12)


def _interp(line, positions):
    """Interpolate a polyline at fractional vertex indices. Pure."""
    return np.column_stack([np.interp(positions, np.arange(len(line)), dim) for dim in line.T])


def _floor(part, bank, ends):
    """Mapped left edge, axis and right edge at their banked heights. Pure."""
    _, spec, xy, z, _ = part
    axis = np.column_stack((xy, z))
    normal = roadmesh._normals(axis[:, :2])
    offset = np.c_[normal, np.zeros(len(z)) if bank is None else bank] * (spec.width / 2)
    rows = np.stack((axis + offset, axis, axis - offset), axis=1)
    for at, end in zip((0, -1), ends):
        if end is not None:
            rows[at, [0, 2]] = end
            rows[at, 1] = np.mean(end, axis=0)
    return rows


def _front(floors):
    """First fully supported transverse section and its intersection with each floor column. Pure."""
    ends = np.asarray([rows[0, :, :2] for rows in floors])
    across = _unit(ends[:, 0] - ends[:, 2])
    inward = across[:, [1, 0]] * [1, -1]
    # All floors use the same drawing direction, including when we read them from the far end.
    for j, rows in enumerate(floors):
        if inward[j] @ (rows[1, 1, :2] - rows[0, 1, :2]) < 0:
            inward[j] *= -1
    along = _unit(inward.sum(0))
    cos = inward @ along
    if cos.min() <= 0:
        return None
    lateral = np.array([-along[1], along[0]])
    # Intersect the two side lines of the entire opening with each mapped terminal plane.
    # A centre-only test leaves the acute corner of a skew portal over the approach.
    origin = ends[:, 1].mean(0)
    offsets = (ends - origin) @ lateral
    sides = np.array([offsets.min() - roadmesh.TUNNEL_SHOULDER, offsets.max() + roadmesh.TUNNEL_SHOULDER])
    distances = (((ends[:, 1] - origin) * inward).sum(1)[:, None] - (inward @ lateral)[:, None] * sides) / cos[:, None]
    depth = distances.max()
    limit = np.flatnonzero(np.isclose(distances.max(1), depth, atol=1e-7, rtol=0)).tolist()
    cuts = []
    for rows in floors:
        t = (rows[:, :, :2] - origin) @ along - depth
        inside = t >= -1e-8
        if not inside.any(axis=0).all():
            return None
        j = inside.argmax(axis=0)
        before = np.maximum(0, j - 1)
        a, b = t[before, np.arange(3)], t[j, np.arange(3)]
        f = np.clip(-a / np.maximum(b - a, 1e-12), 0, 1)
        cuts.append(before + (j - before) * f)
    return np.array(cuts), limit


def _sections(floors, starts, stops):
    """All knots of the clipped columns on common fractional arc stations. Pure."""
    columns = []
    for rows, start, stop in zip(floors, starts, stops):
        # All three columns pass an original cross section at the same station. Measuring arc
        # independently along each edge would shear those rows on the inside of a bend.
        reference = _arc(rows[:, 1])
        for line, a, b in zip(rows.transpose(1, 0, 2), start, stop):
            points = np.r_[a, np.arange(np.floor(a) + 1, np.ceil(b)), b]
            xyz = _interp(line, points)
            arc = np.interp(points, np.arange(len(rows)), reference)
            columns.append((xyz, (arc - arc[0]) / max(arc[-1] - arc[0], 1e-12)))
    knots = np.unique(np.concatenate(([0.0, 1.0], *[s for _, s in columns])))
    knots = knots[np.r_[np.diff(knots) > 1e-9, True]]
    result = [np.column_stack([np.interp(knots, s, dim) for dim in xyz.T]) for xyz, s in columns]
    return np.stack(result, axis=1).reshape(len(knots), len(floors), 3, 3)


TAIL_MIN_M = 0.5    # m along the road: an open floor shorter is the seam's sideways step at the front, no floor a wheel
                    # needs; open to the sky, the terrain cut took the hill over it, a 5 m needle in the mouth
                    # (Grafenstein's A2 at 900 and 2343 m: 3 cm long, 1 m wide). The approach binds to the vault's row.


def _open_floor(tail, along):
    """tail (rows, 3, 3), the open floor before a vault, or None when no column of it reaches TAIL_MIN_M along the
    road's direction along (2,). Pure."""
    along = along / max(np.linalg.norm(along), 1e-12)
    return tail if np.abs((tail[-1, :, :2] - tail[0, :, :2]) @ along).max() >= TAIL_MIN_M else None


def _plan(parts, indices, banks, connected):
    """Build common floor rows and open tails for a laterally adjacent set of parts. Pure."""
    floors, reverse = [], []
    for i in indices:
        xy = np.asarray(parts[i][2])
        floor = _floor(parts[i], banks[i], [connected.get((i, e)) for e in (0, 1)])
        if not floors:
            rev = tuple(xy[0]) > tuple(xy[-1])
        else:
            ends = floors[0][[0, -1], 1, :2]
            rev = np.linalg.norm(xy[[-1, 0]] - ends, axis=1).sum() < np.linalg.norm(xy[[0, -1]] - ends, axis=1).sum()
        floors.append(floor[::-1, ::-1] if rev else floor)
        reverse.append(bool(rev))
    left = _unit(floors[0][0, 0, :2] - floors[0][0, 2, :2])
    order = sorted(range(len(indices)), key=lambda j: floors[j][0, 1, :2] @ left)
    indices, floors, reverse = ([seq[j] for j in order] for seq in (indices, floors, reverse))
    first = _front(floors)
    last = _front([f[::-1] for f in floors])
    if first is None or last is None:
        return None
    start, begin_limits = first
    stop = np.array([len(f) - 1 for f in floors])[:, None] - last[0]
    if np.any(stop - start <= 1e-8):
        return None
    rows = _sections(floors, start, stop)
    tails, spans = [], []
    shorter = min(_arc(f[:, 1])[-1] for f in floors)
    for j, (f, a, b) in enumerate(zip(floors, start, stop)):
        arc = _arc(f[:, 1])
        lo, hi = np.interp([a[1], b[1]], np.arange(len(f)), arc)
        # Require sustained overlap along the shorter mapped part. The open end of the
        # longer carriageway can extend well past its neighbour (Weblinger).
        if hi - lo < 0.8 * shorter:
            return None
        spans.append((arc[-1] - hi, arc[-1] - lo) if reverse[j] else (lo, hi))
        tails.append(
            [
                _open_floor(_sections([f], [np.zeros(3)], [a])[:, 0], f[1, 1, :2] - f[0, 1, :2])
                if a.max() > 1e-8 else None,
                _open_floor(_sections([f], [b], [np.full(3, len(f) - 1)])[:, 0], f[-1, 1, :2] - f[-2, 1, :2])
                if b.min() < len(f) - 1 - 1e-8 else None,
            ]
        )
    for j in range(len(floors) - 1):
        r, l = rows[:, j], rows[:, j + 1]
        normal = _unit(l[:, 0, :2] - l[:, 2, :2])
        gap = ((l[:, 2, :2] - r[:, 0, :2]) * normal).sum(1)
        sep = ((l[:, 1, :2] - r[:, 1, :2]) * normal).sum(1)
        length = np.diff(_arc((r[:, 1] + l[:, 1]) / 2))
        # Two shoulders plus the metre of concrete between their shells is the physical
        # overlap criterion. Beyond the bridge median limit two distinct bores are warranted.
        overlap = (gap[:-1] + gap[1:]) / 2 < 2 * roadmesh.TUNNEL_SHOULDER + 1.0
        if (
            sep.min() <= 0
            or abs(r[:, 1, 2] - l[:, 1, 2]).max() > 2.0
            or gap.max() > roadmesh.MEDIAN_JOIN_M
            or length[overlap].sum() < 0.8 * length.sum()
        ):
            return None
        seam = (r[:, 0] + l[:, 2]) / 2
        r[:, 0] = l[:, 2] = seam
    for j, (before, after) in enumerate(tails):
        if before is not None:
            before[-1] = rows[0, j]
        if after is not None:
            after[0] = rows[-1, j]
    return SharedTube(indices, reverse, rows, tails, spans, [begin_limits, last[1]])


def twin_tunnels(parts, banks=None, connected=None):
    """Shared vaults for finite mapped tunnel floors, independent of enumeration and digitisation. Pure."""
    banks = [None] * len(parts) if banks is None else banks
    indices = sorted(
        (i for i, p in enumerate(parts) if len(p[2]) >= 2 and np.isfinite(p[3]).all()), key=lambda i: str(parts[i][0])
    )
    if len(indices) < 2:
        return []
    if connected is None:
        shared = continuations(
            [(np.column_stack((parts[i][2], parts[i][3])), parts[i][1].width / 2, banks[i]) for i in indices]
        )
        connected = {(indices[j], e): row for (j, e), row in shared.items()}
    groups = {i: [i] for i in indices}
    plans = {}
    for i, j in combinations(indices, 2):
        a, b = groups[i], groups[j]
        if a is b:
            continue
        fa, sa, xa = parts[i][:3]
        fb, sb, xb = parts[j][:3]
        if str(fa).split("#")[0] == str(fb).split("#")[0]:
            continue
        ea, eb = np.asarray(xa)[[0, -1]], np.asarray(xb)[[0, -1]]
        if np.linalg.norm(ea[:, None] - eb, axis=2).min() < _EndJoin().tol:
            continue
        reach = (sa.width + sb.width) / 2 + roadmesh.MEDIAN_JOIN_M
        if (np.max(xa, axis=0) + reach < np.min(xb, axis=0)).any() or (
            np.max(xb, axis=0) + reach < np.min(xa, axis=0)
        ).any():
            continue
        merged = sorted(a + b, key=lambda k: str(parts[k][0]))
        plan = _plan(parts, merged, banks, connected)
        if plan is not None:
            for group in (a, b):
                plans.pop(tuple(group), None)
            plans[tuple(merged)] = plan
            for k in merged:
                groups[k] = merged
    return list(plans.values())


def strip_samples(edges, px, py, margin):
    """Point indices, floor heights and arc positions inside a row strip with a side margin. Pure."""
    mid = edges.mean(1)
    arc = _arc(mid)
    delta = edges[:, 0] - edges[:, 1]
    sides = (
        edges
        + np.array([1.0, -1.0])[None, :, None]
        * margin
        * (delta / np.maximum(np.linalg.norm(delta[:, :2], axis=1, keepdims=True), 1e-12))[:, None, :]
    )
    points = np.column_stack((px, py))
    near = np.flatnonzero(((points >= sides[:, :, :2].min((0, 1))) & (points <= sides[:, :, :2].max((0, 1)))).all(1))
    q = points[near]
    height = np.full(len(q), np.nan)
    along = np.empty(len(q))
    for j in range(len(sides) - 1):
        quad = sides[j : j + 2].reshape(4, 3)
        ids = np.flatnonzero(((q >= quad[:, :2].min(0)) & (q <= quad[:, :2].max(0))).all(1))
        if not len(ids):
            continue
        station = np.repeat(arc[j : j + 2], 2)
        for tri in ([0, 1, 3], [0, 3, 2]):
            a, b, c = quad[tri]
            v, w = b - a, c - a
            det = v[0] * w[1] - v[1] * w[0]
            if abs(det) < 1e-12:
                continue
            x, y = (q[ids] - a[:2]).T
            u, t = (x * w[1] - y * w[0]) / det, (v[0] * y - v[1] * x) / det
            inside = (u >= -1e-10) & (t >= -1e-10) & (u + t <= 1 + 1e-10)
            k = ids[inside]
            height[k] = a[2] + u[inside] * v[2] + t[inside] * w[2]
            aa, bb, cc = station[tri]
            along[k] = aa + u[inside] * (bb - aa) + t[inside] * (cc - aa)
    hit = np.isfinite(height)
    return near[hit], height[hit], along[hit], arc[-1]


def tile_rows(axis, rows, box):
    """Clip all columns together at exactly the same fraction along the owning axis. Pure."""
    data = np.column_stack((axis[:, :2], np.arange(len(axis)), rows.reshape(len(rows), -1)))
    for piece in clip_polyline(data, *box):
        if np.linalg.norm(np.diff(piece[:, :2], axis=0), axis=1).sum() < 1e-8:
            continue
        if np.all(piece[:, 0] == box[2]) or np.all(piece[:, 1] == box[3]):
            continue
        yield (
            piece[:, 3:].reshape((-1, *rows.shape[1:])),
            [abs(piece[0, 2]) < 1e-8, abs(piece[-1, 2] - len(rows) + 1) < 1e-8],
        )
