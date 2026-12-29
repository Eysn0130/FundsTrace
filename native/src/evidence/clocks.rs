//! Work required before reading the three deferred columns of source_records.
//!
//! DuckDB has already parsed the query and the host checked its tree. Never
//! change the query, its columns or its binding. A plain read of already
//! populated columns needs no clocks. An exact list of BIGINT flow numbers
//! needs every support of those numbers. In all other cases read everything.
use pyo3::prelude::*;
use serde_json::Value;

fn simple_table(table: &Value) -> Option<&str> {
    if table["type"] != "BASE_TABLE"
        || !table["table_name"]
            .as_str()?
            .eq_ignore_ascii_case("source_records")
        || !table
            .get("column_name_alias")
            .is_none_or(|a| a.is_null() || a.as_array().is_some_and(Vec::is_empty))
    {
        return None;
    }
    match table.get("alias").and_then(Value::as_str) {
        Some(alias) if !alias.is_empty() => Some(alias),
        _ => Some("source_records"),
    }
}

fn column<'a>(item: &'a Value, alias: &str) -> Option<&'a str> {
    if item["class"] != "COLUMN_REF" {
        return None;
    }
    match item["column_names"].as_array()?.as_slice() {
        [name] => name.as_str().filter(|s| !s.eq_ignore_ascii_case(alias)),
        [base, name] if base.as_str()?.eq_ignore_ascii_case(alias) => name.as_str(),
        _ => None,
    }
}

fn inspect(node: &Value, alias: &str, clocks: &mut bool, tables: &mut usize) -> Option<()> {
    match node {
        Value::Object(fields) => {
            match node["type"].as_str() {
                Some("BASE_TABLE") => *tables += 1,
                Some("SUBQUERY" | "JOIN" | "CTE_NODE" | "SET_OPERATION_NODE") => return None,
                _ => {}
            }
            if node["alias"]
                .as_str()
                .is_some_and(|s| s.eq_ignore_ascii_case("flow_no"))
            {
                return None;
            }
            match node["class"].as_str() {
                Some("SUBQUERY") => return None,
                Some("STAR" | "POSITIONAL_REFERENCE") => *clocks = true,
                Some("COLUMN_REF") => {
                    // A table alias alone denotes a struct of the whole row.
                    let name = column(node, alias)?.to_ascii_lowercase();
                    if !matches!(
                        name.as_str(),
                        "source_id"
                            | "record_no"
                            | "flow_no"
                            | "file"
                            | "sheet"
                            | "src_row"
                            | "disposition"
                            | "reason_code"
                    ) {
                        *clocks = true;
                    }
                }
                _ => {}
            }
            for child in fields.values() {
                inspect(child, alias, clocks, tables)?;
            }
        }
        Value::Array(items) => {
            for child in items {
                inspect(child, alias, clocks, tables)?;
            }
        }
        _ => {}
    }
    Some(())
}

fn number(item: &Value) -> Option<i64> {
    if item["class"] == "CONSTANT" && item["literal"]["kind"] == "INTEGER" {
        let text = item["literal"]["text"].as_str()?;
        if text.bytes().all(|b| b.is_ascii_digit()) {
            return text.parse().ok();
        }
    }
    None
}

fn selected(node: &Value, alias: &str) -> Option<Vec<i64>> {
    let is_flow = |item| column(item, alias).is_some_and(|s| s.eq_ignore_ascii_case("flow_no"));
    match node["type"].as_str()? {
        "COMPARE_EQUAL" if is_flow(&node["left"]) => Some(vec![number(&node["right"])?]),
        "COMPARE_EQUAL" if is_flow(&node["right"]) => Some(vec![number(&node["left"])?]),
        "COMPARE_IN" => {
            let (key, values) = node["children"].as_array()?.split_first()?;
            if !is_flow(key) || values.is_empty() {
                return None;
            }
            values.iter().map(number).collect()
        }
        "CONJUNCTION_OR" | "CONJUNCTION_AND" => {
            // Superset for AND, exact union for OR. Do not discard any
            // operand that could independently ask for a different clock.
            let mut keys = Vec::new();
            for term in node["children"].as_array()? {
                keys.extend(selected(term, alias)?);
            }
            (!keys.is_empty()).then_some(keys)
        }
        _ => None,
    }
}

/// None requests the complete read. Empty means no deferred field occurs.
#[pyfunction]
pub(super) fn source_clocks(tree: &str) -> Option<Vec<i64>> {
    let root: Value = serde_json::from_str(tree).ok()?;
    let [statement] = root["statements"].as_array()?.as_slice() else {
        return None;
    };
    let query = &statement["node"];
    if query["type"] != "SELECT_NODE" || query["select_list"].as_array()?.is_empty() {
        return None;
    }
    let alias = simple_table(&query["from_table"])?;
    let (mut clocks, mut tables) = (false, 0);
    inspect(query, alias, &mut clocks, &mut tables)?;
    if tables != 1 {
        return None;
    }
    if !clocks {
        return Some(Vec::new());
    }
    let mut ids = selected(&query["where_clause"], alias)?;
    ids.sort_unstable();
    ids.dedup();
    Some(ids)
}

// Exact, single physical transaction clock in the registered wall-clock
// basis. The caller has parsed the registered timestamp and provides its
// canonical spelling. Every other declaration uses the full versioned reader.
#[derive(serde::Deserialize)]
#[serde(deny_unknown_fields)]
struct Evidence<'a> {
    policy: &'a str,
    ordinary_time_role: &'a str,
    #[serde(borrow)]
    values: [Cell<'a>; 1],
}

#[derive(serde::Deserialize)]
#[serde(deny_unknown_fields)]
struct Cell<'a> {
    role: &'a str,
    #[serde(rename = "column")]
    _column: String,
    column_index: u32,
    raw: &'a str,
    wall_clock: &'a str,
    #[serde(rename = "offset")]
    _offset: (),
    #[serde(rename = "utc")]
    _utc: (),
    basis: &'a str,
}

#[pyfunction]
pub(super) fn transaction_second(raw: &str, registered: &str) -> Option<u32> {
    if registered.len() != 19 || !registered.is_ascii() || registered.as_bytes()[10] != b' ' {
        return None;
    }
    let proof: Evidence = serde_json::from_str(raw).ok()?;
    let [item] = proof.values;
    if !matches!(
        proof.policy,
        "source-time-roles-v1" | "source-time-roles-v2"
    ) || proof.ordinary_time_role != "transaction"
        || item.role != "transaction"
        || item.basis != "source_wall_clock"
        || item.column_index == 0
        || item.raw != registered
        || item.wall_clock != registered
    {
        return None;
    }
    Some(item.column_index)
}
