//! A response can establish vector bytes and usage only. Preserve the exact
//! serialized row for independent comparison. Do not persist payloads.
use ft25_runtime::{require, Checked};
use ft_lab::scheduler::{digest, E};
use serde::{Deserialize, Serialize};
use serde_json::value::RawValue;

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Row<'a> {
    object: String,
    index: usize,
    #[serde(borrow)]
    embedding: &'a RawValue,
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Usage {
    prompt_tokens: u32,
    total_tokens: u32,
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Response<'a> {
    object: String,
    model: String,
    #[serde(borrow)]
    data: Vec<Row<'a>>,
    usage: Usage,
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Exchange {
    pub worker: String,
    pub scope_digest: String,
    pub epoch: u64,
    pub status: String,
    pub rust_dispatch: bool,
    pub reuse: bool,
    pub request: String,
    pub input_digest: String,
    pub response: String,
    pub input_counts: Vec<u16>,
    pub raw: String,
}

#[derive(Clone, Debug, Eq, PartialEq, Serialize)]
pub struct Proof {
    pub ordinal: usize,
    pub input_sha256: String,
    pub vector_sha256: String,
    pub tokens: u16,
}

pub fn rows(exchange: &Exchange, offset: usize, inputs: &[String]) -> Checked<Vec<Proof>> {
    let counts = &exchange.input_counts;
    require(
        exchange.raw.len() <= 256 * 1024
            && digest(&exchange.raw) == exchange.response
            && !inputs.is_empty()
            && inputs.len() <= 3
            && counts.len() == inputs.len()
            && counts.iter().all(|&x| x > 0),
        "body",
    )?;
    let resp: Response<'_> = serde_json::from_str(&exchange.raw).map_err(|_| "native_schema")?;
    let tokens: u32 = counts.iter().copied().map(u32::from).sum();
    require(
        resp.model == E
            && resp.object == "list"
            && resp.data.len() == inputs.len()
            && tokens <= 2048
            && resp.usage.total_tokens == tokens
            && resp.usage.prompt_tokens == tokens,
        "usage",
    )?;
    resp.data
        .into_iter()
        .enumerate()
        .map(|(i, row)| {
            require(row.object == "embedding" && row.index == i, "row_order")?;
            let text = row.embedding.get();
            let data: Vec<f64> = serde_json::from_str(text).map_err(|_| "vector_numbers")?;
            let norm: f64 = data.iter().map(|x| x * x).sum();
            require(
                data.len() == 1024 && norm.is_finite() && norm > 0.0,
                "vector_shape",
            )?;
            Ok(Proof {
                ordinal: offset + i,
                input_sha256: inputs[i].clone(),
                vector_sha256: digest(text),
                tokens: counts[i],
            })
        })
        .collect()
}
