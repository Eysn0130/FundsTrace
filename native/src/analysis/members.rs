//! Carry the original posting clocks of a multi-record fact through the
//! same narrow pass that reads singletons. A missing or multiply attested
//! time is never replaced with the representative's by default.
use super::{invalid, overflow, Flow, Key, Stamp, Texts, DATE, DAY, NONE, OVERRIDE, UTC};
use pyo3::prelude::*;
use std::collections::{HashMap, HashSet};

#[derive(Clone, Copy)]
struct Entry {
    id: i64,
    own: Key,
    payer: Key,
    wall: i64,
    utc: i64,
    day: bool,
}

impl Entry {
    fn time(&self) -> i64 {
        if self.utc == NONE {
            self.wall
        } else {
            self.utc
        }
    }

    fn stamp(&self) -> Option<Stamp> {
        let time = self.time();
        (time != NONE).then_some(Stamp {
            time,
            utc: self.utc != NONE,
            day: self.day,
        })
    }

    fn payer_posting(&self) -> bool {
        self.own != 0 && self.own == self.payer
    }
}

#[derive(Default)]
pub(super) struct Members {
    records: HashMap<i64, Vec<i64>>,
    observed: HashMap<i64, Option<Entry>>,
    payments: HashMap<i64, i64>,
}

pub(super) type Entries = Vec<(i64, Vec<(i64, String)>)>;

impl Members {
    pub(super) fn include(&mut self, groups: Vec<(i64, Vec<i64>)>) -> PyResult<()> {
        self.records
            .try_reserve(groups.len())
            .map_err(|_| overflow())?;
        for (id, rows) in groups {
            self.observed
                .try_reserve(rows.len())
                .map_err(|_| overflow())?;
            for &key in &rows {
                self.observed.entry(key).or_default();
            }
            if self.records.insert(id, rows).is_some() {
                return Err(invalid());
            }
        }
        Ok(())
    }

    pub(super) fn observe(
        &mut self,
        words: &mut Texts,
        id: i64,
        owner: Option<&str>,
        account: Option<&str>,
        wall: Option<i64>,
        utc: Option<i64>,
    ) -> PyResult<()> {
        if let Some(slot) = self.observed.get_mut(&id) {
            if slot.is_some() {
                return Err(invalid());
            }
            *slot = Some(Entry {
                id,
                own: words.intern(owner.unwrap_or(""))?,
                payer: words.intern(account.unwrap_or(""))?,
                wall: wall.unwrap_or(NONE),
                utc: utc.unwrap_or(NONE),
                day: false,
            });
        }
        Ok(())
    }

    fn entries(&self, id: i64) -> impl Iterator<Item = &Entry> + Clone {
        self.records
            .get(&id)
            .into_iter()
            .flatten()
            .filter_map(|key| self.observed.get(key)?.as_ref())
    }

    /// Already verified dual Alipay observations. Keep both original
    /// witnesses. Only the order states the payment time; the other row
    /// states a date and a separate bank processing clock.
    pub(super) fn payments(&mut self, choices: Vec<(i64, i64)>) -> PyResult<()> {
        self.payments
            .try_reserve(choices.len())
            .map_err(|_| overflow())?;
        for (id, original) in choices {
            if !self
                .records
                .get(&id)
                .is_some_and(|ids| ids.len() == 2 && ids.contains(&original))
                || self.payments.insert(id, original).is_some()
            {
                return Err(invalid());
            }
        }
        Ok(())
    }

    fn payment(&self, id: i64) -> Option<&Entry> {
        let order = self.payments.get(&id)?;
        let source = self.observed.get(order)?.as_ref()?;
        let mut pair = self.entries(id);
        let other = pair.find(|e| e.id != source.id)?;
        (source.own != 0
            && other.own == source.own
            && source.payer == other.payer
            && source.wall != NONE
            && other.wall != NONE
            && source.utc == NONE
            && other.utc == NONE)
            .then_some(source)
    }

    pub(super) fn hidden_midnights(&self, skipped: &HashSet<i64>) -> Vec<(i64, i64)> {
        self.observed
            .values()
            .flatten()
            .filter(|row| {
                row.utc == NONE
                    && row.wall != NONE
                    && row.wall.rem_euclid(DAY) == 0
                    && skipped.contains(&row.id)
            })
            .map(|row| (row.id, row.wall))
            .collect()
    }

    pub(super) fn mark_days(&mut self, dates: &HashSet<i64>) {
        for entry in self.observed.values_mut().flatten() {
            entry.day = dates.contains(&entry.id);
        }
    }

    /// The display_record rule: a unique payer, otherwise basis, known
    /// clock before unknown, time, ID. Basis sorts unqualified before UTC.
    pub(super) fn display(&self, f: &mut Flow) -> bool {
        let mut entries = self.entries(f.id);
        let Some(first) = entries.next() else {
            return false;
        };
        let mut count = 1;
        let mut chosen = first;
        let mut payer = first;
        let mut payers = usize::from(first.payer_posting());
        let order = |e: &Entry| (e.utc != NONE, e.time() == NONE, e.time(), e.id);
        for e in entries {
            count += 1;
            if e.payer_posting() {
                payers += 1;
                payer = e;
            }
            if order(e) < order(chosen) {
                chosen = e;
            }
        }
        if count < 2 {
            return false;
        }
        if let Some(order) = self.payment(f.id) {
            chosen = order;
        } else if payers == 1 {
            chosen = payer;
        }
        f.wall = chosen.wall;
        f.clock = chosen.time();
        f.flags = (f.flags & !(DATE | UTC))
            | OVERRIDE
            | if chosen.utc != NONE { UTC } else { 0 }
            | if chosen.day { DATE } else { 0 };
        true
    }

    /// The account's unique own posting decides its time. A clock from
    /// another book can stand in only if all readings agree and no own
    /// posting exists. An unknown own clock is still an own posting.
    pub(super) fn clock(&self, id: i64, account: Key) -> Option<Stamp> {
        if let Some(order) = self.payment(id).filter(|row| row.own == account) {
            return order.stamp();
        }
        let mut common = None;
        let mut agree = true;
        let mut own = None;
        for (n, e) in self.entries(id).enumerate() {
            if n == 0 {
                common = e.stamp();
            } else if e.stamp() != common {
                agree = false;
            }
            if e.own != 0 && e.own == account {
                if own.is_some() {
                    return None;
                }
                own = Some(e.stamp());
            }
        }
        own.unwrap_or(if agree { common } else { None })
    }

    pub(super) fn postings(&self, words: &Texts, ids: Vec<i64>) -> Entries {
        ids.into_iter()
            .filter_map(|id| {
                let values: Vec<_> = self
                    .entries(id)
                    .map(|e| (e.id, words.get(e.own).to_owned()))
                    .collect();
                (values.len() > 1).then_some((id, values))
            })
            .collect()
    }
}
