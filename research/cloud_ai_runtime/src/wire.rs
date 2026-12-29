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
        Lane::Review | Lane::Chat => chat(&x, lane == Lane::Review),
    }
}

const TOOL: &str = "mcp__fundstrace__read_source_witness";

fn catalog() -> Value {
    json!([{"type":"function","function":{"name":TOOL,
       "description":"Read original synthetic source page R1. Return its exact source facts.",
       "parameters":{"type":"object","properties":{"page":{"type":"string","enum":["R1"]}},
       "required":["page"],"additionalProperties":false}}}])
}

fn schema_ok(schema: &Value, withdrawn: bool) -> bool {
    let options = &schema["properties"]["choice"]["enum"];
    if options.as_array().is_none_or(|v| {
        v.len() < 2
            || !v.iter().all(nonempty)
            || v.iter().collect::<std::collections::HashSet<_>>().len() != v.len()
    }) {
        return false;
    }
    let choice = json!({"type":"string","enum":options});
    if withdrawn {
        schema
            == &json!({"type":"object","properties":{"choice":choice,
            "confidence":{"type":"number","minimum":0,"maximum":1},
            "citation":{"type":"string","enum":["R1"]},"receipt":{"type":"string"}},
            "required":["choice","confidence","citation","receipt"],"additionalProperties":false})
    } else {
        schema
            == &json!({"type":"object","properties":{"choice":choice},
            "required":["choice"],"additionalProperties":false})
    }
}

// Message grammar is checked here before admission. The host compares the
// entire transcript and verifies the actual page and active authority again.
fn transcript(messages: &[Value], allow_tools: bool) -> bool {
    let mut ids = std::collections::HashSet::new();
    let mut iter = messages.iter();
    while let Some(user) = iter.next() {
        if user["role"] != "user" || !fields(user, 2) || !nonempty(&user["content"]) {
            return false;
        }
        let Some(mut reply) = iter.next() else {
            return true;
        };
        if let Some(calls) = reply.get("tool_calls") {
            let Some(result) = iter.next() else {
                return false;
            };
            if !allow_tools
                || reply["role"] != "assistant"
                || !fields(reply, 3)
                || reply.get("content") != Some(&Value::Null)
                || calls.as_array().is_none_or(|a| a.len() != 1)
                || !fields(&calls[0], 3)
                || !nonempty(&calls[0]["id"])
                || !ids.insert(&calls[0]["id"])
                || calls[0]["type"] != "function"
                || !fields(&calls[0]["function"], 2)
                || calls[0]["function"]["name"] != TOOL
                || calls[0]["function"]["arguments"] != r#"{"page":"R1"}"#
                || result["role"] != "tool"
                || !fields(result, 3)
                || result["tool_call_id"] != calls[0]["id"]
                || !nonempty(&result["content"])
            {
                return false;
            }
            let Some(text) = iter.next() else { return true };
            reply = text;
        }
        if reply["role"] != "assistant" || !fields(reply, 2) || !nonempty(&reply["content"]) {
            return false;
        }
    }
    false
}

fn chat(x: &Value, review: bool) -> bool {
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
    let declared = m.contains_key("tools");
    let withdrawn = review && !declared && messages.len() == 3 && messages[2]["role"] == "tool";
    if declared {
        if x["parallel_tool_calls"] != false
            || x["tools"] != catalog()
            || m.contains_key("json_schema")
        {
            return false;
        }
    } else if m.contains_key("parallel_tool_calls") {
        return false;
    }
    if let Some(schema) = m.get("json_schema") {
        if !review || (!withdrawn && messages.len() != 1) || !schema_ok(schema, withdrawn) {
            return false;
        }
    } else if withdrawn {
        return false;
    }
    if !transcript(messages, declared || withdrawn) {
        return false;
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
    #[test]
    fn complete_evidence_history_only() {
        let user = json!({"role":"user","content":"full request"});
        let action = json!({"role":"assistant","content":null,"tool_calls":[{"id":"one","type":"function",
                 "function":{"name":TOOL,"arguments":r#"{"page":"R1"}"#}}]});
        let tool = json!({"role":"tool","content":"exact source","tool_call_id":"one"});
        let text = json!({"role":"assistant","content":"answer"});
        let mut x = json!({"messages":[user,action,tool,text,user],"cache_prompt":false,
          "model":Q,"max_tokens":256,"stream":true,"store":false,"seed":20261122,
          "stream_options":{"include_usage":true},"temperature":0,"tools":catalog(),
          "parallel_tool_calls":false,"chat_template_kwargs":{"enable_thinking":false}});
        assert!(valid(Lane::Chat, &x.to_string()));
        for messages in [
            json!([user, user]),
            json!([user, text]),
            json!([tool]),
            json!([text, user]),
            json!([user, action]),
            json!([user, action, tool, action, tool]),
            json!([user, action, tool, text, user, action, tool]),
        ] {
            let mut bad = x.clone();
            bad["messages"] = messages;
            assert!(!valid(Lane::Chat, &bad.to_string()));
        }
        x["messages"] = json!([user, action, tool]);
        assert!(valid(Lane::Chat, &x.to_string()));
        for path in [
            "/messages/1/content",
            "/messages/2/tool_call_id",
            "/messages/1/tool_calls/0/function/arguments",
            "/tools/0/function/parameters/required/0",
        ] {
            let mut bad = x.clone();
            *bad.pointer_mut(path).unwrap() = json!("extra");
            assert!(!valid(Lane::Chat, &bad.to_string()));
        }
        x.as_object_mut().unwrap().remove("tools");
        x.as_object_mut().unwrap().remove("parallel_tool_calls");
        assert!(!valid(Lane::Chat, &x.to_string()));
        assert!(!valid(Lane::Review, &x.to_string()));
        x["json_schema"] = json!({"type":"object","properties":{"choice":{"type":"string","enum":["A","B"]},
          "confidence":{"type":"number","minimum":0,"maximum":1},
          "citation":{"type":"string","enum":["R1"]},"receipt":{"type":"string"}},
          "required":["choice","confidence","citation","receipt"],"additionalProperties":false});
        assert!(valid(Lane::Review, &x.to_string()));
        assert!(!valid(Lane::Chat, &x.to_string()));
        x["json_schema"]["additionalProperties"] = json!(true);
        assert!(!valid(Lane::Review, &x.to_string()));
    }
}
