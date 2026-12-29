//! Side record only. Load domain guard names from the pinned public owner document.
use crate::{check, sha, Checked, Reason::*};
use serde::Deserialize;
use std::collections::{BTreeMap, BTreeSet};

pub const CONTRACT: &str = "1c943627a3d5b0b2245c2e944a20a059f2b95af41380a75bf7742210d91cb859";
pub const VECTORS: &str = "46248827e35775e2e543dbd12601dc91e907b3f13190e4c08a995d12ae01c8c6";
pub const SCHEMA: &str = "ft25-semantic/1";
pub const REVISION: &str = "synthetic-interchange-rule/1";
pub const OPERATOR: &str = "settled-transfer.1";

pub struct Contract(BTreeMap<String, BTreeSet<String>>);

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Profile {
    schema: String,
    evidence_revision: String,
    operator: String,
    correlation_id: String,
    kind: String,
    capabilities: Vec<String>,
    synthetic_only: bool,
    production: bool,
    activation: bool,
}

/// Constructible only by successful negotiation for a single synthetic attempt.
pub struct Agreement {
    pub(crate) header: String,
    pub(crate) correlation_id: String,
    pub(crate) kind: String,
    pub(crate) agreement: [String; 3],
}

impl Agreement {
    pub fn identity(&self) -> &[String; 3] {
        &self.agreement
    }
}

impl Contract {
    pub fn read(bytes: &[u8]) -> Checked<Self> {
        if sha(bytes) != CONTRACT {
            return Err(UnsupportedVersion);
        }
        let text = std::str::from_utf8(bytes).map_err(|_| Malformed)?;
        let list = text
            .split_once("The common capabilities are ")
            .ok_or(MissingConstraint)?
            .1;
        let common: BTreeSet<_> = list
            .split_once('.')
            .ok_or(MissingConstraint)?
            .0
            .split('`')
            .skip(1)
            .step_by(2)
            .map(str::to_owned)
            .collect();
        let mut kinds = BTreeMap::new();
        for row in text.lines().filter(|l| l.starts_with("| `")) {
            let cells: Vec<_> = row.split('|').map(str::trim).collect();
            if cells.len() != 6 {
                return Err(MissingConstraint);
            }
            let mut guards = common.clone();
            guards.extend(cells[3].split(", ").map(str::to_owned));
            kinds.insert(cells[1].trim_matches('`').to_owned(), guards);
        }
        if common.len() != 6 || kinds.len() != 3 {
            return Err(MissingConstraint);
        }
        Ok(Self(kinds))
    }

    pub fn required(&self, kind: &str) -> Checked<&BTreeSet<String>> {
        self.0.get(kind).ok_or(UnsupportedScope)
    }

    fn parse(&self, data: &[u8]) -> Checked<Profile> {
        check(data)?;
        let v: serde_json::Value = serde_json::from_slice(data).map_err(|_| Malformed)?;
        let obj = v.as_object().ok_or(Malformed)?;
        for k in [
            "schema",
            "evidence_revision",
            "operator",
            "correlation_id",
            "kind",
            "capabilities",
            "synthetic_only",
            "production",
            "activation",
        ] {
            if !obj.contains_key(k) {
                return Err(MissingConstraint);
            }
        }
        if obj.len() != 9 {
            return Err(UnsupportedScope);
        }
        for (key, expected) in [
            ("synthetic_only", true),
            ("production", false),
            ("activation", false),
        ] {
            if v[key].as_bool() != Some(expected) {
                return Err(UnsupportedScope);
            }
        }
        for (key, expected) in [
            ("schema", SCHEMA),
            ("operator", OPERATOR),
            ("evidence_revision", REVISION),
        ] {
            if v[key].as_str() != Some(expected) {
                return Err(UnsupportedVersion);
            }
        }
        if !v["kind"].is_string() || !v["correlation_id"].is_string() {
            return Err(UnsupportedScope);
        }
        let p: Profile = serde_json::from_value(v).map_err(|_| Malformed)?;
        if p.schema != SCHEMA || p.operator != OPERATOR || p.evidence_revision != REVISION {
            return Err(UnsupportedVersion);
        }
        if !p.synthetic_only || p.production || p.activation {
            return Err(UnsupportedScope);
        }
        let tail = p
            .correlation_id
            .strip_prefix("syn-ft25-")
            .ok_or(UnsupportedScope)?;
        if !(1..=32).contains(&tail.len())
            || !tail
                .bytes()
                .all(|b| b.is_ascii_lowercase() || b.is_ascii_digit() || b == b'-')
        {
            return Err(UnsupportedScope);
        }
        let caps: BTreeSet<_> = p.capabilities.iter().collect();
        if caps.len() != p.capabilities.len() || caps.iter().any(|s| s.is_empty()) {
            return Err(Malformed);
        }
        self.required(&p.kind)?;
        Ok(p)
    }

    pub fn negotiate(
        &self,
        request: &[u8],
        producer: &[u8],
        consumer: &[u8],
    ) -> Checked<Agreement> {
        let r = self.parse(request)?;
        let guards = self.required(&r.kind)?;
        if !guards.iter().all(|k| r.capabilities.contains(k)) {
            return Err(MissingConstraint);
        }
        if r.capabilities.len() != guards.len() {
            return Err(UnsupportedCapability);
        }
        for offer in [producer, consumer] {
            let p = self.parse(offer)?;
            if r.kind != p.kind || r.correlation_id != p.correlation_id {
                return Err(UnsupportedScope);
            }
            if !r.capabilities.iter().all(|k| p.capabilities.contains(k)) {
                return Err(UnsupportedCapability);
            }
        }
        Ok(Agreement {
            header: canonical_digest(request)?,
            correlation_id: r.correlation_id,
            kind: r.kind,
            agreement: [sha(request), sha(producer), sha(consumer)],
        })
    }
}

/// The peer uses UTF-8 compact JSON in key order, with a final newline.
/// Array positions, integer metadata and every string remain untouched.
pub fn canonical_digest(raw: &[u8]) -> Checked<String> {
    check(raw)?;
    let mut v: serde_json::Value = serde_json::from_slice(raw).map_err(|_| Malformed)?;
    if !v.is_object() {
        return Err(Malformed);
    }
    v.sort_all_objects();
    let mut packet = serde_json::to_vec(&v).map_err(|_| Malformed)?;
    packet.push(b'\n');
    Ok(sha(&packet))
}

pub(crate) fn registered(bytes: &[u8], kind: &str) -> Checked<()> {
    if canonical_digest(bytes)? != sha(bytes) {
        return Err(Stale);
    }
    let v: serde_json::Value = serde_json::from_slice(bytes).map_err(|_| Malformed)?;
    let o = v.as_object().ok_or(Malformed)?;
    let names = [
        "kind",
        "format",
        "edition",
        "institution",
        "documents",
        "ids",
        "manifest",
    ];
    if names.iter().any(|k| !o.contains_key(*k)) {
        return Err(MissingConstraint);
    }
    if o.len() != names.len() || v["kind"] != kind || v["format"] != "清算对账联" {
        return Err(UnsupportedScope);
    }
    if v["edition"].as_u64() != Some(1) {
        return Err(UnsupportedVersion);
    }
    if v["institution"]
        .as_str()
        .is_none_or(|x| x.trim().is_empty())
        || !v["manifest"].is_array()
        || !v["ids"].is_array()
        || !v["documents"].as_array().is_some_and(|docs| {
            !docs.is_empty()
                && docs
                    .iter()
                    .all(|x| x.as_str().is_some_and(|s| s.ends_with('\n')))
        })
    {
        return Err(MissingConstraint);
    }
    Ok(())
}

#[cfg(test)]
mod tests {
    use super::*;
    use serde_json::json;

    #[test]
    fn versions_and_capabilities_must_match_on_both_ends() {
        let c = Contract(BTreeMap::from([(
            "direction".into(),
            BTreeSet::from(["test".into()]),
        )]));
        let s = json!({"schema":SCHEMA,"operator":OPERATOR,"evidence_revision":REVISION,
        "correlation_id":"syn-ft25-control","kind":"direction","capabilities":["test"],
        "synthetic_only":true,"activation":false,"production":false});
        let base = s.to_string();
        let yes = base.as_bytes();
        let packet = r#"{"documents":["column\n"],"edition":1,"format":"清算对账联","ids":[],"institution":"LAB","kind":"direction","manifest":[]}
"#.as_bytes();
        let g = crate::sample::grant("direction", packet, yes);
        let l = crate::sample::live(&g, packet, yes);
        let b = crate::sample::budget();
        let mut owner = crate::Boundary::default();
        let ticket = owner.start(&c, yes, yes, yes, l, b).unwrap();
        owner.lookup(&ticket, l, br#"{"covered":true}"#).unwrap();
        assert_eq!(
            owner.start(&c, yes, yes, b"{}", l, b).err(),
            Some(MissingConstraint)
        );
        assert_eq!(
            owner.readback(
                &ticket,
                l,
                br#"{"covered":true}"#,
                Some(&sha(br#"{"covered":true}"#))
            ),
            Err(Stale)
        );
        assert!(c.negotiate(yes, yes, yes).is_ok());
        for (field, val, error) in [
            ("kind", json!("other"), UnsupportedScope),
            ("operator", json!("future"), UnsupportedVersion),
            ("schema", json!("old"), UnsupportedVersion),
            ("evidence_revision", json!("other"), UnsupportedVersion),
            ("production", json!(true), UnsupportedScope),
            ("activation", json!(true), UnsupportedScope),
            ("synthetic_only", json!(false), UnsupportedScope),
            ("extra", json!("unknown"), UnsupportedScope),
            ("correlation_id", json!("syn-ft25-"), UnsupportedScope),
            ("correlation_id", json!("syn-ft25-Upper"), UnsupportedScope),
            ("capabilities", json!(["test", "test"]), Malformed),
        ] {
            let mut bad = s.clone();
            bad[field] = val;
            let bytes = serde_json::to_vec(&bad).unwrap();
            assert_eq!(c.negotiate(&bytes, yes, yes).err(), Some(error));
            assert_eq!(c.negotiate(yes, &bytes, yes).err(), Some(error));
            assert_eq!(c.negotiate(yes, yes, &bytes).err(), Some(error));
        }
        let mut empty = s.clone();
        empty["capabilities"] = json!([]);
        let no = serde_json::to_vec(&empty).unwrap();
        assert_eq!(c.negotiate(&no, yes, yes).err(), Some(MissingConstraint));
        assert_eq!(
            c.negotiate(yes, yes, &no).err(),
            Some(UnsupportedCapability)
        );
        let mut ext = s;
        ext["capabilities"] = json!(["test", "other"]);
        let additional = serde_json::to_vec(&ext).unwrap();
        assert!(c.negotiate(yes, &additional, yes).is_ok());
        assert_eq!(
            c.negotiate(&additional, yes, &additional).err(),
            Some(UnsupportedCapability)
        );
        assert_eq!(
            c.negotiate(&additional, &additional, yes).err(),
            Some(UnsupportedCapability)
        );
        assert_eq!(Contract::read(b"unknown").err(), Some(UnsupportedVersion));
    }
}
