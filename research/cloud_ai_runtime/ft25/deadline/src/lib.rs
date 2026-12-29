//! Single-use observer for one already authorized, paired CPU dispatch.
//! Nothing here starts a worker, interprets a vote, or grants a retry.
use ft25_batch::SUPERVISOR;
use ft25_runtime::{
    authority::{Binding, Purpose},
    digest_valid, require, Checked,
};
use ft_lab::{
    scheduler::{digest, Lane, D1, D3},
    wire,
};
use serde::{Deserialize, Serialize};
use serde_json::{json, Value};

pub const VERSION: &str = "ft25-deadline/1";
const MS: u64 = 1_000_000;

#[derive(Debug, Clone, Copy, PartialEq, Eq, Deserialize, Serialize)]
#[serde(rename_all = "snake_case")]
pub enum Mode {
    Observe,
    Signal,
}

#[derive(Clone, Serialize)]
pub struct Context {
    pub mode: Mode,
    pub controller: String,
    pub boot: String,
    pub workers: String,
}

#[derive(Clone, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Offer {
    pub id: u64,
    pub binding: Binding,
    pub budget_ms: u64,
    pub body: String,
}

#[derive(Clone, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Leg {
    pub role: String,
    pub generation: u64,
    pub request: String,
    pub response: String,
}

#[derive(Clone, Deserialize)]
#[serde(tag = "status", rename_all = "snake_case", deny_unknown_fields)]
pub enum Wire {
    Returned {
        scope_digest: String,
        epoch: u64,
        rust_dispatch: bool,
        reuse: bool,
        input_digest: String,
        legs: Box<[Leg; 2]>,
    },
    Timeout {},
    Withdrawn {},
    Cancelled {},
    WorkerFailed {},
}

#[derive(Clone, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Callback {
    pub challenge: String,
    pub id: u64,
    pub binding: Binding,
    pub wire: Wire,
}

#[derive(Debug, PartialEq, Eq, Serialize)]
#[serde(rename_all = "snake_case")]
pub enum Outcome {
    Expired,
    Withdrawn,
    Cancelled,
    NativeTimeout,
    WorkerFailed,
    Observed,
}

#[derive(Debug, Serialize)]
pub struct Notice {
    pub challenge: String,
    pub id: u64,
    pub until_ns: u64,
    pub checked_ns: u64,
    pub outcome: Outcome,
    pub responses: Option<[String; 2]>,
}

// No Clone. Checking a callback or firing a timer permanently consumes
// the outstanding attempt, including when a check itself fails.
pub struct Prepared {
    context: Context,
    id: u64,
    binding: Binding,
    request: String,
    minted_ns: u64,
    budget_ms: u64,
    challenge: String,
}

pub struct Active {
    prepared: Prepared,
    received_ns: u64,
    until_ns: u64,
}

fn present(x: &str) -> bool {
    digest_valid(x) && x.bytes().any(|c| c != b'0')
}

impl Prepared {
    pub fn new(ctx: Context, offer: Offer, now: u64) -> Checked<Self> {
        let b = &offer.binding;
        b.validate()?;
        require(
            b.purpose == Purpose::Pair
                && [&ctx.boot, &ctx.controller, &ctx.workers, &b.permission]
                    .into_iter()
                    .all(|v| present(v)),
            "unbound",
        )?;
        require(
            offer.id > 0
                && now > 0
                && (1..=Lane::Pair.cap()).contains(&offer.budget_ms)
                && offer.body.len() <= 131072
                && wire::valid(Lane::Pair, &offer.body),
            "pair",
        )?;
        let parsed: Value = serde_json::from_str(&offer.body).map_err(|_| "pair")?;
        let source = parsed["state"].as_str().ok_or("state")?;
        require(digest(source) == b.source, "source")?;
        let request = digest(&offer.body);
        let challenge = digest(
            &json!([
                VERSION,
                SUPERVISOR,
                ctx,
                b.id(),
                offer.id,
                offer.budget_ms,
                request,
                now
            ])
            .to_string(),
        );
        Ok(Self {
            context: ctx,
            id: offer.id,
            binding: offer.binding,
            request,
            minted_ns: now,
            budget_ms: offer.budget_ms,
            challenge,
        })
    }

    pub fn challenge(&self) -> &str {
        &self.challenge
    }

    pub fn begin(self, challenge: &str, origin: u64, now: u64) -> Checked<Active> {
        require(challenge == self.challenge, "stale")?;
        require(self.minted_ns <= origin && origin <= now, "clock")?;
        let until_ns = origin.checked_add(self.budget_ms * MS).ok_or("overflow")?;
        Ok(Active {
            prepared: self,
            received_ns: now,
            until_ns,
        })
    }
}

impl Active {
    /// Only the diagnostic control waits for M22 instead of publishing its own timer.
    pub fn wait_ns(&self, now: u64) -> Checked<Option<u64>> {
        require(now >= self.received_ns, "clock")?;
        Ok((self.prepared.context.mode == Mode::Signal)
            .then_some(self.until_ns.saturating_sub(now)))
    }

    fn close(self, now: u64, outcome: Outcome, responses: Option<[String; 2]>) -> Checked<Notice> {
        require(now >= self.received_ns, "clock")?;
        let late = now >= self.until_ns;
        Ok(Notice {
            challenge: self.prepared.challenge,
            id: self.prepared.id,
            until_ns: self.until_ns,
            checked_ns: now,
            outcome: if late { Outcome::Expired } else { outcome },
            responses: if late { None } else { responses },
        })
    }

    pub fn expire(self, now: u64) -> Checked<Notice> {
        require(self.wait_ns(now)? == Some(0), "early_timer")?;
        self.close(now, Outcome::Expired, None)
    }

    pub fn callback(
        self,
        event: Callback,
        workers: Option<&str>,
        clock: impl FnOnce() -> Checked<u64>,
    ) -> Checked<Notice> {
        let p = &self.prepared;
        require(
            event.challenge == p.challenge && event.id == p.id && event.binding == p.binding,
            "stale",
        )?;
        let (outcome, responses) = match event.wire {
            Wire::Cancelled {} => (Outcome::Cancelled, None),
            Wire::Withdrawn {} => (Outcome::Withdrawn, None),
            Wire::WorkerFailed {} => (Outcome::WorkerFailed, None),
            Wire::Timeout {} => (Outcome::NativeTimeout, None),
            Wire::Returned {
                scope_digest,
                epoch,
                rust_dispatch,
                reuse,
                input_digest,
                legs,
            } => {
                require(
                    workers == Some(p.context.workers.as_str())
                        && scope_digest == p.binding.scope.identity()
                        && epoch == p.binding.scope.epoch
                        && rust_dispatch
                        && !reuse
                        && input_digest == p.request,
                    "provenance",
                )?;
                for (i, leg) in legs.iter().enumerate() {
                    require(
                        leg.role == [D1, D3][i]
                            && leg.generation == i as u64 + 1
                            && leg.request == p.request
                            && present(&leg.response),
                        "leg",
                    )?;
                }
                (Outcome::Observed, Some((*legs).map(|leg| leg.response)))
            }
        };
        // Sample only after live process, delivery and scope checks.
        self.close(clock()?, outcome, responses)
    }
}

#[cfg(test)]
mod tests;
