//! Collision reduction for *measured* label proposals in screen space.
//! Choice zero always means preserve the current anchor. A presentation-only
//! pass can decline to move any label, never decline to display one.
use super::STATE;
use std::collections::{HashMap, HashSet};

const MAX_CHOICES: usize = 64;
const PASSES: u32 = 2;

#[no_mangle]
pub extern "C" fn placement_passes() -> u32 {
    PASSES
}

#[no_mangle]
pub extern "C" fn placement_choices() -> u32 {
    MAX_CHOICES as u32
}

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

// A chord of an actual rendered route. Padding covers the stroke,
// quantization and the maximum deviation during curve subdivision.
#[derive(Clone, Copy)]
struct Stroke {
    owner: u32,
    a: (i32, i32),
    b: (i32, i32),
    pad: i32,
}

impl Stroke {
    fn read(words: &[u32; 6]) -> Option<Self> {
        let [owner, x, y, u, v, p] = *words;
        let [x, y, u, v] = [x, y, u, v].map(|z| z as i32);
        if !(1..=65536).contains(&p) || [x, y, u, v].iter().any(|c| c.unsigned_abs() > 16_777_216) {
            return None;
        }
        Some(Self {
            owner,
            a: (x, y),
            b: (u, v),
            pad: p as i32,
        })
    }
    fn bounds(self, clip: Rect) -> Option<Rect> {
        let ((x, y), (u, v), p) = (self.a, self.b, self.pad);
        let b = Rect(
            (x.min(u) - p).max(clip.0),
            (y.min(v) - p).max(clip.1),
            (x.max(u) + p).min(clip.2),
            (y.max(v) + p).min(clip.3),
        );
        // The separating-axis test treats tangency as a hit, even at the viewport boundary.
        (b.0 <= b.2 && b.1 <= b.3).then_some(b)
    }
    fn hits(self, label: Rect) -> bool {
        // Separating axes of a box and a line segment. The two box axes
        // reject disjoint bounds. Check the segment normal without division.
        let ((x, y), (u, v), p) = (self.a, self.b, self.pad);
        let (l, t, r, b) = (label.0 - p, label.1 - p, label.2 + p, label.3 + p);
        if x.max(u) < l || x.min(u) > r || y.max(v) < t || y.min(v) > b {
            return false;
        }
        let (dx, dy) = (i64::from(u - x), i64::from(v - y));
        let (cx, cy) = (i64::from(l + r - x - u), i64::from(t + b - y - v));
        (cx * dy - cy * dx).abs() <= i64::from(r - l) * dy.abs() + i64::from(b - t) * dx.abs()
    }
}

// viewport, number of fixed obstacles, number of movable labels, choices
// per label. Fixed rectangles and equally sized proposal groups follow,
// then optional (owner,x,y,u,v,padding) chords. Only the owner may sit on
// a stroke. An owner with its high bit set marks a route without a movable label.
fn plan(input: &[u32]) -> Option<Vec<u32>> {
    if input.len() < 7 {
        return None;
    }
    let viewport = Rect::read(input)?;
    let (fixed, n, k) = (input[4] as usize, input[5] as usize, input[6] as usize);
    if !(1..=MAX_CHOICES).contains(&k)
        || n > 16384
        || fixed > 65536
        || input.len() < 7 + (fixed + n * k) * 4
    {
        return None;
    }
    let end = 7 + (fixed + n * k) * 4;
    let (strokes, extra) = input[end..].as_chunks::<6>();
    if !extra.is_empty() || strokes.len() > 32768 {
        return None;
    }
    let rects = input[7..end]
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
    let mut routes = Vec::with_capacity(strokes.len());
    for words in strokes {
        let s = Stroke::read(words)?;
        if s.owner < 1 << 31 && s.owner as usize >= n {
            return None;
        }
        if let Some(bounds) = s.bounds(viewport) {
            insert(&mut grid, live.len() + routes.len(), bounds)?;
            routes.push(s);
        }
    }
    let mut out = vec![0; n];
    let mut budget = 4_000_000usize;
    // A later label can vacate the only usable place for an earlier one.
    // Revisit the live layout under the same budget. Every accepted move
    // either clears a rectangle or strictly reduces its own crossing set.
    for _ in 0..PASSES {
        let mut any = false;
        for (i, choice) in out.iter_mut().enumerate() {
            let prior = *choice;
            let slot = fixed + i;
            let mut blockers = |r: Rect| -> Option<(bool, HashSet<u32>)> {
                let mut boxed = false;
                let mut ink = HashSet::new();
                for cell in r.cells()? {
                    if let Some(group) = grid.get(&cell) {
                        for &other in group {
                            budget = budget.checked_sub(1)?;
                            if other >= live.len() {
                                let stroke = routes[other - live.len()];
                                if stroke.owner != i as u32 && stroke.hits(r) {
                                    ink.insert(stroke.owner);
                                }
                            } else if other != slot && r.overlaps(live[other]) {
                                boxed = true;
                            }
                        }
                    }
                }
                Some((boxed, ink))
            };
            let (boxed, ink) = blockers(live[slot])?;
            // Prefer a completely clear anchor. Where a route is unavoidable,
            // a move may resolve a box overlap while crossing a subset of the
            // same relationships, never introduce a different crossing.
            let mut best = ink.len() + usize::from(boxed);
            for j in 1..k {
                if best == 0 {
                    break;
                }
                let r = rects[fixed + i * k + j];
                if !r.inside(viewport) {
                    continue;
                }
                let (blocked, intersections) = blockers(r)?;
                if !blocked && intersections.len() < best && intersections.is_subset(&ink) {
                    *choice = j as u32;
                    best = intersections.len();
                }
            }
            if *choice != prior {
                any = true;
                // Old buckets remain conservative. Every hit checks the live box.
                live[slot] = rects[fixed + i * k + *choice as usize];
                insert(&mut grid, slot, live[slot])?;
            }
        }
        if !any {
            break;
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
    fn second_pass_uses_space_freed_by_a_later_move() {
        // Two blocked labels, A can only move into B's original area.
        let input = [
            0, 0, 200, 100, 2, 2, 2, 5, 5, 30, 30, 62, 5, 70, 30, 10, 10, 20, 20, 55, 10, 61, 20,
            50, 10, 65, 20, 90, 10, 105, 20,
        ];
        assert_eq!(plan(&input), Some(vec![1, 1]));
    }

    #[test]
    fn tangent_stroke_at_screen_edge_is_still_a_blocker() {
        let x = (-2i32) as u32;
        let input = [
            0,
            0,
            200,
            100,
            0,
            1,
            2,
            0,
            10,
            20,
            20,
            55,
            10,
            75,
            20,
            u32::MAX,
            x,
            0,
            x,
            60,
            2,
        ];
        assert_eq!(plan(&input), Some(vec![1]));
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

    #[test]
    fn diagonal_edge_clearance_and_ownership() {
        let rect = Rect(20, 20, 40, 40);
        let mut s = Stroke::read(&[0, 0, 0, 50, 50, 2]).unwrap();
        assert!(s.hits(rect));
        s.b = (50, 10);
        assert!(!s.hits(rect));
        s.a = (0, 38);
        s.b = (18, 38);
        assert!(s.hits(rect));
        s.a = (42, 42);
        s.b = s.a;
        assert!(s.hits(rect));
        let mut input = vec![
            0,
            0,
            500,
            500,
            0,
            1,
            2,
            20,
            20,
            40,
            40,
            90,
            20,
            110,
            40,
            u32::MAX,
            0,
            0,
            50,
            50,
            1,
        ];
        assert_eq!(plan(&input), Some(vec![1]));
        input[15] = 0;
        assert_eq!(plan(&input), Some(vec![0]));
        input[15] = 1;
        assert_eq!(plan(&input), None);
        assert_eq!(plan(&input[..19]), None);
    }
}
