//! Versioned local policy process. Only its parent host owns provider
//! sockets. Denials carry constant codes, never request or evidence text.
use ft25_runtime::{
    authority::{now_ns, Authority, Binding, Purpose},
    positions::{Install, Plan, Resources, Role, Worker},
    require,
    review::{Request, Session, Tool, Turn},
    vectors::{Kind, Lookup, Query, Store, Verified},
    Checked,
};
use serde::Deserialize;
use serde_json::{json, Value};
use std::io::{self, BufRead, Read, Write};

#[derive(Debug, Deserialize)]
#[serde(tag = "op", rename_all = "snake_case", deny_unknown_fields)]
enum Command {
    Hello,
    Bind {
        binding: Binding,
    },
    Place {
        binding: Binding,
        role: Role,
    },
    Open {
        binding: Binding,
        question: String,
        end: u64,
    },
    Send {
        binding: Binding,
        worker: Worker,
        install: Install,
        turn: Turn,
        body: String,
        limit: u64,
    },
    Finish {
        binding: Binding,
        worker: Worker,
        install: Install,
        sha256: String,
        response_sha256: String,
        response_bytes: usize,
    },
    Tool {
        binding: Binding,
        receipt: Tool,
    },
    Revoke {
        binding: Binding,
    },
    Lookup {
        binding: Binding,
        kind: Kind,
        request: String,
        model: String,
        deadline: u64,
    },
    Store {
        binding: Binding,
        ticket: u64,
        request_sha256: String,
        vector_sha256: String,
        vectors: String,
        input_counts: Vec<usize>,
        usage: usize,
    },
    Pressure,
}

struct Runtime {
    plan: Plan,
    owner: u32,
    authority: Authority,
    bound: Option<Binding>,
    session: Option<Session>,
    store: Store,
}

impl Runtime {
    fn check(&self, b: &Binding) -> Checked<()> {
        require(self.bound.as_ref() == Some(b), "unbound_review")?;
        self.authority.active(b)
    }
    fn live(&mut self) -> Checked<&mut Session> {
        self.session.as_mut().ok_or("closed")
    }

    fn serve(&mut self, cmd: Command) -> Checked<Value> {
        let at = now_ns()?;
        let value = match cmd {
            Command::Hello => {
                json!({"release":env!("CARGO_PKG_VERSION"),"plan":self.plan,"pid":std::process::id(),"parent":self.owner})
            }
            Command::Bind { binding: b } => {
                if b.purpose == Purpose::Knowledge {
                    self.store.bind(b.clone())?;
                } else {
                    require(self.bound.is_none(), "review_busy")?;
                    self.authority.bind(b.clone())?;
                    self.bound = Some(b.clone());
                }
                json!({"authority":b.id()})
            }
            Command::Place { binding: b, role } => {
                self.check(&b)?;
                require(b.purpose == Purpose::Pair || role == Role::First, "role")?;
                let plan = Resources::measure()?.layout(self.plan, role)?;
                json!({"authority":b.id(),"placement":plan})
            }
            Command::Open {
                binding: b,
                question,
                end,
            } => {
                self.check(&b)?;
                require(self.session.is_none(), "already_open")?;
                self.session = Some(Session::open(b.clone(), question, at, end)?);
                json!({"authority":b.id(),"end":end})
            }
            Command::Send {
                binding: b,
                worker: w,
                install,
                turn,
                body,
                limit,
            } => {
                self.check(&b)?;
                let config = w.inspect(self.plan, self.owner, &install)?;
                let request = Request {
                    binding: &b,
                    turn,
                    worker: w,
                    body: &body,
                    limit,
                };
                let approved = self.live()?.send(request, now_ns()?)?;
                require(now_ns()? < limit, "expired")?;
                json!({"authority":b.id(),"sha256":approved,"worker":w,"params":config,"limit":limit})
            }
            Command::Finish {
                binding: b,
                worker: w,
                install,
                sha256,
                response_sha256,
                response_bytes,
            } => {
                self.check(&b)?;
                require(
                    ft25_runtime::digest_valid(&response_sha256)
                        && response_bytes > 0
                        && response_bytes <= 16 << 20,
                    "response",
                )?;
                let config = w.inspect(self.plan, self.owner, &install)?;
                self.live()?.finish(&b, &sha256, w, now_ns()?)?;
                json!({"authority":b.id(),"sha256":sha256,"worker":w,"params":config,
                    "response_sha256":response_sha256,"response_bytes":response_bytes})
            }
            Command::Tool {
                binding: b,
                receipt,
            } => {
                self.check(&b)?;
                self.live()?.tool(&b, receipt, at)?;
                json!({"authority":b.id()})
            }
            Command::Revoke { binding: b } => {
                let mut counts = (0, 0);
                if b.purpose == Purpose::Knowledge {
                    self.store.revoke(&b)?;
                } else {
                    self.check(&b)?;
                    self.authority.revoke(&b)?;
                    if let Some(mut s) = self.session.take() {
                        counts = s.counts();
                        s.cancel();
                    }
                    self.bound = None;
                }
                json!({"revoked":b.id(),"responses":counts.0,"delivered":counts.1})
            }
            Command::Lookup {
                binding: b,
                kind,
                request,
                model,
                deadline,
            } => {
                let q = Query {
                    binding: &b,
                    kind,
                    model: &model,
                    request: &request,
                    deadline,
                };
                let found = self.store.lookup(q, at)?;
                require(now_ns()? < deadline, "expired")?;
                match found {
                    Lookup::Hit(v) => {
                        json!({"authority":b.id(),"hit":true,"vectors":v.vectors,"proof":v.proof})
                    }
                    Lookup::Miss(ticket) => json!({"authority":b.id(),"hit":false,"ticket":ticket}),
                }
            }
            Command::Store {
                binding: b,
                ticket,
                request_sha256,
                vector_sha256,
                vectors,
                input_counts,
                usage,
            } => {
                let input = Verified {
                    binding: &b,
                    ticket,
                    request_sha256: &request_sha256,
                    vector_sha256: &vector_sha256,
                    vectors: &vectors,
                    input_counts: &input_counts,
                    usage,
                };
                self.store.accept(input, at)?;
                json!({"authority":b.id(),"bytes":self.store.bytes(),"proof":vector_sha256})
            }
            Command::Pressure => {
                self.store.pressure();
                if let Some(ref mut s) = self.session {
                    s.cancel();
                }
                json!({"retained":self.store.bytes()})
            }
        };
        Ok(value)
    }
}

fn main() -> io::Result<()> {
    let plan = match std::env::args().nth(1).as_deref() {
        Some("reference") => Plan::Reference,
        Some("pinned") => Plan::Pinned,
        _ => return Err(io::Error::other("explicit mode required")),
    };
    // SAFETY: getppid has no preconditions. Parent owns both pipe ends.
    let owner = unsafe { libc::getppid() } as u32;
    let mut runtime = Runtime {
        plan,
        owner,
        authority: Authority::default(),
        bound: None,
        session: None,
        store: Store::default(),
    };
    let mut input = io::stdin().lock();
    let mut output = io::stdout().lock();
    let mut seq = 0u64;
    loop {
        let mut buf = Vec::new();
        if input
            .by_ref()
            .take((4 << 20) + 1)
            .read_until(b'\n', &mut buf)?
            == 0
        {
            break;
        }
        if buf.len() > 4 << 20 || buf.last() != Some(&b'\n') {
            return Err(io::Error::other("frame"));
        }
        seq = seq
            .checked_add(1)
            .ok_or_else(|| io::Error::other("sequence"))?;
        let parsed = serde_json::from_slice::<Command>(&buf).map_err(|_| "format");
        let answer = match parsed.and_then(|x| runtime.serve(x)) {
            Ok(v) => json!({"seq":seq,"ok":true,"result":v}),
            Err(code) => {
                if let Some(s) = runtime.session.as_mut() {
                    s.cancel();
                }
                runtime.store.pressure();
                json!({"seq":seq,"ok":false,"code":code})
            }
        };
        writeln!(output, "{answer}")?;
        output.flush()?;
    }
    Ok(())
}
