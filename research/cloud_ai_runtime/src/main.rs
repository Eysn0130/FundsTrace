//! Linux driver. NDJSON from a single trusted host over private pipes.
use ft_lab::{attestation::owned, scheduler::*};
use serde::Deserialize;
use serde_json::{json, Value};
use std::{
    collections::HashMap,
    env, fs,
    io::{self, BufRead, BufReader, Read, Write},
    os::unix::process::CommandExt,
    path::{Path, PathBuf},
    process::{Child, Command, Stdio},
    sync::mpsc::{self, SyncSender},
    thread,
    time::{Duration, Instant},
};
type Role = &'static str;
#[derive(Deserialize)]
#[serde(tag = "op", rename_all = "snake_case", deny_unknown_fields)]
enum Request {
    Bind {
        scope: Scope,
        lane: Lane,
    },
    Revoke {
        scope: Scope,
    },
    Submit {
        id: u64,
        scope: Scope,
        lane: Lane,
        body: String,
        ms: u64,
    },
    Cancel {
        id: u64,
    },
    Hold {
        on: bool,
    },
    Status,
    Reserve {
        mib: u64,
    },
    Accept {
        id: u64,
        scope: Scope,
        response: String,
    },
    Shutdown,
}
enum Event {
    Command(Result<Request, ()>, Instant),
    Closed,
    Reply(Role, u64, Value),
    Dead(Role, u64),
}
fn emit(v: Value) {
    println!("{v}");
}
fn fail(id: u64, reason: &str) {
    emit(json!({"id":id,"status":reason}));
}

struct Prefix {
    scope: Scope,
    payload: String,
    answer: String,
    id: u64,
    response: String,
    accepted: bool,
}

struct Worker {
    child: Child,
    threads: u8,
    generation: u64,
    info: Option<Value>,
    since: Instant,
    prefix: Option<Prefix>,
    pending: Option<(u64, String)>,
}
impl Drop for Worker {
    fn drop(&mut self) {
        // Each adapter is a process-group leader. The pid is pinned until
        // wait(), and no unrelated group is addressed. Interrupt both
        // processes before waiting, including an in-flight model load.
        // If Python dies while exiting, subreaping transfers the server here.
        let group = -(self.child.id() as i32);
        self.child.stdin.take();
        unsafe {
            libc::kill(group, libc::SIGKILL);
        }
        let _ = self.child.wait();
        loop {
            let n = unsafe { libc::waitpid(group, std::ptr::null_mut(), 0) };
            if n >= 0 {
                continue;
            }
            let e = io::Error::last_os_error();
            if e.kind() == io::ErrorKind::Interrupted {
                continue;
            }
            assert_eq!(e.raw_os_error(), Some(libc::ECHILD), "group cleanup");
            break;
        }
    }
}
impl Worker {
    fn start(root: &Path, role: Role, n: u8, gen: u64, tx: SyncSender<Event>) -> io::Result<Self> {
        let script = Path::new(env!("CARGO_MANIFEST_DIR")).join("worker.py");
        let loader = concat!(
            "import runpy,sys;sys.path.insert(0,sys.argv[1]);",
            "del sys.argv[1];runpy.run_module('worker',run_name='__main__')"
        );
        let mut cmd = Command::new("python3");
        let parent = std::process::id() as i32;
        // Install the parent-death signal before exec, including the gap
        // before Python can import its adapter. Only syscalls in this hook.
        unsafe {
            cmd.pre_exec(move || {
                if libc::prctl(libc::PR_SET_PDEATHSIG, libc::SIGKILL, 0, 0, 0) != 0 {
                    return Err(io::Error::last_os_error());
                }
                if libc::getppid() != parent {
                    return Err(io::Error::from_raw_os_error(libc::ESRCH));
                }
                Ok(())
            });
        }
        let mut child = cmd
            .process_group(0)
            .args(["-IB", "-c", loader])
            .arg(script.parent().unwrap())
            .arg(root)
            .arg(role)
            .arg(n.to_string())
            .env_clear()
            .env("PATH", env::var_os("PATH").unwrap_or_default())
            .stdin(Stdio::piped())
            .stdout(Stdio::piped())
            .spawn()?;
        let stdout = child.stdout.take().unwrap();
        thread::spawn(move || {
            let mut reader = BufReader::new(stdout);
            loop {
                let mut b = Vec::new();
                let read = reader.by_ref().take(40 << 20).read_until(b'\n', &mut b);
                if !matches!(read,Ok(n) if n>0) || !b.ends_with(b"\n") {
                    break;
                }
                let Ok(v) = serde_json::from_slice(&b) else {
                    break;
                };
                if tx.send(Event::Reply(role, gen, v)).is_err() {
                    return;
                }
            }
            let _ = tx.send(Event::Dead(role, gen));
        });
        Ok(Self {
            child,
            threads: n,
            generation: gen,
            info: None,
            since: Instant::now(),
            prefix: None,
            pending: None,
        })
    }
}

struct Active {
    job: Job,
    started: Instant,
    replies: HashMap<Role, Value>,
    reuse: bool,
    provisional: String,
    wire_prefix: String,
    sequence: u64,
}
struct Runtime {
    root: PathBuf,
    tx: SyncSender<Event>,
    queue: Queue,
    active: Option<Active>,
    workers: HashMap<Role, Worker>,
    next: u64,
    paired: bool,
    split: u8,
    joint: bool,
    threads: u8,
    held: bool,
    grace: Instant,
    idle: Duration,
    cache: bool,
    stream: bool,
    circuit: Circuit,
    last_submission: u64,
    reserve_mib: u64,
    rss_peak: u64,
    samples: u64,
}

fn read(path: &str) -> Option<u64> {
    fs::read_to_string(path).ok()?.trim().parse().ok()
}
fn mem() -> Option<(u64, u64)> {
    let total = read("/sys/fs/cgroup/memory.max")? >> 20;
    let stat = fs::read_to_string("/sys/fs/cgroup/memory.stat").ok()?;
    let field = |s: &str| -> Option<u64> {
        stat.lines()
            .find_map(|l| l.strip_prefix(s)?.trim().parse().ok())
    };
    let anon = field("anon ")?;
    let kernel = field("kernel ")?;
    let shared = field("shmem ")?;
    Some((total, (anon + kernel + shared) >> 20))
}
fn cpu_ok() -> bool {
    let Ok(c) = fs::read_to_string("/sys/fs/cgroup/cpu.max") else {
        return false;
    };
    let mut words = c.split_whitespace();
    let q = words
        .next()
        .and_then(|n| n.parse::<u64>().ok())
        .unwrap_or(0);
    let p = words
        .next()
        .and_then(|n| n.parse::<u64>().ok())
        .unwrap_or(0);
    p > 0 && q / p >= 4 && thread::available_parallelism().is_ok_and(|v| v.get() >= 4)
}
impl Runtime {
    // Count only this process and children whose pids we own. Do not assume
    // CONFIG_CHECKPOINT_RESTORE or rely on unrelated processes in /proc.
    fn sample(&mut self) {
        if self.workers.is_empty() {
            return;
        }
        let mut rss = 0;
        let mut pids = vec![std::process::id() as u64];
        for worker in self.workers.values() {
            pids.push(worker.child.id() as u64);
            let Some(pid) = worker.info.as_ref().and_then(|v| v["pid"].as_u64()) else {
                return;
            };
            pids.push(pid);
        }
        for pid in pids {
            let Ok(s) = fs::read_to_string(format!("/proc/{pid}/status")) else {
                return;
            };
            let Some(kib) = s
                .lines()
                .find(|l| l.starts_with("VmRSS:"))
                .and_then(|l| l.split_whitespace().nth(1)?.parse::<u64>().ok())
            else {
                return;
            };
            rss += kib;
        }
        self.rss_peak = self.rss_peak.max(rss);
        self.samples += 1;
    }

    fn end(&mut self, reason: &str) {
        let Some(a) = self.active.take() else { return };
        for r in a.job.lane.roles() {
            self.workers.remove(r);
        }
        emit(
            json!({"id":a.job.id,"status":reason,"elapsed_ms":a.job.arrived.elapsed().as_millis(),
 "completed_legs":a.replies.len()}),
        );
    }
    fn sweep(&mut self, cancel: Option<u64>) {
        let now = Instant::now();
        for (id, why) in self.queue.sweep(now, cancel) {
            fail(id, why);
        }
        if let Some(a) = &self.active {
            let j = &a.job;
            if !self.queue.current(j) {
                self.end("stale")
            } else if cancel == Some(j.id) {
                self.end("cancelled")
            } else if j.deadline <= now {
                self.end("timeout")
            }
        }
    }
    fn command(&mut self, c: Request, at: Instant) -> bool {
        match c {
            Request::Bind { scope, lane } => {
                let session = scope.session;
                let ok = self.queue.bind(scope, lane);
                if ok {
                    for w in self.workers.values_mut() {
                        if w.prefix
                            .as_ref()
                            .is_some_and(|p| p.scope.session == session)
                        {
                            w.prefix = None
                        }
                    }
                }
                self.sweep(None);
                emit(json!({"ack":"bind","ok":ok}))
            }
            Request::Revoke { scope } => {
                let ok = self.queue.revoke(&scope);
                if ok {
                    for w in self.workers.values_mut() {
                        if w.prefix.as_ref().is_some_and(|p| p.scope == scope) {
                            w.prefix = None
                        }
                    }
                }
                self.sweep(None);
                emit(json!({"ack":"revoke","ok":ok}))
            }
            Request::Submit {
                id,
                scope,
                lane,
                body,
                ms,
            } => {
                if id <= self.last_submission {
                    // Do not deliver a second terminal result under a live ID.
                    emit(json!({"ack":"submit","ok":false,"reason":"duplicate"}));
                    return true;
                }
                self.last_submission = id;
                if self.held {
                    fail(id, "held");
                    return true;
                }
                let admitted = Job::new(id, lane, scope, body, ms, at).and_then(|j| {
                    if !self.queue.current(&j) {
                        return Err("stale");
                    }
                    if !ft_lab::wire::valid(lane, &j.body) {
                        return Err("invalid_request");
                    }
                    if Instant::now() >= j.deadline {
                        return Err("timeout");
                    }
                    self.queue.enqueue(j)
                });
                if let Err(e) = admitted {
                    fail(id, e);
                    return true;
                }
                if let Some(a) = &self.active {
                    if lane.priority() < a.job.lane.priority() {
                        self.end("preempted")
                    }
                }
            }
            Request::Cancel { id } => {
                self.sweep(Some(id));
                emit(json!({"ack":"cancel"}))
            }
            Request::Hold { on } => {
                self.held = on;
                if on {
                    self.end("held");
                    self.workers.clear();
                    while let Some(j) = self.queue.pop(false) {
                        fail(j.id, "held");
                    }
                }
                emit(json!({"ack":"hold","held":on}))
            }
            Request::Reserve { mib } => {
                self.reserve_mib = mib;
                if let Some((total, used)) = mem() {
                    if used.saturating_add(mib).saturating_add(1024) >= total {
                        self.end("pressure");
                        self.workers.clear();
                    }
                }
                emit(json!({"ack":"reserve","mib":mib}))
            }
            Request::Accept {
                id,
                scope,
                response,
            } => {
                let ok = self
                    .workers
                    .get_mut(Q)
                    .and_then(|w| w.prefix.as_mut())
                    .is_some_and(|p| {
                        if p.scope == scope && p.id == id && p.response == response && !p.accepted {
                            p.accepted = true;
                            true
                        } else {
                            false
                        }
                    });
                emit(json!({"ack":"accept","ok":ok}))
            }
            Request::Status => {
                let ws:Vec<_>=self.workers.iter().map(|(role,w)|json!({"role":role,"generation":w.generation,"pid":w.info.as_ref().map(|v|&v["pid"]),"adapter":w.child.id()})).collect();
                emit(
                    json!({"ack":"status","workers":ws,"held":self.held,"active":self.active.as_ref().map(|a|a.job.id),"starts":self.next,"sampled_rss_kib":self.rss_peak,"samples":self.samples,"reserve_mib":self.reserve_mib}),
                )
            }
            Request::Shutdown => return false,
        }
        true
    }
    fn receive(&mut self, r: Role, g: u64, v: Value) {
        let Some(w) = self.workers.get_mut(r) else {
            return;
        };
        if w.generation != g {
            return;
        }
        if w.info.is_none() {
            if !owned(&self.root, &v, r, w.threads, w.child.id()) {
                self.circuit.failed(r);
                self.end("attestation_failed");
                return;
            }
            w.info = Some(v);
            return;
        }
        let Some(a) = self.active.as_mut() else {
            return;
        };
        let Some((id, hash)) = w.pending.take() else {
            self.end("unexpected_response");
            return;
        };
        if let Some(failure) = v["failure"].as_str() {
            if id != a.job.id || v["request"] != hash || v["pid"] != w.info.as_ref().unwrap()["pid"]
            {
                self.end("provenance_failed");
            } else {
                self.end(match failure {
                    "timeout" => "timeout",
                    "over_budget" => "over_budget",
                    _ => "contract_refused",
                });
            }
            return;
        }
        if let Some(text) = v["delta"].as_str() {
            let bytes = v["wire_fragment"].as_str().unwrap_or("");
            if r != Q
                || !self.stream
                || a.job.lane != Lane::Chat
                || id != a.job.id
                || v["request"] != hash
                || v["pid"] != w.info.as_ref().unwrap()["pid"]
                || text.is_empty()
                || bytes.is_empty()
                || a.wire_prefix.len() + bytes.len() > 16 << 20
                || a.provisional.len() + text.len() > 16 << 20
            {
                self.end("unapproved_delta");
                return;
            }
            if !self.queue.current(&a.job) || a.job.deadline <= Instant::now() {
                self.sweep(None);
                return;
            }
            a.provisional.push_str(text);
            a.wire_prefix.push_str(bytes);
            a.sequence += 1;
            w.pending = Some((id, hash));
            emit(
                json!({"event":"delta","job":id,"epoch":a.job.scope.epoch,"scope_digest":a.job.scope.identity(),"generation":g,
                "sequence":a.sequence,"content":text,"wire_fragment":bytes,"provisional":true}),
            );
            return;
        }
        if id != a.job.id
            || v["request"] != hash
            || v["pid"] != w.info.as_ref().unwrap()["pid"]
            || (a.sequence > 0
                && (v["answer"] != a.provisional
                    || !v["raw"]
                        .as_str()
                        .is_some_and(|s| s.starts_with(&a.wire_prefix))))
            || v["response"] != digest(v["raw"].as_str().unwrap_or(""))
        {
            self.end("provenance_failed");
            return;
        }
        if !owned(
            &self.root,
            w.info.as_ref().unwrap(),
            r,
            w.threads,
            w.child.id(),
        ) {
            self.end("worker_identity_lost");
            return;
        }
        self.circuit.completed(r);
        w.since = Instant::now();
        a.replies
            .insert(r, json!({"generation":g,"worker":w.info,"result":v}));
        if a.replies.len() == a.job.lane.roles().len() {
            if !self.queue.current(&a.job) || a.job.deadline <= Instant::now() {
                self.sweep(None);
                return;
            }
            let a = self.active.take().unwrap();
            if r == Q && self.cache && a.job.lane == Lane::Chat {
                let reply = &a.replies[Q]["result"];
                if let (Some(ans), Some(response)) =
                    (reply["answer"].as_str(), reply["response"].as_str())
                {
                    w.prefix = Some(Prefix {
                        scope: a.job.scope.clone(),
                        id,
                        answer: ans.into(),
                        payload: a.job.body.clone(),
                        response: response.into(),
                        accepted: false,
                    });
                }
            }
            if a.job.lane.priority() == 0 {
                self.grace = Instant::now() + Duration::from_secs(20)
            }
            emit(json!({"status":"ok","id":id,"epoch":a.job.scope.epoch,
                "scope_digest":a.job.scope.identity(),"input_digest":digest(&a.job.body),
                "queue_ms":a.started.duration_since(a.job.arrived).as_micros() as f64/1000.,
 "elapsed_ms":a.job.arrived.elapsed().as_micros() as f64/1000.,"rust_dispatch":true,"reuse":a.reuse,"legs":a.replies}));
        }
    }
    fn other_mib(&self, used: u64) -> u64 {
        let charged = self
            .workers
            .values()
            .filter_map(|w| {
                let pid = w.info.as_ref()?["pid"].as_u64()?;
                let s = fs::read_to_string(format!("/proc/{pid}/status")).ok()?;
                s.lines()
                    .find(|l| l.starts_with("RssAnon:"))?
                    .split_whitespace()
                    .nth(1)?
                    .parse::<u64>()
                    .ok()
            })
            .sum::<u64>()
            / 1024;
        used.saturating_sub(charged)
            .saturating_add(self.reserve_mib)
    }

    fn step(&mut self) {
        self.sweep(None);
        if self.held {
            return;
        }
        if self.active.is_none() {
            self.workers.retain(|_, w| w.since.elapsed() < self.idle);
            if !self.workers.is_empty() {
                let current: Vec<_> = self.workers.keys().copied().collect();
                if mem().is_none_or(|(total, used)| !admit(total, self.other_mib(used), &current)) {
                    self.workers.clear();
                }
            }
            if let Some(j) = self.queue.pop(self.grace > Instant::now()) {
                if self.circuit.blocked(j.lane) {
                    fail(j.id, "circuit_open");
                    return;
                }
                self.active = Some(Active {
                    job: j,
                    started: Instant::now(),
                    replies: HashMap::new(),
                    reuse: false,
                    provisional: String::new(),
                    wire_prefix: String::new(),
                    sequence: 0,
                });
            } else {
                return;
            }
        }
        let a = self.active.as_ref().unwrap();
        let roles = a.job.lane.roles();
        let Some((total, used)) = mem() else {
            self.end("unknown_limit");
            return;
        };
        if used.saturating_add(self.reserve_mib).saturating_add(1024) >= total || !cpu_ok() {
            self.end("pressure");
            self.workers.clear();
            return;
        }
        // Retain at most one additional server, never across the first/review
        // split. Reserve full cold memory for each, including the physical KV.
        let loading = self.workers.values().any(|w| w.info.is_none());
        // A cold worker's private pages already count toward memory.stat
        // before its authenticated pid is available for attribution. Hold
        // the reservation through that interval. A hard pressure event
        // still aborts immediately. Re-evaluate before sending any input.
        let other = self.other_mib(used);
        let joint = self.joint
            && matches!(roles, [Q] | [E])
            && if loading {
                self.workers.contains_key(Q) && self.workers.contains_key(E)
            } else {
                admit(total, other, &[E, Q])
            };
        if !loading && !admit(total, other, roles) {
            let running = roles
                .iter()
                .any(|r| self.workers.get(r).is_some_and(|w| w.pending.is_some()));
            self.end(if running {
                "pressure"
            } else {
                "insufficient_memory"
            });
            self.workers.clear();
            return;
        }
        self.workers.retain(|r, w| {
            if !roles.contains(r) {
                w.prefix = None;
            }
            roles.contains(r) || (joint && [E, Q].contains(r) && w.since.elapsed() < self.idle)
        });
        if roles.iter().any(|r| !self.workers.contains_key(r)) {
            if !self.paired && self.workers.values().any(|w| w.info.is_none()) {
                if self
                    .workers
                    .values()
                    .any(|w| w.info.is_none() && w.since.elapsed() > Duration::from_secs(120))
                {
                    self.end("load_timeout");
                }
                return;
            }
            let Some((limit, now)) = mem() else {
                self.end("unknown_limit");
                return;
            };
            if !admit(limit, self.other_mib(now), roles) {
                self.end("insufficient_memory");
                return;
            }
            for &r in roles {
                if self.workers.contains_key(r) {
                    continue;
                }
                self.next += 1;
                let threads = if a.job.lane == Lane::Pair && self.paired {
                    if r == D1 {
                        self.split
                    } else {
                        4 - self.split
                    }
                } else {
                    self.threads
                };
                match Worker::start(&self.root, r, threads, self.next, self.tx.clone()) {
                    Ok(w) => {
                        self.workers.insert(r, w);
                        if !self.paired {
                            break;
                        }
                    }
                    Err(_) => {
                        self.circuit.failed(r);
                        self.end("spawn_failed");
                        return;
                    }
                }
            }
        }
        if roles.iter().any(|r| !self.workers.contains_key(r)) {
            return;
        }
        if roles.iter().any(|r| self.workers[r].info.is_none()) {
            if roles.iter().any(|r| {
                self.workers[r].info.is_none()
                    && self.workers[r].since.elapsed() > Duration::from_secs(120)
            }) {
                self.end("load_timeout");
            }
            return;
        }
        let a = self.active.as_mut().unwrap();
        for &r in roles {
            if a.replies.contains_key(r) {
                continue;
            }
            let w = self.workers.get_mut(r).unwrap();
            if w.pending.is_some() {
                if self.paired {
                    continue;
                } else {
                    break;
                }
            }
            if !self.queue.current(&a.job) || a.job.deadline <= Instant::now() {
                self.sweep(None);
                return;
            }
            if !owned(
                &self.root,
                w.info.as_ref().unwrap(),
                r,
                w.threads,
                w.child.id(),
            ) {
                self.end("worker_identity_lost");
                return;
            }
            let mut body = a.job.body.clone();
            if r == Q {
                let prev = w.prefix.take();
                match authorize_chat(&body, prev.as_ref(), &a.job.scope) {
                    Some((b, reuse)) => {
                        body = b;
                        a.reuse = reuse
                    }
                    None => {
                        self.end("cache_denied");
                        return;
                    }
                }
            }
            let deltas = self.stream
                && a.job.lane == Lane::Chat
                && serde_json::from_str::<Value>(&body)
                    .is_ok_and(|v| v.get("tools").is_none() && v.get("json_schema").is_none());
            let cmd = json!({"body":body,"deltas":deltas,"review":a.job.lane==Lane::Review,"timeout":a.job.deadline.saturating_duration_since(Instant::now()).as_secs_f64()});
            if writeln!(w.child.stdin.as_mut().unwrap(), "{cmd}").is_err() {
                self.end("send_failed");
                return;
            }
            w.pending = Some((a.job.id, digest(&body)));
            if !self.paired {
                break;
            }
        }
    }
}

// Cache permission only for an unchanged nonempty transcript prefix in a
// completed request under the same grant. Effective token hits are measured separately.
fn authorize_chat(body: &str, previous: Option<&Prefix>, scope: &Scope) -> Option<(String, bool)> {
    let mut x: Value = serde_json::from_str(body).ok()?;
    if x.get("cache_prompt") != Some(&Value::Bool(false)) {
        return None;
    }
    if let Some(p) = previous.filter(|p| p.accepted && &p.scope == scope) {
        let mut old: Value = serde_json::from_str(&p.payload).ok()?;
        let mut envelope = x.clone();
        let next = envelope.as_object_mut()?.remove("messages")?;
        let last = old.as_object_mut()?.remove("messages")?;
        let messages = next.as_array()?;
        let prefix = last.as_array()?;
        if !prefix.is_empty()
            && old == envelope
            && !p.answer.is_empty()
            && old.get("tools").is_none()
            && old.get("json_schema").is_none()
            && messages.starts_with(prefix)
            && messages.len() == prefix.len() + 2
            && messages[prefix.len()] == json!({"role":"assistant","content":p.answer})
            && messages.last()?["role"] == "user"
            && messages.last()?["content"].is_string()
        {
            x["cache_prompt"] = Value::Bool(true);
            return Some((x.to_string(), true));
        }
    }
    Some((body.into(), false))
}

fn main() {
    // The driver owns only its isolated adapters, no other host children.
    assert_eq!(
        unsafe { libc::prctl(libc::PR_SET_CHILD_SUBREAPER, 1, 0, 0, 0) },
        0,
        "subreaper"
    );
    let mut args = env::args().skip(1);
    let root = PathBuf::from(args.next().expect("external artifact directory"))
        .canonicalize()
        .expect("artifact root");
    let mode = args.next().unwrap_or_else(|| "serial".into());
    let split = if mode == "paired13" { 1 } else { 2 };
    let joint = mode == "resident";
    let (paired, threads) = match mode.as_str() {
        "serial" | "resident" => (false, 4),
        "paired" | "paired13" => (true, 4),
        "serial2" => (false, 2),
        "serial1" => (false, 1),
        _ => panic!("unsupported CPU mode"),
    };
    let cache = match args.next().as_deref() {
        Some("scoped") => true,
        Some("uncached") | None => false,
        _ => panic!("unknown cache policy"),
    };
    let stream = match args.next().as_deref() {
        Some("stream") => true,
        None => false,
        _ => panic!("unknown stream policy"),
    };
    assert!(args.next().is_none(), "unexpected arguments");
    let (tx, rx) = mpsc::sync_channel(32);
    let input = tx.clone();
    thread::spawn(move || {
        let mut stdin = io::stdin().lock();
        loop {
            let mut bytes = vec![];
            let Ok(n) = stdin.by_ref().take(20 << 20).read_until(b'\n', &mut bytes) else {
                break;
            };
            if n == 0 || !bytes.ends_with(b"\n") {
                break;
            }
            let c = serde_json::from_slice(&bytes).map_err(|_| ());
            if input.send(Event::Command(c, Instant::now())).is_err() {
                return;
            }
        }
        let _ = input.send(Event::Closed);
    });
    let mut rt = Runtime {
        root,
        tx,
        queue: Queue::default(),
        workers: HashMap::new(),
        active: None,
        next: 0,
        paired,
        split,
        joint,
        threads,
        held: false,
        grace: Instant::now(),
        idle: Duration::from_secs(300),
        cache,
        stream,
        circuit: Circuit::default(),
        last_submission: 0,
        reserve_mib: 0,
        rss_peak: 0,
        samples: 0,
    };
    loop {
        match rx.recv_timeout(Duration::from_millis(25)) {
            Ok(Event::Closed) => break,
            Ok(Event::Command(Ok(c), at)) => {
                if !rt.command(c, at) {
                    break;
                }
            }
            Ok(Event::Command(Err(_), _)) => emit(json!({"error":"bad_command"})),
            Ok(Event::Dead(r, g)) => {
                if rt.workers.get(r).is_some_and(|w| w.generation == g) {
                    rt.circuit.failed(r);
                    rt.workers.remove(r);
                    if rt
                        .active
                        .as_ref()
                        .is_some_and(|a| a.job.lane.roles().contains(&r))
                    {
                        rt.end("worker_failed")
                    }
                }
            }
            Ok(Event::Reply(r, g, v)) => rt.receive(r, g, v),
            Err(mpsc::RecvTimeoutError::Timeout) => (),
            Err(_) => break,
        }
        rt.step();
        rt.sample();
    }
    rt.end("closed");
    while let Some(j) = rt.queue.pop(false) {
        fail(j.id, "closed")
    }
    rt.workers.clear();
}

#[cfg(test)]
mod tests {
    use super::*;
    fn record() -> (Prefix, Value) {
        let scope = Scope {
            session: 1,
            case: 5,
            grant: 6,
            epoch: 8,
            edition: 10,
            canvas: 3,
            revision: 2,
        };
        let mut x = json!({"cache_prompt":false,"messages":[{"role":"user","content":"first"}]});
        let p = Prefix {
            scope,
            payload: x.to_string(),
            accepted: true,
            id: 2,
            response: String::new(),
            answer: "one".into(),
        };
        x["messages"].as_array_mut().unwrap().extend([
            json!({"role":"assistant","content":"one"}),
            json!({"role":"user","content":"next"}),
        ]);
        (p, x)
    }
    #[test]
    fn acknowledged_exact_continuation() {
        let (mut p, x) = record();
        let y = x.to_string();
        assert!(authorize_chat(&y, Some(&p), &p.scope).unwrap().1);
        assert!(!authorize_chat(&y, None, &p.scope).unwrap().1);
        p.accepted = false;
        assert!(!authorize_chat(&y, Some(&p), &p.scope).unwrap().1);
        p.accepted = true;
        p.answer = "changed".into();
        assert!(!authorize_chat(&y, Some(&p), &p.scope).unwrap().1);
    }
    #[test]
    fn invalidated_authority() {
        let (p, x) = record();
        for s in [
            Scope {
                session: 2,
                ..p.scope.clone()
            },
            Scope {
                epoch: 9,
                ..p.scope.clone()
            },
            Scope {
                grant: 11,
                ..p.scope.clone()
            },
            Scope {
                case: 2,
                ..p.scope.clone()
            },
            Scope {
                edition: 15,
                ..p.scope.clone()
            },
            Scope {
                canvas: 1,
                ..p.scope.clone()
            },
            Scope {
                revision: 3,
                ..p.scope.clone()
            },
        ] {
            assert!(!authorize_chat(&x.to_string(), Some(&p), &s).unwrap().1);
        }
        for k in [
            "temperature",
            "tools",
            "json_schema",
            "seed",
            "max_tokens",
            "model",
        ] {
            let mut v = x.clone();
            v[k] = json!(1);
            assert!(
                !authorize_chat(&v.to_string(), Some(&p), &p.scope)
                    .unwrap()
                    .1
            );
        }
        let mut v = x;
        v["cache_prompt"] = Value::Bool(true);
        assert!(authorize_chat(&v.to_string(), Some(&p), &p.scope).is_none());
    }
}
