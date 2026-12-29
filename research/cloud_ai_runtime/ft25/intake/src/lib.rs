//! Presentation of pending embedding work to an unmodified M22 queue.
//! The producer holds ticket metadata, never a vector, decision or permission
//! to retry a refused request. The host retains the original input bytes.
use ft25_batch::SUPERVISOR;
use ft25_runtime::{
    authority::{Authority, Binding, Purpose},
    digest_valid, require, Checked,
};
use ft_lab::{
    attestation::{weight, EXECUTABLE},
    scheduler::{digest, Lane, E, MAX_JOBS},
};
use serde::{Deserialize, Serialize};
use serde_json::json;
use std::collections::{BTreeMap, VecDeque};

pub const VERSION: &str = "ft25-intake/1";
const MS: u64 = 1_000_000;

#[derive(Debug, Clone, Copy, Eq, PartialEq, Serialize, Deserialize)]
#[serde(rename_all = "snake_case")]
pub enum Mode {
    Eager,
    Window,
}

#[derive(Debug, Clone, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Offer {
    pub ticket: u64,
    pub lane: Lane,
    pub binding: Binding,
    pub request: String,
}

#[derive(Debug, Clone, Serialize, Eq, PartialEq)]
pub struct Dispatch {
    pub ticket: u64,
    pub physical: u64,
    pub challenge: String,
    pub arrival_ns: u64,
    pub issue_ns: u64,
    pub until_ns: u64,
}

#[derive(Debug, Deserialize)]
#[serde(tag = "status", rename_all = "snake_case", deny_unknown_fields)]
pub enum Wire {
    Busy {},
    Ok {
        epoch: u64,
        generation: u64,
        rust_dispatch: bool,
        reuse: bool,
        scope_digest: String,
        request: String,
        input_digest: String,
        response: String,
    },
}

#[derive(Debug, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Observed {
    pub ticket: u64,
    pub physical: u64,
    pub challenge: String,
    pub binding: Binding,
    pub wire: Wire,
}

#[derive(Debug, Clone, Copy, Eq, PartialEq, Serialize)]
pub struct Counts {
    pub offered: usize,
    pub waiting: usize,
    pub in_flight: usize,
    pub returned: usize,
    pub busy: usize,
    pub withdrawn: usize,
}

#[derive(Debug, Serialize, Eq, PartialEq)]
pub struct Retired {
    pub ticket: u64,
    pub physical: Option<u64>,
}

#[derive(Debug, Serialize)]
pub struct Transfer {
    pub retired: Retired,
    pub next: Option<Dispatch>,
    pub response: Option<String>,
}

#[derive(Clone)]
pub struct Context {
    pub controller: String,
    pub boot: String,
    pub worker: String,
    pub mode: Mode,
}

fn present(s: &str) -> bool {
    digest_valid(s) && s.bytes().any(|b| b != b'0')
}

fn tag(lane: Lane) -> Checked<&'static str> {
    match lane {
        Lane::Index => Ok("index"),
        Lane::Lookup => Ok("lookup"),
        _ => Err("role"),
    }
}

impl Context {
    pub fn permission(&self, o: &Offer, arrival_ns: u64) -> Checked<String> {
        let b = &o.binding;
        Ok(digest(
            &json!([
                VERSION,
                self.controller,
                self.boot,
                self.worker,
                self.mode,
                SUPERVISOR,
                EXECUTABLE,
                E,
                weight(E).ok_or("weight")?,
                tag(o.lane)?,
                b.scope.identity(),
                b.source,
                b.runtime,
                o.request,
                arrival_ns
            ])
            .to_string(),
        ))
    }

    fn check(&self, offer: &Offer, arrival_ns: u64) -> Checked<()> {
        let b = &offer.binding;
        b.validate()?;
        require(
            b.purpose == Purpose::Knowledge
                && present(&b.source)
                && present(&offer.request)
                && self.permission(offer, arrival_ns)? == b.permission,
            "issuance",
        )
    }
}

struct Pending {
    binding: Binding,
    lane: Lane,
    deferred: VecDeque<Offer>,
}

struct Active {
    grant: Dispatch,
    offer: Offer,
}

/// One bounded presentation. A new binding needs a new presentation.
/// Never reopen a retired queue or repurpose a late callback.
pub struct Intake {
    context: Context,
    arrival: u64,
    now: u64,
    next_id: u64,
    hosts: BTreeMap<u64, Pending>,
    active: BTreeMap<u64, Active>,
    authority: Authority,
    totals: Counts,
}

impl Intake {
    pub fn open(
        context: Context,
        origin_ns: u64,
        offers: Vec<Offer>,
        now: u64,
    ) -> Checked<(Self, Vec<Dispatch>)> {
        require(
            present(&context.boot) && present(&context.controller) && present(&context.worker),
            "identity",
        )?;
        require(origin_ns > 0 && origin_ns <= now, "clock")?;
        require(
            !offers.is_empty() && offers.len() <= MAX_JOBS * 2,
            "bounded_producer",
        )?;
        let mut state = Self {
            context,
            arrival: origin_ns,
            now,
            // Physical ID 1 was consumed by the measured cold lookup.
            next_id: 2,
            hosts: BTreeMap::new(),
            active: BTreeMap::new(),
            authority: Authority::default(),
            totals: Counts {
                offered: offers.len(),
                waiting: 0,
                in_flight: 0,
                returned: 0,
                busy: 0,
                withdrawn: 0,
            },
        };
        let mut first = Vec::new();
        let mut index = 0;
        for (pos, offer) in offers.into_iter().enumerate() {
            require(offer.ticket == pos as u64 + 1, "ticket_order")?;
            state.context.check(&offer, origin_ns)?;
            require(now < state.until(offer.lane)?, "timeout")?;
            let session = offer.binding.scope.session;
            if offer.lane == Lane::Index {
                index += 1;
                require(index <= MAX_JOBS, "index_limit")?;
            }
            if let Some(owner) = state.hosts.get_mut(&session) {
                require(
                    owner.binding == offer.binding && owner.lane == offer.lane,
                    "conflict",
                )?;
                if state.context.mode == Mode::Window && owner.lane == Lane::Index {
                    owner.deferred.push_back(offer);
                    state.totals.waiting += 1;
                    continue;
                }
            } else {
                state.authority.bind(offer.binding.clone())?;
                state.hosts.insert(
                    session,
                    Pending {
                        binding: offer.binding.clone(),
                        lane: offer.lane,
                        deferred: VecDeque::new(),
                    },
                );
            }
            first.push(state.issue(offer)?);
        }
        require(
            state.context.mode != Mode::Window || first.len() <= MAX_JOBS,
            "capacity",
        )?;
        state.balance()?;
        Ok((state, first))
    }

    fn until(&self, lane: Lane) -> Checked<u64> {
        self.arrival
            .checked_add(lane.cap() * MS)
            .ok_or("deadline_overflow")
    }

    fn issue(&mut self, offer: Offer) -> Checked<Dispatch> {
        self.authority.active(&offer.binding)?;
        let end = self.until(offer.lane)?;
        require(self.now < end, "timeout")?;
        let grant = Dispatch {
            ticket: offer.ticket,
            physical: self.next_id,
            challenge: digest(
                &json!([
                    VERSION,
                    offer.binding.id(),
                    self.context.worker,
                    self.context.boot,
                    offer.request,
                    offer.ticket,
                    self.next_id,
                    self.arrival,
                    end
                ])
                .to_string(),
            ),
            arrival_ns: self.arrival,
            issue_ns: self.now,
            until_ns: end,
        };
        self.next_id += 1;
        self.totals.in_flight += 1;
        require(
            self.active
                .insert(
                    offer.ticket,
                    Active {
                        grant: grant.clone(),
                        offer,
                    },
                )
                .is_none(),
            "duplicate_ticket",
        )?;
        Ok(grant)
    }

    fn balance(&self) -> Checked<()> {
        let t = self.totals;
        require(
            t.in_flight == self.active.len()
                && t.waiting == self.hosts.values().map(|s| s.deferred.len()).sum::<usize>()
                && t.offered == t.waiting + t.in_flight + t.returned + t.busy + t.withdrawn,
            "accounting",
        )
    }

    pub fn counts(&self) -> Counts {
        self.totals
    }

    pub fn finish(&self) -> Checked<Counts> {
        self.balance()?;
        require(
            self.active.is_empty() && self.totals.waiting == 0,
            "unfinished",
        )?;
        Ok(self.totals)
    }

    pub fn observe(&mut self, receipt: Observed, worker: &str, now: u64) -> Checked<Transfer> {
        require(self.now <= now, "clock")?;
        self.now = now;
        self.authority.active(&receipt.binding)?;
        let active = self.active.get(&receipt.ticket).ok_or("not_in_flight")?;
        let o = &active.offer;
        let d = &active.grant;
        require(
            receipt.binding == o.binding
                && self.context.worker == worker
                && d.physical == receipt.physical
                && d.challenge == receipt.challenge,
            "stale",
        )?;
        require(now < d.until_ns, "timeout")?;
        let session = o.binding.scope.session;
        let response = match receipt.wire {
            Wire::Ok {
                scope_digest,
                epoch,
                generation,
                rust_dispatch,
                reuse,
                request,
                input_digest,
                response,
            } => {
                require(
                    epoch == o.binding.scope.epoch
                        && generation == 1
                        && rust_dispatch
                        && !reuse
                        && scope_digest == o.binding.scope.identity()
                        && request == o.request
                        && input_digest == o.request
                        && present(&response),
                    "unbound_result",
                )?;
                Some(response)
            }
            Wire::Busy {} => None,
        };
        // A refused job cannot unlock more indexing for this owner.
        let owner = self.hosts.get_mut(&session).ok_or("owner")?;
        require(
            response.is_some() || owner.deferred.is_empty(),
            "backpressure",
        )?;
        self.active.remove(&receipt.ticket);
        self.totals.in_flight -= 1;
        if response.is_some() {
            self.totals.returned += 1;
        } else {
            self.totals.busy += 1;
        }
        let next = if let Some(fresh) = owner.deferred.pop_front() {
            self.totals.waiting -= 1;
            Some(self.issue(fresh)?)
        } else {
            None
        };
        self.balance()?;
        Ok(Transfer {
            retired: Retired {
                ticket: receipt.ticket,
                physical: Some(receipt.physical),
            },
            next,
            response,
        })
    }

    pub fn withdraw(&mut self, binding: &Binding) -> Checked<Vec<Retired>> {
        self.authority.revoke(binding)?;
        let mut removed = Vec::new();
        self.active.retain(|&ticket, v| {
            if &v.offer.binding != binding {
                return true;
            }
            removed.push(Retired {
                ticket,
                physical: Some(v.grant.physical),
            });
            false
        });
        self.totals.in_flight -= removed.len();
        let owner = self.hosts.remove(&binding.scope.session).ok_or("owner")?;
        self.totals.waiting -= owner.deferred.len();
        removed.extend(owner.deferred.into_iter().map(|o| Retired {
            ticket: o.ticket,
            physical: None,
        }));
        self.totals.withdrawn += removed.len();
        self.balance()?;
        Ok(removed)
    }
}

#[cfg(test)]
mod tests;
