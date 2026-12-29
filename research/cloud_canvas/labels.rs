//! Collision reduction for *measured* label proposals in screen space.
//! Choice zero always means preserve the current anchor. A presentation-only
//! pass can decline to move any label, never decline to display one.
use super::STATE;
use std::collections::HashMap;

#[derive(Clone, Copy, Debug)]
struct Rect(i32, i32, i32, i32);

impl Rect {
    fn read(row: &[u32]) -> Option<Self> {
        let r = Self(row[0] as i32, row[1] as i32, row[2] as i32, row[3] as i32);
        (r.0 < r.2
            && r.1 < r.3
            && r.0 >= -16_777_216
            && r.1 >= -16_777_216
            && r.2 <= 16_777_216
            && r.3 <= 16_777_216)
            .then_some(r)
    }
    fn overlaps(self, b: Self) -> bool {
        self.0 < b.2 && self.2 > b.0 && self.1 < b.3 && self.3 > b.1
    }
    fn inside(self, b: Self) -> bool {
        self.0 >= b.0 && self.1 >= b.1 && self.2 <= b.2 && self.3 <= b.3
    }
    fn cells(self) -> Option<impl Iterator<Item = (i32, i32)>> {
        // Positions are in sixteenths of a CSS pixel. Bound the number of
        // buckets touched by any one proposal, including outlier geometry.
        let (l, t, r, b) = (self.0 >> 11, self.1 >> 11, self.2 >> 11, self.3 >> 11);
        ((r - l + 1) * (b - t + 1) <= 128)
            .then(|| (l..=r).flat_map(move |x| (t..=b).map(move |y| (x, y))))
    }
}

// viewport, number of fixed obstacles, number of movable labels, choices
// per label. Followed by fixed rectangles and equally sized proposal groups.
fn plan(input: &[u32]) -> Option<Vec<u32>> {
    if input.len() < 7 {
        return None;
    }
    let viewport = Rect::read(input)?;
    let (fixed, n, k) = (input[4] as usize, input[5] as usize, input[6] as usize);
    if !(1..=16).contains(&k)
        || n > 16384
        || fixed > 65536
        || input.len() != 7 + (fixed + n * k) * 4
    {
        return None;
    }
    let rects = input[7..]
        .as_chunks::<4>()
        .0
        .iter()
        .map(|r| Rect::read(r))
        .collect::<Option<Vec<_>>>()?;
    let mut live = Vec::with_capacity(fixed + n);
    let mut grid = HashMap::<_, Vec<usize>>::new();
    let insert = |grid: &mut HashMap<_, Vec<usize>>, slot, rect: Rect| -> Option<()> {
        for key in rect.cells()? {
            grid.entry(key).or_default().push(slot)
        }
        Some(())
    };
    for (i, &r) in rects
        .iter()
        .take(fixed)
        .chain(rects[fixed..].iter().step_by(k))
        .enumerate()
    {
        insert(&mut grid, i, r)?;
        live.push(r);
    }
    let mut out = vec![0; n];
    let mut budget = 4_000_000usize;
    for (i, choice) in out.iter_mut().enumerate() {
        let slot = fixed + i;
        let mut collides = |r: Rect| -> Option<bool> {
            for cell in r.cells()? {
                if let Some(group) = grid.get(&cell) {
                    for &other in group {
                        budget = budget.checked_sub(1)?;
                        if other != slot && r.overlaps(live[other]) {
                            return Some(true);
                        }
                    }
                }
            }
            Some(false)
        };
        if !collides(live[slot])? {
            continue;
        }
        for j in 1..k {
            let r = rects[fixed + i * k + j];
            if r.inside(viewport) && !collides(r)? {
                // Old buckets remain conservative. Every hit checks the live box.
                live[slot] = r;
                insert(&mut grid, slot, r)?;
                *choice = j as u32;
                break;
            }
        }
    }
    Some(out)
}

#[no_mangle]
pub extern "C" fn place() -> *const u32 {
    STATE.with_borrow_mut(|(_, buf)| {
        let Some(choices) = plan(buf) else {
            return std::ptr::null();
        };
        *buf = choices;
        buf.as_ptr()
    })
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn frozen_bodies_and_labels_keep_priority() {
        let input = [
            0, 0, 200, 200, 1, 2, 3, 0, 0, 50, 50, 20, 20, 40, 40, 60, 60, 80, 80, 110, 110, 130,
            130, 60, 60, 80, 80, 110, 110, 130, 130, 150, 150, 170, 170,
        ];
        assert_eq!(plan(&input), Some(vec![2, 0]));
        assert_eq!(plan(&input[..20]), None);
    }
    #[test]
    fn impossible_does_not_hide_or_push_offscreen() {
        assert_eq!(
            plan(&[0, 0, 100, 100, 1, 1, 2, 0, 0, 100, 100, 20, 20, 40, 40, 101, 20, 121, 40]),
            Some(vec![0])
        );
    }
    #[test]
    fn negative_coordinates_and_crossing_cells() {
        let neg = (-1300i32) as u32;
        assert_eq!(
            plan(&[
                neg, 0, 10000, 200, 1, 1, 2, 0, 0, 4100, 100, neg, 10, 20, 80, 5000, 10, 6320, 80
            ]),
            Some(vec![1])
        );
    }
}
