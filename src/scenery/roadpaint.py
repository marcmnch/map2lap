"""Rasterize ground-road paint up to the end rows of bridge decks and tunnel floors."""
from collections import defaultdict

import numpy as np

import fast
import roads


def end_rows(chunks):
    """Ground-facing end rows from road tile chunks, with their road ID, the floor's axis end where the approach
    arrives (a shared bore's seam moves a row's inner corner: its middle lay 0.14 m off the road's end at Grafenstein's
    A2, the cut missed it and the approach's round end painted a half disc of asphalt over the portal) and deckward
    normal. Pure."""
    rows = []
    for chunk in chunks:
        for end, terminal in enumerate(chunk.get("ground_ends", ())):
            if not terminal:
                continue
            edge = np.asarray(chunk["end_rows"][end], np.float64)
            a, b = edge[:, :2]
            centre = np.asarray(chunk["n"], np.float64)[-1 if end else 0, :2]
            tangent = b - a
            normal = np.array([-tangent[1], tangent[0]])
            inside = roads.end_leg(chunk["n"], -1 if end else 0)
            if inside is None:
                continue
            direction = np.sign(normal @ inside) * (-1 if end else 1)
            if direction:
                if chunk.get("floor_rows"):
                    edge = np.asarray(chunk["floor_rows"][-1 if end else 0], np.float64)
                rows.append((chunk["fid"], centre, direction * normal / np.linalg.norm(normal),
                             bool(chunk.get("tunnel")), edge))
    return rows


def _strip_edges(edge, inward, line, half):
    """Banked pieces of the floor edge within the painted approach line's half width. Pure."""
    along = line[1] - line[0]
    along /= np.linalg.norm(along)
    side = np.array([-along[1], along[0]])
    # Follow the approach at a skew joint so the back of the strip also fits its width.
    direction = along if along @ inward > 0 else -along
    for a, b in zip(edge, edge[1:]):
        offset, span = (a[:2]-line[0]) @ side, (b[:2]-a[:2]) @ side
        if abs(span) < 1e-10:
            if abs(offset) <= half:
                yield a, b, direction
            continue
        lo, hi = sorted(((-half-offset)/span, (half-offset)/span))
        lo, hi = max(0., lo), min(1., hi)
        if lo < hi:
            yield a + lo*(b-a), a + hi*(b-a), direction


def terminal_cuts(segs, widths, rings, rows, x0, y1, sp, *, asphalt=None, strips=None):
    """Paint half-planes per approach segment in tile pixels. Append the matched asphalt end rows to strips in ENU."""
    cuts = defaultdict(list)
    if not rows:
        return cuts
    owners, centres, inward, tunnels, edges = zip(*rows)
    origins = (np.asarray(centres) - (x0, y1)) * (1., -1.) / sp
    normals = np.asarray(inward) * (1., -1.)
    owners, tunnels = np.asarray(owners), np.asarray(tunnels)
    offset = 0
    for fid, count in rings:
        indices = range(offset, offset + count)
        offset += count
        if fid is None or not count:
            continue  # Ramp wedges are already filled junction surfaces.
        ring = segs[indices.start:indices.stop]
        legs = ring[:, 2:] - ring[:, :2]
        usable = np.flatnonzero(np.any(legs != 0, axis=1))
        if not len(usable):
            continue
        for start in (True, False):
            order = indices if start else indices[::-1]
            end = ring[0, :2] if start else ring[-1, 2:]
            direction = -legs[usable[0]] if start else legs[usable[-1]]
            delta = end - origins
            # A shared map endpoint can start a different feature. Half a texel absorbs
            # coordinate rounding. An extended portal can fall within its own approach.
            coincident = (delta * delta).sum(axis=1) <= 0.5**2
            along = (delta * normals).sum(axis=1)
            across = abs(delta[:, 0] * normals[:, 1] - delta[:, 1] * normals[:, 0])
            extended = tunnels & (owners == fid) & (along > 0) & (along <= roads.PORTAL_EXTEND_MAX_M / sp)
            matches = (normals @ direction > 0) & (coincident | (extended & (across < widths[order[0]])))
            for j in np.flatnonzero(matches):
                origin, normal = origins[j], normals[j]
                segment = indices[usable[0] if start else usable[-1]]
                if not coincident[j]:
                    # The same feature can emerge from a short tunnel within the extension
                    # distance. Its next ground piece never crosses this portal's row.
                    points = ring[:, :2] if start else ring[::-1, 2:]
                    points = np.vstack((points, ring[-1, 2:] if start else ring[0, :2]))
                    depth = (points - origin) @ normal
                    outside = np.flatnonzero(depth <= 0)
                    if not len(outside):
                        continue
                    k = outside[0]
                    fraction = depth[k-1] / (depth[k-1] - depth[k])
                    crossing = points[k-1] + fraction * (points[k] - points[k-1])
                    if np.linalg.norm(crossing - origin) > widths[order[k-1]]:
                        continue
                    segment = order[k-1]
                if strips is not None and asphalt[segment]:
                    # Restrict the material to the painted approach's width, even at a wider deck.
                    line = segs[segment].reshape(2, 2) * [sp, -sp] + [x0, y1]
                    strips.extend(_strip_edges(edges[j], inward[j], line, widths[segment]*sp))
                plane = (*origin, *normal)
                for i in order:
                    # Short curve segments before the last one can paint past the row too.
                    depths = (segs[i].reshape(2, 2) - origin) @ normal
                    if depths.max() < -widths[i] - 0.5:
                        break
                    cuts[i].append(plane)
    return cuts


def _coverage(shape, segs, widths):
    """Antialiased coverage of round road strokes in a raster of shape (h, w). Pure."""
    rgb = np.zeros((*shape, 3), np.uint8)
    if not len(segs):
        return rgb[..., 0]
    white = np.array([(255., 255., 255., 1.)], np.float32)
    return fast._ef.paint_lines(rgb, segs, widths, np.zeros(len(segs), np.uint8), white)[..., 0]


def mask(size, segs, widths, cuts):
    """Road coverage on a square tile, clipping each approach before combining the roads. Pure."""
    if not cuts:
        return _coverage((size, size), segs, widths)
    ordinary = np.ones(len(segs), bool)
    groups = defaultdict(list)
    for i, planes in cuts.items():
        ordinary[i] = False
        groups[tuple(planes)].append(i)
    alpha = _coverage((size, size), segs[ordinary], widths[ordinary])
    for planes, indices in groups.items():
        lines, half = segs[indices].reshape(-1, 2, 2), widths[indices]
        pad = half[:, None] + 1.
        x0, y0 = np.maximum(0, np.floor((lines.min(1) - pad).min(0)).astype(int))
        x1, y1 = np.minimum(size, np.ceil((lines.max(1) + pad).max(0)).astype(int))
        if x0 >= x1 or y0 >= y1:
            continue
        patch = _coverage((y1 - y0, x1 - x0), (lines - (x0, y0)).reshape(-1, 4), half)
        yy, xx = np.ogrid[y0:y1, x0:x1]
        for x, y, nx, ny in planes:
            distance = (xx + 0.5 - x)*nx + (yy + 0.5 - y)*ny
            np.minimum(patch, np.rint(255 * np.clip(0.5 - distance, 0, 1)).astype(np.uint8), out=patch)
        view = alpha[y0:y1, x0:x1]
        np.maximum(view, patch, out=view)
    return alpha
