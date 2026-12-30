//! One wave of independent, already authorized first-judge pairs.
//! Only a trusted host can issue offers. Every error retires this controller.
//! No answers, contexts, roles or authority transfer between owners.
mod receipt;
use ft25_runtime::{
    authority::{Authority, Binding, Purpose, NS},
    digest_valid, require, Checked,
};
use ft_lab::{
    scheduler::{admit, digest, Lane, D1, D3},
    wire,
};
use serde::Deserialize;
use serde_json::Value;
use std::collections::BTreeSet;

pub const VERSION: &str = "ft25-first-queue/1";
pub const PAIR_NS: u64 = 180 * NS;
pub const LOAD_NS: u64 = 120 * NS;
pub const MAX_FRAME: u64 = 2 << 20;

#[derive(Copy, Clone, Debug, Eq, PartialEq)]
pub enum Profile {
    Barrier,
    Ahead,
    Unit,
    Two,
    Three,
}

impl Profile {
    pub fn named(name: &str) -> Checked<Self> {
        match name {
            "barrier" => Ok(Self::Barrier),
            "ahead" => Ok(Self::Ahead),
            "unit" => Ok(Self::Unit),
            "two" => Ok(Self::Two),
            "three" => Ok(Self::Three),
            _ => Err("unsupported"),
        }
    }

    pub fn layout(self) -> &'static [(&'static str, u8)] {
        match self {
            Self::Barrier | Self::Ahead => &[(D1, 1), (D3, 3)],
            Self::Unit => &[(D1, 1), (D3, 1)],
            Self::Two => &[(D1, 1), (D3, 1), (D3, 1)],
            Self::Three => &[(D1, 1), (D3, 1), (D3, 1), (D3, 1)],
        }
    }

    /// Never subtract shared pages. Only anonymous memory of individually
    /// re-attested live native children is already charged in the envelope.
    pub fn check(self, total_mib: u64, charged_mib: u64, live_anon_mib: u64) -> Checked<()> {
        require(
            charged_mib
                .checked_add(1024)
                .is_some_and(|v| v <= total_mib),
            "pressure",
        )?;
        let roles: Vec<_> = self.layout().iter().map(|(role, _)| *role).collect();
        let other = charged_mib.checked_sub(live_anon_mib).ok_or("accounting")?;
        require(admit(total_mib, other, &roles), "insufficient_memory")
    }
}

#[derive(Deserialize, Debug, Clone)]
#[serde(deny_unknown_fields)]
pub struct Offer {
    pub id: u64,
    pub binding: Binding,
    pub body: String,
    pub request: String,
}

impl Offer {
    fn validate(&self) -> Checked<()> {
        let b = &self.binding;
        b.validate()?;
        require(
            b.purpose == Purpose::Pair
                && b.permission.bytes().any(|x| x != b'0')
                && self.body.len() <= 131072
                && digest(&self.body) == self.request
                && wire::valid(Lane::Pair, &self.body),
            "invalid_request",
        )?;
        let x: Value = serde_json::from_str(&self.body).map_err(|_| "body")?;
        require(
            digest(x["state"].as_str().ok_or("state")?) == b.source,
            "changed_source",
        )
    }
}

#[derive(Deserialize, Debug)]
#[serde(deny_unknown_fields)]
pub struct Wave {
    pub boot: String,
    pub sequence: u64,
    pub origin_ns: u64,
    pub end_ns: u64,
    pub offers: Vec<Offer>,
}

#[derive(Clone, Debug, PartialEq, Eq)]
pub struct Ticket {
    pub row: usize,
    pub slot: usize,
    pub turn: u64,
    pub id: u64,
    pub binding: String,
    pub request: String,
    pub sent_ns: u64,
    pub boot: String,
}

pub struct Leg {
    pub ticket: Ticket,
    pub received_ns: u64,
    pub result: Value,
}

struct Pair {
    offer: Offer,
    legs: [Option<Leg>; 2],
    retired: bool,
}

pub struct Ready {
    pub id: u64,
    pub binding: String,
    pub request: String,
    pub legs: [Leg; 2],
}

pub struct Controller {
    profile: Profile,
    boot: String,
    authority: Authority,
    sequence: u64,
    last_id: u64,
    end_ns: u64,
    last_ns: u64,
    next: [usize; 2],
    rows: Vec<Pair>,
    pending: Vec<Option<Ticket>>,
    done: usize,
    stopped: bool,
}

impl Controller {
    pub fn new(profile: Profile, boot: String) -> Checked<Self> {
        require(
            digest_valid(&boot) && boot.bytes().any(|v| v != b'0'),
            "boot",
        )?;
        Ok(Self {
            profile,
            boot,
            authority: Authority::default(),
            sequence: 0,
            last_id: 0,
            end_ns: 0,
            last_ns: 0,
            next: [0, 0],
            rows: Vec::new(),
            pending: vec![None; profile.layout().len()],
            done: 0,
            stopped: false,
        })
    }

    pub fn complete(&self) -> bool {
        !self.stopped && self.done == self.rows.len() && self.pending.iter().all(Option::is_none)
    }

    pub fn end_ns(&self) -> u64 {
        self.end_ns
    }

    pub fn current(&mut self, now: u64) -> Checked<()> {
        require(!self.stopped, "withdrawn")?;
        self.stopped = true;
        require(now >= self.last_ns, "clock")?;
        require(now < self.end_ns, "timeout")?;
        self.last_ns = now;
        self.stopped = false;
        Ok(())
    }

    pub fn begin(&mut self, w: Wave, now: u64) -> Checked<()> {
        require(self.complete(), "pending")?;
        self.stopped = true;
        require(
            w.boot == self.boot && w.sequence == self.sequence.checked_add(1).ok_or("sequence")?,
            "reopen",
        )?;
        require(
            self.last_ns <= w.origin_ns
                && w.origin_ns <= now
                && now < w.end_ns
                && w.end_ns.checked_sub(w.origin_ns) == Some(PAIR_NS),
            "deadline",
        )?;
        require(matches!(w.offers.len(), 3 | 6), "owners")?;
        let mut sessions = BTreeSet::new();
        self.rows.clear();
        for offer in w.offers {
            offer.validate()?;
            require(
                offer.id > self.last_id && sessions.insert(offer.binding.scope.session),
                "duplicate",
            )?;
            self.authority.bind(offer.binding.clone())?;
            self.last_id = offer.id;
            self.rows.push(Pair {
                offer,
                legs: [None, None],
                retired: false,
            });
        }
        self.last_ns = now;
        self.end_ns = w.end_ns;
        self.sequence = w.sequence;
        self.done = 0;
        self.next = [0, 0];
        self.stopped = false;
        Ok(())
    }

    pub fn cancel(&mut self, id: u64) -> Checked<()> {
        require(
            !self.stopped && self.rows.iter().any(|p| p.offer.id == id && !p.retired),
            "stale",
        )?;
        self.stopped = true;
        Ok(())
    }

    pub fn withdraw(&mut self, binding: &Binding) -> Checked<()> {
        require(!self.stopped, "withdrawn")?;
        self.authority.revoke(binding)?;
        self.stopped = true;
        Ok(())
    }

    /// Slot zero belongs only to D1. All other processes serve the same
    /// independently authorized D3 FIFO. Exactly one outstanding call per slot.
    pub fn take(&mut self, slot: usize, now: u64) -> Checked<Option<(Ticket, &str)>> {
        self.current(now)?;
        let pending = self.pending.get_mut(slot).ok_or("slot")?;
        let side = usize::from(slot > 0);
        let row = self.next[side];
        if pending.is_some()
            || row == self.rows.len()
            || self.profile == Profile::Barrier && row > self.done
        {
            return Ok(None);
        }
        let pair = &self.rows[row];
        let offer = &pair.offer;
        self.authority.active(&offer.binding)?;
        require(!pair.retired && pair.legs[side].is_none(), "replayed")?;
        let t = Ticket {
            row,
            slot,
            turn: self.sequence,
            id: offer.id,
            binding: offer.binding.id(),
            request: offer.request.clone(),
            sent_ns: now,
            boot: self.boot.clone(),
        };
        *pending = Some(t.clone());
        self.next[side] += 1;
        self.last_ns = now;
        Ok(Some((t, &offer.body)))
    }

    /// Match an attested private worker callback. Consume the command once.
    /// Never return a half pair. Recheck the original grant at each arrival.
    pub fn receive(&mut self, leg: Leg, now: u64) -> Checked<Option<Ready>> {
        self.current(now)?;
        self.stopped = true;
        let t = &leg.ticket;
        let expected = self
            .pending
            .get_mut(t.slot)
            .ok_or("slot")?
            .take()
            .ok_or("unsolicited")?;
        require(
            *t == expected
                && leg.received_ns >= t.sent_ns
                && leg.received_ns <= now
                && leg.result["request"] == t.request,
            "callback",
        )?;
        self.last_ns = now;
        let pair = self.rows.get_mut(t.row).ok_or("row")?;
        let side = usize::from(t.slot > 0);
        let offer = &pair.offer;
        self.authority.active(&offer.binding)?;
        require(
            !pair.retired
                && pair.legs[side].is_none()
                && t.binding == offer.binding.id()
                && t.request == offer.request
                && t.id == offer.id,
            "replayed",
        )?;
        receipt::validate(&leg, offer)?;
        pair.legs[side] = Some(leg);
        if pair.legs.iter().any(Option::is_none) {
            self.stopped = false;
            return Ok(None);
        }
        let [a, b] = std::mem::take(&mut pair.legs);
        let ready = Ready {
            id: offer.id,
            binding: offer.binding.id(),
            request: offer.request.clone(),
            legs: [a.ok_or("d1")?, b.ok_or("d3")?],
        };
        self.authority.revoke(&offer.binding)?;
        self.done += 1;
        pair.retired = true;
        self.stopped = false;
        Ok(Some(ready))
    }
}
