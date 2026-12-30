use ft25_lanes::*;
use ft25_runtime::authority::{Binding, Purpose, RUNTIME};
use ft_lab::scheduler::{digest, Scope, D1, D3};
use serde_json::{json, Value};

fn binding(session: u64, sequence: u64) -> Binding {
    Binding {
        scope: Scope {
            session,
            epoch: sequence,
            case: 70 + session,
            revision: 6,
            edition: 2,
            canvas: 4,
            grant: sequence + 8,
        },
        purpose: Purpose::Pair,
        source: digest(&session.to_string()),
        permission: digest("synthetic-pair"),
        runtime: RUNTIME.into(),
    }
}

fn wave(sequence: u64) -> Wave {
    let offers = (1..=3)
        .map(|id| {
            let body = json!({"state":id.to_string(), "questions":{"choice":{"type":"choice",
            "instructions":"synthetic","criteria":{"a":"first","b":"second"}}}})
            .to_string();
            Offer {
                id: (sequence - 1) * 3 + id,
                binding: binding(id, sequence),
                request: digest(&body),
                body,
            }
        })
        .collect();
    Wave {
        boot: digest("first"),
        sequence,
        origin_ns: sequence * 100,
        end_ns: sequence * 100 + PAIR_NS,
        offers,
    }
}

fn open(profile: Profile) -> Controller {
    let mut c = Controller::new(profile, digest("first")).unwrap();
    c.begin(wave(1), 100).unwrap();
    c
}

fn dispatch(c: &mut Controller, slot: usize, at: u64) -> Leg {
    let (ticket, body) = c.take(slot, at).unwrap().unwrap();
    let confidence = if slot == 0 { 0.9 } else { 0.5310044064107188 };
    let role = if slot == 0 { D1 } else { D3 };
    let raw = json!({"model":role,"usage":{"input_tokens":8,"output_tokens":0},
        "answers":{"choice":{"type":"choice","choice":"a",
        "probabilities":{"a":0.9,"b":0.1},"confidence":confidence}}})
    .to_string();
    let result = json!({"start_ns":at+1,"end_ns":at+2,"request":digest(body),"bytes":body.len(),
          "response":digest(&raw),"raw":raw});
    Leg {
        ticket,
        received_ns: at + 3,
        result,
    }
}

#[test]
fn reservation_and_live_pressure() {
    for (p, need, slots) in [
        (Profile::Barrier, 8192, 2),
        (Profile::Ahead, 8192, 2),
        (Profile::Unit, 8192, 2),
        (Profile::Two, 11776, 3),
        (Profile::Three, 15360, 4),
    ] {
        assert_eq!(p.layout().len(), slots);
        assert!(p.layout().iter().map(|x| x.1).sum::<u8>() <= 4);
        p.check(need, 0, 0).unwrap();
        assert_eq!(p.check(need, 1, 0), Err("insufficient_memory"));
        p.check(need, 512, 512).unwrap();
        assert_eq!(p.check(need, 512, 513), Err("accounting"));
        assert_eq!(p.check(need, need - 1023, need - 1023), Err("pressure"));
        assert_eq!(p.check(need, u64::MAX, 0), Err("pressure"));
    }
    assert!(Profile::named("serial").is_err());
}

#[test]
fn barrier_blocks_fast_role() {
    let mut c = open(Profile::Barrier);
    let a = dispatch(&mut c, 0, 100);
    let b = dispatch(&mut c, 1, 100);
    assert!(c.take(0, 101).unwrap().is_none());
    assert!(c.receive(a, 103).unwrap().is_none());
    assert!(c.take(0, 104).unwrap().is_none());
    assert_eq!(c.receive(b, 105).unwrap().unwrap().id, 1);
    assert_eq!(dispatch(&mut c, 0, 106).ticket.id, 2);
}

#[test]
fn faster_d1_never_completes_another_owner() {
    let mut c = open(Profile::Ahead);
    let a = dispatch(&mut c, 0, 100);
    let b = dispatch(&mut c, 1, 101);
    assert!(c.receive(a, 104).unwrap().is_none());
    let next = dispatch(&mut c, 0, 105);
    assert_eq!(next.ticket.id, 2);
    assert!(c.receive(next, 109).unwrap().is_none());
    let r = c.receive(b, 110).unwrap().unwrap();
    assert_eq!(r.id, 1);
    assert_eq!(r.binding, binding(1, 1).id());
    assert!(!c.complete());
}

#[test]
fn parallel_slots_return_in_reverse_and_rebind() {
    let mut c = open(Profile::Three);
    let b = (1..=3)
        .map(|slot| dispatch(&mut c, slot, 100))
        .collect::<Vec<_>>();
    assert_eq!(b.iter().map(|x| x.ticket.id).collect::<Vec<_>>(), [1, 2, 3]);
    for call in b.into_iter().rev() {
        assert!(c.receive(call, 104).unwrap().is_none());
    }
    for i in 1..=3 {
        let a = dispatch(&mut c, 0, 105 + 5 * i);
        let pair = c.receive(a, 109 + 5 * i).unwrap().unwrap();
        assert_eq!(pair.id, i);
        assert_eq!(pair.legs[1].ticket.slot, i as usize);
        assert_eq!(pair.legs[0].ticket.request, pair.legs[1].ticket.request);
    }
    assert!(c.complete());
    c.begin(wave(2), 201).unwrap();
    assert_eq!(dispatch(&mut c, 1, 202).ticket.id, 4);
    assert_eq!(c.withdraw(&binding(1, 1)), Err("stale"));
}

#[test]
fn case_scope_and_stale_grant_are_not_owners() {
    for change in 0..8 {
        let mut c = Controller::new(Profile::Two, digest("first")).unwrap();
        let mut w = wave(1);
        let v = &mut w.offers[1];
        match change {
            0 => v.binding.scope.session = 1,
            1 => v.binding.scope.grant = 0,
            2 => v.binding.purpose = Purpose::Knowledge,
            3 => v.binding.source = digest("different"),
            4 => v.binding.permission = "0".repeat(64),
            5 => v.request = digest("edited"),
            6 => v.binding.runtime = digest("different"),
            _ => v.id = 1,
        }
        assert!(c.begin(w, 100).is_err());
        assert!(!c.complete());
        assert!(c.take(0, 101).is_err());
    }
}

#[test]
fn cancellation_or_revocation_after_first_result() {
    for cancel in [true, false] {
        let mut c = open(Profile::Two);
        let a = dispatch(&mut c, 0, 100);
        let b = dispatch(&mut c, 1, 100);
        assert!(c.receive(a, 103).unwrap().is_none());
        if cancel {
            c.cancel(1).unwrap();
        } else {
            c.withdraw(&binding(1, 1)).unwrap();
        }
        assert_eq!(c.receive(b, 104).err(), Some("withdrawn"));
        assert!(c.take(2, 105).is_err());
        assert!(c.begin(wave(2), 201).is_err());
    }
}

#[test]
fn expiry_and_reopen() {
    let mut c = open(Profile::Unit);
    let a = dispatch(&mut c, 0, 100);
    assert_eq!(c.receive(a, 100 + PAIR_NS).err(), Some("timeout"));
    assert!(c.take(1, 100 + PAIR_NS).is_err());
    assert!(c.take(1, 101).is_err());
    let mut reopened = Controller::new(Profile::Unit, digest("second")).unwrap();
    assert_eq!(reopened.begin(wave(1), 101), Err("reopen"));
    for i in [0, 1, 2] {
        let mut w = wave(1);
        match i {
            0 => w.end_ns += 1,
            1 => w.origin_ns += 1,
            _ => w.end_ns -= 1,
        }
        let mut c = Controller::new(Profile::Unit, digest("first")).unwrap();
        assert_eq!(c.begin(w, 100), Err("deadline"));
    }
}

#[test]
fn corrupted_stale_and_replayed_arrivals() {
    for change in 0..10 {
        let mut c = open(Profile::Two);
        let mut a = dispatch(&mut c, 0, 100);
        match change {
            0 => a.ticket.binding = binding(2, 1).id(),
            1 => a.ticket.id += 1,
            2 => a.ticket.turn += 1,
            3 => a.ticket.slot += 1,
            4 => a.ticket.boot = digest("old"),
            5 => a.result["request"] = json!(digest("wrong")),
            6 => a.result["start_ns"] = json!(99),
            7 => a.result["end_ns"] = json!(104),
            8 => a.result["response"] = json!(digest("wrong")),
            _ => a.received_ns = 111,
        }
        assert!(c.receive(a, 110).is_err());
        assert!(c.take(1, 112).is_err());
    }
    let mut c = open(Profile::Unit);
    let a = dispatch(&mut c, 0, 100);
    let extra = Leg {
        ticket: a.ticket.clone(),
        received_ns: a.received_ns,
        result: a.result.clone(),
    };
    assert!(c.receive(a, 104).unwrap().is_none());
    let _b = dispatch(&mut c, 0, 105);
    assert_eq!(c.receive(extra, 107).err(), Some("callback"));
}

#[test]
fn wrong_confidence_contract_and_rival_loss() {
    for change in 0..8 {
        let mut c = open(Profile::Three);
        let mut b = dispatch(&mut c, 1, 100);
        let original = b.result["raw"].as_str().unwrap();
        let mut x: Value = serde_json::from_str(original).unwrap();
        match change {
            0 => x["answers"]["choice"]["confidence"] = json!(0.9),
            1 => x["answers"]["choice"]["probabilities"] = json!({"a":0.9, "c":0.1}),
            2 => x["model"] = json!(D1),
            3 => x["usage"]["output_tokens"] = json!(1),
            4 => x["usage"]["input_tokens"] = json!(8193),
            5 => x["answers"]["choice"]["choice"] = json!("b"),
            6 => x["answers"]["choice"]["probabilities"]["a"] = json!(1),
            _ => {}
        }
        let raw = if change == 7 {
            original.replace("\"a\":0.9", "\"a\":0.9,\"a\":0.9")
        } else {
            x.to_string()
        };
        b.result["response"] = json!(digest(&raw));
        b.result["raw"] = json!(raw);
        assert!(c.receive(b, 103).is_err());
    }
}

#[test]
fn six_owners_with_adversarial_completions() {
    for profile in [
        Profile::Barrier,
        Profile::Ahead,
        Profile::Unit,
        Profile::Two,
        Profile::Three,
    ] {
        for order in 0..32 {
            let mut w = wave(1);
            let mut more = wave(2);
            for x in &mut more.offers {
                x.binding.scope.session += 3;
                x.binding.scope.case += 3;
            }
            w.offers.extend(more.offers);
            let mut c = Controller::new(profile, digest("first")).unwrap();
            c.begin(w, 100).unwrap();
            let mut ready = Vec::new();
            let mut calls: Vec<Leg> = Vec::new();
            let mut issued = [0, 0];
            let mut clock = 100;
            while !c.complete() {
                for slot in 0..profile.layout().len() {
                    let side = usize::from(slot > 0);
                    if calls.iter().any(|r| r.ticket.slot == slot)
                        || issued[side] == 6
                        || profile == Profile::Barrier && issued[side] > ready.len()
                    {
                        assert!(c.take(slot, clock).unwrap().is_none());
                    } else {
                        let call = dispatch(&mut c, slot, clock);
                        assert_eq!(call.ticket.row, issued[side]);
                        calls.push(call);
                        issued[side] += 1;
                    }
                }
                assert!(!calls.is_empty() && calls.len() <= profile.layout().len());
                let index = (order + ready.len()) % calls.len();
                let next = calls.remove(index);
                clock += 4;
                if let Some(value) = c.receive(next, clock).unwrap() {
                    assert!(value.legs.iter().all(|l| l.ticket.id == value.id
                        && l.ticket.binding == value.binding
                        && l.ticket.request == value.request));
                    ready.push(value.id);
                }
            }
            ready.sort_unstable();
            assert_eq!(ready, [1, 2, 3, 4, 5, 6]);
            assert!(calls.is_empty());
            assert_eq!(issued, [6, 6]);
        }
    }
}

#[test]
fn old_issue_cannot_return_after_drain() {
    let mut c = open(Profile::Barrier);
    for i in 0..3 {
        let a = dispatch(&mut c, 0, 100 + i * 10);
        let b = dispatch(&mut c, 1, 100 + i * 10);
        assert!(c.receive(a, 104 + i * 10).unwrap().is_none());
        assert!(c.receive(b, 105 + i * 10).unwrap().is_some());
    }
    assert!(c.complete());
    let mut reused = wave(2);
    reused.offers[1].binding.scope.epoch = 1;
    assert_eq!(c.begin(reused, 200), Err("old_generation"));
    assert!(c.take(0, 202).is_err());
}

#[test]
fn no_out_of_order_reentry_or_retiming() {
    let mut c = open(Profile::Three);
    let _a = dispatch(&mut c, 0, 140);
    assert!(c.take(1, 120).is_err());
    assert!(c.take(1, 150).is_err());
    let mut c = open(Profile::Ahead);
    let _a = dispatch(&mut c, 0, 101);
    assert_eq!(c.begin(wave(2), 202), Err("pending"));
    let mut c = Controller::new(Profile::Two, digest("first")).unwrap();
    let mut short = wave(1);
    short.offers.pop();
    assert_eq!(c.begin(short, 101), Err("owners"));
}
