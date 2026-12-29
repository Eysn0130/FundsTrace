//! Exact grouping of own-ledger movements for the identity comparison.
//! We only identify books worth comparing. The subsequent evidence,
//! overlap, owner and continuity proofs still decide every identity.
use crate::texts::Texts;
use pyo3::exceptions::{PyMemoryError, PyValueError};
use pyo3::prelude::*;
use std::collections::{HashMap, HashSet};

type Key = u32;
type Pair = (Key, Key);
type Input<'a> = (
    i64,
    Option<i64>,
    i64,
    Option<&'a str>,
    i8,
    Option<i64>,
    &'a str,
    &'a str,
    &'a str,
);
type Answer = (String, String, u64, bool, bool);
const NONE: i64 = i64::MIN;

fn invalid() -> PyErr {
    PyValueError::new_err("invalid ledger comparison")
}
fn full() -> PyErr {
    PyMemoryError::new_err("ledger comparison index")
}

#[derive(Copy, Clone, Eq, PartialEq, Ord, PartialOrd)]
struct Movement {
    wall: i64,
    utc: i64,
    cents: i64,
    currency: Key,
    direction: i8,
}

#[derive(Copy, Clone, Eq, PartialEq, Ord, PartialOrd)]
struct Line {
    movement: Movement,
    balance: i64,
    owner: Key,
    serial: Key,
    counter: Key,
}

#[derive(Default)]
struct Claims {
    facts: HashSet<Pair>,
    serials: HashSet<Key>,
    parties: HashSet<Key>,
}

impl Claims {
    fn record(&mut self, serial: Key, counter: Key) {
        self.facts.insert((serial, counter));
        self.serials.insert(serial);
        self.parties.insert(counter);
    }

    fn accepts(&self, serial: Key, counter: Key) -> bool {
        match (serial, counter) {
            (0, 0) => !self.facts.is_empty(),
            (0, _) => self.parties.contains(&0) || self.parties.contains(&counter),
            (_, 0) => self.serials.contains(&0) || self.serials.contains(&serial),
            _ => [(serial, counter), (serial, 0), (0, counter), (0, 0)]
                .iter()
                .any(|pair| self.facts.contains(pair)),
        }
    }

    fn compatible(&self, other: &Self, ignore_number: bool) -> bool {
        let (small, large) = if self.facts.len() <= other.facts.len() {
            (self, other)
        } else {
            (other, self)
        };
        small
            .facts
            .iter()
            .any(|&(s, c)| large.accepts(if ignore_number { 0 } else { s }, c))
    }
}

#[derive(Default)]
struct Observation {
    exact: u64,
    renumbered: u64,
    balances: Vec<i64>,
    amounts: Vec<i64>,
    missing: u64,
    without_balance: Vec<i64>,
    one_sided: bool,
}

fn witness(proof: &mut Vec<i64>, value: i64, required: usize) {
    if proof.len() < required && !proof.contains(&value) {
        proof.push(value);
    }
}

impl Observation {
    fn missing_balance(&mut self, amount: i64, one_sided: bool, required: usize) {
        self.missing += 1;
        self.one_sided |= one_sided;
        witness(&mut self.without_balance, amount, required);
    }

    fn different_serial(&mut self, amount: i64, balance: i64, required: usize) {
        self.renumbered += 1;
        witness(&mut self.balances, balance, required);
        witness(&mut self.amounts, amount, required);
    }
}

#[pyclass(module = "app._native")]
struct Coincidences {
    words: Texts,
    rows: Vec<Line>,
    disputed: Vec<Key>,
    fan: usize,
    required: usize,
    sealed: bool,
}

impl Coincidences {
    fn groups(
        &self,
        group: &[Line],
        bare: bool,
        unknown: &HashSet<Key>,
        result: &mut HashMap<Pair, Observation>,
    ) -> PyResult<()> {
        let amount = group[0].movement.cents;
        // Only an entire two-line group has one claim per owner. In
        // larger groups every original, including a missing field beside
        // several different stated values, participates in compatibility.
        if let [left, right] = group {
            let (a, b) = (left.owner, right.owner);
            if a == b || self.fan < 2 {
                return Ok(());
            }
            let agrees = |x: Key, y: Key| x == 0 || y == 0 || x == y;
            if !agrees(left.counter, right.counter)
                && !unknown.contains(&left.counter)
                && !unknown.contains(&right.counter)
            {
                return Ok(());
            }
            let serial = agrees(left.serial, right.serial);
            if bare && !serial {
                return Ok(());
            }
            result.try_reserve(1).map_err(|_| full())?;
            let r = result.entry((a.min(b), a.max(b))).or_default();
            if bare {
                // The movement starts at NONE. Either or both lack a
                // balance. A renumbered witness always needs a balance.
                r.missing_balance(amount, left.balance != right.balance, self.required);
            } else if serial {
                r.exact += 1;
            } else {
                r.different_serial(amount, left.balance, self.required);
            }
            return Ok(());
        }
        let mut readings: HashMap<Key, [Claims; 2]> = HashMap::new();
        for row in group {
            let counter = if unknown.contains(&row.counter) {
                0
            } else {
                row.counter
            };
            readings.entry(row.owner).or_default()[usize::from(row.balance == NONE)]
                .record(row.serial, counter);
            if readings.len() > self.fan {
                return Ok(());
            }
        }
        let mut keys: Vec<_> = readings.keys().copied().collect();
        keys.sort_unstable();
        for (i, &a) in keys.iter().enumerate() {
            let [left, blank] = &readings[&a];
            for &b in &keys[i + 1..] {
                let [right, empty] = &readings[&b];
                result.try_reserve(1).map_err(|_| full())?;
                if bare {
                    let one = left.compatible(empty, false) || blank.compatible(right, false);
                    if one || blank.compatible(empty, false) {
                        let r = result.entry((a, b)).or_default();
                        r.missing_balance(amount, one, self.required);
                    }
                } else if left.compatible(right, false) {
                    result.entry((a, b)).or_default().exact += 1;
                } else if left.compatible(right, true) {
                    let r = result.entry((a, b)).or_default();
                    r.different_serial(amount, group[0].balance, self.required);
                }
            }
        }
        Ok(())
    }
}

#[pymethods]
impl Coincidences {
    #[new]
    fn new(fan: usize, required: usize) -> PyResult<Self> {
        if fan == 0 || required == 0 {
            return Err(invalid());
        }
        let mut words = Texts::default();
        words.intern("")?;
        Ok(Self {
            words,
            rows: vec![],
            disputed: vec![],
            fan,
            required,
            sealed: false,
        })
    }

    fn extend(&mut self, py: Python<'_>, rows: &Bound<'_, PyAny>) -> PyResult<()> {
        // Validate the entire fetched page before interning anything. The
        // pinned tuples keep each borrowed string alive across detach.
        let page = crate::page::pin(rows)?;
        let rows = crate::page::read::<Input<'_>>(&page)?;
        if self.sealed {
            return Err(invalid());
        }
        py.detach(move || {
            for &(_, utc, cents, _, direction, balance, owner, _, _) in &rows {
                if !matches!(direction, -1 | 1)
                    || cents <= 0
                    || owner.is_empty()
                    || utc == Some(NONE)
                    || balance == Some(NONE)
                {
                    return Err(invalid());
                }
            }
            self.rows.try_reserve(rows.len()).map_err(|_| full())?;
            for (wall, utc, cents, unit, direction, balance, owner, serial, counter) in rows {
                let currency = unit
                    .map(|s| self.words.intern(s))
                    .transpose()?
                    .unwrap_or(Key::MAX);
                let movement = Movement {
                    wall,
                    utc: utc.unwrap_or(NONE),
                    cents,
                    currency,
                    direction,
                };
                self.rows.push(Line {
                    movement,
                    balance: balance.unwrap_or(NONE),
                    owner: self.words.intern(owner)?,
                    serial: self.words.intern(serial)?,
                    counter: self.words.intern(counter)?,
                });
            }
            Ok(())
        })
    }

    fn seal(&mut self, py: Python<'_>) -> PyResult<usize> {
        if self.sealed {
            return Err(invalid());
        }
        py.detach(|| {
            self.rows.sort_unstable();
            self.rows.dedup();
            for group in self.rows.chunk_by(|a, b| a.movement == b.movement) {
                if group.iter().any(|r| r.owner != group[0].owner) {
                    self.disputed.try_reserve(group.len()).map_err(|_| full())?;
                    self.disputed.extend(group.iter().map(|r| r.counter));
                }
            }
            self.disputed.sort_unstable();
            self.disputed.dedup();
            self.sealed = true;
            Ok(self.disputed.len())
        })
    }

    // Apply the product's Unicode placeholder contract once per distinct
    // number, only where two ledgers can actually coincide.
    fn counterparties(&self, start: usize, length: usize) -> Vec<(u32, String)> {
        self.disputed
            .iter()
            .skip(start)
            .take(length)
            .map(|&k| (k, self.words.get(k).to_owned()))
            .collect()
    }

    fn compare(&self, py: Python<'_>, unknown: Vec<u32>) -> PyResult<Vec<Answer>> {
        if !self.sealed {
            return Err(invalid());
        }
        py.detach(move || {
            let unknown = unknown.into_iter().collect();
            let mut counts: HashMap<Pair, Observation> = HashMap::new();
            for movement in self.rows.chunk_by(|a, b| a.movement == b.movement) {
                if movement.len() < 2 || movement.iter().all(|r| r.owner == movement[0].owner) {
                    continue;
                }
                for group in movement.chunk_by(|a, b| a.balance == b.balance) {
                    if group.len() > 1
                        && group[0].balance != NONE
                        && group[0].owner != group[group.len() - 1].owner
                    {
                        self.groups(group, false, &unknown, &mut counts)?;
                    }
                }
                if movement[0].balance == NONE {
                    self.groups(movement, true, &unknown, &mut counts)?;
                }
            }
            let mut findings = Vec::new();
            findings.try_reserve(counts.len()).map_err(|_| full())?;
            for ((a, b), r) in counts {
                let (n, faint, bare) = if r.exact > 0 {
                    (r.exact, false, false)
                } else if r.balances.len().min(r.amounts.len()) >= self.required {
                    (r.renumbered, true, false)
                } else if r.without_balance.len() >= self.required {
                    (r.missing, true, !r.one_sided)
                } else {
                    continue;
                };
                let (a, b) = (self.words.get(a), self.words.get(b));
                findings.push((a.min(b).to_owned(), a.max(b).to_owned(), n, faint, bare));
            }
            findings.sort_unstable();
            Ok(findings)
        })
    }
}

pub(super) fn register(m: &Bound<'_, PyModule>) -> PyResult<()> {
    m.add_class::<Coincidences>()
}
