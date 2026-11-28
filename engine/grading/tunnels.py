"""Tunnels in the plans: their sections, portals and approaches, the roads and decks over them,
the floor into a covered section's mouth, tunnels under water."""

import numpy as np

import mapcells
import roads as roadsmod

from .settings import TUNNEL_KEEP_M
from .snap import _twin_trimmed, shoulder
from .profiles import Plan


class _Tunnels:
    """_Planner inherits these methods; they read and write its state."""

    def _cell_tunnels(self, feats):
        """(roads.approach_lines, [(fid, j, lon/lat ring, spec, its ends (2, 2) in the frame)] of the tunnel parts) of a
        cell's roads (_tunnels_of)."""
        self.__dict__.setdefault("_tunnel_memo", {})
        if feats is None or not len(feats):
            return []
        ts = roadsmod.tunnel_specs(feats)
        parts = []
        for i in range(len(feats)):
            if ts[i] is None:
                continue
            for j, ring in enumerate(roadsmod.tunnel_parts(feats, i)):
                ll = np.asarray(ring, np.float64)
                if len(ll) >= 2:
                    e, n, _ = self.frame.geodetic_to_enu(ll[[0, -1], 1], ll[[0, -1], 0], 0.0)
                    parts.append((str(feats.ids[i]), j, ring, ts[i], np.stack([np.asarray(e), np.asarray(n)], axis=1)))
        return parts

    def _tunnels_of(self, key):
        """_cell_tunnels of map cell key, kept with its _chain_cands (one read of the cell for both)."""
        memo = self.__dict__.setdefault("_tunnel_memo", {})
        with self.lock:
            got = memo.get(key)
        if got is None:
            self._chain_cands(key)
            with self.lock:
                got = memo.get(key)
        if got is None:                 # (dropped meanwhile: read again)
            got = self._cell_tunnels(self.md.cell(key, layers=("roads",), kind="demand").layers.get("roads"))
        return got

    def _chains_for(self):
        """A roads.TunnelProfiles of this frame for its chain questions (drowned): the same chains, from the same map
        cells, as the road tiles' and terrain blocks' own."""
        if getattr(self, "_chains", None) is None:
            md = self.md
            t = roadsmod.TunnelProfiles(self.frame, lambda key: md.cell(key, layers=("roads",), kind="demand")
                                        .layers.get("roads"), self.elev)
            t.wet = self.wet
            self._chains = t
        return self._chains

    def _tunnel_view(self):
        """The canonical chains expressed in this planner's frame."""
        get = getattr(getattr(self, "store", None), "tunnel_store", None)
        cs = get() if get else None
        return roadsmod.ChainView(cs, self.frame) if cs is not None else self._chains_for()

    def _tunnel_sections(self, feats, key=None):
        """The solved open and covered pieces in this frame, with absolute road elevations for grading."""
        ts = roadsmod.tunnel_specs(feats)
        if not any(sp is not None for sp in ts):
            return []
        box = self._clip_box(key, 0.) if key is not None else None
        box = box if box is not None else (-np.inf, -np.inf, np.inf, np.inf)
        view = self._tunnel_view()
        out = []
        for kind, pieces in [(0, view.open_parts([feats], box)), (1, view.parts([feats], box))]:
            for fid, spec, xy, z, _ in pieces:
                _, _, h = self.frame.enu_to_geodetic(*xy.T, z)
                # A mapped bridge above the open road supplies its own clearance grading.
                if kind == 0:
                    arc = np.r_[0., np.cumsum(np.linalg.norm(np.diff(xy, axis=0), axis=1))]
                    modes = roadsmod.cover_decks(xy, arc, np.zeros(len(xy), int), *self._decks_over_tunnels(feats, ts))
                    start = 0
                    for end in np.r_[np.flatnonzero(np.diff(modes)) + 1, len(xy)]:
                        if modes[start] == 0 and end - max(0,start-1) >= 2:
                            sl = slice(max(0,start-1), end)
                            out.append((fid, spec, xy[sl], h[sl], kind))
                        start = end
                else:
                    out.append((fid, spec, xy, h, kind))
        return out

    def _portal_lows(self, parts, key, portals):
        """[(line (m, 2), heights (m,))] in the frame: the hulls (roads.approach_floor) over the approaches of the
        tunnels that cell key's ground parts ([(lonlat, spec)]) lead out of (a tunnel part in the map cell of a part's
        end with a portal there; another cell's only where the approach could reach into this one), on the ungraded
        ground (the road plans come after); plan_roads holds the approaches' profiles at them (_with_lows). Kept per
        tunnel part."""
        ends = np.array([[r[0], r[-1]] for r, _sp in parts], np.float64).reshape(-1, 2)
        e, n, _ = self.frame.geodetic_to_enu(ends[:, 1], ends[:, 0], 0.0)
        exy = np.stack([np.asarray(e), np.asarray(n)], axis=1)
        reach = np.repeat([roadsmod.approach_reach(sp) for _r, sp in parts], 2)
        box = self._clip_box(key, 0.0)
        if box is not None:
            out_by = np.maximum(np.maximum(box[0] - exy[:, 0], exy[:, 0] - box[2]),
                                np.maximum(box[1] - exy[:, 1], exy[:, 1] - box[3]))
            near = out_by <= reach
            ends, exy = ends[near], exy[near]
        out = []
        if not len(ends):
            return out
        for ck in {str(c): c for c in mapcells.cells_of(ends[:, 1], ends[:, 0])}.values():
            for fid, j, ring, spec, pxy in self._tunnels_of(ck):
                if np.hypot(*(exy[:, None, :] - pxy[None]).transpose(2, 0, 1)).min() <= roadsmod.APPROACH_JOIN_M:
                    view = self._tunnel_view()
                    cs = getattr(view, "cs", None)
                    store = cs.store_at(ring[0][1], ring[0][0]) if cs is not None else view
                    part = (fid, j)
                    profiles, heights = store.approach_facts(part, ring)
                    for ll, height in zip((ring[0], ring[-1]), heights):
                        if height is not None:
                            portals[tuple(ll[:2])] = height
                    for points in profiles:
                        lat, lon, h = np.asarray(points).T
                        e, n, _ = self.frame.geodetic_to_enu(lat, lon, 0.)
                        out.append((np.c_[e, n], h))
        return out

    def _decks_over_tunnels(self, feats, ts):
        """([deck lines (k, 2) in the frame], [carriageway half widths]) of the roads' bridge parts
        near feats' tunnels (ts: tunnel_specs): roads.cover_decks."""
        import mapgeom
        if not any(t is not None for t in ts):
            return [], []
        rs = roadsmod.road_specs(feats)
        lines, halves = [], []
        for i in range(len(feats)):
            if rs[i] is None:
                continue
            for ring in roadsmod.bridge_parts(feats, i):
                e, n = mapgeom.enu_xy(feats, self.frame, ring)
                lines.append(np.stack([e, n], axis=1))
                halves.append(rs[i].width / 2)
        return lines, halves

    def _covered_tunnels(self, feats):
        """[(xy, half width)] of the tunnels' covered sections (not open roads): the grading leaves the ground over
        them as it is (apply): the approaches' grading reached up to T_MAX past a portal and cut a park bridge's soil
        down under its arch's vault, the terrain then cut away over it."""
        return [(xy, spec.width / 2 + TUNNEL_KEEP_M) for _f, spec, xy, _z, kind in _twin_trimmed(self._tunnel_sections(feats))
                if kind]

    def _open_tunnels(self, feats):
        """(fid, Plan) of the tunnels' open sections (roads.TUNNEL_OPEN_COVER): the ground graded to the road's floor
        (the lower hull of the ground), as the road is drawn (roads._tunnel_chunks): over a footbridge's hump in the
        DEM the road climbed it, the ground over the road (Central Park's transverses)."""
        return [(fid, Plan(xy, z, spec.width / 2 + shoulder(spec)))
                for fid, spec, xy, z, kind in self._tunnel_sections(feats) if kind == 0]
