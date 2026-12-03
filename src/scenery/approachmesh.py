"""Separate the last strip of painted terrain at a structure for the grass-free asphalt material."""
import numpy as np

import mapgeom
import roadmesh
from scenery.structurecut import RIM_STEEP


# Four standard ground texels keep the grass-filtered tile farther from the joint.
# Distant, coarser mips can still draw green farther back on the approach.
STRIP_M = 0.50


def _partition(record):
    """Split triangle records (distance before end, fraction across row, XYZ, UV) at the strip edges. Pure."""
    inside, outside = record, []
    for axis, bound, greater in ((0, 0., True), (0, STRIP_M, False), (1, 0., True), (1, 1., False)):
        depth = inside[:, axis] - bound
        if not greater:
            depth = -depth
        if np.all(depth >= 0.):
            continue
        if np.all(depth <= 0.):
            return None, []
        outside.append(mapgeom._clip_edge(inside, axis, bound, not greater))
        inside = mapgeom._clip_edge(inside, axis, bound, greater)
    return inside, outside


def _cut_face(xyz, uv, origin, bank_rise, inverse):
    """Portion of a terrain face on the banked approach and its remainder, or None. Pure."""
    normal = np.cross(xyz[1] - xyz[0], xyz[2] - xyz[0])
    if normal[2] <= RIM_STEEP * np.linalg.norm(normal):
        return None
    local = (xyz[:, :2] - origin[:2]) @ inverse.T
    inside, outside = _partition(np.column_stack((local, xyz, uv)))
    if inside is None:
        return None
    height = origin[2] + inside[:, 1] * bank_rise
    if np.max(abs(inside[:, 4] - height)) > roadmesh.TRIM_DZ_SAME:
        return None  # terrain on a separate level above a portal or below a bridge
    return inside, outside


def _fan(poly, indices):
    """Triangles for a clipped face with the given vertex indices. Pure."""
    # KN5 rounds to float32. At a distant portal a millimetre-wide clipping
    # sliver can collapse onto a shared edge when the vertices are written.
    xyz = poly[:, 2:5].astype(np.float32).astype(np.float64)
    area = np.cross(xyz[1:-1] - xyz[0], xyz[2:] - xyz[0])
    return [(indices[0], indices[k+1], indices[k+2]) for k in np.flatnonzero(area[:, 2] > 0.)]


def split(points, uv, faces, strips):
    """Terrain vertices, UV, ordinary and asphalt faces. Partition the original planes, keeping their heights. Pure."""
    asphalt = []
    if not strips or not len(faces):
        return points, uv, faces, np.empty((0, 3), np.int64)
    tile_min, tile_max = points[:, :2].min(0), points[:, :2].max(0)
    for a, b, inward in strips:
        edge = b[:2] - a[:2]
        # A shared bore's banked row can have a bend at its axis. Both halves
        # move back along the same approach, so they still meet with no overlap.
        basis = np.column_stack((-inward, edge))
        if abs(np.linalg.det(basis)) < 1e-10 or not len(faces):
            continue
        quad = np.array([a[:2], b[:2], b[:2]-STRIP_M*inward, a[:2]-STRIP_M*inward])
        low, high = quad.min(0), quad.max(0)
        if np.any(high < tile_min) or np.any(low > tile_max):
            continue
        # A narrow strip usually falls between grid points. Include triangles
        # that cross it without a corner inside.
        xy = points[faces, :2]
        candidates = np.flatnonzero(((xy.max(1) >= low) & (xy.min(1) <= high)).all(1))
        if not len(candidates):
            continue
        inverse = np.linalg.inv(basis)
        kept = np.ones(len(faces), bool)
        new_points, ordinary = [], []
        vertex = {}

        def vertex_id(xyzuv):
            key = tuple(xyzuv.round(10))
            if key not in vertex:
                vertex[key] = len(points) + len(new_points)
                new_points.append(xyzuv)
            return vertex[key]

        for i in candidates:
            face = faces[i]
            xyz = points[face]
            cut = _cut_face(xyz, uv[face], a, b[2] - a[2], inverse)
            if cut is None:
                continue
            inside, outside = cut
            for idx, corner in zip(face, np.column_stack((xyz, uv[face]))):
                vertex[tuple(corner.round(10))] = idx
            kept[i] = False
            asphalt.extend(_fan(inside, [vertex_id(v) for v in inside[:, 2:]]))
            for poly in outside:
                ordinary.extend(_fan(poly, [vertex_id(v) for v in poly[:, 2:]]))
        if new_points:
            extra = np.asarray(new_points)
            points = np.vstack((points, extra[:, :3]))
            uv = np.vstack((uv, extra[:, 3:]))
        if not kept.all():
            faces = np.vstack((faces[kept], np.asarray(ordinary, np.int64).reshape(-1, 3)))
    return points, uv, faces, np.asarray(asphalt, np.int64).reshape(-1, 3)
