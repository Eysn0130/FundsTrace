//! An additional dispatch boundary around the registered gateway. It
//! grants no tools, chooses no answers and never extends a product deadline.
use crate::{
    authority::{Binding, Budget, Purpose},
    digest_valid,
    positions::{Role, Worker},
    require, Checked,
};
use ft_lab::{
    scheduler::{digest, Lane, Q},
    wire,
};
use serde::Deserialize;
use serde_json::Value;

#[derive(Clone, Debug, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Tool {
    pub name: String,
    pub call_id_sha256: String,
    pub result_sha256: String,
    pub accepted: bool,
}

#[derive(Debug, Clone, Copy, PartialEq, Eq, Deserialize)]
#[serde(rename_all = "snake_case")]
pub enum Turn {
    First,
    Blind,
    Evidence,
    Final,
    Early,
}

#[derive(Debug)]
pub struct Request<'a> {
    pub binding: &'a Binding,
    pub turn: Turn,
    pub worker: Worker,
    pub body: &'a str,
    pub limit: u64,
}

#[derive(Debug)]
struct Pending {
    turn: Turn,
    digest: String,
    limit: u64,
    worker: Worker,
}

#[derive(Debug)]
struct History {
    worker: Worker,
    count: usize,
    messages: String,
    tools: String,
    names: Vec<String>,
}

#[derive(Debug)]
pub struct Session {
    pub binding: Binding,
    clock: Budget,
    question: String,
    first: Option<Worker>,
    second: Option<Worker>,
    blind: bool,
    reviewer: Option<Worker>,
    pending: Option<Pending>,
    last: Option<History>,
    delivery: Option<Tool>,
    closed: bool,
    completed: usize,
    delivered: usize,
}

impl Session {
    pub fn open(binding: Binding, question: String, now: u64, end: u64) -> Checked<Self> {
        binding.validate()?;
        require(
            binding.purpose != Purpose::Knowledge && digest_valid(&question),
            "binding",
        )?;
        Ok(Self {
            binding,
            clock: Budget::from_provider(now, end)?,
            question,
            first: None,
            second: None,
            reviewer: None,
            blind: false,
            pending: None,
            last: None,
            delivery: None,
            closed: false,
            completed: 0,
            delivered: 0,
        })
    }

    pub fn send(&mut self, r: Request<'_>, now: u64) -> Checked<String> {
        // Invalid attempted transitions destroy the lease and its prefix.
        let result = self.admit(r, now);
        if result.is_err() {
            self.cancel();
        }
        result
    }

    fn admit(&mut self, r: Request<'_>, now: u64) -> Checked<String> {
        require(
            !self.closed && self.pending.is_none() && r.binding == &self.binding,
            "stale_or_busy",
        )?;
        self.clock.general(now, r.limit)?;
        require(!r.body.is_empty() && r.body.len() <= 1 << 20, "body")?;
        let sha = digest(r.body);
        if r.turn == Turn::First {
            self.clock.first(now, r.limit)?;
            require(
                sha == self.question && wire::valid(Lane::Pair, r.body),
                "first_request",
            )?;
            match (r.worker.role, self.first, self.second) {
                (Role::First, None, None) => (),
                (Role::Other, Some(a), None) if self.binding.purpose == Purpose::Pair => require(
                    a.pid != r.worker.pid && a.port != r.worker.port,
                    "not_independent",
                )?,
                _ => return Err("judge_order"),
            }
        } else {
            require(
                r.worker.role == Role::Review
                    && self.second.is_some()
                    && self.reviewer.is_none_or(|prev| prev == r.worker),
                "reviewer",
            )?;
            let raw: Value = serde_json::from_str(r.body).map_err(|_| "chat")?;
            self.inspect(&r, &raw, now)?;
        }
        self.pending = Some(Pending {
            worker: r.worker,
            turn: r.turn,
            digest: sha.clone(),
            limit: r.limit,
        });
        Ok(sha)
    }

    fn inspect(&mut self, r: &Request<'_>, v: &Value, now: u64) -> Checked<()> {
        let messages = v["messages"].as_array().ok_or("messages")?;
        let cache = v["cache_prompt"].as_bool().ok_or("prefix")?;
        let tools = v.get("tools");
        require(
            v["model"] == Q
                && v["stream"] == true
                && v["temperature"].as_f64() == Some(0.0)
                && v["seed"] == 20261122
                && v["chat_template_kwargs"]["enable_thinking"] == false
                && !messages.is_empty()
                && messages[0]["role"] == "user",
            "wire",
        )?;
        if r.turn == Turn::Blind {
            self.clock.blind(now, r.limit)?;
            return require(
                !self.blind
                    && tools.is_none()
                    && !cache
                    && messages.len() == 1
                    && v["json_schema"].is_object()
                    && self.last.is_none(),
                "blind",
            );
        }
        require(self.blind, "unblinded")?;
        let with_tools = r.turn == Turn::Evidence;
        let mut names = Vec::new();
        let offers = if with_tools {
            let catalog = tools.and_then(Value::as_array).ok_or("catalog")?;
            require(
                !catalog.is_empty()
                    && catalog.iter().all(|t| {
                        t["function"]["name"]
                            .as_str()
                            .is_some_and(|n| n.starts_with("mcp__fundstrace__"))
                    }),
                "unregistered",
            )?;
            require(v["parallel_tool_calls"] == false, "parallel")?;
            for t in catalog {
                let name = t["function"]["name"]
                    .as_str()
                    .and_then(|n| n.strip_prefix("mcp__fundstrace__"))
                    .ok_or("missing_name")?
                    .to_owned();
                require(
                    !name.is_empty() && !names.contains(&name),
                    "catalog_duplicate",
                )?;
                names.push(name);
            }
            digest(&tools.ok_or("tools")?.to_string())
        } else {
            require(
                tools.is_none() && !cache && v["json_schema"].is_object(),
                "withdrawal",
            )?;
            String::new()
        };
        if let Some(last) = self.last.take() {
            require(
                last.worker == r.worker
                    && messages.len() >= last.count
                    && digest(
                        &serde_json::to_string(&messages[..last.count]).map_err(|_| "history")?,
                    ) == last.messages,
                "history_changed",
            )?;
            if with_tools {
                require(offers == last.tools, "changed_permission")?;
            }
            if r.turn == Turn::Early {
                require(
                    messages.len() == last.count && self.delivery.is_none(),
                    "extra_retry",
                )?;
            } else {
                require(messages.len() == last.count + 2, "one_call")?;
                let tool = self.delivery.take().ok_or("missing_receipt")?;
                let question = &messages[last.count];
                let answer = &messages[last.count + 1];
                let calls = question["tool_calls"].as_array().ok_or("tool_calls")?;
                require(
                    calls.len() == 1 && question["role"] == "assistant" && answer["role"] == "tool",
                    "parallel_calls",
                )?;
                let call = &calls[0];
                let id = call["id"].as_str().ok_or("id")?;
                let result = answer["content"].as_str().ok_or("result")?;
                require(
                    !tool.accepted
                        && call["function"]["name"] == format!("mcp__fundstrace__{}", tool.name)
                        && !id.is_empty()
                        && digest(id) == tool.call_id_sha256
                        && answer["tool_call_id"] == id
                        && digest(result) == tool.result_sha256,
                    "tool_delivery",
                )?;
                self.delivered += 1;
            }
        } else {
            require(
                r.turn != Turn::Early && !cache && messages.len() == 1 && self.delivery.is_none(),
                "foreign_prefix",
            )?;
        }
        if with_tools {
            self.last = Some(History {
                worker: r.worker,
                count: messages.len(),
                messages: digest(&v["messages"].to_string()),
                tools: offers,
                names,
            });
        }
        Ok(())
    }

    pub fn finish(&mut self, b: &Binding, sha: &str, w: Worker, now: u64) -> Checked<()> {
        let Some(p) = self.pending.take() else {
            self.cancel();
            return Err("no_turn");
        };
        if self.closed || &self.binding != b || p.digest != sha || p.worker != w || now >= p.limit {
            self.cancel();
            return Err("stale_readback");
        }
        match p.turn {
            Turn::First if w.role == Role::First => {
                self.first = Some(w);
                if self.binding.purpose == Purpose::Single {
                    self.closed = true;
                }
            }
            Turn::First => self.second = Some(w),
            Turn::Blind => {
                self.reviewer = Some(w);
                self.blind = true;
            }
            Turn::Final | Turn::Early => self.closed = true,
            Turn::Evidence => (),
        }
        self.completed += 1;
        Ok(())
    }

    pub fn tool(&mut self, b: &Binding, t: Tool, now: u64) -> Checked<()> {
        let valid = self.binding == *b
            && !self.closed
            && now < self.clock.end
            && self
                .last
                .as_ref()
                .is_some_and(|h| h.names.contains(&t.name))
            && self.pending.is_none()
            && self.delivery.is_none()
            && !t.name.is_empty()
            && t.name.len() <= 80
            && t.name
                .bytes()
                .all(|c| c == b'_' || c.is_ascii_lowercase() || c.is_ascii_digit())
            && digest_valid(&t.call_id_sha256)
            && digest_valid(&t.result_sha256)
            && (!t.accepted || t.name == "submit_verdict");
        if !valid {
            self.cancel();
            return Err("tool_receipt");
        }
        self.closed = t.accepted;
        self.delivery = Some(t);
        Ok(())
    }

    pub fn counts(&self) -> (usize, usize) {
        (self.completed, self.delivered)
    }

    pub fn cancel(&mut self) {
        self.closed = true;
        self.pending = None;
        self.delivery = None;
        self.last = None;
        self.reviewer = None;
    }
}
