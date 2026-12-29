//! Synthetic observations only. The portable probe cannot request dispatch.
use super::*;
use controls::{example, fallback, fault, fixture, plan, retry, sample, stop, trace};
use serde_json::{json, Value};

fn eval(trace: &Value) -> Checked<Receipt> {
    protocol::run(trace.to_string().as_bytes())
}

fn denied(t: &Value, reason: &str) {
    let r = eval(t).unwrap();
    assert!(!r.simulation_complete && !r.hardware_qualified && !r.dispatch_allowed);
    assert_eq!(r.first_denial, Some(reason));
}

#[test]
fn locked_envelopes_and_transitions() {
    let summary = controls::matrix().unwrap();
    assert_eq!(summary["profile_offers"], 624);
    assert_eq!(summary["hardware_qualified"], false);
    assert_eq!(summary["rows"].as_array().unwrap().len(), 13);
}

#[test]
fn review_budget_is_physical_per_slot() {
    let mut t = trace(
        fixture(86, 16, 24, 2, "review"),
        "review",
        plan("cuda135", 16, 2),
    );
    let r = eval(&t).unwrap();
    assert!(r.simulation_complete && !r.dispatch_allowed && r.cleanup_observed);
    assert_eq!(
        (
            r.logical_context,
            r.physical_context_per_slot,
            r.kv_floor_mib
        ),
        (16384, 32768, 2048)
    );
    t["events"][1]["claim"]["physical_context_per_slot"] = json!(16384);
    denied(&t, "retune");
    let t = trace(
        fixture(86, 16, 16, 2, "review"),
        "review",
        plan("cuda135", 16, 2),
    );
    assert_eq!(eval(&t).unwrap_err(), "unavailable");
}

#[test]
fn remeasure_spent_memory_and_one_byte_boundary() {
    let mut t = example();
    let mib = 1u64 << 20;
    let r = &mut t["events"][1]["claim"];
    let v = &mut r["measured"]["view"];
    v["available_mib"] = json!(2816);
    v["commit_free_mib"] = json!(4096);
    let d = &mut v["devices"][1];
    d["driver_free_mib"] = json!(1200);
    d["backend_free_mib"] = json!(784);
    d["local_used_mib"] = json!(2656);
    r["charged"] = json!({"resident":11520*mib,"committed":8192*mib,"local":2400*mib});
    assert!(eval(&t).unwrap().simulation_complete);
    for (field, mb) in [("resident", 11520), ("committed", 8192), ("local", 2400)] {
        let mut bad = t.clone();
        bad["events"][1]["claim"]["charged"][field] = json!(mb * mib + 1);
        denied(&bad, "allocation_exceeded");
    }
    t["events"][1]["claim"]["charged"]["local"] = json!(2400 * mib - 1);
    denied(&t, "device_pressure");
}

#[test]
fn missing_charge_does_not_create_headroom() {
    let mut t = example();
    t["events"][0]["claim"]["charged"]["resident"] = json!(3000u64 << 20);
    denied(&t, "unaccounted_ram");
    let mut t = example();
    t["events"][0]["claim"]["charged"]["local"] = json!(1000u64 << 20);
    denied(&t, "unaccounted_device");
}

#[test]
fn secondary_identity_must_stay_bound() {
    let mut t = example();
    for loc in ["initial", "first", "reply"] {
        let d = match loc {
            "initial" => &mut t["initial"]["view"]["devices"],
            "first" => &mut t["events"][0]["claim"]["measured"]["view"]["devices"],
            _ => &mut t["events"][1]["claim"]["measured"]["view"]["devices"],
        };
        let mut spare = d[1].clone();
        spare["ordinal"] = json!(2);
        spare["dxgi"]["luid"] = json!(201);
        spare["runtime"]["luid"] = json!(201);
        spare["backend_free_mib"] = json!(10);
        d.as_array_mut().unwrap().push(spare);
    }
    assert!(eval(&t).unwrap().simulation_complete);
    let d = &mut t["events"][1]["claim"]["measured"]["view"]["devices"];
    d[1]["backend_free_mib"] = json!(10);
    d[2]["backend_free_mib"] = json!(3400);
    denied(&t, "device_pressure");
    let mut t = example();
    t["events"][1]["claim"]["measured"]["view"]["devices"][1]["ordinal"] = json!(0);
    denied(&t, "ambiguous");
}

#[test]
fn no_unverified_device_or_shared_budget() {
    for field in ["vendor", "device", "node_mask", "luid"] {
        let mut t = example();
        t["initial"]["view"]["devices"][1]["runtime"][field] = json!(4);
        assert_eq!(eval(&t).unwrap_err(), "unavailable");
    }
    let mut t = example();
    t["initial"]["view"]["devices"][1]["shared_ram_mib"] = json!(60000);
    assert_eq!(eval(&t).unwrap_err(), "invalid_trace");
    let mut t = example();
    t["simulation_only"] = json!(false);
    assert_eq!(eval(&t).unwrap_err(), "unsupported");
}

#[test]
fn only_reaped_pre_input_health_or_spawn() {
    let mut t = example();
    for cause in ["health", "spawn"] {
        let mut events = fallback(&t["initial"]);
        events[0] = fault(2, 1, cause);
        t["events"] = events;
        let r = eval(&t).unwrap();
        assert_eq!(r.attempts, 2);
        assert_eq!(r.stale_callbacks, 1);
        assert!(r.cleanup_observed && r.simulation_complete && r.exposed);
        assert_eq!(r.plan, CPU);
        assert_eq!(r.remaining_ms, 993);
    }
    for cause in [
        "out_of_memory",
        "owner",
        "pressure",
        "cancel",
        "interrupted",
    ] {
        t["events"] = json!([fault(2, 1, cause), stop(3, 1), retry(&t["initial"])]);
        let r = eval(&t).unwrap();
        assert_eq!(r.attempts, 1);
        assert_eq!(r.latest_denial, Some("retry_denied"));
    }
}

#[test]
fn no_retry_after_first_input_or_lost_capacity() {
    let mut t = example();
    let a = t["events"][0].clone();
    let mut b = retry(&t["initial"]);
    b["fresh"]["at_ms"] = json!(6);
    t["events"] = json!([a, fault(3, 1, "health"), stop(4, 1), b]);
    assert_eq!(eval(&t).unwrap().attempts, 1);
    for reason in ["commit_free_mib", "available_mib"] {
        let mut b = retry(&t["initial"]);
        b["fresh"]["view"][reason] = json!(1);
        t["events"] = json!([fault(2, 1, "spawn"), stop(3, 1), b]);
        let r = eval(&t).unwrap();
        assert_eq!(r.attempts, 1);
        assert_eq!(r.latest_denial, Some("cpu_not_revalidated"));
    }
}

#[test]
fn no_duplicate_fallback_or_extended_deadline() {
    let mut t = example();
    let mut events = fallback(&t["initial"]);
    events.as_array_mut().unwrap().truncate(3);
    events.as_array_mut().unwrap().push(fault(5, 2, "health"));
    events.as_array_mut().unwrap().push(stop(6, 2));
    let mut extra = retry(&t["initial"]);
    extra["fresh"]["at_ms"] = json!(7);
    events.as_array_mut().unwrap().push(extra);
    t["events"] = events;
    let r = eval(&t).unwrap();
    assert_eq!(r.attempts, 2);
    assert!(!r.simulation_complete);
    t["events"] = fallback(&t["initial"]);
    t["until_ms"] = json!(7);
    let r = eval(&t).unwrap();
    assert_eq!(r.remaining_ms, 0);
    assert!(!r.simulation_complete);
}

#[test]
fn release_needs_cleanup_and_current_owner() {
    for k in [
        "session", "case", "grant", "epoch", "revision", "edition", "canvas",
    ] {
        let mut t = example();
        t["events"][2]["owner"][k] = json!(44);
        denied(&t, "revoked");
    }
    let mut t = example();
    t["events"].as_array_mut().unwrap().pop();
    assert!(!eval(&t).unwrap().simulation_complete);
    t["events"]
        .as_array_mut()
        .unwrap()
        .extend([fault(5, 1, "cancel"), stop(6, 1)]);
    denied(&t, "worker_fault");
}

#[test]
fn evidence_change_before_dispatch_and_mid_request() {
    let mut t = example();
    let mut mid = sample(&t["initial"], &t["plan"], "in_flight", 1, 3);
    mid["claim"]["measured"]["view"]["devices"][1]["throttle"] = json!(true);
    t["events"].as_array_mut().unwrap().insert(1, mid);
    denied(&t, "device_pressure");
    let mut t = example();
    t["events"][0]["claim"]["actual"]["layers"] = json!(4);
    denied(&t, "retune");
    assert!(!eval(&t).unwrap().exposed);
}
