//! FundsTrace modules written in Rust.
//!
//! The sheet and staging codecs decline unrecognized inputs. The analysis
//! and journal kernels own their request-local state and fail closed on
//! invalid phases or allocation failures. No result survives that request.

use std::panic::{catch_unwind, AssertUnwindSafe};

use pyo3::prelude::*;

mod account_keys;
mod analysis;
mod audit;
mod balances;
mod bank;
mod budget;
mod chronology;
mod coincidences;
mod cross_windows;
mod evidence;
mod identity;
mod independent;
mod ledger_index;
mod mirror;
mod page;
mod pair_history;
mod payment;
mod physical;
mod reference_keys;
mod sheet;
mod source_accounts;
mod staged;
mod statement;
mod statement_scope;
mod texts;
mod trace_windows;

pyo3::create_exception!(
    _native,
    Declined,
    pyo3::exceptions::PyException,
    "The Python counterpart decides this input."
);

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
    account_keys::register(m)?;
    analysis::register(m)?;
    audit::register(m)?;
    identity::register(m)?;
    independent::register(m)?;
    balances::register(m)?;
    bank::register(m)?;
    budget::register(m)?;
    chronology::register(m)?;
    coincidences::register(m)?;
    cross_windows::register(m)?;
    evidence::register(m)?;
    ledger_index::register(m)?;
    mirror::register(m)?;
    pair_history::register(m)?;
    payment::register(m)?;
    physical::register(m)?;
    reference_keys::register(m)?;
    source_accounts::register(m)?;
    staged::register(m)?;
    statement::register(m)?;
    statement_scope::register(m)?;
    trace_windows::register(m)?;
    sheet::register(m)
}
