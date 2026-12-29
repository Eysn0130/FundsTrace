//! Single-owner admission and authority. Only a trusted synthetic issuer may submit.
use serde::Deserialize;
use sha2::{Digest, Sha256};
use std::{
    collections::{BTreeMap, HashMap, VecDeque},
    time::{Duration, Instant},
};

pub const D1: &str = "d1-2b";
pub const D3: &str = "d3-nano";
pub const Q: &str = "qwen35-9b";
pub const E: &str = "qwen3-embedding-06b";
pub const MAX_JOBS: usize = 128;

#[derive(Copy, Clone, Debug, Deserialize, PartialEq, Eq)]
#[serde(rename_all = "snake_case")]
pub enum Lane {
    Chat,
    Lookup,
    Review,
    Pair,
    Index,
}
impl Lane {
    pub fn priority(self) -> usize {
        match self {
            Self::Chat | Self::Lookup => 0,
            Self::Review | Self::Pair => 1,
            Self::Index => 2,
        }
    }
    pub fn roles(self) -> &'static [&'static str] {
        match self {
            Self::Chat | Self::Review => &[Q],
            Self::Lookup | Self::Index => &[E],
            Self::Pair => &[D1, D3],
        }
    }
    pub fn cap(self) -> u64 {
        match self {
            Self::Pair => 180000,
            Self::Review => 360000,
            Self::Chat => 600000,
            Self::Lookup => 240000,
            Self::Index => 600000,
        }
    }
}

#[derive(Clone, Debug, PartialEq, Eq, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Scope {
    pub session: u64,
    pub epoch: u64,
    pub case: u64,
    pub revision: u64,
    pub edition: u64,
    pub canvas: u64,
    pub grant: u64,
}
impl Scope {
    pub fn identity(&self) -> String {
        digest(
            &serde_json::to_string(&[
                self.session,
                self.epoch,
                self.case,
                self.revision,
                self.edition,
                self.canvas,
                self.grant,
            ])
            .unwrap(),
        )
    }
}

#[derive(Clone)]
pub struct Job {
    pub id: u64,
    pub lane: Lane,
    pub scope: Scope,
    pub body: String,
    pub arrived: Instant,
    pub deadline: Instant,
}
impl Job {
    pub fn new(
        id: u64,
        lane: Lane,
        scope: Scope,
        body: String,
        ms: u64,
        now: Instant,
    ) -> Result<Self, &'static str> {
        if ms == 0
            || ms > lane.cap()
            || body.is_empty()
            || body.len() > if lane == Lane::Chat { 16 << 20 } else { 131072 }
        {
            return Err("invalid_request");
        }
        Ok(Self {
            id,
            lane,
            scope,
            body,
            arrived: now,
            deadline: now + Duration::from_millis(ms),
        })
    }
}

/// Count consecutive unexpected failures of a role. A successful sibling
/// may neither hide a defective role nor be disabled by it.
#[derive(Default)]
pub struct Circuit(HashMap<&'static str, u8>);

impl Circuit {
    pub fn failed(&mut self, role: &'static str) {
        let n = self.0.entry(role).or_default();
        *n = n.saturating_add(1);
    }
    pub fn completed(&mut self, role: &'static str) {
        self.0.remove(role);
    }
    pub fn blocked(&self, lane: Lane) -> bool {
        lane.roles()
            .iter()
            .any(|r| self.0.get(r).copied().unwrap_or(0) >= 2)
    }
}

#[derive(Default)]
pub struct Queue {
    live: HashMap<u64, (u64, Option<(Scope, Lane)>)>,
    // One FIFO per scope, rotation by last dispatch, including when a long
    // running scope requeues after other sessions arrive.
    items: [BTreeMap<u64, VecDeque<Job>>; 3],
    ready: [VecDeque<u64>; 3],
    last: [u64; 3],
    max_id: u64,
}

impl Queue {
    pub fn bind(&mut self, s: Scope, lane: Lane) -> bool {
        if s.session == 0
            || s.epoch == 0
            || s.case == 0
            || s.grant == 0
            || s.revision == 0
            || (matches!(lane, Lane::Lookup | Lane::Index) && s.edition == 0)
            || self.live.get(&s.session).is_some_and(|g| g.0 >= s.epoch)
            || (!self.live.contains_key(&s.session) && self.live.len() >= 4096)
        {
            return false;
        }
        self.live.insert(s.session, (s.epoch, Some((s, lane))));
        true
    }
    pub fn revoke(&mut self, s: &Scope) -> bool {
        if let Some((_, grant)) = self.live.get_mut(&s.session) {
            if grant.as_ref().is_some_and(|g| g.0 == *s) {
                *grant = None;
                return true;
            }
        }
        false
    }
    pub fn current(&self, j: &Job) -> bool {
        self.live
            .get(&j.scope.session)
            .and_then(|x| x.1.as_ref())
            .is_some_and(|x| x.0 == j.scope && x.1 == j.lane)
    }
    pub fn enqueue(&mut self, j: Job) -> Result<(), &'static str> {
        if j.id <= self.max_id {
            return Err("duplicate");
        }
        self.max_id = j.id;
        if !self.current(&j) {
            return Err("stale");
        }
        if self
            .items
            .iter()
            .flat_map(|m| m.values())
            .map(|q| q.len())
            .sum::<usize>()
            >= MAX_JOBS
        {
            return Err("busy");
        }
        let queued: usize = self
            .items
            .iter()
            .flat_map(|m| m.values())
            .flatten()
            .map(|j| j.body.len())
            .sum();
        if queued + j.body.len() > (32 << 20) {
            return Err("busy");
        }
        let i = j.lane.priority();
        let pending = self.items[i].entry(j.scope.session).or_default();
        if pending.is_empty() {
            self.ready[i].push_back(j.scope.session);
        }
        pending.push_back(j);
        Ok(())
    }
    pub fn pop(&mut self, foreground_only: bool) -> Option<Job> {
        for i in 0..if foreground_only { 1 } else { 3 } {
            let map = &mut self.items[i];
            let ring = &mut self.ready[i];
            // New sessions always join at the tail. If the only scope at
            // dispatch requeued during service it still yields to a peer.
            if ring.len() > 1 && ring.front() == Some(&self.last[i]) {
                ring.rotate_left(1);
            }
            if let Some(id) = ring.pop_front() {
                self.last[i] = id;
                let q = map.get_mut(&id).unwrap();
                let j = q.pop_front();
                if q.is_empty() {
                    map.remove(&id);
                } else {
                    ring.push_back(id);
                }
                return j;
            }
        }
        None
    }
    pub fn sweep(&mut self, now: Instant, cancel: Option<u64>) -> Vec<(u64, &'static str)> {
        let mut dropped = vec![];
        let live = &self.live;
        for (map, ring) in self.items.iter_mut().zip(&mut self.ready) {
            map.retain(|_, q| {
                q.retain(|j| {
                    let reason = if cancel == Some(j.id) {
                        "cancelled"
                    } else if j.deadline <= now {
                        "timeout"
                    } else if !live
                        .get(&j.scope.session)
                        .and_then(|s| s.1.as_ref())
                        .is_some_and(|x| x.0 == j.scope && x.1 == j.lane)
                    {
                        "stale"
                    } else {
                        return true;
                    };
                    dropped.push((j.id, reason));
                    false
                });
                !q.is_empty()
            });
            ring.retain(|id| map.contains_key(id));
        }
        dropped
    }
}

pub fn digest(data: &str) -> String {
    format!("{:x}", Sha256::digest(data.as_bytes()))
}

// Conservative MiB envelope including mapped weight and transient load.
// Hard split between first models and the generative/embedding group.
pub fn envelope(role: &str) -> u64 {
    match role {
        D1 => 2560,
        D3 => 3584,
        Q => 11520,
        E => 1792,
        _ => u64::MAX,
    }
}
pub fn admit(total: u64, other: u64, roles: &[&str]) -> bool {
    if roles.contains(&Q) && (roles.contains(&D1) || roles.contains(&D3)) {
        return false;
    }
    if roles.contains(&E) && (roles.contains(&D1) || roles.contains(&D3)) {
        return false;
    }
    let mut used = other.saturating_add(2048);
    for r in roles {
        let Some(next) = used.checked_add(envelope(r)) else {
            return false;
        };
        used = next;
    }
    used <= total
}

#[cfg(test)]
mod tests {
    use super::*;
    fn scope(id: u64) -> Scope {
        Scope {
            session: id,
            case: 1,
            epoch: 1,
            revision: 4,
            edition: 1,
            canvas: 0,
            grant: 5,
        }
    }
    fn job(id: u64, s: Scope, l: Lane) -> Job {
        Job::new(id, l, s, "x".into(), 5000, Instant::now()).unwrap()
    }
    #[test]
    fn circuit_is_local_to_the_broken_role() {
        let mut c = Circuit::default();
        c.failed(D3);
        assert!(!c.blocked(Lane::Pair));
        c.completed(D1);
        c.failed(D3);
        assert!(c.blocked(Lane::Pair));
        assert!(!c.blocked(Lane::Chat));
        c.failed(Q);
        c.completed(Q);
        c.failed(Q);
        assert!(!c.blocked(Lane::Review));
        c.failed(Q);
        assert!(c.blocked(Lane::Chat));
        assert!(c.blocked(Lane::Review));
        assert!(!c.blocked(Lane::Lookup));
    }
    #[test]
    fn fairness() {
        let mut q = Queue::default();
        for (id, l) in [
            (1, Lane::Pair),
            (2, Lane::Pair),
            (3, Lane::Chat),
            (4, Lane::Index),
        ] {
            assert!(q.bind(scope(id), l));
        }
        for (i, id) in [1, 1, 1, 2, 2, 4, 3].into_iter().enumerate() {
            let lane = match id {
                3 => Lane::Chat,
                4 => Lane::Index,
                _ => Lane::Pair,
            };
            q.enqueue(job(i as u64 + 1, scope(id), lane)).unwrap()
        }
        assert_eq!(q.pop(true).unwrap().id, 7);
        assert!(q.pop(true).is_none());
        for i in [1, 4, 2, 5, 3, 6] {
            assert_eq!(q.pop(false).unwrap().id, i);
        }
    }
    #[test]
    fn late_arrivals_do_not_jump_the_ring() {
        let mut q = Queue::default();
        for session in [1, 500, 2, 3, 4] {
            assert!(q.bind(scope(session), Lane::Pair));
        }
        q.enqueue(job(1, scope(1), Lane::Pair)).unwrap();
        assert_eq!(q.pop(false).unwrap().id, 1);
        for (id, session) in [(2, 1), (3, 500), (4, 2), (5, 3), (6, 4), (7, 500)] {
            q.enqueue(job(id, scope(session), Lane::Pair)).unwrap();
        }
        assert_eq!(q.sweep(Instant::now(), Some(4)), [(4, "cancelled")]);
        for id in [3, 5, 6, 2, 7] {
            assert_eq!(q.pop(false).unwrap().id, id);
        }
        assert!(q.pop(false).is_none());
    }
    #[test]
    fn bounded_per_scope_queue_and_authority() {
        let mut q = Queue::default();
        assert!(q.bind(scope(1), Lane::Chat));
        let mut j = job(1, scope(1), Lane::Chat);
        j.body = "0".repeat(16 << 20);
        q.enqueue(j.clone()).unwrap();
        assert_eq!(q.enqueue(j.clone()), Err("duplicate"));
        j.id = 2;
        q.enqueue(j).unwrap();
        assert_eq!(q.enqueue(job(3, scope(1), Lane::Chat)), Err("busy"));
        assert!(q.revoke(&scope(1)));
        assert_eq!(q.sweep(Instant::now(), None).len(), 2);
        assert!(q.pop(false).is_none());
    }
    #[test]
    fn revocation_aba() {
        let mut q = Queue::default();
        let a = scope(1);
        q.bind(a.clone(), Lane::Chat);
        q.enqueue(job(1, a.clone(), Lane::Chat)).unwrap();
        assert!(q.bind(
            Scope {
                epoch: 2,
                case: 2,
                ..a.clone()
            },
            Lane::Chat
        ));
        assert!(!q.bind(a.clone(), Lane::Chat));
        assert!(q.bind(
            Scope {
                epoch: 3,
                ..a.clone()
            },
            Lane::Chat
        ));
        assert!(!q.revoke(&a));
        assert_eq!(q.sweep(Instant::now(), None), [(1, "stale")]);
        assert!(q.enqueue(job(2, a, Lane::Chat)).is_err());
    }
    #[test]
    fn timing() {
        let mut q = Queue::default();
        q.bind(scope(1), Lane::Pair);
        assert!(q.enqueue(job(1, scope(1), Lane::Chat)).is_err());
        q.enqueue(job(2, scope(1), Lane::Pair)).unwrap();
        q.enqueue(job(3, scope(1), Lane::Pair)).unwrap();
        assert_eq!(q.sweep(Instant::now(), Some(2)), [(2, "cancelled")]);
        assert_eq!(
            q.sweep(Instant::now() + Duration::from_secs(6), None),
            [(3, "timeout")]
        );
        assert!(Job::new(4, Lane::Pair, scope(1), "x".into(), 180001, Instant::now()).is_err());
    }
    #[test]
    fn limits() {
        assert!(admit(16384, 512, &[D1, D3]));
        assert!(!admit(16384, 4096, &[Q]));
        assert!(!admit(32768, 512, &[Q, D3]));
        assert!(!admit(16384, 0, &["unknown"]));
    }
}
