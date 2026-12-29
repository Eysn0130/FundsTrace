//! The bank's two-sided proof. A source-role proof precedes endpoint
//! projection; the final event additionally checks the two projected ends.
use super::*;

type Namespace = (Key, u32, Key);
type Opposite = (Key, u32, Key, Key, Key, Key, bool, Key);

impl Journal {
    fn namespace(&self, r: &Record) -> Option<Namespace> {
        self.entry(r).map(|e| (r.member, e.header, r.reference))
    }

    fn opposite(&self, rows: &[Pos]) -> bool {
        if rows.len() < 2 {
            return false;
        }
        let mut sides: HashMap<Opposite, bool> = HashMap::new();
        for &p in rows {
            let r = self.record(p);
            if !self.accepted(r) {
                continue;
            }
            let e = self.entry(r).unwrap();
            let f = e.fields;
            if e.currency == 0
                || f.payer == 0
                || f.payee == 0
                || f.payer == f.payee
                || e.signed == 0
            {
                continue;
            }
            for (basis, stamp) in [(false, f.wall), (true, f.utc)] {
                if stamp == ABSENT || stamp == 0 {
                    continue;
                }
                let k = (
                    r.member, e.header, f.payer, f.payee, e.currency, f.amount, basis, stamp,
                );
                if sides
                    .insert(k, e.outgoing)
                    .is_some_and(|outgoing| outgoing != e.outgoing)
                {
                    return true;
                }
            }
        }
        false
    }

    fn valid_witness(&self, pos: Pos) -> Result<Pos, &'static str> {
        let r = self.record(pos);
        let e = self.entry(r).unwrap();
        let previous = self.chronology.pair[pos as usize];
        let missing = "bank_pair_independent_balance_witness_missing";
        if e.before || previous == ABSENT || e.balance == NO_MONEY {
            return Err(missing);
        }
        let witness = self.record(previous);
        let origin = self.entry(witness).unwrap();
        let expected = if e.outgoing {
            -e.signed.abs()
        } else {
            e.signed.abs()
        };
        if origin.balance == NO_MONEY || e.balance.checked_sub(origin.balance) != Some(expected) {
            return Err(missing);
        }
        let first = self.record(
            self.chronology
                .aliases
                .get(&previous)
                .copied()
                .unwrap_or(previous),
        );
        if !self
            .live(first.flow)
            .is_some_and(|live| live.agrees(*self.entry(first).unwrap()))
        {
            return Err("bank_pair_current_balance_witness_changed");
        }
        Ok(previous)
    }

    fn reciprocal(&self, a: Pos, b: Pos, roles: bool) -> Result<Finding, &'static str> {
        let (left, right) = (self.record(a), self.record(b));
        let (x, y) = (self.entry(left).unwrap(), self.entry(right).unwrap());
        let (u, v) = (x.fields, y.fields);
        let fail = "bank_pair_incompatible_postings";
        if x.outgoing == y.outgoing
            || u.own == v.own
            || u.payer == 0
            || u.payee == 0
            || u.payer == u.payee
            || u.payer != v.payer
            || u.payee != v.payee
            || !((u.own == u.payer && v.own == u.payee) || (u.own == u.payee && v.own == u.payer))
            || x.currency == 0
            || x.currency != y.currency
            || u.amount != v.amount
            || x.signed == 0
            || y.signed == 0
            || u.utc != v.utc
            || u.utc == ABSENT && u.wall != v.wall
        {
            return Err(fail);
        }
        let (fa, fb) = (
            self.effective(left.flow).unwrap(),
            self.effective(right.flow).unwrap(),
        );
        if !fa.agrees(*x) || !fb.agrees(*y) {
            return Err("bank_pair_current_facts_changed");
        }
        let (p, q) = (fa.projected.unwrap(), fb.projected.unwrap());
        if !roles
            && (p.payer != q.payer
                || p.payee != q.payee
                || fa.cents != fb.cents
                || fa.unit != fb.unit
                || fa.stamp() != fb.stamp())
        {
            return Err(fail);
        }
        let left = self.valid_witness(a)?;
        let right = self.valid_witness(b)?;
        Ok(Finding::Pair { a, b, left, right })
    }

    fn joined_pair(
        &self,
        rows: &[Pos],
        roles: bool,
        unscoped: bool,
        reused: bool,
    ) -> Result<Finding, &'static str> {
        let incomplete = "bank_pair_incomplete_evidence";
        let reused_reason = "bank_pair_reference_reused";
        if reused {
            return Err(reused_reason);
        }
        if rows.len() < 2 {
            return Err(incomplete);
        }
        let first = self.position(self.record(rows[0]));
        let mut other = None;
        let mut compatible = true;
        let mut readings = [None, None];
        let mut places: [HashMap<(Key, u32), Pos>; 2] = Default::default();
        for &slot in rows {
            let row = self.record(slot);
            let place = self.position(row);
            let side = if place == first {
                0
            } else {
                if other.is_some_and(|p| p != place) {
                    return Err(reused_reason);
                }
                other = Some(place);
                1
            };
            if row.authority && row.independent {
                compatible = false;
            }
            if let Some(e) = self.entry(row) {
                if readings[side].is_some_and(|f| f != e.fields) {
                    compatible = false;
                }
                readings[side] = Some(e.fields);
                if self.accepted(row)
                    && (!roles
                        || (self.member(row).native31
                            && self.text(row.bank).bytes().all(|c| c.is_ascii_digit())))
                {
                    places[side]
                        .entry((self.tiers[row.member as usize], e.header))
                        .or_insert(slot);
                }
            }
        }
        if other.is_none() || unscoped || !compatible || readings.contains(&None) {
            return Err(incomplete);
        }
        let Some(scope) = places[0].keys().filter(|k| places[1].contains_key(k)).min() else {
            return Err(incomplete);
        };
        self.reciprocal(places[0][scope], places[1][scope], roles)
    }

    fn reused_members(&self, candidates: &[Pos]) -> HashSet<Namespace> {
        let mut order: Vec<_> = candidates
            .iter()
            .filter(|&&p| self.record(p).entry != ABSENT)
            .copied()
            .collect();
        order.sort_unstable_by_key(|&p| self.namespace(self.record(p)).unwrap());
        let mut reused = HashSet::new();
        let mut i = 0;
        while i < order.len() {
            let first = self.record(order[i]);
            let key = self.namespace(first).unwrap();
            let a = self.position(first);
            let mut b = None;
            i += 1;
            while i < order.len() {
                let row = self.record(order[i]);
                if self.namespace(row) != Some(key) {
                    break;
                }
                let c = self.position(row);
                if c != a {
                    if b.is_some_and(|previous| c != previous) {
                        reused.insert(key);
                    } else {
                        b = Some(c);
                    }
                }
                i += 1;
            }
        }
        reused
    }

    pub(super) fn ids(&self, group: &[Pos]) -> Vec<i64> {
        let mut ids: Vec<_> = group
            .iter()
            .map(|&p| self.record(p).flow)
            .filter(|&id| self.effective(id).is_some())
            .collect();
        if ids.len() > 1 {
            ids.sort_by_cached_key(|id| id.to_string());
            ids.dedup();
        }
        ids
    }

    pub(super) fn pair_pass(&mut self, roles: bool) -> PyResult<()> {
        let mut possible = HashMap::new();
        if roles {
            for &p in &self.candidates {
                let r = self.record(p);
                if r.authority
                    && r.flow != NO_ID
                    && self.member(r).native31
                    && r.bank != 0
                    && self.text(r.bank).bytes().all(|b| b.is_ascii_digit())
                {
                    if let Some(e) = self.entry(r).filter(|e| e.financial) {
                        *possible.entry(r.reference).or_insert(0u8) |=
                            if e.outgoing { 1 } else { 2 };
                    }
                }
            }
        }
        let mut candidates: Vec<_> = self
            .candidates
            .iter()
            .copied()
            .filter(|&p| !roles || possible.get(&self.record(p).reference) == Some(&3))
            .collect();
        drop(possible);
        let reused = self.reused_members(&candidates);
        let unscoped: HashSet<Key> = candidates
            .iter()
            .map(|&p| self.record(p))
            .filter(|r| r.bank == 0)
            .map(|r| r.reference)
            .collect();
        candidates.sort_by(|&i, &j| {
            let (a, b) = (self.record(i), self.record(j));
            self.text(a.bank)
                .cmp(self.text(b.bank))
                .then_with(|| self.text(a.reference).cmp(self.text(b.reference)))
                .then_with(|| self.compare(a, b))
        });
        let mut start = 0;
        while start < candidates.len() {
            let r = *self.record(candidates[start]);
            let mut end = start + 1;
            while end < candidates.len() {
                let candidate = self.record(candidates[end]);
                if (candidate.bank, candidate.reference) != (r.bank, r.reference) {
                    break;
                }
                end += 1;
            }
            let group = &candidates[start..end];
            start = end;
            if roles && group.len() < 2 {
                continue;
            }
            let excluded = group
                .iter()
                .any(|&p| self.view.excluded.contains(&self.record(p).flow));
            let proof = if excluded {
                Err("bank_pair_explicit_reference_takes_precedence")
            } else {
                let duplicated = group.iter().any(|&p| {
                    self.namespace(self.record(p))
                        .is_some_and(|k| reused.contains(&k))
                });
                self.joined_pair(
                    group,
                    roles,
                    r.bank == 0 || unscoped.contains(&r.reference),
                    duplicated,
                )
            };
            if roles && proof.is_err() {
                continue;
            }
            let mut ids = self.ids(group);
            ids.retain(|id| !self.view.excluded.contains(id));
            if ids.is_empty() {
                continue;
            }
            let answer = match proof {
                Ok(proof) => {
                    let event = self.view.events.len();
                    self.view.events.push(Event {
                        proof,
                        primary: ids[0],
                        ids: ids.clone(),
                    });
                    Answer {
                        event: Some(event),
                        reason: "bank_primary_reference_and_opposite_balance_postings",
                        pending: None,
                    }
                }
                Err(reason) => {
                    let pending = if r.bank != 0 && !excluded && self.opposite(group) {
                        Some((r.bank, r.reference))
                    } else {
                        None
                    };
                    Answer {
                        event: None,
                        reason,
                        pending,
                    }
                }
            };
            if !roles {
                for id in ids {
                    self.view.answers.insert(id, answer);
                }
            }
        }
        Ok(())
    }
}
