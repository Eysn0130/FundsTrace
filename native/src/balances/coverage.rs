//! An opposite-ledger posting in the window needs a distinct booking
//! on this ledger. Identified rows are reserved on both sides. Include
//! the full uncertainty of unqualified clock readings and date-only cells.
use super::*;
use std::cmp::Reverse;

const EARLIEST: i64 = -62_135_596_800_000_000;
const LATEST: i64 = 253_402_300_799_999_999;
fn plus(at: i64, delta: i64) -> i64 {
    at.saturating_add(delta).clamp(EARLIEST, LATEST)
}

type Movement = (Key, Key, i64);
type Interval = (i64, i64, Movement);

impl Timeline {
    pub(super) fn window(&self, lines: &[Line], start: i64, end: i64) -> Option<&[Pos]> {
        if self.undated {
            return None;
        }
        let at = |p: &Pos| lines[*p as usize].wall;
        let lo = self.ordered.partition_point(|p| at(p) < start);
        let hi = self.ordered.partition_point(|p| at(p) <= end);
        if lo == 0 || hi >= self.ordered.len() {
            return None;
        }
        let before = at(&self.ordered[lo - 1]);
        let after = at(&self.ordered[hi]);
        let left = self.ordered[..lo].partition_point(|p| at(p) < before);
        let right = hi + self.ordered[hi..].partition_point(|p| at(p) == after);
        Some(&self.ordered[left..right])
    }

    fn overlap(
        &self,
        lines: &[Line],
        basis: u8,
        low: i64,
        high: i64,
        reserved: &[i64],
        mut visit: impl FnMut(Interval),
    ) {
        for (width, entries) in &self.buckets[basis as usize] {
            let begin = plus(low, -width);
            let first = entries.partition_point(|p| lines[*p as usize].clock(basis) < begin);
            let last = entries.partition_point(|p| lines[*p as usize].clock(basis) <= high);
            for &p in entries.get(first..last).unwrap_or_default() {
                let row = lines[p as usize];
                if reserved.contains(&row.id) {
                    continue;
                }
                let at = row.clock(basis);
                visit((at, plus(at, *width), (row.payer, row.payee, row.cents)));
            }
        }
    }

    pub(super) fn missing(
        &self,
        lines: &[Line],
        start: i64,
        end: i64,
        window: &[Pos],
        reserved: &[i64],
        (tolerance, behind, ahead): (i64, i64, i64),
    ) -> bool {
        let zone = |p: Pos| {
            let row = lines[p as usize];
            (row.utc != ABSENT).then(|| row.wall - row.utc)
        };
        let offset = zone(window[0]);
        if window.iter().any(|&p| zone(p) != offset) {
            return true;
        }
        let mut required = Vec::new();
        for basis in [UNSPECIFIED, UTC] {
            let (early, late) = match (basis, offset) {
                (UTC, None) => (-behind, ahead),
                (UTC, Some(s)) => (s, s),
                (_, Some(s)) => (s - ahead, s + behind),
                (_, None) => (0, 0),
            };
            self.overlap(
                lines,
                basis,
                plus(start, -late),
                plus(end, -early),
                reserved,
                |(low, high, movement)| {
                    required.push((
                        plus(low, early - tolerance),
                        plus(high, late + tolerance),
                        movement,
                    ));
                },
            );
        }
        if required.is_empty() {
            return false;
        }
        let low = required.iter().map(|v| v.0).min().unwrap();
        let high = required.iter().map(|v| v.1).max().unwrap();
        let mut own: HashMap<Movement, Vec<(i64, i64)>> = HashMap::new();
        self.overlap(lines, OWN, low, high, reserved, |(start, end, k)| {
            own.entry(k).or_default().push((start, end));
        });
        for bookings in own.values_mut() {
            bookings.sort_by_key(|v| Reverse(v.1));
        }
        required.sort_by_key(|v| v.1);
        for (a, b, k) in required {
            let Some(slots) = own.get_mut(&k) else {
                return true;
            };
            let Some(i) = slots.iter().rposition(|&(x, y)| x <= b && a <= y) else {
                return true;
            };
            slots.remove(i);
        }
        false
    }
}
