//! Run only the canonical owner's published synthetic interchange controls.
mod sample;
use ft25_interop::{check, sha, Boundary, Contract, Reason, VECTORS};
use sample::{budget, grant, live};
use serde::Deserialize;
use serde_json::{json, value::RawValue, Value};
use std::io::Read;
use std::{collections::BTreeSet, env, fs};

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Example<'a> {
    correlation_id: String,
    kind: String,
    changes: Vec<(usize, usize, usize, String, String)>,
    event: String,
    #[serde(borrow)]
    expect: &'a RawValue,
}

// This parser deliberately accepts only the pinned unquoted CSV controls.
fn packet(mut p: Value, e: &Example<'_>) -> Vec<u8> {
    assert_eq!(p["kind"], e.kind);
    assert_eq!(p["edition"], 1);
    for (doc, row, col, old, new) in &e.changes {
        let text = p["documents"][*doc].as_str().unwrap();
        assert!(text.ends_with('\n') && !text.contains(['"', '\r']));
        assert!(!new.contains([',', '"', '\n', '\r']));
        let mut rows: Vec<_> = text.split('\n').collect();
        let mut cells: Vec<_> = rows[row - 1].split(',').collect();
        assert!(cells[col - 1] == old);
        cells[col - 1] = new;
        let replacement = cells.join(",");
        rows[row - 1] = &replacement;
        p["documents"][*doc] = Value::String(rows.join("\n"));
    }
    p.sort_all_objects();
    let mut out = serde_json::to_vec(&p).unwrap();
    out.push(b'\n');
    out
}

// The control event, never the expected answer, chooses the state transition.
fn observe(
    c: &Contract,
    root: &Value,
    e: &Example<'_>,
    raw: &[u8],
    data: &[u8],
    digest: &str,
) -> Result<(), Reason> {
    let mut s = json!({"correlation_id":e.correlation_id,"kind":e.kind,
        "capabilities":c.required(&e.kind)?});
    for k in [
        "schema",
        "evidence_revision",
        "operator",
        "synthetic_only",
        "production",
        "activation",
    ] {
        s[k] = root[k].clone();
    }
    let event = e.event.as_str();
    let offered = serde_json::to_vec(&s).unwrap();
    let mut consumer = s.clone();
    match event {
        "unsupported_reader" => consumer["schema"] = json!("unknown"),
        "missing_capability" => {
            consumer["capabilities"].as_array_mut().unwrap().pop();
        }
        "missing_constraint" => {
            s.as_object_mut().unwrap().remove("operator");
        }
        "current"
        | "withdraw_before_release"
        | "change_revision"
        | "deadline_at_release"
        | "edition_expired"
        | "wrong_purpose" => (),
        _ => return Err(Reason::Malformed),
    }
    let request = serde_json::to_vec(&s).unwrap();
    let consumer = serde_json::to_vec(&consumer).unwrap();
    let mut g = grant(&e.kind, raw, &request);
    if event == "wrong_purpose" {
        g.binding.purpose = ft25_runtime::authority::Purpose::Pair;
    }
    let l = live(&g, raw, &request);
    let mut owner = Boundary::default();
    let b = budget();
    let ticket = owner.start(c, &request, &offered, &consumer, l, b)?;
    // Round-trip the owner's supplied opaque representation. This check
    // cannot establish the semantic correctness of any physical proof.
    owner.lookup(&ticket, l, data)?;
    owner.readback(&ticket, l, data, Some(digest))?;
    let mut changed = g.clone();
    let mut now = l;
    match event {
        "withdraw_before_release" => owner.withdraw(&g.binding)?,
        "change_revision" => {
            changed.binding.scope.revision += 1;
            now.grant = &changed;
        }
        "deadline_at_release" => now.monotonic_ns = b.limit,
        "edition_expired" => now.epoch_s = g.until,
        _ => (),
    }
    let returned = owner.release(&ticket, now, data)?;
    assert_eq!(returned.correlation_id, e.correlation_id);
    assert!(returned.evidence == data);
    assert!(owner.release(&ticket, now, data).is_err());
    Ok(())
}

fn main() {
    let files: Vec<_> = env::args_os().skip(1).collect();
    assert_eq!(
        files.len(),
        2,
        "contract and public synthetic vectors required"
    );
    let contract = Contract::read(&fs::read(&files[0]).unwrap()).unwrap();
    let bytes = fs::read(&files[1]).unwrap();
    assert!(sha(&bytes) == VECTORS, "unrecognized vector set");
    check(&bytes).unwrap();
    let root: Value = serde_json::from_slice(&bytes).unwrap();
    #[derive(Deserialize)]
    struct Records<'a> {
        #[serde(borrow)]
        examples: Vec<Example<'a>>,
    }
    let records: Records<'_> = serde_json::from_slice(&bytes).unwrap();
    assert_eq!(records.examples.len(), 18);
    let mut seen = BTreeSet::new();
    let mut receipts = Vec::new();
    let mut proofs = Vec::new();
    std::io::stdin()
        .take(4097)
        .read_to_end(&mut proofs)
        .unwrap();
    assert!(proofs.len() <= 4096);
    check(&proofs).unwrap();
    let digests: Vec<String> = serde_json::from_slice(&proofs).unwrap();
    assert_eq!(digests.len(), records.examples.len());
    for (e, digest) in records.examples.iter().zip(digests) {
        assert!(seen.insert(&e.correlation_id));
        let original = packet(root["packets"][&e.kind].clone(), e);
        // The adverse event happens to a valid reference. Never supply its
        // expected refusal as the evidence waiting to be released.
        let source = if e.event == "current" {
            e
        } else {
            assert!(e.changes.is_empty());
            records
                .examples
                .iter()
                .find(|x| x.kind == e.kind && x.event == "current" && x.changes.is_empty())
                .unwrap()
        };
        let data = source.expect.get().as_bytes();
        let response = observe(&contract, &root, e, &original, data, &digest);
        let expected: Value = serde_json::from_str(e.expect.get()).unwrap();
        let digest = if e.event == "current" {
            response.unwrap();
            Some(sha(e.expect.get().as_bytes()))
        } else {
            assert_eq!(expected["answer"], json!({"status":"withheld"}));
            assert_eq!(json!(response.unwrap_err()), expected["reason"]);
            None
        };
        let p: Value = serde_json::from_slice(&original).unwrap();
        let documents: Vec<_> = p["documents"]
            .as_array()
            .unwrap()
            .iter()
            .map(|v| sha(v.as_str().unwrap().as_bytes()))
            .collect();
        receipts.push(json!({"correlation_id":e.correlation_id,"kind":e.kind,
            "event":e.event,"source":sha(&original),"documents":documents,
            "delivered":response.is_ok(),"reason":response.err(),"evidence_sha256":digest}));
    }
    println!(
        "{}",
        json!({"schema":root["schema"],"evidence_revision":root["evidence_revision"],
       "operator":root["operator"],"synthetic_only":true,"production":false,"activation":false,
       "vectors":VECTORS,"checks":receipts,"adoptions":0})
    );
}
