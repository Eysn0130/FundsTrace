//! Isolated 32K foreground transport for the existing two-session program.
//! The unchanged DSH host is the sole owner of the archive and the grants.
//! Old messages are compared against receipts. There is no KV or vector cache.
use ft25_qcpu::{chat_terminal, Callback, Delivery};
use ft25_runtime::{authority::NS, digest_valid, require, Checked};
use ft_lab::{
    scheduler::{digest, Lane, Scope},
    wire,
};
use serde::Deserialize;
use serde_json::{json, Value};

pub const VERSION: &str = "ft25-grounded-cpu/1";
pub const PLAN: &str = "8b3fbefd59464ea4a3073c560c629216eb5d2435bf551b59d22797bbfecd9ca3";
pub const TURN_NS: u64 = 240 * NS;

#[derive(Debug, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Owner {
    pub case: u64,
    pub chat: String,
    pub kb: String,
    pub edition: String,
    pub page: String,
    pub lookup: String,
}

#[derive(Debug, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Step {
    pub case: u64,
    pub prompt: String,
    pub source: bool,
}

#[derive(Debug, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Script {
    pub version: String,
    pub owners: [Owner; 2],
    pub turns: [Step; 10],
}

impl Script {
    pub fn registered(text: &str) -> Checked<Self> {
        require(digest(text) == PLAN, "plan")?;
        serde_json::from_str(text).map_err(|_| "script")
    }
}

#[derive(Debug, Deserialize, Clone)]
#[serde(deny_unknown_fields)]
pub struct Current {
    pub chat: Scope,
    pub kb: Scope,
    pub edition: String,
    pub page: String,
}

#[derive(Debug, Deserialize, Clone)]
#[serde(deny_unknown_fields)]
pub struct Lookup {
    pub request: String,
    pub response: String,
    pub vector: String,
    pub start_ns: u64,
    pub end_ns: u64,
}

#[derive(Debug, Deserialize)]
#[serde(tag = "op", rename_all = "snake_case", deny_unknown_fields)]
pub enum Command {
    Begin {
        ordinal: usize,
        origin: u64,
        lookup: Option<Lookup>,
    },
    Issue {
        grant: String,
        body: String,
        delivery: Option<Delivery>,
    },
    Observe {
        grant: String,
        result: Box<Callback>,
    },
    Return {
        grant: String,
        history: String,
        answer: String,
        citation: Option<String>,
    },
    Withdraw {},
    Cancel {},
}

#[derive(Debug)]
struct Ticket {
    key: String,
    request: String,
    bytes: usize,
    at: u64,
}

#[derive(Debug)]
struct Turn {
    grant: String,
    end: u64,
    ticket: Option<Ticket>,
    sent: String,
    tool: Option<String>,
    delivered: bool,
    answer: Option<String>,
}

#[derive(Debug, Clone)]
struct History {
    length: usize,
    commitment: String,
}

fn canonical(mut value: Value) -> String {
    value.sort_all_objects();
    digest(&value.to_string())
}

fn sequence(messages: &[Value]) -> String {
    canonical(json!(messages))
}

fn scope_matches(who: &Current, owner: &Owner) -> bool {
    who.chat.identity() == owner.chat
        && who.kb.identity() == owner.kb
        && who.edition == owner.edition
        && who.page == owner.page
        && who.chat.case == owner.case
        && who.kb.case == owner.case
        && who.chat.session != who.kb.session
        && who.chat.epoch > 0
        && who.kb.epoch > 0
        && who.chat.grant > 0
        && who.kb.grant > 0
        && who.chat.revision == who.kb.revision
        && who.chat.edition == who.kb.edition
        && who.chat.canvas == who.kb.canvas
}

#[derive(Debug)]
pub struct Controller {
    contract: Script,
    histories: [History; 2],
    issued: String,
    pid: u32,
    last: u64,
    pos: usize,
    open: Option<Turn>,
    dead: bool,
    spent: std::collections::BTreeSet<String>,
}

impl Controller {
    pub fn new(script: Script, issued: String, worker: u32) -> Checked<Self> {
        require(
            script.version == VERSION && digest_valid(&issued) && worker > 1,
            "identity",
        )?;
        for (i, o) in script.owners.iter().enumerate() {
            require(
                o.case == i as u64 + 1
                    && o.chat != o.kb
                    && [&o.chat, &o.kb, &o.edition, &o.page, &o.lookup]
                        .iter()
                        .all(|h| digest_valid(h)),
                "owner",
            )?;
        }
        for (i, s) in script.turns.iter().enumerate() {
            require(
                s.case == (i % 2 + 1) as u64 && s.source == (i < 2) && digest_valid(&s.prompt),
                "program",
            )?;
        }
        let empty = History {
            length: 0,
            commitment: sequence(&[]),
        };
        Ok(Self {
            contract: script,
            histories: [empty.clone(), empty],
            issued,
            pid: worker,
            last: 0,
            pos: 0,
            open: None,
            dead: false,
            spent: Default::default(),
        })
    }

    pub fn complete(&self) -> bool {
        !self.dead && self.pos == 10 && self.open.is_none()
    }
    pub fn active_until(&self) -> Option<u64> {
        self.open.as_ref().map(|t| t.end)
    }

    pub fn advance(&mut self, who: &Current, command: Command, now: u64) -> Checked<Value> {
        let result = self.step(who, command, now);
        if result.is_err() {
            self.dead = true;
            self.open = None;
        }
        result
    }

    fn step(&mut self, who: &Current, command: Command, now: u64) -> Checked<Value> {
        require(!self.dead && self.pos < 10 && self.last <= now, "retired")?;
        let index = self.pos % 2;
        let task = &self.contract.turns[self.pos];
        let owner = &self.contract.owners[index];
        require(scope_matches(who, owner), "stale")?;
        let previous = self.last;
        self.last = now;
        if matches!(command, Command::Withdraw {}) {
            return Err("withdrawn");
        }
        if matches!(command, Command::Cancel {}) {
            return Err("cancelled");
        }
        if let Command::Begin {
            ordinal,
            origin,
            lookup,
        } = command
        {
            require(
                ordinal == self.pos + 1
                    && self.open.is_none()
                    && previous <= origin
                    && origin <= now
                    && origin > 0,
                "turn",
            )?;
            let end = origin.checked_add(TURN_NS).ok_or("overflow")?;
            require(now < end, "deadline")?;
            let retrieval = match (task.source, lookup) {
                (true, Some(r)) => {
                    require(
                        r.request == owner.lookup
                            && digest_valid(&r.response)
                            && digest_valid(&r.vector)
                            && origin <= r.start_ns
                            && r.start_ns < r.end_ns
                            && r.end_ns <= now,
                        "lookup",
                    )?;
                    Some(digest(
                        &json!([r.request, r.response, r.vector, r.start_ns, r.end_ns]).to_string(),
                    ))
                }
                (false, None) => None,
                _ => return Err("retrieval"),
            };
            let grant = digest(
                &json!([
                    self.issued,
                    self.pid,
                    ordinal,
                    owner.chat,
                    owner.kb,
                    owner.page,
                    owner.edition,
                    task.prompt,
                    origin,
                    end,
                    retrieval
                ])
                .to_string(),
            );
            self.open = Some(Turn {
                grant: grant.clone(),
                end,
                ticket: None,
                sent: String::new(),
                tool: None,
                delivered: false,
                answer: None,
            });
            return Ok(json!({"event":"opened","grant":grant,"until":end,"ordinal":ordinal}));
        }
        let t = self.open.as_mut().ok_or("unopened")?;
        require(now < t.end, "deadline")?;
        let history = &mut self.histories[index];
        match command {
            Command::Issue {
                grant,
                body,
                delivery,
            } => {
                require(
                    grant == t.grant && t.answer.is_none() && t.ticket.is_none(),
                    "grant",
                )?;
                require(wire::valid(Lane::Chat, &body), "shape")?;
                let x: Value = serde_json::from_str(&body).map_err(|_| "wire")?;
                let messages = x["messages"].as_array().ok_or("messages")?;
                let old = history.length;
                require(
                    x["max_tokens"] == 256
                        && x.get("tools").is_some()
                        && messages.len() == old + 1 + 2 * usize::from(t.tool.is_some())
                        && sequence(&messages[..old]) == history.commitment
                        && messages[old]["role"] == "user"
                        && digest(messages[old]["content"].as_str().ok_or("opening")?)
                            == task.prompt,
                    "history",
                )?;
                match (&t.tool, delivery) {
                    (None, None) => require(t.sent.is_empty(), "duplicate")?,
                    (Some(call), Some(d)) => {
                        let c = &messages[old + 1]["tool_calls"][0];
                        let actual = digest(
                            &json!({"id":c["id"],"type":c["type"],"function":{
                            "name":c["function"]["name"],"arguments":c["function"]["arguments"]}})
                            .to_string(),
                        );
                        require(
                            task.source
                                && !t.delivered
                                && t.sent == sequence(&messages[..old + 1])
                                && *call == actual
                                && actual == d.call_sha256
                                && d.facts_sha256 == owner.page
                                && messages[old + 2]["role"] == "tool"
                                && messages[old + 2]["content"]
                                    .as_str()
                                    .is_some_and(|v| digest(v) == owner.page),
                            "delivery",
                        )?;
                        t.delivered = true;
                    }
                    _ => return Err("source"),
                }
                let request = digest(&body);
                t.sent = sequence(messages);
                let key = digest(&json!([grant, request, now, t.end]).to_string());
                t.ticket = Some(Ticket {
                    key: key.clone(),
                    request: request.clone(),
                    bytes: body.len(),
                    at: now,
                });
                Ok(
                    json!({"event":"issued","ticket":key,"body":body,"request":request,"at":now,"until":t.end}),
                )
            }
            Command::Observe { grant, result } => {
                let ticket = t.ticket.take().ok_or("unexpected")?;
                let r = *result;
                require(
                    t.grant == grant
                        && ticket.key == r.ticket
                        && r.request == ticket.request
                        && r.pid == self.pid
                        && r.bytes == ticket.bytes
                        && r.response == digest(&r.raw)
                        && ticket.at <= r.start_ns
                        && r.start_ns < r.end_ns
                        && r.end_ns <= now,
                    "callback",
                )?;
                let tool = task.source && !t.delivered;
                let payload = chat_terminal(&r, tool)?;
                if tool {
                    require(self.spent.insert(payload.clone()), "replayed")?;
                    t.tool = Some(payload.clone());
                } else {
                    t.answer = Some(payload.clone());
                }
                Ok(json!({"event":"observed","payload":payload,"tool":tool,
                    "ticket":r.ticket,"response":r.response,"until":t.end}))
            }
            Command::Return {
                grant,
                history: raw,
                answer,
                citation,
            } => {
                require(
                    grant == t.grant
                        && t.ticket.is_none()
                        && t.delivered == task.source
                        && t.answer.as_ref() == Some(&answer)
                        && citation.as_ref() == task.source.then_some(&owner.page),
                    "readback",
                )?;
                let rows: Vec<Value> = serde_json::from_str(&raw).map_err(|_| "history")?;
                let (last, previous) = rows.split_last().ok_or("empty")?;
                require(
                    serde_json::to_string(&rows).is_ok_and(|s| s == raw)
                        && sequence(previous) == t.sent
                        && last.as_object().is_some_and(|m| m.len() == 2)
                        && last["role"] == "assistant"
                        && last["content"]
                            .as_str()
                            .is_some_and(|v| digest(v) == answer),
                    "transcript",
                )?;
                history.commitment = sequence(&rows);
                history.length = rows.len();
                self.open = None;
                self.pos += 1;
                Ok(
                    json!({"event":"retained","digest":digest(&raw),"ordinal":self.pos,"authority":false}),
                )
            }
            _ => Err("invalid"),
        }
    }
}
