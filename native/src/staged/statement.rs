//! Compact, untagged JSON for statement evidence and its digest inputs.
//! Use the same escaping as the existing staging codec. Only exact built-in
//! types participate. Subclasses, other key types, non-UTF8 strings and
//! other numbers must preserve Python's own conversions and exceptions.
use super::{declined, guarded, utf8, Text};
use pyo3::prelude::*;
use pyo3::types::{PyBool, PyBytes, PyDict, PyInt, PyList, PyString, PyTuple};

fn collection<'py>(
    out: &mut Text,
    items: impl Iterator<Item = Bound<'py, PyAny>>,
    sorted: bool,
    depth: usize,
) -> PyResult<()> {
    out.put(b"[")?;
    for (n, item) in items.enumerate() {
        if n > 0 {
            out.put(b",")?;
        }
        encode(out, &item, sorted, depth + 1)?;
    }
    out.put(b"]")
}

fn field(
    out: &mut Text,
    n: usize,
    key: &str,
    value: &Bound<'_, PyAny>,
    sorted: bool,
    depth: usize,
) -> PyResult<()> {
    if n > 0 {
        out.put(b",")?;
    }
    out.string(key)?;
    out.put(b":")?;
    encode(out, value, sorted, depth + 1)
}

fn object(out: &mut Text, values: &Bound<'_, PyDict>, sorted: bool, depth: usize) -> PyResult<()> {
    out.put(b"{")?;
    if sorted && values.len() > 1 {
        // Hold the keys and values while sorting borrowed UTF-8, whose
        // lexicographic order is the same as Python's Unicode ordering.
        let mut entries = Vec::new();
        entries
            .try_reserve_exact(values.len())
            .or_else(|_| declined())?;
        for (key, value) in values.iter() {
            let Ok(key) = key.cast_into_exact::<PyString>() else {
                return declined();
            };
            entries.push((key, value));
        }
        let mut order = Vec::new();
        order
            .try_reserve_exact(entries.len())
            .or_else(|_| declined())?;
        for (key, value) in &entries {
            order.push((utf8(key)?, value));
        }
        order.sort_unstable_by_key(|(key, _)| *key);
        for (n, (key, item)) in order.into_iter().enumerate() {
            field(out, n, key, item, sorted, depth)?;
        }
    } else {
        for (n, (key, value)) in values.iter().enumerate() {
            let Ok(key) = key.cast_exact::<PyString>() else {
                return declined();
            };
            field(out, n, utf8(key)?, &value, sorted, depth)?;
        }
    }
    out.put(b"}")
}

fn encode(out: &mut Text, value: &Bound<'_, PyAny>, sorted: bool, depth: usize) -> PyResult<()> {
    if depth > 24 || out.0.len() > 8 * 1024 * 1024 {
        return declined();
    }
    if let Ok(text) = value.cast_exact::<PyString>() {
        out.string(utf8(text)?)
    } else if value.is_none() {
        out.put(b"null")
    } else if let Ok(flag) = value.cast_exact::<PyBool>() {
        out.put(if flag.is_true() { b"true" } else { b"false" })
    } else if value.is_exact_instance_of::<PyInt>() {
        let Ok(integer) = value.extract::<i64>() else {
            return declined();
        };
        out.integer(integer)
    } else if let Ok(values) = value.cast_exact::<PyDict>() {
        object(out, values, sorted, depth)
    } else if let Ok(values) = value.cast_exact::<PyList>() {
        collection(out, values.iter(), sorted, depth)
    } else if let Ok(values) = value.cast_exact::<PyTuple>() {
        collection(out, values.iter(), sorted, depth)
    } else {
        declined()
    }
}

/// Hash inputs are already bytes. Journal fields need a Unicode value.
/// All temporary buffers and borrowed references end here, even on error.
#[pyfunction]
fn statement_json<'py>(
    value: &Bound<'py, PyAny>,
    sorted: bool,
    as_bytes: bool,
) -> PyResult<Bound<'py, PyAny>> {
    guarded(|| {
        let mut out = Text(Vec::new());
        out.reserve(256)?;
        encode(&mut out, value, sorted, 0)?;
        let py = value.py();
        if as_bytes {
            Ok(PyBytes::new(py, &out.0).into_any())
        } else {
            let text = std::str::from_utf8(&out.0).or_else(|_| declined())?;
            Ok(PyString::new(py, text).into_any())
        }
    })
}

pub(super) fn register(m: &Bound<'_, PyModule>) -> PyResult<()> {
    m.add_function(wrap_pyfunction!(statement_json, m)?)
}
