//! FundsTrace modules written in Rust.
//!
//! Every function has a Python counterpart in `app/` that defines the result. A function
//! here either returns exactly what its counterpart returns or raises `Declined`, and the
//! caller then runs the counterpart. Unusual or damaged input, a panic and a refused buffer
//! are declined, so the errors a user can see stay those of the Python code.

use std::panic::{catch_unwind, AssertUnwindSafe};

use pyo3::prelude::*;

mod cell;
mod ledger;
mod sheet;
mod staged;

pyo3::create_exception!(_native, Declined, pyo3::exceptions::PyException, "The Python counterpart decides this input.");

fn declined<T>() -> PyResult<T> {
    Err(Declined::new_err("outside the native subset"))
}

/// Runs the body of an exported function. A panic (PyO3 also panics when Python has no
/// memory for a new object) becomes `Declined`, so the counterpart runs and reports its
/// own error. The caller drops an object that declined, so a broken state cannot be seen later.
fn guarded<T>(body: impl FnOnce() -> PyResult<T>) -> PyResult<T> {
    catch_unwind(AssertUnwindSafe(body)).unwrap_or_else(|_| declined())
}

#[pymodule]
fn _native(m: &Bound<'_, PyModule>) -> PyResult<()> {
    m.add("Declined", m.py().get_type::<Declined>())?;
    // The digest of native/ this binary was built from (scripts/build_native.py).
    m.add("SOURCES", env!("FUNDS_TRACE_NATIVE_SOURCES"))?;
    cell::register(m)?;
    ledger::register(m)?;
    staged::register(m)?;
    sheet::register(m)
}
