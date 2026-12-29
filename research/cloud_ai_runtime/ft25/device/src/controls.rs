//! Synthetic transition controls derived from the M17 memory examples.
//! Model names are table labels. Device selection never receives one.
use crate::{ensure, protocol, Checked};
use serde_json::{json, Value};
use std::collections::BTreeMap;

pub(crate) const ROWS: [(&str, u16, u64); 13] = [
    ("CPU only", 0, 0),
    ("GTX 10", 61, 4),
    ("GTX 16", 75, 4),
    ("RTX 20", 75, 6),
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

fn synthetic_owner() -> Value {
    json!({"session":1,"case":2,"grant":3,"epoch":4,"revision":5,"edition":6,"canvas":0})
}

pub(crate) fn fixture(sm: u16, gb: u64, ram: u64, slots: u16, lane: &str) -> Value {
    let mut view: Value =
        serde_json::from_str(include_str!("../../../laptop.json")).expect("fixture");
    view["slots"] = json!(slots);
    view["logical_context"] = json!(if lane == "review" { 16384 } else { 32768 });
    view["ram_mib"] = json!(ram * 1024);
    view["available_mib"] = json!(ram * 1024 - 2048);
    view["commit_free_mib"] = json!(ram * 1024 - 4096);
    if gb == 0 {
        view["devices"] = json!([]);
    } else {
        let mut card = view["devices"][0].clone();
        card["sm"] = json!(sm);
        let capacity = gb * 1024;
        card["dedicated_mib"] = json!(capacity);
        card["driver_free_mib"] = json!(capacity - 480);
        card["local_budget_mib"] = json!(capacity - 384);
        card["local_used_mib"] = json!(256);
        card["backend_free_mib"] = json!(capacity - 576);
        let mut integrated = card.clone();
        let id = json!({"vendor":32902,"device":3,"luid":31,"node_mask":1});
        integrated["ordinal"] = json!(0);
        integrated["dxgi"] = id.clone();
        integrated["runtime"] = id;
        integrated["discrete"] = json!(false);
        view["devices"] = json!([integrated, card]);
    }
    json!({"owner":synthetic_owner(),"at_ms":1,"view":view})
}

pub(crate) fn plan(backend: &str, gb: u64, slots: u16) -> Value {
    // Select in advance. Do not lower the requested split to rescue a denial.
    let layers = match (backend, gb, slots) {
        ("cpu", _, _) => 0,
        (_, 0, _) | (_, 4, 2) => 4,
        (_, 4, 1) | (_, 6, 2) => 8,
        (_, 6, 1) => 16,
        (_, 8, _) => 24,
        (_, 16, _) => 33,
        _ => unreachable!(),
    };
    json!({"backend":backend,"layers":layers})
}

pub(crate) fn sample(initial: &Value, profile: &Value, stage: &str, attempt: u8, at: u64) -> Value {
    let mut measured = initial.clone();
    measured["at_ms"] = json!(at);
    let ordinals = if profile["backend"] == "cpu" {
        json!([])
    } else {
        json!([1])
    };
    json!({"event":"sample","attempt":attempt,"stage":stage,"claim":{"measured":measured,
        "actual":profile,"devices":ordinals,"physical_context_per_slot":32768,
        "charged":{"resident":0,"committed":0,"local":0}}})
}

pub(crate) fn stop(at: u64, attempt: u8) -> Value {
    json!({"event":"reap","at_ms":at,"attempt":attempt,"owner":synthetic_owner(),
        "stopped":true,"released":true})
}

pub(crate) fn fault(at: u64, attempt: u8, kind: &str) -> Value {
    json!({"event":"fault","at_ms":at,"attempt":attempt,"reason":kind})
}

pub(crate) fn retry(offer: &Value) -> Value {
    let mut fresh = offer.clone();
    fresh["at_ms"] = json!(4);
    json!({"event":"retry_cpu","fresh":fresh})
}

pub(crate) fn trace(initial: Value, lane: &str, profile: Value) -> Value {
    let begin = sample(&initial, &profile, "first_input", 1, 2);
    let finish = sample(&initial, &profile, "reply", 1, 4);
    json!({"simulation_only":true,"version":1,"plan":profile,"initial":initial,"lane":lane,
        "until_ms":1001,"events":[begin,finish,stop(5,1)]})
}

pub fn example() -> Value {
    trace(fixture(86, 4, 16, 1, "chat"), "chat", plan("vulkan", 4, 1))
}

pub(crate) fn fallback(offer: &Value) -> Value {
    let cpu = plan("cpu", 0, 1);
    json!([
        fault(2, 1, "health"),
        stop(3, 1),
        retry(offer),
        sample(offer, &cpu, "first_input", 2, 5),
        sample(offer, &cpu, "reply", 1, 6),
        sample(offer, &cpu, "reply", 2, 7),
        stop(8, 2)
    ])
}

fn controls(base: &Value, accelerator: bool) -> Checked<usize> {
    let denied = |data: &Value, expected: &str| -> Checked<()> {
        let r = protocol::run(data.to_string().as_bytes())?;
        ensure(
            !r.hardware_qualified
                && !r.dispatch_allowed
                && !r.simulation_complete
                && r.first_denial == Some(expected)
                && r.attempts == 1,
            "lost denial",
        )
    };
    for event in ["cancel", "out_of_memory", "pressure", "interrupted"] {
        let mut t = base.clone();
        t["events"][1] = fault(4, 1, event);
        denied(&t, "worker_fault")?;
    }
    let mut t = base.clone();
    t["events"][1]["claim"]["measured"]["view"]["import_hold"] = json!(true);
    denied(&t, "host_pressure")?;
    let mut t = base.clone();
    t["events"][1]["claim"]["measured"]["owner"]["grant"] = json!(99);
    denied(&t, "binding_changed")?;
    let mut t = base.clone();
    t["events"][2]["released"] = json!(false);
    denied(&t, "cleanup_unproven")?;
    let mut t = base.clone();
    t["until_ms"] = json!(5);
    denied(&t, "timeout")?;
    if !accelerator {
        return Ok(8);
    }
    for (property, value) in [
        ("on_ac", json!(false)),
        ("temp_c", json!(85)),
        ("watts", json!(75)),
        ("local_budget_mib", json!(300)),
        ("age_ms", json!(1001)),
    ] {
        let mut t = base.clone();
        t["events"][1]["claim"]["measured"]["view"]["devices"][1][property] = value;
        denied(&t, "device_pressure")?;
    }
    let mut t = base.clone();
    t["events"][1]["claim"]["measured"]["view"]["devices"][1]["driver"] = json!(59001);
    denied(&t, "binding_changed")?;
    let mut t = base.clone();
    t["events"] = fallback(&t["initial"]);
    let r = protocol::run(t.to_string().as_bytes())?;
    ensure(
        r.simulation_complete
            && !r.hardware_qualified
            && !r.dispatch_allowed
            && r.attempts == 2
            && r.stale_callbacks == 1
            && r.cleanup_observed,
        "retry trace",
    )?;
    Ok(14)
}

pub fn matrix() -> Checked<Value> {
    let mut rows = Vec::new();
    let mut offers = 0;
    let mut refused = 0;
    let mut transitions = 0;
    let mut retries = 0;
    for (label, sm, gb) in ROWS {
        let mut fitted = BTreeMap::new();
        for ram in [16, 24, 32] {
            for slots in [1, 2] {
                for lane in ["chat", "review"] {
                    for backend in ["cpu", "vulkan", "cuda124", "cuda135"] {
                        offers += 1;
                        let offer = fixture(sm, gb, ram, slots, lane);
                        let trial = trace(offer, lane, plan(backend, gb, slots));
                        let n = fitted.entry(backend).or_insert(0u32);
                        let gpu = backend != "cpu";
                        // Independent expectation for these particular illustrative ceilings.
                        let host = ram > 16 || slots == 1;
                        let card =
                            gb > 0 && (gb > 4 || slots == 1) && (backend != "cuda135" || sm >= 75);
                        let expected = host && (!gpu || card);
                        let result = protocol::run(trial.to_string().as_bytes());
                        if !expected {
                            ensure(matches!(result, Err("unavailable")), "unexpected admission")?;
                            refused += 1;
                            continue;
                        }
                        let r = result?;
                        ensure(
                            r.simulation_complete
                                && !r.hardware_qualified
                                && !r.dispatch_allowed
                                && r.cleanup_observed
                                && r.kv_floor_mib == 1024 * u64::from(slots)
                                && r.first_denial.is_none(),
                            "lost control",
                        )?;
                        *n += 1;
                        transitions += controls(&trial, gpu)?;
                        if gpu {
                            retries += 1;
                        }
                    }
                }
            }
        }
        rows.push(json!({"label":label,"capacity_gib":gb,"simulated_completions":fitted}));
    }
    Ok(
        json!({"simulation_only":true,"hardware_qualified":false,"dispatch_allowed":false,
        "profile_offers":offers,"profile_denials":refused,"profile_completions":offers-refused,
        "negative_controls":transitions,"pre_input_retries":retries,
        "stale_replies_ignored":retries,"rows":rows}),
    )
}
