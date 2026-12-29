//! Balance evidence in *physical* statement order. This is distinct
//! from checking a time interval across several overlapping exports.
//! Null group numbers insert a barrier in every stream; a cancellation
//! inserts one in its own account/currency only.
use pyo3::exceptions::{PyMemoryError, PyValueError};
use pyo3::prelude::*;
use std::collections::HashMap;

const DAY: i64 = 86_400_000_000;
const NONE: i64 = i64::MIN;
const FORWARD: u8 = 1;
const REVERSE: u8 = 2;
type Input = (
    Option<u32>,
    Option<i64>,
    Option<i64>,
    Option<i64>,
    bool,
    Option<i64>,
    Option<i64>,
);
type Place = (u32, bool, u32, u32, Option<u32>);
type Output = (i64, bool, Option<Place>);
type Points = Vec<(i64, i64, i64)>;
fn full() -> PyErr {
    PyMemoryError::new_err("source chain index")
}
fn invalid() -> PyErr {
    PyValueError::new_err("invalid physical ledger row")
}
fn ordinal(n: usize) -> PyResult<u32> {
    u32::try_from(n).map_err(|_| full())
}

#[derive(Clone, Copy)]
struct Entry {
    flow: Option<i64>,
    balance: i64,
    movement: i64,
    either: bool,
    wall: i64,
    clock: i64,
    utc: bool,
}

const BREAK: Entry = Entry {
    flow: None,
    balance: NONE,
    movement: NONE,
    either: false,
    wall: NONE,
    clock: NONE,
    utc: false,
};

impl Entry {
    fn date(self) -> i64 {
        self.clock.div_euclid(DAY)
    }
    fn day(self) -> bool {
        !self.utc && self.clock.rem_euclid(DAY) == 0
    }
    fn precedes(self, next: Self) -> bool {
        if self.clock == NONE || next.clock == NONE {
            return true;
        }
        self.utc == next.utc
            && if self.day() || next.day() {
                self.date() <= next.date()
            } else {
                self.clock <= next.clock
            }
    }
    fn closes(self, next: Self) -> bool {
        if [self.balance, self.movement, next.balance, next.movement].contains(&NONE)
            || !self.precedes(next)
        {
            return false;
        }
        let change = i128::from(next.balance) - i128::from(self.balance);
        change == i128::from(next.movement) || (next.either && change == -i128::from(next.movement))
    }
}

#[derive(Default)]
struct Stream {
    barrier: u64,
    entries: Vec<Entry>,
}

#[derive(Default)]
struct Evidence {
    rows: Vec<Output>,
    timelines: Vec<Points>,
}

#[pyclass(module = "app._native")]
#[derive(Default)]
struct PhysicalBook {
    barrier: u64,
    streams: HashMap<u32, Stream>,
    result: Option<Evidence>,
}

// A missing clock cannot make the preceding one disappear. In a run
// spanning day-only rows compare the last exact instant as well.
fn cuts(rows: &[Entry], first: usize, end: usize, forward: bool, flags: &mut [u8]) {
    let mut domain = None;
    let mut latest_day = NONE;
    let mut latest_time = NONE;
    for order in first..end {
        let i = if forward {
            order
        } else {
            end - 1 - (order - first)
        };
        let e = rows[i];
        if e.clock == NONE {
            continue;
        }
        if domain.is_some_and(|known| known != e.utc)
            || e.date() < latest_day
            || (!e.day() && e.clock < latest_time)
        {
            flags[if forward { i } else { i + 1 }] |= if forward { FORWARD } else { REVERSE };
            latest_time = NONE;
        }
        latest_day = e.date();
        if !e.day() {
            latest_time = e.clock;
        }
        domain = Some(e.utc);
    }
}

impl Evidence {
    fn read(&mut self, account: u32, rows: Vec<Entry>) -> PyResult<()> {
        let count = rows.len();
        ordinal(count)?;
        self.rows.try_reserve(count).map_err(|_| full())?;
        let mut links = vec![0; count];
        let mut splits = vec![0; count];
        let mut places = vec![None; count];
        let mut broken = vec![false; count];
        for i in 1..count {
            links[i] = u8::from(rows[i - 1].closes(rows[i]))
                | (u8::from(rows[i].closes(rows[i - 1])) << 1);
            broken[i] = links[i] == 0;
        }
        let mut segment: u32 = 0;
        let mut start = 0;
        while start < count {
            let mut end = start + 1;
            let mut ways = 0;
            while end < count && links[end] != 0 {
                if links[end] != 3 {
                    ways |= links[end];
                }
                end += 1;
            }
            if end - start > 1 {
                cuts(&rows, start, end, true, &mut splits);
                cuts(&rows, start, end, false, &mut splits);
                if ways != FORWARD && ways != REVERSE {
                    for i in start + 1..end {
                        broken[i] |= splits[i] == 3;
                    }
                } else {
                    let forward = ways == FORWARD;
                    let mut a = start;
                    while a < end {
                        // Piece numbers follow posting order (right to
                        // left for a reverse reading), not array order.
                        let mut b = a + 1;
                        let mut certain = false;
                        while b < end {
                            let link = if forward { b } else { end - (b - start) };
                            if splits[link] & ways != 0 {
                                broken[link] = true;
                                break;
                            }
                            certain |= links[link] == ways;
                            b += 1;
                        }
                        if certain {
                            let (low, high) = if forward {
                                (a, b)
                            } else {
                                (end - (b - start), end - (a - start))
                            };
                            let mut points = Vec::new();
                            for e in &rows[low..high] {
                                if let Some(id) = e.flow.filter(|_| e.wall != NONE) {
                                    let last = if !e.utc && e.wall.rem_euclid(DAY) == 0 {
                                        e.wall.saturating_add(DAY - 1)
                                    } else {
                                        e.wall
                                    };
                                    points.try_reserve(1).map_err(|_| full())?;
                                    points.push((e.wall, last, id));
                                }
                            }
                            let timeline = if points.is_empty() {
                                None
                            } else {
                                points.sort_unstable();
                                let index = ordinal(self.timelines.len())?;
                                self.timelines.try_reserve(1).map_err(|_| full())?;
                                self.timelines.push(points);
                                Some(index)
                            };
                            for (index, place) in places[low..high].iter_mut().enumerate() {
                                let rank = if forward {
                                    index + 1
                                } else {
                                    high - low - index
                                };
                                *place =
                                    Some((account, forward, segment, ordinal(rank)?, timeline));
                            }
                            segment += 1;
                        }
                        a = b;
                    }
                }
            }
            start = end;
        }
        for (i, row) in rows.iter().enumerate() {
            if let Some(id) = row.flow {
                self.rows.push((id, broken[i], places[i]));
            }
        }
        Ok(())
    }
}

#[pymethods]
impl PhysicalBook {
    #[new]
    fn new() -> Self {
        Self::default()
    }

    /// Fast path for one member's ordinary, linked rows from _member_rows.
    /// Anything else needs the full source interpretation, including breaks
    /// from unlinked, pending, reversed and cancelled records. Validate the
    /// *entire* page before assigning a stream or appending the first entry.
    fn postings(
        &mut self,
        py: Python<'_>,
        batch: &Bound<'_, PyAny>,
        path: &str,
        group: &Bound<'_, PyAny>,
    ) -> PyResult<bool> {
        use pyo3::types::PyTuple;
        if self.result.is_some() {
            return Err(invalid());
        }
        let page = crate::page::pin(batch)?;
        let rows = crate::page::read::<Bound<'_, PyTuple>>(&page)?;
        let mut entries = Vec::new();
        entries.try_reserve_exact(rows.len()).map_err(|_| full())?;
        for row in &rows {
            if row.len() != 16
                || row.get_borrowed_item(0)?.extract::<&str>()? != path
                || !matches!(
                    row.get_borrowed_item(1)?.extract::<&str>()?,
                    "imported" | "duplicate"
                )
            {
                return Ok(false);
            }
            // The pending facts, book kind and every reversal field.
            for column in 10..16 {
                if !row.get_borrowed_item(column)?.is_none() {
                    return Ok(false);
                }
            }
            let number = |i| row.get_borrowed_item(i)?.extract::<Option<i64>>();
            let Some(id) = number(2)? else {
                return Ok(false);
            };
            let own = row.get_borrowed_item(3)?.extract::<Option<&str>>()?;
            let currency = row.get_borrowed_item(4)?.extract::<Option<&str>>()?;
            let key = own
                .zip(currency)
                .filter(|(a, b)| !a.is_empty() && !b.is_empty());
            let movement = match (number(5)?, number(6)?) {
                (Some(1), cents) => cents,
                (Some(-1), Some(cents)) => Some(cents.checked_neg().ok_or_else(invalid)?),
                (None, _) | (Some(-1), None) => None,
                _ => return Ok(false),
            };
            entries.push((key, id, number(7)?, movement, number(8)?, number(9)?));
        }
        // The document's normal account-key function remains the only
        // authority on grouping. Never retain raw spellings beyond this page.
        let mut groups = HashMap::new();
        let mut ready = Vec::new();
        groups.try_reserve(entries.len()).map_err(|_| full())?;
        ready.try_reserve_exact(entries.len()).map_err(|_| full())?;
        for (key, id, balance, movement, wall, utc) in entries {
            let stream = if let Some(pair) = key {
                Some(match groups.entry(pair) {
                    std::collections::hash_map::Entry::Occupied(slot) => *slot.get(),
                    std::collections::hash_map::Entry::Vacant(slot) => {
                        *slot.insert(group.call1(pair)?.extract::<u32>()?)
                    }
                })
            } else {
                None
            };
            ready.push((stream, Some(id), balance, movement, false, wall, utc));
        }
        self.extend(py, ready)?;
        Ok(true)
    }

    fn extend(&mut self, py: Python<'_>, rows: Vec<Input>) -> PyResult<()> {
        if self.result.is_some() {
            return Err(invalid());
        }
        py.detach(move || {
            for (group, flow, balance, movement, either, wall, utc) in rows {
                let Some(k) = group else {
                    self.barrier = self.barrier.checked_add(1).ok_or_else(full)?;
                    continue;
                };
                if [balance, movement, wall, utc].contains(&Some(NONE)) {
                    return Err(invalid());
                }
                let stream = self.streams.entry(k).or_default();
                stream.entries.try_reserve(2).map_err(|_| full())?;
                if !stream.entries.is_empty() && stream.barrier != self.barrier {
                    stream.entries.push(BREAK);
                }
                stream.barrier = self.barrier;
                stream.entries.push(Entry {
                    flow,
                    balance: balance.unwrap_or(NONE),
                    movement: movement.unwrap_or(NONE),
                    either,
                    wall: wall.unwrap_or(NONE),
                    clock: utc.or(wall).unwrap_or(NONE),
                    utc: utc.is_some(),
                });
            }
            Ok(())
        })
    }

    fn seal(&mut self, py: Python<'_>) -> PyResult<()> {
        if self.result.is_some() {
            return Err(invalid());
        }
        py.detach(|| {
            let mut proof = Evidence::default();
            for (account, stream) in std::mem::take(&mut self.streams) {
                proof.read(account, stream.entries)?;
            }
            proof.rows.sort_unstable();
            self.result = Some(proof);
            Ok(())
        })
    }

    /// Capacity of all owned buffers after sealing. The analysis caller
    /// limits its local reuse across pages by bytes, not row or sheet count.
    fn reserved_bytes(&self) -> PyResult<usize> {
        let result = self.result.as_ref().ok_or_else(invalid)?;
        let mut bytes = size_of::<Self>()
            + result.rows.capacity() * size_of::<Output>()
            + result.timelines.capacity() * size_of::<Points>();
        for points in &result.timelines {
            bytes = bytes.saturating_add(points.capacity() * size_of::<(i64, i64, i64)>());
        }
        Ok(bytes)
    }

    fn select(&self, py: Python<'_>, ids: Vec<i64>) -> PyResult<Vec<Output>> {
        let rows = &self.result.as_ref().ok_or_else(invalid)?.rows;
        py.detach(move || {
            let mut selected = Vec::new();
            for id in ids {
                let first = rows.partition_point(|row| row.0 < id);
                for &value in rows[first..].iter().take_while(|row| row.0 == id) {
                    selected.try_reserve(1).map_err(|_| full())?;
                    selected.push(value);
                }
            }
            Ok(selected)
        })
    }

    fn timeline(&self, index: u32) -> PyResult<Points> {
        self.result
            .as_ref()
            .and_then(|value| value.timelines.get(index as usize))
            .cloned()
            .ok_or_else(invalid)
    }
}

/// A single analysis page that needs order, but no balance descriptions,
/// timespans or declared sequences. A member may support a record more than
/// once. An order exists only when *all* placed occurrences have one rank.
#[pyclass(module = "app._native")]
#[derive(Default)]
pub(super) struct PhysicalOrders {
    names: Vec<String>,
    // None means disagreeing ranks, even if a subsequent member agrees
    // with the first one. Unplaced records do not supply a rank.
    placed: HashMap<i64, Option<(u32, Vec<u32>)>>,
}

impl PhysicalOrders {
    pub(super) fn order(&self, id: i64) -> Option<(String, Vec<String>)> {
        let (rank, keys) = self.placed.get(&id)?.as_ref()?;
        let mut names = keys
            .iter()
            .map(|&key| self.names[key as usize].clone())
            .collect::<Vec<_>>();
        names.sort_unstable();
        names.dedup();
        Some((rank.to_string(), names))
    }

    fn record(&mut self, id: i64, rank: u32, key: u32) -> PyResult<()> {
        self.placed.try_reserve(1).map_err(|_| full())?;
        let slot = self
            .placed
            .entry(id)
            .or_insert_with(|| Some((rank, Vec::new())));
        if let Some((first, scopes)) = slot {
            if *first != rank {
                *slot = None;
            } else {
                scopes.try_reserve(1).map_err(|_| full())?;
                scopes.push(key);
            }
        }
        Ok(())
    }
}

#[pymethods]
impl PhysicalOrders {
    #[new]
    fn new() -> Self {
        Self::default()
    }

    fn include(
        &mut self,
        member: &PhysicalBook,
        ids: Vec<i64>,
        scope: &Bound<'_, PyAny>,
    ) -> PyResult<()> {
        let rows = &member.result.as_ref().ok_or_else(invalid)?.rows;
        // Member-local stream numbers must never be compared across
        // sources. The canonical scope includes the source and path.
        let mut keys = HashMap::new();
        for id in ids {
            let first = rows.partition_point(|row| row.0 < id);
            for &(_, _, place) in rows[first..].iter().take_while(|row| row.0 == id) {
                let Some((stream, forward, number, rank, _)) = place else {
                    continue;
                };
                let identity = (stream, number);
                let key = if let Some(&key) = keys.get(&identity) {
                    key
                } else {
                    let key = ordinal(self.names.len())?;
                    let name: String = scope.call1((stream, forward, number))?.extract()?;
                    if name.is_empty() {
                        return Err(invalid());
                    }
                    self.names.try_reserve(1).map_err(|_| full())?;
                    self.names.push(name);
                    keys.try_reserve(1).map_err(|_| full())?;
                    keys.insert(identity, key);
                    key
                };
                self.record(id, rank, key)?;
            }
        }
        Ok(())
    }
}

pub(super) fn register(m: &Bound<'_, PyModule>) -> PyResult<()> {
    m.add_class::<PhysicalOrders>()?;
    m.add_class::<PhysicalBook>()
}
