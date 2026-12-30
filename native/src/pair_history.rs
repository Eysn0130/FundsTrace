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

type Profile<'a> = (i64, &'a [Posting]);

fn compare_profiles(a: &Profile<'_>, b: &Profile<'_>) -> std::cmp::Ordering {
    a.1.iter().map(|x| x.1).cmp(b.1.iter().map(|x| x.1))
}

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

    // Each affirmative permanently replaces every older affirmative sharing
    // either endpoint. A later exclusion can retire the new answer, never
    // restore its predecessor. The only pairs left to test are disjoint,
    // so their queries together scan at most all the negative postings.
    fn surviving_indices(&self) -> PyResult<Vec<usize>> {
        let mut last = HashMap::new();
        for (&(a, b), &at) in &self.joined {
            last.try_reserve(2).map_err(|_| memory())?;
            for id in [a, b] {
                let slot = last.entry(id).or_insert(at);
                *slot = at.max(*slot);
            }
        }
        let mut result = Vec::new();
        result
            .try_reserve_exact(last.len() / 2)
            .map_err(|_| memory())?;
        for (&(a, b), &at) in &self.joined {
            if last[&a] == at && last[&b] == at && !self.separate(a, b) {
                result.push(at);
            }
        }
        result.sort_unstable();
        Ok(result)
    }

    // A sufficient certificate only. Every member of 'one' must have
    // named the entire other side in an exclusion (not necessarily the
    // same one). Missing even one witness falls back to normal ranges.
    fn covered(&self, one: &[i64], all: &[i64]) -> PyResult<bool> {
        let mut count = HashMap::new();
        for &id in all {
            let entries = self.entries(id);
            if entries.is_empty() {
                return Ok(false);
            }
            for &(_, side) in entries {
                count.try_reserve(1).map_err(|_| memory())?;
                *count.entry(side).or_insert(0usize) += 1;
            }
        }
        Ok(one.iter().all(|&id| {
            self.entries(id)
                .iter()
                .any(|&(_, side)| count.get(&(side ^ 1)) == Some(&all.len()))
        }))
    }

    // A proved rectangle can have holes only at explicit affirmatives.
    // Keep the holes of displaced affirmatives; a later negative closes
    // one again. Never use these as positive matches in their own right.
    fn exceptions(
        &self,
        mut left: Vec<i64>,
        mut right: Vec<i64>,
    ) -> PyResult<Option<Vec<(i64, i64)>>> {
        if left.is_empty() || right.is_empty() {
            return Ok(Some(Vec::new()));
        }
        left.sort_unstable();
        right.sort_unstable();
        if left.windows(2).any(|v| v[0] == v[1])
            || right.windows(2).any(|v| v[0] == v[1])
            || left.iter().any(|id| right.binary_search(id).is_ok())
            || !(self.covered(&left, &right)? || self.covered(&right, &left)?)
        {
            return Ok(None);
        }
        let mut pairs = Vec::new();
        for &(a, b) in self.joined.keys() {
            let candidate = if left.binary_search(&a).is_ok() && right.binary_search(&b).is_ok() {
                (a, b)
            } else if left.binary_search(&b).is_ok() && right.binary_search(&a).is_ok() {
                (b, a)
            } else {
                continue;
            };
            if !self.separate(a, b) {
                pairs.try_reserve(1).map_err(|_| memory())?;
                pairs.push(candidate);
            }
        }
        pairs.sort_unstable();
        Ok(Some(pairs))
    }

    fn intersections(&self, ids: &[i64], distinct: bool) -> PyResult<Vec<(usize, usize)>> {
        // Only visit the chosen endpoints' histories. Every row index
        // here names the first occurrence of that ID in the caller's
        // order. No decision expands into a product of its two sides.
        let mut chosen = Vec::new();
        chosen.try_reserve_exact(ids.len()).map_err(|_| memory())?;
        chosen.extend(ids.iter().copied().zip(0usize..));
        chosen.sort_unstable();
        if distinct && chosen.windows(2).any(|pair| pair[0].0 == pair[1].0) {
            return Err(invalid());
        }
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
        Ok(matches)
    }

    // The two sides of an exclusion are sets. Partition each side by
    // its *later* exclusions, borrowing the original sorted postings.
    // A pair of parts is either wholly re-answered by a later negative
    // or has only individual affirmative answers to check.
    fn profiles<'a>(
        &'a self,
        ids: &[i64],
        part: &[(usize, usize)],
        at: usize,
    ) -> PyResult<Vec<Profile<'a>>> {
        let mut result = Vec::new();
        result.try_reserve_exact(part.len()).map_err(|_| memory())?;
        for &(_, i) in part {
            let entries = self.entries(ids[i]);
            let from = entries.partition_point(|&(_, slot)| slot / 2 <= at);
            result.push((ids[i], &entries[from..]));
        }
        result.sort_unstable_by(compare_profiles);
        Ok(result)
    }

    fn latest_negative(&self, a: i64, b: i64) -> Option<usize> {
        let (one, two) = (self.entries(a), self.entries(b));
        let (mut i, mut j) = (one.len(), two.len());
        while i != 0 && j != 0 {
            let x = one[i - 1].1;
            let y = two[j - 1].1;
            if x / 2 == y / 2 && x != y {
                return Some(x / 2);
            }
            i -= usize::from(x / 2 >= y / 2);
            j -= usize::from(x / 2 <= y / 2);
        }
        None
    }

    fn winners(&self, ids: Vec<i64>) -> PyResult<Vec<usize>> {
        let matches = self.intersections(&ids, true)?;
        let mut result = Vec::new();
        for group in matches.chunk_by(|a, b| a.0 / 2 == b.0 / 2) {
            let at = group[0].0 / 2;
            let (left, right) = group.split_at(group.partition_point(|x| x.0 & 1 == 0));
            if left.is_empty() || right.is_empty() {
                continue;
            }
            if self.excluded_at(ids[left[0].1], ids[right[0].1]) != Some(at) {
                if left.len() == 1 && right.len() == 1 {
                    continue;
                }
                let first = self.profiles(&ids, left, at)?;
                let second = self.profiles(&ids, right, at)?;
                let same = |a: &Profile<'_>, b: &Profile<'_>| compare_profiles(a, b).is_eq();
                if !first.chunk_by(same).any(|one| {
                    second.chunk_by(same).any(|two| {
                        self.latest_negative(one[0].0, two[0].0) == Some(at)
                            && one
                                .iter()
                                .any(|&(x, _)| two.iter().any(|&(y, _)| self.active(x, y, at)))
                    })
                }) {
                    continue;
                }
            }
            result.try_reserve(1).map_err(|_| memory())?;
            result.push(at);
        }
        Ok(result)
    }

    // Replay on two disjoint sets of observations making up two
    // payments. The latest surviving negative wins among negatives
    // when decisions have distinct sequence numbers. A pair can only
    // fail this test if there was an explicit later affirmative.
    fn between(&self, mut left: Vec<i64>, right: Vec<i64>) -> PyResult<Option<usize>> {
        if left.is_empty() || right.is_empty() {
            return Ok(None);
        }
        let border = left.len();
        left.try_reserve(right.len()).map_err(|_| memory())?;
        left.extend(right);
        let ids = left;
        let matches = self.intersections(&ids, true)?;
        for group in matches.chunk_by(|a, b| a.0 / 2 == b.0 / 2).rev() {
            let at = group[0].0 / 2;
            let (one, two) = group.split_at(group.partition_point(|x| x.0 & 1 == 0));
            // Within each side the rows follow the caller's input order.
            let (a, b) = one.split_at(one.partition_point(|x| x.1 < border));
            let (c, d) = two.split_at(two.partition_point(|x| x.1 < border));
            for (x, y) in [(a, d), (b, c)] {
                if !x.is_empty()
                    && !y.is_empty()
                    && (self.joined.is_empty()
                        || x.iter()
                            .any(|&(_, i)| y.iter().any(|&(_, j)| self.active(ids[i], ids[j], at))))
                {
                    return Ok(Some(at));
                }
            }
        }
        Ok(None)
    }

    fn marked(&self, mut ids: Vec<i64>) -> PyResult<Vec<i64>> {
        let matches = self.intersections(&ids, false)?;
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

    // A decision can name several observations of one current payment.
    // A later answer in the original rows and a later answer *across*
    // payments are separate vetoes. Test both before marking either.
    fn projected(
        &self,
        mut rows: Vec<(i64, i64)>,
        affirmatives: Vec<(i64, i64, usize)>,
    ) -> PyResult<Vec<i64>> {
        let mut shadow = HashMap::new();
        for (a, b, at) in affirmatives {
            if a == b {
                return Err(invalid());
            }
            shadow.try_reserve(1).map_err(|_| memory())?;
            let latest = shadow.entry(key(a, b)).or_insert(at);
            *latest = at.max(*latest);
        }
        // Within a side all the rows of one payment are consecutive.
        rows.sort_unstable_by_key(|&(id, rep)| (rep, id));
        let mut ids = Vec::new();
        ids.try_reserve_exact(rows.len()).map_err(|_| memory())?;
        ids.extend(rows.iter().map(|&(id, _)| id));
        let matches = self.intersections(&ids, true)?;
        let mut marked = std::collections::HashSet::new();
        let rep = |entry: &(usize, usize)| rows[entry.1].1;
        for group in matches.chunk_by(|a, b| a.0 / 2 == b.0 / 2) {
            let at = group[0].0 / 2;
            let (left, right) = group.split_at(group.partition_point(|x| x.0 & 1 == 0));
            if left.is_empty() || right.is_empty() {
                continue;
            }
            for (a, b) in [(left, right), (right, left)] {
                for first in a.chunk_by(|x, y| rep(x) == rep(y)) {
                    let x = rep(&first[0]);
                    if marked.contains(&x) {
                        continue;
                    }
                    for second in b.chunk_by(|u, v| rep(u) == rep(v)) {
                        let y = rep(&second[0]);
                        if x == y || shadow.get(&key(x, y)).is_some_and(|&i| i >= at) {
                            continue;
                        }
                        if self.joined.is_empty()
                            || first.iter().any(|&(_, i)| {
                                second.iter().any(|&(_, j)| self.active(ids[i], ids[j], at))
                            })
                        {
                            marked.try_reserve(1).map_err(|_| memory())?;
                            marked.insert(x);
                            break;
                        }
                    }
                }
            }
        }
        ids.clear();
        ids.extend(marked);
        ids.sort_unstable();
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

    fn surviving(&self, py: Python<'_>) -> PyResult<Vec<usize>> {
        py.detach(|| self.surviving_indices())
    }

    fn reopened(
        &self,
        py: Python<'_>,
        left: Vec<i64>,
        right: Vec<i64>,
    ) -> PyResult<Option<Vec<(i64, i64)>>> {
        py.detach(move || self.exceptions(left, right))
    }

    fn witnessed(&self, py: Python<'_>, ids: Vec<i64>) -> PyResult<Vec<usize>> {
        py.detach(move || self.winners(ids))
    }

    fn latest_between(
        &self,
        py: Python<'_>,
        left: Vec<i64>,
        right: Vec<i64>,
    ) -> PyResult<Option<usize>> {
        py.detach(move || self.between(left, right))
    }

    fn projected_members(
        &self,
        py: Python<'_>,
        rows: Vec<(i64, i64)>,
        affirmatives: Vec<(i64, i64, usize)>,
    ) -> PyResult<Vec<i64>> {
        py.detach(move || self.projected(rows, affirmatives))
    }

    fn separate(&self, a: i64, b: i64) -> bool {
        self.excluded_at(a, b).is_some()
    }

    fn excluded_at(&self, a: i64, b: i64) -> Option<usize> {
        self.latest_negative(a, b)
            .filter(|&at| self.active(a, b, at))
    }
}

pub(super) fn register(m: &Bound<'_, PyModule>) -> PyResult<()> {
    m.add_class::<PairHistory>()
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn exclusions_retire_only_the_last_pair_and_do_not_restore_a_predecessor() {
        let history = PairHistory::index(vec![
            (false, vec![1], vec![2]),
            (false, vec![3], vec![4]),
            (false, vec![2], vec![3]),
            (true, vec![1, 2], vec![3, 4]),
            (false, vec![5], vec![-8]),
            (false, vec![7], vec![6]),
            (false, vec![6], vec![7]),
            (false, vec![i64::MIN], vec![i64::MAX]),
            (true, vec![6, 7], vec![-8, 1]),
        ])
        .unwrap();
        assert_eq!(history.surviving_indices().unwrap(), vec![4, 6, 7]);
    }

    #[test]
    fn one_large_exclusion_retires_each_named_pair_exactly_once() {
        let n = 8192_i64;
        let mut events: Vec<Event> = (0..n).map(|i| (false, vec![i], vec![i + n])).collect();
        events.push((true, (0..n).step_by(2).collect(), (n..2 * n).collect()));
        let expected: Vec<usize> = (1..n as usize).step_by(2).collect();
        let history = PairHistory::index(events).unwrap();
        assert_eq!(history.surviving_indices().unwrap(), expected);
    }

    #[test]
    fn negative_on_original_records_is_distinct_from_one_on_representatives() {
        let history = PairHistory::index(vec![
            (true, vec![1, 2], vec![3, 4]),
            (false, vec![1], vec![3]),
            (false, vec![3], vec![5]),
            (true, vec![5], vec![3]),
        ])
        .unwrap();
        let rows = vec![(1, 1), (2, 1), (4, 3), (3, 3)];
        assert_eq!(history.excluded_at(1, 3), None);
        assert_eq!(history.excluded_at(4, 1), Some(0));
        assert_eq!(history.excluded_at(3, 5), Some(3));
        assert_eq!(history.projected(rows.clone(), vec![]).unwrap(), vec![1, 3]);
        assert!(history.projected(rows, vec![(1, 3, 1)]).unwrap().is_empty());
        assert!(history
            .projected(vec![(2, 1), (4, 1)], vec![])
            .unwrap()
            .is_empty());
        assert!(history.projected(vec![(2, 1), (2, 2)], vec![]).is_err());
    }

    #[test]
    fn a_union_of_later_answers_can_cover_an_earlier_side() {
        let n = 4096_i64;
        let left: Vec<_> = (1..=n).collect();
        let right: Vec<_> = (n + 1..=n * 2).collect();
        let mut events = vec![
            (true, left.clone(), right.clone()),
            (true, right.clone(), left[1..].to_vec()),
            (true, left[..1].to_vec(), right[1..].to_vec()),
        ];
        let mut all = left.clone();
        all.extend(&right);
        let open = PairHistory::index(events.clone()).unwrap();
        assert_eq!(open.winners(all.clone()).unwrap(), vec![0, 1, 2]);
        assert_eq!(open.winners(all[1..].to_vec()).unwrap(), vec![1]);
        events.push((false, vec![1], vec![n + 1]));
        events.push((false, vec![1], vec![-3]));
        let done = PairHistory::index(events).unwrap();
        assert_eq!(done.winners(all).unwrap(), vec![1, 2]);
        assert!(done.between(vec![1], vec![1, 2]).is_err());
        assert_eq!(done.between(right.clone(), left.clone()).unwrap(), Some(2));
        assert_eq!(done.between(left, vec![n + 1]).unwrap(), Some(1));
        assert_eq!(done.between(vec![n + 1], vec![1]).unwrap(), None);
        assert_eq!(done.between(vec![1, n + 2], vec![n + 1]).unwrap(), None);
    }

    #[test]
    fn dense_answers_have_only_explicit_exceptions() {
        let history = PairHistory::index(vec![
            (true, vec![1, 2], vec![5, 6, 7]),
            (true, vec![5, 6], vec![3]),
            (false, vec![6], vec![1]),
            (false, vec![1], vec![-8]),
            (false, vec![3], vec![5]),
            (true, vec![5], vec![3]),
        ])
        .unwrap();
        assert_eq!(
            history.exceptions(vec![1, 2, 3], vec![6, 5]).unwrap(),
            Some(vec![(1, 6)])
        );
        assert_eq!(
            history.exceptions(vec![5, 6], vec![1, 2, 3]).unwrap(),
            Some(vec![(6, 1)])
        );
        assert_eq!(
            history.exceptions(vec![1, 2, 3], vec![5, 6, 7]).unwrap(),
            None
        );
        assert_eq!(history.exceptions(vec![1, 1], vec![6]).unwrap(), None);
        assert_eq!(history.exceptions(vec![1, 2], vec![2, 6]).unwrap(), None);
    }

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
