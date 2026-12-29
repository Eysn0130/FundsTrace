//! A negative test for the two *only* ways a new automatic target
//! can be drawn: an exact debit, or an unbroken run of at most N.
//! Try all subsets of that size in a **larger** window, including
//! non-main payees, unrelated and folded copies, and every possible tie.
//! Failure to finish a search always returns the credit for adjudication.
use super::{bounds, day, Credit, DAY};
use std::collections::HashMap;

#[derive(Default)]
pub(super) struct Links {
    pub(super) same: HashMap<i64, i64>,
    pub(super) events: HashMap<i64, i64>,
}

impl Links {
    pub(super) fn shared(&self, a: i64, b: i64) -> bool {
        a == b
            || [&self.same, &self.events].into_iter().any(|pairs| {
                pairs
                    .get(&a)
                    .is_some_and(|group| Some(group) == pairs.get(&b))
            })
    }
}

#[derive(Default)]
pub(super) struct Amounts {
    // A credit with an explicit owner implies this account keeps an
    // own ledger. Anonymous rows cannot be used in its _StepLedger.
    pub(super) incoming: Vec<(i64, i64)>,
    pub(super) outgoing: Vec<(i64, i64)>,
}

impl Amounts {
    pub(super) fn seal(&mut self) {
        self.incoming.sort_unstable();
        self.outgoing.sort_unstable();
    }

    fn last(&self, anchor: &Credit, links: &Links) -> i64 {
        let (_, high) = bounds(anchor.at);
        let first = self.incoming.partition_point(|&(time, _)| time <= high);
        let next = self.incoming[first..]
            .iter()
            .find(|&&(_, id)| !links.shared(id, anchor.id));
        let Some(&(clock, _)) = next else {
            return i64::MAX;
        };
        // An earlier incoming stored at midnight can close only at
        // day-end, even if a later, more precise credit is also present.
        let start = day(clock);
        let i = self.incoming.partition_point(|&(time, _)| time < start);
        if self.incoming.get(i).is_some_and(|&(time, _)| time == start) {
            start.saturating_add(DAY - 1)
        } else {
            bounds(clock).1
        }
    }

    pub(super) fn impossible(&self, anchor: &Credit, links: &Links, limit: usize) -> bool {
        let Some(amount) = anchor.own_amount.filter(|&v| v > 0) else {
            return false;
        };
        if !(1..=8).contains(&limit) {
            return false;
        }
        let low = bounds(anchor.at).0;
        let start = day(anchor.at);
        let last = self.last(anchor, links);
        let i = self.outgoing.partition_point(|&(time, _)| time < start);
        let j = self.outgoing.partition_point(|&(time, _)| time <= last);
        if j - i > 4096 {
            return false;
        }
        let mut values = Vec::new();
        for &(t, value) in &self.outgoing[i..j] {
            if t != start && t < low {
                continue;
            }
            // Null or non-positive amounts need the ordinary decision,
            // including its validation and error handling.
            if value <= 0 || value == amount {
                return false;
            }
            if value < amount {
                values.push(value);
            }
        }
        if values.len() > 96 {
            return false;
        }
        values.sort_unstable();
        let mut budget = 12_000;
        !may_sum(&values, amount, limit, &mut budget)
    }
}

fn may_sum(values: &[i64], goal: i64, count: usize, budget: &mut usize) -> bool {
    if values.is_empty() || count == 0 || goal < values[0] {
        return false;
    }
    if count == 1 {
        return values.binary_search(&goal).is_ok();
    }
    let possible: i128 = values
        .iter()
        .rev()
        .take(count)
        .map(|&x| i128::from(x))
        .sum();
    if possible < i128::from(goal) {
        return false;
    }
    for (i, &value) in values.iter().enumerate() {
        if value > goal {
            break;
        }
        if *budget == 0 || value == goal {
            return true;
        }
        if i > 0 && value == values[i - 1] {
            continue;
        }
        *budget -= 1;
        if may_sum(&values[i + 1..], goal - value, count - 1, budget) {
            return true;
        }
    }
    false
}
