//! Opt-in Linux child for one isolated disagreement. No network client,
//! scorer, retry loop, cache, persistent state or model-selected endpoint.
use ft25_qcpu::process::{resources, sha, Native, Profile};
use ft25_qcpu::{Command, Controller, Grant, FRAME, PLAN, VERSION};
use ft25_runtime::{authority::now_ns, require, Checked};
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
struct Attach {
    key: String,
    worker: Value,
    port: u16,
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Envelope {
    key: String,
    command: Command,
}

fn frame<T: DeserializeOwned>(input: &mut impl BufRead, cap: u64) -> Checked<T> {
    let mut data = Vec::new();
    input
        .take(cap + 1)
        .read_until(b'\n', &mut data)
        .map_err(|_| "pipe")?;
    require(data.ends_with(b"\n") && data.len() as u64 <= cap, "frame")?;
    ft25_qcpu::unique_fields(&data)?;
    serde_json::from_slice(&data).map_err(|_| "protocol")
}

fn emit(value: Value) -> Checked<()> {
    let mut out = io::stdout().lock();
    writeln!(out, "{value}")
        .and_then(|_| out.flush())
        .map_err(|_| "host_lost")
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
    let grant: Grant = frame(&mut input, FRAME)?;
    grant.registered()?;
    let memory = resources(0)?;
    let mut c = Controller::open(grant, &boot, &binary, &name, now_ns()?)?;
    emit(json!({"event":"admit","key":c.key(),"until":c.limit(),"memory":memory}))?;
    let a: Attach = frame(&mut input, FRAME)?;
    require(a.key == c.key(), "stale")?;
    let worker = Native::attach(profile, root, a.worker, a.port)?;
    let memory = worker.check()?;
    c.attach(worker.pid, now_ns()?)?;
    emit(json!({"event":"attached","pid":worker.pid,"memory":memory}))?;
    while !c.retired() {
        let Envelope { key, command } = frame(&mut input, FRAME)?;
        let cutoff = c.limit();
        let memory = worker.check()?;
        let mut response = c.apply(&key, command, now_ns()?)?;
        let stamp = now_ns()?;
        require(stamp < cutoff.min(c.limit()), "deadline")?;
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
    fn whole_host_messages_only() {
        let valid = b"{\"key\":\"k\",\"command\":{\"op\":\"withdraw\"}}\n";
        let size = valid.len() as u64;
        assert!(frame::<Envelope>(&mut Cursor::new(valid), size).is_ok());
        assert!(frame::<Envelope>(&mut Cursor::new(valid), size - 1).is_err());
        assert!(frame::<Envelope>(&mut Cursor::new(&valid[..valid.len() - 1]), size).is_err());
        for bad in [
            "{\"key\":\"x\",\"command\":{\"op\":\"withdraw\",\"body\":\"extra\"}}\n",
            "{\"key\":\"x\",\"key\":\"y\",\"command\":{\"op\":\"withdraw\"}}\n",
            "{\"key\":\"x\",\"command\":{\"op\":\"retry\"}}\n",
        ] {
            assert!(frame::<Envelope>(&mut Cursor::new(bad), FRAME).is_err());
        }
    }
}
