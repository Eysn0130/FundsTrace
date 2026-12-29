use ft25_runtime::{
    authority::{Binding, Purpose, NS, RUNTIME},
    vectors::{Kind, Lookup, Query, Store, Verified},
    Checked,
};
use ft_lab::{
    attestation::weight,
    scheduler::{digest, Scope, E},
};
use serde_json::json;

const T: u64 = 2 * NS;
const REQUEST: &str = r#"{"model":"qwen3-embedding-06b","input":["reference"]}"#;
const CHANGE: &str = r#"{"model":"qwen3-embedding-06b","input":["changed"]}"#;

fn binding() -> Binding {
    Binding {
        scope: Scope {
            session: 3,
            epoch: 1,
            case: 4,
            revision: 5,
            edition: 1,
            canvas: 2,
            grant: 7,
        },
        source: digest("verified corpus"),
        permission: digest("retrieve"),
        runtime: RUNTIME.into(),
        purpose: Purpose::Knowledge,
    }
}

fn query(b: &Binding) -> Query<'_> {
    Query {
        binding: b,
        kind: Kind::Source,
        model: weight(E).unwrap(),
        request: REQUEST,
        deadline: T + NS,
    }
}

fn vectors() -> String {
    json!([vec![0.113125; 1024]]).to_string()
}

fn insert(
    s: &mut Store,
    b: &Binding,
    ticket: u64,
    raw: &str,
    counts: &[usize],
    usage: usize,
) -> Checked<()> {
    s.accept(
        Verified {
            binding: b,
            ticket,
            request_sha256: &digest(REQUEST),
            vector_sha256: &digest(raw),
            vectors: raw,
            input_counts: counts,
            usage,
        },
        T + 2,
    )
}

fn miss(s: &mut Store, b: &Binding) -> u64 {
    match s.lookup(query(b), T).unwrap() {
        Lookup::Miss(i) => i,
        _ => panic!("unexpected hit"),
    }
}

fn setup() -> (Store, Binding) {
    let b = binding();
    let mut s = Store::default();
    s.bind(b.clone()).unwrap();
    let ticket = miss(&mut s, &b);
    insert(&mut s, &b, ticket, &vectors(), &[3], 3).unwrap();
    (s, b)
}

#[test]
fn exact_bytes_bounded_and_pressure_flush() {
    let (mut s, b) = setup();
    let Lookup::Hit(row) = s.lookup(query(&b), T + 3).unwrap() else {
        panic!()
    };
    assert_eq!(row.vectors, vectors());
    assert_eq!(row.proof, digest(&vectors()));
    assert_eq!(s.bytes(), vectors().len());
    s.pressure();
    assert_eq!(s.bytes(), 0);
    miss(&mut s, &b);
}

#[test]
fn source_session_grant_edition_and_revision_are_independent() {
    for n in 0..8 {
        let (mut s, b) = setup();
        let mut foreign = b.clone();
        match n {
            0 => foreign.scope.case += 1,
            1 => foreign.scope.session += 1,
            2 => foreign.source = digest("new edition"),
            3 => foreign.permission = digest("revoked"),
            4 => foreign.scope.edition += 1,
            5 => foreign.scope.grant += 1,
            6 => foreign.scope.revision += 1,
            7 => foreign.scope.canvas += 1,
            _ => unreachable!(),
        }
        assert!(s.lookup(query(&foreign), T + 3).is_err());
        foreign.scope.epoch += 1;
        s.bind(foreign.clone()).unwrap();
        if n != 1 {
            assert_eq!(s.bytes(), 0);
        }
        miss(&mut s, &foreign);
    }
}

#[test]
fn revoke_prevents_stale_store_and_cold_reentry() {
    let (mut s, b) = setup();
    s.pressure();
    let id = miss(&mut s, &b);
    s.revoke(&b).unwrap();
    assert!(insert(&mut s, &b, id, &vectors(), &[1], 1).is_err());
    assert!(s.bind(b.clone()).is_err());
    let mut fresh = b.clone();
    fresh.scope.epoch += 1;
    s.bind(fresh.clone()).unwrap();
    assert!(insert(&mut s, &fresh, id, &vectors(), &[1], 1).is_err());
    miss(&mut s, &fresh);
}

#[test]
fn answer_text_shape_and_truncation_are_not_embeddings() {
    let mut s = Store::default();
    let b = binding();
    s.bind(b.clone()).unwrap();
    for raw in [
        r#"{"choice":"verdict"}"#,
        r#"[{"data":[1]}]"#,
        "[]",
        "[[1,2,3]]",
        &json!([vec![0; 1024]]).to_string(),
    ] {
        let id = miss(&mut s, &b);
        assert!(insert(&mut s, &b, id, raw, &[3], 3).is_err());
    }
    for (counts, usage) in [
        (vec![3], 2),
        (vec![2049], 2049),
        (vec![1, 1], 2),
        (vec![0], 0),
    ] {
        let id = miss(&mut s, &b);
        assert!(insert(&mut s, &b, id, &vectors(), &counts, usage).is_err());
    }
    assert_eq!(s.bytes(), 0);
}

#[test]
fn request_kind_and_expiry_miss() {
    for i in 0..3 {
        let (mut s, b) = setup();
        let mut q = query(&b);
        let mut now = T + 3;
        match i {
            0 => q.request = CHANGE,
            1 => q.kind = Kind::Query,
            _ => {
                now += 300 * NS;
                q.deadline = now + NS;
            }
        }
        assert!(matches!(s.lookup(q, now), Ok(Lookup::Miss(_))));
    }
}

#[test]
fn model_swap_and_duplicate_json_are_refused() {
    for i in 0..3 {
        let (mut s, b) = setup();
        let mut q = query(&b);
        match i {
            0 => q.model = weight("d1-2b").unwrap(),
            1 => {
                q.request = r#"{"model":"qwen3-embedding-06b","input":["x"],"input":["reference"]}"#
            }
            _ => q.deadline = T,
        }
        assert!(s.lookup(q, T + 8).is_err());
    }
}
