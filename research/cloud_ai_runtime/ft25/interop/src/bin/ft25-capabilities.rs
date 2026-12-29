//! Exercise only the semantic owner's published capability negotiation controls.
use ft25_interop::{check, sha, Contract, Reason, OPERATOR, REVISION, SCHEMA};
use serde_json::{json, Value};
use std::{env, fs};

const PIN: &str = "31ae00d81aebd25a9fff473e80e64f36ed1f77031dd7d3f344f375d0a98cf109";

fn apply(event: &str, profile: &mut Value, offer: &mut Value) {
    match event {
        "exact" => (),
        "offered_extra" | "required_extra_even_offered" => {
            offer["capabilities"]
                .as_array_mut()
                .unwrap()
                .push(json!("extra"));
            if event == "required_extra_even_offered" {
                profile["capabilities"] = offer["capabilities"].clone();
            }
        }
        "offered_gap" => {
            offer["capabilities"].as_array_mut().unwrap().pop();
        }
        "required_gap" => {
            profile["capabilities"].as_array_mut().unwrap().pop();
        }
        "duplicate_required" => {
            let copy = profile["capabilities"][0].clone();
            profile["capabilities"].as_array_mut().unwrap().push(copy);
        }
        "missing_id" => {
            profile.as_object_mut().unwrap().remove("correlation_id");
        }
        "invalid_id" => profile["correlation_id"] = Value::Null,
        "unknown_revision" => profile["evidence_revision"] = json!("unavailable"),
        "unknown_operator" => profile["operator"] = json!("unavailable"),
        "unknown_kind" => profile["kind"] = json!("unavailable"),
        _ => panic!("unrecognized vector"),
    }
}

fn main() {
    let mut paths = env::args_os().skip(1);
    let contract = Contract::read(&fs::read(paths.next().unwrap()).unwrap()).unwrap();
    let data = fs::read(paths.next().unwrap()).unwrap();
    assert!(paths.next().is_none() && sha(&data) == PIN);
    check(&data).unwrap();
    let golden: Value = serde_json::from_slice(&data).unwrap();
    assert_eq!(golden["schema"], "ft25-attempt/1");
    let cases = golden["v1"].as_object().unwrap();
    assert_eq!(cases.len(), 11);
    let mut additional = 0;
    for kind in ["direction", "issuer", "window"] {
        for (i, (name, want)) in cases.iter().enumerate() {
            let mut req = json!({"kind":kind,"capabilities":contract.required(kind).unwrap(),
                "schema":SCHEMA,"operator":OPERATOR,"evidence_revision":REVISION,
                "synthetic_only":true,"activation":false,"production":false,
                "correlation_id":format!("syn-ft25-{kind}-{i}")});
            let exact = serde_json::to_vec(&req).unwrap();
            let mut offer = req.clone();
            apply(name, &mut req, &mut offer);
            let need = serde_json::to_vec(&req).unwrap();
            let offered = serde_json::to_vec(&offer).unwrap();
            let actual = contract.negotiate(&need, &offered, &offered);
            let code = match actual {
                Err(reason) => json!(reason),
                Ok(agreement) => {
                    assert_eq!(
                        agreement.identity(),
                        &[sha(&need), sha(&offered), sha(&offered)]
                    );
                    json!("supported")
                }
            };
            assert_eq!(*want, code);
            if name == "offered_gap" {
                for (sender, receiver) in [(&offered, &exact), (&exact, &offered)] {
                    assert_eq!(
                        contract.negotiate(&need, sender, receiver).err(),
                        Some(Reason::UnsupportedCapability)
                    );
                    additional += 1;
                }
            }
        }
    }
    println!(
        "{}",
        json!({"golden":PIN, "v1_cases":{"direction":cases.len(),
        "issuer":cases.len(),"window":cases.len()},"independent_offer_gaps":additional})
    );
}
