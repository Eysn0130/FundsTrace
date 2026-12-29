//! Opt-in CPU lookup packing. Only an already authorized three-input
//! group is eligible. A group is never a grant to run or reuse another.
mod response;

use ft25_runtime::{
    authority::{Authority, Binding, Purpose, NS},
    digest_valid, require, Checked,
};
use ft_lab::{
    attestation::weight,
    scheduler::{digest, Lane, E},
    wire,
};
pub use response::{Exchange, Proof};
use serde::Deserialize;
use serde_json::json;
use std::collections::BTreeSet;

pub const VERSION: &str = "ft25-lookup-cohort/1";
pub const SUPERVISOR: &str = "4cc957b098534edec7d8cfcc37635b05895675ce877cc94612d8ae6d6f0fe9f3";

#[derive(Clone, Copy, Debug, Eq, PartialEq, Deserialize)]
#[serde(rename_all = "snake_case")]
pub enum Mode {
    Single,
    Packed,
}

impl Mode {
    pub fn name(self) -> &'static str {
        match self {
            Self::Single => "single",
            Self::Packed => "packed",
        }
    }
}

fn present(x: &str) -> bool {
    digest_valid(x) && x.bytes().any(|b| b != b'0')
}

/// The trusted parent binds one live source registration, one current
/// lookup issuance, one worker birth and one ordered list of input digests.
/// No defaults or deserialized capability from a model response.
#[derive(Clone, Debug, Deserialize, Eq, PartialEq)]
#[serde(deny_unknown_fields)]
pub struct Owner {
    pub binding: Binding,
    pub version: String,
    pub boot: String,
    pub issuance: String,
    pub source_index: String,
    pub source_scope: String,
    pub issued: u64,
    pub expires: u64,
    pub worker: String,
    pub model: String,
    pub role: String,
    pub supervisor: String,
    pub binary: String,
}

impl Owner {
    pub fn permission(&self, mode: Mode, plan: &[String]) -> String {
        digest(
            &json!([
                self.version,
                mode.name(),
                self.binding.scope.identity(),
                self.binding.source,
                self.binding.runtime,
                self.boot,
                self.issuance,
                self.source_index,
                self.source_scope,
                self.issued,
                self.expires,
                self.worker,
                self.model,
                self.role,
                self.supervisor,
                self.binary,
                plan
            ])
            .to_string(),
        )
    }

    fn validate(&self, host: &Session, plan: &[String], now: u64) -> Checked<()> {
        self.binding.validate()?;
        require(
            self.version == VERSION
                && self.boot == host.boot
                && self.binary == host.binary
                && self.supervisor == SUPERVISOR
                && self.role == "lookup"
                && Some(self.model.as_str()) == weight(E)
                && self.binding.purpose == Purpose::Knowledge
                && present(&self.binding.source)
                && present(&self.issuance)
                && present(&self.source_index)
                && present(&self.source_scope)
                && present(&self.worker),
            "scope",
        )?;
        require(
            self.issued > 0
                && self.issued <= now
                && now < self.expires
                && self.expires - self.issued <= 300 * NS,
            "expired",
        )?;
        require(
            !plan.is_empty()
                && plan.len() <= 64
                && plan.iter().all(|s| present(s))
                && plan.iter().collect::<BTreeSet<_>>().len() == plan.len()
                && self.permission(host.mode, plan) == self.binding.permission,
            "permission",
        )
    }
}

struct Request {
    body: String,
    inputs: Vec<String>,
}

struct Pending {
    ticket: String,
    until: u64,
    jobs: Vec<Request>,
    next: usize,
    received: Vec<Proof>,
}

struct Registration {
    owner: Owner,
    plan: Vec<String>,
    at: usize,
    pending: Option<Pending>,
    used: BTreeSet<String>,
    previous_ns: u64,
}

pub struct Session {
    binary: String,
    boot: String,
    mode: Mode,
    grants: Authority,
    active: Option<Registration>,
}

#[derive(Debug)]
pub struct Next {
    pub ticket: String,
    pub body: Option<String>,
}

fn request(input: &[String]) -> Checked<Request> {
    let body = json!({"model": E,"input": input}).to_string();
    require(wire::valid(Lane::Lookup, &body), "native_request")?;
    Ok(Request {
        body,
        inputs: input.iter().map(|v| digest(v)).collect(),
    })
}

impl Session {
    pub fn new(binary: String, boot: String, mode: Mode) -> Checked<Self> {
        require(present(&boot) && present(&binary), "identity")?;
        Ok(Self {
            binary,
            boot,
            mode,
            grants: Authority::default(),
            active: None,
        })
    }

    pub fn bind(&mut self, owner: Owner, plan: Vec<String>, now: u64) -> Checked<()> {
        require(self.active.is_none(), "busy")?;
        owner.validate(self, &plan, now)?;
        self.grants.bind(owner.binding.clone())?;
        self.active = Some(Registration {
            owner,
            plan,
            at: 0,
            pending: None,
            used: BTreeSet::new(),
            previous_ns: now,
        });
        Ok(())
    }

    pub fn withdraw(&mut self, owner: &Owner) -> Checked<()> {
        require(
            self.active.as_ref().is_some_and(|r| r.owner == *owner),
            "stale_owner",
        )?;
        self.active = None;
        self.grants.revoke(&owner.binding)
    }

    /// Confirm current authority and time. An unrelated old callback has
    /// no power over a newer registration. A changed current grant invalidates
    /// all its pending rows. A clock regression cannot resurrect a consumed row.
    fn transition<T>(
        &mut self,
        live: &Owner,
        ticket: Option<&str>,
        now: u64,
        apply: impl FnOnce(&mut Registration) -> Checked<T>,
    ) -> Checked<T> {
        let state = self.active.as_mut().ok_or("stale_owner")?;
        if let Some(key) = ticket {
            require(
                state.pending.as_ref().is_some_and(|v| v.ticket == key),
                "stale_ticket",
            )?;
        }
        let result = (|| {
            require(state.owner == *live, "binding_changed")?;
            self.grants.active(&live.binding)?;
            require(
                now >= state.previous_ns
                    && now < live.expires
                    && state.pending.as_ref().is_none_or(|p| now < p.until),
                "deadline",
            )?;
            state.previous_ns = now;
            apply(state)
        })();
        if result.is_err() {
            let owner = state.owner.clone();
            self.withdraw(&owner)?;
        }
        result
    }

    pub fn start(
        &mut self,
        live: &Owner,
        inputs: [String; 3],
        until: u64,
        now: u64,
    ) -> Checked<Next> {
        let mode = self.mode;
        let boot = self.boot.clone();
        self.transition(live, None, now, |s| {
            require(s.pending.is_none() && s.at < s.plan.len(), "position")?;
            require(
                now < until && until <= live.expires && until - now <= 240 * NS,
                "deadline",
            )?;
            // A conservative byte ceiling precedes the native tokenizer.
            // It cannot authorize a request rejected by that tokenizer.
            require(
                inputs
                    .iter()
                    .all(|v| !v.trim().is_empty() && v.len() <= 2048)
                    && inputs.iter().map(|v| v.len() + 1).sum::<usize>() <= 2048,
                "input_size",
            )?;
            let body = serde_json::to_string(&inputs).map_err(|_| "inputs")?;
            require(
                s.plan[s.at] == digest(&body) && inputs.iter().all(|v| s.used.insert(digest(v))),
                "input_order",
            )?;
            let ticket =
                digest(&json!([boot, live.binding.id(), s.at, s.plan[s.at], until]).to_string());
            let jobs = inputs
                .chunks(if mode == Mode::Packed { 3 } else { 1 })
                .map(request)
                .collect::<Checked<Vec<_>>>()?;
            let first = jobs[0].body.clone();
            s.pending = Some(Pending {
                ticket: ticket.clone(),
                until,
                jobs,
                next: 0,
                received: Vec::new(),
            });
            s.at += 1;
            Ok(Next {
                ticket,
                body: Some(first),
            })
        })
    }

    /// Consume one native completion. An incomplete singleton sequence
    /// cannot be released, even if the first or second lookup succeeded.
    pub fn observe(
        &mut self,
        live: &Owner,
        ticket: &str,
        exchange: &Exchange,
        now: u64,
    ) -> Checked<Next> {
        self.transition(live, Some(ticket), now, |s| {
            let p = s.pending.as_mut().ok_or("stale_ticket")?;
            let job = p.jobs.get(p.next).ok_or("duplicate")?;
            require(
                exchange.status == "ok"
                    && exchange.rust_dispatch
                    && !exchange.reuse
                    && exchange.worker == live.worker
                    && exchange.scope_digest == live.binding.scope.identity()
                    && exchange.epoch == live.binding.scope.epoch
                    && exchange.input_digest == exchange.request
                    && exchange.request == digest(&job.body),
                "dispatch",
            )?;
            let rows = response::rows(exchange, p.received.len(), &job.inputs)?;
            p.received.extend(rows);
            p.next += 1;
            Ok(Next {
                ticket: p.ticket.clone(),
                body: p.jobs.get(p.next).map(|x| x.body.clone()),
            })
        })
    }

    /// The private host may only use an ordered complete proof list
    /// after checking the still-current original source, grant and worker.
    /// No reference, rank, verdict or write permission comes from the model.
    pub fn release(&mut self, live: &Owner, ticket: &str, now: u64) -> Checked<Vec<Proof>> {
        self.transition(live, Some(ticket), now, |s| {
            let p = s.pending.take().ok_or("stale_ticket")?;
            require(
                p.next == p.jobs.len() && p.received.len() == 3,
                "incomplete",
            )?;
            Ok(p.received)
        })
    }

    pub fn cancel(&mut self, live: &Owner, ticket: &str) -> Checked<()> {
        let s = self.active.as_ref().ok_or("stale_owner")?;
        require(
            s.pending.as_ref().is_some_and(|p| p.ticket == ticket),
            "stale_ticket",
        )?;
        self.withdraw(live)
    }

    /// A failed process check or invalid protocol record invalidates any
    /// current in-flight data before the next record can be processed.
    pub fn invalidate(&mut self) -> Checked<()> {
        if let Some(r) = &self.active {
            self.withdraw(&r.owner.clone())?;
        }
        Ok(())
    }
}

/// A source index and its consumers must refer to the same complete
/// original and edition. Use distinct M22 sessions for the two lanes.
pub fn index_proof(
    owner: &Owner,
    origin: &ft_lab::scheduler::Scope,
    items: &[String; 3],
    wire: &Exchange,
) -> Checked<Vec<Proof>> {
    let target = &owner.binding.scope;
    require(
        origin.session > 0
            && origin.session != target.session
            && origin.identity() == owner.source_scope
            && origin.case == target.case
            && origin.epoch == target.epoch
            && origin.edition == target.edition
            && origin.revision == target.revision
            && origin.canvas == target.canvas
            && origin.grant == target.grant,
        "index_binding",
    )?;
    let originals = serde_json::to_string(items).map_err(|_| "index_inputs")?;
    let req = request(items)?;
    require(
        digest(&originals) == owner.binding.source
            && wire.status == "ok"
            && wire.scope_digest == origin.identity()
            && wire.epoch == origin.epoch
            && wire.worker == owner.worker
            && wire.rust_dispatch
            && !wire.reuse
            && wire.request == digest(&req.body)
            && wire.input_digest == wire.request
            && wire.response == owner.source_index,
        "source",
    )?;
    response::rows(wire, 0, &req.inputs)
}

#[cfg(test)]
mod tests;
