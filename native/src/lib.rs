//! FundsTrace modules written in Rust.
//!
//! Every function has a Python counterpart in `app/` that defines the result. A function
//! here either returns exactly what its counterpart returns or raises `Declined`, and the
//! caller then runs the counterpart. Unusual or damaged input is declined, so the errors a
//! user can see stay those of the Python code.

use pyo3::prelude::*;

mod staged;

pyo3::create_exception!(_native, Declined, pyo3::exceptions::PyException, "The Python counterpart decides this input.");

#[pymodule]
fn _native(m: &Bound<'_, PyModule>) -> PyResult<()> {
    m.add("Declined", m.py().get_type::<Declined>())?;
    // The digest of native/ this binary was built from (scripts/build_native.py).
    m.add("SOURCES", env!("FUNDS_TRACE_NATIVE_SOURCES"))?;
    staged::register(m)
}
