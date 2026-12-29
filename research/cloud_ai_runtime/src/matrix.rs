//! Exhaustive synthetic safety cross-product. Names exist only in the report.
use crate::laptop::{simulate, Identity, Sample, Vector};
use serde_json::{json, Value};
use std::collections::BTreeMap;

const DEVICES: [(&str, u16, u64); 13] = [
    ("CPU only", 0, 0),
    ("GTX 10 Pascal", 61, 4),
    ("GTX 16 Turing", 75, 4),
    ("RTX 20 Turing", 75, 6),
    ("RTX 3050", 86, 4),
    ("RTX 3050", 86, 6),
    ("RTX 3050 Ti", 86, 4),
    ("RTX 3060", 86, 6),
    ("RTX 3070", 86, 8),
    ("RTX 3070 Ti", 86, 8),
    ("RTX 3080", 86, 8),
    ("RTX 3080", 86, 16),
    ("RTX 3080 Ti", 86, 16),
];
const CONDITIONS: [&str; 16] = [
    "available",
    "display_busy",
    "battery",
    "hot",
    "power_limit",
    "pending",
    "stale",
    "unverified_driver",
    "driver_12_only",
    "missing_12_image",
    "missing_13_image",
    "wrong_luid",
    "ram_pressure",
    "commit_pressure",
    "import",
    "integrated_only",
];

fn fixture(sm: u16, gb: u64, ram: u64, case: &str) -> Vector {
    let mut x: Vector = serde_json::from_str(include_str!("../laptop.json")).unwrap();
    let mut card = x.devices[0];
    card.sm = sm;
    let mb = gb * 1024;
    card.dedicated_mib = mb;
    card.driver_free_mib = mb.saturating_sub(480);
    card.local_budget_mib = mb.saturating_sub(384);
    card.backend_free_mib = mb.saturating_sub(576);
    let id = Identity {
        vendor: 0x8086,
        device: 3,
        luid: 31,
        node_mask: 1,
    };
    let integrated = Sample {
        dxgi: id,
        runtime: id,
        ordinal: 0,
        discrete: false,
        ..card
    };
    x.ram_mib = ram * 1024;
    x.available_mib = x.ram_mib - 2048;
    x.commit_free_mib = x.ram_mib - 4096;
    match case {
        "display_busy" => card.local_used_mib = card.local_budget_mib.saturating_sub(1152),
        "battery" => card.on_ac = false,
        "hot" => card.temp_c = card.limit_c,
        "power_limit" => card.watts = card.tgp,
        "pending" => card.pending_mib = mb,
        "stale" => card.age_ms = 1001,
        "unverified_driver" => card.driver_ok = false,
        "driver_12_only" => card.driver = 55178,
        "missing_12_image" => card.cuda124_image = false,
        "missing_13_image" => card.cuda135_image = false,
        "wrong_luid" => card.runtime.luid += 1,
        "ram_pressure" => x.available_mib = 8192,
        "commit_pressure" => x.commit_free_mib = 4096,
        "import" => x.import_hold = true,
        "available" | "integrated_only" => (),
        _ => unreachable!(),
    }
    x.devices = if gb == 0 {
        vec![]
    } else if case == "integrated_only" {
        vec![integrated]
    } else {
        vec![integrated, card]
    };
    x
}

pub fn matrix() -> Result<Value, &'static str> {
    let mut runs = 0u64;
    let mut gpu = 0u64;
    let mut by_case = BTreeMap::<&str, [u64; 3]>::new();
    let mut examples = Vec::new();
    for (label, sm, gb) in DEVICES {
        for ram in [16, 24, 32] {
            for context in [16384, 32768] {
                for slots in [1, 2] {
                    for chassis in ["laptop", "desktop", "unknown"] {
                        for case in CONDITIONS {
                            let mut vector = fixture(sm, gb, ram, case);
                            vector.chassis = chassis.to_owned();
                            vector.slots = slots;
                            vector.logical_context = context;
                            let v = simulate(&vector)?;
                            let mut highest = BTreeMap::new();
                            let mut cpu = false;
                            let mut available = false;
                            let host_ok =
                                !matches!(case, "ram_pressure" | "commit_pressure" | "import")
                                    && (ram > 16 || slots == 1);
                            let device_ok = gb > 0
                                && chassis != "unknown"
                                && matches!(
                                    case,
                                    "available"
                                        | "driver_12_only"
                                        | "missing_12_image"
                                        | "missing_13_image"
                                );
                            if v["physical_ctx"] != 32768 || v["hardware_qualified"] != false {
                                return Err("invalid scope");
                            }
                            for p in v["alternatives"].as_array().ok_or("alternatives")? {
                                if p["fits_simulation"] != true {
                                    continue;
                                }
                                let backend = p["backend"].as_str().ok_or("backend")?;
                                if backend == "Cpu" {
                                    cpu = true;
                                    continue;
                                }
                                if !device_ok
                                    || !host_ok
                                    || p["ordinal"] != 1
                                    || (backend == "Cuda135"
                                        && (sm < 75
                                            || case == "driver_12_only"
                                            || case == "missing_13_image"))
                                    || (backend == "Cuda124" && case == "missing_12_image")
                                {
                                    return Err("unsafe simulated placement");
                                }
                                available = true;
                                gpu += 1;
                                let layers = p["layers"].as_u64().ok_or("layer count")?;
                                highest
                                    .entry(backend)
                                    .and_modify(|n: &mut u64| *n = (*n).max(layers))
                                    .or_insert(layers);
                            }
                            if cpu != host_ok {
                                return Err("host admission");
                            }
                            if device_ok && host_ok && slots == 1 && !available {
                                return Err("missing low offload");
                            }
                            runs += 1;
                            let q = by_case.entry(case).or_default();
                            q[0] += 1;
                            q[1] += u64::from(cpu);
                            q[2] += u64::from(available);
                            if ram == 16
                                && context == 32768
                                && slots == 1
                                && chassis == "laptop"
                                && case == "available"
                            {
                                examples.push(json!({"fixture":label,"assumed_gib":gb,"cpu":cpu,
                                  "numeric_24_layer_baseline":v["numeric_baseline"].as_array().and_then(|a|a.last()),
                                  "highest_illustrative_layers":highest}));
                            }
                        }
                    }
                }
            }
        }
    }
    Ok(
        json!({"simulation_only":true,"hardware_qualified":false,"vectors":runs,
        "simulated_adapter_options":gpu,"counts_order":["vectors","cpu_eligible","any_offload_eligible"],
        "conditions":by_case,"laptop_16_gib_examples":examples}),
    )
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn exhaustive_matrix() {
        let m = matrix().unwrap();
        assert_eq!(m["vectors"], 13 * 3 * 2 * 2 * 3 * 16);
        assert_eq!(m["conditions"]["display_busy"][2], 0);
        assert_eq!(m["conditions"]["ram_pressure"][1], 0);
        assert_eq!(m["conditions"]["integrated_only"][2], 0);
        assert_eq!(m["hardware_qualified"], false);
    }
}
