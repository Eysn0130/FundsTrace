//! Exact range reader for a new automatic step on its own ledger.
//! A source time is never treated as proof of a position. All rows on
//! every currency and opposing ledger enter before any window is read.
use super::{amounts::Links, append, full, invalid, Texts, DAY, MINUTE, OUTSIDE};
use pyo3::prelude::*;
use std::collections::{HashMap, HashSet};
const NONE: i64 = i64::MIN;

#[derive(Clone, Copy)]
struct Event {
    at: i64,
    id: i64,
    cents: i64,
    unit: u32,
    payer: u32,
    payee: u32,
    utc: bool,
    written: bool,
}

#[derive(Default)]
struct Ledger {
    own: Vec<Event>,
    opposing: Vec<Event>,
    unsettled: Vec<Event>,
    // Every own entry, *even when neither end currently names the
    // account*, and a bare row on which the account is an end.
    bridge: Vec<i64>,
    mixed: [Vec<i64>; 2],
}

pub(super) type Posting = (
    i64,
    i64,
    bool,
    Option<i64>,
    Option<String>,
    Option<String>,
    Option<String>,
);
pub(super) type Other = (i64, Option<i64>, bool);
pub(super) type Slice = (Option<i64>, Option<i64>, bool, Option<usize>);

#[derive(Default)]
pub(super) struct Navigation {
    names: Texts,
    ledgers: HashMap<u32, Ledger>,
    uncertain: HashSet<i64>,
    minutes: Vec<i64>,
}

pub(super) struct Input<'a> {
    pub(super) id: i64,
    pub(super) ends: (u32, u32, u32),
    pub(super) payer: Option<&'a str>,
    pub(super) payee: Option<&'a str>,
    pub(super) blank: bool,
    pub(super) unit: u32,
    pub(super) wall: Option<i64>,
    pub(super) utc: Option<i64>,
    pub(super) cents: Option<i64>,
}

impl Navigation {
    pub(super) fn begin(unknown: Vec<i64>) -> Self {
        Self {
            uncertain: unknown.into_iter().collect(),
            ..Self::default()
        }
    }

    pub(super) fn push(&mut self, row: Input<'_>) -> PyResult<()> {
        let (p, q, own) = row.ends;
        if p == OUTSIDE && q == OUTSIDE && own == OUTSIDE {
            return Ok(());
        }
        let at = row.utc.or(row.wall).unwrap_or(NONE);
        if at != NONE && at.rem_euclid(MINUTE) == 0 {
            append(&mut self.minutes, row.id)?;
        }
        let mut intern = |word: Option<&str>| {
            word.map(|s| self.names.intern(s))
                .transpose()
                .map(|k| k.unwrap_or(OUTSIDE))
        };
        let event = Event {
            id: row.id,
            at,
            cents: row.cents.unwrap_or(NONE),
            unit: row.unit,
            payer: intern(row.payer)?,
            payee: intern(row.payee)?,
            utc: row.utc.is_some(),
            written: row.wall.is_some(),
        };
        if own != OUTSIDE {
            let ledger = self.ledgers.entry(own).or_default();
            append(&mut ledger.bridge, row.id)?;
            if self.uncertain.contains(&row.id) && row.payer == Some("") && row.payee == Some("") {
                append(&mut ledger.unsettled, event)?;
            }
        }
        if p == q {
            return Ok(());
        }
        for end in [p, q] {
            if end == OUTSIDE {
                continue;
            }
            let ledger = self.ledgers.entry(end).or_default();
            if row.blank {
                append(&mut ledger.bridge, row.id)?;
            }
            if (end == own || row.blank) && event.written {
                append(&mut ledger.mixed[usize::from(event.utc)], at)?;
            }
            if end == own {
                if at != NONE {
                    append(&mut ledger.own, event)?;
                }
            } else {
                append(&mut ledger.opposing, event)?;
            }
        }
        Ok(())
    }

    pub(super) fn seal(&mut self, members: &[(i64, i64)], links: &Links) -> PyResult<()> {
        let mut folds = HashMap::new();
        folds.try_reserve(members.len()).map_err(|_| full())?;
        for &(id, group) in members {
            if folds.insert(id, group).is_some_and(|g| g != group) {
                return Err(invalid());
            }
        }
        self.uncertain.clear();
        for ledger in self.ledgers.values_mut() {
            // fact_fold_members includes bounded groups, SAME_PAYMENT
            // does not. Only the former applies to opposing ledger rows.
            let joined: HashSet<_> = ledger
                .bridge
                .iter()
                .filter_map(|id| folds.get(id))
                .collect();
            let events: HashSet<_> = ledger
                .bridge
                .iter()
                .filter_map(|id| links.events.get(id))
                .collect();
            ledger.opposing.retain(|row| {
                !folds.get(&row.id).is_some_and(|g| joined.contains(g))
                    && !links
                        .events
                        .get(&row.id)
                        .is_some_and(|g| events.contains(g))
            });
            ledger.bridge = Vec::new();
            ledger.own.sort_unstable_by_key(|r| (r.at, r.id));
            ledger.opposing.sort_unstable_by_key(|r| (r.at, r.id));
            for rows in &mut ledger.mixed {
                rows.sort_unstable();
            }
        }
        Ok(())
    }

    pub(super) fn coarse(&self) -> Option<Vec<i64>> {
        (self.minutes.len() <= 65536).then(|| self.minutes.clone())
    }

    pub(super) fn mixed(&self, owner: u32, utc: bool, low: Option<i64>, high: Option<i64>) -> bool {
        let Some(ledger) = self.ledgers.get(&owner) else {
            return false;
        };
        let series = &ledger.mixed[usize::from(!utc)];
        let start = series.partition_point(|&at| low.is_some_and(|value| at < value));
        series
            .get(start)
            .is_some_and(|&at| high.is_none_or(|value| at <= value))
    }

    #[allow(clippy::too_many_arguments)]
    pub(super) fn entries(
        &self,
        owner: u32,
        account: &str,
        anchor: i64,
        units: &Texts,
        currency: &str,
        links: &Links,
        mode: u8,
        other_currency: bool,
        slice: Slice,
    ) -> PyResult<Vec<Posting>> {
        let ledger = self.ledgers.get(&owner).ok_or_else(invalid)?;
        let key = self.names.id(account).ok_or_else(invalid)?;
        let unit = units.id(currency);
        let (low, high, desc, limit) = slice;
        let rows = &ledger.own;
        let start = rows.partition_point(|r| low.is_some_and(|v| r.at < v));
        let end = rows.partition_point(|r| high.is_none_or(|v| r.at <= v));
        let mut result = Vec::new();
        if start >= end {
            return Ok(result);
        }
        let word = |id: u32| (id != OUTSIDE).then(|| self.names.get(id).to_owned());
        for n in start..end {
            let row = &rows[if desc { end - 1 - (n - start) } else { n }];
            if (Some(row.unit) == unit) == other_currency
                || (mode == 1 && row.payee != key)
                || (mode == 2 && row.payer != key)
                || links.shared(anchor, row.id)
            {
                continue;
            }
            append(
                &mut result,
                (
                    row.id,
                    row.at,
                    row.utc,
                    (row.cents != NONE).then_some(row.cents),
                    (row.unit != OUTSIDE).then(|| units.get(row.unit).to_owned()),
                    word(row.payer),
                    word(row.payee),
                ),
            )?;
            if limit.is_some_and(|max| result.len() >= max) {
                break;
            }
        }
        Ok(result)
    }

    pub(super) fn opposing(
        &self,
        owner: u32,
        unit: Option<u32>,
        interval: (Option<i64>, Option<i64>),
        amount: Option<i64>,
        shown: &[i64],
    ) -> PyResult<Vec<Other>> {
        let ledger = self.ledgers.get(&owner).ok_or_else(invalid)?;
        let mut result = Vec::new();
        let (low, high) = interval;
        let include = |e: &Event| Some(e.unit) == unit && amount.is_none_or(|v| e.cents == v);
        let emit = |e: &Event| (e.id, (e.at != NONE).then_some(e.at), e.utc);
        // Include untimed records even when there are two narrow bounds.
        for e in &ledger.opposing {
            if e.written && e.at != NONE {
                let date = e.at.div_euclid(DAY);
                if low.is_some_and(|v| date < v) || high.is_some_and(|v| date > v) {
                    continue;
                }
            }
            if include(e) && !shown.contains(&e.id) {
                append(&mut result, emit(e))?;
            }
        }
        for e in &ledger.unsettled {
            if include(e) {
                append(&mut result, emit(e))?;
            }
        }
        Ok(result)
    }
}
