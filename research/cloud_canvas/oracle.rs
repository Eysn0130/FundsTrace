//! Independent small-graph comparisons for the slot ABI. No G6 or fixture
//! helper is involved. Each of the 512 directed graphs includes optional
//! self edges. Exercise every possible set of changed endpoints.
use super::{Index, Pair};

fn expected(
    old: &[Pair],
    current: &[Pair],
    changed: &[bool],
    updated: &[bool],
    fresh: bool,
) -> Vec<u32> {
    let mut offsets = vec![0_u32];
    let mut links = Vec::new();
    let mut max_degree = 0;
    let mut rebuilt = 0;
    for slot in 0..changed.len() as u32 {
        let adjacent = |&&(a, b): &&Pair| a == slot || b == slot;
        if fresh
            || current.iter().filter(adjacent).any(|p| !old.contains(p))
            || old.iter().filter(adjacent).any(|p| !current.contains(p))
        {
            rebuilt += 1;
        }
        let start = links.len();
        for (i, &(a, b)) in current.iter().enumerate() {
            if a == slot || b == slot {
                links.push(i as u32);
            }
        }
        max_degree = max_degree.max((links.len() - start) as u32);
        offsets.push(links.len() as u32);
    }
    let mut dirty = Vec::new();
    let mut removed = Vec::new();
    for (i, &(a, b)) in current.iter().enumerate() {
        if fresh
            || changed[a as usize]
            || changed[b as usize]
            || updated[i]
            || !old.contains(&(a, b))
        {
            dirty.push(i as u32);
        }
    }
    if !fresh {
        for (i, pair) in old.iter().enumerate() {
            if !current.contains(pair) {
                removed.push(i as u32);
            }
        }
    }
    let mut out = vec![
        max_degree,
        dirty.len() as u32,
        removed.len() as u32,
        rebuilt,
    ];
    out.extend(offsets);
    out.extend(links);
    out.extend(dirty);
    out.extend(removed);
    out
}

#[test]
fn every_three_slot_graph_and_dirty_mask() {
    let mut index = Index::default();
    let mut prior = Vec::new();
    for step in 1_u32..=4096 {
        let mask = (step - 1) / 8;
        let f = (step - 1) % 8;
        let mut pairs: Vec<_> = (0..9)
            .filter(|bit| mask & (1 << bit) != 0)
            .map(|bit| (bit / 3, bit % 3))
            .collect();
        if !pairs.is_empty() {
            let start = (step as usize / 2) % pairs.len();
            pairs.rotate_left(start);
        }
        if step % 4 == 1 {
            pairs.reverse();
        }
        let changed = [f & 1 != 0, f & 2 != 0, f & 4 != 0];
        let updated: Vec<_> = (0..pairs.len())
            .map(|i| (step as usize + i) % 5 == 0)
            .collect();
        let fresh = step == 1 || step % 101 == 0;
        let mut request = vec![
            if fresh { 0 } else { step - 1 },
            step,
            3,
            pairs.len() as u32,
        ];
        request.extend(changed.map(u32::from));
        for (&(a, b), &flag) in pairs.iter().zip(&updated) {
            request.extend([a, b, u32::from(flag)]);
        }
        let result = expected(&prior, &pairs, &changed, &updated, fresh);
        assert_eq!(index.update(&request), Some(result), "step {step}");
        if !pairs.is_empty() {
            let mut invalid = request.clone();
            invalid[0] = step;
            invalid[1] = step + 1;
            *invalid.last_mut().unwrap() = 2;
            assert_eq!(index.update(&invalid), None);
            assert_eq!(index.epoch, step);
            assert_eq!(index.pairs, pairs);
        }
        prior = pairs;
    }
}

#[test]
fn large_fan_in_and_out_then_prune_and_reorder() {
    let n = 8001_u32;
    let mut index = Index::default();
    let mut pairs: Vec<_> = (1..n).flat_map(|id| [(0, id), (id, 0)]).collect();
    let mut request = vec![0, 1, n, pairs.len() as u32];
    request.resize(4 + n as usize, 0);
    for &(a, b) in &pairs {
        request.extend([a, b, 0]);
    }
    let first = index.update(&request).unwrap();
    assert_eq!(first[0], 2 * (n - 1));
    assert_eq!(first[1], 2 * (n - 1));
    assert_eq!(first[3], n);
    pairs.remove(1);
    pairs.reverse();
    request.truncate(4 + n as usize);
    request[0] = 1;
    request[1] = 2;
    request[3] -= 1;
    request[4 + 2] = 1;
    for &(a, b) in &pairs {
        request.extend([a, b, 0]);
    }
    let out = index.update(&request).unwrap();
    assert_eq!(&out[..4], &[2 * (n - 1) - 1, 2, 1, 2]);
    let links = 5 + n as usize;
    assert_eq!(
        &out[links..links + pairs.len()],
        (0..pairs.len() as u32).collect::<Vec<_>>()
    );
    for id in 1..n {
        let j = id as usize;
        let incident = &out[links + out[4 + j] as usize..links + out[5 + j] as usize];
        assert_eq!(incident.len(), if id == 1 { 1 } else { 2 });
        assert!(incident
            .iter()
            .all(|&k| matches!(pairs[k as usize],(0,x)|(x,0) if x==id)));
    }
    assert_eq!(&out[out.len() - 3..], &[2 * n - 6, 2 * n - 5, 1]);
}
