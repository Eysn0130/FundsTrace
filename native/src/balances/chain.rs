//! Check the exact order constraint at every step. For a tied block, two
//! feasible orders of the same subset ending on the same posting have the
//! same balance. Keeping the earliest finishing instant loses no extension.
use super::*;

#[inline]
fn follows(before: i64, row: Line) -> bool {
    if before == ABSENT {
        return true;
    }
    if row.cents == ABSENT {
        return false;
    }
    let change = i128::from(row.balance) - i128::from(before);
    let amount = i128::from(row.cents);
    if row.unknown() {
        change == amount || change == -amount
    } else if row.paying() {
        change == -amount
    } else {
        change == amount
    }
}

fn block(lines: &[Line], positions: &[Pos], states: &[i64]) -> Vec<i64> {
    let n = positions.len();
    let all = (1usize << n) - 1;
    let mut earliest = vec![i64::MAX; (all + 1) * n];
    for (i, &p) in positions.iter().enumerate() {
        let e = lines[p as usize];
        if states.iter().any(|&v| follows(v, e)) {
            earliest[(1 << i) * n + i] = e.wall;
        }
    }
    for set in 1..all {
        for (i, &p) in positions.iter().enumerate() {
            let at = earliest[set * n + i];
            if at == i64::MAX {
                continue;
            }
            let before = lines[p as usize].balance;
            for (j, &q) in positions.iter().enumerate() {
                if set & (1 << j) != 0 {
                    continue;
                }
                let e = lines[q as usize];
                let next = at.max(e.wall);
                if next <= e.wall + e.width() && follows(before, e) {
                    let slot = (set | (1 << j)) * n + j;
                    earliest[slot] = earliest[slot].min(next);
                }
            }
        }
    }
    positions
        .iter()
        .enumerate()
        .filter_map(|(i, &p)| {
            (earliest[all * n + i] != i64::MAX).then_some(lines[p as usize].balance)
        })
        .collect()
}

pub(super) fn test(lines: &[Line], window: &[Pos], limit: usize) -> u8 {
    let mut seen = HashSet::new();
    let mut previous = ABSENT;
    let mut group = 0;
    let mut through = ABSENT;
    let mut needs_full = false;
    for &p in window {
        let e = lines[p as usize];
        if e.balance == ABSENT || e.flags & VETO != 0 {
            return 0;
        }
        if e.wall != previous {
            seen.clear();
            previous = e.wall;
        }
        if !seen.insert(e.mark()) {
            return 0;
        }
        if e.wall > through {
            group = 0;
        }
        through = through.max(e.wall + e.width());
        group += 1;
        needs_full |= group > limit;
    }
    if needs_full {
        return 2;
    }
    let mut states = vec![ABSENT];
    let mut i = 0;
    while i < window.len() {
        let first = lines[window[i] as usize];
        let mut last = first.wall + first.width();
        let mut next = i + 1;
        while next < window.len() {
            let row = lines[window[next] as usize];
            if row.wall > last {
                break;
            }
            last = last.max(row.wall + row.width());
            next += 1;
        }
        if next - i == 1 {
            if !states.iter().any(|&v| follows(v, first)) {
                return 0;
            }
            states.clear();
            states.push(first.balance);
        } else {
            states = block(lines, &window[i..next], &states);
            if states.is_empty() {
                return 0;
            }
        }
        i = next;
    }
    1
}
