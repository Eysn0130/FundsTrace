//! Private Linux test cell. A role label never substitutes for process
//! provenance. The supervisor and this controller share a trusted parent.
use ft25_batch::SUPERVISOR;
use ft25_runtime::{require, Checked};
use ft_lab::{
    attestation::{self, EXECUTABLE},
    scheduler::{digest, E},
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
    build: String,
    params: String,
    threads: u8,
    slots: u8,
    context: u32,
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Worker {
    supervisor: u32,
    adapter: u32,
    generation: u64,
    info: Profile,
}

pub fn binary(path: &Path) -> Checked<String> {
    let bytes = fs::read(path).map_err(|_| "executable")?;
    Ok(format!("{:x}", Sha256::digest(bytes)))
}

fn stat(pid: u32) -> Checked<(u32, u64)> {
    let raw = fs::read_to_string(format!("/proc/{pid}/stat")).map_err(|_| "missing")?;
    let (_, tail) = raw.rsplit_once(") ").ok_or("stat")?;
    let fields = tail.split_whitespace().collect::<Vec<_>>();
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

impl Worker {
    pub fn identify(&self, root: &Path, launch: bool) -> Checked<String> {
        let pid = self.supervisor;
        let (parent, birth) = stat(pid)?;
        let (boss, adapter_birth) = stat(self.adapter)?;
        let x = &self.info;
        let args = fs::read_to_string(format!("/proc/{pid}/cmdline")).map_err(|_| "command")?;
        let actual = args.split_terminator('\0').collect::<Vec<_>>();
        require(
            actual.len() == 4
                && actual[0] == root.join("target/release/ft-lab").to_string_lossy()
                && actual[1] == root.to_string_lossy()
                && actual[2..] == ["serial", "uncached"],
            "policy",
        )?;
        require(
            pid > 1
                && self.adapter > 1
                && self.generation == 1
                && boss == pid
                && parent == stat(std::process::id())?.0
                && fs::read_link(exe(pid)).is_ok_and(|p| p == root.join("target/release/ft-lab"))
                && attestation::owned(root, &json!(x), E, 4, self.adapter),
            "worker",
        )?;
        if launch {
            require(
                binary(&exe(pid))? == SUPERVISOR && binary(&exe(x.pid))? == EXECUTABLE,
                "release",
            )?;
        }
        Ok(digest(
            &json!([pid, birth, self.adapter, adapter_birth, self.generation, x]).to_string(),
        ))
    }
}
