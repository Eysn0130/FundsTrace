use super::*;
use ft25_runtime::authority::RUNTIME;
use ft_lab::scheduler::Scope;

const START: u64 = 1000 * MS;
const END: u64 = START + 50 * MS;

fn context() -> Context {
    Context {
        mode: Mode::Signal,
        controller: digest("v8"),
        boot: digest("this process"),
        workers: digest("this pair"),
    }
}

fn offer() -> Offer {
    let source = r#"{"synthetic":true}"#;
    Offer {
        id: 9,
        binding: Binding {
            scope: Scope {
                session: 1,
                epoch: 3,
                case: 7,
                revision: 2,
                edition: 1,
                canvas: 0,
                grant: 1,
            },
            purpose: Purpose::Pair,
            source: digest(source),
            permission: digest("registered permission"),
            runtime: RUNTIME.into(),
        },
        body: json!({"state":source, "questions":{"choice":{
            "type":"choice", "instructions":"Select by source",
            "criteria":{"one":"one","unknown":"unknown"}
        }}})
        .to_string(),
        budget_ms: 50,
    }
}

fn prepared() -> Prepared {
    Prepared::new(context(), offer(), START - 1).unwrap()
}

fn active() -> Active {
    let tag = prepared().challenge;
    prepared().begin(&tag, START, START).unwrap()
}

fn event() -> Callback {
    let p = prepared();
    let leg = |role: &str, generation| Leg {
        role: role.into(),
        generation,
        request: p.request.clone(),
        response: digest(role),
    };
    Callback {
        challenge: p.challenge,
        id: p.id,
        wire: Wire::Returned {
            scope_digest: p.binding.scope.identity(),
            epoch: p.binding.scope.epoch,
            rust_dispatch: true,
            reuse: false,
            input_digest: p.request.clone(),
            legs: Box::new([leg(D1, 1), leg(D3, 2)]),
        },
        binding: p.binding,
    }
}

fn finish(c: Callback, now: u64) -> Checked<Notice> {
    active().callback(c, Some(&context().workers), || Ok(now))
}

#[test]
fn on_time_is_only_an_observation() {
    let seen = finish(event(), END - 1).unwrap();
    assert_eq!(seen.outcome, Outcome::Observed);
    assert_eq!(seen.responses, Some([digest(D1), digest(D3)]));
    assert_eq!(seen.until_ns, END);
    assert_eq!(seen.checked_ns, END - 1);
}

#[test]
fn deadline_includes_callback_work() {
    for at in [END, END + 1, END + 65 * MS] {
        let notice = finish(event(), at).unwrap();
        assert_eq!(notice.outcome, Outcome::Expired);
        assert!(notice.responses.is_none());
    }
    assert!(finish(event(), START - 1).is_err());
    assert!(active()
        .callback(event(), Some(&context().workers), || Err("clock"))
        .is_err());
}

#[test]
fn lag_is_not_a_new_budget() {
    let tag = prepared().challenge;
    let a = prepared().begin(&tag, START, END - 1).unwrap();
    assert_eq!(a.wait_ns(END - 1), Ok(Some(1)));
    assert!(a.expire(END - 1).is_err());
    let late = prepared().begin(&tag, START, END + 1).unwrap();
    assert_eq!(late.wait_ns(END + 1), Ok(Some(0)));
    assert_eq!(late.expire(END + 1).unwrap().outcome, Outcome::Expired);
    assert_eq!(active().expire(END).unwrap().until_ns, END);
}

#[test]
fn diagnostic_waits_but_never_releases_late_results() {
    let mut ctx = context();
    ctx.mode = Mode::Observe;
    let p = Prepared::new(ctx, offer(), START - 1).unwrap();
    let mut e = event();
    e.challenge = p.challenge.clone();
    let a = p.begin(&e.challenge, START, START).unwrap();
    assert_eq!(a.wait_ns(END + 1), Ok(None));
    let result = a.callback(e, Some(&context().workers), || Ok(END)).unwrap();
    assert_eq!(result.outcome, Outcome::Expired);
    assert!(result.responses.is_none());
}

#[test]
fn bad_origin_and_non_monotonic_clock() {
    let tag = prepared().challenge;
    for (origin, now) in [(START - 2, START), (START + 1, START), (u64::MAX, u64::MAX)] {
        assert!(prepared().begin(&tag, origin, now).is_err());
    }
    assert!(active().wait_ns(START - 1).is_err());
}

#[test]
fn body_source_and_cap_are_bound() {
    for n in [0, 180001, u64::MAX] {
        let mut x = offer();
        x.budget_ms = n;
        assert!(Prepared::new(context(), x, START).is_err());
    }
    let mut x = offer();
    x.body = x.body.replace("synthetic", "similar");
    assert!(Prepared::new(context(), x, START).is_err());
    let mut x = offer();
    x.binding.purpose = Purpose::Knowledge;
    assert!(Prepared::new(context(), x, START).is_err());
    let mut x = offer();
    x.binding.runtime = digest("different");
    assert!(Prepared::new(context(), x, START).is_err());
    let mut x = offer();
    x.body = "{}".into();
    assert!(Prepared::new(context(), x, START).is_err());
}

#[test]
fn cold_reopen_and_different_worker() {
    let tag = prepared().challenge;
    for field in 0..3 {
        let mut x = context();
        let other = digest("another identity");
        match field {
            0 => x.boot = other,
            1 => x.controller = other,
            _ => x.workers = other,
        }
        let fresh = Prepared::new(x, offer(), START - 1).unwrap();
        assert!(fresh.begin(&tag, START, START).is_err());
    }
    assert!(active().callback(event(), None, || Ok(START)).is_err());
    assert!(active()
        .callback(event(), Some(&digest("restarted")), || Ok(START))
        .is_err());
}

#[test]
fn stale_issuer_and_callback() {
    for field in 0..12 {
        let mut x = event();
        let b = &mut x.binding;
        match field {
            0 => b.scope.session += 1,
            1 => b.scope.case += 1,
            2 => b.scope.revision += 1,
            3 => b.scope.epoch += 1,
            4 => b.scope.edition += 1,
            5 => b.scope.grant += 1,
            6 => b.scope.canvas += 1,
            7 => b.source = digest("superseded"),
            8 => b.permission = digest("withdrawn"),
            9 => b.runtime = digest("rebuilt"),
            10 => x.id += 1,
            _ => x.challenge = digest("replayed"),
        }
        assert!(finish(x, START).is_err());
    }
}

#[test]
fn partial_reordered_and_unbound_results() {
    for field in 0..10 {
        let mut x = event();
        let Wire::Returned {
            legs,
            epoch,
            scope_digest,
            reuse,
            rust_dispatch,
            input_digest,
        } = &mut x.wire
        else {
            unreachable!()
        };
        match field {
            0 => legs.swap(0, 1),
            1 => legs[1] = legs[0].clone(),
            2 => legs[0].generation += 1,
            3 => legs[0].request = digest("reordered"),
            4 => legs[0].response.clear(),
            5 => *epoch += 1,
            6 => scope_digest.clear(),
            7 => *reuse = true,
            8 => *rust_dispatch = false,
            _ => input_digest.clear(),
        }
        assert!(finish(x, START).is_err());
    }
}

#[test]
fn withdrawal_cancellation_and_native_errors() {
    for (wire, expected) in [
        (Wire::Cancelled {}, Outcome::Cancelled),
        (Wire::Withdrawn {}, Outcome::Withdrawn),
        (Wire::WorkerFailed {}, Outcome::WorkerFailed),
        (Wire::Timeout {}, Outcome::NativeTimeout),
    ] {
        let mut x = event();
        x.wire = wire;
        let n = active().callback(x, None, || Ok(START)).unwrap();
        assert_eq!(n.outcome, expected);
        assert!(n.responses.is_none());
    }
}

#[test]
fn strict_terminal_shapes() {
    for input in [
        r#"{"status":"timeout","answer":true}"#,
        r#"{"status":"cancelled","status":"returned"}"#,
        r#"{"status":"returned","legs":[]}"#,
        r#"{"status":"accepted"}"#,
    ] {
        assert!(serde_json::from_str::<Wire>(input).is_err());
    }
}
