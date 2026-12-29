use super::*;
use ft25_runtime::authority::RUNTIME;
use ft_lab::scheduler::Scope;

const START: u64 = 123;
fn context(mode: Mode) -> Context {
    Context {
        controller: digest("binary"),
        boot: digest("first"),
        worker: digest("worker"),
        mode,
    }
}

fn ticket(c: &Context, n: u64, session: u64, lane: Lane) -> Offer {
    let mut o = Offer {
        ticket: n,
        lane,
        binding: Binding {
            scope: Scope {
                session,
                epoch: 1,
                case: session,
                revision: 2,
                edition: 3,
                canvas: 0,
                grant: session,
            },
            purpose: Purpose::Knowledge,
            source: digest("source"),
            permission: String::new(),
            runtime: RUNTIME.into(),
        },
        request: digest("packet"),
    };
    o.binding.permission = c.permission(&o, START).unwrap();
    o
}

fn order(c: &Context, reverse: bool) -> Vec<Offer> {
    (1..=132)
        .map(|n| {
            if n <= 128 {
                let index = (n - 1) % 8;
                ticket(
                    c,
                    n,
                    if reverse { 8 - index } else { index + 1 },
                    Lane::Index,
                )
            } else {
                ticket(c, n, if reverse { 141 - n } else { n - 120 }, Lane::Lookup)
            }
        })
        .collect()
}

fn returned(o: &Offer, d: &Dispatch) -> Observed {
    Observed {
        ticket: o.ticket,
        physical: d.physical,
        challenge: d.challenge.clone(),
        binding: o.binding.clone(),
        wire: Wire::Ok {
            epoch: o.binding.scope.epoch,
            generation: 1,
            rust_dispatch: true,
            reuse: false,
            scope_digest: o.binding.scope.identity(),
            request: o.request.clone(),
            input_digest: o.request.clone(),
            response: digest("synthetic shape"),
        },
    }
}

fn start() -> (Intake, Vec<Offer>, Vec<Dispatch>) {
    let c = context(Mode::Window);
    let offers = order(&c, false);
    let (q, d) = Intake::open(c, START, offers.clone(), START + 1).unwrap();
    (q, offers, d)
}

#[test]
fn every_offer_in_both_directions() {
    for reverse in [false, true] {
        for mode in [Mode::Eager, Mode::Window] {
            let c = context(mode);
            let offers = order(&c, reverse);
            let (mut q, initial) =
                Intake::open(c.clone(), START, offers.clone(), START + 1).unwrap();
            let first = if mode == Mode::Window { 12 } else { 132 };
            assert_eq!(initial.len(), first);
            assert_eq!(q.counts().waiting, 132 - first);
            assert_eq!(q.finish(), Err("unfinished"));
            let mut physical = 2;
            let mut fg = Vec::new();
            let mut bg = VecDeque::new();
            for d in initial {
                assert_eq!(d.physical, physical);
                physical += 1;
                if d.ticket <= 128 {
                    bg.push_back(d)
                } else {
                    fg.push(d)
                }
            }
            for d in fg {
                let mut r = returned(&offers[d.ticket as usize - 1], &d);
                if mode == Mode::Eager {
                    r.wire = Wire::Busy {};
                }
                let v = q.observe(r, &c.worker, START + 2).unwrap();
                assert!(v.next.is_none());
                assert_eq!(v.response.is_some(), mode == Mode::Window);
            }
            for i in 1..=128 {
                let d = bg.pop_front().unwrap();
                assert_eq!(d.ticket, i);
                assert_eq!(d.until_ns, START + 600_000 * MS);
                let v = q
                    .observe(
                        returned(&offers[i as usize - 1], &d),
                        &c.worker,
                        START + 100 + i,
                    )
                    .unwrap();
                if let Some(next) = v.next {
                    assert_eq!(next.physical, physical);
                    physical += 1;
                    assert_eq!(next.ticket, i + 8);
                    assert_eq!(next.until_ns, d.until_ns);
                    assert_eq!(next.arrival_ns, START);
                    bg.push_back(next);
                }
            }
            let t = q.finish().unwrap();
            assert!(bg.is_empty());
            assert_eq!(physical, 134);
            assert_eq!(t.returned + t.busy, 132);
            assert_eq!(t.busy, if mode == Mode::Eager { 4 } else { 0 });
        }
    }
}

#[test]
fn refuse_unbound_work() {
    let c = context(Mode::Window);
    let o = ticket(&c, 1, 1, Lane::Lookup);
    for k in 0..10 {
        let mut v = o.clone();
        match k {
            0 => v.binding.scope.grant = 2,
            1 => v.binding.scope.epoch = 2,
            2 => v.binding.scope.case = 2,
            3 => v.binding.scope.session = 2,
            4 => v.binding.source = digest("changed"),
            5 => v.binding.runtime = digest("other"),
            6 => v.binding.scope.edition = 9,
            7 => v.binding.scope.revision = 9,
            8 => v.lane = Lane::Index,
            _ => v.request = digest("wrong packet"),
        }
        assert!(Intake::open(c.clone(), START, vec![v], START).is_err());
    }
    assert!(Intake::open(c.clone(), START + 1, vec![o.clone()], START).is_err());
    assert!(Intake::open(context(Mode::Eager), START, vec![o.clone()], START).is_err());
    let mut fresh = c.clone();
    fresh.boot = digest("cold");
    assert!(Intake::open(fresh, START, vec![o.clone()], START).is_err());
    assert!(Intake::open(c, START, vec![o.clone(), o], START).is_err());
}

#[test]
fn refusing_a_late_event_cannot_mint_capacity() {
    let (mut q, items, d) = start();
    let worker = digest("worker");
    let state = q.counts();
    let end = d[0].until_ns;
    assert!(matches!(
        q.observe(returned(&items[0], &d[0]), &worker, end),
        Err("timeout")
    ));
    assert!(matches!(
        q.observe(returned(&items[0], &d[0]), &worker, end - 1),
        Err("clock")
    ));
    assert_eq!(q.counts(), state);
    assert_eq!(q.withdraw(&items[0].binding).unwrap().len(), 16);
}

#[test]
fn reject_stale_callback_and_withdraw_all_siblings() {
    let (mut q, items, d) = start();
    let worker = digest("worker");
    let removed = q.withdraw(&items[2].binding).unwrap();
    assert_eq!(removed.len(), 16);
    assert_eq!(removed[0].physical, Some(4));
    assert!(removed[1..].iter().all(|r| r.physical.is_none()));
    assert!(q
        .observe(returned(&items[2], &d[2]), &worker, START + 4)
        .is_err());
    assert!(q.withdraw(&items[2].binding).is_err());
    let good = q
        .observe(returned(&items[3], &d[3]), &worker, START + 5)
        .unwrap();
    assert_eq!(good.next.unwrap().ticket, 12);
    assert!(q
        .observe(returned(&items[3], &d[3]), &worker, START + 6)
        .is_err());
    assert_eq!(q.counts().withdrawn, 16);
}

#[test]
fn no_release_from_partial_or_cross_session_result() {
    let (mut q, items, d) = start();
    let prior = q.counts();
    for k in 0..10 {
        let mut v = returned(&items[0], &d[0]);
        let Wire::Ok {
            epoch,
            generation,
            rust_dispatch,
            reuse,
            input_digest,
            ..
        } = &mut v.wire
        else {
            unreachable!()
        };
        match k {
            0 => v.binding = items[1].binding.clone(),
            1 => v.physical += 1,
            2 => v.challenge = d[1].challenge.clone(),
            3 => v.ticket += 1,
            4 => *generation += 1,
            5 => *rust_dispatch = false,
            6 => *reuse = true,
            7 => *input_digest = digest("other"),
            8 => *epoch += 1,
            _ => v.wire = Wire::Busy {},
        }
        assert!(q.observe(v, &digest("worker"), START + 3).is_err());
        assert_eq!(q.counts(), prior);
    }
    assert!(q
        .observe(
            returned(&items[0], &d[0]),
            &digest("other worker"),
            START + 4
        )
        .is_err());
    assert_eq!(q.counts(), prior);
}

#[test]
fn exact_queue_limit_and_expiration() {
    let c = context(Mode::Window);
    let many = (1..=129).map(|i| ticket(&c, i, 1, Lane::Index)).collect();
    assert!(matches!(
        Intake::open(c.clone(), START, many, START),
        Err("index_limit")
    ));
    let items = order(&c, false);
    assert!(matches!(
        Intake::open(c.clone(), START, items, START + 240_000 * MS),
        Err("timeout")
    ));
    let mut invalid = ticket(&c, 1, 1, Lane::Lookup);
    invalid.lane = Lane::Pair;
    assert!(matches!(
        Intake::open(c, START, vec![invalid], START),
        Err("role")
    ));
}

#[test]
fn strict_wire() {
    for bad in [
        r#"{"status":"busy","response":null}"#,
        r#"{"status":"busy","status":"ok"}"#,
        r#"{"status":"ok","epoch":true}"#,
        r#"{"status":"proposed"}"#,
    ] {
        assert!(serde_json::from_str::<Wire>(bad).is_err());
    }
}
