//! Subtract the clearance above actual structure triangles from terrain triangles.
//! Work in the original terrain plane until all cuts are complete, then weld the common edge.
use numpy::{ndarray::Array2, IntoPyArray, PyArray1, PyArray2, PyReadonlyArray1, PyReadonlyArray2};
use pyo3::prelude::*;
use std::collections::{BTreeSet, HashMap};

type Point = [f64; 3];
const EPS: f64 = 1e-9;

fn cross(a: Point, b: Point, q: Point) -> f64 {
    (b[0] - a[0]) * (q[1] - a[1]) - (b[1] - a[1]) * (q[0] - a[0])
}

struct Prism {
    floor: [Point; 3],
    heights: Point,
    depths: Point,
    area: f64,
    // A bridge's: the terrain inside is laid on the prism's bottom instead of removed, so it keeps its points under
    // the slab (Bend road lifts them) and leaves no hole beside the slab.
    lays: bool,
}
fn weights([a, b, c]: [Point; 3], area: f64, p: Point) -> Point {
    [
        cross(b, c, p) / area,
        cross(c, a, p) / area,
        cross(a, b, p) / area,
    ]
}

impl Prism {
    fn covers(&self, p: Point) -> bool {
        self.weights(p).iter().all(|w| *w >= -EPS)
    }
    fn bottom(&self, p: Point) -> f64 {
        let w = self.weights(p);
        (0..3).map(|i| w[i] * (self.floor[i][2] - self.depths[i])).sum::<f64>()
    }
    /// The floor's (a deck's top) height over plan point p.
    fn top(&self, p: Point) -> f64 {
        let w = self.weights(p);
        (0..3).map(|i| w[i] * self.floor[i][2]).sum::<f64>()
    }
    /// The side (0..3) both plan points lie on, if any.
    fn side_of(&self, a: Point, b: Point) -> Option<usize> {
        const ON: f64 = 1e-7;
        let (wa, wb) = (self.weights(a), self.weights(b));
        (0..3).find(|&k| wa[k].abs() <= ON && wb[k].abs() <= ON)
    }
    fn weights(&self, p: Point) -> Point {
        let [a, b, c] = self.floor;
        [
            cross(b, c, p) / self.area,
            cross(c, a, p) / self.area,
            cross(a, b, p) / self.area,
        ]
    }
    fn distances(&self, p: Point) -> [f64; 5] {
        let w = weights(self.floor, self.area, p);
        let floor = (0..3).map(|i| w[i] * self.floor[i][2]).sum::<f64>();
        // Open floor tails have no upper clipping plane. Infinity must not enter
        // the barycentric sum (a weight on an edge can be zero or negative).
        let head = if self.heights[0] == f64::INFINITY {
            f64::INFINITY
        } else {
            (0..3).map(|i| w[i] * self.heights[i]).sum::<f64>()
        };
        let depth = (0..3).map(|i| w[i] * self.depths[i]).sum::<f64>();
        [w[0], w[1], w[2], p[2] - floor + depth, floor + head - p[2]]
    }
    fn subtract(&self, poly: Vec<Point>, kept: &mut Vec<Vec<Point>>, laid: &mut Vec<Vec<Point>>) {
        let ds: Vec<_> = poly.iter().map(|p| self.distances(*p)).collect();
        // Touching only at an edge must retain the complete terrain face.
        if (0..5).any(|k| ds.iter().all(|d| d[k] <= EPS) && ds.iter().any(|d| d[k] < -EPS)) {
            kept.push(poly);
            return;
        }
        let mut inside = poly;
        for k in 0..5 {
            if inside.len() < 3 {
                break;
            }
            let distances: Vec<_> = inside.iter().map(|p| self.distances(*p)[k]).collect();
            if distances.iter().all(|v| *v >= -EPS) {
                continue;
            }
            let mut next = Vec::new();
            let mut outside = Vec::new();
            for i in 0..inside.len() {
                let j = (i + 1) % inside.len();
                let (a, b) = (inside[i], inside[j]);
                let (da, db) = (distances[i], distances[j]);
                if da >= -EPS {
                    next.push(a);
                }
                if da <= EPS {
                    outside.push(a);
                }
                if (da > EPS && db < -EPS) || (db > EPS && da < -EPS) {
                    let f = da / (da - db);
                    let p = std::array::from_fn(|axis| a[axis] + f * (b[axis] - a[axis]));
                    next.push(p);
                    outside.push(p);
                }
            }
            if outside.len() >= 3 {
                kept.push(outside);
            }
            inside = next;
        }
        if self.lays && inside.len() >= 3 {
            laid.push(inside);
        }
    }
}

// Interpolate on an explicitly shared segment. Unmarked triangle diagonals belong to the
// subtraction only: shifting their vertices would change unrelated terrain.
fn row_point(p: Point, edge: [Point; 2], clearance: f64) -> Option<(f64, Point)> {
    // Independently stored float32 deck and vault vertices on a 256 m tile may
    // differ by several ulps. Keep their intersection on the exported road edge.
    const RIM_ROUNDOFF_M: f64 = 0.0001;
    let [a, b] = edge;
    let (dx, dy) = (b[0] - a[0], b[1] - a[1]);
    let len2 = dx * dx + dy * dy;
    if len2 <= EPS * EPS {
        return None;
    }
    let t = (((p[0] - a[0]) * dx + (p[1] - a[1]) * dy) / len2).clamp(0., 1.);
    let q: Point = std::array::from_fn(|k| a[k] + t * (b[k] - a[k]));
    let d2 = (q[0] - p[0]).powi(2) + (q[1] - p[1]).powi(2);
    (d2 <= RIM_ROUNDOFF_M.powi(2) && (p[2] - q[2]).abs() < clearance).then_some((d2, q))
}

// A terminal can end midway along a terrain or tile edge. The triangle on the other
// side touches the prism only, so subtraction alone never gives it these vertices.
fn split_rim_points(
    poly: &mut Vec<Point>,
    rims: &BTreeSet<usize>,
    segments: &[[Point; 2]],
    clearance: f64,
) {
    if rims.is_empty() {
        return;
    }
    let mut split = Vec::new();
    for i in 0..poly.len() {
        let (a, b) = (poly[i], poly[(i + 1) % poly.len()]);
        split.push(a);
        let (dx, dy) = (b[0] - a[0], b[1] - a[1]);
        let len2 = dx * dx + dy * dy;
        if len2 < EPS * EPS {
            continue;
        }
        let mut knots = Vec::new();
        for &j in rims {
            for q in segments[j] {
                let t = ((q[0] - a[0]) * dx + (q[1] - a[1]) * dy) / len2;
                if t <= EPS || t >= 1. - EPS || cross(a, b, q).abs() > EPS * len2.sqrt() {
                    continue;
                }
                let z = a[2] + t * (b[2] - a[2]);
                if (q[2] - z).abs() < clearance {
                    knots.push((t, [q[0], q[1], z]));
                }
            }
        }
        knots.sort_unstable_by(|a, b| a.0.total_cmp(&b.0));
        knots.dedup_by(|a, b| (a.0 - b.0).abs() < EPS);
        split.extend(knots.into_iter().map(|(_, p)| p));
    }
    *poly = split;
}

// Neighbours meet by the input mesh's endpoint indices. Two coincident XY
// edges on separate levels (or opposite sides of a retaining wall) stay distinct.
type EdgeId = (i64, i64);
type Knots = HashMap<EdgeId, Vec<f64>>;
// The height the cut gave each knot, None where two pieces gave it two (a portal's rim: the approach's side and the
// bore's). The face across the edge takes it: interpolated between its own ends, moved by a portal or an approach, a
// knot from an approach's edge carried on past the portal row lay up to 7 m off the face that made it, a crack behind
// the portal face to the sky (Gorges de Daluis).
type KnotHeights = HashMap<EdgeId, Vec<(f64, Option<f64>)>>;

fn knot_height(heights: &mut KnotHeights, id: EdgeId, t: f64, z: f64) {
    const SAME_M: f64 = 1e-6;
    let known = heights.entry(id).or_default();
    match known.iter_mut().find(|(s, _)| (*s - t).abs() <= EPS) {
        Some((_, h)) => {
            if h.is_some_and(|h| (h - z).abs() > SAME_M) {
                *h = None;
            }
        }
        None => known.push((t, Some(z))),
    }
}

struct SourceEdge {
    id: EdgeId,
    a: Point,
    b: Point,
    axis: usize,
}

impl SourceEdge {
    fn new(i: i64, j: i64, mut a: Point, mut b: Point) -> Self {
        // A worker's local vertex numbering may differ across a tile boundary.
        // Interpolate from the same world endpoint on both sides.
        if a > b {
            std::mem::swap(&mut a, &mut b);
        }
        let axis = usize::from((a[1] - b[1]).abs() > (a[0] - b[0]).abs());
        Self {
            id: (i.min(j), i.max(j)),
            a,
            b,
            axis,
        }
    }

    fn parameter(&self, p: Point) -> Option<f64> {
        let d = self.b[self.axis] - self.a[self.axis];
        if d.abs() <= EPS {
            return None;
        }
        let t = (p[self.axis] - self.a[self.axis]) / d;
        let k = 1 - self.axis;
        let error = self.a[k] + t * (self.b[k] - self.a[k]) - p[k];
        ((0.0..=1.0).contains(&t) && error.abs() < EPS).then_some(t)
    }

    fn point(&self, t: f64) -> Point {
        std::array::from_fn(|k| self.a[k] + t * (self.b[k] - self.a[k]))
    }
}

fn source_edges(ids: [i64; 3], pts: [Point; 3]) -> [SourceEdge; 3] {
    std::array::from_fn(|i| {
        let j = (i + 1) % 3;
        SourceEdge::new(ids[i], ids[j], pts[i], pts[j])
    })
}

fn subdivide(poly: &[Point], edges: &[SourceEdge; 3], knots: &Knots, heights: &KnotHeights) -> Vec<Point> {
    let mut out = Vec::with_capacity(poly.len());
    for (i, &p) in poly.iter().enumerate() {
        let next = poly[(i + 1) % poly.len()];
        let mut vertex = p;
        let mut inside = Vec::new();
        for edge in edges {
            let Some(ts) = knots.get(&edge.id) else {
                continue;
            };
            let Some(start) = edge.parameter(p) else {
                continue;
            };
            if let Some(&t) = ts.iter().find(|t| (**t - start).abs() <= EPS) {
                let q = edge.point(t);
                vertex[..2].copy_from_slice(&q[..2]);
            }
            if let Some(end) = edge.parameter(next) {
                // Split only the part of this edge that survived subtraction.
                for &t in ts {
                    if t > start.min(end) + EPS && t < start.max(end) - EPS {
                        let mut q = edge.point(t);
                        let given = heights.get(&edge.id)
                            .and_then(|hs| hs.iter().find(|(s, _)| (*s - t).abs() <= EPS))
                            .and_then(|(_, z)| *z);
                        q[2] = given.unwrap_or(p[2] + (next[2] - p[2]) * ((t - start) / (end - start)));
                        inside.push(q);
                    }
                }
                if end < start {
                    inside.reverse();
                }
            }
        }
        out.push(vertex);
        out.extend(inside);
    }
    out
}

// Spatial index size affects only lookup cost.
pub const BUCKET_M: f64 = 8.;
fn buckets(p: &[Point]) -> impl Iterator<Item = (i64, i64)> {
    let bounds = |axis: usize| {
        let lo = p.iter().map(|q| q[axis]).fold(f64::INFINITY, f64::min);
        let hi = p.iter().map(|q| q[axis]).fold(f64::NEG_INFINITY, f64::max);
        (lo / BUCKET_M).floor() as i64..=(hi / BUCKET_M).floor() as i64
    };
    let (x, y) = (bounds(0), bounds(1));
    x.flat_map(move |i| y.clone().map(move |j| (i, j)))
}

/// The exported terrain: points added after the input's, faces and the source face of each.
struct Mesh<'a> {
    first: usize,
    added: &'a mut Vec<Point>,
    faces: &'a mut Vec<[i64; 3]>,
    source: &'a mut Vec<i64>,
}

impl Mesh<'_> {
    fn polygon(&mut self, poly: Vec<Point>, i: usize) {
        let base = (self.first + self.added.len()) as i64;
        // A fan from a boundary vertex drops collinear subdivisions on that edge.
        // An interior fan preserves every shared segment, including its banked z.
        let n = poly.len();
        if n > 3 && (0..n).any(|k| cross(poly[k], poly[(k + 1) % n], poly[(k + 2) % n]).abs() <= EPS) {
            let centre: Point =
                std::array::from_fn(|axis| poly.iter().map(|p| p[axis]).sum::<f64>() / n as f64);
            for j in 0..n {
                if cross(centre, poly[j], poly[(j + 1) % n]).abs() > EPS {
                    self.faces.push([base + n as i64, base + j as i64, base + ((j + 1) % n) as i64]);
                    self.source.push(i as i64);
                }
            }
            self.added.extend(poly);
            self.added.push(centre);
            return;
        }
        for j in 1..n - 1 {
            if cross(poly[0], poly[j], poly[j + 1]).abs() > EPS {
                self.faces.push([base, base + j as i64, base + j as i64 + 1]);
                self.source.push(i as i64);
            }
        }
        self.added.extend(poly);
    }

    /// The vertical strip from the terrain's rim a-b down to the laid piece's edge lb-la, facing the plan direction
    /// `facing`.
    fn strip(&mut self, a: Point, b: Point, lb: Point, la: Point, facing: [f64; 2], i: usize) {
        let base = (self.first + self.added.len()) as i64;
        let quad = [a, b, lb, la];
        // (a, b, then down: its normal in plan is (-u.y, u.x) of u = b - a)
        let flip = (a[1] - b[1]) * facing[0] + (b[0] - a[0]) * facing[1] < 0.;
        for tri in [[0, 1, 2], [0, 2, 3]] {
            if area3(quad[tri[0]], quad[tri[1]], quad[tri[2]]) <= EPS {
                continue;
            }
            let idx = tri.map(|k| base + k as i64);
            self.faces.push(if flip { [idx[0], idx[2], idx[1]] } else { idx });
            self.source.push(i as i64);
        }
        self.added.extend(quad);
    }
}

fn area3(p: Point, q: Point, r: Point) -> f64 {
    let (u, w) = ([q[0] - p[0], q[1] - p[1], q[2] - p[2]], [r[0] - p[0], r[1] - p[1], r[2] - p[2]]);
    let c = [u[1] * w[2] - u[2] * w[1], u[2] * w[0] - u[0] * w[2], u[0] * w[1] - u[1] * w[0]];
    (c[0] * c[0] + c[1] * c[1] + c[2] * c[2]).sqrt()
}

/// A 1 mm plan step across the edge a-b away from the prism's footprint; None for an edge without length.
fn beyond(prism: &Prism, a: Point, b: Point) -> Option<[f64; 2]> {
    const STEP: f64 = 1e-3;
    let (dx, dy) = (b[0] - a[0], b[1] - a[1]);
    let len = (dx * dx + dy * dy).sqrt();
    if len < EPS {
        return None;
    }
    let n = [-dy / len * STEP, dx / len * STEP];
    let ahead = [(a[0] + b[0]) / 2. + n[0], (a[1] + b[1]) / 2. + n[1], 0.];
    Some(if prism.covers(ahead) { [-n[0], -n[1]] } else { n })
}

// A portal is a finite break in the terrain. Its outside edge belongs to the
// approach and its inside edge samples the independent surface over the bore.
struct Portal {
    edge: [Point; 2],
    upper: [f64; 2],
}

fn split_portal(poly: Vec<Point>, edge: [Point; 2]) -> Vec<Vec<Point>> {
    let [a, b] = edge;
    let d: Vec<_> = poly.iter().map(|p| cross(a, b, *p)).collect();
    if !d.iter().any(|v| *v < -EPS) || !d.iter().any(|v| *v > EPS) {
        return vec![poly];
    }
    let mut sides = [Vec::new(), Vec::new()];
    let (dx, dy) = (b[0] - a[0], b[1] - a[1]);
    let length2 = dx * dx + dy * dy;
    let mut lo = f64::INFINITY;
    let mut hi = f64::NEG_INFINITY;
    let mut crossing = |p: Point| {
        let t = ((p[0] - a[0]) * dx + (p[1] - a[1]) * dy) / length2;
        lo = lo.min(t);
        hi = hi.max(t);
    };
    for i in 0..poly.len() {
        let j = (i + 1) % poly.len();
        let p = poly[i];
        if d[i] >= -EPS {
            sides[0].push(p);
        }
        if d[i] <= EPS {
            sides[1].push(p);
        }
        if d[i].abs() <= EPS {
            crossing(p);
        }
        if (d[i] > EPS && d[j] < -EPS) || (d[i] < -EPS && d[j] > EPS) {
            let t = d[i] / (d[i] - d[j]);
            let q = std::array::from_fn(|k| p[k] + t * (poly[j][k] - p[k]));
            crossing(q);
            sides[0].push(q);
            sides[1].push(q);
        }
    }
    if hi < -EPS || lo > 1. + EPS {
        return vec![poly];
    }
    sides.into_iter().collect()
}

fn portal_pieces(
    pts: [Point; 3],
    ids: &BTreeSet<usize>,
    portals: &[Portal],
    edges: &[[Point; 2]],
    approach_ids: &BTreeSet<usize>,
    approaches: &[([Point; 3], f64)],
    approach_edges: &[[Point; 2]],
) -> Vec<Vec<Point>> {
    let mut pieces = vec![pts.to_vec()];
    for &j in ids {
        pieces = pieces
            .into_iter()
            .flat_map(|p| split_portal(p, edges[j]))
            .collect();
    }
    let mut seams = BTreeSet::new();
    for &i in approach_ids {
        for j in 3 * i..3 * i + 3 {
            pieces = pieces
                .into_iter()
                .flat_map(|p| split_portal(p, approach_edges[j]))
                .collect();
            seams.insert(j);
        }
    }
    let mut triangles = Vec::new();
    for mut poly in pieces {
        split_rim_points(&mut poly, ids, edges, f64::INFINITY);
        split_rim_points(&mut poly, &seams, approach_edges, f64::INFINITY);
        let centre =
            std::array::from_fn(|k| poly.iter().map(|p| p[k]).sum::<f64>() / poly.len() as f64);
        for p in &mut poly {
            // All incident terrain faces use the same edge height, even where
            // the approach changes width or the tunnel row crosses the grid obliquely.
            for &i in approach_ids {
                let (face, area) = approaches[i];
                let w = weights(face, area, *p);
                if w.iter().all(|v| *v >= -EPS) {
                    p[2] = (0..3).map(|k| w[k] * face[k][2]).sum();
                    break;
                }
            }
            for &j in ids {
                let portal = &portals[j];
                let [a, b] = portal.edge;
                let Some((_, floor)) = row_point(*p, portal.edge, f64::INFINITY) else {
                    continue;
                };
                if cross(a, b, centre) > 0. {
                    let axis = usize::from((b[1] - a[1]).abs() > (b[0] - a[0]).abs());
                    let t = (floor[axis] - a[axis]) / (b[axis] - a[axis]);
                    p[2] = portal.upper[0] + t * (portal.upper[1] - portal.upper[0]);
                } else {
                    p[2] = floor[2];
                }
                break;
            }
        }
        if poly.len() == 3 {
            triangles.push(poly);
        } else {
            // The banked rim can lift different vertices by different amounts.
            // Subtract the vault from planar triangles, preserving every rim knot.
            let mid =
                std::array::from_fn(|k| poly.iter().map(|p| p[k]).sum::<f64>() / poly.len() as f64);
            for i in 0..poly.len() {
                let (a, b) = (poly[i], poly[(i + 1) % poly.len()]);
                if cross(mid, a, b).abs() > EPS {
                    triangles.push(vec![mid, a, b]);
                }
            }
        }
    }
    triangles
}

#[pyfunction]
#[pyo3(signature = (vertices, indices, floors, heights, depth, rows, clearance, depths=None, lays=None, *, openings=None, approaches=None))]
pub fn structure_cut<'py>(
    py: Python<'py>,
    vertices: PyReadonlyArray2<'py, f64>,
    indices: PyReadonlyArray2<'py, i64>,
    floors: PyReadonlyArray2<'py, f64>,
    heights: PyReadonlyArray2<'py, f64>,
    depth: f64,
    rows: PyReadonlyArray2<'py, f64>,
    clearance: f64,
    depths: Option<PyReadonlyArray2<'py, f64>>,
    lays: Option<PyReadonlyArray1<'py, bool>>,
    openings: Option<PyReadonlyArray2<'py, f64>>,
    approaches: Option<PyReadonlyArray2<'py, f64>>,
) -> PyResult<(
    Bound<'py, PyArray2<f64>>,
    Bound<'py, PyArray2<i64>>,
    Bound<'py, PyArray1<i64>>,
)> {
    let (v, t, f, h) = (
        vertices.as_array(),
        indices.as_array(),
        floors.as_array(),
        heights.as_array(),
    );
    let rows = rows.as_array();
    let given = depths.as_ref().map(|d| d.as_array());
    let lays = lays.as_ref().map(|l| l.as_array());
    if given.is_some_and(|d| d.shape() != [h.nrows(), 3] || d.iter().any(|v| !v.is_finite() || *v <= 0.0))
        || lays.is_some_and(|l| l.len() != h.nrows())
    {
        return Err(pyo3::exceptions::PyValueError::new_err(
            "Invalid structure cut depths or lays",
        ));
    }
    let openings = openings.as_ref().map(|p| p.as_array());
    if openings
        .as_ref()
        .is_some_and(|p| p.ncols() != 4 || p.nrows() % 2 != 0)
    {
        return Err(pyo3::exceptions::PyValueError::new_err(
            "Invalid portal edges",
        ));
    }
    let approaches = approaches.as_ref().map(|p| p.as_array());
    if approaches
        .as_ref()
        .is_some_and(|p| p.ncols() != 3 || p.nrows() % 3 != 0)
    {
        return Err(pyo3::exceptions::PyValueError::new_err(
            "Invalid approach triangles",
        ));
    }
    if rows.ncols() != 3
        || rows.nrows() % 2 != 0
        || !depth.is_finite()
        || depth <= 0.0
        || !clearance.is_finite()
        || clearance < depth
        || v.ncols() != 3
        || t.ncols() != 3
        || f.ncols() != 3
        || h.ncols() != 3
        || f.nrows() != 3 * h.nrows()
        || t.iter().any(|i| *i < 0 || *i as usize >= v.nrows())
    {
        return Err(pyo3::exceptions::PyValueError::new_err(
            "Invalid structure cut arrays",
        ));
    }
    let (pout, tout, source) = py.allow_threads(|| {
        // Marked vertices are float32 CDAE coordinates translated into the common anchor frame.
        // Only the terminal cells can extend down to the approach. Preserve a separate road
        // wherever the vertical separation leaves driving clearance.
        let mut ends = BTreeSet::new();
        let mut segments = Vec::new();
        let mut row_grid: HashMap<_, Vec<usize>> = HashMap::new();
        let key = |p: Point| p.map(|v| if v == 0. { 0 } else { v.to_bits() });
        for i in 0..rows.nrows() / 2 {
            let edge: [Point; 2] =
                std::array::from_fn(|j| std::array::from_fn(|k| rows[[2 * i + j, k]]));
            if edge[0] == edge[1] {
                continue;
            }
            for p in edge {
                ends.insert(key(p));
            }
            for bucket in buckets(&edge) {
                row_grid.entry(bucket).or_default().push(segments.len());
            }
            segments.push(edge);
        }
        let mut portals = Vec::new();
        let mut portal_edges = Vec::new();
        let mut portal_grid: HashMap<_, Vec<usize>> = HashMap::new();
        if let Some(data) = openings {
            for i in 0..data.nrows() / 2 {
                let edge: [Point; 2] =
                    std::array::from_fn(|j| std::array::from_fn(|k| data[[2 * i + j, k]]));
                if (edge[0][0] - edge[1][0]).hypot(edge[0][1] - edge[1][1]) <= EPS {
                    continue;
                }
                for bucket in buckets(&edge) {
                    portal_grid.entry(bucket).or_default().push(portals.len());
                }
                portal_edges.push(edge);
                portals.push(Portal {
                    edge,
                    upper: [data[[2 * i, 3]], data[[2 * i + 1, 3]]],
                });
            }
        }
        let mut approach_faces = Vec::new();
        let mut approach_edges = Vec::new();
        let mut approach_grid: HashMap<_, Vec<usize>> = HashMap::new();
        if let Some(data) = approaches {
            for i in 0..data.nrows() / 3 {
                let floor: [Point; 3] =
                    std::array::from_fn(|j| std::array::from_fn(|k| data[[3 * i + j, k]]));
                let area = cross(floor[0], floor[1], floor[2]);
                if area.abs() <= EPS {
                    continue;
                }
                for key in buckets(&floor) {
                    approach_grid
                        .entry(key)
                        .or_default()
                        .push(approach_faces.len());
                }
                for j in 0..3 {
                    approach_edges.push([floor[j], floor[(j + 1) % 3]]);
                }
                approach_faces.push((floor, area));
            }
        }
        let mut prisms = Vec::new();
        let mut grid: HashMap<_, Vec<usize>> = HashMap::new();
        for i in 0..h.nrows() {
            let floor: [Point; 3] =
                std::array::from_fn(|j| std::array::from_fn(|k| f[[3 * i + j, k]]));
            let area = cross(floor[0], floor[1], floor[2]);
            if area.abs() < EPS {
                continue;
            }
            for key in buckets(&floor) {
                grid.entry(key).or_default().push(prisms.len());
            }
            let lay = lays.is_some_and(|l| l[i]);
            // A laid prism keeps its slab's depth at an end row too: reaching down to the approach there would lay
            // the ground in a pit under the abutment. The join is the row's side and its snapped points either way.
            let depths: Point = std::array::from_fn(|k| {
                if !lay && ends.contains(&key(floor[k])) {
                    clearance
                } else {
                    given.map_or(depth, |d| d[[i, k]])
                }
            });
            prisms.push(Prism {
                floor,
                area,
                depths,
                heights: std::array::from_fn(|k| h[[i, k]]),
                lays: lay,
            });
        }
        let mut added: Vec<Point> = Vec::new();
        let mut faces: Vec<[i64; 3]> = Vec::new();
        let mut source = Vec::new();
        let mut knots = Knots::new();
        let mut heights = KnotHeights::new();
        let mut remnants = HashMap::new();
        let points = |face: [i64; 3]| face.map(|j| std::array::from_fn(|k| v[[j as usize, k]]));
        for i in 0..t.nrows() {
            let face: [i64; 3] = std::array::from_fn(|k| t[[i, k]]);
            let pts = points(face);
            let ids: BTreeSet<_> = buckets(&pts)
                .filter_map(|key| grid.get(&key))
                .flatten()
                .copied()
                .collect();
            let rims: BTreeSet<_> = buckets(&pts)
                .filter_map(|key| row_grid.get(&key))
                .flatten()
                .copied()
                .collect();
            let mouths: BTreeSet<_> = buckets(&pts)
                .filter_map(|k| portal_grid.get(&k))
                .flatten()
                .copied()
                .collect();
            let approaches: BTreeSet<_> = buckets(&pts)
                .filter_map(|k| approach_grid.get(&k))
                .flatten()
                .copied()
                .collect();
            if (ids.is_empty() && rims.is_empty() && mouths.is_empty() && approaches.is_empty())
                || cross(pts[0], pts[1], pts[2]).abs() < EPS
            {
                continue;
            }
            let mut pieces = if mouths.is_empty() && approaches.is_empty() {
                vec![pts.to_vec()]
            } else {
                portal_pieces(
                    pts,
                    &mouths,
                    &portals,
                    &portal_edges,
                    &approaches,
                    &approach_faces,
                    &approach_edges,
                )
            };
            // Laid pieces are not cut again: each lies on its own prism's footprint and is lowered after all of them.
            let mut laid: Vec<(usize, Vec<Point>)> = Vec::new();
            // Remove the tunnel void before any overlapping bridge prism claims terrain.
            for j in ids.iter().filter(|j| !prisms[**j].lays).chain(ids.iter().filter(|j| prisms[**j].lays)) {
                let mut kept = Vec::new();
                let mut inside = Vec::new();
                for poly in pieces {
                    prisms[*j].subtract(poly, &mut kept, &mut inside);
                }
                laid.extend(inside.into_iter().map(|poly| (*j, poly)));
                pieces = kept;
                if pieces.is_empty() {
                    break;
                }
            }
            let edges = source_edges(face, pts);
            for poly in &mut pieces {
                split_rim_points(poly, &rims, &segments, clearance);
            }
            for poly in pieces.iter().chain(laid.iter().map(|(_, poly)| poly)) {
                for &p in poly.iter() {
                    for edge in &edges {
                        if let Some(t) = edge.parameter(p) {
                            if t > EPS && t < 1. - EPS {
                                knots.entry(edge.id).or_default().push(t);
                                knot_height(&mut heights, edge.id, t, p[2]);
                            }
                        }
                    }
                }
            }
            if pieces.len() != 1 || pieces[0] != pts || !rims.is_empty() || !laid.is_empty() {
                remnants.insert(i, (pieces, rims, laid, mouths));
            }
        }
        for ts in knots.values_mut() {
            ts.sort_unstable_by(f64::total_cmp);
            ts.dedup_by(|a, b| (*a - *b).abs() <= EPS);
        }
        for i in 0..t.nrows() {
            let face: [i64; 3] = std::array::from_fn(|k| t[[i, k]]);
            let pts = points(face);
            let edges = source_edges(face, pts);
            let split = edges.iter().any(|e| knots.contains_key(&e.id))
                && cross(pts[0], pts[1], pts[2]).abs() >= EPS;
            let (pieces, rims, laid, mouths) = match remnants.remove(&i) {
                Some(work) => work,
                None if split => (vec![pts.to_vec()], BTreeSet::new(), Vec::new(), BTreeSet::new()),
                None => {
                    faces.push(face);
                    source.push(i as i64);
                    continue;
                }
            };
            let snap = |p: Point| {
                rims.iter()
                    .filter_map(|j| row_point(p, segments[*j], clearance))
                    .min_by(|(da, a), (db, b)| {
                        da.total_cmp(db)
                            .then_with(|| (a[2] - p[2]).abs().total_cmp(&(b[2] - p[2]).abs()))
                    })
                    .map_or(p, |(_, q)| q)
            };
            let mut out = Mesh { first: v.nrows(), added: &mut added, faces: &mut faces, source: &mut source };
            for mut poly in pieces {
                if split {
                    poly = subdivide(&poly, &edges, &knots, &heights);
                }
                for p in &mut poly {
                    // This point already belongs to one side of the opening.
                    // A bridge-style proximity weld here would pull the cover down.
                    if mouths
                        .iter()
                        .any(|j| row_point(*p, portal_edges[*j], f64::INFINITY).is_some())
                    {
                        continue;
                    }
                    *p = snap(*p);
                }
                if poly == pts {
                    out.faces.push(face);
                    out.source.push(i as i64);
                    continue;
                }
                out.polygon(poly, i);
            }
            for (j, mut poly) in laid {
                if split {
                    poly = subdivide(&poly, &edges, &knots, &heights);
                }
                let top = poly.clone();
                for p in &mut poly {
                    // The deepest bottom of every laid prism over it: under two deck triangles, under both.
                    let mut z = p[2].min(prisms[j].bottom(*p));
                    for o in buckets(&[*p]).filter_map(|key| grid.get(&key)).flatten() {
                        if prisms[*o].lays && prisms[*o].covers(*p) {
                            z = z.min(prisms[*o].bottom(*p));
                        }
                    }
                    p[2] = z;
                }
                let n = top.len();
                for e in 0..n {
                    let (a, b) = (top[e], top[(e + 1) % n]);
                    let (la, lb) = (poly[e], poly[(e + 1) % n]);
                    if prisms[j].side_of(a, b).is_none() || (a[2] - la[2] <= EPS && b[2] - lb[2] <= EPS) {
                        continue;
                    }
                    let Some(outward) = beyond(&prisms[j], a, b) else {
                        continue;
                    };
                    // Another bridge triangle beside it lays the ground there too: the two meet under the slab.
                    let probe = [(a[0] + b[0]) / 2. + outward[0], (a[1] + b[1]) / 2. + outward[1], 0.];
                    if buckets(&[probe]).filter_map(|key| grid.get(&key)).flatten()
                        .any(|o| *o != j && prisms[*o].lays && prisms[*o].covers(probe))
                    {
                        continue;
                    }
                    // Seen from where its rim stands: over the slab's top from the deck (a bank beside it), under it
                    // from outside (a valley side); the slab's own side hides the rest. Facing out only, a bank's strip
                    // showed the deck its back and the sky beside a deck in a notch (Gorges de Daluis).
                    let (ra, rb) = (snap(a), snap(b));
                    let over = |p: Point| p[2] > prisms[j].top(p) + EPS;
                    if over(ra) || over(rb) {
                        out.strip(ra, rb, lb, la, [-outward[0], -outward[1]], i);
                    }
                    if !over(ra) || !over(rb) {
                        out.strip(ra, rb, lb, la, outward, i);
                    }
                }
                out.polygon(poly, i);
            }
        }
        (added, faces, source)
    });
    Ok((
        Array2::from_shape_vec((pout.len(), 3), pout.into_iter().flatten().collect())
            .unwrap()
            .into_pyarray(py),
        Array2::from_shape_vec((tout.len(), 3), tout.into_iter().flatten().collect())
            .unwrap()
            .into_pyarray(py),
        source.into_pyarray(py),
    ))
}
