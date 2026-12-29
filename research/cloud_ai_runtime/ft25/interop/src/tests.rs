//! Only synthetic callbacks. The signed-off public controls run separately.
use super::*;
use crate::sample::{budget, grant, live};
use ft_lab::scheduler::{D1, D3, Q};

const SOURCE:&[u8]=r#"{"documents":["column\n"],"edition":1,"format":"清算对账联","ids":[],"institution":"LAB","kind":"issuer","manifest":[]}
"#.as_bytes();
const QUERY: &[u8] = br#"{"transport":"synthetic"}"#;
const EVIDENCE:&[u8]=br#"{"unknown":null,"reference":"00001","minor":"900719925474099302","unit":"minor","CNY":"9007199254740993.02","USD":"0.03","joint":["0.00","0.03"],"rivals":[[0,2],[0,3]]}"#;

fn fixture(id: u64) -> Agreement {
    Agreement {
        header: canonical_digest(QUERY).unwrap(),
        kind: "issuer".into(),
        correlation_id: format!("syn-ft25-{id}"),
        agreement: std::array::from_fn(|_| sha(QUERY)),
    }
}

fn demo() -> Grant {
    grant("issuer", SOURCE, QUERY)
}
fn view(g: &Grant) -> Live<'_> {
    live(g, SOURCE, QUERY)
}
fn checked(g: &Grant) -> (Boundary, Ticket) {
    let mut host = Boundary::default();
    let l = view(g);
    let t = host.open(fixture(1), l, budget()).unwrap();
    host.lookup(&t, l, EVIDENCE).unwrap();
    host.readback(&t, l, EVIDENCE, Some(&sha(EVIDENCE)))
        .unwrap();
    (host, t)
}

#[test]
fn snapshots_and_exact_units_round_trip_once() {
    let g = demo();
    let (mut h, t) = checked(&g);
    assert!(h.release(&t, view(&g), EVIDENCE).unwrap().evidence == EVIDENCE);
    assert_eq!(h.release(&t, view(&g), EVIDENCE).err(), Some(Stale));
}

#[test]
fn reject_lossy_or_ambiguous_json_at_any_depth() {
    for bad in [
        r#"{"a":{"k":1,"\u006b":2}}"#,
        r#"{"v":1.23}"#,
        r#"[{"v":0e0}]"#,
        "18446744073709551616",
        "-9223372036854775809",
        "-0",
        "NaN",
        "Infinity",
        r#""\ud800""#,
    ] {
        assert_eq!(check(bad.as_bytes()), Err(Malformed));
    }
    assert_eq!(check(&[255]), Err(Malformed));
    check(br#"{"k":"1.00e0","nested":[-9223372036854775808,18446744073709551615]}"#).unwrap();
}

#[test]
fn changed_origin_cannot_resurrect_after_a_b_a() {
    let g = demo();
    for pos in 0..29 {
        let (mut h, t) = checked(&g);
        let mut b = g.clone();
        let other = sha(b"new");
        match pos {
            0 => b.binding.scope.session += 1,
            1 => b.binding.scope.case += 1,
            2 => b.binding.scope.canvas += 1,
            3 => b.binding.scope.grant += 1,
            4 => b.binding.scope.epoch += 1,
            5 => b.binding.scope.revision += 1,
            6 => b.binding.scope.edition += 1,
            7 => b.binding.permission = other,
            8 => b.binding.source = other,
            9 => b.binding.runtime = other,
            10 => b.binding.purpose = Purpose::Pair,
            11 => b.model = other,
            12 => b.role = Q.into(),
            13 => b.server = other,
            14 => b.executable = other,
            15 => b.worker_sha256 = other,
            16 => b.issued -= 1,
            17 => b.until += 1,
            18 => b.original_sha256 = other,
            19 => b.request_sha256 = other,
            20 => b.policy_sha256 = other,
            21 => b.worker_role = Q.into(),
            22 => b.header = other,
            23 => b.authority_version = "1.0".into(),
            24 => b.negotiation_sha256[0] = other,
            25 => b.negotiation_sha256[1] = other,
            26 => b.negotiation_sha256[2] = other,
            27 => b.phase = Phase::First,
            _ => b.kind = "window".into(),
        }
        assert_eq!(h.release(&t, view(&b), EVIDENCE).err(), Some(Stale));
        assert_eq!(h.release(&t, view(&g), EVIDENCE).err(), Some(Stale));
    }
}

#[test]
fn lookups_do_not_survive_failed_callbacks_or_withdrawal() {
    let g = demo();
    let l = view(&g);
    for why in [Cancelled, Revoked, Unverified, Stale] {
        let mut h = Boundary::default();
        let t = h.open(fixture(1), l, budget()).unwrap();
        h.lookup(&t, l, EVIDENCE).unwrap();
        match why {
            Cancelled => h.cancel(&t).unwrap(),
            Revoked => h.revoke(&t).unwrap(),
            Unverified => assert_eq!(h.readback(&t, l, EVIDENCE, None), Err(why)),
            _ => assert_eq!(h.readback(&t, l, b"{}", Some(&sha(EVIDENCE))), Err(why)),
        }
        assert_eq!(h.readback(&t, l, EVIDENCE, Some(&sha(EVIDENCE))), Err(why));
        assert_eq!(h.release(&t, l, EVIDENCE).err(), Some(why));
    }
}

#[test]
fn epoch_rebind_and_cold_reopen_reject_callbacks() {
    let mut a = demo();
    let (mut h, old) = checked(&a);
    let mut b = a.clone();
    b.binding.scope.epoch += 1;
    b.binding.scope.case += 1;
    let middle = h.open(fixture(2), view(&b), budget()).unwrap();
    assert_eq!(h.cancel(&old), Err(Stale));
    h.lookup(&middle, view(&b), EVIDENCE).unwrap();
    h.reopen();
    assert_eq!(h.release(&middle, view(&b), EVIDENCE).err(), Some(Stale));
    assert_eq!(h.open(fixture(3), view(&a), budget()).err(), Some(Stale));
    a.binding.scope.epoch += 2;
    assert_eq!(h.open(fixture(1), view(&a), budget()).err(), Some(Stale));
    let fresh = h.open(fixture(4), view(&a), budget()).unwrap();
    assert_eq!(h.revoke(&middle), Err(Stale));
    h.lookup(&fresh, view(&a), EVIDENCE).unwrap();
    let (mut another, _) = checked(&demo());
    assert_eq!(another.cancel(&old), Err(Stale));
}

#[test]
fn exclusive_budget_and_expiry_are_independent() {
    let g = demo();
    for cause in [Expired, Timeout, Stale] {
        let (mut h, t) = checked(&g);
        let mut now = view(&g);
        match cause {
            Expired => now.epoch_s = g.until,
            Timeout => now.monotonic_ns = budget().limit,
            _ => now.original = b"changed",
        }
        assert_eq!(h.release(&t, now, EVIDENCE).err(), Some(cause));
        assert_eq!(h.release(&t, view(&g), EVIDENCE).err(), Some(cause));
    }
    let mut h = Boundary::default();
    let t = h.open(fixture(1), view(&g), budget()).unwrap();
    let old = t;
    let t = h.retry(&old, view(&g), budget().limit - 1).unwrap();
    assert_eq!(h.lookup(&old, view(&g), EVIDENCE), Err(Stale));
    assert_eq!(h.cancel(&old), Err(Stale));
    assert_eq!(h.retry(&t, view(&g), budget().limit).err(), Some(Timeout));
    assert_eq!(h.lookup(&t, view(&g), EVIDENCE), Err(Timeout));
}

#[test]
fn roles_and_tighter_stage_budgets() {
    for (role, phase, cap) in [
        (Q, Phase::Blind, 360),
        (D1, Phase::First, 180),
        (D3, Phase::First, 180),
        (Q, Phase::Evidence, 1800),
        (Q, Phase::Final, 1800),
    ] {
        let mut g = demo();
        g.binding.purpose = Purpose::Pair;
        g.phase = phase;
        g.role = role.into();
        g.model = weight(role).unwrap().into();
        let mut clock = budget();
        clock.limit = clock.begin + cap * NS;
        assert_eq!(clock.validate(phase, NS), Ok(()));
        assert_eq!(
            Boundary::default().open(fixture(1), view(&g), clock).err(),
            Some(UnsupportedScope)
        );
        clock.limit += 1;
        assert_eq!(
            clock.validate(phase, NS),
            Err(if cap == 1800 {
                UnsupportedScope
            } else {
                Timeout
            })
        );
    }
    let mut g = demo();
    g.authority_version = "1.0".into();
    assert_eq!(
        Boundary::default()
            .open(fixture(1), view(&g), budget())
            .err(),
        Some(UnsupportedScope)
    );
}

#[test]
fn stale_header_missing_fields_and_zero_hashes() {
    let mut g = demo();
    g.header = sha(b"old");
    assert_eq!(
        Boundary::default()
            .open(fixture(1), view(&g), budget())
            .err(),
        Some(Stale)
    );
    g = demo();
    g.policy_sha256 = "0".repeat(64);
    assert_eq!(
        Boundary::default()
            .open(fixture(1), view(&g), budget())
            .err(),
        Some(MissingConstraint)
    );
    assert_eq!(
        profile::registered(b"{}\n", "issuer"),
        Err(MissingConstraint)
    );
    assert_eq!(profile::registered(SOURCE, "window"), Err(UnsupportedScope));
    assert_eq!(
        profile::registered(&SOURCE[..SOURCE.len() - 1], "issuer"),
        Err(Stale)
    );
}

#[test]
fn cold_reopen_restores_only_rejections() {
    let mut g = demo();
    let (mut h, ticket) = checked(&g);
    let before = h.checkpoint().unwrap();
    h.revoke(&ticket).unwrap();
    // Persisted markers already deny reuse even before receiving a clean close.
    assert_eq!(h.checkpoint().unwrap(), before);
    drop(h);

    let seal = sha(&before);
    let mut h = Boundary::after_restart(&before, &seal).unwrap();
    assert_eq!(h.release(&ticket, view(&g), EVIDENCE).err(), Some(Stale));
    assert_eq!(h.open(fixture(2), view(&g), budget()).err(), Some(Stale));
    g.binding.scope.epoch += 1;
    g.binding.scope.grant += 1;
    assert_eq!(h.open(fixture(1), view(&g), budget()).err(), Some(Stale));
    let next = h.open(fixture(3), view(&g), budget()).unwrap();
    assert_eq!(h.release(&next, view(&g), EVIDENCE).err(), Some(Unverified));
    let latest = h.checkpoint().unwrap();
    assert_eq!(
        Boundary::after_restart(&before, &sha(&latest)).err(),
        Some(Stale)
    );
    assert_eq!(Boundary::after_restart(&latest, &seal).err(), Some(Stale));
    assert_eq!(Boundary::after_restart(b"", &sha(b"")).err(), Some(Stale));
    let s = std::str::from_utf8(&latest).unwrap();
    assert!(!s.contains("syn-ft25-") && !s.contains(&sha(EVIDENCE)));
    assert!(!s.contains(&g.header) && !s.contains(&g.worker_sha256));
    assert!(!s.contains(&g.original_sha256) && !s.contains(&g.policy_sha256));
    for (bytes, why) in [
        ("[1,[],{}]", MissingConstraint),
        ("[2,[],{}]", UnsupportedVersion),
        ("[1]", Malformed),
        ("[1,[\"invalid\"],{\"1\":1}]", MissingConstraint),
    ] {
        assert_eq!(
            Boundary::after_restart(bytes.as_bytes(), &sha(bytes.as_bytes())).err(),
            Some(why)
        );
    }
}

#[test]
fn retry_callbacks_do_not_escape_to_a_new_attempt() {
    let g = demo();
    let l = view(&g);
    let mut h = Boundary::default();
    let old = h.open(fixture(1), l, budget()).unwrap();
    let t = h.retry(&old, l, budget().limit).unwrap();
    assert_eq!(h.revoke(&old), Err(Stale));
    assert_eq!(
        h.readback(&old, l, EVIDENCE, Some(&sha(EVIDENCE))),
        Err(Stale)
    );
    h.lookup(&t, l, EVIDENCE).unwrap();
    assert_eq!(h.retry(&t, l, budget().limit).err(), Some(Stale));
    assert_eq!(
        h.readback(&t, l, EVIDENCE, Some(&sha(EVIDENCE))),
        Err(Stale)
    );
}

#[test]
fn successful_retry_and_late_old_delivery() {
    let g = demo();
    let mut h = Boundary::default();
    let l = view(&g);
    let old = h.open(fixture(1), l, budget()).unwrap();
    let new = h.retry(&old, l, budget().limit - NS).unwrap();
    h.lookup(&new, l, EVIDENCE).unwrap();
    h.readback(&new, l, EVIDENCE, Some(&sha(EVIDENCE))).unwrap();
    assert_eq!(h.release(&old, l, EVIDENCE).err(), Some(Stale));
    assert_eq!(h.release(&new, l, EVIDENCE).unwrap().evidence, EVIDENCE);
}

#[test]
fn changed_offer_or_invalid_rebind_fails_closed() {
    let mut g = demo();
    let (mut h, t) = checked(&g);
    let next = fixture(2);
    assert_eq!(next.identity(), &g.negotiation_sha256);
    g.binding.scope.epoch += 1;
    g.negotiation_sha256[1] = sha(b"incompatible");
    assert_eq!(h.open(next, view(&g), budget()).err(), Some(Stale));
    assert_eq!(h.release(&t, view(&demo()), EVIDENCE).err(), Some(Stale));
}

#[test]
fn issuer_withdrawal_survives_ticket_rotation() {
    let g = demo();
    let mut h = Boundary::default();
    let l = view(&g);
    let t = h.open(fixture(1), l, budget()).unwrap();
    let next = h.retry(&t, l, budget().limit).unwrap();
    h.lookup(&next, l, EVIDENCE).unwrap();
    let mut other = g.binding.clone();
    other.scope.epoch += 1;
    assert_eq!(h.withdraw(&other), Err(Stale));
    h.withdraw(&g.binding).unwrap();
    assert_eq!(
        h.readback(&next, l, EVIDENCE, Some(&sha(EVIDENCE))),
        Err(Revoked)
    );
    assert_eq!(h.release(&next, l, EVIDENCE).err(), Some(Revoked));
}

#[test]
fn missing_evidence_never_mints_a_reference() {
    let g = demo();
    for (payload, reason) in [
        ("{}", MissingConstraint),
        (" {  } ", MissingConstraint),
        ("[1]", Malformed),
        ("null", Malformed),
    ] {
        let mut owner = Boundary::default();
        let ticket = owner.open(fixture(1), view(&g), budget()).unwrap();
        assert_eq!(
            owner.lookup(&ticket, view(&g), payload.as_bytes()),
            Err(reason)
        );
        assert_eq!(owner.lookup(&ticket, view(&g), EVIDENCE), Err(reason));
        assert_eq!(
            owner.release(&ticket, view(&g), EVIDENCE).err(),
            Some(reason)
        );
    }
}
