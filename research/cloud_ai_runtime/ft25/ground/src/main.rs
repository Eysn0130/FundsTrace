//! Trusted host pipes only. The issued Qwen permit is valid for one callback.
use ft25_ground::{Command, Controller, Current, Script, PLAN, TURN_NS, VERSION};
use ft25_qcpu::{
    process::{resources, sha, Native, Profile},
    FRAME, LOAD,
};
use ft25_runtime::{
    authority::{now_ns, NS},
    require, Checked,
};
use ft_lab::{
    attestation::owned,
    scheduler::{admit, digest, envelope, E, Q},
};
use serde::{de::DeserializeOwned, Deserialize};
use serde_json::{json, Value};
use sha2::{Digest, Sha256};
use std::{
    env, fs,
    io::{self, BufRead, Read, Write},
    path::{Path, PathBuf},
};

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Setup {
    script: String,
    origin: u64,
    supervisor: u32,
    adapter: u32,
    embedding: Value,
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Attach {
    key: String,
    worker: Value,
    port: u16,
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Envelope {
    key: String,
    who: Current,
    command: Command,
}

fn frame<T: DeserializeOwned>(r: &mut impl BufRead) -> Checked<T> {
    let mut data = Vec::new();
    r.take(FRAME + 1)
        .read_until(b'\n', &mut data)
        .map_err(|_| "pipe")?;
    require(data.ends_with(b"\n") && data.len() as u64 <= FRAME, "frame")?;
    ft25_qcpu::unique_fields(&data)?;
    serde_json::from_slice(&data).map_err(|_| "protocol")
}

fn emit(value: Value) -> Checked<()> {
    let mut out = io::stdout().lock();
    writeln!(out, "{value}")
        .and_then(|_| out.flush())
        .map_err(|_| "host_lost")
}

fn parent(pid: u32) -> Checked<u32> {
    require(pid > 1, "pid")?;
    let s = fs::read_to_string(format!("/proc/{pid}/stat")).map_err(|_| "exited")?;
    let mut f = s.rsplit_once(") ").ok_or("pid")?.1.split_whitespace();
    require(!matches!(f.next(), None | Some("Z" | "X")), "exited")?;
    f.next().and_then(|n| n.parse().ok()).ok_or("parent")
}

fn std_parent() -> u32 {
    // SAFETY: read the identifier of our own parent.
    unsafe { libc::getppid() as u32 }
}

fn embedding(root: &Path, s: &Setup) -> Checked<u64> {
    let proc = PathBuf::from(format!("/proc/{}/exe", s.supervisor));
    require(
        parent(s.supervisor)? == std_parent()
            && parent(s.adapter)? == s.supervisor
            && fs::read_link(&proc).is_ok_and(|p| p == root.join("target/release/ft-lab"))
            && sha(&proc)? == ft25_batch::SUPERVISOR
            && owned(root, &s.embedding, E, 4, s.adapter),
        "lookup_worker",
    )?;
    let pid = s.embedding["pid"].as_u64().ok_or("lookup")?;
    let memory = fs::read_to_string(format!("/proc/{pid}/status")).map_err(|_| "memory")?;
    let anon: u64 = memory
        .lines()
        .find_map(|s| s.strip_prefix("RssAnon:")?.split_whitespace().next())
        .and_then(|x| x.parse().ok())
        .ok_or("memory")?;
    require(owned(root, &s.embedding, E, 4, s.adapter), "lookup_worker")?;
    Ok(anon / 1024)
}

fn reserve(root: &Path, s: &Setup, mut m: Value, idle_at: Option<u64>) -> Checked<Value> {
    // Even if the original 300 s eviction fires after the last retrieval,
    // reserve the full E envelope. Only deduct proven private pages.
    let e = match embedding(root, s) {
        Ok(v) => v,
        Err(_)
            if idle_at.is_some_and(|when| now_ns().is_ok_and(|now| now >= when))
                && s.embedding["pid"]
                    .as_u64()
                    .is_some_and(|p| !PathBuf::from(format!("/proc/{p}")).exists())
                && parent(s.supervisor).is_ok_and(|p| p == std_parent()) =>
        {
            m["lookup_absent_after_idle"] = json!(true);
            0
        }
        Err(e) => return Err(e),
    };
    let total = m["total_mib"].as_u64().ok_or("limit")?;
    let charged = m["charged_mib"].as_u64().ok_or("pressure")?;
    let q = m["owned_anon_mib"].as_u64().ok_or("memory")?;
    require(q.checked_add(e).is_some_and(|n| n <= charged), "accounting")?;
    let other = charged - q.min(envelope(Q)) - e.min(envelope(E));
    require(admit(total, other, &[E, Q]), "memory")?;
    m["lookup_anon_mib"] = json!(e);
    Ok(m)
}

fn run() -> Checked<()> {
    let mut args = env::args().skip(1);
    let root = PathBuf::from(args.next().ok_or("root")?);
    let name = args.next().ok_or("profile")?;
    let profile = Profile::parse(&name)?;
    require(
        root.is_absolute() && root.canonicalize().is_ok_and(|p| p == root) && args.next().is_none(),
        "launch",
    )?;
    let mut salt = [0; 32];
    fs::File::open("/dev/urandom")
        .and_then(|mut f| f.read_exact(&mut salt))
        .map_err(|_| "nonce")?;
    let boot = format!("{:x}", Sha256::digest(salt));
    let binary = sha(Path::new("/proc/self/exe"))?;
    emit(
        json!({"event":"ready","profile":name,"version":VERSION,"plan":PLAN,
        "binary":binary,"boot":boot,"reference":ft25_batch::SUPERVISOR}),
    )?;
    let mut input = io::stdin().lock();
    let setup: Setup = frame(&mut input)?;
    let script = Script::registered(&setup.script)?;
    let key = digest(
        &json!([
            VERSION,
            PLAN,
            boot,
            binary,
            name,
            ft25_batch::SUPERVISOR,
            setup.origin,
            setup.embedding["server"],
            setup.embedding["weight"]
        ])
        .to_string(),
    );
    let memory = reserve(&root, &setup, resources(0)?, None)?;
    let now = now_ns()?;
    let until = setup
        .origin
        .checked_add(TURN_NS)
        .ok_or("clock")?
        .min(now.saturating_add(LOAD));
    require(setup.origin <= now && now < until, "deadline")?;
    emit(json!({"event":"admit","key":key,"until":until,"memory":memory}))?;
    let a: Attach = frame(&mut input)?;
    require(a.key == key, "stale")?;
    let worker = Native::attach(profile, root.clone(), a.worker, a.port)?;
    let memory = reserve(&root, &setup, worker.check()?, None)?;
    require(now_ns()? < until, "load")?;
    let mut c = Controller::new(script, key.clone(), worker.pid)?;
    emit(json!({"event":"attached","pid":worker.pid,"memory":memory}))?;
    let mut first = true;
    let mut idle_at = None;
    while !c.complete() {
        let Envelope {
            key: caller,
            who,
            command,
        } = frame(&mut input)?;
        require(key == caller, "authority")?;
        if let Command::Begin {
            origin,
            lookup: r,
            ordinal,
        } = &command
        {
            require(!first || *origin == setup.origin, "origin")?;
            first = false;
            if *ordinal == 2 {
                let lookup = r.as_ref().ok_or("missing_lookup")?;
                idle_at = Some(lookup.end_ns.saturating_add(300 * NS));
            }
        }
        let memory = reserve(&root, &setup, worker.check()?, idle_at)?;
        let cutoff = c.active_until();
        let mut response = c.advance(&who, command, now_ns()?)?;
        let stamp = now_ns()?;
        require(
            cutoff
                .or_else(|| c.active_until())
                .is_some_and(|v| stamp < v),
            "deadline",
        )?;
        response["memory"] = memory;
        response["checked_ns"] = json!(stamp);
        emit(response)?;
    }
    Ok(())
}

fn main() {
    let result = run();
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
    fn refuse_unsupported_or_broken_frame() {
        let line = b"{\"key\":\"a\",\"command\":{\"op\":\"resume\"}}\n";
        assert!(frame::<Envelope>(&mut Cursor::new(line)).is_err());
        assert!(frame::<Value>(&mut Cursor::new(&line[..line.len() - 1])).is_err());
    }
}
