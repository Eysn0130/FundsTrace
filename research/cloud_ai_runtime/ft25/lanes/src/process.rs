//! Private adapters for the original workers. A controller is never restarted
//! in place. Each slot has one group, owned until all its descendants exit.
use super::{frames, Event};
use ft25_lanes::{Profile, Ticket, LOAD_NS, MAX_FRAME};
use ft25_runtime::{authority::now_ns, require, Checked};
use ft_lab::attestation::owned;
use serde_json::{json, Value};
use std::{
    env, fs,
    io::{self, BufReader, Write},
    os::unix::process::CommandExt,
    path::Path,
    process::{Child, Command, Stdio},
    sync::mpsc::{self, SyncSender},
    thread,
};

pub struct Worker {
    child: Child,
    write: SyncSender<(String, u64)>,
    role: &'static str,
    threads: u8,
    slot: usize,
    launched_ns: u64,
    ready_ns: u64,
    info: Option<Value>,
    pub active: Option<Ticket>,
}

impl Drop for Worker {
    fn drop(&mut self) {
        let group = -(self.child.id() as i32);
        self.child.stdin.take();
        // SAFETY: the unreaped group leader is a child we spawned. Only this
        // group can be signalled. Subreaping catches a server during startup.
        unsafe {
            libc::kill(group, libc::SIGKILL);
        }
        let _ = self.child.wait();
        loop {
            // SAFETY: no return status storage, limited to the same group.
            if unsafe { libc::waitpid(group, std::ptr::null_mut(), 0) } > 0 {
                continue;
            }
            let e = io::Error::last_os_error();
            if e.kind() == io::ErrorKind::Interrupted {
                continue;
            }
            assert_eq!(e.raw_os_error(), Some(libc::ECHILD), "worker reaping");
            break;
        }
    }
}

impl Worker {
    pub fn spawn(
        root: &Path,
        scripts: &Path,
        profile: Profile,
        slot: usize,
        send: SyncSender<Event>,
    ) -> Checked<Self> {
        let &(role, threads) = profile.layout().get(slot).ok_or("slot")?;
        let parent = std::process::id() as i32;
        let mut cmd = Command::new("python3");
        // SAFETY: only system calls in the child between fork and exec.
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
        let loader = concat!(
            "import runpy,sys;sys.path.insert(0,sys.argv[1]);",
            "del sys.argv[1];runpy.run_module('worker',run_name='__main__')"
        );
        let launched_ns = now_ns()?;
        let child = cmd
            .process_group(0)
            .env_clear()
            .env("PATH", env::var_os("PATH").ok_or("path")?)
            .args(["-IB", "-c", loader])
            .arg(scripts)
            .arg(root)
            .arg(role)
            .arg(threads.to_string())
            .stdin(Stdio::piped())
            .stdout(Stdio::piped())
            .spawn()
            .map_err(|_| "spawn_failed")?;
        let (write, jobs) = mpsc::sync_channel::<(String, u64)>(1);
        let mut w = Self {
            child,
            write,
            role,
            threads,
            slot,
            launched_ns,
            ready_ns: 0,
            info: None,
            active: None,
        };
        // A stopped adapter or a frame larger than pipe capacity must
        // never block the clock owner from revoking and reaping this group.
        let mut input = w.child.stdin.take().ok_or("pipe")?;
        let failure = send.clone();
        thread::Builder::new()
            .spawn(move || {
                while let Ok((body, end)) = jobs.recv() {
                    let Ok(at) = now_ns() else {
                        let _ = failure.send(Event::Dead);
                        return;
                    };
                    if at >= end {
                        let _ = failure.send(Event::Expired);
                        return;
                    }
                    let obj = json!({"body":body,"timeout":(end-at) as f64 / 1e9,
                    "review":false,"deltas":false});
                    if writeln!(input, "{obj}").is_err() {
                        let _ = failure.send(Event::Dead);
                        return;
                    }
                }
            })
            .map_err(|_| "writer")?;
        let out = w.child.stdout.take().ok_or("pipe")?;
        thread::Builder::new()
            .spawn(move || {
                let mut source = BufReader::new(out);
                while let Ok(v) = frames::<Value>(&mut source, MAX_FRAME) {
                    let Ok(at) = now_ns() else {
                        break;
                    };
                    if send.send(Event::Reply(slot, at, v)).is_err() {
                        return;
                    }
                }
                let _ = send.send(Event::Dead);
            })
            .map_err(|_| "reader")?;
        Ok(w)
    }

    pub fn ready(&self) -> bool {
        self.info.is_some()
    }

    pub fn loading(&self, now: u64) -> Checked<()> {
        require(
            self.ready()
                || now
                    .checked_sub(self.launched_ns)
                    .is_some_and(|n| n < LOAD_NS),
            "load_timeout",
        )
    }

    pub fn attach(&mut self, root: &Path, info: Value, at: u64) -> Checked<()> {
        self.loading(now_ns()?)?;
        require(
            !self.ready()
                && at >= self.launched_ns
                && owned(root, &info, self.role, self.threads, self.child.id()),
            "wrong_worker",
        )?;
        self.ready_ns = at;
        self.info = Some(info);
        Ok(())
    }

    pub fn verify(&self, root: &Path) -> Checked<&Value> {
        let v = self.info.as_ref().ok_or("unready")?;
        require(
            owned(root, v, self.role, self.threads, self.child.id()),
            "identity_lost",
        )?;
        Ok(v)
    }

    pub fn issue(&mut self, ticket: Ticket, body: &str, end: u64) -> Checked<()> {
        require(
            self.active.is_none() && self.slot == ticket.slot && self.ready(),
            "pending",
        )?;
        let at = now_ns()?;
        require(ticket.sent_ns <= at && at < end, "timeout")?;
        self.active = Some(ticket);
        self.write
            .try_send((body.to_owned(), end))
            .map_err(|_| "send_failed")
    }

    pub fn descriptor(&self, root: &Path) -> Checked<Value> {
        let info = self.verify(root)?;
        Ok(json!({"generation":self.slot+1,"adapter":self.child.id(),
            "worker":info,"launched_ns":self.launched_ns,"ready_ns":self.ready_ns}))
    }
}

fn parse_counter(value: &str) -> Checked<u64> {
    value.parse().map_err(|_| "memory_limit")
}

fn counter(stat: &str, key: &str) -> Checked<u64> {
    let value = stat
        .lines()
        .find_map(|l| l.strip_prefix(key)?.split_whitespace().next())
        .ok_or("memory_counter")?;
    parse_counter(value)
}

pub fn resources() -> Checked<(u64, u64)> {
    let cpu = fs::read_to_string("/sys/fs/cgroup/cpu.max").map_err(|_| "cpu")?;
    require(
        cpu.split_whitespace().eq(["400000", "100000"])
            && thread::available_parallelism().is_ok_and(|n| n.get() >= 4),
        "cpu",
    )?;
    let limit = fs::read_to_string("/sys/fs/cgroup/memory.max").map_err(|_| "memory_limit")?;
    let stat = fs::read_to_string("/sys/fs/cgroup/memory.stat").map_err(|_| "memory")?;
    let used = ["anon ", "kernel ", "shmem "]
        .iter()
        .try_fold(0_u64, |sum, key| {
            sum.checked_add(counter(&stat, key)?).ok_or("overflow")
        })?;
    let total = parse_counter(limit.trim())? >> 20;
    let charged = used.div_ceil(1 << 20);
    require(
        charged.checked_add(1024).is_some_and(|n| n <= total),
        "pressure",
    )?;
    Ok((total, charged))
}

pub fn admission(profile: Profile, root: &Path, workers: &[Worker]) -> Checked<Value> {
    require(
        workers.is_empty() || workers.len() == profile.layout().len(),
        "layout",
    )?;
    let mut native_kib = 0_u64;
    for worker in workers {
        let id = worker.verify(root)?["pid"].as_u64().ok_or("worker")?;
        let stat = fs::read_to_string(format!("/proc/{id}/status")).map_err(|_| "memory")?;
        native_kib = native_kib
            .checked_add(counter(&stat, "RssAnon:")?)
            .ok_or("overflow")?;
        worker.verify(root)?;
    }
    let (total, charged) = resources()?;
    profile.check(total, charged, native_kib / 1024)?;
    Ok(json!({"total_mib":total,"charged_mib":charged,"owned_anon_mib":native_kib/1024}))
}
