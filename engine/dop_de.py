"""Official orthophotos of the German states for the optional real-aerial ground (BNE_AERIAL).

The catalogue is dop_de.json: endpoint, layer, resolution, licence and the attribution line,
and only services whose WMS GetMap returned a JPEG. imagery.py downloads, caches and warps
them onto a ground tile. Pixels no service covers, and any download that fails, stay the
drawn ground. The photo is resampled and tone-mapped (imagery.tone_lut, so AC's sun does
not crush a picture that already contains daylight), which is why the credits say the data
was changed.

Zoom 19 is about 20 cm at 50°N. A 256 m tile is then about 7 x 7 Web-Mercator tiles, under
imagery.MAX_MOSAIC. NRW publishes 10 cm; zoom 20 would exceed that mosaic, so it is baked
at zoom 19 as well. One export request is 1024 px (export=2), inside every service's
maximum. Tile workers share one file lock so a state server sees one request stream, and
each new host is limited to one request per second.
"""
import contextlib
import json
import logging
import os
from urllib.parse import urlsplit

import numpy as np

import imagery
import imagery_regional
import netfetch

log = logging.getLogger("map2lap.aerial")

CATALOGUE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "dop_de.json")
# See the module note. min zoom 16 is about 1.5 m: still a photo if 19 will not fit.
MAX_ZOOM, MIN_ZOOM, EXPORT = 19, 16, 2
_META = {"none", "polar", "deshadow", "colormatch", "leafon"}
# 256 m / 64 = 4 m. A cell is photo where more than half its texels are. Lane ribbons are tested at
# their triangle centres, so a state border keeps the lines on the undownloaded side.
COVER_CELLS = 64
# A generated line sits about 1 cm over the ground (roadmesh.LIFT["mark"]). A tunnel floor is metres
# below the hill the photo is on, so a line more than this far under the ground is kept.
BELOW_GROUND_M = 0.5
_services = None


def services():
    """The catalogue entries, in the order they are tried. Pure."""
    global _services
    if _services is None:
        with open(CATALOGUE, encoding="utf-8") as f:
            _services = json.load(f)["services"]
    return _services


def service_url(entry):
    """WMS GetMap URL of one catalogue entry ({bbox} and {size} filled by imagery). Pure."""
    when = f"&TIME={entry['time']}" if entry.get("time") else ""
    return f"{entry['endpoint']}?LAYERS={entry['layer']}{when}&{imagery_regional.WMS}"


def _by_id():
    return {s["id"]: s for s in services()}


def _sources():
    """imagery.Source for every catalogue entry, not part of the world imagery chain."""
    out = []
    for s in services():
        out.append(imagery.Source(
            s["id"], service_url(s), MAX_ZOOM, s["attribution"], min_zoom=MIN_ZOOM, export=EXPORT,
            bounds=tuple(s["bounds"]), nodata="white"))
    return out


def _policies():
    """One request per second for a state WMS this process has not met yet."""
    for s in services():
        host = urlsplit(s["endpoint"]).hostname
        if host in netfetch.POLICIES:
            continue
        netfetch.POLICIES[host] = netfetch.HostPolicy(
            rate=1.0, burst=2.0, max_conc=1, daily_budget=4000, allow_prefetch=False,
            miss_ttl=30 * netfetch.DAY, binary=True, timeout=45.0, max_attempts=2, base_delay=2.0,
            breaker_threshold=6, breaker_window=120.0, optional=True)


class _QuietFetcher(netfetch.Fetcher):
    """Fetcher.get whose failures do not mark the build incomplete (the drawn ground stands in)."""

    def get(self, url, *, kind="demand", headers=None, lane=None):
        prev = getattr(netfetch._quiet, "on", False)
        netfetch._quiet.on = True
        try:
            return super().get(url, kind="demand", headers=headers, lane=lane)
        finally:
            netfetch._quiet.on = prev


@contextlib.contextmanager
def _one_request(cache_dir):
    """One orthophoto render at a time on this machine (tile workers would otherwise share a server)."""
    path = os.path.join(cache_dir, "imagery", "dop_de.lock")
    os.makedirs(os.path.dirname(path), exist_ok=True)
    fd = open(path, "a+")
    try:
        if fd.seek(0, os.SEEK_END) == 0:    # msvcrt locks a byte; an empty file has none
            fd.write(" ")
            fd.flush()
        _lock(fd, True)
        yield
    finally:
        _lock(fd, False)
        fd.close()


def _lock(fd, take):
    """Take or release an exclusive lock on fd. Windows and Linux."""
    if os.name == "nt":
        import msvcrt
        fd.seek(0)
        msvcrt.locking(fd.fileno(), msvcrt.LK_LOCK if take else msvcrt.LK_UNLCK, 1)
        return
    import fcntl
    fcntl.flock(fd, fcntl.LOCK_EX if take else fcntl.LOCK_UN)


def _download(frame, x0, y0, size, px, cache_dir):
    """(uint8 photo, {source: texels}, fallback RGB) of the square, or raises. The lock is held."""
    _policies()
    with _one_request(cache_dir):
        im = imagery.Imagery(os.path.join(cache_dir, "imagery"), chain=_sources(), fetch_workers=1,
                             tone=1.0, leaf_on=False, season_mode="off", fetcher=_QuietFetcher())
        try:
            rgb, used = im.render(frame, x0, y0, size, px)
        finally:
            im.close()
    fallback = tuple(int(v) for v in np.asarray(im.lut)[list(imagery.FALLBACK_RGB)])
    return rgb, used, fallback


def covered_mask(photo, fallback):
    """True where photo is not the renderer's no-data colour. Pure."""
    return ~np.all(np.asarray(photo) == np.asarray(fallback, np.asarray(photo).dtype), axis=-1)


def used_ids(used):
    """Catalogue ids that contributed texels, in catalogue order. Pure."""
    have = {k for k, n in (used or {}).items() if k not in _META and n}
    return [s["id"] for s in services() if s["id"] in have]


def paint(base, photo, fallback, used):
    """(image, source ids): photo where it has data, base everywhere else. Pure."""
    base = np.asarray(base)
    photo = np.asarray(photo)
    ids = used_ids(used)
    mask = covered_mask(photo, fallback) if photo.shape == base.shape and ids else np.zeros(base.shape[:2], bool)
    if not ids or not mask.any():
        return np.array(base, copy=True), []
    out = np.array(base, copy=True)
    out[mask] = np.asarray(photo, out.dtype)[mask]
    return out, ids


def coverage_cells(mask, cells=COVER_CELLS):
    """mask (H, W) bool, row 0 north, as (cells, cells) uint8: 1 where more than half the block is photo. Pure."""
    a = np.asarray(mask, np.float32)
    h, w = a.shape[:2]
    cells = int(min(cells, h, w))
    pad = ((cells - h % cells) % cells, (cells - w % cells) % cells)
    if pad[0] or pad[1]:
        a = np.pad(a, ((0, pad[0]), (0, pad[1])))
    bh, bw = a.shape[0] // cells, a.shape[1] // cells
    share = a.reshape(cells, bh, cells, bw).mean(axis=(1, 3))
    return (share > 0.5).astype(np.uint8)


def coverage_path(sidecar):
    """The cover-grid file written beside an aerial sidecar. Pure."""
    if str(sidecar).endswith(".aerial.json"):
        return str(sidecar)[:-len(".json")] + "-cover.npy"
    return str(sidecar) + ".cover.npy"


def _write(path, ids):
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    tmp = f"{path}.{os.getpid()}.tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump({"sources": ids}, f)
    os.replace(tmp, path)


def cover(img, frame, x0, y0, size, cache_dir, sidecar, render=None):
    """img with a state orthophoto painted where one was fetched.

    img is the drawn tile (n, n, 3, row 0 north) of the square [x0, x0+size] x [y0, y0+size]
    in frame. sidecar receives {"sources": [ids]} when a photo was used. render, if given,
    replaces the download (tests). A failure returns img unchanged and writes nothing."""
    try:
        photo, used, fallback = (render or _download)(frame, x0, y0, size, np.asarray(img).shape[0], cache_dir)
    except Exception as error:
        log.warning("aerial imagery failed, drawn ground kept: %s", error)
        return img
    out, ids = paint(img, photo, fallback, used)
    if ids and sidecar:
        _write(sidecar, ids)
        _write_cover(coverage_path(sidecar), coverage_cells(covered_mask(photo, fallback)))
    return out if ids else img


def _write_cover(path, grid):
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    tmp = f"{path}.{os.getpid()}.tmp.npy"
    np.save(tmp, np.asarray(grid, np.uint8))
    os.replace(tmp, path)


def load_coverage(path):
    """The tile's cover grid (row 0 north, 1 = photo), or None when this tile has no photo. """
    try:
        grid = np.load(path)
    except (OSError, ValueError):
        return None
    return np.asarray(grid, np.uint8)


def on_photo(x, y, z, cover, x0, y0, tile, ground):
    """True where each point sits on photographed ground. Pure.

    cover (n, n) uint8, row 0 north, 1 = photo, over the square [x0, x0+tile] x [y0, y0+tile].
    ground (g, g) is the terrain height, row 0 at y0 (south). A point more than BELOW_GROUND_M under
    that height is a tunnel floor, not the photographed surface, and is False. ground None: the
    height test is skipped.
    """
    cover = np.asarray(cover)
    n = cover.shape[0]
    col = np.clip((np.asarray(x, np.float64) - x0) / tile * n, 0, n - 1e-6).astype(np.int64)
    row = np.clip((y0 + tile - np.asarray(y, np.float64)) / tile * n, 0, n - 1e-6).astype(np.int64)
    on = cover[row, col] > 0
    if ground is None:
        return on
    g = np.asarray(ground, np.float64)
    step = tile / (g.shape[0] - 1)
    j = np.clip(np.rint((np.asarray(y, np.float64) - y0) / step), 0, g.shape[0] - 1).astype(np.int64)
    i = np.clip(np.rint((np.asarray(x, np.float64) - x0) / step), 0, g.shape[1] - 1).astype(np.int64)
    return on & (np.asarray(z, np.float64) >= g[j, i] - BELOW_GROUND_M)


def kept_marks(vertices, triangles, cover, x0, y0, tile, ground):
    """Lane-line triangles that are not sitting on the orthophoto. Pure. cover None: every triangle."""
    triangles = np.asarray(triangles)
    if cover is None or not len(triangles):
        return triangles
    centre = np.asarray(vertices, np.float64)[triangles].mean(1)
    drop = on_photo(centre[:, 0], centre[:, 1], centre[:, 2], cover, x0, y0, tile, ground)
    return triangles[~drop]


def credits(folder):
    """Attribution lines of the sources named by the tile sidecars in folder, catalogue order. Pure given the files."""
    found = set()
    try:
        names = os.listdir(folder)
    except OSError:
        return []
    for name in names:
        if not name.endswith(".aerial.json"):
            continue
        try:
            with open(os.path.join(folder, name), encoding="utf-8") as f:
                found.update(json.load(f).get("sources") or [])
        except (OSError, ValueError):
            continue
    lines, seen = [], set()
    for s in services():
        if s["id"] in found and s["attribution"] not in seen:
            seen.add(s["attribution"])
            lines.append(s["attribution"])
    return lines


def credit_line(folder):
    """The track-description sentence body for credits(folder), or "". Pure given the files."""
    return "; ".join(credits(folder))
