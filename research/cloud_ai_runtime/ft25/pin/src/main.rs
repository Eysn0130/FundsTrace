//! V12. Retain the M94 trusted host protocol and worker lifecycle.
//! Select one placement at birth, refuse a mismatched observation.
#[path = "../../lanes/src/process.rs"]
mod process;
use ft25_lanes::{Controller, Leg, Profile, Ready, Wave, MAX_FRAME, VERSION};
use ft25_pin::{eligible, inventory, Placement, CPU, POLICIES};
use ft25_runtime::{
    authority::{now_ns, Binding},
    require, Checked,
};
use process::{admission, resources, Worker};
use serde::{de::DeserializeOwned, Deserialize};
use serde_json::{json, Value};
use sha2::{Digest, Sha256};
use std::collections::BTreeMap;
use std::{
    env, fs,
    io::{self, BufRead, Read, Write},
    path::{Path, PathBuf},
    sync::mpsc::{self, Receiver, RecvTimeoutError, SyncSender},
    thread,
    time::Duration,
};

#[derive(Deserialize)]
#[serde(tag = "op", rename_all = "snake_case", deny_unknown_fields)]
enum Command {
    Start { wave: Wave },
    Cancel { id: u64 },
    Withdraw { binding: Binding },
    Shutdown {},
}

enum Event {
    Host(Command),
    Reply(usize, u64, Value),
    Dead,
    Expired,
    Closed,
}

fn frames<T: DeserializeOwned>(r: &mut impl BufRead, cap: u64) -> Checked<T> {
    let mut bytes = Vec::new();
    r.take(cap + 1)
        .read_until(b'\n', &mut bytes)
        .map_err(|_| "pipe")?;
    require(bytes.len() as u64 <= cap && bytes.ends_with(b"\n"), "frame")?;
    serde_json::from_slice(&bytes).map_err(|_| "invalid")
}

fn read_host(send: SyncSender<Event>) {
    let mut r = io::stdin().lock();
    while let Ok(cmd) = frames(&mut r, MAX_FRAME) {
        if send.send(Event::Host(cmd)).is_err() {
            return;
        }
    }
    let _ = send.send(Event::Closed);
}

fn emit(obj: Value) -> Checked<()> {
    let mut out = io::stdout().lock();
    writeln!(out, "{obj}")
        .and_then(|_| out.flush())
        .map_err(|_| "host_lost")
}

struct Machine {
    root: PathBuf,
    scripts: PathBuf,
    profile: Profile,
    tx: SyncSender<Event>,
    rx: Receiver<Event>,
    c: Controller,
    workers: Vec<Worker>,
    policy: Placement,
    callbacks: BTreeMap<(usize, u64), Value>,
}

impl Machine {
    fn dispatch(&mut self) -> Checked<()> {
        self.c.current(now_ns()?)?;
        let mem = admission(self.profile, &self.root, &self.workers)?;
        let end = self.c.end_ns();
        let mut started = Vec::new();
        for (slot, w) in self.workers.iter_mut().enumerate() {
            if w.active.is_some() {
                continue;
            }
            w.verify(&self.root)?;
            if let Some((t, body)) = self.c.take(slot, now_ns()?)? {
                let mask = self.policy.observe(slot, &w.descriptor(&self.root)?)?;
                w.verify(&self.root)?;
                started.push(json!({"slot":slot,"id":t.id,"sent_ns":t.sent_ns,"before":mask}));
                w.issue(t, body, end)?;
            }
        }
        if !started.is_empty() {
            emit(json!({"event":"sent","calls":started,"memory":mem}))?;
        }
        Ok(())
    }

    fn output(&mut self, pair: Ready) -> Checked<()> {
        let mut legs = json!({});
        for leg in pair.legs {
            let slot = leg.ticket.slot;
            let (role, _) = self.profile.layout()[slot];
            let mut desc = self.workers[slot].descriptor(&self.root)?;
            require(desc["worker"]["pid"] == leg.result["pid"], "wrong_pid")?;
            desc["sent_ns"] = json!(leg.ticket.sent_ns);
            desc["received_ns"] = json!(leg.received_ns);
            desc["after"] = self.callbacks.remove(&(slot, pair.id)).ok_or("receipt")?;
            desc["release"] = self.policy.observe(slot, &desc)?;
            self.workers[slot].verify(&self.root)?;
            desc["result"] = leg.result;
            legs[role] = desc;
        }
        let checked = now_ns()?;
        self.c.current(checked)?;
        emit(json!({"status":"ok","id":pair.id,"binding":pair.binding,
            "input_digest":pair.request,"rust_dispatch":true,"reuse":false,
            "checked_ns":checked,"legs":legs}))
    }

    fn wave(&mut self, wave: Wave) -> Checked<()> {
        let seq = wave.sequence;
        inventory()?;
        self.c.begin(wave, now_ns()?)?;
        if self.workers.is_empty() {
            let mem = admission(self.profile, &self.root, &[])?;
            emit(json!({"event":"admit","memory":mem}))?;
            for slot in 0..self.profile.layout().len() {
                self.c.current(now_ns()?)?;
                self.workers.push(self.policy.spawn(slot, || {
                    Worker::spawn(
                        &self.root,
                        &self.scripts,
                        self.profile,
                        slot,
                        self.tx.clone(),
                    )
                })?);
            }
        } else {
            self.dispatch()?;
        }
        while !self.c.complete() {
            let now = now_ns()?;
            self.c.current(now)?;
            resources()?;
            for w in &self.workers {
                w.loading(now)?;
            }
            let timeout = Duration::from_nanos((self.c.end_ns() - now).min(25_000_000));
            let (slot, received_ns, v) = match self.rx.recv_timeout(timeout) {
                Ok(Event::Reply(slot, at, v)) => (slot, at, v),
                Ok(Event::Expired) => return Err("timeout"),
                Ok(Event::Dead) => return Err("worker_exited"),
                Ok(Event::Closed) | Err(RecvTimeoutError::Disconnected) => return Err("host_lost"),
                Err(RecvTimeoutError::Timeout) => continue,
                Ok(Event::Host(Command::Cancel { id })) => {
                    self.c.cancel(id)?;
                    return Err("cancelled");
                }
                Ok(Event::Host(Command::Withdraw { binding })) => {
                    self.c.withdraw(&binding)?;
                    return Err("withdrawn");
                }
                Ok(Event::Host(_)) => return Err("interrupted"),
            };
            self.c.current(now_ns()?)?;
            let w = self.workers.get_mut(slot).ok_or("slot")?;
            if !w.ready() {
                w.attach(&self.root, v, received_ns)?;
                if self.workers.iter().all(Worker::ready) {
                    let group = self
                        .workers
                        .iter()
                        .enumerate()
                        .map(|(index, w)| {
                            let mut desc = w.descriptor(&self.root)?;
                            desc["birth_mask"] = self.policy.observe(index, &desc)?;
                            Ok(desc)
                        })
                        .collect::<Checked<Vec<_>>>()?;
                    emit(json!({"event":"loaded","workers":group}))?;
                    self.dispatch()?;
                }
                continue;
            }
            let ticket = w.active.take().ok_or("unsolicited")?;
            require(
                v["pid"] == w.verify(&self.root)?["pid"] && v["request"] == ticket.request,
                "wrong_callback",
            )?;
            if let Some(f) = v.get("failure") {
                return Err(if f == "timeout" {
                    "timeout"
                } else {
                    "worker_refused"
                });
            }
            admission(self.profile, &self.root, &self.workers)?;
            let w = self.workers.get(slot).ok_or("slot")?;
            let mask = self.policy.observe(slot, &w.descriptor(&self.root)?)?;
            w.verify(&self.root)?;
            require(
                self.callbacks.insert((slot, ticket.id), mask).is_none(),
                "receipt",
            )?;
            let leg = Leg {
                ticket,
                received_ns,
                result: v,
            };
            if let Some(pair) = self.c.receive(leg, now_ns()?)? {
                self.output(pair)?;
            }
            if !self.c.complete() {
                self.dispatch()?;
            }
        }
        require(
            self.callbacks.is_empty() && self.workers.iter().all(|w| w.active.is_none()),
            "pending",
        )?;
        self.c.current(now_ns()?)?;
        emit(json!({"event":"drained","sequence":seq}))
    }

    fn run(&mut self) -> Checked<()> {
        loop {
            match self.rx.recv_timeout(Duration::from_secs(20)) {
                Ok(Event::Host(Command::Start { wave })) => self.wave(wave)?,
                Ok(Event::Host(Command::Shutdown {})) => return Ok(()),
                Ok(Event::Host(_)) => return Err("stale"),
                Ok(Event::Expired) => return Err("timeout"),
                Ok(Event::Dead) => return Err("worker_exited"),
                Ok(Event::Reply(..)) => return Err("unsolicited"),
                Ok(Event::Closed) | Err(RecvTimeoutError::Disconnected) => return Err("host_lost"),
                Err(RecvTimeoutError::Timeout) => return Err("idle"),
            }
        }
    }
}

fn probe() -> Checked<()> {
    let layout = inventory()?;
    resources()?;
    for policy in POLICIES {
        let group = Placement::parse(policy)?;
        for slot in 0..3 {
            let expected = group.mask(slot)?;
            let mask = group.spawn(slot, || {
                require(eligible(0)? == expected, "mask")?;
                thread::Builder::new()
                    .spawn(|| eligible(0))
                    .map_err(|_| "thread")?
                    .join()
                    .map_err(|_| "join")?
            })?;
            require(mask == expected && eligible(0)? == CPU, "inheritance")?;
            let denied: Checked<()> = group.spawn(slot, || Err("probe_failed"));
            require(
                denied == Err("probe_failed") && eligible(0)? == CPU,
                "restore",
            )?;
        }
        emit(group.record(&layout)?)?;
    }
    Ok(())
}

fn run() -> Checked<()> {
    let mut args = env::args().skip(1);
    if args.len() == 1 && args.next().as_deref() == Some("probe") {
        return probe();
    }
    let root = PathBuf::from(args.next().ok_or("root")?);
    let scripts = PathBuf::from(args.next().ok_or("scripts")?);
    let name = args.next().ok_or("profile")?;
    let profile = Profile::named(&name)?;
    require(profile == Profile::Two, "profile")?;
    let policy = Placement::parse(&args.next().ok_or("placement")?)?;
    let placement = policy.record(&inventory()?)?;
    require(
        args.next().is_none()
            && root.is_absolute()
            && scripts.is_absolute()
            && scripts.join("worker.py").is_file(),
        "launch",
    )?;
    // SAFETY: Linux process attribute on this single-threaded controller.
    require(
        unsafe { libc::prctl(libc::PR_SET_CHILD_SUBREAPER, 1, 0, 0, 0) } == 0,
        "reaper",
    )?;
    let mut salt = [0; 32];
    fs::File::open("/dev/urandom")
        .and_then(|mut f| f.read_exact(&mut salt))
        .map_err(|_| "nonce")?;
    let binary = format!(
        "{:x}",
        Sha256::digest(fs::read(Path::new("/proc/self/exe")).map_err(|_| "elf")?)
    );
    let boot = format!(
        "{:x}",
        Sha256::new()
            .chain_update(salt)
            .chain_update(binary.as_bytes())
            .chain_update(placement.to_string().as_bytes())
            .finalize()
    );
    let c = Controller::new(profile, boot.clone())?;
    let (tx, rx) = mpsc::sync_channel(16);
    let sender = tx.clone();
    thread::Builder::new()
        .spawn(move || read_host(sender))
        .map_err(|_| "reader")?;
    let mut runtime = Machine {
        root,
        scripts,
        profile,
        tx,
        rx,
        c,
        workers: Vec::new(),
        policy,
        callbacks: BTreeMap::new(),
    };
    emit(
        json!({"event":"ready","boot":boot,"profile":name,"version":VERSION,
        "binary":binary,"reference":ft25_batch::SUPERVISOR,"placement":placement}),
    )?;
    runtime.run()
}

fn main() {
    let result = run();
    // Workers have already been dropped and reaped. No further delivery.
    let _ = emit(json!({"event":"closed","reason":result.err()}));
    if result.is_err() {
        std::process::exit(2);
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::io::Cursor;

    #[test]
    fn whole_bounded_frames_only() {
        let x = b"{\"op\":\"shutdown\"}\n";
        let n = x.len() as u64;
        assert!(frames::<Command>(&mut Cursor::new(x), n).is_ok());
        assert!(frames::<Command>(&mut Cursor::new(x), n - 1).is_err());
        assert!(frames::<Command>(&mut Cursor::new(&x[..x.len() - 1]), n).is_err());
        assert!(
            frames::<Command>(&mut Cursor::new(b"{\"op\":\"shutdown\",\"id\":1}\n"), 64).is_err()
        );
    }
}
