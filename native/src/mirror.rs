//! Determine *which records need comparison*, never whether to fold them.
//! A scope belongs to one closed case projection. A narrow pass supplies
//! the proof world, same-basis rules, possible links and repeated serials.
//! No fund is rounded. A name or masked number can only create a question.
mod serials;
use crate::balances::{BalanceBook, Movement as LedgerMovement};
use crate::texts::Texts;
use pyo3::exceptions::{PyMemoryError, PyValueError};
use pyo3::prelude::*;
use std::collections::{HashMap, HashSet};
use std::ops::Range;

type Key = u32;
type Pos = u32;
type Movement = (Key, Key, i64, Key);
type Input<'a> = (
    i64,
    Option<&'a str>,
    Option<&'a str>,
    Option<&'a str>,
    Option<&'a str>,
    Option<&'a str>,
    Option<&'a str>,
    Option<i64>,
    Option<&'a str>,
    u8,
    Option<&'a str>,
    serials::Values,
);
type Original<'a> = (
    Option<&'a str>,
    Option<&'a str>,
    Option<&'a str>,
    bool,
    Option<(Option<&'a str>, Option<&'a str>)>,
);
type Pending = (i64, Option<String>, Option<String>, Option<Vec<i64>>, bool);
type Selected = (Vec<i64>, Vec<i64>, Vec<Pending>, Vec<i64>);

const PAYS: u8 = 1;
const UTC: u8 = 2;
const CONFLICT: u8 = 4;
const POSSIBLE: u8 = 8;

fn exhausted() -> PyErr {
    PyMemoryError::new_err("mirror roster exceeds addressable storage")
}
fn invalid() -> PyErr {
    PyValueError::new_err("invalid mirror roster")
}

#[derive(Clone, Copy)]
struct Entry {
    id: i64,
    cents: i64,
    p: Key,
    q: Key,
    unit: Key,
    counter_name: Key,
    raw_counter: Key,
    flags: u8,
}
impl Entry {
    fn payer(self) -> bool {
        self.flags & PAYS != 0
    }
    fn own(self) -> Key {
        if self.payer() {
            self.p
        } else {
            self.q
        }
    }
    fn other(self) -> Key {
        if self.payer() {
            self.q
        } else {
            self.p
        }
    }
    fn owner_bit(self) -> u8 {
        if self.payer() {
            1
        } else {
            2
        }
    }
    fn movement(self) -> Movement {
        (self.p, self.q, self.cents, self.unit)
    }
    fn via(self, other: Key) -> Movement {
        if self.payer() {
            (self.p, other, self.cents, self.unit)
        } else {
            (other, self.q, self.cents, self.unit)
        }
    }
}

#[derive(Default)]
struct Ambiguity {
    opposite: Vec<i64>,
    ambiguous: bool,
}

#[pyclass(module = "app._native")]
#[derive(Default)]
struct MirrorRoster {
    words: Texts,
    entries: Vec<Entry>,
    owners: HashSet<Key>,
    names: HashMap<Key, HashSet<Key>>,
    partial: HashMap<(i64, Key), HashSet<Key>>,
    spellings: HashMap<Key, HashSet<Key>>,
    exclusions: HashMap<i64, u8>,
    serials: Vec<serials::Number>,
    reused: serials::Repeated,
    balances: Option<BalanceBook>,
    movements: Vec<u32>,
    separate: bool,
    sealed: bool,
}

impl MirrorRoster {
    fn name(&mut self, text: Option<&str>) -> PyResult<Key> {
        self.words.intern(text.unwrap_or(""))
    }
    fn owner(&mut self, own: &str, name: Option<&str>) -> PyResult<Key> {
        let mine = self.words.intern(own)?;
        if mine != 0 {
            self.owners.insert(mine);
            let holder = self.name(name)?;
            if holder != 0 {
                self.names.entry(holder).or_default().insert(mine);
            }
        }
        Ok(mine)
    }

    fn read(&mut self, row: Input<'_>) -> PyResult<()> {
        let (id, payer, payee, own, name, other, raw, cents, unit, clock, serial, values) = row;
        let Some(own) = own else {
            return Ok(());
        };
        let mine = self.owner(own, name)?;
        let pays = payer == Some(own);
        let booked = pays || payee == Some(own);
        // SQL groups on self_account = payer_account. A null basis
        // cannot survive the inner join back on that grouping key.
        if booked && payer.is_some() {
            if let Some(no) = serial.filter(|v| !v.is_empty()) {
                let number = self.words.intern(no)?;
                let opposite = if pays { payee } else { payer };
                let counter = self.name(opposite)?;
                self.serials.push(serials::Number::new(
                    (mine, pays, number),
                    id,
                    values,
                    counter,
                )?);
            }
        }
        let status = self.exclusions.get(&id).copied().unwrap_or(0);
        if !booked || mine == 0 || clock == 0 || status == 1 {
            return Ok(());
        }
        let Some(value) = cents.filter(|&amount| amount > 0) else {
            return Ok(());
        };
        let p = self.name(payer)?;
        let q = self.name(payee)?;
        if p == 0 || q == 0 || p == q {
            return Ok(());
        }
        let actual = self.name(unit)?;
        if actual == 0 || clock > 3 || self.entries.len() >= u32::MAX as usize {
            return Err(invalid());
        }
        let counter_name = self.name(other)?;
        let raw_counter = self.name(raw)?;
        let flags = if pays { PAYS } else { 0 }
            | if clock & 2 != 0 { UTC } else { 0 }
            | if status >= 2 { CONFLICT } else { 0 }
            | if clock & 1 != 0 && status != 3 {
                POSSIBLE
            } else {
                0
            };
        self.entries.push(Entry {
            id,
            cents: value,
            p,
            q,
            unit: actual,
            counter_name,
            raw_counter,
            flags,
        });
        Ok(())
    }

    fn at(&self, p: Pos) -> Entry {
        self.entries[p as usize]
    }

    fn proofs(&self, ordered: &[Pos]) -> (Vec<i64>, Vec<i64>) {
        let mut world = vec![];
        let mut eligible = vec![];
        let mut start = 0;
        while start < ordered.len() {
            let key = self.at(ordered[start]).movement();
            let mut sides = 0;
            let mut basis = [0u8; 2];
            let mut at = start;
            while at < ordered.len() && self.at(ordered[at]).movement() == key {
                let row = self.at(ordered[at]);
                sides |= row.owner_bit();
                if row.flags & CONFLICT == 0 {
                    basis[usize::from(row.flags & UTC != 0)] |= row.owner_bit();
                }
                at += 1;
            }
            if sides == 3 {
                for &p in &ordered[start..at] {
                    let row = self.at(p);
                    world.push(row.id);
                    if row.flags & CONFLICT == 0 && basis[usize::from(row.flags & UTC != 0)] == 3 {
                        eligible.push(row.id);
                    }
                }
            }
            start = at;
        }
        (world, eligible)
    }

    /// Positions within an already complete base; the opposite owner
    /// must be a real posting, never a link being considered in this pass.
    fn opposite(&self, base: &[Pos], row: Entry, other: Key) -> Range<usize> {
        let key = (row.via(other), !row.payer());
        let order = |&p: &Pos| (self.at(p).movement(), self.at(p).payer());
        let lo = base.partition_point(|p| order(p) < key);
        let hi = lo + base[lo..].partition_point(|p| order(p) == key);
        lo..hi
    }

    fn pending(&self, mut base: Vec<Pos>) -> Vec<Pending> {
        base.retain(|&p| self.at(p).flags & POSSIBLE != 0);
        let mut link = HashMap::new();
        let mut uncertain: HashMap<Pos, Ambiguity> = HashMap::new();
        for &pos in &base {
            let row = self.at(pos);
            if self.owners.contains(&row.other()) {
                continue;
            }
            let digits: Vec<Key> = self
                .partial
                .get(&(row.id, row.raw_counter))
                .into_iter()
                .flatten()
                .copied()
                .filter(|k| self.owners.contains(k))
                .collect();
            if digits.len() > 1 {
                for account in digits {
                    for &other in &base[self.opposite(&base, row, account)] {
                        uncertain.entry(pos).or_default().ambiguous = true;
                        uncertain.entry(other).or_default().opposite.push(row.id);
                    }
                }
                continue;
            }
            // Same spelling, a matching name and compatible digits are
            // alternatives; only one distinct corroborated ledger may link.
            let mut unique = None;
            for candidate in digits
                .iter()
                .chain(self.names.get(&row.counter_name).into_iter().flatten())
                .chain(self.spellings.get(&row.raw_counter).into_iter().flatten())
            {
                if *candidate == row.other()
                    || Some(*candidate) == unique
                    || self.opposite(&base, row, *candidate).is_empty()
                {
                    continue;
                }
                if unique.is_some() {
                    unique = None;
                    break;
                }
                unique = Some(*candidate);
            }
            if let Some(k) = unique {
                link.insert(pos, k);
            }
        }
        let key = |p: Pos| {
            let e = self.at(p);
            if self.owners.contains(&e.other()) {
                e.movement()
            } else if let Some(&k) = link.get(&p) {
                e.via(k)
            } else {
                e.movement()
            }
        };
        // Apart from ambiguous partners, only a pair of established
        // ledger owners can enter the final groups.
        base.retain(|p| {
            self.owners.contains(&self.at(*p).other())
                || link.contains_key(p)
                || uncertain.contains_key(p)
        });
        base.sort_unstable_by_key(|&p| key(p));
        let mut selected = vec![];
        let mut first = 0;
        while first < base.len() {
            let k = key(base[first]);
            let mut at = first;
            let owner = self.at(base[first]).own();
            let mut both = false;
            while at < base.len() && key(base[at]) == k {
                both |= self.at(base[at]).own() != owner;
                at += 1;
            }
            for &p in &base[first..at] {
                let e = self.at(p);
                if !both && !uncertain.contains_key(&p) {
                    continue;
                }
                let mut additional = uncertain.remove(&p).unwrap_or_default();
                additional.opposite.sort_unstable();
                let partner = (!additional.opposite.is_empty()).then_some(additional.opposite);
                let name = link.get(&p).map(|&k| self.words.get(k).to_owned());
                let (payer, payee) = if e.payer() {
                    (None, name)
                } else {
                    (name, None)
                };
                selected.push((e.id, payer, payee, partner, additional.ambiguous));
            }
            first = at;
        }
        selected
    }
}

#[pymethods]
impl MirrorRoster {
    #[new]
    fn new() -> PyResult<Self> {
        let mut this = Self::default();
        this.words.intern("")?;
        Ok(this)
    }

    fn decisions(&mut self, values: Vec<(i64, u8)>) -> PyResult<()> {
        if self.sealed || !self.entries.is_empty() {
            return Err(invalid());
        }
        for (id, value) in values {
            if !(1..=3).contains(&value) || self.exclusions.insert(id, value).is_some() {
                return Err(invalid());
            }
        }
        Ok(())
    }

    fn aliases(&mut self, values: Vec<(Option<i64>, String, String)>) -> PyResult<()> {
        if self.sealed {
            return Err(invalid());
        }
        for (id, raw, account) in values {
            let k = self.words.intern(&raw)?;
            let v = self.words.intern(&account)?;
            if let Some(i) = id {
                self.partial.entry((i, k)).or_default().insert(v);
            } else {
                self.spellings.entry(k).or_default().insert(v);
            }
        }
        Ok(())
    }

    /// A sparse comparison still receives the entire owner/name relation.
    /// These rows never supply a posting or a complete balance book.
    fn holders(&mut self, py: Python<'_>, batch: &Bound<'_, PyAny>) -> PyResult<()> {
        if self.sealed || self.balances.is_some() || !self.entries.is_empty() {
            return Err(invalid());
        }
        let page = crate::page::pin(batch)?;
        let rows = crate::page::read::<(&str, Option<&str>)>(&page)?;
        self.separate = true;
        py.detach(move || {
            for (own, name) in rows {
                self.owner(own, name)?;
            }
            Ok(())
        })
    }

    fn extend(&mut self, py: Python<'_>, batch: &Bound<'_, PyAny>) -> PyResult<()> {
        if self.sealed || self.balances.is_some() {
            return Err(invalid());
        }
        let page = crate::page::pin(batch)?;
        let rows = crate::page::read::<Input<'_>>(&page)?;
        self.separate = true;
        py.detach(move || {
            self.entries
                .try_reserve(rows.len())
                .map_err(|_| exhausted())?;
            self.serials
                .try_reserve(rows.len())
                .map_err(|_| exhausted())?;
            for row in rows {
                self.read(row)?;
            }
            Ok(())
        })
    }

    /// Supply comparison-only endpoints to the mirror scan and actual
    /// endpoints to every later ledger reader, in the same DuckDB page.
    fn collect(&mut self, py: Python<'_>, batch: &Bound<'_, PyAny>) -> PyResult<()> {
        if self.sealed || self.separate {
            return Err(invalid());
        }
        let page = crate::page::pin(batch)?;
        let rows = crate::page::read::<(Input<'_>, Original<'_>)>(&page)?;
        py.detach(move || {
            let mut entries = Vec::new();
            entries.try_reserve(rows.len()).map_err(|_| exhausted())?;
            self.entries
                .try_reserve(rows.len())
                .map_err(|_| exhausted())?;
            self.serials
                .try_reserve(rows.len())
                .map_err(|_| exhausted())?;
            for (record, (rp, rq, owner, typed, original)) in rows {
                let (payer, payee) = original.unwrap_or((record.1, record.2));
                let (wall, utc, amount, balance) = record.11;
                entries.push((
                    record.0,
                    payer,
                    payee,
                    record.3,
                    amount,
                    balance,
                    wall,
                    utc,
                    record.8,
                    rp,
                    rq,
                    (owner, typed),
                ));
                self.read(record)?;
            }
            if self.balances.is_none() {
                self.balances = Some(BalanceBook::new(vec![])?);
            }
            self.balances.as_mut().ok_or_else(invalid)?.ingest(entries)
        })
    }

    fn window(&self, py: Python<'_>, scopes: Vec<(String, String)>) -> PyResult<BalanceBook> {
        if !self.sealed {
            return Err(invalid());
        }
        py.detach(move || self.balances.as_ref().ok_or_else(invalid)?.window(scopes))
    }

    fn coverage(&self, py: Python<'_>, accounts: Vec<String>) -> PyResult<Vec<(String, i64, i64)>> {
        if !self.sealed {
            return Err(invalid());
        }
        py.detach(move || {
            Ok(self
                .balances
                .as_ref()
                .ok_or_else(invalid)?
                .coverage(&accounts))
        })
    }

    fn locate(&mut self, py: Python<'_>, accounts: Vec<String>) -> PyResult<usize> {
        if !self.sealed {
            return Err(invalid());
        }
        self.movements = vec![];
        self.movements = py.detach(|| {
            self.balances
                .as_ref()
                .ok_or_else(invalid)?
                .on_accounts(&accounts)
        })?;
        Ok(self.movements.len())
    }

    fn movements(
        &self,
        py: Python<'_>,
        start: usize,
        size: usize,
    ) -> PyResult<Vec<LedgerMovement>> {
        let end = start.saturating_add(size).min(self.movements.len());
        let positions = self.movements.get(start..end).ok_or_else(invalid)?;
        py.detach(|| {
            Ok(self
                .balances
                .as_ref()
                .ok_or_else(invalid)?
                .movements(positions))
        })
    }

    fn literals(&self) -> PyResult<HashMap<Key, String>> {
        if !self.sealed {
            return Err(invalid());
        }
        Ok(self.reused.literal.clone())
    }

    fn reused(
        &self,
        py: Python<'_>,
        representatives: HashMap<i64, i64>,
        ignored: HashSet<Key>,
    ) -> PyResult<Vec<i64>> {
        if !self.sealed {
            return Err(invalid());
        }
        py.detach(move || self.reused.conflicts(representatives, ignored))
    }

    fn complete(&mut self, py: Python<'_>) -> PyResult<Selected> {
        if self.sealed {
            return Err(invalid());
        }
        self.sealed = true;
        py.detach(|| {
            self.exclusions = HashMap::new();
            let repeated = self
                .reused
                .store(std::mem::take(&mut self.serials), &self.words)?;
            let mut order: Vec<Pos> = (0..self.entries.len() as Pos).collect();
            order.sort_unstable_by_key(|&p| (self.at(p).movement(), self.at(p).payer()));
            let (world, rules) = self.proofs(&order);
            let pending = self.pending(order);
            self.words = Texts::default();
            self.entries = vec![];
            Ok((world, rules, pending, repeated))
        })
    }
}

pub(super) fn register(m: &Bound<'_, PyModule>) -> PyResult<()> {
    m.add_class::<MirrorRoster>()
}
