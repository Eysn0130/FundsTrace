//! Balance windows for a whole set of ledgers. Rows are never sampled.
//! Every candidate, including statements without a clock and opposites
//! on third books, is evaluated in one immutable view. The caller decides
//! time precision and provenance using the registered source cells.
use crate::texts::Texts;
use pyo3::exceptions::{PyMemoryError, PyValueError};
use pyo3::prelude::*;
use std::collections::{HashMap, HashSet};

mod chain;
mod coverage;

type Key = u32;
type Pos = u32;
type Book = (Key, Key);
const NULL: Key = Key::MAX;
const ABSENT: i64 = i64::MIN; // outside the product's decimal and datetime ranges
const DAY: i64 = 86_400_000_000;
const MINUTE: i64 = 60_000_000;
const SECOND: i64 = 1_000_000;
const OWN: u8 = 0;
const UNSPECIFIED: u8 = 1;
const UTC: u8 = 2;
const DATED: u8 = 1;
const WHOLE: u8 = 2;
const VETO: u8 = 4;
const TYPED: u8 = 8;

pub(super) type Input<'a> = (
    i64,
    Option<&'a str>,
    Option<&'a str>,
    Option<&'a str>,
    Option<i64>,
    Option<i64>,
    Option<i64>,
    Option<i64>,
    Option<&'a str>,
    Option<&'a str>,
    Option<&'a str>,
    (Option<&'a str>, bool),
);

type Span = (usize, i64, i64, Vec<i64>);
type SpanRecord = (i64, String, String, i64, i64);
type Sequence = (i64, i64, i64, Option<i64>, Option<i64>, bool, bool);

#[derive(Clone, Copy)]
struct Line {
    id: i64,
    wall: i64,
    utc: i64,
    cents: i64,
    balance: i64,
    payer: Key,
    payee: Key,
    own: Key,
    unit: Key,
    raw_payer: Key,
    raw_payee: Key,
    raw_own: Key,
    flags: u8,
}

fn filled(key: Key) -> bool {
    key != 0 && key != NULL
}

impl Line {
    fn width(self) -> i64 {
        if self.flags & DATED != 0 {
            DAY - 1
        } else if self.wall.rem_euclid(SECOND) != 0 {
            0
        } else if self.flags & WHOLE != 0 {
            MINUTE - 1
        } else {
            SECOND - 1
        }
    }
    fn clock(self, basis: u8) -> i64 {
        if basis == UTC {
            self.utc
        } else {
            self.wall
        }
    }
    fn paying(self) -> bool {
        self.own == self.payer
    }
    fn unknown(self) -> bool {
        !filled(self.payer) && !filled(self.payee)
    }
    fn mark(self) -> (i64, i64, bool, i64) {
        (self.wall, self.cents, self.paying(), self.balance)
    }
    fn equivalent(self, other: Self) -> bool {
        (
            self.wall,
            self.utc,
            self.cents,
            self.balance,
            self.payer,
            self.payee,
            self.own,
            self.unit,
            self.raw_own,
            self.flags & (WHOLE | DATED),
        ) == (
            other.wall,
            other.utc,
            other.cents,
            other.balance,
            other.payer,
            other.payee,
            other.own,
            other.unit,
            other.raw_own,
            other.flags & (WHOLE | DATED),
        )
    }
}

#[derive(Default)]
struct Timeline {
    undated: bool,
    ordered: Vec<Pos>,
    // (width, row positions). Keep the order in which each precision
    // first appeared, even for simultaneous entries of mixed precision.
    buckets: [Vec<(i64, Vec<Pos>)>; 3],
}
impl Timeline {
    fn add(&mut self, pos: Pos, basis: u8, entry: Line) {
        if entry.wall == ABSENT {
            self.undated = true;
            return;
        }
        if basis == OWN {
            self.ordered.push(pos);
            return;
        }
        self.bucket(pos, basis, entry);
    }
    fn bucket(&mut self, pos: Pos, basis: u8, entry: Line) {
        let width = entry.width();
        let groups = &mut self.buckets[basis as usize];
        if let Some((_, slots)) = groups.iter_mut().find(|(w, _)| *w == width) {
            slots.push(pos);
        } else {
            groups.push((width, vec![pos]));
        }
    }

    fn prepare(&mut self, rows: &[Line]) {
        self.ordered.sort_unstable_by_key(|&p| {
            let r = rows[p as usize];
            (r.wall, r.id)
        });
        for i in 0..self.ordered.len() {
            let p = self.ordered[i];
            self.bucket(p, OWN, rows[p as usize]);
        }
        for basis in [UNSPECIFIED, UTC] {
            for (_, slots) in &mut self.buckets[basis as usize] {
                slots.sort_by_key(|&p| rows[p as usize].clock(basis));
            }
        }
    }
}

fn invalid() -> PyErr {
    PyValueError::new_err("invalid balance-evidence phase or dimensions")
}
fn memory() -> PyErr {
    PyMemoryError::new_err("too many original postings")
}

#[pyclass(module = "app._native")]
pub(super) struct BalanceBook {
    words: Texts,
    by_key: HashMap<Book, usize>,
    accounts: HashSet<Key>,
    numbers: HashSet<Key>,
    lines: Vec<Line>,
    ledgers: Vec<Timeline>,
    phase: u8,
}
pub(super) type Movement = (
    i64,
    String,
    Option<String>,
    Option<String>,
    Option<i64>,
    Option<String>,
    Option<i64>,
    Option<i64>,
    Option<i64>,
);

impl BalanceBook {
    fn empty(mut words: Texts, scopes: Vec<(String, String)>) -> PyResult<Self> {
        let mut by_key = HashMap::new();
        let mut accounts = HashSet::new();
        let mut ledgers = Vec::with_capacity(scopes.len());
        for (account, currency) in scopes {
            let key = (words.intern(&account)?, words.intern(&currency)?);
            if by_key.insert(key, ledgers.len()).is_some() {
                return Err(invalid());
            }
            accounts.insert(key.0);
            ledgers.push(Timeline::default());
        }
        Ok(Self {
            words,
            by_key,
            accounts,
            ledgers,
            numbers: HashSet::new(),
            lines: Vec::new(),
            phase: 0,
        })
    }

    pub(super) fn ingest(&mut self, rows: Vec<Input<'_>>) -> PyResult<()> {
        self.lines.try_reserve(rows.len()).map_err(|_| memory())?;
        for (id, p, q, own, amount, balance, wall, utc, unit, rp, rq, (raw, typed)) in rows {
            if self.lines.len() >= u32::MAX as usize {
                return Err(memory());
            }
            if [amount, balance, wall, utc].contains(&Some(ABSENT)) {
                return Err(invalid());
            }
            let entry = Line {
                id,
                wall: wall.unwrap_or(ABSENT),
                utc: utc.unwrap_or(ABSENT),
                cents: amount.unwrap_or(ABSENT),
                balance: balance.unwrap_or(ABSENT),
                payer: self.word(p)?,
                payee: self.word(q)?,
                own: self.word(own)?,
                unit: self.word(unit)?,
                raw_payer: self.word(rp)?,
                raw_payee: self.word(rq)?,
                raw_own: self.word(raw)?,
                flags: if typed { TYPED } else { 0 },
            };
            if self.accounts.contains(&entry.own) && entry.raw_own != NULL {
                self.numbers.insert(entry.raw_own);
            }
            self.lines.push(entry);
        }
        Ok(())
    }

    /// The roster supplies every physical posting, including entries with
    /// neither endpoint or a comparison-only alias. Retain *all* additional
    /// ledgers writing a raw account of the requested owners at either end.
    pub(super) fn window(&self, scopes: Vec<(String, String)>) -> PyResult<Self> {
        let mut requested = Self::empty(self.words.clone(), scopes)?;
        for line in &self.lines {
            if requested.accounts.contains(&line.own) && line.raw_own != NULL {
                requested.numbers.insert(line.raw_own);
            }
        }
        for &line in &self.lines {
            if Self::included(&requested.accounts, &requested.numbers, &line) {
                requested.lines.try_reserve(1).map_err(|_| memory())?;
                requested.lines.push(line);
            }
        }
        Ok(requested)
    }

    fn included(accounts: &HashSet<Key>, numbers: &HashSet<Key>, line: &Line) -> bool {
        accounts.contains(&line.own)
            || accounts.contains(&line.payer)
            || accounts.contains(&line.payee)
            || numbers.contains(&line.raw_payer)
            || numbers.contains(&line.raw_payee)
    }

    pub(super) fn coverage(&self, accounts: &[String]) -> Vec<(String, i64, i64)> {
        let wanted: HashSet<_> = accounts
            .iter()
            .filter_map(|name| self.words.id(name))
            .collect();
        let mut bounds = HashMap::new();
        for e in &self.lines {
            if e.wall != ABSENT && wanted.contains(&e.own) {
                let span = bounds.entry(e.own).or_insert((e.wall, e.wall));
                span.0 = span.0.min(e.wall);
                span.1 = span.1.max(e.wall);
            }
        }
        bounds
            .into_iter()
            .map(|(k, (a, b))| (self.words.get(k).to_owned(), a, b))
            .collect()
    }

    pub(super) fn on_accounts(&self, accounts: &[String]) -> PyResult<Vec<Pos>> {
        let wanted: HashSet<_> = accounts
            .iter()
            .filter_map(|name| self.words.id(name))
            .collect();
        let mut positions = Vec::new();
        for (i, line) in self.lines.iter().enumerate() {
            if wanted.contains(&line.own) {
                positions.try_reserve(1).map_err(|_| memory())?;
                positions.push(i as Pos);
            }
        }
        positions.sort_unstable_by_key(|&i| {
            let e = self.lines[i as usize];
            let key = if e.utc == ABSENT { e.wall } else { e.utc };
            (if key == ABSENT { i64::MAX } else { key }, i)
        });
        Ok(positions)
    }

    // Positions come only from this sealed book and never leave Rust.
    pub(super) fn movements(&self, positions: &[Pos]) -> Vec<Movement> {
        let known = |n| (n != ABSENT).then_some(n);
        let name = |k| (k != NULL).then(|| self.words.get(k).to_owned());
        positions
            .iter()
            .map(|&i| {
                let e = self.lines[i as usize];
                (
                    e.id,
                    self.words.get(e.own).to_owned(),
                    name(e.payer),
                    name(e.payee),
                    known(e.cents),
                    name(e.unit),
                    known(e.balance),
                    known(e.wall),
                    known(e.utc),
                )
            })
            .collect()
    }

    fn word(&mut self, word: Option<&str>) -> PyResult<Key> {
        match word {
            Some(k) => self.words.intern(k),
            None => Ok(NULL),
        }
    }

    fn ledger(&self, scope: usize) -> PyResult<&Timeline> {
        if self.phase != 3 {
            return Err(invalid());
        }
        self.ledgers.get(scope).ok_or_else(invalid)
    }
}

#[pymethods]
impl BalanceBook {
    #[new]
    pub(super) fn new(scopes: Vec<(String, String)>) -> PyResult<Self> {
        let mut words = Texts::default();
        words.intern("")?;
        Self::empty(words, scopes)
    }

    fn extend(&mut self, py: Python<'_>, batch: &Bound<'_, PyAny>) -> PyResult<()> {
        if self.phase != 0 {
            return Err(invalid());
        }
        let page = crate::page::pin(batch)?;
        let rows = crate::page::read::<Input<'_>>(&page)?;
        py.detach(move || self.ingest(rows))
    }

    /// The same first-stage predicate as movement_rows, before applying
    /// comparison-only claims. Holding ledger C cannot change A or B.
    fn select(&mut self, py: Python<'_>) -> PyResult<bool> {
        if self.phase != 0 {
            return Err(invalid());
        }
        self.phase = 1;
        Ok(py.detach(|| {
            let mut typed = false;
            self.lines.retain(|e| {
                let take = Self::included(&self.accounts, &self.numbers, e);
                typed |= take && e.flags & TYPED != 0;
                take
            });
            self.numbers = HashSet::new();
            typed
        }))
    }

    fn apply(
        &mut self,
        py: Python<'_>,
        accounts: Vec<(String, String)>,
        undated: Vec<(String, String)>,
    ) -> PyResult<()> {
        if self.phase != 1 {
            return Err(invalid());
        }
        self.phase = 2;
        py.detach(move || {
            let mut claims = HashMap::new();
            for (raw, account) in accounts {
                if let Some(key) = self.words.id(&raw) {
                    claims.insert(key, self.words.intern(&account)?);
                }
            }
            for (name, unit) in undated {
                if let (Some(a), Some(c)) = (self.words.id(&name), self.words.id(&unit)) {
                    if let Some(&slot) = self.by_key.get(&(a, c)) {
                        self.ledgers[slot].undated = true;
                    }
                }
            }
            for e in &mut self.lines {
                if filled(e.payer) {
                    e.payer = *claims.get(&e.raw_payer).unwrap_or(&e.payer);
                }
                if filled(e.payee) {
                    e.payee = *claims.get(&e.raw_payee).unwrap_or(&e.payee);
                }
            }
            Ok(())
        })
    }

    fn __len__(&self) -> usize {
        self.lines.len()
    }

    fn precision(&self, offset: usize, size: usize) -> PyResult<Vec<(i64, i64)>> {
        if self.phase != 2 {
            return Err(invalid());
        }
        Ok(self
            .lines
            .iter()
            .skip(offset)
            .take(size)
            .filter(|row| {
                row.wall != ABSENT
                    && row.wall.rem_euclid(MINUTE) == 0
                    && (self.by_key.contains_key(&(row.own, row.unit))
                        || (row.payer != row.payee
                            && [row.payer, row.payee]
                                .into_iter()
                                .any(|a| a != row.own && self.by_key.contains_key(&(a, row.unit)))))
            })
            .map(|row| (row.id, row.wall))
            .collect())
    }

    fn mark_precision(
        &mut self,
        offset: usize,
        size: usize,
        dates: Vec<i64>,
        minutes: Vec<i64>,
    ) -> PyResult<()> {
        if self.phase != 2 {
            return Err(invalid());
        }
        let dates: HashSet<_> = dates.into_iter().collect();
        let minutes: HashSet<_> = minutes.into_iter().collect();
        for e in self.lines.iter_mut().skip(offset).take(size) {
            if dates.contains(&e.id) {
                e.flags |= DATED;
            }
            if minutes.contains(&e.id) {
                e.flags |= WHOLE;
            }
        }
        Ok(())
    }

    fn seal(&mut self, py: Python<'_>, same: Vec<(i64, i64)>) -> PyResult<()> {
        if self.phase != 2 {
            return Err(invalid());
        }
        self.phase = 3;
        py.detach(move || {
            let mut copies = HashSet::new();
            if !same.is_empty() {
                let affected: HashSet<_> = same.iter().flat_map(|&(a, b)| [a, b]).collect();
                let entries: HashMap<_, _> = self
                    .lines
                    .iter()
                    .filter(|row| affected.contains(&row.id))
                    .map(|row| (row.id, *row))
                    .collect();
                for (id, kept) in same {
                    if let (Some(e), Some(k)) = (entries.get(&id), entries.get(&kept)) {
                        if e.equivalent(*k) {
                            copies.insert(id);
                        }
                    }
                }
            }
            for (pos, &row) in self.lines.iter().enumerate() {
                if row.wall == ABSENT {
                    for a in [row.own, row.payer, row.payee] {
                        if let Some(&i) = self.by_key.get(&(a, row.unit)) {
                            self.ledgers[i].undated = true;
                        }
                    }
                    continue;
                }
                if copies.contains(&row.id) {
                    continue;
                }
                if let Some(&i) = self.by_key.get(&(row.own, row.unit)) {
                    self.ledgers[i].add(pos as Pos, OWN, row);
                }
                if row.payer != row.payee {
                    for a in [row.payer, row.payee] {
                        if a != row.own {
                            if let Some(&i) = self.by_key.get(&(a, row.unit)) {
                                self.ledgers[i].add(
                                    pos as Pos,
                                    if row.utc == ABSENT { UNSPECIFIED } else { UTC },
                                    row,
                                );
                            }
                        }
                    }
                }
            }
            for scope in &mut self.ledgers {
                scope.prepare(&self.lines);
            }
            Ok(())
        })
    }

    fn origins(&self) -> PyResult<Vec<(String, String)>> {
        if self.phase != 3 {
            return Err(invalid());
        }
        let mut values = HashSet::new();
        for scope in &self.ledgers {
            for &p in &scope.ordered {
                let e = &self.lines[p as usize];
                if filled(e.raw_own) {
                    values.insert((e.raw_own, e.unit));
                }
            }
        }
        Ok(values
            .into_iter()
            .map(|(a, u)| (self.words.get(a).into(), self.words.get(u).into()))
            .collect())
    }

    fn spans_for(
        &self,
        origins: Vec<(String, String)>,
        scope: usize,
        offset: usize,
        size: usize,
    ) -> PyResult<Vec<SpanRecord>> {
        let wanted: HashSet<_> = origins
            .iter()
            .filter_map(|(a, b)| Some((self.words.id(a)?, self.words.id(b)?)))
            .collect();
        Ok(self
            .ledger(scope)?
            .ordered
            .iter()
            .skip(offset)
            .take(size)
            .map(|&p| &self.lines[p as usize])
            .filter(|e| wanted.contains(&(e.raw_own, e.unit)))
            .map(|e| {
                (
                    e.id,
                    self.words.get(e.raw_own).into(),
                    self.words.get(e.unit).into(),
                    e.wall,
                    e.wall + e.width(),
                )
            })
            .collect())
    }

    fn withhold(&mut self, py: Python<'_>, ids: Vec<i64>) -> PyResult<()> {
        if self.phase != 3 {
            return Err(invalid());
        }
        py.detach(move || {
            let ids: HashSet<_> = ids.into_iter().collect();
            for row in &mut self.lines {
                if ids.contains(&row.id) {
                    row.flags |= VETO;
                }
            }
        });
        Ok(())
    }

    fn count(&self, scope: usize) -> PyResult<usize> {
        Ok(self.ledger(scope)?.ordered.len())
    }

    fn sequences(&self, scope: usize, offset: usize, size: usize) -> PyResult<Vec<Sequence>> {
        Ok(self
            .ledger(scope)?
            .ordered
            .iter()
            .skip(offset)
            .take(size)
            .map(|&p| {
                let e = &self.lines[p as usize];
                (
                    e.id,
                    e.wall,
                    e.wall + e.width(),
                    (e.cents != ABSENT).then_some(e.cents),
                    (e.balance != ABSENT).then_some(e.balance),
                    e.paying(),
                    e.unknown(),
                )
            })
            .collect())
    }

    /// 0: not closed. 1: complete proof. 2: the entire time-tied
    /// ledger must be rebuilt using the general ledger-sequence proof.
    fn check(
        &self,
        py: Python<'_>,
        spans: Vec<Span>,
        ties: usize,
        allowance: (i64, i64, i64),
    ) -> PyResult<Vec<u8>> {
        if self.phase != 3
            || ties > 8
            || [allowance.0, allowance.1, allowance.2]
                .iter()
                .any(|n| *n < 0 || *n > 7 * DAY)
        {
            return Err(invalid());
        }
        py.detach(move || {
            spans
                .into_iter()
                .map(|(id, start, end, reserved)| {
                    let scope = self.ledger(id)?;
                    if start > end {
                        return Err(invalid());
                    }
                    let Some(window) = scope.window(&self.lines, start, end) else {
                        return Ok(0);
                    };
                    let proof = chain::test(&self.lines, window, ties);
                    if proof == 0
                        || scope.missing(&self.lines, start, end, window, &reserved, allowance)
                    {
                        Ok(0)
                    } else {
                        Ok(proof)
                    }
                })
                .collect()
        })
    }
}
pub(super) fn register(m: &Bound<'_, PyModule>) -> PyResult<()> {
    m.add_class::<BalanceBook>()
}
