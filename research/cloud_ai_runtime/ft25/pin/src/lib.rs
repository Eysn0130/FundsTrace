//! Linux guest experiment. Constrain the calling thread only during
//! creation. No permission to alter a running adapter or another task.
use ft25_placement::{Layout, Policy};
use ft25_runtime::{require, Checked};
use serde_json::{json, Value};
use std::{fs, mem::size_of, path::Path};

pub const VERSION: &str = "ft25-lane-placement/1";
pub const CONTRACT: &str = "bfcbef57fafe9cafb652def337aef0bdbc9b13861529f3a8aad6269eb60349de";
pub const BASE: &str = "95bf5ac626247a1c7e8fba2adc1110310cbce4c3dc83eb3317bec137176a9c16";
pub const CPU: [usize; 5] = [0, 1, 2, 3, 4];
pub const POLICIES: [&str; 5] = ["ambient", "near0", "far0", "far1", "near1"];

#[derive(Debug, Clone, Copy, Eq, PartialEq)]
pub enum Placement {
    Ambient,
    Near0,
    Far0,
    Far1,
    Near1,
}

impl Placement {
    pub fn parse(name: &str) -> Checked<Self> {
        match name {
            "ambient" => Ok(Self::Ambient),
            "near0" => Ok(Self::Near0),
            "far0" => Ok(Self::Far0),
            "far1" => Ok(Self::Far1),
            "near1" => Ok(Self::Near1),
            _ => Err("placement"),
        }
    }

    pub fn name(self) -> &'static str {
        match self {
            Self::Ambient => "ambient",
            Self::Near0 => "near0",
            Self::Far0 => "far0",
            Self::Far1 => "far1",
            Self::Near1 => "near1",
        }
    }

    pub fn mask(self, slot: usize) -> Checked<&'static [usize]> {
        require(slot < 3, "slot")?;
        let choices: &[&[usize]; 3] = match self {
            Self::Ambient => &[&CPU, &CPU, &CPU],
            Self::Near0 => &[&[4], &[0], &[1]],
            Self::Far0 => &[&[4], &[0], &[2]],
            Self::Far1 => &[&[4], &[3], &[1]],
            Self::Near1 => &[&[4], &[3], &[2]],
        };
        Ok(choices[slot])
    }

    pub fn observe(self, slot: usize, descriptor: &Value) -> Checked<Value> {
        require(
            slot < 3 && descriptor["generation"] == slot + 1,
            "generation",
        )?;
        let pid = |v: &Value| {
            v.as_u64()
                .filter(|v| *v > 1 && *v <= i32::MAX as u64)
                .ok_or("pid")
        };
        let adapter = pid(&descriptor["adapter"])?;
        let worker = pid(&descriptor["worker"]["pid"])?;
        require(adapter != worker, "worker")?;
        let cpus = self.mask(slot)?;
        let adapters = tasks(adapter, cpus)?;
        let threads = tasks(worker, cpus)?;
        Ok(json!({"mask":cpus,"adapter_threads":adapters,"native_threads":threads}))
    }

    pub fn record(self, layout: &Layout) -> Checked<Value> {
        topology(&layout.allowed, &layout.domains)?;
        let masks = (0..3).map(|i| self.mask(i)).collect::<Checked<Vec<_>>>()?;
        Ok(
            json!({"schema":VERSION,"policy":self.name(),"registration":CONTRACT,
            "prior":BASE,"allowed":layout.allowed,"domains":layout.domains,"masks":masks}),
        )
    }

    pub fn spawn<T>(self, slot: usize, create: impl FnOnce() -> Checked<T>) -> Checked<T> {
        let target = self.mask(slot)?;
        let original = eligible(0)?;
        require(original == CPU, "parent_mask")?;
        if target == original {
            return create();
        }
        // The parent thread cannot exit after fork. Workers rely on the
        // existing Linux parent-death contract. Keep this thread alive
        // and restore its affinity before any work or readiness check.
        let mut reset = Restore(true);
        let result = change(target).and_then(|_| create());
        change(&original)?;
        reset.0 = false;
        result
    }
}

struct Restore(bool);
impl Drop for Restore {
    fn drop(&mut self) {
        if self.0 {
            // On normal errors the caller also gets a failed restore as
            // a terminal refusal. No further dispatch is allowed.
            let _ = change(&CPU);
        }
    }
}

pub fn topology(allowed: &[usize], groups: &[Vec<usize>]) -> Checked<()> {
    require(
        allowed == CPU && groups == [vec![0, 1], vec![2, 3], vec![4]],
        "topology",
    )
}

pub fn inventory() -> Checked<Layout> {
    let cpus = eligible(0)?;
    require(cpus == CPU, "parent_mask")?;
    let layout = Layout::read(&cpus, Policy::Packed)?;
    topology(&cpus, &layout.domains)?;
    let nodes = fs::read_to_string("/sys/fs/cgroup/cpuset.mems.effective").map_err(|_| "nodes")?;
    require(nodes.trim() == "0", "numa")?;
    Ok(layout)
}

fn process(tid: u64) -> Checked<libc::pid_t> {
    tid.try_into().map_err(|_| "tid")
}

/// Read a single kernel mask. The caller supplies only this thread or
/// tasks in verified child groups. Never truncate an unexpected CPU.
pub fn eligible(tid: u64) -> Checked<Vec<usize>> {
    let t = process(tid)?;
    // SAFETY: local, initialized storage with the exact Linux cpuset size.
    let mut bits: libc::cpu_set_t = unsafe { std::mem::zeroed() };
    // SAFETY: getaffinity writes at most the indicated size.
    let rc = unsafe { libc::sched_getaffinity(t, size_of::<libc::cpu_set_t>(), &mut bits) };
    require(rc == 0, "get_affinity")?;
    let mut cpus = vec![];
    for i in 0..libc::CPU_SETSIZE as usize {
        // SAFETY: every index is inside the supplied set.
        if unsafe { libc::CPU_ISSET(i, &bits) } {
            cpus.push(i);
        }
    }
    require(!cpus.is_empty(), "empty_mask")?;
    Ok(cpus)
}

fn change(cpus: &[usize]) -> Checked<()> {
    require(
        cpus == CPU || (cpus.len() == 1 && CPU.contains(&cpus[0])),
        "mask",
    )?;
    // SAFETY: indices were checked above. PID zero denotes the caller.
    let rc = unsafe {
        let mut bits: libc::cpu_set_t = std::mem::zeroed();
        libc::CPU_ZERO(&mut bits);
        for &n in cpus {
            libc::CPU_SET(n, &mut bits);
        }
        libc::sched_setaffinity(0, size_of::<libc::cpu_set_t>(), &bits)
    };
    require(rc == 0 && eligible(0)? == cpus, "set_affinity")
}

fn threads(path: &Path) -> Checked<Vec<u64>> {
    let mut rows = vec![];
    for f in fs::read_dir(path).map_err(|_| "tasks")? {
        let file = f.map_err(|_| "thread")?;
        let n = file
            .file_name()
            .to_str()
            .ok_or("tid")?
            .parse::<u64>()
            .map_err(|_| "tid")?;
        rows.push(n);
    }
    rows.sort_unstable();
    Ok(rows)
}

fn tasks(pid: u64, expected: &[usize]) -> Checked<usize> {
    let p = std::path::PathBuf::from(format!("/proc/{pid}/task"));
    let initial = threads(&p)?;
    require(initial.contains(&pid), "task_owner")?;
    for t in &initial {
        require(*t > 1 && eligible(*t)? == expected, "affinity")?;
    }
    require(initial == threads(&p)?, "task_change")?;
    Ok(initial.len())
}
