"""A bridge's meshes: chunks, abutments, tilted rows, pads."""
import os

import numpy as np

import mapgeom

from .style import (
    CONCRETE, DECK_ROWS_KEPT_M, DECK_SIMPLIFY_Z_M, EDGE_DECAL, GUTTER, LOOK, SIDEWALK, SIMPLIFY_Z_M, look_of, terrain_surface
)
from .levels import bridge_parts
from .tiles import _chunk, box_owns, split
from .walks import clip_polyline, densify, extras, simplify
from .decks import DECK_CLEAR, _EndJoin, _smooth_pinned, deck_heights
from .bridges import DECK_STEP
from .rows import attach_rows, continuations


DECK = {"m": "road_asphalt_2lane", "tl": 11.0, "p": 20}      # bridge decks (roadmesh.deck)
CORNER_CONCRETE_M = 4.0  # m: a concrete street this close to a curb return fills its corner in concrete too


def _bridge_chunks(frame, bseen, elev, exact, bridges=None, cells=None):
    """The chunks of the bridges crossing the tile box `exact` (deck surfaces flagged "deck", their
    centre / edge lines; every bridge chunk "fixed": its z is the deck's, not the ground's). Deck
    heights: from `bridges` (BridgeProfiles: whole chains, shared by every tile), else from the
    chains found among the given cells (deck_heights; tests)."""
    if bridges is not None:
        got = [(fid, spec, np.c_[xy, z], lon) for fid, spec, xy, z, lon in bridges.parts(cells, exact)
               if np.isfinite(z).all()]
        bb = getattr(bridges, "deck_bank", None)
        return _deck_chunks(got, exact, bridges._ground, [bb(p[:, :2], p[:, 2]) if bb else None for _f, _spec, p, _l in got])
    if not bseen:
        return []
    parts = []                                  # (fid, spec, xy (k, 2), lon)
    for fid in sorted(bseen):
        feats, i, spec = bseen[fid]
        for ring in bridge_parts(feats, i):
            if len(ring) >= 2:
                e, n = mapgeom.enu_xy(feats, frame, ring)
                parts.append((fid, spec, densify(np.stack([e, n], axis=1), DECK_STEP),
                              float(np.mean(ring[:, 0]))))
    if not parts:
        return []

    def ground(xy):
        la, lo, _ = frame.enu_to_geodetic(xy[:, 0], xy[:, 1], 0.0)
        h = np.asarray(elev(la, lo), np.float64)
        return frame.geodetic_to_enu(la, lo, h)[2]
    zs = deck_heights([p[2] for p in parts], ground)
    allxy = np.concatenate([p[2] for p in parts])
    gz = ground(allxy)                          # one call: the ground under every deck point
    decks, k = [], 0
    for (fid, spec, xy, lon), z in zip(parts, zs):
        g = gz[k:k + len(xy)]
        k += len(xy)
        if not np.isfinite(z).all():
            continue
        # never below the ground under it (abutments on low spots buried decks), then
        # smoothed along it like a road profile (the ends keep their heights: the abutments)
        g = g + DECK_CLEAR
        z = np.maximum(z, g)
        if len(z) > 3:          # (the ends' trend kept: smoothed then pinned, the deck bent up beside an abutment)
            import grading
            z = np.maximum(_smooth_pinned(z, DECK_STEP, grading.SIGMA_M), g)
        decks.append((fid, spec, np.c_[xy, z], lon))
    return _deck_chunks(decks, exact, ground)


DECK_CONTEXT_M = 24.0   # m around a tile its bridges' decks are passed as context (roadmesh.deck: whether an edge has
                        # another deck beside it; a parapet stood across the lanes at a tile seam, the deck beside it
                        # in the next tile, Queensboro Bridge)


def _deck_look(spec):
    """A bridge deck's look: the concrete of a `surface=concrete` street (it stays concrete over the bridge), else
    asphalt — and asphalt for rock/grass surfaces, whose ground mask cannot be painted on a deck at all."""
    if not terrain_surface(spec) and spec.kind == "paved" and spec.surf == "concrete":
        return CONCRETE
    return DECK


def _corner_look(point, roads):
    """A junction's corner-fill polygon look: the asphalt of the paved streets meeting there, or the concrete of
    them when a concrete street is within CORNER_CONCRETE_M of the corner (its wedges would otherwise be asphalt
    wedges in a concrete junction)."""
    px, py = float(point[0]), float(point[1])
    for _fid, spec, pts, _lon in roads:
        if spec.kind == "paved" and spec.surf == "concrete":
            if np.hypot(pts[:, 0] - px, pts[:, 1] - py).min() <= CORNER_CONCRETE_M:
                return CONCRETE
    return LOOK["paved"]


DECK_JOIN_M = 1.0       # m: deck parts' ends this close go on one from the other (no parapet end there)
ABUT_GROUND_M = 1.0     # a deck part's end within this of the ground under it is an abutment (roadmesh.deck: its
                        # parapets ramp down there to the approach)


def _abutments(pts, ground_fn):
    """[(x, y)] of the ends of a deck part (pts (k, 3)) that land on the ground (within ABUT_GROUND_M); [] without
    ground_fn. Never raises."""
    if ground_fn is None or len(pts) < 2:
        return []
    try:
        ends = np.asarray(pts, np.float64)[[0, -1]]
        g = np.asarray(ground_fn(ends[:, :2]), np.float64)
        return [(float(e[0]), float(e[1])) for e, gz in zip(ends, g) if e[2] - gz <= ABUT_GROUND_M]
    except Exception:
        return []


def _deck_tilt(center, bank, q):
    """Per point q (m, 2) the cross slope of the deck centre line center (k, 2) with its bank
    (k,) at q's nearest point on it, and q's signed offset to its left (m). Pure."""
    a, d = center[:-1], np.diff(center, axis=0)
    L2 = np.maximum((d * d).sum(1), 1e-12)
    t = np.clip(((q[:, None, :] - a[None]) * d[None]).sum(2) / L2[None], 0.0, 1.0)
    p = a[None] + t[..., None] * d[None]
    j = np.argmin(np.hypot(*(q[:, None, :] - p).transpose(2, 0, 1)), 1)
    i = np.arange(len(q))
    tj = t[i, j]
    b = bank[j] + tj * (bank[j + 1] - bank[j])
    dj = d[j] / np.sqrt(L2[j])[:, None]
    off = (q - p[i, j])[:, 1] * dj[:, 0] - (q - p[i, j])[:, 0] * dj[:, 1]
    return b, off


def tilt_rows_on_decks(rows, parts, bridges):
    """The guard rail rows (guardrails.forest_rows: [group, x, y, z, ...]) that stand on a tilted
    deck (deck_bank) raised or lowered with it at their offset from its centre line. parts: bridges.parts()'."""
    bb = getattr(bridges, "deck_bank", None)
    if not rows or not parts or bb is None:
        return rows
    out = [list(r) for r in rows]
    q = np.array([[r[1], r[2]] for r in out], np.float64)
    zr = np.array([r[3] for r in out], np.float64)
    for _fid, spec, xy, z, _lon in parts:
        b = bb(xy, z)
        if b is None:
            continue
        xy = np.asarray(xy, np.float64)[:, :2]
        lo, hi = xy.min(0) - spec.width, xy.max(0) + spec.width
        near = np.flatnonzero(((q >= lo) & (q <= hi)).all(1))
        if not len(near):
            continue
        bq, off = _deck_tilt(xy, np.asarray(b, np.float64), q[near])
        _zq, zoff = _deck_tilt(xy, np.asarray(z, np.float64), q[near])
        on = (np.abs(off) <= spec.width / 2 + 1.5) & (np.abs(zr[near] - _zq) < 1.5)
        for n, bn, of in zip(near[on], bq[on], off[on]):
            out[n][3] = float(out[n][3]) + float(bn) * float(of)
    return out


# Junction pads on bridges: where deck parts meet (with each other, or with a ground road going on from the joint), the
# convex hull of their carriageways within PAD_REACH_M of the joint is paved at their heights (roadmesh.deck draws it,
# colliding): the corner of a turn, the wedge where a ramp leaves, a wider deck's edge past a narrower street's. The map
# leaves those open, over whatever lies under the bridge: at North Charles Street over I-83 in Baltimore the AI cut the
# corner onto the station's road and fell 6 m into the motorway's cut, 2 of 2 runs. None where a deck simply
# goes on straight from another part (BNE_DECK_PADS=off: none at all).
PADS_ON = os.environ.get("BNE_DECK_PADS", "on") != "off"
PAD_REACH_M = 12.0
PAD_STEP_M = 2.0
PAD_JOIN_M = 0.75           # m: ends this near are one joint (_skew_decks' tolerance)
PAD_GROUND_M = 1.0          # m: a ground road's end this near a joint goes on from it
# One deck that only goes on from the ground roads at its end, each this straight (14 degrees): a slip road merging with
# the road just before a bridge. Nothing is open there: the wedge between them is the ground, which carries them, and the
# pad lay across it level over a banked road (22 cm in the lanes at Waterview, Auckland). A road leaving wider, or a
# second deck, has a corner or a gap to pave.
PAD_STRAIGHT_COS = -0.97
# A pad only where three or more carriageways meet (a junction): two are one road going on (a bridge in a bend onto
# its own approach, or a way split on the bridge), at any angle; a pad there would lie just under the deck and the road
# over metres, both colliding, and take a short bridge's parapets.
PAD_MIN_PARTS = 3
# On the exposed rim a railing stops short of each outgoing carriageway.
PAD_OPEN_M = 0.75
PAD_WALL_DROP_M = 1.0
PAD_RIM_STEP_M = 1.0


def _goes_straight_on(deck, grounds):
    """Does deck line (k, 2, from its joint) go on within PAD_STRAIGHT_COS from each of grounds (lines from the same
    joint), read over the pad's reach? Pure."""
    def leaving(line):
        s = np.r_[0.0, np.cumsum(np.hypot(*np.diff(line, axis=0).T))]
        at = min(PAD_REACH_M, float(s[-1]))
        v = np.array([np.interp(at, s, line[:, 0]), np.interp(at, s, line[:, 1])]) - line[0]
        return v / max(float(np.hypot(*v)), 1e-9)
    d = leaving(deck)
    return all(float(d @ leaving(g)) < PAD_STRAIGHT_COS for g in grounds)


def _pad_banks(parts, on_decks, bridges):
    """Per part of a joint (line from the joint, heights, half, its bank or None; the first on_decks are decks) its cross
    slope per vertex toward the line's left, or None (level): a deck's as given, a ground road's that of the road ending
    at the joint (bridges.road_bank), level under 0.1 % as deck_bank. Pure given bridges."""
    rb = getattr(bridges, "road_bank", None)
    out = []
    for k, (line, _z, _h, bank, _fid, _spec) in enumerate(parts):
        if k >= on_decks and rb is not None:
            b = rb(line[0], line[1] - line[0])
            bank = None if b is None or abs(b) <= 1e-3 else np.full(len(line), float(b))
        out.append(bank)
    return out


def deck_pads(decks, ground_roads, box, ground_fn, own=True, bridges=None):
    """Junction pads (ring, centre, walls, ground triangles, incident road arms) at the joints of decks
    [(fid, spec, xy (k, 2), z (k,))] (the bridge parts round tile box, as bridges.parts gives them) whose joint the box
    owns (own False: every joint, the parapets' test round the tile); ground_roads [(fid, spec, pts (k, 2+), _)] the
    ground carriageways near it (build_tile roads_out), the ground's heights ground_fn(xy) (the decks' abutments').
    bridges: their deck_bank and road_bank, for the rim's heights (None: every part level). walls: the rim's railings
    (PAD_*). earthfast.deck_pad, deck_pad_rim. Pure given ground_fn and bridges."""
    if not PADS_ON or not decks:
        return []
    import fast
    import roadmesh
    fast.require(115, "deck_pad's bank")
    join = _EndJoin(PAD_JOIN_M)
    nodes, inc = [], {}
    bb = getattr(bridges, "deck_bank", None)
    for fid, spec, xy, z in decks:
        xy = np.asarray(xy, np.float64)[:, :2]
        z = np.asarray(z, np.float64)
        if len(xy) < 2 or not np.isfinite(z).all():
            continue
        b = bb(xy, z) if bb else None
        for at in (0, -1):
            nd = join(xy[at])
            if nd == len(nodes):
                nodes.append(xy[at].copy())
            line, zz = (xy, z) if at == 0 else (xy[::-1], z[::-1])
            # (a bank is toward the left of the part's own direction: seen from its far end, the other way)
            bank = None if b is None else (np.asarray(b, np.float64) if at == 0 else -np.asarray(b, np.float64)[::-1])
            levels = inc.setdefault(nd, [])
            group = next((group for group in levels if abs(group[0][1][0] - zz[0]) <= ABUT_GROUND_M), None)
            if group is None:
                group = []
                levels.append(group)
            group.append((line, zz, spec.width / 2, bank, fid, spec))
    out = []
    gl = [(np.asarray(pts, np.float64)[:, :2], fid, spec) for fid, spec, pts, _ in ground_roads
          if spec is not None and len(pts) >= 2]
    for nd, parts in ((nd, group) for nd, levels in sorted(inc.items()) for group in levels):
        q = nodes[nd]
        if own and not box_owns(box, float(q[0]), float(q[1])):
            continue
        parts = list(parts)
        on_decks = len(parts)
        for line, fid, spec in gl:
            # (a piece lying wholly inside the joint leaves it nowhere: the map split the road there, 0.9 m of Saint Lukes
            # Road in Auckland counted twice, one end each, and made a plain bridge end a junction with a pad and rails)
            if (np.hypot(*(line - q).T) < PAD_GROUND_M).all():
                continue
            for at in (0, -1):
                if np.hypot(*(line[at] - q)) < PAD_GROUND_M:
                    ln = line if at == 0 else line[::-1]
                    s = np.r_[0.0, np.cumsum(np.hypot(*np.diff(ln, axis=0).T))]
                    keep = s <= PAD_REACH_M + 2 * PAD_STEP_M
                    ln = ln[keep] if keep.sum() >= 2 else ln[:2]
                    heights = np.asarray(ground_fn(ln), np.float64)
                    if abs(heights[0] - parts[0][1][0]) <= ABUT_GROUND_M:
                        parts.append((ln, heights, spec.width / 2, None, fid, spec))
        if len(parts) < PAD_MIN_PARTS:
            continue
        if on_decks == 1 and _goes_straight_on(parts[0][0], [p[0] for p in parts[1:]]):
            continue
        pts = np.ascontiguousarray(np.concatenate([p[0] for p in parts]), np.float64)
        zz = np.ascontiguousarray(np.concatenate([p[1] for p in parts]), np.float64)
        off = np.r_[0, np.cumsum([len(p[0]) for p in parts])].astype(np.int64)
        halves = np.array([p[2] for p in parts], np.float64)
        bank = np.ascontiguousarray(np.concatenate([np.zeros(len(p[0])) if b is None else b for p, b in
                                                    zip(parts, _pad_banks(parts, on_decks, bridges))]), np.float64)
        hull = np.asarray(fast._ef.deck_pad(pts, zz, off, halves, PAD_REACH_M, PAD_STEP_M, bank), np.float64)
        if len(hull) < 3:
            continue
        zc = float(np.mean([p[1][0] for p in parts]))
        rim = np.asarray(fast._ef.deck_pad_rim(np.ascontiguousarray(hull), pts, off, halves, PAD_RIM_STEP_M,
                                               PAD_OPEN_M), np.float64)
        walls = []
        if len(rim):
            drop = rim[:, 2] - np.asarray(ground_fn(rim[:, :2]), np.float64)
            wall = (rim[:, 5] < 0.5) & (drop >= PAD_WALL_DROP_M)
            # runs round the ring (one closing over its start joined)
            k = len(rim)
            if wall.all():
                walls.append((np.r_[rim[:, :3], rim[:1, :3]], np.r_[rim[:, 3:5], rim[:1, 3:5]]))
            elif wall.any():
                start = int(np.flatnonzero(~wall)[0])
                order = [(start + i) % k for i in range(1, k + 1)]
                run = []
                for i in order:
                    if wall[i]:
                        run.append(i)
                    elif run:
                        if len(run) >= 2:
                            walls.append((rim[run, :3], rim[run, 3:5]))
                        run = []
                if len(run) >= 2:
                    walls.append((rim[run, :3], rim[run, 3:5]))
        # Painted roads own their full width through the joint, too. Sample each
        # rim on graded ground so a banked approach supplies its real boundary height.
        ground_faces = []
        for ln, _, half, _, _, _ in parts[on_decks:]:
            normal = roadmesh._normals(ln) * half
            l, r = ln + normal, ln - normal
            l, r = np.c_[l, ground_fn(l)], np.c_[r, ground_fn(r)]
            ground_faces.extend(np.stack((l[:-1], r[:-1], r[1:]), axis=1))
            ground_faces.extend(np.stack((l[:-1], r[1:], l[1:]), axis=1))
        arms = []
        for k, (line, _, half, _, fid, spec) in enumerate(parts):
            # Only the part leaving this joint can own a wedge. The same road can
            # loop back here or pass over itself well beyond the reach of the pad.
            s = np.r_[0., np.cumsum(np.linalg.norm(np.diff(line, axis=0), axis=1))]
            stop = np.searchsorted(s, PAD_REACH_M, side="left")
            local = np.vstack([line[:stop], [np.interp(PAD_REACH_M, s, col) for col in line.T]])
            if k < on_decks:
                material = roadmesh.deck_material(_deck_look(spec)["m"])
            else:
                ground_kind = terrain_surface(spec) or spec.kind
                if ground_kind == "paved":
                    material = roadmesh.deck_material(look_of(spec)["m"])
                elif ground_kind in ("rock", "grass", "dirt"):
                    material = "bne_junction_" + ground_kind
                else:
                    material = look_of(spec)["m"]
            arms.append((str(fid), material, half, local))
        out.append((hull, np.array([q[0], q[1], zc]), walls, ground_faces, arms))
    return out


def pad_inside(pads, xy, shrink=0.3, heights=None):
    """Per point of xy (n, 2): inside a pad of pads (deck_pads) by shrink m or more (its interior: no parapet). Pure."""
    xy = np.asarray(xy, np.float64).reshape(-1, 2)
    out = np.zeros(len(xy), bool)
    for pad in pads:
        r = np.asarray(pad[0], np.float64)[:, :2]
        a, b = r, np.roll(r, -1, axis=0)
        e = b - a
        ln = np.maximum(np.hypot(*e.T), 1e-9)
        # signed distance inside every edge (counter-clockwise: left of each edge is inside)
        d = ((e[None, :, 0] * (xy[:, None, 1] - a[None, :, 1]) - e[None, :, 1] * (xy[:, None, 0] - a[None, :, 0]))
             / ln[None, :])
        inside = (d >= shrink).all(1)
        if heights is not None:
            z = np.asarray(pad[0])[:, 2]
            inside &= (heights >= z.min() - ABUT_GROUND_M) & (heights <= z.max() + ABUT_GROUND_M)
        out |= inside
    return out


def _deck_pieces(line, box, spec):
    """Clip and sample the deck axis or its markings (line (k, 3+): x, y, z, ...), retaining the solved tunnel joint;
    a deck DECK_ROWS_KEPT_M long or longer keeps its solved rows to DECK_SIMPLIFY_Z_M."""
    xy = np.asarray(line, np.float64)[:, :2]
    long_ = float(np.hypot(*np.diff(xy, axis=0).T).sum()) >= DECK_ROWS_KEPT_M if len(xy) >= 2 else False
    for piece in clip_polyline(line, *box):
        if not spec.portal_joined:
            piece = simplify(piece, ztol=DECK_SIMPLIFY_Z_M if long_ else SIMPLIFY_Z_M)
        yield from split(densify(piece))


def _deck_chunks(decks, exact, ground_fn=None, banks=None):
    """Deck + line chunks of bridge parts [(fid, spec, pts (k, 3), lon)] clipped to the box `exact`, and their decks
    within DECK_CONTEXT_M of it as "ctx" chunks (not drawn: build_tile's caller hands them to roadmesh.deck).
    ground_fn(xy) -> heights: a part's ends on the ground are its abutments (each deck chunk's "abut" points: the
    parapets ramp down there)."""
    out = []
    import roadmesh
    abut = {}
    terminals = []
    common = continuations([(axis, spec.width/2 + roadmesh.PARAPET_W, banks[i] if banks else None)
                            for i, (_, spec, axis, _) in enumerate(decks)], max_gap=DECK_JOIN_M)
    # Clip the joined axes, including markings and context, in their final positions.
    # Moving endpoints after clipping would miss a gap straddling a tile boundary.
    decks = list(decks)
    for (i, end), edge in common.items():
        fid, spec, axis, lon = decks[i]
        axis = axis.copy()
        axis[(0, -1)[end]] = np.mean(edge, axis=0)
        decks[i] = (fid, spec, axis, lon)
    ends = [(i, e, np.asarray(pts, np.float64)[e, :2]) for i, (_, _, pts, _) in enumerate(decks) if len(pts) >= 2
            for e in (0, -1)]
    for i, (fid, spec, pts, lon) in enumerate(decks):
        landed = _abutments(pts, ground_fn)
        abut.setdefault(fid, []).extend(landed)
        # Only a shared row takes precedence over the ground row in attach_rows.
        terminals.append([tuple(pts[at, :2]) in landed for at in (0, -1)])
        # an end no other deck part goes on from is an end of its parapets too (it stood there full height, square, on
        # the slab's edge: a short channel bridge's ends on the Sunshine Skyway causeway)
        for i2, e, q in ends:
            if i2 != i:
                continue
            if not any(j != i and np.hypot(*(q - q2)) < DECK_JOIN_M for j, _, q2 in ends):
                abut[fid].append((float(q[0]), float(q[1])))
    x0, y0, x1, y1 = exact
    wide = (x0 - DECK_CONTEXT_M, y0 - DECK_CONTEXT_M, x1 + DECK_CONTEXT_M, y1 + DECK_CONTEXT_M)
    def tilt(ch, i, pts, deck):     # the deck's cross slope: its own per point, a line's in its z
        b = banks[i] if banks else None
        if b is None:
            return
        n = np.asarray(ch["n"], np.float64)
        bq, off = _deck_tilt(np.asarray(pts, np.float64)[:, :2], np.asarray(b, np.float64), n[:, :2])
        if deck:
            ch["bank"] = np.round(bq, 4).tolist()
        else:
            n[:, 2] += bq * off
            ch["n"] = n.tolist()
    for i, (fid, spec, pts, lon) in enumerate(decks):
        for c in _deck_pieces(pts, wide, spec):
            if len(c) >= 2:
                ch = _chunk({**_deck_look(spec), "deck": True}, spec.width, c)
                tilt(ch, i, pts, True)
                ch.update(fixed=True, deck=True, fid=fid, ctx=True, ends=roadmesh.part_ends(pts))
                ch['surface_id'] = f'{fid}:{i}'
                if spec.depth is not None:
                    ch["dd"] = round(float(spec.depth), 3)
                out.append(ch)
    for i, (fid, spec, pts, lon) in enumerate(decks):
        # Carry the full axis's cross direction through the same clip as its position.
        # At a curved tile seam, the two clipped axes have different last-leg directions.
        deck_axis = np.column_stack((pts, roadmesh._normals(pts[:, :2])))
        lines = [({**_deck_look(spec), "deck": True}, spec.width, deck_axis)]
        for look, w, line in extras(spec, pts, lon):
            if look["m"] not in (SIDEWALK["m"], GUTTER["m"], EDGE_DECAL["m"]):     # (no ground beside a deck)
                lines.append((look, w, line))
        for look, w, line in lines:
            for c in _deck_pieces(line, exact, spec):
                if len(c) >= 2:
                    ch = _chunk(look, w, c[:, :3])
                    tilt(ch, i, pts, bool(look.get("deck")))
                    ch["fixed"] = True
                    ch['surface_id'] = f'{fid}:{i}'
                    if look.get("deck"):
                        ch["deck"] = True
                        attach_rows(ch, c[:, :3], pts, spec.width / 2 + roadmesh.PARAPET_W,
                                    banks[i] if banks else None, terminals[i],
                                    [common.get((i, e)) for e in (0, 1)], cut_normals=c[:, 3:])
                        ch["ends"] = roadmesh.part_ends(pts)
                        ch["fid"] = fid             # (roadmesh.deck: no parapet between parts side by side)
                        if spec.depth is not None:
                            ch["dd"] = round(float(spec.depth), 3)      # (roadmesh.deck: its slab and girders)
                        if abut.get(fid):
                            ch["abut"] = abut[fid]
                    out.append(ch)
    return out
