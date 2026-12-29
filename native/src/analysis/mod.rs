//! Compact, immutable after sealing, local to one analysis of one case.
//!
//! Rows arrive in bounded vectors from the caller's existing DuckDB snapshot.
//! Positions are local to this book. The only identifiers crossing back to the
//! database are the original signed 64-bit IDs. No raw evidence goes to disk.
use crate::texts::Texts;
use std::cmp::Ordering;
use std::collections::{HashMap, HashSet};

use pyo3::exceptions::{PyIndexError, PyMemoryError, PyValueError};
use pyo3::prelude::*;

mod cycles;
mod fast;
mod features;
mod members;
mod paths;

type Key = u32;
type Pos = u32;
const DAY: i64 = 86_400_000_000;
const NONE: i64 = i64::MIN;
const UTC: u8 = 1;
const DATE: u8 = 2;
const PENDING: u8 = 4;
const CONFIRMED: u8 = 8;
const OVERRIDE: u8 = 16;

fn overflow() -> PyErr {
    PyMemoryError::new_err("analysis exceeds addressable storage")
}
fn invalid() -> PyErr {
    PyValueError::new_err("invalid analysis input or phase")
}
fn offset(n: usize) -> PyResult<u32> {
    u32::try_from(n).map_err(|_| overflow())
}

#[derive(Clone, Copy)]
struct Flow {
    id: i64,
    cents: i64,
    wall: i64,
    clock: i64,
    payer: Key,
    payee: Key,
    payer_name: Key,
    payee_name: Key,
    own: Key,
    unit: Key,
    count: u32,
    flags: u8,
}

impl Flow {
    fn dated(self) -> bool {
        self.flags & DATE != 0
    }
    fn zoned(self) -> bool {
        self.flags & UTC != 0
    }
    fn timed(self) -> bool {
        self.clock != NONE
    }
    fn eligible(self) -> bool {
        self.payer != 0 && self.payee != 0 && self.cents >= 0 && self.timed()
    }
    fn other(self, account: Key) -> Key {
        if account == self.payer {
            self.payee
        } else {
            self.payer
        }
    }
}

#[derive(Clone, Copy, PartialEq, Eq)]
struct Stamp {
    time: i64,
    utc: bool,
    day: bool,
}

struct Order {
    entry: i64,
    sequence: String,
    scopes: Vec<Key>,
}

impl Order {
    fn compare(&self, other: &Self) -> Ordering {
        let a = self.sequence.trim_start_matches('0');
        let b = other.sequence.trim_start_matches('0');
        a.len().cmp(&b.len()).then_with(|| a.cmp(b))
    }
}

type Input<'a> = (
    i64,
    Option<&'a str>,
    Option<&'a str>,
    Option<&'a str>,
    Option<&'a str>,
    Option<&'a str>,
    Option<i64>,
    Option<&'a str>,
    Option<i64>,
    Option<i64>,
);
type Exception = (i64, Option<i64>, Option<String>, u32, bool, bool);
type OrderRow = (u32, String, i64, String, Vec<String>);
type Detail = (
    i64,
    String,
    String,
    String,
    String,
    String,
    Option<i64>,
    String,
    Option<i64>,
    Option<i64>,
    bool,
);
type Counts = (
    u64,
    i128,
    u64,
    u64,
    u64,
    u64,
    u64,
    u64,
    i128,
    i128,
    u64,
    u64,
);

#[derive(Default, Copy, Clone)]
struct Totals {
    count: u64,
    amount: i128,
    unknown: u64,
    pending: u64,
    observations: u64,
    confirmed: u64,
    folded: u64,
    invalid: u64,
    lower: i128,
    unresolved: i128,
    not_candidate: u64,
    not_timed: u64,
}

impl Totals {
    fn add(&mut self, f: Flow) {
        self.count += 1;
        self.observations += u64::from(f.count);
        self.pending += u64::from(f.flags & PENDING != 0);
        self.unknown += u64::from(f.cents == NONE);
        if f.cents != NONE {
            self.amount += i128::from(f.cents);
        }
        if f.flags & CONFIRMED != 0 {
            self.confirmed += 1;
            self.lower += i128::from(f.cents);
        } else {
            self.folded += u64::from(f.count - 1);
            if f.cents >= 0 {
                self.unresolved += i128::from(f.cents);
            }
        }
        if f.cents < 0 {
            self.invalid += 1;
            self.not_candidate += u64::from(f.count);
        }
        if !f.timed() || f.cents < 0 {
            self.not_timed += u64::from(f.count);
        }
    }
    fn values(self) -> Counts {
        (
            self.count,
            self.amount,
            self.unknown,
            self.pending,
            self.observations,
            self.confirmed,
            self.folded,
            self.invalid,
            self.lower,
            self.unresolved,
            self.not_candidate,
            self.not_timed,
        )
    }
}

#[pyclass(module = "app._native")]
pub(super) struct AnalysisBook {
    words: Texts,
    rows: Vec<Flow>,
    skip: HashSet<i64>,
    facts: HashMap<i64, (i64, Key, u32, u8)>,
    members: members::Members,
    overrides: HashMap<i64, (Option<Stamp>, Option<Stamp>)>,
    orders: HashMap<(Pos, Key), Order>,
    leaves: HashMap<i64, (Key, Key)>,
    also: HashMap<i64, Vec<(Key, Key)>>,
    other_clocks: HashMap<(i64, Key), Option<Stamp>>,
    orders_pool: Texts,
    sealed: bool,
    accounts: HashSet<Key>,
    dimensions: HashMap<(Key, bool), Totals>,
}

impl AnalysisBook {
    fn at(&self, pos: Pos) -> &Flow {
        &self.rows[pos as usize]
    }
    fn lookup(&self, pos: Pos) -> PyResult<&Flow> {
        self.rows
            .get(pos as usize)
            .ok_or_else(|| PyIndexError::new_err("unknown analysis row"))
    }
    fn unit(&self, text: &str) -> PyResult<Key> {
        if !self.sealed {
            return Err(invalid());
        }
        self.words.id(text).ok_or_else(invalid)
    }
    fn selected(&self, selected: Option<Vec<String>>) -> Option<HashSet<Key>> {
        selected.map(|names| names.iter().filter_map(|x| self.words.id(x)).collect())
    }
    fn stamp(&self, f: &Flow, account: Key) -> Option<Stamp> {
        if f.flags & OVERRIDE != 0 {
            if account != f.payer && account != f.payee {
                return self.other_clocks.get(&(f.id, account)).copied().flatten();
            }
            let clocks = self.overrides.get(&f.id)?;
            return if f.payer == account {
                clocks.0
            } else {
                clocks.1
            };
        }
        f.timed().then(|| Stamp {
            time: f.clock,
            utc: f.zoned(),
            day: f.dated(),
        })
    }
    fn relation(&self, a: Pos, b: Pos, key: Key) -> Option<Ordering> {
        let first = self.stamp(self.at(a), key)?;
        let second = self.stamp(self.at(b), key)?;
        if first.utc != second.utc {
            return None;
        }
        let ord = if first.day || second.day {
            first.time.div_euclid(DAY).cmp(&second.time.div_euclid(DAY))
        } else {
            first.time.cmp(&second.time)
        };
        if ord != Ordering::Equal {
            return Some(ord);
        }
        let (x, y) = (self.orders.get(&(a, key))?, self.orders.get(&(b, key))?);
        if x.entry == y.entry
            || x.sequence == y.sequence
            || !x.scopes.iter().any(|s| y.scopes.contains(s))
        {
            return None;
        }
        // source_order uses a stable numeric sort. Distinct representations
        // of the same numeric position keep the input order there.
        Some(if x.compare(y) == Ordering::Greater {
            Ordering::Greater
        } else {
            Ordering::Less
        })
    }
    fn competing(&self) -> PyResult<Vec<Pos>> {
        // Sort a flat list instead of retaining an object and a hash entry
        // for each occurrence of both the instant and the day.
        let mut points = Vec::new();
        points
            .try_reserve_exact(self.rows.len().saturating_mul(2))
            .map_err(|_| overflow())?;
        for (pos, f) in self.rows.iter().enumerate() {
            for account in [f.payer, f.payee] {
                if account == 0 {
                    continue;
                }
                if let Some(stamp) = self.stamp(f, account) {
                    points.push((
                        account, f.unit, stamp.utc, stamp.time, pos as Pos, stamp.day,
                    ));
                }
            }
        }
        points.sort_unstable();
        let mut tied = Vec::new();
        let mut first = 0;
        while first < points.len() {
            let (key, currency, utc, instant, _, _) = points[first];
            let mut end = first + 1;
            let mut day = points[first].5;
            while end < points.len() {
                let other = points[end];
                if (other.0, other.1, other.2) != (key, currency, utc)
                    || other.3.div_euclid(DAY) != instant.div_euclid(DAY)
                {
                    break;
                }
                day |= other.5;
                end += 1;
            }
            if end - first > 1 {
                for i in first..end {
                    if day
                        || (i > first && points[i - 1].3 == points[i].3)
                        || (i + 1 < end && points[i + 1].3 == points[i].3)
                    {
                        tied.push(points[i].4);
                    }
                }
            }
            first = end;
        }
        tied.sort_unstable();
        tied.dedup();
        Ok(tied)
    }
}

#[pymethods]
impl AnalysisBook {
    #[new]
    fn new(skip: Vec<i64>, special: Vec<Exception>) -> PyResult<Self> {
        let mut words = Texts::default();
        words.intern("")?;
        let mut facts = HashMap::new();
        facts.try_reserve(special.len()).map_err(|_| overflow())?;
        for (id, cents, currency, count, confirmed, pending) in special {
            if count == 0 || (confirmed && cents.unwrap_or(0) <= 0) {
                return Err(invalid());
            }
            let flags = if confirmed { CONFIRMED } else { 0 } | if pending { PENDING } else { 0 };
            let unit = words.intern(currency.as_deref().unwrap_or(""))?;
            facts.insert(id, (cents.unwrap_or(NONE), unit, count, flags));
        }
        Ok(Self {
            words,
            rows: vec![],
            skip: skip.into_iter().collect(),
            facts,
            members: members::Members::default(),
            overrides: HashMap::new(),
            orders: HashMap::new(),
            orders_pool: Texts::default(),
            leaves: HashMap::new(),
            also: HashMap::new(),
            other_clocks: HashMap::new(),
            sealed: false,
            accounts: HashSet::new(),
            dimensions: HashMap::new(),
        })
    }

    fn include(&mut self, records: Vec<(i64, Vec<i64>)>) -> PyResult<()> {
        if self.sealed || !self.rows.is_empty() {
            return Err(invalid());
        }
        self.members.include(records)
    }

    fn postings(&self, ids: Vec<i64>) -> members::Entries {
        self.members.postings(&self.words, ids)
    }

    fn payment_clocks(&mut self, choices: Vec<(i64, i64)>) -> PyResult<()> {
        if self.sealed || !self.rows.is_empty() {
            return Err(invalid());
        }
        self.members.payments(choices)
    }

    fn hidden_midnights(&self) -> Vec<(i64, i64)> {
        self.members.hidden_midnights(&self.skip)
    }

    fn extend(&mut self, py: Python<'_>, batch: &Bound<'_, PyAny>) -> PyResult<()> {
        if self.sealed {
            return Err(invalid());
        }
        let page = crate::page::pin(batch)?;
        let values = crate::page::read::<Input<'_>>(&page)?;
        py.detach(move || {
            self.rows
                .try_reserve(values.len())
                .map_err(|_| overflow())?;
            offset(self.rows.len() + values.len())?;
            for (id, payer, payee, own, name, other, amount, unit, wall, absolute) in values {
                self.members
                    .observe(&mut self.words, id, own, payer, wall, absolute)?;
                if self.skip.contains(&id) {
                    continue;
                }
                let mut key = |text: Option<&str>| self.words.intern(text.unwrap_or(""));
                let (cents, unit, count, flags) = match self.facts.remove(&id) {
                    Some(values) => values,
                    None => (amount.unwrap_or(NONE), key(unit)?, 1, 0),
                };
                let f = Flow {
                    id,
                    cents,
                    wall: wall.unwrap_or(NONE),
                    clock: absolute.or(wall).unwrap_or(NONE),
                    payer: key(payer)?,
                    payee: key(payee)?,
                    payer_name: key(name)?,
                    payee_name: key(other)?,
                    own: key(own)?,
                    unit,
                    count,
                    flags: flags | u8::from(absolute.is_some()),
                };
                self.rows.push(f);
            }
            Ok(())
        })
    }

    fn midnights(&self, offset: usize, size: usize) -> Vec<(i64, i64)> {
        self.rows
            .iter()
            .skip(offset)
            .take(size)
            .filter(|f| !f.zoned() && f.timed() && f.wall.rem_euclid(DAY) == 0)
            .map(|f| (f.id, f.wall))
            .collect()
    }

    fn __len__(&self) -> usize {
        self.rows.len()
    }

    fn seal(&mut self, py: Python<'_>, dated: Vec<i64>) -> PyResult<()> {
        if self.sealed || !self.facts.is_empty() {
            return Err(invalid());
        }
        py.detach(move || {
            self.skip = HashSet::new();
            self.facts = HashMap::new();
            let days: HashSet<_> = dated.into_iter().collect();
            self.members.mark_days(&days);
            // The presentation clock of a folded fact can be different
            // from that of the representative by which the facts are read.
            self.rows
                .sort_unstable_by_key(|f| (f.wall == NONE, f.wall, f.id));
            for f in &mut self.rows {
                if self.members.display(f) {
                    self.overrides.insert(
                        f.id,
                        (
                            self.members.clock(f.id, f.payer),
                            self.members.clock(f.id, f.payee),
                        ),
                    );
                } else if days.contains(&f.id) {
                    f.flags |= DATE;
                }
                if f.payer != 0 {
                    self.accounts.insert(f.payer);
                }
                if f.payee != 0 {
                    self.accounts.insert(f.payee);
                }
                self.dimensions
                    .entry((f.unit, f.zoned()))
                    .or_default()
                    .add(*f);
            }
            self.sealed = true;
            Ok(())
        })
    }

    fn tied(&self, py: Python<'_>) -> PyResult<Vec<Pos>> {
        if !self.sealed {
            return Err(invalid());
        }
        py.detach(|| self.competing())
    }

    fn entry_owners(&self, positions: Vec<Pos>) -> PyResult<Vec<(i64, String)>> {
        positions
            .into_iter()
            .map(|p| {
                let row = self.lookup(p)?;
                Ok((row.id, self.words.get(row.own).to_owned()))
            })
            .collect()
    }

    /// Only the winning findings need a Python view of an order. Keep
    /// one copy of all scopes in the book until then.
    fn orders_for(&self, positions: Vec<Pos>) -> PyResult<Vec<OrderRow>> {
        let mut output = Vec::new();
        for pos in positions {
            let row = self.lookup(pos)?;
            let mut accounts = vec![row.payer, row.payee];
            if let Some(edges) = self.also.get(&row.id) {
                for &(a, b) in edges {
                    accounts.extend([a, b]);
                }
            }
            accounts.sort_unstable();
            accounts.dedup();
            for account in accounts {
                if let Some(order) = self.orders.get(&(pos, account)) {
                    let scopes = order
                        .scopes
                        .iter()
                        .map(|&s| self.orders_pool.get(s).to_owned())
                        .collect();
                    output.push((
                        pos,
                        self.words.get(account).to_owned(),
                        order.entry,
                        order.sequence.clone(),
                        scopes,
                    ));
                }
            }
        }
        Ok(output)
    }

    fn add_relations(
        &mut self,
        leaves: Vec<(i64, String, String)>,
        others: Vec<(i64, String, String)>,
    ) -> PyResult<()> {
        if !self.sealed {
            return Err(invalid());
        }
        for (id, key, name) in leaves {
            self.leaves
                .insert(id, (self.words.intern(&key)?, self.words.intern(&name)?));
        }
        for (id, a, b) in others {
            let pair = (self.words.intern(&a)?, self.words.intern(&b)?);
            self.also.entry(id).or_default().push(pair);
            if self.overrides.contains_key(&id) {
                for k in [pair.0, pair.1] {
                    self.other_clocks.insert((id, k), self.members.clock(id, k));
                }
            }
        }
        Ok(())
    }

    fn path_names(&self, py: Python<'_>, tokens: Vec<String>) -> Vec<String> {
        py.detach(|| self.names(&tokens))
    }

    fn paths(
        &self,
        py: Python<'_>,
        unit: &str,
        a: Vec<String>,
        b: Vec<String>,
        time: bool,
        limits: (usize, usize, usize, u64),
    ) -> PyResult<paths::ResultSet> {
        let unit = self.unit(unit)?;
        let keys = |names: Vec<String>| {
            names
                .iter()
                .filter_map(|x| self.words.id(x))
                .collect::<Vec<_>>()
        };
        let (sources, targets) = (keys(a), keys(b).into_iter().collect());
        Ok(py.detach(|| self.routes(unit, sources, targets, time, limits)))
    }

    /// Only the question about posting order has been narrowed. Apply
    /// exactly the same position, endpoint and scope checks as declarations.
    fn set_physical_orders(
        &mut self,
        requests: Vec<(Pos, String, i64)>,
        proved: &crate::physical::PhysicalOrders,
    ) -> PyResult<()> {
        if !self.sealed {
            return Err(invalid());
        }
        let mut part = Vec::new();
        for (pos, name, entry) in requests {
            if let Some((rank, scopes)) = proved.order(entry) {
                part.try_reserve(1).map_err(|_| overflow())?;
                part.push((pos, name, entry, rank, scopes));
                if part.len() == 4096 {
                    self.set_orders(std::mem::take(&mut part))?;
                }
            }
        }
        self.set_orders(part)
    }

    fn set_orders(&mut self, data: Vec<OrderRow>) -> PyResult<()> {
        if !self.sealed {
            return Err(invalid());
        }
        for (pos, name, id, sequence, scopes) in data {
            let f = *self.lookup(pos)?;
            if sequence.is_empty() || !sequence.bytes().all(|b| b.is_ascii_digit()) {
                return Err(invalid());
            }
            let Some(account) = self.words.id(&name) else {
                continue;
            };
            if account != f.payer
                && account != f.payee
                && !self.other_clocks.contains_key(&(f.id, account))
            {
                continue;
            }
            let scopes = scopes
                .iter()
                .map(|s| self.orders_pool.intern(s))
                .collect::<PyResult<_>>()?;
            self.orders.insert(
                (pos, account),
                Order {
                    entry: id,
                    sequence,
                    scopes,
                },
            );
        }
        Ok(())
    }

    fn counts(&self) -> (usize, Vec<(String, bool, Counts)>) {
        (
            self.accounts.len(),
            self.dimensions
                .iter()
                .map(|(&(unit, utc), total)| (self.words.get(unit).to_owned(), utc, total.values()))
                .collect(),
        )
    }

    fn details(&self, positions: Vec<Pos>) -> PyResult<Vec<Detail>> {
        positions
            .into_iter()
            .map(|p| {
                let f = self.lookup(p)?;
                let key = |k| self.words.get(k).to_owned();
                Ok((
                    f.id,
                    key(f.payer),
                    key(f.payee),
                    key(f.own),
                    key(f.payer_name),
                    key(f.payee_name),
                    (f.cents != NONE).then_some(f.cents),
                    key(f.unit),
                    (f.wall != NONE).then_some(f.wall),
                    f.zoned().then_some(f.clock),
                    f.dated(),
                ))
            })
            .collect()
    }

    fn cycles(
        &self,
        py: Python<'_>,
        unit: &str,
        utc: bool,
        limits: (usize, usize, i128, i64, u64, usize),
        subjects: Option<Vec<String>>,
    ) -> PyResult<cycles::ResultSet> {
        let (max_len, maximum, minimum, days, budget, top) = limits;
        let options = cycles::Options {
            unit: self.unit(unit)?,
            utc,
            max_len,
            maximum,
            minimum,
            days,
            budget,
            top,
            selected: self.selected(subjects),
        };
        py.detach(|| self.cycle_search(options))
    }

    fn values(&self, py: Python<'_>, unit: &str, utc: bool) -> PyResult<Vec<i64>> {
        let unit = self.unit(unit)?;
        Ok(py.detach(|| {
            let mut values: Vec<_> = self
                .rows
                .iter()
                .filter(|f| f.unit == unit && f.zoned() == utc && f.cents > 0)
                .map(|f| f.cents)
                .collect();
            values.sort_unstable();
            values.dedup();
            values
        }))
    }

    fn fast(
        &self,
        py: Python<'_>,
        unit: &str,
        utc: bool,
        limits: (i64, i128, usize, i128, i128),
        exact: HashMap<i64, (i128, i128)>,
        subjects: Option<Vec<String>>,
    ) -> PyResult<fast::Matches> {
        let (minutes, minimum, maximum, numerator, denominator) = limits;
        let options = fast::Options {
            unit: self.unit(unit)?,
            utc,
            minutes,
            minimum,
            maximum,
            numerator,
            denominator,
            selected: self.selected(subjects),
            bounds: exact,
        };
        py.detach(|| self.fast_search(options))
    }

    fn features(
        &self,
        py: Python<'_>,
        unit: &str,
        subjects: Option<Vec<String>>,
    ) -> PyResult<Vec<features::Profile>> {
        let unit = self.unit(unit)?;
        let selected = self.selected(subjects);
        py.detach(|| self.profiles(unit, selected))
    }

    fn subset_totals(
        &self,
        py: Python<'_>,
        unit: &str,
        accounts: Vec<String>,
        pending: Vec<i64>,
    ) -> PyResult<Vec<(String, Counts, Vec<i64>)>> {
        let unit = self.unit(unit)?;
        let keys: HashSet<_> = accounts
            .iter()
            .map(|s| self.unit(s))
            .collect::<PyResult<_>>()?;
        Ok(py.detach(|| {
            self.matching_totals(
                unit,
                keys.into_iter().collect(),
                pending.into_iter().collect(),
            )
        }))
    }

    fn matches(
        &self,
        py: Python<'_>,
        names: Vec<String>,
    ) -> PyResult<Vec<(String, bool, Vec<String>)>> {
        if !self.sealed {
            return Err(invalid());
        }
        Ok(py.detach(|| {
            let mut found: HashMap<&str, HashSet<Key>> =
                names.iter().map(|n| (&**n, HashSet::new())).collect();
            for row in &self.rows {
                for (k, name) in [(row.payer, row.payer_name), (row.payee, row.payee_name)] {
                    if k != 0 {
                        if let Some(numbers) = found.get_mut(self.words.get(name).trim()) {
                            numbers.insert(k);
                        }
                    }
                }
            }
            found
                .into_iter()
                .map(|(name, holders)| {
                    (
                        name.to_owned(),
                        self.words
                            .id(name)
                            .is_some_and(|k| self.accounts.contains(&k)),
                        holders
                            .into_iter()
                            .map(|k| self.words.get(k).to_owned())
                            .collect(),
                    )
                })
                .collect()
        }))
    }
}

pub(super) fn register(m: &Bound<'_, PyModule>) -> PyResult<()> {
    m.add_class::<AnalysisBook>()
}
