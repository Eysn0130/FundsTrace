//! Single-posting proof. The cross-book exclusion is over every source
//! book and active legacy row, independent of the reference groups.
use super::books::Prior;
use super::*;
use hashbrown::HashTable;
use std::collections::hash_map::RandomState;
use std::hash::BuildHasher;
use std::sync::Arc;

/// One 32-bit original position plus two owner bits. The hash table does
/// not own a duplicate of the parties, currency and amount. The owner bit
/// is meaningful only for the entire original Movement, compared exactly.
#[pyclass(frozen, module = "app._native")]
pub(super) struct Requests {
    view: Arc<()>,
    rows: HashTable<(Pos, u8)>,
    hash: RandomState,
}

#[pymethods]
impl Requests {
    fn __len__(&self) -> usize {
        self.rows.len()
    }
}

impl Requests {
    pub(super) fn applies(&self, view: &View) -> bool {
        Arc::ptr_eq(&self.view, &view.token)
    }
    fn insert(&mut self, p: Pos, entries: &[Entry]) -> PyResult<()> {
        let e = entries[p as usize];
        let Some(k) = e.movement() else {
            return Ok(());
        };
        let h = self.hash.hash_one(k);
        let bit = if e.own == k.0 { 1 } else { 2 };
        if let Some(owner) = self
            .rows
            .find_mut(h, |v| entries[v.0 as usize].movement() == Some(k))
        {
            owner.1 |= bit;
        } else {
            let rehash = |v: &(Pos, u8)| {
                self.hash
                    .hash_one(entries[v.0 as usize].movement().unwrap())
            };
            self.rows.try_reserve(1, rehash).map_err(|_| memory())?;
            self.rows.insert_unique(h, (p, bit), rehash);
        }
        Ok(())
    }

    fn observe(&self, k: Movement, own: Key, entries: &[Entry], cross: &mut HashMap<Movement, u8>) {
        let (owner, opposite) = if own == k.0 { (1, 2) } else { (2, 1) };
        if self
            .rows
            .find(self.hash.hash_one(k), |v| {
                entries[v.0 as usize].movement() == Some(k)
            })
            .is_some_and(|v| v.1 & opposite != 0)
        {
            *cross.entry(k).or_default() |= owner;
        }
    }
}

impl Journal {
    pub(super) fn requests(&self) -> PyResult<Requests> {
        let mut blocked = HashSet::new();
        for &p in &self.candidates {
            let r = self.record(p);
            if self.effective(r.flow).is_some()
                && (self.view.excluded.contains(&r.flow)
                    || self
                        .view
                        .answers
                        .get(&r.flow)
                        .is_some_and(|v| v.event.is_some() || v.pending.is_some()))
            {
                blocked.insert(r.reference);
            }
        }
        let mut wanted = Requests {
            view: self.view.token.clone(),
            rows: HashTable::new(),
            hash: RandomState::new(),
        };
        for &p in &self.candidates {
            let r = self.record(p);
            if self.reused.contains(&r.reference)
                || blocked.contains(&r.reference)
                || !r.authority
                || !r.accepted
                || !r.basis
                || r.bank == 0
                || self.effective(r.flow).is_none()
            {
                continue;
            }
            if let Some(e) = self.entry(r) {
                if e.financial
                    && e.serial == r.reference
                    && e.own != 0
                    && matches!(self.text(e.currency), "CNY" | "USD" | "EUR")
                {
                    wanted.insert(r.entry, &self.entries)?;
                }
            }
        }
        Ok(wanted)
    }

    pub(super) fn known_movements(&mut self, wanted: &Requests) {
        if !wanted.rows.is_empty() {
            for e in &self.entries {
                if let Some(k) = e.movement() {
                    wanted.observe(k, e.own, &self.entries, &mut self.view.cross);
                }
            }
        }
    }

    pub(super) fn legacy_movement(
        &mut self,
        wanted: &Requests,
        id: i64,
        a: &str,
        b: &str,
        own: &str,
    ) -> PyResult<()> {
        if self.chronology.backed.contains(&id) {
            return Ok(());
        }
        let Some(live) = self.live(id).copied() else {
            return Err(invalid());
        };
        if live.unit == ABSENT {
            return Ok(());
        }
        let a = self.words.intern(a)?;
        let b = self.words.intern(b)?;
        let own = self.words.intern(own)?;
        if let Some(k) = movement(a, b, own, live.unit, i128::from(live.cents)) {
            wanted.observe(k, own, &self.entries, &mut self.view.cross);
        }
        Ok(())
    }
    fn alternative(&self, p: Pos, ids: &[i64]) -> Result<Option<Pos>, (&'static str, bool)> {
        let r = self.record(p);
        let Some(e) = self.entry(r) else {
            return Ok(None);
        };
        if !r.authority
            || !r.accepted
            || !r.basis
            || !e.financial
            || e.serial != r.reference
            || r.bank == 0
            || e.own == 0
            || !matches!(self.text(e.currency), "CNY" | "USD" | "EUR")
        {
            return Ok(None);
        }
        let Some(f) = self.effective(r.flow) else {
            return Ok(None);
        };
        let Some(key) = e.movement() else {
            return Ok(None);
        };
        let opposite = if e.own == key.0 { 2 } else { 1 };
        if self.view.cross.get(&key).copied().unwrap_or(0) & opposite != 0 {
            return Err(("single_posting_cross_book_candidate", true));
        }
        if f.conflict {
            return Err(("single_posting_identity_conflict", true));
        }
        if !f.agrees(*e) {
            return Err(("single_posting_current_facts_changed", true));
        }
        let prior = match self.chronology.single[p as usize] {
            Prior::Mixed => return Err(("single_posting_book_time_basis_incomparable", false)),
            Prior::Unlocated => return Err(("single_posting_book_unlocated", false)),
            Prior::Tied => return Err(("single_posting_time_not_unique", false)),
            Prior::Missing => return Err(("single_posting_previous_missing", false)),
            Prior::BeforeTied => return Err(("single_posting_previous_time_not_unique", false)),
            Prior::One(i) => i,
        };
        let previous = self.record(prior);
        let before = self.entry(previous).unwrap();
        if e.balance == NO_MONEY || before.balance == NO_MONEY {
            return Err(("single_posting_balance_missing", false));
        }
        let expected = if e.outgoing { -key.3 } else { key.3 };
        if e.balance.checked_sub(before.balance) != Some(expected) {
            return Err(("single_posting_balance_mismatch", false));
        }
        if !self
            .live(previous.flow)
            .is_some_and(|live| live.agrees(*before))
        {
            return Err(("single_posting_current_witness_changed", false));
        }
        let ends = f.projected.unwrap();
        if ends.own != if e.outgoing { ends.payer } else { ends.payee }
            || matches!(ends.payer, 0 | ABSENT)
            || matches!(ends.payee, 0 | ABSENT)
            || ends.payer == ends.payee
        {
            return Err(("single_posting_identity_conflict", false));
        }
        if ids.iter().any(|&id| {
            id != r.flow
                && (!self.chronology.backed.contains(&id)
                    || !self
                        .effective(id)
                        .is_some_and(|v| v.agrees(*e) && v.same_payment(*f)))
        }) {
            return Err(("single_posting_current_support_conflict", true));
        }
        Ok(Some(prior))
    }

    pub(super) fn single_pass(&mut self) -> PyResult<()> {
        let mut ordered = self.candidates.clone();
        ordered.sort_by(|&i, &j| {
            let (a, b) = (self.record(i), self.record(j));
            self.text(a.reference)
                .cmp(self.text(b.reference))
                .then_with(|| self.compare(a, b))
        });
        let mut start = 0;
        while start < ordered.len() {
            let reference = self.record(ordered[start]).reference;
            let mut end = start + 1;
            while end < ordered.len() && self.record(ordered[end]).reference == reference {
                end += 1;
            }
            let group = &ordered[start..end];
            start = end;
            let ids = self.ids(group);
            if ids.is_empty()
                || ids.iter().any(|id| {
                    self.view.excluded.contains(id)
                        || self
                            .view
                            .answers
                            .get(id)
                            .is_some_and(|a| a.event.is_some() || a.pending.is_some())
                })
            {
                continue;
            }
            let mut reason = "single_posting_source_incomplete";
            let mut chosen = None;
            let mut fields = group
                .iter()
                .filter_map(|&pos| self.entry(self.record(pos)).map(|e| e.fields));
            let first = fields.next();
            if self.reused.contains(&reference) {
                reason = "single_posting_primary_reused";
            } else if fields.any(|f| Some(f) != first) {
                reason = "single_posting_source_conflict";
            } else {
                for &p in group {
                    match self.alternative(p, &ids) {
                        Ok(None) => {}
                        Ok(Some(prior)) => {
                            chosen = Some((p, prior));
                            break;
                        }
                        Err((why, stop)) => {
                            reason = why;
                            if stop {
                                break;
                            }
                        }
                    }
                }
            }
            if let Some((a, prior)) = chosen {
                let event = self.view.events.len();
                self.view.events.push(Event {
                    proof: Finding::Single { a, prior },
                    ids: ids.clone(),
                    primary: self.record(a).flow,
                });
                for id in ids {
                    self.view.answers.insert(
                        id,
                        Answer {
                            event: Some(event),
                            reason: "single_posting_independent_balance_proof",
                            pending: None,
                        },
                    );
                }
            } else {
                for id in ids {
                    let value = self.view.answers.get_mut(&id).ok_or_else(invalid)?;
                    value.reason = reason;
                    if reason == "single_posting_cross_book_candidate" {
                        value.pending = Some((ABSENT, reference));
                    }
                }
            }
        }
        self.view.cross = HashMap::new();
        Ok(())
    }
}
