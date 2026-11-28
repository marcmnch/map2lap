"""Sample physical support under exported tunnel vaults on a world-aligned 12.5 cm grid."""

import json
from collections import defaultdict
from functools import lru_cache
from pathlib import Path

import numpy as np

from track import obj_to_kn5

CELL = 0.125
BLOCK = 4
SHELL = ("1WALL_tunnel_tub_", "1WALL_tunnel_sti_")


def unsupported(hits, roof, floor):
    """Missing wheel support among physical hits at each sampled roof/floor column. Pure."""
    # The audit's 1.5 m window allows banked floors but excludes roads at another level.
    return ~((hits < roof[:, None] - 0.02) & (abs(hits - floor[:, None]) <= 1.5)).any(1)


def _project(q, line):
    """Distance squared, floor height and station of q on a polyline in AC coordinates. Pure."""
    a = line[:-1]
    d = np.diff(line, axis=0)
    leg = d[:, [0, 2]]
    delta = q[:, None] - a[:, [0, 2]]
    length = np.linalg.norm(leg, axis=1)
    t = np.clip((delta * leg).sum(2) / np.maximum(length**2, 1e-15), 0, 1)
    dist = ((delta - t[:, :, None] * leg) ** 2).sum(2)
    j = dist.argmin(1)
    i = np.arange(len(q))
    return dist[i, j], a[j, 1] + t[i, j] * d[j, 1], np.r_[0.0, length.cumsum()][j] + t[i, j] * length[j]


def _hits(q, triangles):
    """Intersection heights at horizontal coordinates q, NaN outside each triangle. Pure."""
    a = triangles[:, 0]
    v, w = triangles[:, 1] - a, triangles[:, 2] - a
    det = v[:, 0] * w[:, 2] - v[:, 2] * w[:, 0]
    valid = abs(det) > 1e-10
    det = np.where(valid, det, 1.0)
    dx, dz = q[:, 0, None] - a[:, 0], q[:, 1, None] - a[:, 2]
    u = (dx * w[:, 2] - dz * w[:, 0]) / det
    b = (dz * v[:, 0] - dx * v[:, 2]) / det
    inside = valid & (u >= -1e-8) & (b >= -1e-8) & (u + b <= 1 + 1e-8)
    return np.where(inside, a[:, 1] + u * v[:, 1] + b * w[:, 1], np.nan)


@lru_cache(16)
def _tile(path):
    """Vault candidates and load-bearing faces of one OBJ part in AC coordinates."""
    roofs, support = [], []
    for name, (_, pos, _, faces) in obj_to_kn5.read_obj(path).items():
        if not name[0].isdigit():
            continue
        tri = pos[faces].astype(np.float64)
        normal = np.cross(tri[:, 1] - tri[:, 0], tri[:, 2] - tri[:, 0])[:, 1]
        if name.startswith(SHELL):
            roofs.append(tri[abs(normal) > 1e-10])
        # Concrete shoulder faces can be wound either way. Vertical walls have zero plan area.
        support.append(tri[(abs(normal) if name.startswith("1WALL_") else normal) > 1e-10])
    empty = np.empty((0, 3, 3))
    triangles = np.concatenate([empty, *support])
    return np.concatenate([empty, *roofs]), triangles, triangles.min(1), triangles.max(1)


def _roof_blocks(tiles, parts):
    """Group exported roofs by source tube and spatial bucket, retaining its local floor profile."""
    groups = defaultdict(lambda: defaultdict(list))
    portals = defaultdict(list)
    for path in sorted(tiles.glob("roads_*.json")):
        chunks = [
            c
            for c in json.loads(path.read_bytes()).get("editor", {}).get("chunks", ())
            if c.get("tunnel") and not c.get("no_tube")
        ]
        if not chunks:
            continue
        tx, ty = path.stem.split("_")[-2:]
        tri = _tile(parts / f"t_{tx}_{ty}.obj")[0]
        centre = tri.mean(1)
        lines = [np.asarray(c["n"])[:, [0, 2, 1]] * [1, 1, -1] for c in chunks]
        projections = [_project(centre[:, [0, 2]], line) for line in lines]
        owner = np.argmin([dist for dist, _, _ in projections], axis=0)
        for j, (c, line) in enumerate(zip(chunks, lines)):
            key = c["surface_id"]
            portals[key].extend(line[at, [0, 2]] for at, is_end in zip((0, -1), c["portal"]) if is_end)
            use = (owner == j) & (centre[:, 1] > projections[j][1] + 0.35 * c["tunnel_h"])
            for face in tri[use]:
                a, b = np.floor(face[:, [0, 2]].min(0) / BLOCK).astype(int)
                e, f = np.floor(face[:, [0, 2]].max(0) / BLOCK).astype(int)
                for x in range(a, e + 1):
                    for z in range(b, f + 1):
                        groups[key][x, z].append((face, line))
    return groups, portals


def measure_roofs(track):
    """Per tube, sampled unsupported area in square metres and projected route metres of its portals."""
    track = Path(track)
    tiles, parts = track / "tiles", track / "obj" / "parts"
    if not any(parts.glob("t_*.obj")):
        raise FileNotFoundError(f"No retained OBJ parts for {track.name}")
    groups, portals = _roof_blocks(tiles, parts)
    route = np.asarray(json.loads((tiles / "anchor.json").read_bytes()).get("route", []))
    if len(route) >= 2:
        route = np.c_[route[:, 0], np.zeros(len(route)), -route[:, 1]]

    @lru_cache(32)
    def nearby(x, z):
        # Objects belong to their centreline tile and can cross its edge.
        xx, zz = x * 32, z * 32
        faces = []
        for tx in range(xx // 256 - 1, xx // 256 + 2):
            for ty in range((-zz) // 256 - 1, (-zz) // 256 + 2):
                path = parts / f"t_{tx}_{ty}.obj"
                if path.exists():
                    _, tri, lo, hi = _tile(path)
                    use = (lo[:, 0] <= xx + 32) & (hi[:, 0] >= xx) & (lo[:, 2] <= zz + 32) & (hi[:, 2] >= zz)
                    faces.append(tri[use])
        tri = np.concatenate([np.empty((0, 3, 3)), *faces])
        return tri, tri.min(1), tri.max(1)

    axis = (np.arange(round(BLOCK / CELL)) + 0.5) * CELL
    offsets = np.stack(np.meshgrid(axis, axis), axis=-1).reshape(-1, 2)
    result = {}
    for key, blocks in groups.items():
        missing = 0
        for (i, j), entries in sorted(blocks.items()):
            x, z = i * BLOCK, j * BLOCK
            points = offsets + [x, z]
            roof_hits = _hits(points, np.asarray([f for f, _ in entries]))
            h = np.min(np.where(np.isfinite(roof_hits), roof_hits, np.inf), axis=1)
            points, h = points[np.isfinite(h)], h[np.isfinite(h)]
            if not len(h):
                continue
            lines = {id(line): line for _, line in entries}
            profiles = [_project(points, line) for line in lines.values()]
            floor = np.asarray([y for _, y, _ in profiles])[
                np.argmin([d for d, _, _ in profiles], axis=0), np.arange(len(h))
            ]
            tri, lo, hi = nearby(x // 32, z // 32)
            use = (lo[:, 0] <= x + BLOCK) & (hi[:, 0] >= x) & (lo[:, 2] <= z + BLOCK) & (hi[:, 2] >= z)
            missing += int(unsupported(_hits(points, tri[use]), h, floor).sum())
        ends = portals[key]
        stations = sorted(_project(np.array(ends), route)[2].tolist()) if ends and len(route) >= 2 else []
        result[key] = {"area_m2": missing * CELL**2, "route_m": stations}
    _tile.cache_clear()
    return result
