//! Encode occurrence keys only. The current temporary table still decides every duplicate.
use std::io::Write;

use pyo3::prelude::*;
use pyo3::types::{PyBytes, PyInt, PyString};

use crate::{declined, guarded};

fn hex64<'a>(value: &'a Bound<'_, PyAny>) -> PyResult<&'a str> {
    let Ok(text) = value.cast_exact::<PyString>() else { return declined() };
    if value.len()? != 64 {
        return declined();
    }
    let text = text.to_str()?;
    if !text.bytes().all(|b| matches!(b, b'0'..=b'9' | b'a'..=b'f')) {
        return declined();
    }
    Ok(text)
}

fn integer(value: &Bound<'_, PyAny>) -> PyResult<i64> {
    if !value.is_exact_instance_of::<PyInt>() {
        return declined();
    }
    value.extract::<i64>()
}

#[pyfunction]
fn ledger_occurrence_key<'py>(
    scope: &Bound<'py, PyAny>,
    position: &Bound<'py, PyAny>,
    flow_id: &Bound<'py, PyAny>,
    digest: &Bound<'py, PyAny>,
) -> PyResult<Bound<'py, PyBytes>> {
    guarded(|| {
        let py = scope.py();
        let scope = hex64(scope)?;
        let position = integer(position)?;
        let digest = hex64(digest)?;
        // Two digests, two signed integers and nine punctuation bytes. Null is distinct from zero.
        const MAX: usize = 2 * 64 + 2 * 20 + 9;
        let mut buf = [0u8; MAX];
        let mut out = &mut buf[..];
        write!(out, "[\"{scope}\",{position},")?;
        if flow_id.is_none() {
            out.write_all(b"null")?;
        } else {
            write!(out, "{}", integer(flow_id)?)?;
        }
        write!(out, ",\"{digest}\"]")?;
        let used = MAX - out.len();
        Ok(PyBytes::new(py, &buf[..used]))
    })
    .or_else(|_| declined())
}

pub(super) fn register(m: &Bound<'_, PyModule>) -> PyResult<()> {
    m.add_function(wrap_pyfunction!(ledger_occurrence_key, m)?)
}
