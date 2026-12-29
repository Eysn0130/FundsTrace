//! Reuse of a number within one issuing book and one side. A posting
//! cannot compete with itself, including when its supports differ.
//! Keep the original number and its spelling; Python applies the common
//! placeholder and Unicode rules once per repeated literal.
use super::{exhausted, invalid, Key, Texts};
use pyo3::prelude::*;
use std::collections::{HashMap, HashSet};

const NONE: i64 = i64::MIN;
const SECOND: i64 = 1_000_000;
const MINUTE: i64 = 60 * SECOND;
const DAY: i64 = MINUTE * 1440;
type Scope = (Key, bool, Key);
pub(super) type Values = (Option<i64>, Option<i64>, Option<i64>, Option<i64>);

#[derive(Clone, Copy)]
pub(super) struct Number {
    scope: Scope,
    id: i64,
    time: i64,
    amount: i64,
    balance: i64,
    other: Key,
    utc: bool,
}

impl Number {
    pub(super) fn new(scope: Scope, id: i64, values: Values, other: Key) -> PyResult<Self> {
        let (wall, utc, amount, balance) = values;
        if [wall, utc, amount, balance].contains(&Some(NONE)) {
            return Err(invalid());
        }
        Ok(Self {
            scope,
            id,
            time: utc.or(wall).unwrap_or(NONE),
            amount: amount.unwrap_or(NONE),
            balance: balance.unwrap_or(NONE),
            other,
            utc: utc.is_some(),
        })
    }
    fn upper(self) -> i64 {
        let width = if self.time.rem_euclid(SECOND) != 0 {
            1
        } else if !self.utc && self.time.rem_euclid(DAY) == 0 {
            DAY
        } else if self.time.rem_euclid(MINUTE) == 0 {
            MINUTE
        } else {
            SECOND
        };
        self.time.saturating_add(width - 1)
    }
}

#[derive(Default)]
pub(super) struct Repeated {
    rows: Vec<Number>,
    pub(super) literal: HashMap<Key, String>,
}

impl Repeated {
    pub(super) fn store(&mut self, mut numbers: Vec<Number>, words: &Texts) -> PyResult<Vec<i64>> {
        numbers.sort_unstable_by_key(|r| r.scope);
        let mut ids = Vec::new();
        for scope in numbers.chunk_by(|a, b| a.scope == b.scope) {
            if scope.len() < 2 {
                continue;
            }
            let key = scope[0].scope.2;
            self.literal
                .entry(key)
                .or_insert_with(|| words.get(key).to_owned());
            self.rows
                .try_reserve(scope.len())
                .map_err(|_| exhausted())?;
            ids.try_reserve(scope.len()).map_err(|_| exhausted())?;
            self.rows.extend_from_slice(scope);
            ids.extend(scope.iter().map(|r| r.id));
        }
        Ok(ids)
    }

    pub(super) fn conflicts(
        &self,
        kept: HashMap<i64, i64>,
        ignored: HashSet<Key>,
    ) -> PyResult<Vec<i64>> {
        let mut answer = Vec::new();
        for group in self.rows.chunk_by(|a, b| a.scope == b.scope) {
            if ignored.contains(&group[0].scope.2) {
                continue;
            }
            let mut evidence = Evidence::default();
            let mut incompatible = false;
            for r in group {
                let rep = kept.get(&r.id).copied().unwrap_or(r.id);
                if evidence.differs(*r, rep) {
                    incompatible = true;
                    break;
                }
            }
            if incompatible {
                answer.try_reserve(group.len()).map_err(|_| exhausted())?;
                answer.extend(group.iter().map(|r| r.id));
            }
        }
        Ok(answer)
    }
}

#[derive(Default)]
struct Column {
    first: Option<(i64, i64)>,
    another: bool,
    differs: bool,
}

impl Column {
    fn add(&mut self, rep: i64, value: i64) -> bool {
        if value == NONE {
            return false;
        }
        let &(initial, actual) = &*self.first.get_or_insert((rep, value));
        self.another |= initial != rep;
        self.differs |= actual != value;
        // Two unequal values in *one* representative do not count, but a
        // known value on a second one must then conflict with one of them.
        self.another && self.differs
    }
}

// Maintain the two greatest lower bounds and the two smallest upper
// bounds from distinct representatives. An intersection failure between
// supports of the same representative alone must not revoke a serial.
#[derive(Default)]
struct Extremes([Option<(i64, i64)>; 2]);
impl Extremes {
    fn add(&mut self, rep: i64, value: i64) {
        let slot = if self.0[0].is_some_and(|(r, _)| r == rep) {
            0
        } else {
            1
        };
        if self.0[slot].is_none_or(|(_, old)| old < value) {
            self.0[slot] = Some((rep, value));
            if slot == 1 && self.0[0].is_none_or(|(_, old)| old < value) {
                self.0.swap(0, 1);
            }
        }
    }
    fn outside(&self, rep: i64, bound: i64) -> bool {
        self.0
            .iter()
            .flatten()
            .any(|&(r, value)| rep != r && value > bound)
    }
}

#[derive(Default)]
struct Evidence {
    fields: [Column; 3],
    low: [Extremes; 2],
    negative_high: [Extremes; 2],
}

impl Evidence {
    fn differs(&mut self, row: Number, rep: i64) -> bool {
        let other = if row.other == 0 {
            NONE
        } else {
            i64::from(row.other)
        };
        if self.fields[0].add(rep, row.amount)
            || self.fields[1].add(rep, row.balance)
            || self.fields[2].add(rep, other)
        {
            return true;
        }
        if row.time != NONE {
            let i = usize::from(row.utc);
            let high = row.upper();
            if self.low[i].outside(rep, high) || self.negative_high[i].outside(rep, -row.time) {
                return true;
            }
            self.low[i].add(rep, row.time);
            self.negative_high[i].add(rep, -high);
        }
        false
    }
}
