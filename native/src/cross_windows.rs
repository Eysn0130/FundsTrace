//! Enumerate sparse cross-source windows in bounded pages. Labels are
//! opaque equality classes, zero means absent. No date, currency, issuer,
//! identity or auto-fold policy is inferred by this index.
use pyo3::exceptions::{PyMemoryError, PyValueError};
use pyo3::prelude::*;
use std::collections::HashMap;

const END: u32 = u32::MAX;
const ONE: usize = 0;
const TWO: usize = 1;
const OTHER: usize = 2;
const ANY: usize = 3;
type Point = (i64, u32, u32, u32, u32);
type Key = (usize, u8, u32);

fn present((_, _, a, b, _): Point) -> u8 {
    u8::from(a != 0) | (u8::from(b != 0) << 1)
}

struct Back {
    prior: [u32; 4],
    // Jump over a whole stretch of the same source in a chain.
    different: [u32; 4],
}

#[pyclass(module = "app._native")]
struct CrossWindows {
    points: Vec<Point>,
    short: u64,
    horizon: u64,
    heads: HashMap<Key, u32>,
    back: Vec<Back>,
    lanes: Vec<(usize, u32)>,
    next: usize,
}

impl CrossWindows {
    fn build(points: Vec<Point>, short: u64, horizon: u64) -> Result<Self, ()> {
        let mut back = Vec::new();
        back.try_reserve_exact(points.len()).map_err(|_| ())?;
        let mut lanes = Vec::new();
        lanes.try_reserve_exact(10).map_err(|_| ())?;
        Ok(Self {
            points,
            short,
            horizon,
            heads: HashMap::new(),
            back,
            lanes,
            next: 0,
        })
    }

    fn record(&mut self) -> Result<(), ()> {
        let pos = self.back.len();
        let point @ (_, source, a, b, party) = self.points[pos];
        let mask = present(point);
        self.heads.try_reserve(4).map_err(|_| ())?;
        let mut back = Back {
            prior: [END; 4],
            different: [END; 4],
        };
        for key @ (lane, _, label) in [
            (ONE, 0, a),
            (TWO, 0, b),
            (OTHER, mask, party),
            (ANY, mask, 0),
        ] {
            if lane < OTHER && label == 0 {
                continue;
            }
            if let Some(prev) = self.heads.insert(key, pos as u32) {
                back.prior[lane] = prev;
                back.different[lane] = if self.points[prev as usize].1 == source {
                    self.back[prev as usize].different[lane]
                } else {
                    prev
                };
            }
        }
        self.back.push(back);
        Ok(())
    }

    fn start(&mut self) -> Result<(), ()> {
        let point @ (time, _, a, b, party) = self.points[self.next];
        // Do not index a simultaneous point until the entire instant is
        // past. The caller retains those points for its own tie rules.
        while self.back.len() < self.next && self.points[self.back.len()].0 < time {
            self.record()?;
        }
        let mut seek = |key: Key| {
            if let Some(&pos) = self.heads.get(&key) {
                self.lanes.push((key.0, pos));
            }
        };
        if a != 0 {
            seek((ONE, 0, a));
        }
        if b != 0 {
            seek((TWO, 0, b));
        }
        // Two unequal, present labels rule out a weak match. Every weak
        // candidate left over has disjoint presence masks. Query each once.
        for mask in 0..4 {
            if mask & present(point) == 0 {
                if party == 0 {
                    seek((ANY, mask, 0));
                } else {
                    seek((OTHER, mask, 0));
                    seek((OTHER, mask, party));
                }
            }
        }
        self.next += 1;
        Ok(())
    }

    fn take(&mut self, limit: usize) -> Result<Vec<(u32, u32)>, ()> {
        let mut out = Vec::new();
        out.try_reserve_exact(limit.min(self.points.len()))
            .map_err(|_| ())?;
        while out.len() < limit {
            let Some((lane, index)) = self.lanes.last_mut() else {
                if self.next == self.points.len() {
                    break;
                }
                self.start()?;
                continue;
            };
            let right = self.next - 1;
            let (time, source, a, _, _) = self.points[right];
            let left = *index as usize;
            let (previous, other, b, _, _) = self.points[left];
            let gap = time.abs_diff(previous);
            let axis = *lane;
            if gap >= self.horizon || (axis >= OTHER && gap > self.short) {
                self.lanes.pop();
                continue;
            }
            let back = &self.back[left];
            *index = if source == other {
                back.different[axis]
            } else {
                back.prior[axis]
            };
            if *index == END {
                self.lanes.pop();
            }
            // When both equality classes agree, ONE owns this pair.
            if source != other && !(axis == TWO && a != 0 && a == b) {
                out.try_reserve(1).map_err(|_| ())?;
                out.push((left as u32, right as u32));
            }
        }
        Ok(out)
    }
}

fn memory() -> PyErr {
    PyMemoryError::new_err("cross-source window index")
}

#[pymethods]
impl CrossWindows {
    #[new]
    fn new(py: Python<'_>, points: Vec<Point>, short: u64, horizon: u64) -> PyResult<Self> {
        if short >= horizon
            || points.len() > u32::MAX as usize
            || points.windows(2).any(|pair| pair[0].0 > pair[1].0)
        {
            return Err(PyValueError::new_err("invalid cross-source window"));
        }
        py.detach(move || Self::build(points, short, horizon))
            .map_err(|_| memory())
    }

    fn page(&mut self, py: Python<'_>, limit: usize) -> PyResult<Vec<(u32, u32)>> {
        if !(1..=65536).contains(&limit) {
            return Err(PyValueError::new_err("invalid window page size"));
        }
        py.detach(|| self.take(limit)).map_err(|_| memory())
    }
}

// The two sorted point streams are supplied by the caller. For each
// point return its half-open interval of neighbors in the opposite
// stream within a closed distance. Equal intervals identify identical
// neighbor sets, even when the number of edges is quadratic.
fn bands(points: &[(i64, bool)], radius: u64) -> Result<Vec<(u32, u32)>, PyErr> {
    if points.len() > u32::MAX as usize || points.windows(2).any(|w| w[0].0 > w[1].0) {
        return Err(PyValueError::new_err("invalid window point order"));
    }
    let mut out = Vec::new();
    out.try_reserve_exact(points.len()).map_err(|_| memory())?;
    let mut low = 0;
    let mut high = 0;
    let mut start = [0_u32; 2];
    let mut stop = [0_u32; 2];
    for &(at, side) in points {
        while low < points.len() && points[low].0 < at && at.abs_diff(points[low].0) > radius {
            start[usize::from(points[low].1)] += 1;
            low += 1;
        }
        while high < points.len() && (points[high].0 <= at || at.abs_diff(points[high].0) <= radius)
        {
            stop[usize::from(points[high].1)] += 1;
            high += 1;
        }
        let other = usize::from(!side);
        out.push((start[other], stop[other]));
    }
    Ok(out)
}

#[pyfunction]
fn cross_bands(py: Python<'_>, points: Vec<(i64, bool)>, radius: u64) -> PyResult<Vec<(u32, u32)>> {
    py.detach(move || bands(&points, radius))
}

pub(super) fn register(m: &Bound<'_, PyModule>) -> PyResult<()> {
    m.add_function(wrap_pyfunction!(cross_bands, m)?)?;
    m.add_class::<CrossWindows>()
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn cross_source_boundaries_match_all_distances() {
        let points = [
            (i64::MIN, true),
            (-3, false),
            (-2, false),
            (-2, true),
            (0, true),
            (1, false),
            (1, false),
            (3, true),
            (i64::MAX, false),
        ];
        for radius in [0, 1, 2, 3, 4, 1 << 63, u64::MAX] {
            let answer = bands(&points, radius).unwrap();
            for (&(at, side), &(begin, end)) in points.iter().zip(answer.iter()) {
                let other = points.iter().filter(|p| p.1 != side);
                let below = other
                    .clone()
                    .filter(|p| p.0 < at && p.0.abs_diff(at) > radius)
                    .count();
                let inside = other.filter(|p| p.0.abs_diff(at) <= radius).count();
                assert_eq!((begin as usize, end as usize), (below, below + inside));
            }
        }
    }

    #[test]
    fn every_pair_with_ties_wildcards_missing_marks_and_split_pages() {
        let mut points = vec![(i64::MIN, 1, 1, 2, 1)];
        for i in 0..205u32 {
            points.push(((i / 5) as i64 - 20, i / 15, i % 3, i % 4, (i / 5) % 5));
        }
        points.push((i64::MAX, 2, 1, 2, 2));
        let mut expected = vec![];
        for (i, &(left, one, a, b, c)) in points.iter().enumerate() {
            for (j, &(right, two, x, y, z)) in points.iter().enumerate().skip(i + 1) {
                let gap = right.abs_diff(left);
                let strong = (a != 0 && a == x) || (b != 0 && b == y);
                let weak = (a == 0 || x == 0) && (b == 0 || y == 0) && (c == 0 || z == 0 || c == z);
                if one != two && gap > 0 && gap < 17 && (strong || (gap <= 4 && weak)) {
                    expected.push((i as u32, j as u32));
                }
            }
        }
        for size in [1, 7, 1024] {
            let mut index = CrossWindows::build(points.clone(), 4, 17).unwrap();
            let mut found = vec![];
            loop {
                let page = index.take(size).unwrap();
                if page.is_empty() {
                    break;
                }
                assert!(page.len() <= size);
                found.extend(page);
            }
            found.sort_unstable();
            assert_eq!(expected, found);
            assert!(index.take(1).unwrap().is_empty());
        }
    }
}
