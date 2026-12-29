//! Determine placement once, before startup. The reviewed server still
//! owns its native socket and the product lease. There is no proxy.
use crate::{require, Checked};
use ft_lab::{
    attestation::{self, ARCHIVE, EXECUTABLE},
    scheduler::{admit, digest, D1, D3, Q},
};
use serde::{Deserialize, Serialize};
use serde_json::json;
use std::{collections::BTreeSet, fs, path::PathBuf};

const INSTALL: &str = "/lab/research/cloud_2p1/.local/phase2";

#[derive(Copy, Clone, Debug, PartialEq, Eq, Deserialize, Serialize)]
#[serde(rename_all = "snake_case")]
pub enum Plan {
    Reference,
    Pinned,
}

/// Observed by the Linux harness using the original tar inventory, file digests,
/// and /props before the first request to that child.
#[derive(Debug, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Install {
    pub server: String,
    pub archive: String,
    pub weights: std::collections::BTreeMap<String, String>,
    pub build: String,
}

impl Install {
    pub fn verify(&self) -> Checked<()> {
        require(
            self.server == EXECUTABLE
                && self.archive == ARCHIVE
                && self.build == "b12548-f8caa5ea3"
                && self.weights.len() == 3
                && [D1, D3, Q]
                    .iter()
                    .all(|r| self.weights.get(*r).map(String::as_str) == attestation::weight(r)),
            "install",
        )
    }
}

#[derive(Copy, Clone, Debug, PartialEq, Eq, Deserialize, Serialize)]
#[serde(rename_all = "snake_case")]
pub enum Role {
    #[serde(rename = "d1-2b")]
    First,
    #[serde(rename = "d3-nano")]
    Other,
    #[serde(rename = "qwen35-9b")]
    Review,
}

impl Role {
    pub fn name(self) -> &'static str {
        match self {
            Self::First => D1,
            Self::Other => D3,
            Self::Review => Q,
        }
    }
    fn file(self) -> &'static str {
        match self {
            Self::First => "d1-2B-Q4_K_M.gguf",
            Self::Other => "vllm-d3-nano-Q8_0.gguf",
            Self::Review => "Qwen3.5-9B-Q4_K_M.gguf",
        }
    }
}

#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Worker {
    pub role: Role,
    pub pid: u32,
    pub port: u16,
    pub birth: u64,
}

#[derive(Debug, Clone)]
pub struct Resources {
    pub total: u64,
    pub used: u64,
    pub cpus: Vec<usize>,
    pub quota: u64,
    pub period: u64,
}

#[derive(Debug, Serialize)]
pub struct Placement {
    pub role: Role,
    pub mask: Vec<usize>,
    pub total_mib: u64,
    pub charged_mib: u64,
    pub threads: u8,
}

fn read(file: &str) -> Checked<String> {
    fs::read_to_string(file).map_err(|_| "resource_read")
}

fn parse_u64(x: &str) -> Checked<u64> {
    x.parse().map_err(|_| "counter")
}

fn allowed(pid: u32) -> Checked<Vec<usize>> {
    // SAFETY: the output CPU set is valid, initialized and sized to cpu_set_t.
    let mut set = unsafe { std::mem::zeroed::<libc::cpu_set_t>() };
    require(pid <= i32::MAX as u32, "pid")?;
    let size = std::mem::size_of_val(&set);
    // SAFETY: sched_getaffinity can only write size bytes to our cpu_set_t.
    require(
        unsafe { libc::sched_getaffinity(pid as i32, size, &mut set) } == 0,
        "affinity",
    )?;
    Ok((0..libc::CPU_SETSIZE as usize)
        // SAFETY: the range is bounded by CPU_SETSIZE.
        .filter(|&i| unsafe { libc::CPU_ISSET(i, &set) })
        .collect())
}

impl Resources {
    pub fn measure() -> Checked<Self> {
        let total = parse_u64(read("/sys/fs/cgroup/memory.max")?.trim())?;
        let stat = read("/sys/fs/cgroup/memory.stat")?;
        let get = |prefix: &str| -> Checked<u64> {
            parse_u64(
                stat.lines()
                    .find_map(|s| s.strip_prefix(prefix))
                    .ok_or("memory_stat")?,
            )
        };
        let used = get("anon ")?
            .checked_add(get("kernel ")?)
            .ok_or("overflow")?;
        let budget = read("/sys/fs/cgroup/cpu.max")?;
        let mut values = budget.split_ascii_whitespace();
        let quota = parse_u64(values.next().ok_or("cpu")?)?;
        let period = parse_u64(values.next().ok_or("cpu")?)?;
        Ok(Self {
            total: total >> 20,
            used: used.div_ceil(1 << 20),
            cpus: allowed(0)?,
            quota,
            period,
        })
    }

    pub fn layout(&self, plan: Plan, role: Role) -> Checked<Placement> {
        require(
            self.period > 0
                && self.quota / self.period >= 4
                && self.cpus.len() >= 4
                && self.cpus.windows(2).all(|p| p[0] < p[1]),
            "cpu_headroom",
        )?;
        // Only the new worker is charged in full. Already resident anonymous
        // buffers are in 'used'. Firsts never coexist with the 32K worker.
        let launch: &[&str] = if role == Role::Review {
            &[Q]
        } else {
            &[D1, D3]
        };
        require(
            self.total >= 16384 && self.used <= self.total && admit(self.total, self.used, launch),
            "memory_headroom",
        )?;
        let mask = if plan == Plan::Pinned && role == Role::Review {
            self.cpus[..4].to_vec()
        } else {
            self.cpus.clone()
        };
        Ok(Placement {
            role,
            mask,
            total_mib: self.total,
            charged_mib: self.used,
            threads: 4,
        })
    }
}

impl Worker {
    fn listener(&self, proc: &str) -> Checked<()> {
        let fds = fs::read_dir(format!("{proc}/fd")).map_err(|_| "fd")?;
        let links: BTreeSet<PathBuf> = fds
            .filter_map(|f| fs::read_link(f.ok()?.path()).ok())
            .collect();
        let addr = format!("0100007F:{:04X}", self.port);
        require(
            read(&format!("{proc}/net/tcp"))?.lines().skip(1).any(|l| {
                let a: Vec<_> = l.split_ascii_whitespace().collect();
                a.len() >= 10
                    && a[1] == addr
                    && a[3] == "0A"
                    && links.contains(&PathBuf::from(format!("socket:[{}]", a[9])))
            }),
            "listener",
        )
    }

    fn birth_check(&self, proc: &str, owner: u32) -> Checked<()> {
        let stat = read(&format!("{proc}/stat"))?;
        let fields: Vec<_> = stat
            .rsplit_once(") ")
            .ok_or("worker_stat")?
            .1
            .split_ascii_whitespace()
            .collect();
        require(
            fields.len() > 19
                && !matches!(fields[0], "X" | "Z")
                && fields[1] == owner.to_string()
                && fields[19] == self.birth.to_string(),
            "owner",
        )
    }

    pub fn inspect(&self, plan: Plan, owner: u32, install: &Install) -> Checked<String> {
        install.verify()?;
        let pid = self.pid;
        require(
            owner > 1 && pid > 1 && self.port > 0 && self.birth > 0,
            "worker",
        )?;
        let proc = format!("/proc/{pid}");
        self.birth_check(&proc, owner)?;
        let server = format!("{INSTALL}/llama/llama-server");
        require(
            fs::read_link(format!("{proc}/exe")).map_err(|_| "exe")?
                == std::path::Path::new(&server),
            "server",
        )?;
        let model = format!("{INSTALL}/models/{}", self.role.file());
        let cmd = read(&format!("{proc}/cmdline"))?;
        let args: Vec<_> = cmd.split_terminator('\0').collect();
        require(
            args.len() > 7
                && args[0] == server
                && args[1] == "--model"
                && args[2] == model
                && args[3] == "--alias"
                && args[4] == self.role.name()
                && args[5] == "--port"
                && args[6] == self.port.to_string(),
            "worker_args",
        )?;
        let flags = digest(&serde_json::to_string(&args[7..]).map_err(|_| "flags")?);
        let role = self.role.name();
        let number = |key: &str| {
            args.iter()
                .position(|k| *k == key)
                .and_then(|i| args.get(i + 1))
                .and_then(|n| n.parse::<u64>().ok())
        };
        let info = json!({"role":role,"archive":install.archive,"server":install.server,
            "weight":install.weights.get(role),"params":flags,"threads":number("--threads"),
            "slots":number("--parallel"),"context":number("--ctx-size"),"build":install.build});
        require(
            attestation::matches_profile(&info, role, 4),
            "unapproved_worker",
        )?;
        let cpus = allowed(0)?;
        let mask = if plan == Plan::Pinned && role == Q {
            cpus.get(..4).ok_or("cpuset")?
        } else {
            cpus.as_slice()
        };
        require(allowed(pid)? == mask, "placement_changed")?;
        self.listener(&proc)?;
        self.birth_check(&proc, owner)?;
        Ok(flags)
    }
}
