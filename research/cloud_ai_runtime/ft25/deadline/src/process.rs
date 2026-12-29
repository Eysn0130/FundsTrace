//! Require the two live M22 children of a supervisor owned by our host.
use ft25_batch::SUPERVISOR;
use ft25_runtime::{require, Checked};
use ft_lab::{
    attestation::{owned, EXECUTABLE},
    scheduler::{digest, D1, D3},
};
use serde::{Deserialize, Serialize};
use serde_json::json;
use sha2::{Digest, Sha256};
use std::{
    fs,
    path::{Path, PathBuf},
};

#[derive(Deserialize, Serialize)]
#[serde(deny_unknown_fields)]
struct Profile {
    pid: u32,
    birth: String,
    role: String,
    weight: String,
    server: String,
    archive: String,
    slots: u8,
    build: String,
    params: String,
    threads: u8,
    context: u32,
}

#[derive(Deserialize, Serialize)]
#[serde(deny_unknown_fields)]
struct Worker {
    adapter: u32,
    generation: u64,
    info: Profile,
}

#[derive(Deserialize, Serialize)]
#[serde(deny_unknown_fields)]
pub struct Pair {
    supervisor: u32,
    workers: [Worker; 2],
}

pub fn binary(path: &Path) -> Checked<String> {
    let bytes = fs::read(path).map_err(|_| "executable")?;
    Ok(format!("{:x}", Sha256::digest(bytes)))
}

fn stat(pid: u32) -> Checked<(u32, u64)> {
    require(pid > 1, "process")?;
    let raw = fs::read_to_string(format!("/proc/{pid}/stat")).map_err(|_| "missing")?;
    let (_, tail) = raw.rsplit_once(") ").ok_or("stat")?;
    let fields: Vec<_> = tail.split_whitespace().collect();
    require(
        fields.len() >= 20 && !matches!(fields[0], "X" | "Z"),
        "gone",
    )?;
    let parent = fields[1].parse().map_err(|_| "parent")?;
    let birth = fields[19].parse().map_err(|_| "birth")?;
    Ok((parent, birth))
}

fn exe(pid: u32) -> PathBuf {
    PathBuf::from(format!("/proc/{pid}/exe"))
}

impl Pair {
    pub fn identify(&self, root: &Path, launch: bool) -> Checked<String> {
        let pid = self.supervisor;
        let (parent, birth) = stat(pid)?;
        let command = fs::read_to_string(format!("/proc/{pid}/cmdline")).map_err(|_| "args")?;
        let actual: Vec<_> = command.split_terminator('\0').collect();
        let expected = root.join("target/release/ft-lab");
        require(
            parent == stat(std::process::id())?.0
                && fs::read_link(exe(pid)).is_ok_and(|path| path == expected)
                && actual.len() == 4
                && actual[0] == expected.to_string_lossy()
                && actual[1] == root.to_string_lossy()
                && actual[2..] == ["paired", "uncached"],
            "supervisor",
        )?;
        if launch {
            require(binary(&exe(pid))? == SUPERVISOR, "binary")?;
        }
        let [a, b] = &self.workers;
        require(
            a.adapter != b.adapter && a.info.pid != b.info.pid,
            "shared_worker",
        )?;
        let mut births = [0; 2];
        for (i, w) in self.workers.iter().enumerate() {
            let (boss, started) = stat(w.adapter)?;
            let role = [D1, D3][i];
            require(
                boss == pid
                    && w.generation == i as u64 + 1
                    && owned(root, &json!(w.info), role, 2, w.adapter),
                "worker",
            )?;
            if launch {
                require(binary(&exe(w.info.pid))? == EXECUTABLE, "server")?;
            }
            births[i] = started;
        }
        Ok(digest(&json!([self, birth, births]).to_string()))
    }
}
