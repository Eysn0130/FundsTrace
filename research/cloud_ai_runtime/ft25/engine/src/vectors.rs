//! Bounded, volatile, exact-byte embedding reuse. No retrieval answer,
//! ranking, tool result or business judgment is a legal cache value.
use crate::{
    authority::{Authority, Binding, Purpose, NS},
    digest_valid, require, Checked,
};
use ft_lab::{
    attestation::weight,
    scheduler::{digest, Lane, E},
    wire,
};
use serde::Deserialize;
use serde_json::Value;
use std::collections::VecDeque;

const CAPACITY: usize = 16;
const MAX_BYTES: usize = 4 * 1024 * 1024;
const TTL: u64 = 300 * NS;

#[derive(Debug, Clone, Copy, PartialEq, Eq, Deserialize)]
#[serde(rename_all = "snake_case")]
pub enum Kind {
    Query,
    Source,
}

#[derive(Debug, Clone, PartialEq, Eq)]
struct Key {
    binding: Binding,
    kind: Kind,
    model: String,
    request: String,
    items: usize,
}

impl Key {
    fn observed(b: &Binding, kind: Kind, request: &str, model: &str) -> Checked<Self> {
        require(
            b.purpose == Purpose::Knowledge
                && Some(model) == weight(E)
                && request.len() <= 131072
                && wire::valid(Lane::Lookup, request),
            "embedding_request",
        )?;
        let body: Value = serde_json::from_str(request).map_err(|_| "request")?;
        let items = body["input"].as_array().ok_or("embedding_items")?.len();
        require((1..=8).contains(&items), "batch_size")?;
        Ok(Self {
            binding: b.clone(),
            kind,
            model: model.to_owned(),
            request: digest(request),
            items,
        })
    }
}

struct Stored {
    key: Key,
    // Store the exact original array of vectors. This prevents an extra
    // decimal conversion and permits independent re-hashing on every hit.
    vectors: String,
    proof: String,
    created: u64,
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct Hit {
    pub vectors: String,
    pub proof: String,
}

#[derive(Debug)]
struct Flight {
    ticket: u64,
    key: Key,
    until: u64,
}

#[derive(Debug)]
pub enum Lookup {
    Hit(Hit),
    Miss(u64),
}

#[derive(Default)]
pub struct Store {
    authority: Authority,
    lru: VecDeque<Stored>,
    pending: Option<Flight>,
    next: u64,
}

pub struct Query<'a> {
    pub binding: &'a Binding,
    pub kind: Kind,
    pub model: &'a str,
    pub request: &'a str,
    pub deadline: u64,
}

pub struct Verified<'a> {
    pub binding: &'a Binding,
    pub ticket: u64,
    pub request_sha256: &'a str,
    pub vector_sha256: &'a str,
    pub vectors: &'a str,
    pub input_counts: &'a [usize],
    pub usage: usize,
}

fn check_vectors(raw: &str, n: usize) -> Checked<()> {
    require(raw.len() <= MAX_BYTES, "vector_memory")?;
    let vectors: Vec<Vec<f64>> = serde_json::from_str(raw).map_err(|_| "numeric_vectors")?;
    require(vectors.len() == n, "vector_count")?;
    for row in vectors {
        require(
            row.len() == 1024 && row.iter().all(|z| z.is_finite()),
            "vector_shape",
        )?;
        let norm = row.iter().map(|z| z * z).sum::<f64>();
        require(norm > 0.0 && norm.is_finite(), "vector_norm")?;
    }
    Ok(())
}

impl Store {
    pub fn bind(&mut self, b: Binding) -> Checked<()> {
        require(b.purpose == Purpose::Knowledge, "purpose")?;
        let session = b.scope.session;
        self.authority.bind(b)?;
        self.clear_session(session);
        Ok(())
    }

    fn clear_session(&mut self, s: u64) {
        self.lru.retain(|r| r.key.binding.scope.session != s);
        if self
            .pending
            .as_ref()
            .is_some_and(|f| f.key.binding.scope.session == s)
        {
            self.pending = None;
        }
    }

    pub fn revoke(&mut self, b: &Binding) -> Checked<()> {
        self.authority.revoke(b)?;
        self.clear_session(b.scope.session);
        Ok(())
    }

    pub fn lookup(&mut self, q: Query<'_>, now: u64) -> Checked<Lookup> {
        self.authority.active(q.binding)?;
        require(
            q.deadline > now && q.deadline - now <= 240 * NS,
            "lookup_deadline",
        )?;
        if self.pending.as_ref().is_some_and(|f| f.until <= now) {
            self.pending = None;
        }
        require(self.pending.is_none(), "busy")?;
        let key = Key::observed(q.binding, q.kind, q.request, q.model)?;
        self.lru
            .retain(|r| r.created <= now && now - r.created < TTL);
        if let Some(i) = self.lru.iter().position(|r| r.key == key) {
            let entry = self.lru.remove(i).ok_or("cache_missing")?;
            require(entry.proof == digest(&entry.vectors), "cache_corrupt")?;
            let hit = Hit {
                vectors: entry.vectors.clone(),
                proof: entry.proof.clone(),
            };
            self.lru.push_back(entry);
            return Ok(Lookup::Hit(hit));
        }
        self.next = self.next.checked_add(1).ok_or("ticket")?;
        self.pending = Some(Flight {
            ticket: self.next,
            key,
            until: q.deadline,
        });
        Ok(Lookup::Miss(self.next))
    }

    pub fn accept(&mut self, v: Verified<'_>, now: u64) -> Checked<()> {
        self.authority.active(v.binding)?;
        let f = self.pending.as_ref().ok_or("stale_result")?;
        require(
            f.ticket == v.ticket && f.key.binding == *v.binding,
            "stale_ticket",
        )?;
        let f = self.pending.take().ok_or("missing")?;
        require(
            now < f.until
                && f.key.request == v.request_sha256
                && digest_valid(v.vector_sha256)
                && v.vector_sha256 == digest(v.vectors),
            "unbound_reply",
        )?;
        require(
            v.input_counts.len() == f.key.items
                && v.input_counts.iter().all(|x| (1..=2048).contains(x))
                && v.usage <= 2048
                && v.input_counts.iter().sum::<usize>() == v.usage,
            "truncated_embedding",
        )?;
        check_vectors(v.vectors, f.key.items)?;
        while self.lru.len() >= CAPACITY || self.bytes() + v.vectors.len() > MAX_BYTES {
            self.lru.pop_front().ok_or("memory")?;
        }
        self.lru.push_back(Stored {
            key: f.key,
            vectors: v.vectors.to_owned(),
            proof: v.vector_sha256.to_owned(),
            created: now,
        });
        Ok(())
    }

    pub fn bytes(&self) -> usize {
        self.lru.iter().map(|v| v.vectors.len()).sum()
    }

    pub fn pressure(&mut self) {
        self.pending = None;
        self.lru.clear();
    }
}
