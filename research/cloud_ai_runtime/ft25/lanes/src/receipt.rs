//! Validate the original b12548 wire bytes. No decision or threshold here.
use crate::{Leg, Offer};
use ft25_runtime::{require, Checked};
use ft_lab::scheduler::{digest, D1, D3};
use serde::{
    de::{self, MapAccess, Visitor},
    Deserialize, Deserializer,
};
use serde_json::Value;
use std::collections::BTreeMap;
use std::fmt;

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Usage {
    input_tokens: u64,
    output_tokens: u64,
}

struct Unique(BTreeMap<String, f64>);
impl<'de> Deserialize<'de> for Unique {
    fn deserialize<D: Deserializer<'de>>(deserializer: D) -> Result<Self, D::Error> {
        struct Keys;
        impl<'de> Visitor<'de> for Keys {
            type Value = Unique;
            fn expecting(&self, f: &mut fmt::Formatter) -> fmt::Result {
                f.write_str("one probability per rival")
            }
            fn visit_map<A: MapAccess<'de>>(self, mut map: A) -> Result<Unique, A::Error> {
                let mut p = BTreeMap::new();
                while let Some((name, value)) = map.next_entry::<String, f64>()? {
                    if !(0.0..=1.0).contains(&value) || p.insert(name, value).is_some() {
                        return Err(de::Error::custom("probability"));
                    }
                }
                Ok(Unique(p))
            }
        }
        deserializer.deserialize_map(Keys)
    }
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Choice {
    r#type: String,
    choice: String,
    probabilities: Unique,
    confidence: f64,
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Answers {
    choice: Choice,
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Native {
    model: String,
    usage: Usage,
    answers: Answers,
}

pub(crate) fn validate(leg: &Leg, offer: &Offer) -> Checked<()> {
    let r = &leg.result;
    let raw = r["raw"].as_str().ok_or("reply")?;
    let start = r["start_ns"].as_u64().ok_or("start")?;
    let end = r["end_ns"].as_u64().ok_or("end")?;
    require(
        r["response"] == digest(raw)
            && r["bytes"] == offer.body.len()
            && leg.ticket.sent_ns <= start
            && start < end
            && end <= leg.received_ns,
        "receipt",
    )?;
    let native: Native = serde_json::from_str(raw).map_err(|_| "response")?;
    let role = if leg.ticket.slot == 0 { D1 } else { D3 };
    let a = native.answers.choice;
    let p = a.probabilities.0;
    require(
        native.model == role
            && native.usage.output_tokens == 0
            && (1..=8192).contains(&native.usage.input_tokens)
            && a.r#type == "choice"
            && (0.0..=1.0).contains(&a.confidence),
        "judge",
    )?;
    let x: Value = serde_json::from_str(&offer.body).map_err(|_| "request")?;
    let options = x["questions"]["choice"]["criteria"]
        .as_object()
        .ok_or("choices")?;
    require(
        p.len() == options.len() && p.len() > 1 && (p.values().sum::<f64>() - 1.0).abs() < 1e-6,
        "rivals",
    )?;
    let mut best = ("", -1.0);
    for k in options.keys() {
        let v = *p.get(k).ok_or("rivals")?;
        if v > best.1 {
            best = (k, v);
        }
    }
    let confidence = if role == D1 {
        best.1
    } else {
        let sum = p
            .values()
            .filter(|v| **v > 0.0)
            .map(|v| v * v.ln())
            .sum::<f64>();
        1.0 + sum / (p.len() as f64).ln()
    };
    require(
        a.choice == best.0 && (a.confidence - confidence).abs() < 1e-6,
        "confidence_contract",
    )
}
