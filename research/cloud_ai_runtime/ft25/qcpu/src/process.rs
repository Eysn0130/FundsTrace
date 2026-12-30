//! Linux-only attestation of a sibling native process inside the isolated
//! host's process group. No endpoint or worker address is chosen by a model.
use crate::capacity;
use ft25_runtime::{require, Checked};
use ft_lab::{
    attestation::{weight, ARCHIVE, EXECUTABLE},
    scheduler::{digest, Q},
};
use serde_json::{json, Value};
use sha2::{Digest, Sha256};
use std::{
    fs,
    io::Read,
    path::{Path, PathBuf},
    thread,
};

pub fn sha(path: &Path) -> Checked<String> {
    let mut f = fs::File::open(path).map_err(|_| "executable")?;
    let mut b = [0; 65536];
    let mut h = Sha256::new();
    loop {
        let n = f.read(&mut b).map_err(|_| "hash")?;
        if n == 0 {
            break;
        }
        h.update(&b[..n]);
    }
    Ok(format!("{:x}", h.finalize()))
}

#[derive(Clone, Copy)]
pub struct Profile {
    path: &'static str,
    build: &'static str,
    server: &'static str,
    pin: &'static str,
    flags: &'static str,
}

impl Profile {
    pub fn parse(name: &str) -> Checked<Self> {
        let flags = match name {
            "stock" | "release" => {
                "698c0b123e961b478698276920ab66e850d761beaf4a8afd540ac659be161882"
            }
            "ik" => "a33d325f708431d1727687609318e6381527c0c0aeeb1aec3880b3394a3bc975",
            "mmap" => "37d0478394050f33d9b4c17a5f66d5e8366df8cf0fcb6d6407ac301625b5283b",
            "read" => "f23decdc58565eb6558fd7d4cbb8923fc12ce45bd0a568f46dd1793dc83a8382",
            "flash" => "e07122068f61e48438eedf94bcc91ec3135789eba24c4b150360ea9ba740f9fe",
            "q8" => "e8bfc7d8123dc851cd7080830b4cc8a460e6aa175e27fb155c8bbe2a87dc9b31",
            "q4" => "772610f5a4bae455d00ccd3c7f0657a93cfb6d36db614647fb9707f91e34b5b5",
            _ => return Err("profile"),
        };
        let (path, build, server, pin) = match name {
            "ik" => (
                "upstream/ik-build/bin/llama-server",
                "ik_llama.cpp",
                "54ab7c4b10ed9e738eba309a81f5fe4f2d7b319356b2d4b0db0c277384310106",
                "a542e96c6b4cad8965abea59b962f86bd39a7645",
            ),
            "release" => (
                "b13368/llama-server",
                "b13368-7b923e60a",
                "83e9fb9dc312deff07f9fc13b8d1d1bba6c0f4831e0120f48ce020832ab2b006",
                "20bc773e5520fd593df1cd7f51d9845f4b7e565296fbda940db739727358ba83",
            ),
            _ => (
                "b12548/llama-server",
                "b12548-f8caa5ea3",
                EXECUTABLE,
                ARCHIVE,
            ),
        };
        Ok(Self {
            path,
            build,
            server,
            pin,
            flags,
        })
    }

    fn foreign(self) -> bool {
        self.build == "ik_llama.cpp"
    }

    fn matches(self, v: &Value) -> bool {
        let (field, absent) = if self.foreign() {
            ("source", "archive")
        } else {
            ("archive", "source")
        };
        v["role"] == Q
            && v["threads"] == 4
            && v["slots"] == 1
            && v["context"] == 32768
            && v["weight"] == weight(Q).unwrap()
            && v["params"] == self.flags
            && v["server"] == self.server
            && v["build"] == self.build
            && v[field] == self.pin
            && v.get(absent).is_none()
    }

    fn command(self, root: &Path, line: &str, port: u16) -> bool {
        let a: Vec<_> = line.split_terminator('\0').collect();
        let at = if self.foreign() { 5 } else { 7 };
        a.len() > at
            && line.ends_with('\0')
            && a[0] == root.join(self.path).to_string_lossy()
            && a[1] == if self.foreign() { "-m" } else { "--model" }
            && a[2] == root.join(format!("{Q}.gguf")).to_string_lossy()
            && (self.foreign() || (a[3] == "--alias" && a[4] == Q))
            && a[at - 2] == "--port"
            && a[at - 1] == port.to_string()
            && digest(&serde_json::to_string(&a[at..]).unwrap()) == self.flags
    }
}

fn read(path: &Path) -> Checked<String> {
    fs::read_to_string(path).map_err(|_| "proc")
}

fn counter(stat: &str, label: &str) -> Checked<u64> {
    stat.lines()
        .find_map(|s| s.strip_prefix(label)?.split_whitespace().next())
        .and_then(|s| s.parse().ok())
        .ok_or("counter")
}

pub fn resources(native_kib: u64) -> Checked<Value> {
    let c = Path::new("/sys/fs/cgroup");
    let quota = read(&c.join("cpu.max"))?;
    require(
        quota.split_whitespace().eq(["400000", "100000"])
            && thread::available_parallelism().is_ok_and(|n| n.get() >= 4),
        "cpu",
    )?;
    let total = read(&c.join("memory.max"))?
        .trim()
        .parse::<u64>()
        .map_err(|_| "memory")?
        >> 20;
    let stats = read(&c.join("memory.stat"))?;
    let used = ["anon ", "kernel ", "shmem "]
        .iter()
        .try_fold(0_u64, |sum, f| {
            sum.checked_add(counter(&stats, f)?).ok_or("overflow")
        })?;
    let charged = used.div_ceil(1 << 20);
    let native = native_kib / 1024;
    capacity(total, charged, native)?;
    Ok(json!({"total_mib":total,"charged_mib":charged,"owned_anon_mib":native}))
}

fn listener(dir: &Path, port: u16) -> Checked<()> {
    let table = read(&dir.join("net/tcp"))?;
    let suffix = format!(":{port:04X}");
    let mut listeners = table
        .lines()
        .skip(1)
        .map(|s| s.split_whitespace().collect::<Vec<_>>())
        .filter(|r| r.len() >= 10 && r[1].ends_with(&suffix) && r[3] == "0A");
    let row = listeners.next().ok_or("socket")?;
    require(
        row[1] == format!("0100007F{suffix}") && listeners.next().is_none(),
        "listener",
    )?;
    let link = PathBuf::from(format!("socket:[{}]", row[9]));
    let ok = fs::read_dir(dir.join("fd"))
        .map_err(|_| "fds")?
        .flatten()
        .any(|f| fs::read_link(f.path()).is_ok_and(|p| p == link));
    require(ok, "socket_owner")
}

pub struct Native {
    dir: PathBuf,
    root: PathBuf,
    profile: Profile,
    birth: String,
    port: u16,
    pub pid: u32,
}

impl Native {
    pub fn attach(profile: Profile, root: PathBuf, worker: Value, port: u16) -> Checked<Self> {
        require(profile.matches(&worker) && port > 0, "wrong_profile")?;
        let pid = worker["pid"]
            .as_u64()
            .filter(|&p| p > 1 && p <= i32::MAX as u64)
            .ok_or("pid")? as u32;
        let birth = worker["birth"].as_str().ok_or("birth")?.to_owned();
        let dir = PathBuf::from(format!("/proc/{pid}"));
        let n = Self {
            dir,
            root,
            profile,
            birth,
            port,
            pid,
        };
        n.valid()?;
        require(
            sha(&n.dir.join("exe"))? == profile.server,
            "wrong_executable",
        )?;
        Ok(n)
    }

    fn valid(&self) -> Checked<()> {
        let stat = read(&self.dir.join("stat"))?;
        let fields: Vec<_> = stat
            .rsplit_once(") ")
            .ok_or("pid")?
            .1
            .split_whitespace()
            .collect();
        // SAFETY: read-only Linux process identifiers.
        let (parent, group) = unsafe { (libc::getppid(), libc::getpgrp()) };
        require(
            parent > 1
                && group == parent
                && fields.len() >= 20
                && !matches!(fields[0], "Z" | "X")
                && fields[1] == parent.to_string()
                && fields[2] == fields[1]
                && fields[19] == self.birth
                && fs::read_link(self.dir.join("exe"))
                    .is_ok_and(|p| p == self.root.join(self.profile.path)),
            "owner",
        )?;
        require(
            self.profile
                .command(&self.root, &read(&self.dir.join("cmdline"))?, self.port),
            "flags",
        )
    }

    pub fn check(&self) -> Checked<Value> {
        self.valid()?;
        listener(&self.dir, self.port)?;
        let mib = resources(counter(&read(&self.dir.join("status"))?, "RssAnon:")?)?;
        self.valid()?;
        Ok(mib)
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn alternate_is_not_stock() {
        let p = Profile::parse("stock").unwrap();
        let mut w = json!({"role":Q,"weight":weight(Q),"archive":ARCHIVE,"build":p.build,
            "server":EXECUTABLE,"params":p.flags,"slots":1,"threads":4,"context":32768});
        assert!(p.matches(&w));
        for name in ["release", "ik", "read", "mmap", "flash", "q8", "q4"] {
            assert!(!Profile::parse(name).unwrap().matches(&w));
        }
        w["source"] = json!(p.pin);
        assert!(!p.matches(&w));
        assert!(Profile::parse("unregistered").is_err());
    }
    #[test]
    fn deny_wrong_flags_even_for_right_model() {
        let p = Profile::parse("stock").unwrap();
        let path = Path::new("root");
        let args = format!(
            "root/{}\0--model\0root/{Q}.gguf\0--alias\0{Q}\0--port\0{}\0--device\0none\0",
            p.path, 70
        );
        assert!(!p.command(path, &args, 70));
        assert!(!p.command(path, "", 70));
    }
}
