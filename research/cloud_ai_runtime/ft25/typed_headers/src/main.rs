//! Check only the published typed header cases against the unedited M42 contract.
use ft25_interop::{check, sha, Contract, OPERATOR, REVISION, SCHEMA};
use serde_json::{json, Value};
use std::{env, fs};

const PIN: &str = "2d9d2ae9158dd390da1f581baaaa542b6c51c05d53447055c234e1096d58f7e5";

fn main() {
    let mut args = env::args_os().skip(1);
    let contract = Contract::read(&fs::read(args.next().unwrap()).unwrap()).unwrap();
    let bytes = fs::read(args.next().unwrap()).unwrap();
    assert!(args.next().is_none() && bytes.len() == 492 && sha(&bytes) == PIN);
    check(&bytes).unwrap();
    let examples: Value = serde_json::from_slice(&bytes).unwrap();
    assert_eq!(examples["schema"], "ft25-attempt/1");
    assert_eq!(examples["production"], false);
    assert_eq!(examples["activation"], false);
    assert_eq!(examples["synthetic_only"], true);
    let rule = &examples["correlation_id"];
    let bad = rule["invalid"].as_array().unwrap();
    let mut totals = [0; 3];
    for kind in ["direction", "issuer", "window"] {
        let input = json!({
            "kind":kind,"correlation_id":format!("syn-ft25-{kind}-control"),
            "capabilities":contract.required(kind).unwrap(),
            "schema":SCHEMA,"operator":OPERATOR,"evidence_revision":REVISION,
            "synthetic_only":true,"production":false,"activation":false
        });
        let ok = serde_json::to_vec(&input).unwrap();
        assert!(contract.negotiate(&ok, &ok, &ok).is_ok());
        for item in bad.iter().map(Some).chain(std::iter::once(None)) {
            let mut altered = input.clone();
            let expected = match item {
                Some(value) => {
                    altered["correlation_id"] = value.clone();
                    &rule["present"]
                }
                None => {
                    altered.as_object_mut().unwrap().remove("correlation_id");
                    &rule["absent"]
                }
            };
            let wrong = serde_json::to_vec(&altered).unwrap();
            for (position, total) in totals.iter_mut().enumerate() {
                let mut offers = [&ok; 3];
                offers[position] = &wrong;
                let failure = contract
                    .negotiate(offers[0], offers[1], offers[2])
                    .err()
                    .expect("unexpected release");
                assert_eq!(&json!(failure), expected);
                *total += 1;
            }
        }
    }
    assert_eq!(totals, [33, 33, 33]);
    println!(
        "{}",
        json!({"public_vectors":PIN,"positive":3,"required":totals[0],
        "sender":totals[1],"receiver":totals[2],"measured_financial_write":null})
    );
}
