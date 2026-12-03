"""Canonical cross sections at mapped ground-to-structure connections."""
import collections

import numpy as np

EndRow = collections.namedtuple("EndRow", "centre normal half z bank")


def end_leg(xy, at):
    """The unit direction (2,) of a line's (k, 2+) first (at 0) or last (at -1) leg of any length, in the line's own
    direction, or None. Pure."""
    legs = np.diff(np.asarray(xy, np.float64)[:, :2], axis=0)
    legs = legs[np.hypot(*legs.T) > 1e-9] if len(legs) else legs
    if not len(legs):
        return None
    leg = legs[0] if at == 0 else legs[-1]
    return leg / np.hypot(*leg)


def end_row(xy, z, at, half, bank=0.0):
    """The EndRow of a part (line xy (k, 2+), top heights z (k,)) at its start (at 0) or end (at -1), half m either
    side, its cross slope bank (m per m toward the line's left); None for a line without length. Pure."""
    d = end_leg(xy, at)
    if d is None:
        return None
    return EndRow(np.asarray(xy, np.float64)[at, :2].copy(), np.array([-d[1], d[0]]), float(half),
                  float(np.asarray(z, np.float64)[at]), float(bank))


def row_ends(row):
    """(left (3,), right (3,)) of an EndRow: its two edge points at their heights. Pure."""
    left, right = row.centre + row.normal * row.half, row.centre - row.normal * row.half
    return np.r_[left, row.z + row.bank * row.half], np.r_[right, row.z - row.bank * row.half]


def continuations(parts, max_gap=0.):
    """Shared left/right edges of continuing (axis, half width, banks) parts. Pure."""
    entries = []
    groups = collections.defaultdict(list)
    for i, (axis, half, bank) in enumerate(parts):
        for end, at in enumerate((0, -1)):
            row = end_row(axis, axis[:, 2], at, half, 0. if bank is None else bank[at])
            if row is not None:
                groups[tuple(row.centre)].append(len(entries))
                entries.append((i, end, row))
    candidates = []
    nearby = collections.Counter()
    bins = collections.defaultdict(list)
    for j, (i, end, a) in enumerate(entries):
        if max_gap:
            x, y = np.floor(a.centre / max_gap).astype(int)
            neighbours = [k for dx in (-1, 0, 1) for dy in (-1, 0, 1) for k in bins[x+dx, y+dy]]
            bins[x, y].append(j)
        else:
            neighbours = groups[tuple(a.centre)]
        for k in neighbours:
            other, far, b = entries[k]
            sign = 1 if end != far else -1
            alignment = sign * np.dot(a.normal, b.normal)
            if k >= j or i == other or alignment <= .9 or abs(a.z-b.z) > .3:
                continue
            gap = a.centre - b.centre
            distance = np.linalg.norm(gap)
            if distance:
                # Bridge ends may stop short of one another. Only close a longitudinal
                # gap between facing ends. A parallel lane or an arm at a mapped fork
                # already has its own endpoint and must retain its own surface.
                outward = np.array([b.normal[1], -b.normal[0]]) * (1 if far else -1)
                facing = np.array([a.normal[1], -a.normal[0]]) * (-1 if end else 1)
                if (distance > max_gap or gap @ outward <= abs(gap @ b.normal)
                        or gap @ facing <= abs(gap @ a.normal) or
                        len(groups[tuple(a.centre)]) > 1 or len(groups[tuple(b.centre)]) > 1):
                    continue
                nearby.update((j, k))
            candidates.append((distance, -alignment, j, k, sign))
    result = {}
    for distance, _, j, k, sign in sorted(candidates):
        i, end, a = entries[j]
        other, far, b = entries[k]
        if (i, end) in result or (other, far) in result or (distance and max(nearby[j], nearby[k]) > 1):
            continue
        normal = a.normal + sign*b.normal
        normal /= np.linalg.norm(normal)
        half = (a.half + b.half) / (2 * np.dot(normal, a.normal))
        shared = EndRow((a.centre+b.centre)/2, normal, half, (a.z+b.z)/2, (a.bank+sign*b.bank)/2)
        edge = np.asarray(row_ends(shared)).tolist()
        result[i, end] = edge
        result[other, far] = edge if sign == 1 else edge[::-1]
    return result


def attach_rows(chunk, piece, axis, half, banks, terminals, connected=(None, None), cut_normals=None):
    """Attach terminal rows or the full bridge axis's cross direction at a cut, before centreline rounding."""
    rows = [None, None]
    ground = [False, False]
    for i, at in enumerate((0, -1)):
        if not np.allclose(piece[at], axis[at], atol=1e-8, rtol=0):
            if cut_normals is not None:
                chunk.setdefault("cut_normals", [None, None])[i] = cut_normals[at].tolist()
            continue
        if connected[i] is not None:
            rows[i] = connected[i]
            chunk["n"][at] = np.mean(rows[i], axis=0).tolist()
            delta = np.subtract(*rows[i])
            bank = float(delta[2] / np.linalg.norm(delta[:2]))
            if bank or "bank" in chunk:
                chunk.setdefault("bank", [0.] * len(piece))[at] = bank
            continue
        if not terminals[i]:
            continue
        ground[i] = True
        row = end_row(axis, axis[:, 2], at, half, 0. if banks is None else banks[at])
        if row is not None:
            rows[i] = [p.tolist() for p in row_ends(row)]
            chunk["n"][at] = axis[at].tolist()
    if any(r is not None for r in rows):
        chunk["end_rows"] = rows
        chunk["ground_ends"] = ground
