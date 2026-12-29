//! Apply a read-once placement before the Python issuer or any worker exists.
//! No production input, network endpoint, prompt, permission or timing override.
use ft25_placement::{Layout, Policy, WIDTH};
use ft25_runtime::{positions::Resources, require, Checked};
use serde_json::json;
use sha2::{Digest, Sha256};
use std::{
    collections::BTreeMap,
    env, fs, io,
    os::unix::process::CommandExt,
    path::Path,
    process::{Command, Stdio},
    time::Instant,
};

const DIR: &str = "research/cloud_ai_runtime/ft25";
const BINARY: &str = "2f4194751c8ae261f007314c2690cb1cf4a13582d257da90c301057d763b9f81";
const SCRIPT: &str = "565942f43a5f2d2b5a89a45b9f41aa9aea374123145395b7001bdbeaf571af7f";

fn sha(path: &Path) -> Checked<String> {
    let mut input = fs::File::open(path).map_err(|_| "file")?;
    let mut hash = Sha256::new();
    io::copy(&mut input, &mut hash).map_err(|_| "hash")?;
    Ok(format!("{:x}", hash.finalize()))
}

fn counters() -> Checked<BTreeMap<String, u64>> {
    let data = fs::read_to_string("/sys/fs/cgroup/cpu.stat").map_err(|_| "stat")?;
    let mut result = BTreeMap::new();
    for key in [
        "usage_usec",
        "user_usec",
        "system_usec",
        "nr_periods",
        "nr_throttled",
        "throttled_usec",
    ] {
        let value = data
            .lines()
            .find_map(|s| s.split_once(' ').filter(|(k, _)| *k == key))
            .ok_or("missing_cpu_counter")?
            .1
            .parse()
            .map_err(|_| "invalid_cpu_counter")?;
        result.insert(key.to_owned(), value);
    }
    Ok(result)
}

fn child(mask: &[usize]) -> Checked<Command> {
    // The policy is resolved completely in the parent. The post-fork hook
    // only uses Linux system calls and trivial stack storage.
    // SAFETY: zeroed cpu_set_t is the initialized empty bit set.
    let mut set = unsafe { std::mem::zeroed::<libc::cpu_set_t>() };
    require(
        mask.len() == WIDTH && mask.windows(2).all(|p| p[0] < p[1]),
        "bad_mask",
    )?;
    for &id in mask {
        require(id < libc::CPU_SETSIZE as usize, "cpu_id")?;
        // SAFETY: bounds checked on the previous line.
        unsafe { libc::CPU_SET(id, &mut set) }
    }
    let mut cmd = Command::new("/usr/bin/python3");
    cmd.env_clear()
        .env("PATH", "/usr/bin:/bin")
        .env("LANG", "C.UTF-8")
        .arg("-B")
        .stdin(Stdio::null());
    let owner = std::process::id();
    // SAFETY: no allocation, locks, or Rust runtime calls between fork and exec.
    unsafe {
        cmd.pre_exec(move || {
            if libc::prctl(libc::PR_SET_PDEATHSIG, libc::SIGKILL) != 0
                || libc::sched_setaffinity(0, std::mem::size_of_val(&set), &set) != 0
            {
                return Err(io::Error::last_os_error());
            }
            if libc::getppid() != owner as i32 {
                return Err(io::Error::from_raw_os_error(libc::ECHILD));
            }
            Ok(())
        });
    }
    Ok(cmd)
}

fn main() -> Checked<()> {
    let args = env::args().skip(1).collect::<Vec<_>>();
    let policy = Policy::parse(args.first().ok_or("policy")?)?;
    let res = Resources::measure()?;
    require(
        res.total >= 16 * 1024
            && res.used < 4096
            && res.period > 0
            && res.period.checked_mul(WIDTH as u64) == Some(res.quota),
        "cpu_or_memory",
    )?;
    let layout = Layout::read(&res.cpus, policy)?;
    let mut cmd = child(&layout.mask)?;
    let own = sha(&env::current_exe().map_err(|_| "executable")?)?;
    if args.len() == 2 && args[1] == "probe" {
        let out = cmd
            .args([
                "-I",
                "-S",
                "-c",
                "import os,json;print(json.dumps(sorted(os.sched_getaffinity(0))))",
            ])
            .output()
            .map_err(|_| "probe")?;
        let seen: Vec<usize> = serde_json::from_slice(&out.stdout).map_err(|_| "report")?;
        require(
            out.status.success() && seen == layout.mask && Resources::measure()?.cpus == res.cpus,
            "inheritance",
        )?;
        println!(
            "{}",
            json!({"layout":layout,"child":seen,"binary":own,"probe":true})
        );
        return Ok(());
    }
    require(args.len() == 3, "arguments")?;
    let order = match args[1].as_str() {
        "ab" => ["window", "issuer"],
        "ba" => ["issuer", "window"],
        _ => return Err("order"),
    };
    let root = Path::new(&args[2]);
    let work = env::current_dir().map_err(|_| "checkout")?;
    let script = work.join(DIR).join("box_v4.py");
    let binary = root.join("ft25/target/release/ft25-runtime");
    let name = format!("topo_{}_{}", policy.name(), args[1]);
    require(
        root.is_absolute()
            && root.canonicalize().map_err(|_| "scratch")? == root
            && !root.starts_with(work)
            && root.join("ft25/v1/files.json").is_file()
            && !root
                .join("ft25")
                .join(&name)
                .try_exists()
                .map_err(|_| "destination")?,
        "location",
    )?;
    require(
        sha(&script)? == SCRIPT && sha(&binary)? == BINARY,
        "artifact",
    )?;
    let baseline = counters()?;
    let start = Instant::now();
    let status = cmd
        .arg(&script)
        .arg(root)
        .arg(&name)
        .arg("reference")
        .args(order)
        .stdout(Stdio::inherit())
        .stderr(Stdio::inherit())
        .status()
        .map_err(|_| "start")?;
    let seconds = start.elapsed().as_secs_f64();
    let mut difference = counters()?;
    for (k, v) in &mut difference {
        *v = v.checked_sub(baseline[k]).ok_or("counter_reset")?;
    }
    let after = Resources::measure()?;
    let stable = res.cpus == after.cpus
        && res.quota == after.quota
        && res.period == after.period
        && res.total == after.total
        && Layout::read(&after.cpus, policy)? == layout
        && sha(&script)? == SCRIPT
        && sha(&binary)? == BINARY;
    println!(
        "{}",
        json!({"version":env!("CARGO_PKG_VERSION"),"layout":layout,
         "wall_s":seconds,"exit":status.code(),"cpu_cgroup":difference,
         "name":name,"binary":own,"controller":BINARY,"issuer":SCRIPT,"stable":stable,
         "quota":res.quota,"period":res.period,"start_mib":res.used,"end_mib":after.used})
    );
    require(status.success() && stable, "failed_or_changed")
}
