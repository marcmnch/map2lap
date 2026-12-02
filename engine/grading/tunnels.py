"""Tunnels in the plans: their sections, portals and approaches, the roads and decks over them,
the floor into a covered section's mouth, tunnels under water."""

import numpy as np

import mapcells
import roadmesh
import roads as roadsmod

from .snap import shoulder
from .profiles import BANK_E_MAX, BANK_RUNOFF_M, Plan
from .settings import JUNCTION_MAX_M, JUNCTION_TAPER_M, T_MAX, VERTEX_STEP


def fork_arms(feats, parts, plans, locations=None):
    """Ground plans at each terminal connector of the mapped paved roads. Pure."""
    connectors = feats.rules.get("connectors")
    if connectors is None:
        return {}
    by_id = {str(fid): i for i, fid in enumerate(feats.ids)}
    by_node = {}
    for (fid, spec, ring), plan in zip(parts, plans):
        if spec.kind not in roadsmod.BUILT:
            continue
        i = by_id[fid]
        # A structure or cell cut can end inside the feature. Only a genuine
        # terminal of this surface part represents the map's endpoint connector.
        original = feats.parts(i)
        if len(original) != 1 or len(original[0]) != 1:
            continue
        for node, start, _ in connectors.for_feature(i):
            if start not in (0., 1.):
                continue
            at = -int(start)
            # A clipped long feature passed through ENU and back; a millimetre
            # of roundoff at its true end is still the mapped connector.
            if np.allclose(ring[at], original[0][0][at], rtol=0., atol=1e-8):
                by_node.setdefault(node, []).append((plan, at, spec))
                if locations is not None:
                    locations[node] = original[0][0][at]
    return by_node


def approach_fork_heights(by_node, observed):
    """The common height, incident roads and bound approaches for each fork inside a portal footprint. Pure."""
    facts = {}
    for node, arms in by_node.items():
        ids = {p.rid for p, _, _ in arms}
        if (len(ids) < 3 or len(ids) != len(arms) or
                any(np.linalg.norm(p.xy[at] - arms[0][0].xy[arms[0][1]]) > .01 for p, at, _ in arms)):
            continue
        approaches = []
        for p, at, _ in arms:
            edge = p.portals[-1-at]
            if edge is None:
                continue
            # Only a fork inside the graded portal footprint needs a shared
            # surface: one retained plan segment can extend past its reach,
            # and the joined carriageway has width beyond its centre.
            reach = p.half + T_MAX + np.linalg.norm(edge[1] - edge[0]) / 2
            length = np.linalg.norm(np.diff(p.xy, axis=0), axis=1).sum()
            if length <= reach + VERTEX_STEP + max(q.road_half for q, _, _ in arms):
                approaches.append((p, at))
        if not approaches or any(p.portals[at] is not None or p.abut[at] for p, at, _ in arms):
            continue
        # The nearest ground survey on each arm has its own local datum offset.
        # Their median supplies one common junction height despite a shifted map
        # fork. In an unsurveyed fork use the existing surface profiles.
        measured = []
        if observed is not None:
            for p, at, spec in arms:
                z = observed(p.xy, spec)
                if z is not None and np.isfinite(z[at]):
                    measured.append(z[at])
        target = float(np.median(measured or [p.z[at] for p, at, _ in arms]))
        if any(abs(target - p.z[at]) > JUNCTION_MAX_M for p, at, _ in arms):
            continue
        facts[node] = (target, ids, {p.rid for p, _ in approaches})
    return facts


def apply_fork_height(arms, fact):
    """Taper this cell's incident plans onto their connector's height; their other ends stay pinned."""
    target, ids, approaches = fact
    for p, at, _ in arms:
        if p.rid not in ids or p.portals[at] is not None or p.abut[at]:
            continue
        line = p.xy if at == 0 else p.xy[::-1]
        s = np.r_[0., np.cumsum(np.linalg.norm(np.diff(line, axis=0), axis=1))]
        if s[-1] > 0.:
            u = np.minimum(s / min(s[-1], JUNCTION_TAPER_M), 1.)
            weight = .5 * (1. + np.cos(np.pi * u))
            p.z = p.z + (target - p.z[at]) * (weight if at == 0 else weight[::-1])
        if p.rid in approaches and p.portals[-1-at] is not None:
            p.fork_peers[-1-at] = (p.xy[at].tolist(), sorted(int(rid) for rid in ids if rid != p.rid))


def front_slope(axes):
    """The cross slope (2,) (m per m, a gradient in the plan) of the plane through the carriageway axes (k, 3) of one row
    of a shared bore, along the row, at most BANK_E_MAX: motorways are not built steeper across, and the vault's seam
    takes what is left. Pure."""
    along = axes[-1, :2] - axes[0, :2]
    width = float(np.linalg.norm(along))
    if width < 1e-9:
        return np.zeros(2)
    t = (axes[:, :2] - axes[0, :2]) @ (along / width)
    g = np.polyfit(t, axes[:, 2], 1)[0]
    return float(np.clip(g, -BANK_E_MAX, BANK_E_MAX)) * along / width


def tunnel_boundaries(sections):
    """Floor end edges and plan-view vault outlines, including shared bores and their open tails; at a shared bore's end
    the cross slope both approaches reach it on (front_slope, else None). Pure."""
    parts = [part for part in sections if part[4] and len(part[2]) >= 2 and np.isfinite(part[3]).all()]
    edges, outlines, paired, slopes = {}, [], set(), {}
    for twin in roadsmod.twin_tunnels(parts):
        paired.update(twin.indices)
        left, right = twin.outer[:, 0, :2], twin.outer[:, 1, :2]
        across = left-right
        margin = roadmesh.TUNNEL_SHOULDER * across / np.maximum(np.linalg.norm(across, axis=1)[:, None], 1e-12)
        outlines.append(np.vstack([left+margin, (right-margin)[::-1]]))
        for lane, index in enumerate(twin.indices):
            for end, tail in enumerate(twin.tails[lane]):
                at = -1 if end else 0
                rows = twin.rows[:, lane] if tail is None else tail
                edges[index, end ^ twin.reversed[lane]] = rows[at, [0, 2], :2]
                slopes[index, end ^ twin.reversed[lane]] = front_slope(twin.rows[at, :, 1])
    result = []
    for i, (fid, spec, xy, z, _) in enumerate(parts):
        if i not in paired:
            offset = roadmesh._normals(xy) * (spec.width/2 + roadmesh.TUNNEL_SHOULDER)
            outlines.append(np.vstack([xy+offset, (xy-offset)[::-1]]))
        for end, at in enumerate((0, -1)):
            direction = roadsmod.end_leg(xy, at)
            if direction is None:
                continue
            inward = -direction if end else direction
            side = np.array([-inward[1], inward[0]]) * spec.width / 2
            edge = edges.get((i, end), np.array([xy[at] + side, xy[at] - side]))
            delta = edge[1] - edge[0]
            if delta[0] * inward[1] - delta[1] * inward[0] < 0:
                edge = edge[::-1]
            result.append((fid.split("#")[0].rsplit(".", 1)[0], xy[at], inward, edge, z[at], f"{fid}:{end}",
                           slopes.get((i, end))))
    return result, outlines


def ease_bank(plan, end, slope):
    """plan's cross slope at its end (0 or 1) brought onto slope (2,), the plane of a shared bore's front (front_slope),
    the change run out like a bank's (BANK_E_MAX over BANK_RUNOFF_M, a cosine), over the plan at most. Each carriageway
    arrived on its own: the floors take their approaches' cross slopes (grading.portal_bank), and the vault's seam bent
    both inner edges by half their difference within the front row (Grafenstein's A2 at 545 m: 6.6 % and 3.3 %, 20 cm
    apart at the median, a 5 cm step across the inner lane). Changes plan."""
    xy = plan.xy if end == 0 else plan.xy[::-1]
    u = xy[1] - xy[0] if end == 0 else xy[0] - xy[1]       # (the plan's own direction there)
    target = float(np.asarray(slope) @ np.array([-u[1], u[0]]) / max(np.linalg.norm(u), 1e-12))
    bank = np.zeros(len(xy)) if plan.bank is None else np.asarray(plan.bank, np.float64)[::1 if end == 0 else -1]
    change = target - bank[0]
    if abs(change) < 1e-9:
        return
    s = np.r_[0., np.cumsum(np.linalg.norm(np.diff(xy, axis=0), axis=1))]
    run = min(BANK_RUNOFF_M * abs(change) / BANK_E_MAX, s[-1])
    weight = .5 * (1. + np.cos(np.pi * np.minimum(s / run, 1.))) if run > 0. else (s == 0.).astype(float)
    eased = bank + change * weight
    plan.bank = eased if end == 0 else eased[::-1].copy()


def connect_floor(plan, fid, ends, lows):
    """Bind each approach end to the facing floor row, before clipping the plan to a map cell."""
    for end in (0, 1):
        line = plan.xy[::-1] if end else plan.xy
        best = None
        for owner, centre, inward, edge, height, portal_key, slope in ends:
            delta = line[0] - centre
            distance = np.linalg.norm(delta)
            if distance > roadsmod.PORTAL_EXTEND_MAX_M + roadsmod.APPROACH_JOIN_M:
                continue
            # A lengthened bore can end inside the connected map way. Require the
            # way to cross this row on its way out. A road running above it has no joint.
            if owner != fid and not any(
                    roadsmod._line_gap(centre[None], points)[0][0] <= roadsmod.APPROACH_JOIN_M
                    for points, _ in (lows or ())):
                continue
            tangent = edge[1] - edge[0]
            normal = np.array([-tangent[1], tangent[0]]) / max(np.linalg.norm(tangent), 1e-12)
            depth = (line - edge[0]) @ normal
            if depth[0] < -roadsmod.APPROACH_JOIN_M:
                continue
            outside = np.flatnonzero(depth < min(0., depth[0]))
            if not len(outside):
                continue
            j = outside[0]
            if j == 0 or (line[j-1] - line[j]) @ inward <= 0:
                continue
            f = np.clip(depth[j-1] / (depth[j-1] - depth[j]), 0., 1.)
            crossing = line[j-1] + f * (line[j] - line[j-1])
            if np.linalg.norm(crossing - centre) > roadsmod.APPROACH_JOIN_M:
                continue
            # A part ending across the hill can approach another portal later in
            # its course. Only its terminal stretch can be the mapped connection.
            run = np.linalg.norm(np.diff(line[:j], axis=0), axis=1).sum()
            if run > roadsmod.PORTAL_EXTEND_MAX_M + roadsmod.APPROACH_JOIN_M:
                continue
            score = (distance, np.linalg.norm(crossing - centre))
            if best is None or score < best[0]:
                best = score, edge, centre, height, j, f, portal_key, slope
        if best is None:
            continue
        _, edge, centre, height, j, fraction, portal_key, slope = best
        step = -1 if end else 1
        z = plan.z[::step]
        # End the actual plan on the floor even when a portal was extended into
        # its approach. Its old end, under the roof, owns no terrain.
        if np.linalg.norm(line[j]-centre) <= 1e-8 and j+1 < len(line):
            j += 1
            fraction = 0.
        if np.linalg.norm(line[j]-centre) <= 1e-8:
            continue
        plan.xy = np.vstack([centre, line[j:]])[::step].copy()
        plan.z = np.r_[height, z[j:]][::step].copy()
        if plan.bank is not None:
            bank = plan.bank[::step]
            terminal = (1.-fraction)*bank[j-1] + fraction*bank[j]
            plan.bank = np.r_[terminal, bank[j:]][::step].copy()
        if plan.cut is not None:
            plan.cut = plan.cut[::step][j-1:][::step].copy()
        plan.portals[end] = edge
        plan.portal_keys[end] = portal_key
        plan.free = tuple(False if i == end else v for i, v in enumerate(plan.free))
        plan.abut = tuple(False if i == end else v for i, v in enumerate(plan.abut))
        plan.under = tuple(False if i == end else v for i, v in enumerate(plan.under))
        plan.beyond = tuple(None if i == end else v for i, v in enumerate(plan.beyond))
        if slope is not None:
            ease_bank(plan, end, slope)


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
            for j, ring in enumerate(roadsmod.tunnel_parts(feats, i, self.urban, self.widths)):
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
            t.urban, t.widths, t.wet = self.urban, self.widths, self.wet
            t.parts_of = lambda feats, i: roadsmod.tunnel_parts(feats, i, self.urban, self.widths)
            self._chains = t
        return self._chains

    def _tunnel_view(self):
        """The canonical chains expressed in this planner's frame."""
        get = getattr(getattr(self, "store", None), "tunnel_store", None)
        cs = get() if get else None
        return roadsmod.ChainView(cs, self.frame) if cs is not None else self._chains_for()

    def _tunnel_sections(self, feats, key=None, margin=0.):
        """The solved open and covered pieces in this frame, with absolute road elevations for grading."""
        ts = roadsmod.tunnel_specs(feats)
        if not any(sp is not None for sp in ts):
            return []
        box = self._clip_box(key, margin) if key is not None else None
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

    def _portal_lows(self, parts, key, portals, neighbours=None):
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
        out = {}
        if not len(ends):
            return out
        for ck in {str(c): c for c in mapcells.cells_of(ends[:, 1], ends[:, 0])}.values():
            for fid, j, ring, spec, pxy in self._tunnels_of(ck):
                if np.hypot(*(exy[:, None, :] - pxy[None]).transpose(2, 0, 1)).min() <= roadsmod.PORTAL_EXTEND_MAX_M + roadsmod.APPROACH_JOIN_M:
                    if neighbours is not None and ck != key:
                        neighbours.add(ck)
                    view = self._tunnel_view()
                    cs = getattr(view, "cs", None)
                    store = cs.store_at(ring[0][1], ring[0][0]) if cs is not None else view
                    part = (fid, j)
                    profiles, heights = store.approach_facts(part, ring)
                    for ll, terminal in zip((ring[0], ring[-1]), heights):
                        if terminal is not None:
                            owner, height = terminal
                            portals[owner, tuple(ll[:2])] = height
                    for owner, points in profiles:
                        lat, lon, h = np.asarray(points).T
                        e, n, _ = self.frame.geodetic_to_enu(lat, lon, 0.)
                        out.setdefault(owner, []).append((np.c_[e, n], h))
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
        """Plan-view outlines of the actual covered vaults in this cell."""
        return tunnel_boundaries(self._tunnel_sections(feats))[1]

    def _open_tunnels(self, feats):
        """(fid, Plan) of the tunnels' open sections (roads.TUNNEL_OPEN_COVER): the ground graded to the road's floor
        (the lower hull of the ground), as the road is drawn (roads._tunnel_chunks): over a footbridge's hump in the
        DEM the road climbed it, the ground over the road (Central Park's transverses)."""
        return [(fid, Plan(xy, z, spec.width / 2 + shoulder(spec)))
                for fid, spec, xy, z, kind in self._tunnel_sections(feats) if kind == 0]
