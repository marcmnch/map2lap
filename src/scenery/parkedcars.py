"""The shared parked-car models and their rigid placements on mapped parking spots."""
import functools
import json
import math
from pathlib import Path
import struct

import numpy as np

from scenery import cars

PACK = Path(__file__).resolve().parents[2] / "assets/parked-cars"
CATALOGUE = json.loads((PACK / "catalogue.json").read_bytes())
KEYS = tuple(CATALOGUE)
BODY_MATERIAL = json.loads((PACK / "body-materials.json").read_bytes())
BODY_KEY = {key[:-2]: key for key in BODY_MATERIAL}
# Axalta 2025 global new-car shares approximate the parked fleet where local colour data is unavailable.
# RGB factors are linear glTF body colours. "Other" uses the artist's original paint and accents.
PAINT = {
    "White": (29, (.83, .84, .83)), "Black": (23, (.013, .016, .020)),
    "Gray": (22, (.14, .16, .18)), "Silver": (7, (.46, .51, .55)),
    "Blue": (6, (.025, .10, .29)), "Red": (3, (.45, .023, .030)),
    "Green": (3, (.023, .13, .073)), "Gold": (3, (.51, .34, .095)),
    "Beige": (2, (.39, .29, .20)), None: (2, None),
}
PAINT_DRAW = tuple(name for name, (weight, _) in PAINT.items() for _ in range(weight))
QUADS = [(0, 3, 2, 1), (4, 5, 6, 7), *((j, (j + 1) % 4, (j + 1) % 4 + 4, j + 4) for j in range(4))]
FACES = np.array([face for a, b, c, d in QUADS for face in ((a, b, c), (a, c, d))])


def title(key):
    """The Library label of a model variant. Pure."""
    return CATALOGUE[key]


@functools.lru_cache(maxsize=len(KEYS))
def bounds(key):
    """Read only the packed model's local POSITION bounds; tile workers need no textures."""
    if key not in KEYS:
        raise ValueError("Unknown parked car")
    with (PACK / (key + ".glb")).open("rb") as stream:
        stream.seek(12)
        size, tag = struct.unpack("<I4s", stream.read(8))
        if tag != b"JSON":
            raise ValueError("Invalid parked car model")
        doc = json.loads(stream.read(size))
    accessors = [doc["accessors"][p["attributes"]["POSITION"]] for p in doc["meshes"][0]["primitives"]]
    return np.array([np.min([a["min"] for a in accessors], axis=0), np.max([a["max"] for a in accessors], axis=0)])


def corners(box):
    """Eight collision corners of local GLB bounds, bottom ring first. Pure."""
    low, high = box
    return np.array([[x, y, z] for y in (low[1], high[1]) for x, z in
                     ((low[0], low[2]), (low[0], high[2]), (high[0], high[2]), (high[0], low[2]))])


def pose(row, box, ground):
    """AC foot and orthonormal local axes for an ENU spot, its model bounds and finished ground sampler."""
    x, y, z, heading = row[:4]
    a = math.radians(heading)
    c, s = math.cos(a), math.sin(a)
    kf = kl = 0.
    if ground is not None:
        half_width, _, half_length = (box[1] - box[0]) / 2
        f = np.array([0., 1, 1, -1, -1]) * half_length
        l = np.array([0., 1, -1, 1, -1]) * half_width
        heights = ground(x + c * f - s * l, y + s * f + c * l)
        plane = np.column_stack((np.ones(5), f, l))
        z, kf, kl = np.linalg.lstsq(plane, heights, rcond=None)[0]
        z += np.max(heights - plane @ [z, kf, kl])
    look = np.array([c, kf, -s])
    look /= np.linalg.norm(look)
    up = np.array([-kf * c + kl * s, 1., kf * s + kl * c])
    up /= np.linalg.norm(up)
    return np.array([x, z, -y]), np.column_stack((np.cross(up, look), up, look))


def build(spots, ground, fill, placed):
    """Build ENU collision geometry and retain each occupied spot's AC model placement."""
    points = []
    for row, share in zip(spots, fill):
        x, y = row[:2]
        if cars._hash(x, y, 1) >= share:
            continue
        key = KEYS[int(cars._hash(x, y, 2) * len(KEYS))]
        paint = PAINT_DRAW[int(cars._hash(x, y, 3) * len(PAINT_DRAW))]
        if paint:
            key = BODY_KEY[key[:-2]]
        box = bounds(key)
        at, basis = pose(row, box, ground)
        ac = corners(box) @ basis.T + at
        points.append(ac[:, [0, 2, 1]] * [1, -1, 1])
        placed.append({"key": key, "paint": paint, "at": at.tolist(), "basis": basis.ravel().tolist()})
    if not points:
        return None
    faces = (FACES + np.arange(len(points))[:, None, None] * 8).reshape(-1, 3)
    return np.concatenate(points), np.zeros((len(points) * 8, 2)), faces
