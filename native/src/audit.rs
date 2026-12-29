//! Keep the revision protocol byte-identical. Work one page at a time, in
//! SQL order. These are the exact sorted keys of Python's canonical JSON.
use pyo3::exceptions::{PyMemoryError, PyValueError};
use pyo3::prelude::*;
use pyo3::types::PyBytes;
use serde::Serialize;

type EndpointRow = (i64, String, String, String, String, String, String, String);

#[derive(Serialize)]
struct Endpoint {
    card_state: String,
    endpoint_account: String,
    endpoint_card: String,
    entity_id: String,
    flow_id: i64,
    reason: String,
    role: String,
    state: String,
}

type EventRow = (String, Option<String>, String, String, Option<String>);
#[derive(Serialize)]
struct Member {
    event_id: Option<String>,
    flow_id: String,
    #[serde(skip_serializing_if = "Option::is_none")]
    pending_group: Option<Option<String>>,
    reason: String,
    status: String,
}

fn page<T: Serialize>(rows: impl Iterator<Item = T>) -> PyResult<Vec<u8>> {
    let mut buf = Vec::new();
    buf.try_reserve(64 * 1024)
        .map_err(|_| PyMemoryError::new_err("revision page"))?;
    for value in rows {
        if !buf.is_empty() {
            buf.push(b',');
        }
        serde_json::to_writer(&mut buf, &value)
            .map_err(|_| PyValueError::new_err("invalid revision row"))?;
    }
    Ok(buf)
}

#[pyfunction]
fn endpoint_bytes(py: Python<'_>, rows: Vec<EndpointRow>) -> PyResult<Bound<'_, PyBytes>> {
    let data = py.detach(move || {
        page(rows.into_iter().map(
            |(
                flow_id,
                role,
                entity_id,
                state,
                reason,
                endpoint_account,
                endpoint_card,
                card_state,
            )| Endpoint {
                card_state,
                endpoint_account,
                endpoint_card,
                entity_id,
                flow_id,
                reason,
                role,
                state,
            },
        ))
    })?;
    Ok(PyBytes::new(py, &data))
}

#[pyfunction]
fn membership_bytes(
    py: Python<'_>,
    rows: Vec<EventRow>,
    pending: bool,
) -> PyResult<Bound<'_, PyBytes>> {
    let data = py.detach(move || {
        page(
            rows.into_iter()
                .map(|(flow_id, event_id, status, reason, group)| Member {
                    event_id,
                    flow_id,
                    pending_group: pending.then_some(group),
                    reason,
                    status,
                }),
        )
    })?;
    Ok(PyBytes::new(py, &data))
}

/// Negative lookups only. A collision always consults the full key on disk.
/// A fixed 2 MiB bitmap makes the first write to a flow role independent
/// of database size and avoids millions of known misses in the private index.
#[pyclass(module = "app._native")]
struct Presence {
    bits: Vec<u64>,
}
#[pymethods]
impl Presence {
    #[new]
    fn new() -> Self {
        Self {
            bits: vec![0; 1 << 18],
        }
    }

    fn marked(&self, id: i64, role: &str) -> bool {
        let (word, mask) = self.position(id, role);
        self.bits[word] & mask != 0
    }

    fn mark(&mut self, keys: Vec<(i64, String)>) {
        for (id, role) in keys {
            let (word, mask) = self.position(id, &role);
            self.bits[word] |= mask;
        }
    }
}
impl Presence {
    fn position(&self, id: i64, role: &str) -> (usize, u64) {
        let lane = match role {
            "payer" => 0,
            "payee" => 1,
            "self" => 2,
            _ => 3,
        };
        let bit = ((id as usize) & 0x3fffff) * 4 + lane;
        (bit >> 6, 1 << (bit & 63))
    }
}
pub(super) fn register(m: &Bound<'_, PyModule>) -> PyResult<()> {
    m.add_class::<Presence>()?;
    m.add_function(wrap_pyfunction!(endpoint_bytes, m)?)?;
    m.add_function(wrap_pyfunction!(membership_bytes, m)?)?;
    Ok(())
}
