//! Original bank evidence, indexed once for the lifetime of one source
//! projection. Facts and candidate sets are retained separately. A new
//! effective view invalidates the computed verdicts, never the source rows.
use crate::texts::Texts;
use pyo3::exceptions::{PyMemoryError, PyValueError};
use pyo3::prelude::*;
use std::cmp::Ordering;
use std::collections::{HashMap, HashSet};

mod books;
mod impact;
mod pairs;
mod read;
mod singles;

type Role = (Vec<i64>, String, String, String, String, String);
type Key = u32;
type Pos = u32;
const ABSENT: Key = Key::MAX;
const NO_ID: i64 = i64::MIN;
const NO_TIME: i64 = i64::MIN;
const NO_MONEY: i128 = i128::MIN;
fn invalid() -> PyErr {
    PyValueError::new_err("incomplete or invalid posting projection")
}
fn memory() -> PyErr {
    PyMemoryError::new_err("bank projection exceeds addressable storage")
}
fn key(n: usize) -> PyResult<Key> {
    Key::try_from(n)
        .ok()
        .filter(|&k| k != ABSENT)
        .ok_or_else(memory)
}

type Literal = (
    String,
    String,
    String,
    String,
    String,
    String,
    Option<String>,
    Option<String>,
    Option<String>,
);
type Proof = (
    Literal,
    (u32, String, String, String, String, String, bool),
    (i128, i128, Option<i128>, Option<i64>, Option<i64>),
    (String, String, String, String),
);
type Checked = (bool, bool, String, String, Option<Proof>);
// A source page has the exact nine columns selected by bank_projection._page.
// The large JSON strings live on the pinned page only. Store interned facts
// and positions, never pointers into the source or live view.
type Original<'a> = (
    &'a str,
    i64,
    i64,
    Option<i64>,
    Option<&'a str>,
    Option<&'a str>,
    Option<&'a str>,
    Option<&'a str>,
    Option<&'a str>,
);
type Raw<'a> = (
    i64,
    Option<&'a str>,
    Option<&'a str>,
    Option<&'a str>,
    Option<&'a str>,
    Option<&'a str>,
    Option<i64>,
    Option<i64>,
    Option<i64>,
    Option<i64>,
);
type Effective<'a> = (i64, Option<&'a str>, Option<&'a str>, Option<&'a str>);
type Claim = (String, String, i64, String);
type Identity = (Key, Key, i64);
type Position = (Key, Key, Key, bool, i64);
type Movement = (Key, Key, Key, i128);

#[derive(Copy, Clone)]
struct Member {
    source: Key,
    path: Key,
    sha: Key,
    authority: bool,
    native31: bool,
}
#[derive(Copy, Clone, PartialEq, Eq, Hash, Debug, Default)]
struct Fields {
    payer: Key,
    payee: Key,
    own: Key,
    unit: Key,
    amount: Key,
    balance: Key,
    wall: Key,
    utc: Key,
    way: Key,
    card: Key,
}

#[derive(Copy, Clone, Default)]
struct Entry {
    fields: Fields,
    serial: Key,
    currency: Key,
    header: u32,
    payer: Key,
    payee: Key,
    own: Key,
    card: Key,
    direction: Key,
    signed: i128,
    amount: i128,
    balance: i128,
    wall: i64,
    utc: i64,
    financial: bool,
    context: bool,
    before: bool,
    outgoing: bool,
}

impl Entry {
    fn stamp(self) -> i64 {
        if self.utc == NO_TIME {
            self.wall
        } else {
            self.utc
        }
    }
    fn movement(self) -> Option<Movement> {
        movement(
            self.payer,
            self.payee,
            self.own,
            self.fields.unit,
            if self.financial {
                self.signed.abs()
            } else {
                self.signed
            },
        )
    }
}

fn movement(payer: Key, payee: Key, own: Key, unit: Key, amount: i128) -> Option<Movement> {
    (payer != 0
        && payee != 0
        && unit != 0
        && payer != payee
        && (payer == own || payee == own)
        && amount > 0)
        .then_some((payer, payee, unit, amount))
}

#[derive(Copy, Clone)]
struct Record {
    member: Key,
    no: i64,
    line: i64,
    flow: i64,
    accepted: bool,
    basis: bool,
    authority: bool,
    independent: bool,
    reference: Key,
    bank: Key,
    entry: Pos,
}
#[derive(Copy, Clone, Eq, PartialEq, Default)]
struct Ends {
    payer: Key,
    payee: Key,
    own: Key,
}

#[derive(Copy, Clone)]
struct Current {
    original: Ends,
    serial: Key,
    unit: Key,
    cents: i64,
    balance: i64,
    wall: i64,
    utc: i64,
    projected: Option<Ends>,
    conflict: bool,
}
impl Current {
    fn agrees(self, e: Entry) -> bool {
        let f = e.fields;
        self.serial == e.serial
            && self.original
                == (Ends {
                    payer: f.payer,
                    payee: f.payee,
                    own: f.own,
                })
            && self.unit == f.unit
            && self.cents != i64::MIN
            && i128::from(self.cents) == e.amount
            && (if self.balance == i64::MIN {
                NO_MONEY
            } else {
                i128::from(self.balance)
            }) == e.balance
            && self.wall == e.wall
            && self.utc == e.utc
    }
    fn same_payment(self, other: Self) -> bool {
        self.projected == other.projected
            && self.unit == other.unit
            && self.cents == other.cents
            && self.wall == other.wall
            && self.utc == other.utc
    }
    fn stamp(self) -> i64 {
        if self.utc == NO_TIME {
            self.wall
        } else {
            self.utc
        }
    }
}

#[derive(Clone, Copy)]
enum Finding {
    Pair {
        a: Pos,
        b: Pos,
        left: Pos,
        right: Pos,
    },
    Single {
        a: Pos,
        prior: Pos,
    },
}
struct Event {
    proof: Finding,
    ids: Vec<i64>,
    primary: i64,
}

#[derive(Clone, Copy)]
struct Answer {
    event: Option<usize>,
    reason: &'static str,
    pending: Option<(Key, Key)>,
}

#[derive(Default)]
struct View {
    token: std::sync::Arc<()>,
    paired: bool,
    checked: bool,
    by_id: HashMap<i64, Pos>,
    rows: Vec<Current>,
    answers: HashMap<i64, Answer>,
    events: Vec<Event>,
    excluded: HashSet<i64>,
    // All posted and legacy movements, independent of which reference is wanted.
    cross: HashMap<Movement, u8>,
}

#[pyclass(module = "app._native")]
pub(super) struct Journal {
    words: Texts,
    members: Vec<Member>,
    rows: Vec<Record>,
    entries: Vec<Entry>,
    scopes: HashSet<Key>,
    tiers: Vec<Key>,
    unlocated: HashSet<Key>,
    candidates: Vec<Pos>,
    todo: HashSet<Pos>,
    eligible: HashSet<Key>,
    // First primary-reference position and any other use of its namespace.
    direct: HashSet<Key>,
    column_claims: Vec<(Pos, Key)>,
    // For a few unsupported declarations re-read just their physical
    // rows. Dense or adversarial exceptions require the entire source.
    incomplete: HashMap<Key, Option<Vec<i64>>>,
    first: HashMap<Key, Identity>,
    reused: HashSet<Key>,
    chronology: books::Books,
    view: View,
    sealed: bool,
    projected: bool,
}

fn optional(words: &mut Texts, value: Option<&str>) -> PyResult<Key> {
    match value {
        None => Ok(ABSENT),
        Some(text) => words.intern(text),
    }
}
fn number(v: Option<i64>) -> i64 {
    v.unwrap_or(NO_ID)
}

impl Journal {
    fn text(&self, k: Key) -> &str {
        self.words.get(k)
    }
    fn maybe(&self, k: Key) -> Option<&str> {
        (k != ABSENT).then(|| self.text(k))
    }
    fn record(&self, id: Pos) -> &Record {
        &self.rows[id as usize]
    }
    fn member(&self, r: &Record) -> &Member {
        &self.members[r.member as usize]
    }
    fn entry(&self, r: &Record) -> Option<&Entry> {
        self.entries.get(r.entry as usize)
    }
    fn live(&self, id: i64) -> Option<&Current> {
        self.view
            .by_id
            .get(&id)
            .map(|&pos| &self.view.rows[pos as usize])
    }
    fn effective(&self, id: i64) -> Option<&Current> {
        self.live(id).filter(|f| f.projected.is_some())
    }
    fn identity(&self, r: &Record) -> Identity {
        let member = self.member(r);
        (
            if self.direct.contains(&member.sha) {
                ABSENT
            } else {
                member.path
            },
            member.sha,
            r.line,
        )
    }
    fn position(&self, r: &Record) -> Position {
        let (path, sha, line) = self.identity(r);
        let e = self.entry(r);
        let posting = r.flow != NO_ID && e.is_some_and(|v| v.financial);
        (
            path,
            sha,
            e.map_or(ABSENT, |v| v.header),
            posting,
            if posting { r.flow } else { line },
        )
    }
    fn accepted(&self, r: &Record) -> bool {
        r.authority
            && r.accepted
            && !r.independent
            && r.basis
            && self.effective(r.flow).is_some()
            && self
                .entry(r)
                .is_some_and(|e| e.financial && e.serial == r.reference)
    }
    fn compare(&self, a: &Record, b: &Record) -> Ordering {
        self.tiers[a.member as usize]
            .cmp(&self.tiers[b.member as usize])
            .then_with(|| a.line.cmp(&b.line))
    }
    fn store(&mut self, pos: Pos, values: Checked) -> PyResult<()> {
        let (authority, independent, reference, bank, fields) = values;
        let r = &mut self.rows[pos as usize];
        if authority && !self.members[r.member as usize].authority {
            return Err(invalid());
        }
        r.authority = authority;
        r.independent = independent;
        r.reference = self.words.intern(&reference)?;
        r.bank = self.words.intern(&bank)?;
        if r.authority && r.reference != 0 {
            self.eligible.insert(r.reference);
        }
        if let Some((row, meta, amounts, normalized)) = fields {
            let (serial, payer, payee, own, unit, amount, balance, wall, utc) = row;
            let (header, currency, card, direction, way, kind, before) = meta;
            let words = &mut self.words;
            let fields = Fields {
                payer: words.intern(&payer)?,
                payee: words.intern(&payee)?,
                own: words.intern(&own)?,
                unit: words.intern(&unit)?,
                amount: words.intern(&amount)?,
                balance: optional(words, balance.as_deref())?,
                wall: optional(words, wall.as_deref())?,
                utc: optional(words, utc.as_deref())?,
                way: words.intern(&way)?,
                card: words.intern(&card)?,
            };
            let (signed, amount, balance, wall, utc) = amounts;
            if header == 0 || signed == NO_MONEY || amount == NO_MONEY || balance == Some(NO_MONEY)
            {
                return Err(invalid());
            }
            let value = Entry {
                fields,
                serial: words.intern(&serial)?,
                currency: words.intern(&currency)?,
                header,
                payer: words.intern(&normalized.0)?,
                payee: words.intern(&normalized.1)?,
                own: words.intern(&normalized.2)?,
                card: words.intern(&normalized.3)?,
                direction: words.intern(&direction)?,
                signed,
                amount,
                balance: balance.unwrap_or(NO_MONEY),
                wall: number(wall),
                utc: number(utc),
                financial: kind == "financial",
                context: kind == "context",
                before,
                outgoing: way == "out",
            };
            r.entry = key(self.entries.len())?;
            self.entries.try_reserve(1).map_err(|_| memory())?;
            self.entries.push(value);
        } else if self.scopes.remove(&pos) {
            self.unlocated.insert(r.member);
        }
        Ok(())
    }
    fn claim(&mut self, reference: Key, physical: Identity) {
        if self.reused.contains(&reference) {
            return;
        }
        let before = self.first.entry(reference).or_insert(physical);
        if *before != physical {
            self.reused.insert(reference);
            self.first.remove(&reference);
        }
    }
}

#[pymethods]
impl Journal {
    #[new]
    fn new() -> PyResult<Self> {
        let mut words = Texts::default();
        words.intern("")?;
        Ok(Self {
            words,
            members: Vec::new(),
            rows: Vec::new(),
            entries: Vec::new(),
            candidates: Vec::new(),
            tiers: Vec::new(),
            scopes: HashSet::new(),
            unlocated: HashSet::new(),
            todo: HashSet::new(),
            eligible: HashSet::new(),
            direct: HashSet::new(),
            column_claims: Vec::new(),
            incomplete: HashMap::new(),
            first: HashMap::new(),
            reused: HashSet::new(),
            chronology: books::Books::default(),
            view: View::default(),
            sealed: false,
            projected: false,
        })
    }

    fn register(
        &mut self,
        source: &str,
        path: &str,
        digest: &str,
        authority: bool,
        native31: bool,
        direct: bool,
    ) -> PyResult<Key> {
        if self.sealed {
            return Err(invalid());
        }
        let index = key(self.members.len())?;
        let member = Member {
            source: self.words.intern(source)?,
            path: self.words.intern(path)?,
            sha: self.words.intern(digest)?,
            authority,
            native31,
        };
        if direct {
            self.direct.insert(member.sha);
        }
        self.members.push(member);
        Ok(index)
    }

    fn ingest(
        &mut self,
        py: Python<'_>,
        rows: &Bound<'_, PyAny>,
        members: HashMap<String, Key>,
    ) -> PyResult<Vec<(Pos, usize)>> {
        if self.sealed {
            return Err(invalid());
        }
        let page = crate::page::pin(rows)?;
        let rows = crate::page::read::<Original<'_>>(&page)?;
        py.detach(move || {
            let mut check = vec![];
            self.rows.try_reserve(rows.len()).map_err(|_| memory())?;
            for (i, (path, no, line, flow, status, source, pair, kind, fields)) in
                rows.into_iter().enumerate()
            {
                let member = *members.get(path).ok_or_else(invalid)?;
                let current = *self.members.get(member as usize).ok_or_else(invalid)?;
                let accepted = matches!(status, Some("imported" | "duplicate"));
                let held = status == Some("unresolved");
                let basis = kind == Some("source_transaction_id");
                let pos = key(self.rows.len())?;
                self.rows.push(Record {
                    member,
                    no,
                    line,
                    flow: number(flow),
                    accepted,
                    basis,
                    authority: false,
                    independent: false,
                    reference: 0,
                    bank: 0,
                    entry: ABSENT,
                });
                if held {
                    self.scopes.insert(pos);
                }
                if let Some(values) =
                    source.and_then(|s| read::ordinary(s, pair, current.authority, basis))
                {
                    self.store(pos, values)?;
                } else if source.is_none() && pair.is_none() {
                    self.store(pos, (false, false, String::new(), String::new(), None))?;
                } else {
                    check.push((pos, i));
                    self.todo.insert(pos);
                }
                if let Some(encoded) = fields {
                    if let Some(claims) = read::primary_columns(encoded) {
                        for reference in claims {
                            let k = self.words.intern(&reference)?;
                            // This same source position will already be
                            // counted if its posting enters the competition.
                            if self.record(pos).reference != k {
                                self.column_claims.push((pos, k));
                            }
                        }
                    } else {
                        let fallback = self
                            .incomplete
                            .entry(current.source)
                            .or_insert_with(|| Some(vec![]));
                        if let Some(keys) = fallback {
                            if keys.len() < 4096 {
                                keys.try_reserve(1).map_err(|_| memory())?;
                                keys.push(no);
                            } else {
                                *fallback = None;
                            }
                        }
                    }
                }
            }
            Ok(check)
        })
    }
    fn admit(&mut self, rows: Vec<(Pos, Checked)>) -> PyResult<()> {
        if self.sealed {
            return Err(invalid());
        }
        for (pos, values) in rows {
            if !self.todo.remove(&pos) {
                return Err(invalid());
            }
            self.store(pos, values)?;
        }
        Ok(())
    }
    fn finish(&mut self, py: Python<'_>) -> PyResult<usize> {
        if self.sealed || !self.todo.is_empty() {
            return Err(invalid());
        }
        py.detach(|| {
            self.scopes = HashSet::new();
            let mut order: Vec<_> = (0..self.members.len()).collect();
            order.sort_unstable_by_key(|&i| {
                let m = self.members[i];
                (self.text(m.source), self.text(m.path))
            });
            self.tiers = vec![0; order.len()];
            for (rank, i) in order.into_iter().enumerate() {
                self.tiers[i] = rank as Key;
            }
            self.candidates = (0..self.rows.len() as Pos)
                .filter(|&p| self.eligible.contains(&self.record(p).reference))
                .collect();
            self.eligible = HashSet::new();
            for i in 0..self.candidates.len() {
                let r = *self.record(self.candidates[i]);
                self.claim(r.reference, self.identity(&r));
            }
            for (p, k) in std::mem::take(&mut self.column_claims) {
                if self.first.contains_key(&k) {
                    self.claim(k, self.identity(self.record(p)));
                }
            }
            if !self.candidates.is_empty() {
                self.chronology = books::build(self)?;
            }
            self.sealed = true;
            Ok(self.candidates.len())
        })
    }

    /// Source ledgers for which the complete primary-claim stream was
    /// present in the input. All other ledgers must still be read.
    fn complete_sources(&self) -> PyResult<Vec<String>> {
        if !self.sealed {
            return Err(invalid());
        }
        let sources: HashSet<_> = self.members.iter().map(|m| m.source).collect();
        Ok(sources
            .iter()
            .filter(|k| !self.incomplete.contains_key(k))
            .map(|&k| self.text(k).to_owned())
            .collect())
    }

    fn remaining_columns(&self) -> PyResult<Vec<(String, Vec<i64>)>> {
        if !self.sealed {
            return Err(invalid());
        }
        Ok(self
            .incomplete
            .iter()
            .filter_map(|(&source, keys)| Some((self.text(source).to_owned(), keys.clone()?)))
            .collect())
    }

    fn claims(&mut self, claims: Vec<Claim>) -> PyResult<()> {
        if !self.sealed {
            return Err(invalid());
        }
        for (path, sha, line, reference) in claims {
            let Some(r) = self.words.id(&reference) else {
                continue;
            };
            if !self.first.contains_key(&r) {
                continue;
            }
            let digest = self.words.intern(&sha)?;
            let name = if self.direct.contains(&digest) {
                ABSENT
            } else {
                self.words.intern(&path)?
            };
            self.claim(r, (name, digest, line));
        }
        Ok(())
    }

    fn begin(&mut self, excluded: Vec<i64>) -> PyResult<()> {
        if !self.sealed {
            return Err(invalid());
        }
        self.projected = false;
        self.view = View::default();
        self.view.excluded = excluded.into_iter().collect();
        Ok(())
    }
    fn current(&mut self, py: Python<'_>, rows: &Bound<'_, PyAny>) -> PyResult<()> {
        if !self.sealed || self.projected {
            return Err(invalid());
        }
        let page = crate::page::pin(rows)?;
        let rows = crate::page::read::<Raw<'_>>(&page)?;
        py.detach(move || {
            self.view
                .rows
                .try_reserve(rows.len())
                .map_err(|_| memory())?;
            self.view
                .by_id
                .try_reserve(rows.len())
                .map_err(|_| memory())?;
            for (id, serial, p, q, own, curr, amount, balance, wall, utc) in rows {
                let ends = Ends {
                    payer: optional(&mut self.words, p)?,
                    payee: optional(&mut self.words, q)?,
                    own: optional(&mut self.words, own)?,
                };
                if id == NO_ID
                    || self
                        .view
                        .by_id
                        .insert(id, key(self.view.rows.len())?)
                        .is_some()
                {
                    return Err(invalid());
                }
                self.view.rows.push(Current {
                    original: ends,
                    serial: optional(&mut self.words, serial)?,
                    unit: optional(&mut self.words, curr)?,
                    cents: number(amount),
                    balance: number(balance),
                    wall: number(wall),
                    utc: number(utc),
                    projected: None,
                    conflict: false,
                });
            }
            Ok(())
        })
    }

    fn set_effective(&mut self, py: Python<'_>, rows: &Bound<'_, PyAny>) -> PyResult<()> {
        if !self.sealed || self.projected {
            return Err(invalid());
        }
        let page = crate::page::pin(rows)?;
        let rows = crate::page::read::<Effective<'_>>(&page)?;
        py.detach(move || {
            for (id, p, q, own) in rows {
                let Some(&pos) = self.view.by_id.get(&id) else {
                    return Err(invalid());
                };
                let live = &mut self.view.rows[pos as usize];
                if live.projected.is_some() {
                    return Err(invalid());
                }
                live.projected = Some(Ends {
                    payer: optional(&mut self.words, p)?,
                    payee: optional(&mut self.words, q)?,
                    own: optional(&mut self.words, own)?,
                });
            }
            Ok(())
        })
    }

    fn conflicts(&mut self, ids: Vec<i64>) -> PyResult<()> {
        if !self.sealed || self.projected {
            return Err(invalid());
        }
        for id in ids {
            if let Some(&p) = self.view.by_id.get(&id) {
                self.view.rows[p as usize].conflict = true;
            }
        }
        Ok(())
    }

    fn unbacked(&self, ids: Vec<i64>) -> Vec<usize> {
        ids.iter()
            .enumerate()
            .filter_map(|(i, id)| (!self.chronology.backed.contains(id)).then_some(i))
            .collect()
    }

    fn single_requests(&mut self, py: Python<'_>) -> PyResult<singles::Requests> {
        if !self.sealed || self.projected || self.view.paired {
            return Err(invalid());
        }
        py.detach(|| {
            self.pair_pass(false)?;
            self.view.paired = true;
            self.requests()
        })
    }

    fn known_cross(&mut self, py: Python<'_>, wanted: &singles::Requests) -> PyResult<()> {
        if !self.view.paired || self.projected || self.view.checked || !wanted.applies(&self.view) {
            return Err(invalid());
        }
        py.detach(|| self.known_movements(wanted));
        self.view.checked = true;
        Ok(())
    }

    fn legacy(
        &mut self,
        wanted: &singles::Requests,
        rows: Vec<(i64, String, String, String)>,
    ) -> PyResult<()> {
        if !self.sealed || self.projected || !self.view.checked || !wanted.applies(&self.view) {
            return Err(invalid());
        }
        for (id, p, q, own) in rows {
            self.legacy_movement(wanted, id, &p, &q, &own)?;
        }
        Ok(())
    }

    fn project(&mut self, py: Python<'_>, roles: bool) -> PyResult<(usize, usize, usize)> {
        if !self.sealed || self.projected {
            return Err(invalid());
        }
        py.detach(|| {
            if roles && !self.view.paired {
                self.pair_pass(true)?;
            } else if !roles && self.view.checked {
                self.single_pass()?;
            } else {
                return Err(invalid());
            }
            self.projected = true;
            let confirmed = self
                .view
                .answers
                .values()
                .filter(|v| v.event.is_some())
                .count();
            Ok((self.view.events.len(), self.view.answers.len(), confirmed))
        })
    }

    fn roles(&self, offset: usize, size: usize) -> PyResult<Vec<Role>> {
        if !self.projected {
            return Err(invalid());
        }
        let mut data = Vec::new();
        for event in self.view.events.iter().skip(offset).take(size) {
            if let Finding::Pair { a, b, .. } = event.proof {
                let r = self.record(a);
                let m = self.member(r);
                data.push((
                    event.ids.clone(),
                    self.text(m.source).into(),
                    self.text(m.path).into(),
                    self.text(r.bank).into(),
                    self.text(self.entry(r).unwrap().fields.own).into(),
                    self.text(self.entry(self.record(b)).unwrap().fields.own)
                        .into(),
                ));
            }
        }
        Ok(data)
    }

    fn overview(&self, interests: Vec<i64>) -> PyResult<(usize, usize, Vec<i64>, Vec<i64>)> {
        if !self.projected {
            return Err(invalid());
        }
        let interest: HashSet<_> = interests.into_iter().collect();
        let mut active = HashSet::new();
        let mut inactive = HashSet::new();
        let mut missing = 0;
        for &p in &self.candidates {
            let id = self.record(p).flow;
            if id == NO_ID {
                missing += 1;
            } else if self.effective(id).is_none() {
                inactive.insert(id);
            } else if interest.contains(&id) {
                active.insert(id);
            }
        }
        Ok((
            self.candidates.len(),
            missing,
            active.into_iter().collect(),
            inactive.into_iter().collect(),
        ))
    }

    /// Take the verdicts out of the live view. This tiny result outlives
    /// both current and original books, which can now be released before
    /// writing any event rows. Only pending groups need source words.
    fn take_members(&mut self, py: Python<'_>) -> PyResult<PostingMembers> {
        if !self.projected {
            return Err(invalid());
        }
        py.detach(|| {
            let mut view = std::mem::take(&mut self.view);
            self.projected = false;
            let answers = std::mem::take(&mut view.answers);
            drop(view);
            let mut rows = Vec::new();
            rows.try_reserve_exact(answers.len())
                .map_err(|_| memory())?;
            let mut words = Texts::default();
            for (id, mut value) in answers {
                if let Some((bank, reference)) = value.pending {
                    value.pending = Some((
                        optional(&mut words, self.maybe(bank))?,
                        words.intern(self.text(reference))?,
                    ));
                }
                rows.push((id, value));
            }
            // Storage order has no financial meaning. The immutable audit
            // protocol reads the persisted table in decimal-text ID order.
            rows.sort_unstable_by_key(|r| r.0);
            Ok(PostingMembers { rows, words })
        })
    }

    fn events(&self, offset: usize, size: usize) -> PyResult<Vec<ProofOutput>> {
        if !self.projected {
            return Err(invalid());
        }
        let mut results = vec![];
        for event in self.view.events.iter().skip(offset).take(size) {
            let live = self.effective(event.primary).ok_or_else(invalid)?;
            let f = live.projected.ok_or_else(invalid)?;
            let (slot, left, other) = match event.proof {
                Finding::Single { a, prior } => (a, prior, None),
                Finding::Pair { a, b, left, right } => (a, left, Some((b, right))),
            };
            let r = self.record(slot);
            let m = self.member(r);
            let e = self.entry(r).ok_or_else(invalid)?;
            let t = |k| self.text(k).to_owned();
            let mut sides = vec![];
            for (index, prior) in std::iter::once((slot, left)).chain(other) {
                let row = self.record(index);
                let before = self.record(prior);
                let value = self.entry(row).ok_or_else(invalid)?;
                let prev = self.entry(before).ok_or_else(invalid)?;
                sides.push((
                    row.line,
                    t(value.fields.own),
                    t(value.direction),
                    value.signed.abs(),
                    t(prev.fields.balance),
                    t(value.fields.balance),
                    value
                        .balance
                        .checked_sub(prev.balance)
                        .ok_or_else(invalid)?,
                    before.line,
                ));
            }
            results.push((
                event.ids.clone(),
                (
                    t(f.payer),
                    t(f.payee),
                    t(live.unit),
                    live.cents,
                    live.stamp(),
                ),
                (
                    t(m.source),
                    t(m.path),
                    t(m.sha),
                    e.header,
                    t(r.reference),
                    t(r.bank),
                    self.direct.contains(&m.sha),
                ),
                (
                    t(e.fields.card),
                    t(e.currency),
                    self.maybe(e.fields.wall).map(str::to_owned),
                    self.maybe(e.fields.utc).map(str::to_owned),
                ),
                sides,
            ));
        }
        Ok(results)
    }

    fn competition<'py>(&self, py: Python<'py>) -> PyResult<Bound<'py, pyo3::types::PyBytes>> {
        if !self.sealed {
            return Err(invalid());
        }
        let index = py.detach(|| self.impact_index())?;
        Ok(pyo3::types::PyBytes::new(py, &index))
    }

    fn release_view(&mut self) {
        self.view = View::default();
        self.projected = false;
    }
}

#[pyclass(module = "app._native", frozen)]
struct PostingMembers {
    rows: Vec<(i64, Answer)>,
    words: Texts,
}

type Verdict = (
    i64,
    Option<usize>,
    &'static str,
    Option<(Option<String>, String)>,
);

#[pymethods]
impl PostingMembers {
    fn members(&self, offset: usize, size: usize) -> Vec<Verdict> {
        self.rows
            .iter()
            .skip(offset)
            .take(size)
            .map(|&(id, value)| {
                (
                    id,
                    value.event,
                    value.reason,
                    value.pending.map(|(k, v)| {
                        (
                            (k != ABSENT).then(|| self.words.get(k).to_owned()),
                            self.words.get(v).to_owned(),
                        )
                    }),
                )
            })
            .collect()
    }
}

type ProofOutput = (
    Vec<i64>,
    (String, String, String, i64, i64),
    (String, String, String, u32, String, String, bool),
    (String, String, Option<String>, Option<String>),
    Vec<(i64, String, String, i128, String, String, i128, i64)>,
);

pub(super) fn register(m: &Bound<'_, PyModule>) -> PyResult<()> {
    impact::register(m)?;
    m.add_class::<Journal>()
}
