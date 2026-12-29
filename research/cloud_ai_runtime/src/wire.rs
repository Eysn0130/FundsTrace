//! Structural admission before a foreground job can preempt another request.
//! Native budget, aliases and tool authority are independently checked at use.
//! Validation never serializes the request sent to either first judge.
use crate::scheduler::{Lane, E, Q};
use serde::de::{self, Deserialize, Deserializer, MapAccess, SeqAccess, Visitor};
use serde_json::{json, Value};
use std::fmt;

struct Unique(Value);
struct Read;
impl<'de> Deserialize<'de> for Unique {
    fn deserialize<D: Deserializer<'de>>(d: D) -> Result<Self, D::Error> {
        d.deserialize_any(Read)
    }
}
impl<'de> Visitor<'de> for Read {
    type Value = Unique;
    fn expecting(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        f.write_str("finite JSON with unique keys")
    }
    fn visit_unit<A>(self) -> Result<Unique, A> {
        Ok(Unique(Value::Null))
    }
    fn visit_bool<A>(self, b: bool) -> Result<Unique, A> {
        Ok(Unique(b.into()))
    }
    fn visit_u64<A>(self, n: u64) -> Result<Unique, A> {
        Ok(Unique(n.into()))
    }
    fn visit_i64<A>(self, n: i64) -> Result<Unique, A> {
        Ok(Unique(n.into()))
    }
    fn visit_f64<A: de::Error>(self, n: f64) -> Result<Unique, A> {
        if !n.is_finite() {
            return Err(A::custom("number"));
        }
        Ok(Unique(n.into()))
    }
    fn visit_str<A>(self, s: &str) -> Result<Unique, A> {
        Ok(Unique(s.into()))
    }
    fn visit_seq<A: SeqAccess<'de>>(self, mut seq: A) -> Result<Unique, A::Error> {
        let mut out = Vec::new();
        while let Some(Unique(x)) = seq.next_element()? {
            out.push(x);
        }
        Ok(Unique(Value::Array(out)))
    }
    fn visit_map<A: MapAccess<'de>>(self, mut map: A) -> Result<Unique, A::Error> {
        let mut out = serde_json::Map::new();
        while let Some((k, Unique(v))) = map.next_entry()? {
            if out.insert(k, v).is_some() {
                return Err(de::Error::custom("duplicate key"));
            }
        }
        Ok(Unique(Value::Object(out)))
    }
}
fn fields(x: &Value, n: usize) -> bool {
    x.as_object().is_some_and(|m| m.len() == n)
}
fn nonempty(x: &Value) -> bool {
    x.as_str().is_some_and(|s| !s.is_empty())
}

pub fn valid(lane: Lane, body: &str) -> bool {
    let Ok(Unique(x)) = serde_json::from_str(body) else {
        return false;
    };
    match lane {
        Lane::Pair => {
            let q = &x["questions"]["choice"];
            fields(&x, 2)
                && nonempty(&x["state"])
                && fields(&x["questions"], 1)
                && fields(q, 3)
                && q["type"] == "choice"
                && nonempty(&q["instructions"])
                && q["criteria"].as_object().is_some_and(|m| {
                    m.len() >= 2 && m.iter().all(|(k, v)| !k.is_empty() && v.is_string())
                })
        }
        Lane::Index | Lane::Lookup => {
            fields(&x, 2)
                && x["model"] == E
                && x["input"]
                    .as_array()
                    .is_some_and(|a| (1..=2048).contains(&a.len()) && a.iter().all(nonempty))
        }
        Lane::Review | Lane::Chat => chat(&x),
    }
}

fn chat(x: &Value) -> bool {
    let Some(m) = x.as_object() else { return false };
    let Some(messages) = x["messages"].as_array() else {
        return false;
    };
    if messages.is_empty()
        || !m.keys().all(|k| {
            matches!(
                k.as_str(),
                "model"
                    | "messages"
                    | "stream"
                    | "stream_options"
                    | "store"
                    | "temperature"
                    | "seed"
                    | "cache_prompt"
                    | "chat_template_kwargs"
                    | "max_tokens"
                    | "tools"
                    | "parallel_tool_calls"
                    | "json_schema"
            )
        })
    {
        return false;
    }
    // Only the host-validated single witness tool is supported in this lab.
    let tool = "mcp__fundstrace__read_source_witness";
    if let Some(tools) = m.get("tools") {
        if x["parallel_tool_calls"] != false
            || tools.as_array().is_none_or(|a| a.len() != 1)
            || tools[0]["type"] != "function"
            || tools[0]["function"]["name"] != tool
            || !tools[0]["function"]["parameters"].is_object()
        {
            return false;
        }
    } else if m.contains_key("parallel_tool_calls") {
        return false;
    }
    if m.get("json_schema").is_some_and(|v| !v.is_object()) {
        return false;
    }
    for (i, msg) in messages.iter().enumerate() {
        match msg["role"].as_str() {
            Some("user") => {
                if !fields(msg, 2) || !nonempty(&msg["content"]) {
                    return false;
                }
            }
            Some("assistant") if msg.get("tool_calls").is_some() => {
                let calls = &msg["tool_calls"];
                if !fields(msg, 3)
                    || !msg["content"].is_null()
                    || calls.as_array().is_none_or(|a| a.len() != 1)
                    || !nonempty(&calls[0]["id"])
                    || calls[0]["type"] != "function"
                    || calls[0]["function"]["name"] != tool
                    || calls[0]["function"]["arguments"] != "{\"page\":\"R1\"}"
                    || i + 2 != messages.len()
                    || messages[i + 1]["role"] != "tool"
                    || messages[i + 1]["tool_call_id"] != calls[0]["id"]
                {
                    return false;
                }
            }
            Some("assistant") => {
                if !fields(msg, 2) || !nonempty(&msg["content"]) {
                    return false;
                }
            }
            Some("tool") => {
                if !fields(msg, 3)
                    || !nonempty(&msg["content"])
                    || i == 0
                    || messages[i - 1].get("tool_calls").is_none()
                {
                    return false;
                }
            }
            _ => return false,
        }
    }
    x["model"] == Q
        && x["stream"] == true
        && x["store"] == false
        && x["cache_prompt"] == false
        && x["seed"] == 20261122
        && x["temperature"].as_f64() == Some(0.0)
        && x["max_tokens"]
            .as_u64()
            .is_some_and(|n| (1..=7680).contains(&n))
        && x["stream_options"] == json!({"include_usage":true})
        && x["chat_template_kwargs"] == json!({"enable_thinking":false})
}
#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn refuse_ambiguous_or_foreign_foreground_input() {
        let body = json!({"input":["synthetic"],"model":E}).to_string();
        assert!(valid(Lane::Lookup, &body));
        assert!(!valid(Lane::Chat, &body));
        assert!(!valid(Lane::Index, &body.replace("synthetic", "")));
        assert!(!valid(Lane::Lookup, &body.replace("{", "{\"input\":[], ")));
        assert!(!valid(Lane::Pair, "null"));
        assert!(!valid(Lane::Chat, "{}"));
        assert!(!valid(Lane::Review, "[false,true,null,-2,1.5]"));
    }
    #[test]
    fn refuse_unknown_stream_and_cache_policy() {
        let x = json!({"messages":[{"role":"user","content":"synthetic"}],"cache_prompt":false,
          "model":Q,"max_tokens":256,"stream":true,"store":false,"seed":20261122,
          "stream_options":{"include_usage":true},"temperature":0,
          "chat_template_kwargs":{"enable_thinking":false}});
        assert!(valid(Lane::Chat, &x.to_string()));
        for (key, value) in [
            ("cache_prompt", json!(true)),
            ("tools", json!([])),
            ("seed", json!(true)),
            ("max_tokens", json!(7681)),
            ("slot_id", json!(0)),
            ("model", json!(E)),
        ] {
            let mut y = x.clone();
            y[key] = value;
            assert!(!valid(Lane::Chat, &y.to_string()));
        }
    }
}
