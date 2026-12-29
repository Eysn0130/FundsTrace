//! Scopes are minted by the host after original-source registration. Every
//! decision and retrieval handoff rechecks the whole scope, including the
//! process-local session generation. Rebinding invalidates previous work.
use crate::{digest_valid, require, Checked};
use ft_lab::scheduler::{digest, Scope};
use serde::Deserialize;
use std::collections::BTreeMap;

pub const RUNTIME: &str = "8f397eac7127c276eace9273141d8e9f7a17d14523b9d3387db20cc2d503de51";

#[derive(Debug, Clone, Copy, PartialEq, Eq, Deserialize)]
#[serde(rename_all = "snake_case")]
pub enum Purpose {
    Single,
    Pair,
    Knowledge,
}

#[derive(Debug, Clone, PartialEq, Eq, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Binding {
    pub scope: Scope,
    pub purpose: Purpose,
    pub source: String,
    pub permission: String,
    pub runtime: String,
}

impl Binding {
    pub fn validate(&self) -> Checked<()> {
        let s = &self.scope;
        require(
            [s.session, s.epoch, s.case, s.revision, s.edition, s.grant]
                .iter()
                .all(|x| *x > 0)
                && digest_valid(&self.source)
                && digest_valid(&self.permission)
                && self.runtime == RUNTIME,
            "unbound",
        )
    }
    pub fn id(&self) -> String {
        let kind = match self.purpose {
            Purpose::Single => "single",
            Purpose::Pair => "pair",
            Purpose::Knowledge => "knowledge",
        };
        digest(&format!(
            "{kind}|{}|{}|{}|{}",
            self.scope.identity(),
            self.source,
            self.permission,
            self.runtime
        ))
    }
}

#[derive(Debug, Clone)]
struct Live {
    epoch: u64,
    current: Option<Binding>,
}

#[derive(Default)]
pub struct Authority {
    live: BTreeMap<u64, Live>,
}

impl Authority {
    pub fn bind(&mut self, b: Binding) -> Checked<()> {
        b.validate()?;
        let session = b.scope.session;
        let epoch = b.scope.epoch;
        match self.live.get(&session) {
            Some(l) => require(epoch > l.epoch, "old_generation")?,
            None => require(self.live.len() < 4096, "session_limit")?,
        }
        self.live.insert(
            session,
            Live {
                epoch,
                current: Some(b),
            },
        );
        Ok(())
    }

    pub fn active(&self, b: &Binding) -> Checked<()> {
        require(
            self.live
                .get(&b.scope.session)
                .and_then(|v| v.current.as_ref())
                == Some(b),
            "stale",
        )
    }

    pub fn revoke(&mut self, b: &Binding) -> Checked<()> {
        self.active(b)?;
        self.live.get_mut(&b.scope.session).ok_or("stale")?.current = None;
        Ok(())
    }
}

/// All absolute times are from Linux CLOCK_MONOTONIC. A retry consumes the
/// original budget and cannot turn a cancelled lease into an active one.
#[derive(Debug, Clone, Copy)]
pub struct Budget {
    pub begin: u64,
    pub end: u64,
    blind_end: Option<u64>,
}

pub const NS: u64 = 1_000_000_000;
impl Budget {
    pub fn from_provider(now: u64, end: u64) -> Checked<Self> {
        let begin = end.checked_sub(1800 * NS).ok_or("origin")?;
        require(
            begin <= now && now < end && now - begin < 180 * NS,
            "deadline",
        )?;
        Ok(Self {
            begin,
            end,
            blind_end: None,
        })
    }
    pub fn first(&self, now: u64, limit: u64) -> Checked<()> {
        require(
            self.begin <= now && now < limit && limit <= self.begin + 180 * NS,
            "first_deadline",
        )
    }
    pub fn blind(&mut self, now: u64, limit: u64) -> Checked<()> {
        let cut = self.blind_end.get_or_insert(limit);
        require(
            now >= self.begin
                && now < limit
                && limit <= self.end
                && limit <= *cut
                && limit - now <= 360 * NS,
            "blind_deadline",
        )?;
        *cut = limit;
        Ok(())
    }
    pub fn general(&self, now: u64, limit: u64) -> Checked<()> {
        require(
            self.begin <= now && now < limit && limit <= self.end,
            "deadline",
        )
    }
}

pub fn now_ns() -> Checked<u64> {
    let mut ts = libc::timespec {
        tv_sec: 0,
        tv_nsec: 0,
    };
    // SAFETY: ts is a writable timespec for this call, clock ID is fixed.
    require(
        unsafe { libc::clock_gettime(libc::CLOCK_MONOTONIC, &mut ts) } == 0,
        "clock",
    )?;
    let sec = u64::try_from(ts.tv_sec).map_err(|_| "clock")?;
    let nanos = u64::try_from(ts.tv_nsec).map_err(|_| "clock")?;
    sec.checked_mul(NS)
        .and_then(|t| t.checked_add(nanos))
        .ok_or("clock")
}
