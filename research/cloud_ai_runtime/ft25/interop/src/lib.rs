//! Optional read-side handoff. Only the existing issuer can approve or adopt anything.
mod profile;
mod strict;
pub use profile::canonical_digest;
pub use profile::{Agreement, Contract, CONTRACT, OPERATOR, REVISION, SCHEMA, VECTORS};
pub use strict::check;

use ft25_runtime::{
    authority::{Authority, Binding, Purpose, NS},
    digest_valid,
};
use ft_lab::{
    attestation::{weight, EXECUTABLE},
    scheduler::E,
};
use serde::Serialize;
use sha2::{Digest, Sha256};
use std::{
    collections::{BTreeMap, BTreeSet},
    sync::Arc,
};
use Reason::*;

pub const CONTROLLER: &str = "2f4194751c8ae261f007314c2690cb1cf4a13582d257da90c301057d763b9f81";

pub fn sha(bytes: &[u8]) -> String {
    format!("{:x}", Sha256::digest(bytes))
}

#[derive(Debug, PartialEq, Eq, Clone, Copy, Serialize)]
#[serde(rename_all = "snake_case")]
pub enum Reason {
    Malformed,
    MissingConstraint,
    UnsupportedVersion,
    UnsupportedCapability,
    UnsupportedScope,
    Stale,
    Expired,
    Revoked,
    Cancelled,
    Timeout,
    Unverified,
    Error,
}
pub type Checked<T> = Result<T, Reason>;

#[derive(Clone, Copy, PartialEq, Eq)]
pub enum Phase {
    First,
    Blind,
    Evidence,
    Final,
    Lookup,
}

/// Minted in the trusted host after the original application's checks. No
/// deserializable grant, external inference endpoint or authority from a reply.
#[derive(Clone, PartialEq, Eq)]
pub struct Grant {
    pub binding: Binding,
    pub header: String,
    /// Ordered raw hashes of request side record, producer offer and consumer offer.
    pub negotiation_sha256: [String; 3],
    pub authority_version: String,
    pub kind: String,
    pub issued: u64,
    pub until: u64,
    pub policy_sha256: String,
    pub original_sha256: String,
    pub request_sha256: String,
    pub worker_sha256: String,
    pub model: String,
    pub server: String,
    pub executable: String,
    pub role: String,
    pub worker_role: String,
    pub phase: Phase,
}

impl Grant {
    fn validate(&self, agree: &Agreement) -> Checked<()> {
        self.binding.validate().map_err(|_| UnsupportedScope)?;
        if self.role != "knowledge"
            || self.worker_role != E
            || self.binding.purpose != Purpose::Knowledge
            || self.phase != Phase::Lookup
            || [&self.binding.permission, &self.binding.source]
                .iter()
                .any(|v| v.bytes().all(|b| b == b'0'))
        {
            return Err(UnsupportedScope);
        }
        if self.kind != agree.kind {
            return Err(UnsupportedScope);
        }
        match self.authority_version.as_str() {
            "1.1" => (),
            "1.0" if self.kind == "direction" => (),
            "1.0" => return Err(UnsupportedScope),
            _ => return Err(UnsupportedVersion),
        }
        if self.issued == 0 || self.until == 0 {
            return Err(Malformed);
        }
        if self.issued >= self.until || self.until - self.issued > 172800 {
            return Err(UnsupportedScope);
        }
        if [
            &self.header,
            &self.policy_sha256,
            &self.model,
            &self.executable,
            &self.original_sha256,
            &self.request_sha256,
            &self.worker_sha256,
        ]
        .iter()
        .any(|v| !digest_valid(v) || v.bytes().all(|b| b == b'0'))
        {
            return Err(MissingConstraint);
        }
        if self.header != agree.header || self.negotiation_sha256 != agree.agreement {
            return Err(Stale);
        }
        if self.server != EXECUTABLE
            || self.executable != CONTROLLER
            || weight(&self.worker_role) != Some(self.model.as_str())
        {
            return Err(UnsupportedVersion);
        }
        Ok(())
    }
}

/// Relative and absolute clocks are supplied separately by the trusted host.
#[derive(Clone, Copy)]
pub struct Live<'a> {
    pub grant: &'a Grant,
    pub original: &'a [u8],
    pub request: &'a [u8],
    pub epoch_s: u64,
    pub monotonic_ns: u64,
}

#[derive(Clone, Copy)]
pub struct Budget {
    pub begin: u64,
    pub end: u64,
    pub limit: u64,
}

impl Budget {
    /// Model stages are timing checks only. They never authorize a knowledge lease.
    pub fn validate(self, phase: Phase, now: u64) -> Checked<()> {
        if [self.begin, self.end, self.limit, now].contains(&0) {
            return Err(Malformed);
        }
        if self.limit <= self.begin || self.end < self.limit || self.end - self.begin > 1800 * NS {
            return Err(UnsupportedScope);
        }
        if now < self.begin {
            return Err(Stale);
        }
        let cap = match phase {
            Phase::First => self.begin.saturating_add(180 * NS),
            Phase::Blind => now.saturating_add(360 * NS),
            Phase::Lookup => now.saturating_add(240 * NS),
            Phase::Evidence | Phase::Final => self.end,
        };
        if now >= self.limit || self.limit > cap {
            return Err(Timeout);
        }
        Ok(())
    }
}

#[derive(Clone)]
pub struct Ticket(Arc<()>);

enum Step {
    Open,
    LookedUp(String),
    Checked(String),
    Closed(Reason),
}

struct Attempt {
    ticket: Ticket,
    grant: Grant,
    side: Agreement,
    budget: Budget,
    last_ns: u64,
    last_s: u64,
    step: Step,
}

impl Attempt {
    fn confirm(&mut self, live: Live<'_>) -> Checked<()> {
        if let Step::Closed(reason) = self.step {
            return Err(reason);
        }
        if live.epoch_s == 0 || live.monotonic_ns == 0 {
            return Err(Malformed);
        }
        let g = &self.grant;
        if live.grant != g
            || live.monotonic_ns < self.last_ns
            || live.epoch_s < self.last_s
            || live.original.is_empty()
            || live.request.is_empty()
            || sha(live.original) != g.original_sha256
            || sha(live.request) != g.request_sha256
        {
            return Err(Stale);
        }
        if !(g.issued..g.until).contains(&live.epoch_s) {
            return Err(Expired);
        }
        if live.monotonic_ns >= self.budget.end.min(self.budget.limit) {
            return Err(Timeout);
        }
        self.last_ns = live.monotonic_ns;
        self.last_s = live.epoch_s;
        Ok(())
    }
}

/// One active handoff per owner. Persist the issuer's epoch high-water mark
/// across cold reopen. No proof, answer, citation or payload is cached here.
#[derive(Default)]
pub struct Boundary {
    authority: Authority,
    used: BTreeSet<String>,
    epochs: BTreeMap<u64, u64>,
    current: Option<Attempt>,
}

/// Only raw evidence checked against an independent producer readback.
/// The caller must keep the same host lock through transfer to the consumer.
pub struct Delivery<'a> {
    pub evidence: &'a [u8],
    pub correlation_id: String,
    pub negotiation_sha256: [String; 3],
}

impl Boundary {
    /// Always invalidate the previous reference *before* trying a new offer.
    pub fn start(
        &mut self,
        contract: &Contract,
        request: &[u8],
        producer: &[u8],
        consumer: &[u8],
        live: Live<'_>,
        budget: Budget,
    ) -> Checked<Ticket> {
        self.reopen();
        let agreement = contract.negotiate(request, producer, consumer)?;
        self.open(agreement, live, budget)
    }

    fn open(&mut self, side: Agreement, live: Live<'_>, budget: Budget) -> Checked<Ticket> {
        // Even a failed rebind must leave no usable old reference.
        self.reopen();
        if self.used.len() >= 4096 {
            return Err(Error);
        }
        if !self.used.insert(sha(side.correlation_id.as_bytes())) {
            return Err(Stale);
        }
        let g = live.grant;
        g.validate(&side)?;
        profile::registered(live.original, &g.kind)?;
        let scope = &g.binding.scope;
        if self
            .epochs
            .get(&scope.session)
            .is_some_and(|last| *last >= scope.epoch)
        {
            return Err(Stale);
        }
        self.authority.bind(g.binding.clone()).map_err(|_| Stale)?;
        self.epochs.insert(scope.session, scope.epoch);
        budget.validate(g.phase, live.monotonic_ns)?;
        let ticket = Ticket(Arc::new(()));
        let mut a = Attempt {
            ticket: ticket.clone(),
            grant: g.clone(),
            side,
            budget,
            last_ns: budget.begin,
            last_s: 0,
            step: Step::Open,
        };
        a.confirm(live)?;
        self.current = Some(a);
        Ok(ticket)
    }

    fn find(&mut self, t: &Ticket) -> Checked<&mut Attempt> {
        self.current
            .as_mut()
            .filter(|a| Arc::ptr_eq(&a.ticket.0, &t.0))
            .ok_or(Stale)
    }

    fn transition<T>(
        &mut self,
        t: &Ticket,
        l: Live<'_>,
        f: impl FnOnce(&mut Attempt) -> Checked<T>,
    ) -> Checked<T> {
        let a = self.find(t)?;
        let result = a.confirm(l).and_then(|_| f(a));
        if let Err(reason) = &result {
            a.step = Step::Closed(*reason);
        }
        result
    }

    /// Only prior to lookup. Never renew an old deadline or retry a delivery.
    /// Only the replacement ticket may accept callbacks, including cancellation.
    pub fn retry(&mut self, t: &Ticket, l: Live<'_>, limit: u64) -> Checked<Ticket> {
        self.transition(t, l, |a| {
            if !matches!(a.step, Step::Open) {
                return Err(Stale);
            }
            if limit > a.budget.limit || limit <= l.monotonic_ns {
                return Err(Timeout);
            }
            a.budget.limit = limit;
            a.ticket = Ticket(Arc::new(()));
            Ok(a.ticket.clone())
        })
    }

    pub fn lookup(&mut self, t: &Ticket, l: Live<'_>, evidence: &[u8]) -> Checked<()> {
        self.transition(t, l, |a| {
            if !matches!(a.step, Step::Open) {
                return Err(Stale);
            }
            check(evidence)?;
            let object: serde_json::Value =
                serde_json::from_slice(evidence).map_err(|_| Malformed)?;
            if object.as_object().ok_or(Malformed)?.is_empty() {
                return Err(MissingConstraint);
            }
            a.step = Step::LookedUp(sha(evidence));
            Ok(())
        })
    }

    /// Notification from the independent issuer. A digest is only a join key.
    /// A runtime cannot evaluate the business proof or assert its outcome.
    pub fn readback(
        &mut self,
        t: &Ticket,
        l: Live<'_>,
        observed: &[u8],
        verified_sha256: Option<&str>,
    ) -> Checked<()> {
        self.transition(t, l, |a| {
            let Step::LookedUp(key) = &a.step else {
                return Err(Stale);
            };
            if sha(observed) != *key {
                return Err(Stale);
            }
            if verified_sha256 != Some(key.as_str()) {
                return Err(Unverified);
            }
            a.step = Step::Checked(key.clone());
            Ok(())
        })
    }

    pub fn release<'a>(&mut self, t: &Ticket, l: Live<'_>, raw: &'a [u8]) -> Checked<Delivery<'a>> {
        self.transition(t, l, |a| {
            let Step::Checked(key) = &a.step else {
                return Err(Unverified);
            };
            if sha(raw) != *key {
                return Err(Stale);
            }
            a.step = Step::Closed(Stale);
            Ok(Delivery {
                evidence: raw,
                correlation_id: a.side.correlation_id.clone(),
                negotiation_sha256: a.side.agreement.clone(),
            })
        })
    }

    pub fn cancel(&mut self, t: &Ticket) -> Checked<()> {
        self.close(t, Cancelled)
    }
    /// Issuer withdrawal is binding-wide, including a replacement retry ticket.
    /// A late callback from a different generation cannot revoke this generation.
    pub fn withdraw(&mut self, binding: &Binding) -> Checked<()> {
        let a = self
            .current
            .as_ref()
            .filter(|a| &a.grant.binding == binding)
            .ok_or(Stale)?;
        let t = a.ticket.clone();
        self.revoke(&t)
    }
    pub fn revoke(&mut self, t: &Ticket) -> Checked<()> {
        self.close(t, Revoked)
    }
    fn close(&mut self, t: &Ticket, reason: Reason) -> Checked<()> {
        let a = self.find(t)?;
        if let Step::Closed(why) = a.step {
            return Err(why);
        }
        a.step = Step::Closed(reason);
        let b = a.grant.binding.clone();
        self.authority.revoke(&b).map_err(|_| Stale)
    }
    /// Local negative state only. Keep it with the issuer, never in a model,
    /// endpoint, public report or response. Save before releasing the host lock.
    pub fn checkpoint(&self) -> Checked<Vec<u8>> {
        serde_json::to_vec(&(1_u8, &self.used, &self.epochs)).map_err(|_| Error)
    }

    /// The long-lived host supplies its most recent sealed denial history and
    /// separately retained digest. This restores no grant or in-flight ticket.
    /// Missing or older snapshots must not be replaced with an empty store.
    pub fn after_restart(bytes: &[u8], current_sha256: &str) -> Checked<Self> {
        if bytes.is_empty() || bytes.len() > 1024 * 1024 || sha(bytes) != current_sha256 {
            return Err(Stale);
        }
        check(bytes)?;
        let (version, used, epochs): (u8, BTreeSet<String>, BTreeMap<u64, u64>) =
            serde_json::from_slice(bytes).map_err(|_| Malformed)?;
        if version != 1 {
            return Err(UnsupportedVersion);
        }
        if used.is_empty()
            || used.len() > 4096
            || epochs.len() > used.len()
            || epochs.is_empty()
            || epochs
                .iter()
                .any(|(session, epoch)| *session == 0 || *epoch == 0)
            || used
                .iter()
                .any(|k| !digest_valid(k) || k.bytes().all(|v| v == b'0'))
        {
            return Err(MissingConstraint);
        }
        let state = Self {
            used,
            epochs,
            ..Self::default()
        };
        if state.checkpoint()? != bytes {
            return Err(Malformed);
        }
        Ok(state)
    }

    pub fn reopen(&mut self) {
        if let Some(old) = self.current.take() {
            let _ = self.authority.revoke(&old.grant.binding);
        }
    }
}

#[cfg(test)]
extern crate self as ft25_interop;
#[cfg(test)]
mod sample;
#[cfg(test)]
mod tests;
