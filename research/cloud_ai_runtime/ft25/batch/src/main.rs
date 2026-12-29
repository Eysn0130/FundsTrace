//! Private bounded pipes only. The local test parent owns worker
//! dispatch, current grants and cancellation. No model-facing control API.
mod process;

use ft25_batch::{index_proof, Exchange, Mode, Next, Owner, Session, VERSION};
use ft25_runtime::{authority::now_ns, require, Checked};
use ft_lab::scheduler::Scope;
use process::{binary, Worker};
use serde::Deserialize;
use serde_json::{json, Value};
use sha2::{Digest, Sha256};
use std::{
    env,
    fs::File,
    io::{self, BufRead, Read, Write},
    path::{Path, PathBuf},
};

#[derive(Deserialize)]
#[serde(tag = "op", rename_all = "snake_case", deny_unknown_fields)]
enum Command {
    Hello,
    Attest {
        worker: Worker,
    },
    Bind {
        owner: Box<Owner>,
        plan: Vec<String>,
        origin: Scope,
        items: [String; 3],
        index: Box<Exchange>,
    },
    Start {
        owner: Box<Owner>,
        inputs: [String; 3],
        until: u64,
    },
    Observe {
        owner: Box<Owner>,
        ticket: String,
        exchange: Box<Exchange>,
    },
    Release {
        owner: Box<Owner>,
        ticket: String,
    },
    Cancel {
        owner: Box<Owner>,
        ticket: String,
    },
    Withdraw {
        owner: Box<Owner>,
    },
}

struct Control {
    root: PathBuf,
    session: Session,
    worker: Option<(Worker, String)>,
    until: Option<u64>,
    hello: Value,
}

fn dispatch(x: Next) -> Value {
    json!({"ticket":x.ticket,"body":x.body})
}

impl Control {
    fn new() -> Checked<Self> {
        let mut args = env::args().skip(1);
        let mode = match args.next().as_deref() {
            Some("single") => Mode::Single,
            Some("packed") => Mode::Packed,
            _ => return Err("mode"),
        };
        let root = PathBuf::from(args.next().ok_or("root")?);
        require(
            args.next().is_none()
                && root.is_absolute()
                && root.canonicalize().is_ok_and(|p| p == root),
            "root",
        )?;
        let binary = binary(Path::new("/proc/self/exe"))?;
        let mut buf = [0; 32];
        File::open("/dev/urandom")
            .and_then(|mut f| f.read_exact(&mut buf))
            .map_err(|_| "boot")?;
        let boot = format!("{:x}", Sha256::digest(buf));
        let hello = json!({"binary":binary,"mode":mode.name(),"version":VERSION,"boot":boot});
        Ok(Self {
            root,
            session: Session::new(binary, boot, mode)?,
            worker: None,
            until: None,
            hello,
        })
    }

    fn live(&mut self) -> Checked<()> {
        let (worker, key) = self.worker.as_ref().ok_or("unattested")?;
        if worker.identify(&self.root, false).as_ref() != Ok(key) {
            self.session.invalidate()?;
            return Err("worker_changed");
        }
        Ok(())
    }

    fn after(&mut self, owner: &Owner, value: Value) -> Checked<Value> {
        self.live()?;
        let now = now_ns()?;
        if now >= owner.expires || self.until.is_none_or(|u| now >= u) {
            self.session.invalidate()?;
            return Err("deadline");
        }
        Ok(value)
    }

    fn command(&mut self, request: Command) -> Checked<Value> {
        match request {
            Command::Hello => Ok(self.hello.clone()),
            Command::Attest { worker } => {
                require(self.worker.is_none(), "active")?;
                let key = worker.identify(&self.root, true)?;
                self.worker = Some((worker, key.clone()));
                Ok(json!({"worker": key}))
            }
            Command::Bind {
                owner,
                plan,
                origin,
                items,
                index,
            } => {
                self.live()?;
                require(
                    self.worker
                        .as_ref()
                        .is_some_and(|(_, key)| *key == owner.worker),
                    "wrong_worker",
                )?;
                let proofs = index_proof(&owner, &origin, &items, &index)?;
                let id = owner.binding.id();
                self.session.bind(*owner, plan, now_ns()?)?;
                Ok(json!({"authority": id,"index":proofs}))
            }
            Command::Start {
                owner,
                inputs,
                until,
            } => {
                self.live()?;
                let next = self.session.start(&owner, inputs, until, now_ns()?)?;
                self.until = Some(until);
                self.after(&owner, dispatch(next))
            }
            Command::Observe {
                owner,
                ticket,
                exchange,
            } => {
                self.live()?;
                let next = self
                    .session
                    .observe(&owner, &ticket, &exchange, now_ns()?)?;
                self.after(&owner, dispatch(next))
            }
            Command::Release { owner, ticket } => {
                self.live()?;
                let proofs = self.session.release(&owner, &ticket, now_ns()?)?;
                let out = self.after(&owner, json!({"rows":proofs}))?;
                self.until = None;
                Ok(out)
            }
            Command::Withdraw { owner } => {
                self.session.withdraw(&owner)?;
                self.until = None;
                Ok(json!({"withdrawn":true}))
            }
            Command::Cancel { owner, ticket } => {
                self.session.cancel(&owner, &ticket)?;
                self.until = None;
                Ok(json!({"cancelled":true}))
            }
        }
    }
}

fn run() -> Checked<()> {
    let mut control = Control::new()?;
    let mut input = io::stdin().lock();
    let mut output = io::stdout().lock();
    let mut line = Vec::new();
    let cap = 1024 * 1024;
    for seq in 1u64.. {
        line.clear();
        if input
            .by_ref()
            .take(cap + 1)
            .read_until(b'\n', &mut line)
            .map_err(|_| "read")?
            == 0
        {
            return control.session.invalidate();
        }
        require(
            line.len() <= cap as usize && line.last() == Some(&b'\n'),
            "framing",
        )?;
        let intent = serde_json::from_slice(&line).map_err(|_| "protocol")?;
        let reply = match control.command(intent) {
            Ok(value) => json!({"seq":seq,"ok":true,"result":value}),
            Err(code) => json!({"seq":seq,"ok":false,"code":code}),
        };
        writeln!(output, "{reply}")
            .and_then(|_| output.flush())
            .map_err(|_| "write")?;
    }
    Err("sequence")
}

fn main() {
    if run().is_err() {
        std::process::exit(1);
    }
}
