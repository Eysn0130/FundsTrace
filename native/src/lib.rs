//! FundsTrace modules written in Rust.
//!
//! Every function has a Python counterpart in `app/` that defines the result. A function
//! here either returns exactly what its counterpart returns or raises `Declined`, and the
//! caller then runs the counterpart. Unusual or damaged input, a panic and a refused buffer
//! are declined, so the errors a user can see stay those of the Python code.

use std::panic::{catch_unwind, AssertUnwindSafe};

use pyo3::prelude::*;
use pyo3::types::{PyDict, PyInt, PyList, PyString, PyTuple};

mod ledger_evidence;
mod ledger_reuse;
mod sheet;
mod source_rows;
mod staged;
mod statement_cells;

pyo3::create_exception!(_native, Declined, pyo3::exceptions::PyException, "The Python counterpart decides this input.");

fn declined<T>() -> PyResult<T> {
    Err(Declined::new_err("outside the native subset"))
}

/// Runs the body of an exported function. A panic (PyO3 also panics when Python has no
/// memory for a new object) becomes `Declined`, so the counterpart runs and reports its
/// own error. The caller drops an object that declined, or the object begins each
/// call anew (`StagedReader::open`), so a broken state cannot be seen later.
fn guarded<T>(body: impl FnOnce() -> PyResult<T>) -> PyResult<T> {
    catch_unwind(AssertUnwindSafe(body)).unwrap_or_else(|_| declined())
}

/// Only the bounded, ordered payload overlay. SQL and key validation stay in Python.
#[pyfunction]
fn edge_overlay<'py>(
    py: Python<'py>,
    rows: &Bound<'py, PyList>,
    facts: &Bound<'py, PyList>,
    fields: &Bound<'py, PyTuple>,
    excluded: &Bound<'py, PyTuple>,
) -> PyResult<Bound<'py, PyList>> {
    guarded(|| {
        if rows.len() != facts.len()
            || rows.len() > 500
            || !rows.is_exact_instance_of::<PyList>()
            || !facts.is_exact_instance_of::<PyList>()
            || fields
                .iter()
                .chain(excluded.iter())
                .any(|k| !k.is_exact_instance_of::<PyString>())
        {
            return declined();
        }
        let result = PyList::empty(py);
        for (row, fact) in rows.iter().zip(facts.iter()) {
            let Ok(row) = row.cast_exact::<PyDict>() else {
                return declined();
            };
            let Ok(fact) = fact.cast_exact::<PyDict>() else {
                return declined();
            };
            if row
                .iter()
                .chain(fact.iter())
                .any(|(k, _)| !k.is_exact_instance_of::<PyString>())
            {
                return declined();
            }
            for name in [pyo3::intern!(py, "case_id"), pyo3::intern!(py, "id")] {
                let Some(a) = row.get_item(name)? else {
                    return declined();
                };
                let Some(b) = fact.get_item(name)? else {
                    return declined();
                };
                if !a.is_exact_instance_of::<PyInt>()
                    || !b.is_exact_instance_of::<PyInt>()
                    || a.extract::<i64>()? != b.extract::<i64>()?
                {
                    return declined();
                }
            }
            let copy = row.copy()?;
            // Reinsertion must retain the counterpart's field order and Python objects.
            for key in excluded.iter() {
                copy.del_item(key)?;
            }
            for key in fields.iter() {
                let Some(value) = fact.get_item(&key)? else {
                    return declined();
                };
                copy.set_item(key, value)?;
            }
            result.append(copy)?;
        }
        Ok(result)
    })
    .or_else(|_| declined())
}

#[pymodule]
fn _native(m: &Bound<'_, PyModule>) -> PyResult<()> {
    m.add("Declined", m.py().get_type::<Declined>())?;
    // The digest of native/ this binary was built from (scripts/build_native.py).
    m.add("SOURCES", env!("FUNDS_TRACE_NATIVE_SOURCES"))?;
    m.add_function(wrap_pyfunction!(edge_overlay, m)?)?;
    ledger_evidence::register(m)?;
    ledger_reuse::register(m)?;
    source_rows::register(m)?;
    staged::register(m)?;
    statement_cells::register(m)?;
    sheet::register(m)
}
