//! Trusted host pipe. Never dispatch or deliver a model answer from this process.
#[path = "../../batch/src/process.rs"]
mod process;

use ft25_intake::{Context, Intake, Mode, Observed, Offer, VERSION};
use ft25_runtime::{
    authority::{now_ns, Binding},
    require, Checked,
};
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
enum Request {
    Attest { worker: Box<Worker> },
    Present { origin_ns: u64, offers: Vec<Offer> },
    Observe { receipt: Box<Observed> },
    Withdraw { binding: Box<Binding> },
    Finish,
}

struct Run {
    root: PathBuf,
    mode: Mode,
    controller: String,
    boot: String,
    identity: Option<(Worker, String)>,
    intake: Option<Intake>,
}

impl Run {
    fn new() -> Checked<Self> {
        let mut args = env::args().skip(1);
        let mode = match args.next().as_deref() {
            Some("eager") => Mode::Eager,
            Some("window") => Mode::Window,
            _ => return Err("mode"),
        };
        let root = PathBuf::from(args.next().ok_or("root")?);
        require(
            args.next().is_none()
                && root.is_absolute()
                && root.canonicalize().is_ok_and(|p| p == root),
            "root",
        )?;
        let controller = binary(Path::new("/proc/self/exe"))?;
        let mut buf = [0; 32];
        File::open("/dev/urandom")
            .and_then(|mut f| f.read_exact(&mut buf))
            .map_err(|_| "boot")?;
        let boot = format!("{:x}", Sha256::digest(buf));
        Ok(Self {
            root,
            mode,
            controller,
            boot,
            identity: None,
            intake: None,
        })
    }

    fn current(&self) -> Checked<String> {
        let (worker, prior) = self.identity.as_ref().ok_or("attest")?;
        require(
            worker.identify(&self.root, false)? == *prior,
            "worker_changed",
        )?;
        Ok(prior.clone())
    }

    fn run(&mut self, req: Request) -> Checked<Value> {
        match req {
            Request::Attest { worker } => {
                require(self.identity.is_none(), "duplicate")?;
                let hash = worker.identify(&self.root, true)?;
                self.identity = Some((*worker, hash.clone()));
                Ok(
                    json!({"schema":VERSION,"mode":self.mode,"controller":self.controller,"boot":self.boot,"worker":hash}),
                )
            }
            Request::Present { origin_ns, offers } => {
                require(self.intake.is_none(), "already_presented")?;
                let context = Context {
                    controller: self.controller.clone(),
                    boot: self.boot.clone(),
                    worker: self.current()?,
                    mode: self.mode,
                };
                let (intake, jobs) = Intake::open(context, origin_ns, offers, now_ns()?)?;
                let counts = intake.counts();
                self.intake = Some(intake);
                Ok(json!({"dispatch":jobs,"counts":counts}))
            }
            Request::Observe { receipt } => {
                let actual = self.current()?;
                let intake = self.intake.as_mut().ok_or("missing")?;
                let step = intake.observe(*receipt, &actual, now_ns()?)?;
                Ok(json!({"observation":step,"counts":intake.counts()}))
            }
            Request::Withdraw { binding } => {
                // Revocation cannot depend on continued availability of a worker.
                let intake = self.intake.as_mut().ok_or("missing")?;
                let removed = intake.withdraw(&binding)?;
                Ok(json!({"withdrawn":removed,"counts":intake.counts()}))
            }
            Request::Finish => {
                let counts = self.intake.as_ref().ok_or("missing")?.finish()?;
                Ok(json!({"final":counts}))
            }
        }
    }
}

fn serve() -> Checked<()> {
    let mut state = Run::new()?;
    let mut input = io::stdin().lock();
    let mut output = io::stdout().lock();
    loop {
        let mut frame = Vec::new();
        let size = input
            .by_ref()
            .take(256 * 1024 + 1)
            .read_until(b'\n', &mut frame)
            .map_err(|_| "input")?;
        require(
            (1..=256 * 1024).contains(&size) && frame.last() == Some(&b'\n'),
            "frame",
        )?;
        let req = serde_json::from_slice(&frame).map_err(|_| "schema")?;
        let end = matches!(req, Request::Finish);
        let reply = state.run(req)?;
        writeln!(output, "{reply}")
            .and_then(|_| output.flush())
            .map_err(|_| "output")?;
        if end {
            return Ok(());
        }
    }
}

fn main() {
    if let Err(reason) = serve() {
        println!("{}", json!({"refused":reason}));
        std::process::exit(2)
    }
}
