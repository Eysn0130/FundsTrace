//! A conservative negative filter for a page of registered references.
//! Python supplies the keys and checks every positive or unsupported
//! spelling. An ASCII rejection never decides that two payments are one.
use pyo3::exceptions::PyMemoryError;
use pyo3::prelude::*;
use std::collections::HashSet;

fn memory() -> PyErr {
    PyMemoryError::new_err("unable to allocate reference index")
}

// Caller has allocated at least text.len() bytes. Removing separators
// cannot increase the output. Keep one zero for an all-zero digit run.
fn ascii_key(text: &str, out: &mut Vec<u8>) -> bool {
    let raw = text.trim_ascii().as_bytes();
    if raw
        .get(..2)
        .is_some_and(|start| start.eq_ignore_ascii_case(b"no"))
    {
        return false;
    }
    out.clear();
    let mut digits = false;
    let mut pending_zero = false;
    for byte in raw {
        match byte {
            b'0' if !digits => pending_zero = true,
            b'0'..=b'9' => {
                out.push(*byte);
                digits = true;
                pending_zero = false;
            }
            b'a'..=b'z' | b'A'..=b'Z' => {
                if pending_zero {
                    out.push(b'0');
                }
                out.push(byte.to_ascii_lowercase());
                pending_zero = false;
                digits = false;
            }
            b'-' | b'_' | b'.' | b'/' | b' ' | b'\t' | b'\n' | b'\x0c' | b'\r' => {}
            _ => return false,
        }
    }
    if pending_zero {
        out.push(b'0');
    }
    true
}

#[pyclass(module = "app._native", frozen)]
struct ReferenceFilter {
    wanted: HashSet<Vec<u8>>,
}

#[pymethods]
impl ReferenceFilter {
    #[new]
    fn new(keys: Vec<String>) -> PyResult<Self> {
        let mut wanted = HashSet::new();
        wanted.try_reserve(keys.len()).map_err(|_| memory())?;
        wanted.extend(keys.into_iter().map(String::into_bytes));
        Ok(Self { wanted })
    }

    fn possible(&self, py: Python<'_>, rows: Vec<(i64, String)>) -> PyResult<Vec<usize>> {
        py.detach(move || {
            let longest = rows.iter().map(|row| row.1.len()).max().unwrap_or_default();
            let mut key = Vec::new();
            key.try_reserve_exact(longest).map_err(|_| memory())?;
            let mut positions = Vec::new();
            positions
                .try_reserve_exact(rows.len())
                .map_err(|_| memory())?;
            for (i, (_, text)) in rows.into_iter().enumerate() {
                if !ascii_key(&text, &mut key) || self.wanted.contains(&key) {
                    positions.push(i);
                }
            }
            Ok(positions)
        })
    }
}

pub(super) fn register(m: &Bound<'_, PyModule>) -> PyResult<()> {
    m.add_class::<ReferenceFilter>()
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn leading_and_embedded_zeros_and_fallback() {
        let mut buf = Vec::new();
        for (text, result) in [
            (" 00 20_1/00 ", "20100"),
            ("AB.0_0-c02", "ab0c2"),
            ("222000A.B000", "222000ab0"),
            ("syn-R-000000071003", "synr71003"),
            ("00/00aO0", "0ao0"),
        ] {
            assert!(ascii_key(text, &mut buf));
            assert_eq!(buf, result.as_bytes());
        }
        for text in ["no.12", " NO001", "编号", "１２３", "E:1", "ß", "№"] {
            assert!(!ascii_key(text, &mut buf));
        }
    }
}
