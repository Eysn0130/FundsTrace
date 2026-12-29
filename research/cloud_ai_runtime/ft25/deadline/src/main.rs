//! Private host pipe. One warm request, at most one notice, no worker control.
mod process;

use ft25_deadline::{Callback, Context, Mode, Offer, Prepared, Wire, VERSION};
use ft25_runtime::{authority::now_ns, require, Checked};
use process::{binary, Pair};
use serde::Deserialize;
use serde_json::{json, Value};
use sha2::{Digest, Sha256};
use std::{
    env,
    fs::File,
    io::{self, BufRead, Read, Write},
    path::{Path, PathBuf},
    sync::mpsc::{sync_channel, RecvTimeoutError},
    thread,
    time::Duration,
};

#[derive(Deserialize)]
#[serde(tag = "op", rename_all = "snake_case", deny_unknown_fields)]
enum Request {
    Attest { pair: Box<Pair> },
    Prepare { offer: Box<Offer> },
    Begin { challenge: String, origin_ns: u64 },
    Callback { event: Box<Callback> },
}

fn send(value: Value) -> Checked<()> {
    let mut out = io::stdout().lock();
    writeln!(out, "{value}")
        .and_then(|_| out.flush())
        .map_err(|_| "pipe")
}

fn read(input: &mut impl BufRead) -> Checked<Request> {
    let mut buf = Vec::new();
    input
        .by_ref()
        .take(1 << 20)
        .read_until(b'\n', &mut buf)
        .map_err(|_| "frame")?;
    require(buf.last() == Some(&b'\n'), "frame")?;
    serde_json::from_slice(&buf).map_err(|_| "command")
}

fn run() -> Checked<()> {
    let mut args = env::args().skip(1);
    let mode = match args.next().as_deref() {
        Some("observe") => Mode::Observe,
        Some("signal") => Mode::Signal,
        _ => return Err("mode"),
    };
    let root = PathBuf::from(args.next().ok_or("root")?);
    require(
        args.next().is_none() && root.is_absolute() && root.canonicalize().is_ok_and(|p| p == root),
        "root",
    )?;
    let (tx, rx) = sync_channel(1);
    thread::spawn(move || {
        let mut input = io::stdin().lock();
        // A partial callback cannot block the clock owner.
        for _ in 0..4 {
            let req = read(&mut input);
            let done = req.is_err();
            if tx.send(req).is_err() || done {
                break;
            }
        }
    });
    let next = || rx.recv().map_err(|_| "closed")?;
    let Request::Attest { pair } = next()? else {
        return Err("attest");
    };
    let mut random = [0; 32];
    File::open("/dev/urandom")
        .and_then(|mut f| f.read_exact(&mut random))
        .map_err(|_| "nonce")?;
    let ctx = Context {
        mode,
        controller: binary(Path::new("/proc/self/exe"))?,
        boot: format!("{:x}", Sha256::digest(random)),
        workers: pair.identify(&root, true)?,
    };
    send(json!({"schema":VERSION, "context":ctx}))?;
    let Request::Prepare { offer } = next()? else {
        return Err("prepare");
    };
    require(pair.identify(&root, false)? == ctx.workers, "rebound")?;
    let minted = now_ns()?;
    let grant = Prepared::new(ctx, *offer, minted)?;
    send(json!({"challenge":grant.challenge(), "minted_ns":minted}))?;
    let Request::Begin {
        challenge,
        origin_ns,
    } = next()?
    else {
        return Err("begin");
    };
    let active = grant.begin(&challenge, origin_ns, now_ns()?)?;
    let notice = loop {
        let command = match active.wait_ns(now_ns()?)? {
            None => next()?,
            Some(0) => break active.expire(now_ns()?)?,
            Some(ns) => match rx.recv_timeout(Duration::from_nanos(ns)) {
                Ok(value) => value?,
                Err(RecvTimeoutError::Timeout) => continue,
                Err(_) => return Err("closed"),
            },
        };
        let Request::Callback { event } = command else {
            return Err("callback");
        };
        let workers = if matches!(event.wire, Wire::Returned { .. }) {
            Some(pair.identify(&root, false)?)
        } else {
            None
        };
        break active.callback(*event, workers.as_deref(), now_ns)?;
    };
    send(json!({"notice":notice}))
}

fn main() {
    if let Err(reason) = run() {
        let _ = send(json!({"refused":reason}));
        std::process::exit(1);
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn only_complete_bounded_messages() {
        let mut valid = b"{\"op\":\"begin\",\"challenge\":\"x\",\"origin_ns\":1}\n".as_slice();
        assert!(matches!(read(&mut valid), Ok(Request::Begin { .. })));
        for mut input in [
            b"{\"op\":\"begin\",\"challenge\":\"x\",\"origin_ns\":1}".as_slice(),
            b"{\"op\":\"begin\",\"challenge\":null,\"origin_ns\":1}\n",
            b"{\"op\":\"begin\",\"challenge\":\"x\",\"origin_ns\":1,\"origin_ns\":2}\n",
        ] {
            assert!(read(&mut input).is_err());
        }
        let mut data = vec![b' '; 1 << 20];
        data.push(b'\n');
        assert!(read(&mut data.as_slice()).is_err());
    }
}
