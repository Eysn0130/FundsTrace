//! Display-only incidence and scene invalidation. No financial values cross
//! this ABI. Slots are stable within a binding. Edges are directed and unique.
mod labels;
use std::cell::RefCell;
use std::collections::HashMap;

type Pair = (u32, u32);
const NONE: u32 = u32::MAX;
const LIMIT: usize = 1_100_000;

#[derive(Default)]
struct Index {
    epoch: u32,
    pairs: Vec<Pair>,
    lookup: HashMap<Pair, u32>,
    // Slot adjacency stays in painter order. Old JS snapshots take a copy.
    incident: Vec<Vec<u32>>,
}

impl Index {
    // Input: prior epoch (0 = fresh binding), epoch, n, m, n dirty bits,
    // then m (source, target, dirty) triples in new wire order.
    fn update(&mut self, input: &[u32]) -> Option<Vec<u32>> {
        let &[prior, epoch, nodes, edges, ..] = input else {
            return None;
        };
        let (n, m) = (nodes as usize, edges as usize);
        if n > LIMIT
            || m > LIMIT - n
            || epoch == 0
            || epoch == prior
            || input.len() != 4 + n + 3 * m
            || (prior != 0 && (prior != self.epoch || self.incident.len() != n))
        {
            return None;
        }
        let flags = &input[4..4 + n];
        if flags.iter().any(|&f| f > 1) {
            return None;
        }
        let fresh = prior == 0;
        let triples = input[4 + n..].as_chunks::<3>().0;
        // A new value or selection can leave every directed endpoint in
        // place. Validate all slots before reusing even the first list.
        if !fresh
            && m == self.pairs.len()
            && triples
                .iter()
                .zip(&self.pairs)
                .all(|(row, &pair)| (row[0], row[1]) == pair && row[2] <= 1)
        {
            let dirty = triples
                .iter()
                .enumerate()
                .filter_map(|(i, row)| {
                    (row[2] | flags[row[0] as usize] | flags[row[1] as usize] != 0)
                        .then_some(i as u32)
                })
                .collect();
            self.epoch = epoch;
            return Some(self.snapshot(dirty, Vec::new(), 0));
        }
        let mut touched = vec![fresh; n];
        let mut old_to_new = vec![NONE; self.pairs.len()];
        let mut pairs = Vec::with_capacity(m);
        let mut lookup = HashMap::with_capacity(m);
        let mut dirty = Vec::new();
        let mut removed = Vec::new();
        let mut reordered = false;
        for (i, row) in triples.iter().enumerate() {
            let (a, b) = (row[0], row[1]);
            if a >= nodes || b >= nodes || row[2] > 1 || lookup.insert((a, b), i as u32).is_some() {
                return None;
            }
            pairs.push((a, b));
            let old = if fresh {
                None
            } else {
                self.lookup.get(&(a, b))
            };
            if let Some(&j) = old {
                old_to_new[j as usize] = i as u32;
                reordered |= j != i as u32;
            } else {
                touched[a as usize] = true;
                touched[b as usize] = true;
            }
            if old.is_none() || row[2] != 0 || flags[a as usize] != 0 || flags[b as usize] != 0 {
                dirty.push(i as u32);
            }
        }
        if !fresh {
            for (j, &new) in old_to_new.iter().enumerate() {
                if new == NONE {
                    let (a, b) = self.pairs[j];
                    touched[a as usize] = true;
                    touched[b as usize] = true;
                    removed.push(j as u32);
                }
            }
        }
        // Commit only after all invariants pass. Rebuild affected lists,
        // remap intact lists on permutation, retain the rest in place.
        if fresh {
            self.incident = vec![Vec::new(); n]
        }
        for (slot, list) in self.incident.iter_mut().enumerate() {
            if touched[slot] {
                list.clear();
            } else if reordered {
                for edge in list.iter_mut() {
                    *edge = old_to_new[*edge as usize]
                }
                list.sort_unstable();
            }
        }
        if touched.iter().any(|&v| v) {
            for (i, &(a, b)) in pairs.iter().enumerate() {
                if touched[a as usize] {
                    self.incident[a as usize].push(i as u32)
                }
                if a != b && touched[b as usize] {
                    self.incident[b as usize].push(i as u32)
                }
            }
            // A different slot can be the hub at every edit. Clearing a
            // former hub retains its peak capacity even when its degree
            // returns to one. Release only severe slack, after validation
            // and refill. Small lists and the stable-topology path are hot.
            if !fresh {
                for (slot, list) in self.incident.iter_mut().enumerate() {
                    if touched[slot] && list.capacity() > (list.len() * 4).max(32) {
                        list.shrink_to_fit();
                    }
                }
            }
        }
        self.epoch = epoch;
        self.pairs = pairs;
        self.lookup = lookup;
        Some(self.snapshot(
            dirty,
            removed,
            touched.iter().filter(|&&v| v).count() as u32,
        ))
    }

    fn snapshot(&self, dirty: Vec<u32>, removed: Vec<u32>, rebuilt: u32) -> Vec<u32> {
        let n = self.incident.len();
        // Output: max degree, dirty count, removed count, rebuilt slots,
        // n+1 offsets, flat incident edge ordinals, dirty then removed ordinals.
        let mut out = vec![0; 4 + n + 1];
        out[1] = dirty.len() as u32;
        out[2] = removed.len() as u32;
        out[3] = rebuilt;
        for (i, list) in self.incident.iter().enumerate() {
            out[0] = out[0].max(list.len() as u32);
            out[5 + i] = out[4 + i] + list.len() as u32;
            out.extend(list);
        }
        out.extend(dirty);
        out.extend(removed);
        out
    }
}

thread_local! {
    static STATE: RefCell<(Index,Vec<u32>)> = RefCell::default();
}

// The caller writes only the allocated range, then reads the result before
// the next allocation. Never retain a typed view across Wasm memory growth.
#[no_mangle]
pub extern "C" fn reserve(words: usize) -> *mut u32 {
    if words > 4 + 3 * LIMIT {
        return std::ptr::null_mut();
    }
    STATE.with_borrow_mut(|(_, buf)| {
        buf.resize(words, 0);
        buf.as_mut_ptr()
    })
}

#[no_mangle]
pub extern "C" fn update() -> *const u32 {
    STATE.with_borrow_mut(|(index, buf)| {
        let Some(next) = index.update(buf) else {
            return std::ptr::null();
        };
        *buf = next;
        buf.as_ptr()
    })
}

#[cfg(test)]
mod tests {
    use super::*;

    fn edit(index: &mut Index, epoch: u32, n: usize, pairs: &[Pair], changed: usize) -> Vec<u32> {
        let mut buf = vec![epoch - 1, epoch, n as u32, pairs.len() as u32];
        buf.extend((0..n).map(|i| u32::from(i == changed)));
        for &(a, b) in pairs {
            buf.extend([a, b, 0])
        }
        let out = index.update(&buf).unwrap();
        let mut max = 0;
        for slot in 0..n {
            let expected: Vec<_> = pairs
                .iter()
                .enumerate()
                .filter_map(|(i, &(a, b))| {
                    (a as usize == slot || b as usize == slot).then_some(i as u32)
                })
                .collect();
            let start = 5 + n + out[4 + slot] as usize;
            max = max.max(expected.len());
            assert_eq!(&out[start..start + expected.len()], expected);
            assert_eq!((out[5 + slot] - out[4 + slot]) as usize, expected.len());
        }
        assert_eq!(out[0] as usize, max);
        out
    }

    #[test]
    fn many_former_hubs_do_not_pin_each_historical_degree() {
        const N: usize = 257;
        let mut index = Index::default();
        for hub in 0..N {
            let links: Vec<Pair> = (0..N)
                .filter(|&i| i != hub)
                .map(|i| (hub as u32, i as u32))
                .collect();
            // Independently rescan the directed pairs for every slot.
            let out = edit(&mut index, hub as u32 + 1, N, &links, N);
            assert_eq!(out[0] as usize, N - 1);
            assert_eq!(out[1] as usize, N - 1);
            assert_eq!(out[2] as usize, if hub == 0 { 0 } else { N - 1 });
            let capacity: usize = index.incident.iter().map(Vec::capacity).sum();
            // Each slot gets a small-list allowance or four times its
            // current degree. Each edge has at most two incidences.
            assert!(
                capacity <= 32 * N + 8 * links.len(),
                "hub {hub}, retained {capacity}"
            );
        }
    }

    #[test]
    fn unchanged_and_reordered() {
        let mut index = Index::default();
        let mut pairs = vec![(1, 1), (1, 2), (2, 1), (2, 3)];
        edit(&mut index, 1, 5, &pairs, 5);
        let out = edit(&mut index, 2, 5, &pairs, 1);
        assert_eq!(out[3], 0);
        assert_eq!(&out[out.len() - 3..], &[0, 1, 2]);
        pairs.reverse();
        edit(&mut index, 3, 5, &pairs, 2);
        pairs.remove(1);
        pairs.push((0, 4));
        let out = edit(&mut index, 4, 5, &pairs, 5);
        assert_eq!(&out[out.len() - 2..], &[3, 1]);
        edit(&mut index, 5, 5, &[], 5);
    }

    #[test]
    fn malformed_or_stale_is_atomic() {
        let mut i = Index::default();
        edit(&mut i, 1, 2, &[(0, 1)], 2);
        for bad in [
            vec![],
            vec![1, 2, u32::MAX, 1],
            vec![1, 2, 1, u32::MAX],
            vec![2, 3, 2, 0, 0, 0],
            vec![1, 2, 2, 1, 0, 0, 1, 2, 1],
            vec![1, 2, 2, 2, 0, 0, 1, 0, 1, 1, 0, 0],
            vec![1, 1, 2, 0, 0, 0],
        ] {
            assert_eq!(i.update(&bad), None);
            assert_eq!(i.epoch, 1);
        }
        edit(&mut i, 2, 2, &[(0, 1)], 2);
    }

    #[test]
    fn compare_full_scan_over_mutations() {
        let mut i = Index::default();
        let mut pairs = vec![];
        for e in 1..=500 {
            let p = ((e * 19) % 47, (e * 13) % 43);
            if e % 5 == 0 {
                pairs.remove(0);
            } else {
                pairs.push(p);
            }
            if e % 7 == 0 {
                pairs.reverse();
            }
            edit(&mut i, e, 47, &pairs, (e % 47) as usize);
        }
    }
}

#[cfg(test)]
mod oracle;
