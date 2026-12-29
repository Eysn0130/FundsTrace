//! Exact b12548 Linux worker profile. Launch and response provenance are separate.
use crate::scheduler::{digest, D1, D3, E, Q};
use serde_json::Value;
use std::{fs, path::Path};

pub const ARCHIVE: &str = "e98e27262d2406be5f0cd7681c7918ba143d1851feefc314dbbd9369aaf2dce4";
pub const EXECUTABLE: &str = "522b326d16d96db471d5a9d511c7a4b43efa08ae49204205444e291080fd9720";

pub fn weight(role: &str) -> Option<&'static str> {
    match role {
        D1 => Some("adca5789ad30ae6027e8e936749bb9f19673097492ab26fa1c5b69643ca50b4b"),
        D3 => Some("a4d7563d9622a4c34cc7276a3381c3e27a25bbf8d4c0f5ee2f1404fc89ce2ab9"),
        Q => Some("03b74727a860a56338e042c4420bb3f04b2fec5734175f4cb9fa853daf52b7e8"),
        E => Some("06507c7b42688469c4e7298b0a1e16deff06caf291cf0a5b278c308249c3e439"),
        _ => None,
    }
}

fn flags(role: &str, n: u8) -> Vec<String> {
    let context = if role == Q { 32768 } else { 8192 };
    let threads = if role == Q {
        format!("--threads-batch {n} --threads 4")
    } else {
        format!("--threads {n}")
    };
    let tail = match role {
        D1 | D3 => "--batch-size 8192 --ubatch-size 8192",
        E => "--embedding --pooling last --batch-size 2048 --ubatch-size 2048",
        _ => "",
    };
    format!(
        "{threads} --host 127.0.0.1 --offline --no-webui --no-slots --parallel 1 \
             --no-cache-prompt --cache-ram 0 --ctx-checkpoints 32 --fit off \
             --ctx-size {context} --gpu-layers 0 --device none --log-disable {tail}"
    )
    .split_whitespace()
    .map(str::to_string)
    .collect()
}

pub fn matches_profile(v: &Value, role: &str, threads: u8) -> bool {
    let Some(gguf) = weight(role) else {
        return false;
    };
    let cfg = flags(role, threads);
    (1..=4).contains(&threads)
        && v["role"] == role
        && v["build"] == "b12548-f8caa5ea3"
        && v["server"] == EXECUTABLE
        && v["archive"] == ARCHIVE
        && v["weight"] == gguf
        && v["threads"] == threads
        && v["slots"] == 1
        && v["context"] == if role == Q { 32768 } else { 8192 }
        && v["params"] == digest(&serde_json::to_string(&cfg).unwrap())
}

pub fn owned(root: &Path, v: &Value, role: &str, threads: u8, adapter: u32) -> bool {
    if !matches_profile(v, role, threads) {
        return false;
    }
    let Some(pid) = v["pid"]
        .as_u64()
        .filter(|p| *p > 1 && *p <= i32::MAX as u64)
    else {
        return false;
    };
    let dir = Path::new("/proc").join(pid.to_string());
    let exe = root.join("b12548/llama-server");
    if !fs::read_link(dir.join("exe")).is_ok_and(|p| p == exe) {
        return false;
    }
    let Ok(stat) = fs::read_to_string(dir.join("stat")) else {
        return false;
    };
    let Some((_, tail)) = stat.rsplit_once(") ") else {
        return false;
    };
    let f: Vec<_> = tail.split_whitespace().collect();
    if f.len() < 20
        || f[0] == "Z"
        || f[1] != adapter.to_string()
        || f[2] != f[1]
        || v["birth"] != f[19]
    {
        return false;
    }
    let Ok(line) = fs::read_to_string(dir.join("cmdline")) else {
        return false;
    };
    let args: Vec<_> = line.split_terminator('\0').collect();
    let want = flags(role, threads);
    if args.len() != 7 + want.len() || args[6].parse::<u16>().is_err() {
        return false;
    }
    args[0] == exe.to_string_lossy()
        && args[1] == "--model"
        && args[2] == root.join(format!("{role}.gguf")).to_string_lossy()
        && args[3] == "--alias"
        && args[4] == role
        && args[5] == "--port"
        && args[7..] == want
}

#[cfg(test)]
mod tests {
    use super::*;
    use serde_json::json;

    #[test]
    fn reject_changed_identity() {
        let mut v = json!({"role":D1,"server":EXECUTABLE,"archive":ARCHIVE,"weight":weight(D1),
            "build":"b12548-f8caa5ea3","slots":1,"context":8192,"threads":4,
            "params":"5ac94e3a8252f4b5858a71ab60c3e5d5a913f0b398ddbf029b705d154f13e41e"});
        assert!(matches_profile(&v, D1, 4));
        assert!(!matches_profile(&v, D3, 4));
        assert!(!matches_profile(&v, D1, 3));
        for field in [
            "weight", "server", "archive", "build", "params", "slots", "context",
        ] {
            let mut bad = v.clone();
            bad[field] = Value::Null;
            assert!(!matches_profile(&bad, D1, 4));
        }
        v["role"] = json!(D3);
        assert!(!matches_profile(&v, D3, 4));
    }

    #[test]
    fn physical_budgets() {
        assert_eq!(
            digest(&serde_json::to_string(&flags(Q, 4)).unwrap()),
            "698c0b123e961b478698276920ab66e850d761beaf4a8afd540ac659be161882"
        );
        assert!(flags(E, 4)
            .join(" ")
            .ends_with("--embedding --pooling last --batch-size 2048 --ubatch-size 2048"));
        assert_eq!(flags(D1, 2), flags(D3, 2));
    }
}
