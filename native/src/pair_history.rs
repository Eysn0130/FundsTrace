//! Last explicit relation of two endpoints, without expanding a negative
//! decision over two sets into a product. The caller resolves identities,
//! decides ordering and supplies each affirmative pair separately.
use pyo3::exceptions::{PyMemoryError, PyValueError};
use pyo3::prelude::*;
use std::collections::HashMap;

type Event = (bool, Vec<i64>, Vec<i64>);

fn memory() -> PyErr {
    PyMemoryError::new_err("unable to allocate decision index")
}

fn invalid() -> PyErr {
    PyValueError::new_err("invalid pair decision")
}

fn key(a: i64, b: i64) -> (i64, i64) {
    (a.min(b), a.max(b))
}

// Two adjacent values encode the sides of one event. The sorted
// postings keep the full history for an endpoint in a single slice.
type Posting = (i64, usize);

#[pyclass(module = "app._native", frozen)]
#[derive(Default)]
struct PairHistory {
    postings: Vec<Posting>,
    joined: HashMap<(i64, i64), usize>,
}

impl PairHistory {
    fn index(events: Vec<Event>) -> PyResult<Self> {
        let mut result = Self::default();
        let total = events
            .iter()
            .filter(|(apart, a, b)| *apart && !a.is_empty() && !b.is_empty())
            .try_fold(0usize, |n, (_, a, b)| {
                n.checked_add(a.len())?.checked_add(b.len())
            })
            .ok_or_else(memory)?;
        result
            .postings
            .try_reserve_exact(total)
            .map_err(|_| memory())?;
        for (at, (apart, left, right)) in events.into_iter().enumerate() {
            if !apart {
                let ([a], [b]) = (&left[..], &right[..]) else {
                    return Err(invalid());
                };
                if a == b {
                    return Err(invalid());
                }
                result.joined.try_reserve(1).map_err(|_| memory())?;
                result.joined.insert(key(*a, *b), at);
            } else if !left.is_empty() && !right.is_empty() {
                // Two slots per event fit in usize because each stored
                // event takes more than two bytes even for empty sides.
                result
                    .postings
                    .extend(left.into_iter().map(|id| (id, at * 2)));
                result
                    .postings
                    .extend(right.into_iter().map(|id| (id, at * 2 + 1)));
            }
        }
        result.postings.sort_unstable();
        if result
            .postings
            .windows(2)
            .any(|row| row[0].0 == row[1].0 && row[0].1 / 2 == row[1].1 / 2)
        {
            return Err(invalid());
        }
        Ok(result)
    }

    fn active(&self, a: i64, b: i64, at: usize) -> bool {
        self.joined.get(&key(a, b)).is_none_or(|&last| last < at)
    }

    fn entries(&self, id: i64) -> &[Posting] {
        let from = self.postings.partition_point(|x| x.0 < id);
        let tail = &self.postings[from..];
        &tail[..tail.partition_point(|x| x.0 == id)]
    }

    fn marked(&self, mut ids: Vec<i64>) -> PyResult<Vec<i64>> {
        // Only visit the chosen endpoints' histories. Every row index
        // here names the first occurrence of that ID in the caller's
        // order. No decision expands into a product of its two sides.
        let mut chosen = Vec::new();
        chosen.try_reserve_exact(ids.len()).map_err(|_| memory())?;
        chosen.extend(ids.iter().copied().zip(0usize..));
        chosen.sort_unstable();
        chosen.dedup_by_key(|entry| entry.0);
        let mut matches = Vec::new();
        matches
            .try_reserve_exact(chosen.len().min(self.postings.len()))
            .map_err(|_| memory())?;
        for (id, row) in chosen {
            let entries = self.entries(id);
            matches.try_reserve(entries.len()).map_err(|_| memory())?;
            matches.extend(entries.iter().map(|&(_, slot)| (slot, row)));
        }
        matches.sort_unstable();
        let mut keep = Vec::new();
        keep.try_reserve_exact(ids.len()).map_err(|_| memory())?;
        keep.resize(ids.len(), false);
        for group in matches.chunk_by(|a, b| a.0 / 2 == b.0 / 2) {
            let at = group[0].0 / 2;
            let (left, right) = group.split_at(group.partition_point(|x| x.0 & 1 == 0));
            if left.is_empty() || right.is_empty() {
                continue;
            }
            for (a, b) in [(left, right), (right, left)] {
                for &(_, i) in a {
                    if !keep[i]
                        && (self.joined.is_empty()
                            || b.iter().any(|&(_, j)| self.active(ids[i], ids[j], at)))
                    {
                        keep[i] = true;
                    }
                }
            }
        }
        let mut position = 0;
        ids.retain(|_| {
            position += 1;
            keep[position - 1]
        });
        Ok(ids)
    }
}

#[pymethods]
impl PairHistory {
    #[new]
    fn new(py: Python<'_>, events: Vec<Event>) -> PyResult<Self> {
        py.detach(move || Self::index(events))
    }

    fn members(&self, py: Python<'_>, ids: Vec<i64>) -> PyResult<Vec<i64>> {
        py.detach(move || self.marked(ids))
    }

    fn separate(&self, a: i64, b: i64) -> bool {
        let (one, two) = (self.entries(a), self.entries(b));
        let (mut i, mut j) = (one.len(), two.len());
        while i != 0 && j != 0 {
            let x = one[i - 1].1;
            let y = two[j - 1].1;
            if x / 2 == y / 2 && x != y {
                return self.active(a, b, x / 2);
            }
            i -= usize::from(x / 2 >= y / 2);
            j -= usize::from(x / 2 <= y / 2);
        }
        false
    }
}

pub(super) fn register(m: &Bound<'_, PyModule>) -> PyResult<()> {
    m.add_class::<PairHistory>()
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn later_pairs_never_revive_an_old_exclusion() {
        let history = PairHistory::index(vec![
            (true, vec![1, 2], vec![3, 4]),
            (false, vec![3], vec![1]),
            (false, vec![1], vec![5]),
            (false, vec![1], vec![4]),
            (false, vec![2], vec![3]),
            (true, vec![3, 2], vec![6]),
        ])
        .unwrap();
        assert!(!history.separate(1, 3));
        assert!(!history.separate(2, 3));
        assert!(history.separate(4, 2));
        assert!(history.separate(3, 6));
        assert_eq!(history.marked(vec![3, 4, 2, 1]).unwrap(), vec![4, 2]);
        assert_eq!(history.marked(vec![2, 3, 5, 6]).unwrap(), vec![2, 3, 6]);
        assert!(history.marked(vec![2, 3]).unwrap().is_empty());
    }

    #[test]
    fn memberships_remain_linear_in_two_long_sides() {
        let n = 16_384_i64;
        let history = PairHistory::index(vec![
            (true, (0..n).collect(), (n..2 * n).collect()),
            (false, vec![0], vec![n]),
        ])
        .unwrap();
        assert_eq!(history.postings.len(), 2 * n as usize);
        assert!(!history.separate(0, n));
        assert!(history.separate(n - 1, n));
        assert!(history.marked(vec![0, n]).unwrap().is_empty());
        assert_eq!(
            history.marked((0..2 * n).collect()).unwrap().len(),
            2 * n as usize
        );
    }

    #[test]
    fn selections_skip_unrelated_books_and_repeated_ids_do_not_reorder_answers() {
        let low = i64::MIN;
        let high = i64::MAX;
        let history = PairHistory::index(vec![
            (true, vec![low, 10, high], vec![20, -5]),
            (true, vec![2], vec![3]),
            (false, vec![20], vec![high]),
            (true, vec![high, -5], vec![low]),
            (false, vec![low], vec![-5]),
            (true, vec![20, high], vec![2]),
        ])
        .unwrap();
        assert!(!history.separate(low, low));
        assert!(!history.separate(high, 20));
        assert!(history.separate(low, high));
        assert!(history.separate(high, low));
        assert!(!history.separate(low, -5));
        assert_eq!(
            history.marked(vec![20, high, 20]).unwrap(),
            Vec::<i64>::new()
        );
        assert_eq!(
            history
                .marked(vec![-5, high, 2, 10, 20, low, 3, low, -5])
                .unwrap(),
            vec![-5, high, 2, 10, 20, low, 3]
        );
        assert_eq!(history.marked(vec![2, 2, 3, 3]).unwrap(), vec![2, 3]);
    }
}
