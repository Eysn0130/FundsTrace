//! Cross-check the pinned adapter's observed bytes against its token
//! budget and terminal. The original strict JSON and Harness parsers still
//! run before and after this check. No incremental text is released.
use super::Callback;
use ft25_runtime::{digest_valid, require, Checked};
use ft_lab::scheduler::{digest, Q};
use serde_json::{json, Value};

use serde::de::{self, Deserialize, Deserializer, MapAccess, SeqAccess, Visitor};
use std::{collections::HashSet, fmt};

/// serde_json::Value keeps just the last repeated field. Check each
/// object first, including objects in arrays and escaped field names.
/// Preserve the original bytes for the typed reader and its digest.
pub fn unique_fields(raw: &[u8]) -> Checked<()> {
    serde_json::from_slice::<Fields>(raw)
        .map(|_| ())
        .map_err(|_| "fields")
}

struct Fields;
impl<'de> Deserialize<'de> for Fields {
    fn deserialize<D: Deserializer<'de>>(d: D) -> Result<Self, D::Error> {
        d.deserialize_any(Self)
    }
}
impl<'de> Visitor<'de> for Fields {
    type Value = Self;
    fn expecting(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        f.write_str("unambiguous JSON")
    }
    fn visit_unit<E>(self) -> Result<Self, E> {
        Ok(self)
    }
    fn visit_bool<E>(self, _: bool) -> Result<Self, E> {
        Ok(self)
    }
    fn visit_u64<E>(self, _: u64) -> Result<Self, E> {
        Ok(self)
    }
    fn visit_i64<E>(self, _: i64) -> Result<Self, E> {
        Ok(self)
    }
    fn visit_f64<E: de::Error>(self, x: f64) -> Result<Self, E> {
        if x.is_finite() {
            Ok(self)
        } else {
            Err(E::custom("nonfinite"))
        }
    }
    fn visit_str<E>(self, _: &str) -> Result<Self, E> {
        Ok(self)
    }
    fn visit_seq<A: SeqAccess<'de>>(self, mut seq: A) -> Result<Self, A::Error> {
        while seq.next_element::<Self>()?.is_some() {}
        Ok(self)
    }
    fn visit_map<M: MapAccess<'de>>(self, mut m: M) -> Result<Self, M::Error> {
        let mut seen = HashSet::new();
        while let Some(k) = m.next_key::<String>()? {
            if !seen.insert(k) {
                return Err(de::Error::custom("duplicate field"));
            }
            m.next_value::<Self>()?;
        }
        Ok(self)
    }
}

fn allowed(object: &Value, names: &[&str]) -> bool {
    object
        .as_object()
        .is_some_and(|m| m.keys().all(|k| names.contains(&k.as_str())))
}

fn number(x: &Value) -> Checked<u64> {
    x.as_u64().ok_or("count")
}

fn tokens(r: &Callback, window: u64) -> Checked<()> {
    let b = &r.budget;
    let u = &r.usage;
    let n = number(&u["prompt_tokens"])?;
    let k = number(&u["completion_tokens"])?;
    require(
        b["window"] == window
            && b["reserved"] == 256
            && b["prompt_sha256"].as_str().is_some_and(digest_valid)
            && (1..=window - 4352).contains(&number(&b["estimate"])?)
            && (1..=window - 768).contains(&number(&b["material"])?)
            && (1..=window - 256).contains(&n)
            && number(&b["rendered"])? == n
            && (1..=256).contains(&k)
            && number(&u["total_tokens"])? == n + k
            && number(&u["prompt_tokens_details"]["cached_tokens"])? == 0,
        "usage",
    )
}

fn stable(field: &Value, id: &mut Option<String>) -> Checked<()> {
    let text = field.as_str().filter(|s| !s.is_empty()).ok_or("id")?;
    require(id.as_deref().is_none_or(|old| old == text), "id")?;
    *id = Some(text.to_owned());
    Ok(())
}

#[derive(Default)]
struct Stream {
    model: bool,
    terminal: bool,
    usage: bool,
    done: bool,
    stream_id: Option<String>,
    text: String,
    call: Option<String>,
    name: String,
    args: String,
}

impl Stream {
    fn chunk(&mut self, part: &Value, usage: &Value, tool: bool) -> Checked<()> {
        if let Some(name) = part.get("model") {
            require(name == Q, "model")?;
            self.model = true;
        }
        if let Some(id) = part.get("id") {
            stable(id, &mut self.stream_id)?;
        }
        if !part["usage"].is_null() {
            require(!self.usage && &part["usage"] == usage, "accounting")?;
            self.usage = true;
        }
        let choices = part["choices"].as_array().ok_or("choices")?;
        if choices.is_empty() {
            return require(self.terminal && self.usage, "unframed");
        }
        require(
            !self.terminal && choices.len() == 1 && choices[0]["index"] == 0,
            "choices",
        )?;
        let chunk = &choices[0];
        let delta = &chunk["delta"];
        require(
            allowed(
                delta,
                &["content", "role", "tool_calls", "reasoning_content"],
            ) && delta.get("role").is_none_or(|r| r == "assistant")
                && (delta["reasoning_content"].is_null() || delta["reasoning_content"] == ""),
            "delta",
        )?;
        if !delta["content"].is_null() {
            self.text
                .push_str(delta["content"].as_str().ok_or("content")?);
        }
        if let Some(calls) = delta.get("tool_calls") {
            let fields = calls.as_array().ok_or("tool")?;
            require(tool && fields.len() == 1 && fields[0]["index"] == 0, "tool")?;
            let item = &fields[0];
            require(
                allowed(item, &["id", "type", "function", "index"])
                    && item.get("type").is_none_or(|v| v == "function"),
                "tool",
            )?;
            if let Some(id) = item.get("id") {
                stable(id, &mut self.call)?;
            }
            let f = &item["function"];
            require(allowed(f, &["name", "arguments"]), "tool")?;
            if let Some(val) = f.get("name") {
                self.name.push_str(val.as_str().ok_or("name")?);
            }
            if let Some(val) = f.get("arguments") {
                self.args.push_str(val.as_str().ok_or("args")?);
            }
        }
        if !chunk["finish_reason"].is_null() {
            require(
                chunk["finish_reason"] == if tool { "tool_calls" } else { "stop" },
                "termination",
            )?;
            self.terminal = true;
        }
        Ok(())
    }

    fn seal(self, tool: bool, trim: bool) -> Checked<String> {
        require(
            self.model && self.done && self.terminal && self.usage,
            "incomplete",
        )?;
        if !tool {
            let answer = if trim {
                self.text.trim()
            } else {
                self.text.as_str()
            };
            require(!answer.trim().is_empty() && self.call.is_none(), "answer")?;
            return Ok(digest(answer));
        }
        require(
            self.text.trim().is_empty() && self.name == "mcp__fundstrace__read_source_witness",
            "mixed",
        )?;
        let id = self.call.ok_or("missing_call")?;
        unique_fields(self.args.as_bytes())?;
        let args: Value = serde_json::from_str(&self.args).map_err(|_| "args")?;
        require(args == json!({"page":"R1"}), "args")?;
        Ok(digest(
            &json!({"id":id,"type":"function","function":{
            "name":self.name,"arguments":args.to_string()}})
            .to_string(),
        ))
    }
}

pub fn validate(r: &Callback, tool: bool) -> Checked<String> {
    terminal(r, tool, 16384)
}

/// The separate chat caller preserves leading and trailing whitespace.
/// It has its own admission and transcript checks.
/// This read-only parser grants no profile, dispatch or cache permission.
pub fn chat_terminal(r: &Callback, tool: bool) -> Checked<String> {
    terminal(r, tool, 32768)
}

fn terminal(r: &Callback, tool: bool, window: u64) -> Checked<String> {
    tokens(r, window)?;
    let mut stream = Stream::default();
    for line in r.raw.lines() {
        if line.is_empty() || line == ":" {
            continue;
        }
        require(!stream.done, "trailing")?;
        let data = line.strip_prefix("data:").ok_or("sse")?.trim();
        if data == "[DONE]" {
            stream.done = true;
            continue;
        }
        unique_fields(data.as_bytes())?;
        let value: Value = serde_json::from_str(data).map_err(|_| "chunk")?;
        stream.chunk(&value, &r.usage, tool)?;
    }
    stream.seal(tool, window == 16384)
}
