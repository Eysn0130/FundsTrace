//! Synthetic protocol controls. These do not stand in for native model runs.
use super::*;
use ft25_runtime::authority::RUNTIME;
use ft_lab::scheduler::Scope;

fn group() -> [String; 3] {
    ["first".into(), "second".into(), "third".into()]
}

fn plan() -> Vec<String> {
    vec![digest(&json!(group()).to_string())]
}

fn owner(mode: Mode) -> Owner {
    let mut a = Owner {
        binding: Binding {
            scope: Scope {
                session: 2,
                epoch: 1,
                case: 4,
                revision: 6,
                edition: 7,
                canvas: 0,
                grant: 8,
            },
            purpose: Purpose::Knowledge,
            source: plan()[0].clone(),
            permission: String::new(),
            runtime: RUNTIME.to_owned(),
        },
        version: VERSION.to_owned(),
        boot: digest("process"),
        issuance: digest("issuance"),
        source_index: digest("index response"),
        source_scope: digest("index session"),
        issued: NS,
        expires: 301 * NS,
        worker: digest("worker"),
        model: weight(E).unwrap().to_owned(),
        role: "lookup".into(),
        supervisor: SUPERVISOR.into(),
        binary: digest("controller"),
    };
    a.binding.permission = a.permission(mode, &plan());
    a
}

fn bound(mode: Mode) -> (Session, Owner) {
    let a = owner(mode);
    let mut s = Session::new(a.binary.clone(), a.boot.clone(), mode).unwrap();
    s.bind(a.clone(), plan(), NS).unwrap();
    (s, a)
}

fn initiated(mode: Mode) -> (Session, Owner, Next) {
    let (mut s, a) = bound(mode);
    let n = s.start(&a, group(), 241 * NS, NS).unwrap();
    (s, a, n)
}

fn reply(a: &Owner, n: &Next) -> Exchange {
    let body = n.body.as_ref().unwrap();
    let native: serde_json::Value = serde_json::from_str(body).unwrap();
    let count = native["input"].as_array().unwrap().len();
    let rows = (0..count)
        .map(|i| {
            json!({
                "index":i,"object":"embedding","embedding":vec![1.0;1024],
            })
        })
        .collect::<Vec<_>>();
    let raw = json!({"object":"list","data":rows,"model":E,
        "usage":{"prompt_tokens":count,"total_tokens":count}})
    .to_string();
    Exchange {
        worker: a.worker.clone(),
        scope_digest: a.binding.scope.identity(),
        epoch: 1,
        status: "ok".into(),
        rust_dispatch: true,
        reuse: false,
        request: digest(body),
        input_digest: digest(body),
        response: digest(&raw),
        raw,
        input_counts: vec![1; count],
    }
}

fn done(mode: Mode) -> (Session, Owner, String) {
    let (mut s, a, mut n) = initiated(mode);
    let mut steps = 0;
    while n.body.is_some() {
        let response = reply(&a, &n);
        n = s.observe(&a, &n.ticket, &response, 2 * NS).unwrap();
        steps += 1;
    }
    assert_eq!(steps, if mode == Mode::Packed { 1 } else { 3 });
    (s, a, n.ticket)
}

#[test]
fn exact_equivalence_in_control_only() {
    let mut proofs = Vec::new();
    for mode in [Mode::Single, Mode::Packed] {
        let (mut s, a, t) = done(mode);
        let rows = s.release(&a, &t, 3 * NS).unwrap();
        assert_eq!(rows.len(), 3);
        for (i, r) in rows.iter().enumerate() {
            assert_eq!(r.ordinal, i);
            assert_eq!(r.tokens, 1);
            assert_eq!(r.input_sha256, digest(&group()[i]));
            assert_eq!(r.vector_sha256, digest(&json!(vec![1.0; 1024]).to_string()));
        }
        assert_eq!(s.release(&a, &t, 3 * NS), Err("stale_ticket"));
        proofs.push(rows);
    }
    assert_eq!(proofs[0], proofs[1]);
}

#[test]
fn cold_controller_cannot_bind_old_issuance() {
    let a = owner(Mode::Single);
    let mut s = Session::new(a.binary.clone(), digest("reopen"), Mode::Single).unwrap();
    assert_eq!(s.bind(a.clone(), plan(), NS), Err("scope"));
    let mut b = a.clone();
    b.boot = s.boot.clone();
    assert_eq!(s.bind(b.clone(), plan(), NS), Err("permission"));
    b.issuance = digest("replacement");
    b.binding.permission = b.permission(s.mode, &plan());
    s.bind(b, plan(), NS).unwrap();
}

#[test]
fn wait_cannot_buy_more_time() {
    let (mut s, a) = bound(Mode::Single);
    assert_eq!(
        s.start(&a, group(), 241 * NS + 1, NS).unwrap_err(),
        "deadline"
    );
    let (mut s, a, t) = done(Mode::Packed);
    assert_eq!(s.release(&a, &t, 241 * NS), Err("deadline"));
    assert_eq!(s.release(&a, &t, 3 * NS), Err("stale_owner"));
    let (mut s, a, t) = done(Mode::Single);
    assert_eq!(s.release(&a, &t, 2 * NS - 1), Err("deadline"));
}

#[test]
fn stale_completion_is_not_current() {
    let (mut s, a, n) = initiated(Mode::Single);
    s.cancel(&a, &n.ticket).unwrap();
    assert_eq!(s.bind(a.clone(), plan(), NS), Err("old_generation"));
    let mut b = a.clone();
    b.binding.scope.epoch += 1;
    b.binding.scope.grant += 1;
    b.issuance = digest("replacement");
    b.binding.permission = b.permission(s.mode, &plan());
    s.bind(b.clone(), plan(), NS).unwrap();
    let t = s.start(&b, group(), 5 * NS, NS).unwrap();
    assert_ne!(n.ticket, t.ticket);
    assert_eq!(
        s.observe(&a, &n.ticket, &reply(&a, &n), NS).unwrap_err(),
        "stale_ticket"
    );
    assert_eq!(s.cancel(&a, &n.ticket), Err("stale_ticket"));
    s.cancel(&b, &t.ticket).unwrap();
}

#[test]
fn no_partial_release_or_second_approval() {
    for count in 0..3 {
        let (mut s, a, mut n) = initiated(Mode::Single);
        for _ in 0..count {
            n = s.observe(&a, &n.ticket, &reply(&a, &n), NS).unwrap();
        }
        assert_eq!(s.release(&a, &n.ticket, NS), Err("incomplete"));
        assert_eq!(s.release(&a, &n.ticket, NS), Err("stale_owner"));
    }
    let (mut s, a, t) = done(Mode::Packed);
    s.withdraw(&a).unwrap();
    assert_eq!(s.release(&a, &t, 3 * NS), Err("stale_owner"));
}

#[test]
fn changed_owner_cannot_release_or_revert() {
    let fields: &[fn(&mut Owner)] = &[
        |v| v.binding.scope.session += 1,
        |v| v.binding.scope.epoch += 1,
        |v| v.binding.scope.case += 1,
        |v| v.binding.scope.revision += 1,
        |v| v.binding.scope.edition += 1,
        |v| v.binding.scope.canvas += 1,
        |v| v.binding.scope.grant += 1,
        |v| v.binding.source.clear(),
        |v| v.binding.permission.clear(),
        |v| v.binding.runtime.clear(),
        |v| v.issuance.clear(),
        |v| v.source_index.clear(),
        |v| v.source_scope.clear(),
        |v| v.role.clear(),
        |v| v.worker.clear(),
        |v| v.supervisor.clear(),
        |v| v.binary.clear(),
        |v| v.model.clear(),
        |v| v.boot.clear(),
        |v| v.version.clear(),
        |v| v.expires += 1,
        |v| v.issued -= 1,
    ];
    for f in fields {
        let (mut s, a, t) = done(Mode::Packed);
        let mut b = a.clone();
        f(&mut b);
        assert_eq!(s.release(&b, &t, 3 * NS), Err("binding_changed"));
        assert_eq!(s.release(&a, &t, 3 * NS), Err("stale_owner"));
    }
}

#[test]
fn no_reorder_replay_or_empty() {
    let (mut s, a) = bound(Mode::Packed);
    let mut g = group();
    g.swap(1, 2);
    assert_eq!(s.start(&a, g, 4 * NS, NS).unwrap_err(), "input_order");
    for banned in [" ".into(), "x".repeat(2040)] {
        let (mut s, a) = bound(Mode::Packed);
        let mut g = group();
        g[0] = banned;
        assert_eq!(s.start(&a, g, 4 * NS, NS).unwrap_err(), "input_size");
    }
    let (mut s, a, n) = initiated(Mode::Single);
    let e = reply(&a, &n);
    s.observe(&a, &n.ticket, &e, NS).unwrap();
    assert_eq!(s.observe(&a, &n.ticket, &e, NS).unwrap_err(), "dispatch");
    let (mut s, a, n) = initiated(Mode::Packed);
    let e = reply(&a, &n);
    s.observe(&a, &n.ticket, &e, NS).unwrap();
    assert_eq!(s.observe(&a, &n.ticket, &e, NS).unwrap_err(), "duplicate");
}

#[test]
fn exact_worker_and_request() {
    let fields: &[fn(&mut Exchange)] = &[
        |v| v.rust_dispatch = false,
        |v| v.reuse = true,
        |v| v.worker.clear(),
        |v| v.scope_digest.clear(),
        |v| v.epoch += 1,
        |v| v.status = "timeout".to_owned(),
        |v| v.input_digest.clear(),
        |v| v.request.clear(),
    ];
    for f in fields {
        let (mut s, a, n) = initiated(Mode::Packed);
        let mut e = reply(&a, &n);
        f(&mut e);
        assert_eq!(s.observe(&a, &n.ticket, &e, NS).unwrap_err(), "dispatch");
        assert_eq!(s.release(&a, &n.ticket, NS), Err("stale_owner"));
    }
}

#[test]
fn untrusted_counts_order_shape_and_schema() {
    type Mutation = fn(&mut serde_json::Value);
    let edits: &[(Mutation, &str)] = &[
        (|x| x["usage"]["total_tokens"] = json!(2), "usage"),
        (|x| x["usage"]["prompt_tokens"] = json!(2), "usage"),
        (|x| x["model"] = json!("other"), "usage"),
        (|x| x["data"][1]["index"] = json!(0), "row_order"),
        (|x| x["data"][1]["embedding"] = json!([1]), "vector_shape"),
        (
            |x| x["data"][2]["embedding"] = json!(vec![0; 1024]),
            "vector_shape",
        ),
        (
            |x| x["data"][0]["embedding"][5] = json!("1"),
            "vector_numbers",
        ),
        (|x| x["verified"] = json!(true), "native_schema"),
        (|x| x["data"][0]["grant"] = json!(3), "native_schema"),
    ];
    for (f, reason) in edits {
        let (mut s, a, n) = initiated(Mode::Packed);
        let mut e = reply(&a, &n);
        let mut v = serde_json::from_str(&e.raw).unwrap();
        f(&mut v);
        e.raw = v.to_string();
        e.response = digest(&e.raw);
        assert_eq!(s.observe(&a, &n.ticket, &e, NS).unwrap_err(), *reason);
    }
    for invalid in [vec![1, 0, 1], vec![1, 1], vec![1, 1, 2047]] {
        let (mut s, a, n) = initiated(Mode::Packed);
        let mut e = reply(&a, &n);
        e.input_counts = invalid;
        assert!(s.observe(&a, &n.ticket, &e, NS).is_err());
    }
}

#[test]
fn lexical_vector_bytes_and_digest() {
    let (mut s, a, n) = initiated(Mode::Packed);
    let mut e = reply(&a, &n);
    e.raw = e.raw.replacen("1.0,", "1.000,", 1);
    assert_eq!(s.observe(&a, &n.ticket, &e, NS).unwrap_err(), "body");
    let (mut s, a, n) = initiated(Mode::Packed);
    e.response = digest(&e.raw);
    s.observe(&a, &n.ticket, &e, NS).unwrap();
    let rows = s.release(&a, &n.ticket, NS).unwrap();
    assert_ne!(rows[0].vector_sha256, rows[1].vector_sha256);
}

#[test]
fn stale_or_cross_source_index() {
    let (_, mut a, n) = initiated(Mode::Packed);
    let mut e = reply(&a, &n);
    let mut scope = a.binding.scope.clone();
    assert_eq!(index_proof(&a, &scope, &group(), &e), Err("index_binding"));
    scope.session = 1;
    e.scope_digest = scope.identity();
    a.source_index = e.response.clone();
    a.source_scope = scope.identity();
    assert_eq!(index_proof(&a, &scope, &group(), &e).unwrap().len(), 3);
    let mut g = group();
    g.swap(0, 1);
    assert_eq!(index_proof(&a, &scope, &g, &e), Err("source"));
    let mut other = scope.clone();
    other.session = 3;
    e.scope_digest = other.identity();
    assert_eq!(index_proof(&a, &other, &group(), &e), Err("index_binding"));
    scope.revision += 1;
    assert_eq!(index_proof(&a, &scope, &group(), &e), Err("index_binding"));
}
