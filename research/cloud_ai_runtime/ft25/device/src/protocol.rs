//! Finite offline event traces. No identifiers from the trace are printed.
use crate::{ensure, Checked, Claim, Fault, Lane, Lease, Plan, Receipt, Scope, Snapshot, Stage};
use serde::Deserialize;

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Scenario {
    version: u8,
    simulation_only: bool,
    initial: Snapshot,
    plan: Plan,
    lane: Lane,
    until_ms: u64,
    events: Vec<Event>,
}

#[derive(Deserialize)]
#[serde(tag = "event", rename_all = "snake_case", deny_unknown_fields)]
enum Event {
    Sample {
        attempt: u8,
        stage: Stage,
        claim: Box<Claim>,
    },
    Fault {
        attempt: u8,
        at_ms: u64,
        reason: Fault,
    },
    Reap {
        attempt: u8,
        at_ms: u64,
        owner: Scope,
        stopped: bool,
        released: bool,
    },
    RetryCpu {
        fresh: Box<Snapshot>,
    },
}

pub fn run(data: &[u8]) -> Checked<Receipt> {
    ensure(!data.is_empty() && data.len() <= 256 * 1024, "size")?;
    let s: Scenario = serde_json::from_slice(data).map_err(|_| "invalid_trace")?;
    ensure(
        s.version == 1 && s.simulation_only && (1..=64).contains(&s.events.len()),
        "unsupported",
    )?;
    let mut lease = Lease::open(&s.initial, s.plan, s.lane, s.until_ms)?;
    for event in s.events {
        match event {
            Event::Sample {
                attempt,
                stage,
                claim,
            } => lease.sample(attempt, stage, &claim),
            Event::Fault {
                attempt,
                at_ms,
                reason,
            } => lease.fault(attempt, at_ms, reason),
            Event::Reap {
                attempt,
                at_ms,
                owner,
                stopped,
                released,
            } => lease.reap(attempt, at_ms, &owner, stopped, released),
            Event::RetryCpu { fresh } => lease.retry_cpu(&fresh),
        }
    }
    Ok(lease.receipt())
}
