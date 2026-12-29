//! Which credits can ever start an automatic step between main accounts.
//! This is a superset for adjudication. It never certifies chronology,
//! ownership, a counterpart, or the movement of a cent.
mod amounts;
mod navigation;
use crate::texts::Texts;
use pyo3::exceptions::{PyMemoryError, PyValueError};
use pyo3::prelude::*;
use std::collections::{HashMap, HashSet};

const MINUTE: i64 = 60_000_000;
const DAY: i64 = 1_440 * MINUTE;
const OUTSIDE: u32 = u32::MAX;

type Input = (
    i64,
    Option<String>,
    Option<String>,
    Option<String>,
    Option<String>,
    Option<i64>,
    Option<i64>,
    Option<i64>,
    Option<i64>,
);

fn full() -> PyErr {
    PyMemoryError::new_err("trace index exhausted")
}

fn append<T>(items: &mut Vec<T>, item: T) -> PyResult<()> {
    items.try_reserve(1).map_err(|_| full())?;
    items.push(item);
    Ok(())
}

fn day(at: i64) -> i64 {
    at.saturating_sub(at.rem_euclid(DAY))
}

fn bounds(at: i64) -> (i64, i64) {
    let width = if day(at) == at { DAY } else { MINUTE };
    let low = at.saturating_sub(at.rem_euclid(width));
    (low, low.saturating_add(width - 1))
}

#[derive(Default)]
struct Currency {
    amounts: amounts::Amounts,
    // SQL's coalesced instant, not the spelling kept in the source.
    inflows: Vec<(i64, i64)>,
    to_main: Vec<i64>,
}

impl Currency {
    fn possible(&self, at: i64, key: i64) -> bool {
        let (low, high) = bounds(at);
        let midnight = day(at);
        // A record stored at midnight might be anywhere in that day.
        let first = self.to_main.partition_point(|&t| t < midnight);
        if self.to_main.get(first) == Some(&midnight) {
            return true;
        }
        let Some(&payment) = self.to_main.get(self.to_main.partition_point(|&t| t < low)) else {
            return false;
        };
        // The first *other* credit strictly past the question's own
        // minute/day closes the window only at its upper precision bound.
        let after = self.inflows.partition_point(|&(t, _)| t <= high);
        self.inflows[after..]
            .iter()
            .find(|&&(_, id)| id != key)
            .is_none_or(|&(t, _)| payment <= bounds(t).1)
    }
}

struct Credit {
    at: i64,
    id: i64,
    currency: u32,
    written: bool,
    own_amount: Option<i64>,
}

#[derive(Default)]
struct Ledger {
    units: HashMap<u32, Currency>,
    // Rows of the same ledger, across all currencies, ordered by the
    // question's source clock. Only written rows can precede a payment.
    receipts: Vec<Credit>,
    payments: Vec<(i64, i64)>,
}

impl Ledger {
    fn seal(&mut self) {
        for window in self.units.values_mut() {
            window.amounts.seal();
            window.inflows.sort_unstable();
            window.to_main.sort_unstable();
        }
        self.receipts.sort_unstable_by_key(|r| (r.at, r.id));
    }

    fn questions(&self, targets: Option<&HashSet<i64>>, out: &mut Vec<i64>) -> PyResult<()> {
        let hit = |id| targets.is_none_or(|ids| ids.contains(&id));
        // Union the intervals of possible last inflows. Even a million
        // payments on one undifferentiated day cost no quadratic walk.
        let mut ranges = Vec::new();
        if targets.is_some() && !self.payments.is_empty() && !self.receipts.is_empty() {
            ranges
                .try_reserve_exact(self.receipts.len())
                .map_err(|_| full())?;
            ranges.resize(self.receipts.len(), 0);
            // A row with a source spelling but no stored wall time can
            // itself be an anchor. It cannot stop the backwards search.
            let mut written = Vec::new();
            written
                .try_reserve_exact(self.receipts.len())
                .map_err(|_| full())?;
            written.extend(self.receipts.iter().filter(|r| r.written).map(|r| r.at));
            for &(at, id) in &self.payments {
                if !hit(id) {
                    continue;
                }
                let (low, high) = bounds(at);
                let end = self.receipts.partition_point(|r| r.at <= high);
                if end == 0 {
                    continue;
                }
                let mut before = written.partition_point(|&t| t < low);
                if before > 0 && written[before - 1] == day(at) {
                    before = written.partition_point(|&t| t < day(at));
                }
                let start = if before == 0 {
                    0
                } else {
                    let first_day = day(written[before - 1]);
                    self.receipts.partition_point(|r| r.at < first_day)
                };
                ranges[start] = ranges[start].max(end);
            }
        }
        let mut until = 0;
        for (i, r) in self.receipts.iter().enumerate() {
            until = until.max(ranges.get(i).copied().unwrap_or(0));
            if (hit(r.id) || (r.written && i < until))
                && self
                    .units
                    .get(&r.currency)
                    .is_some_and(|w| w.possible(r.at, r.id))
            {
                append(out, r.id)?;
            }
        }
        Ok(())
    }
}

#[pyclass(module = "app._native")]
struct TraceWindows {
    mains: HashMap<String, u32>,
    ledgers: Vec<Ledger>,
    currencies: Texts,
    touched: Vec<(i64, u32, u32)>,
    members: Vec<(i64, i64)>,
    selected: HashSet<i64>,
    links: amounts::Links,
    navigation: Option<navigation::Navigation>,
    sealed: bool,
}

fn invalid() -> PyErr {
    PyValueError::new_err("invalid trace window phase or main account")
}

#[pymethods]
impl TraceWindows {
    #[new]
    fn new(accounts: Vec<String>) -> PyResult<Self> {
        if accounts.len() >= OUTSIDE as usize {
            return Err(full());
        }
        let count = accounts.len();
        let mut mains = HashMap::new();
        mains.try_reserve(count).map_err(|_| full())?;
        for (n, account) in accounts.into_iter().enumerate() {
            if mains.insert(account, n as u32).is_some() {
                return Err(invalid());
            }
        }
        let mut ledgers = Vec::new();
        ledgers.try_reserve_exact(count).map_err(|_| full())?;
        ledgers.resize_with(count, Default::default);
        Ok(Self {
            mains,
            ledgers,
            currencies: Texts::default(),
            touched: Vec::new(),
            members: Vec::new(),
            selected: HashSet::new(),
            links: amounts::Links::default(),
            navigation: None,
            sealed: false,
        })
    }

    fn navigate(&mut self, unknown: Vec<i64>) -> PyResult<()> {
        if self.sealed || !self.touched.is_empty() || self.navigation.is_some() {
            return Err(invalid());
        }
        self.navigation = Some(navigation::Navigation::begin(unknown));
        Ok(())
    }

    fn coarse(&self) -> Option<Vec<i64>> {
        self.navigation.as_ref()?.coarse()
    }

    fn mixed(
        &self,
        account: &str,
        utc: bool,
        low: Option<i64>,
        high: Option<i64>,
    ) -> PyResult<bool> {
        if !self.sealed {
            return Err(invalid());
        }
        let owner = *self.mains.get(account).ok_or_else(invalid)?;
        Ok(self
            .navigation
            .as_ref()
            .ok_or_else(invalid)?
            .mixed(owner, utc, low, high))
    }

    fn records(
        &self,
        account: &str,
        anchor: i64,
        currency: &str,
        mode: u8,
        other_currency: bool,
        slice: navigation::Slice,
    ) -> PyResult<Vec<navigation::Posting>> {
        if !self.sealed || mode > 2 {
            return Err(invalid());
        }
        let owner = *self.mains.get(account).ok_or_else(invalid)?;
        self.navigation.as_ref().ok_or_else(invalid)?.entries(
            owner,
            account,
            anchor,
            &self.currencies,
            currency,
            &self.links,
            mode,
            other_currency,
            slice,
        )
    }

    fn opponents(
        &self,
        account: &str,
        currency: &str,
        interval: (Option<i64>, Option<i64>),
        amount: Option<i64>,
        shown: Vec<i64>,
    ) -> PyResult<Vec<navigation::Other>> {
        if !self.sealed {
            return Err(invalid());
        }
        let owner = *self.mains.get(account).ok_or_else(invalid)?;
        self.navigation.as_ref().ok_or_else(invalid)?.opposing(
            owner,
            self.currencies.id(currency),
            interval,
            amount,
            &shown,
        )
    }

    fn extend(&mut self, py: Python<'_>, rows: Vec<Input>) -> PyResult<()> {
        if self.sealed {
            return Err(invalid());
        }
        py.detach(move || {
            for (id, payer, payee, owner, unit, wall, utc, amount, spelling) in rows {
                let index = |account: Option<&str>| {
                    account
                        .and_then(|s| self.mains.get(s))
                        .copied()
                        .unwrap_or(OUTSIDE)
                };
                let p = index(payer.as_deref());
                let q = index(payee.as_deref());
                let own = index(owner.as_deref());
                if p == OUTSIDE && q == OUTSIDE && (own == OUTSIDE || self.navigation.is_none()) {
                    continue;
                }
                let unit = unit
                    .as_deref()
                    .map(|s| self.currencies.intern(s))
                    .transpose()?
                    .unwrap_or(OUTSIDE);
                let blank = owner.as_deref().is_none_or(str::is_empty);
                if let Some(nav) = &mut self.navigation {
                    nav.push(navigation::Input {
                        id,
                        ends: (p, q, own),
                        payer: payer.as_deref(),
                        payee: payee.as_deref(),
                        blank,
                        unit,
                        wall,
                        utc,
                        cents: amount,
                    })?;
                }
                if p == OUTSIDE && q == OUTSIDE {
                    continue;
                }
                // A folded mate may name a main without being admissible itself.
                append(&mut self.touched, (id, p, q))?;
                if p == q {
                    continue;
                }
                let clock = utc.or(wall);
                let anchor = utc.or(spelling).or(wall);
                if let Some(t) = clock {
                    if p != OUTSIDE && owner == payer && !blank {
                        let amounts = &mut self.ledgers[p as usize]
                            .units
                            .entry(unit)
                            .or_default()
                            .amounts;
                        append(&mut amounts.outgoing, (t, amount.unwrap_or(0)))?;
                    }
                    if q != OUTSIDE && owner == payee && !blank {
                        let amounts = &mut self.ledgers[q as usize]
                            .units
                            .entry(unit)
                            .or_default()
                            .amounts;
                        append(&mut amounts.incoming, (t, id))?;
                    }
                }
                if q == OUTSIDE {
                    continue;
                }
                if blank || owner == payee {
                    let ledger = &mut self.ledgers[q as usize];
                    if let Some(t) = clock {
                        append(&mut ledger.units.entry(unit).or_default().inflows, (t, id))?;
                    }
                    if let Some(at) = anchor {
                        append(
                            &mut ledger.receipts,
                            Credit {
                                at,
                                id,
                                currency: unit,
                                written: wall.is_some(),
                                own_amount: amount.filter(|_| !blank),
                            },
                        )?;
                    }
                }
                if p != OUTSIDE {
                    let ledger = &mut self.ledgers[p as usize];
                    if let Some(at) = anchor {
                        append(&mut ledger.payments, (at, id))?;
                    }
                    if let Some(t) = clock.filter(|_| blank || owner == payer) {
                        append(&mut ledger.units.entry(unit).or_default().to_main, t)?;
                    }
                }
            }
            Ok(())
        })
    }

    fn folds(&mut self, members: Vec<(i64, i64)>) -> PyResult<()> {
        if self.sealed {
            return Err(invalid());
        }
        self.members
            .try_reserve(members.len())
            .map_err(|_| full())?;
        self.members.extend(members);
        Ok(())
    }

    fn proofs(&mut self, events: bool, links: Vec<(i64, i64)>) -> PyResult<()> {
        if self.sealed {
            return Err(invalid());
        }
        let groups = if events {
            &mut self.links.events
        } else {
            &mut self.links.same
        };
        groups.try_reserve(links.len()).map_err(|_| full())?;
        for (id, group) in links {
            if groups.insert(id, group).is_some_and(|old| old != group) {
                return Err(invalid());
            }
        }
        Ok(())
    }

    fn impossible(&self, py: Python<'_>, ids: Vec<i64>, limit: usize) -> PyResult<Vec<i64>> {
        if !self.sealed {
            return Err(invalid());
        }
        py.detach(move || {
            let wanted: HashSet<_> = ids.into_iter().collect();
            let mut result = Vec::new();
            for ledger in &self.ledgers {
                for row in &ledger.receipts {
                    if wanted.contains(&row.id)
                        && ledger.units.get(&row.currency).is_some_and(|window| {
                            window.amounts.impossible(row, &self.links, limit)
                        })
                    {
                        append(&mut result, row.id)?;
                    }
                }
            }
            Ok(result)
        })
    }

    fn seal(&mut self, py: Python<'_>) -> PyResult<()> {
        if self.sealed {
            return Err(invalid());
        }
        py.detach(|| {
            for ledger in &mut self.ledgers {
                ledger.seal();
            }
            if let Some(nav) = &mut self.navigation {
                nav.seal(&self.members, &self.links)?;
            }
            self.sealed = true;
            Ok(())
        })
    }

    fn include(&mut self, rows: Vec<(i64,)>) -> PyResult<()> {
        if !self.sealed {
            return Err(invalid());
        }
        self.selected.try_reserve(rows.len()).map_err(|_| full())?;
        self.selected.extend(rows.into_iter().map(|(id,)| id));
        Ok(())
    }

    fn questions(&mut self, py: Python<'_>, named: Vec<String>) -> PyResult<Vec<i64>> {
        if !self.sealed {
            return Err(invalid());
        }
        py.detach(move || {
            let mut selection = std::mem::take(&mut self.selected);
            let mut wanted = vec![false; self.mains.len()];
            for name in named {
                wanted[*self.mains.get(&name).ok_or_else(invalid)? as usize] = true;
            }
            let all = wanted.iter().all(|&v| v);
            if !all {
                if wanted.iter().any(|&v| v) {
                    let hit = |m: u32| m != OUTSIDE && wanted[m as usize];
                    for &(id, p, q) in &self.touched {
                        if hit(p) || hit(q) {
                            selection.try_reserve(1).map_err(|_| full())?;
                            selection.insert(id);
                        }
                    }
                }
                let mut groups = HashSet::new();
                groups
                    .try_reserve(self.members.len().min(selection.len()))
                    .map_err(|_| full())?;
                for &(id, group) in &self.members {
                    if selection.contains(&id) {
                        groups.insert(group);
                    }
                }
                for &(id, group) in &self.members {
                    if groups.contains(&group) {
                        selection.try_reserve(1).map_err(|_| full())?;
                        selection.insert(id);
                    }
                }
            }
            let mut out = Vec::new();
            for ledger in &self.ledgers {
                ledger.questions((!all).then_some(&selection), &mut out)?;
            }
            Ok(out)
        })
    }
}

pub(super) fn register(m: &Bound<'_, PyModule>) -> PyResult<()> {
    m.add_class::<TraceWindows>()
}
