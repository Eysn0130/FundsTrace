//! Single-owner Qwen review dispatch. The original Harness owns the
//! transcript, question and tool policy. This adapter can refuse a call,
//! never grant one or decide which answer is true.
pub mod process;
mod receipt;
use ft25_runtime::{
    authority::{Binding, Budget, Purpose, NS},
    digest_valid, require, Checked,
};
use ft_lab::{
    scheduler::{admit, digest, envelope, Lane, Q},
    wire,
};
pub use receipt::{chat_terminal, unique_fields};
use serde::Deserialize;
use serde_json::{json, Value};

pub const VERSION: &str = "ft25-qwen-cpu/1";
pub const PLAN: &str = "68a00f7cf1dc9076f8cf01e4dbc7b0e8d193a314ffd2f312b71caac52c310d43";
pub const PACKET: &str = "2e15421af2a735a9007efcd3912f57b34af51ce9d8c9a96999a0bb802aa9d966";
pub const SOURCE: &str = "40bc7292dcd85241ebccdf3094bc442ce310fd91906b5a9d1eb79573d8228f04";
pub const LOAD: u64 = 120 * NS;
pub const FRAME: u64 = 2 << 20;

pub fn capacity(total: u64, charged: u64, native: u64) -> Checked<()> {
    require(
        native <= charged && charged.checked_add(2048).is_some_and(|v| v <= total),
        "pressure",
    )?;
    require(
        admit(total, charged - native.min(envelope(Q)), &[Q]),
        "memory",
    )
}

#[derive(Debug, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Grant {
    pub binding: Binding,
    pub packet: String,
    pub pair: String,
    pub issued_ns: u64,
    pub origin_ns: u64,
    pub first_ns: u64,
}

impl Grant {
    /// Only the binary entry point checks in a real workload.
    pub fn registered(&self) -> Checked<()> {
        let s = &self.binding.scope;
        require(
            [
                s.session, s.case, s.epoch, s.grant, s.revision, s.edition, s.canvas,
            ] == [82, 2, 1, 1, 1, 1, 0]
                && self.packet.len() == 752
                && digest(&self.packet) == PACKET
                && self.binding.source == SOURCE,
            "registration",
        )
    }

    pub fn key(&self, boot: &str, binary: &str, profile: &str) -> String {
        digest(
            &json!([
                VERSION,
                PLAN,
                ft25_batch::SUPERVISOR,
                boot,
                binary,
                profile,
                Q,
                self.binding.scope.identity(),
                self.binding.source,
                digest(&self.packet),
                self.pair,
                self.issued_ns,
                self.origin_ns,
                self.first_ns
            ])
            .to_string(),
        )
    }
}

#[derive(Debug, Deserialize, Clone)]
#[serde(deny_unknown_fields)]
pub struct Delivery {
    pub call_sha256: String,
    pub facts_sha256: String,
}

#[derive(Debug, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Callback {
    pub ticket: String,
    pub pid: u32,
    pub request: String,
    pub bytes: usize,
    pub response: String,
    pub raw: String,
    pub start_ns: u64,
    pub end_ns: u64,
    pub budget: Value,
    pub usage: Value,
}

#[derive(Debug, Deserialize)]
#[serde(tag = "op", rename_all = "snake_case", deny_unknown_fields)]
pub enum Command {
    Stage {
        prompt: String,
        start_ns: u64,
    },
    Issue {
        body: String,
        delivery: Option<Delivery>,
    },
    Observe {
        result: Box<Callback>,
    },
    Returned {
        answer: String,
    },
    Readback {
        record: String,
        responses: [String; 3],
    },
    Cancel {},
    Withdraw {},
}

#[derive(Debug, Clone, Copy, Eq, PartialEq)]
enum Phase {
    Blind,
    Evidence,
    Final,
    Readback,
    Retired,
}

#[derive(Debug)]
struct Ticket {
    ticket: String,
    bytes: usize,
    request: String,
    issued_ns: u64,
    end_ns: u64,
}

#[derive(Debug)]
pub struct Controller {
    key: String,
    last_ns: u64,
    end_ns: u64,
    stage_end_ns: u64,
    prompt: Option<String>,
    choices: Value,
    facts: String,
    worker: u32,
    phase: Phase,
    ticket: Option<Ticket>,
    tool: Option<String>,
    answer: Option<String>,
    responses: Vec<String>,
}

impl Controller {
    pub fn open(g: Grant, boot: &str, binary: &str, profile: &str, now: u64) -> Checked<Self> {
        g.binding.validate()?;
        process::Profile::parse(profile)?;
        let key = g.key(boot, binary, profile);
        require(
            g.binding.purpose == Purpose::Pair
                && digest_valid(boot)
                && digest_valid(binary)
                && digest_valid(&g.pair)
                && g.binding.permission == key,
            "unbound",
        )?;
        let end_ns = g.origin_ns.checked_add(1800 * NS).ok_or("overflow")?;
        let clock = Budget::from_provider(now, end_ns)?;
        clock.first(g.first_ns, g.origin_ns + 180 * NS)?;
        require(
            g.origin_ns > 0
                && g.origin_ns < g.first_ns
                && g.first_ns <= g.issued_ns
                && g.issued_ns <= now,
            "clock",
        )?;
        require(wire::valid(Lane::Pair, &g.packet), "pair")?;
        let packet: Value = serde_json::from_str(&g.packet).map_err(|_| "packet")?;
        let source = packet["state"].as_str().ok_or("source")?;
        require(digest(source) == g.binding.source, "source")?;
        let original: Value = serde_json::from_str(source).map_err(|_| "original")?;
        require(
            original.is_object()
                && serde_json::to_vec(&original).is_ok_and(|b| b == source.as_bytes()),
            "original",
        )?;
        let stamp = format!(
            "R-{}",
            digest(&format!("synthetic original {source}"))[..8].to_uppercase()
        );
        let facts = digest(&json!({"receipt":stamp,"original":original}).to_string());
        let options = packet["questions"]["choice"]["criteria"]
            .as_object()
            .ok_or("criteria")?;
        let choices = json!(options.keys().collect::<Vec<_>>());
        Ok(Self {
            key,
            last_ns: now,
            end_ns,
            stage_end_ns: (now + LOAD).min(end_ns),
            prompt: None,
            choices,
            facts,
            worker: 0,
            phase: Phase::Blind,
            ticket: None,
            tool: None,
            answer: None,
            responses: Vec::new(),
        })
    }

    pub fn key(&self) -> &str {
        &self.key
    }
    pub fn limit(&self) -> u64 {
        self.ticket.as_ref().map_or(self.stage_end_ns, |t| t.end_ns)
    }
    pub fn retired(&self) -> bool {
        self.phase == Phase::Retired
    }

    pub fn attach(&mut self, pid: u32, now: u64) -> Checked<()> {
        if self.retired()
            || self.worker != 0
            || pid <= 1
            || now < self.last_ns
            || now >= self.limit()
        {
            self.phase = Phase::Retired;
            return Err("load");
        }
        self.worker = pid;
        self.last_ns = now;
        self.stage_end_ns = self.end_ns;
        Ok(())
    }

    pub fn apply(&mut self, key: &str, cmd: Command, now: u64) -> Checked<Value> {
        let result = self.advance(key, cmd, now);
        if result.is_err() {
            self.ticket = None;
            self.phase = Phase::Retired;
        }
        result
    }

    fn advance(&mut self, key: &str, cmd: Command, now: u64) -> Checked<Value> {
        require(
            !self.retired() && self.key == key && self.worker > 1,
            "stale",
        )?;
        require(self.last_ns <= now && now < self.limit(), "deadline")?;
        let previous = self.last_ns;
        self.last_ns = now;
        match cmd {
            Command::Stage { prompt, start_ns } => {
                require(
                    matches!(self.phase, Phase::Blind | Phase::Evidence)
                        && self.prompt.is_none()
                        && !prompt.is_empty()
                        && prompt.len() <= 131072
                        && previous <= start_ns
                        && start_ns <= now,
                    "stage",
                )?;
                self.stage_end_ns = self.end_ns.min(start_ns.saturating_add(360 * NS));
                require(now < self.stage_end_ns, "deadline")?;
                self.prompt = Some(prompt);
                Ok(json!({"event":"ready_stage","until":self.stage_end_ns}))
            }
            Command::Issue { body, delivery } => self.issue(body, delivery, now),
            Command::Observe { result } => self.observe(*result, now),
            Command::Returned { answer } => {
                require(
                    matches!(self.phase, Phase::Blind | Phase::Final)
                        && self.ticket.is_none()
                        && self.answer.take().as_deref() == Some(&answer),
                    "serialization",
                )?;
                self.prompt = None;
                self.phase = if self.phase == Phase::Blind {
                    Phase::Evidence
                } else {
                    Phase::Readback
                };
                self.stage_end_ns = self.end_ns;
                Ok(json!({"event":"serialized","answer":answer}))
            }
            Command::Readback { record, responses } => {
                require(
                    self.phase == Phase::Readback
                        && self.responses == responses
                        && digest_valid(&record),
                    "readback",
                )?;
                self.phase = Phase::Retired;
                Ok(json!({"event":"recorded","record":record,"authority":false}))
            }
            Command::Cancel {} => Err("cancelled"),
            Command::Withdraw {} => Err("withdrawn"),
        }
    }

    fn issue(&mut self, body: String, delivery: Option<Delivery>, now: u64) -> Checked<Value> {
        require(self.ticket.is_none() && self.answer.is_none(), "busy")?;
        let prompt = self.prompt.as_deref().ok_or("unopened")?;
        require(wire::valid(Lane::Review, &body), "shape")?;
        let x: Value = serde_json::from_str(&body).map_err(|_| "request")?;
        let m = x["messages"].as_array().ok_or("messages")?;
        require(
            x["max_tokens"] == 256 && m[0]["content"] == prompt,
            "prompt",
        )?;
        let options = &x["json_schema"]["properties"]["choice"]["enum"];
        let tools = x.get("tools").is_some();
        let (name, seconds) = match self.phase {
            Phase::Blind => {
                require(
                    delivery.is_none() && !tools && m.len() == 1 && options == &self.choices,
                    "blind",
                )?;
                ("blind", 240)
            }
            Phase::Evidence => {
                require(
                    delivery.is_none() && tools && m.len() == 1 && self.tool.is_none(),
                    "evidence",
                )?;
                ("evidence", 240)
            }
            Phase::Final => {
                let receipt = delivery.ok_or("undelivered")?;
                require(
                    !tools
                        && m.len() == 3
                        && options == &self.choices
                        && self.tool.as_ref() == Some(&receipt.call_sha256)
                        && digest(&m[1]["tool_calls"][0].to_string()) == receipt.call_sha256
                        && receipt.facts_sha256 == self.facts
                        && digest(m[2]["content"].as_str().ok_or("facts")?) == self.facts,
                    "delivery",
                )?;
                ("final", 180)
            }
            _ => return Err("phase"),
        };
        let request = digest(&body);
        let end_ns = self.stage_end_ns.min(now.saturating_add(seconds * NS));
        let ticket =
            digest(&json!([self.key, self.worker, name, request, now, end_ns]).to_string());
        self.ticket = Some(Ticket {
            ticket: ticket.clone(),
            bytes: body.len(),
            request: request.clone(),
            issued_ns: now,
            end_ns,
        });
        Ok(
            json!({"event":"dispatch","ticket":ticket,"request":request,"body":body,
            "until":end_ns,"turn":name,"issued_ns":now}),
        )
    }

    fn observe(&mut self, r: Callback, now: u64) -> Checked<Value> {
        let t = self.ticket.take().ok_or("unsolicited")?;
        require(
            r.pid == self.worker
                && r.ticket == t.ticket
                && r.request == t.request
                && r.bytes == t.bytes
                && r.response == digest(&r.raw)
                && t.issued_ns <= r.start_ns
                && r.start_ns < r.end_ns
                && r.end_ns <= now,
            "callback",
        )?;
        let payload = receipt::validate(&r, self.phase == Phase::Evidence)?;
        self.responses.push(r.response.clone());
        if self.phase == Phase::Evidence {
            self.tool = Some(payload.clone());
            self.phase = Phase::Final;
        } else {
            self.answer = Some(payload.clone());
        }
        Ok(
            json!({"event":"observed","ticket":r.ticket,"response":r.response,"payload":payload,
            "until":t.end_ns,"observed_ns":now}),
        )
    }
}
