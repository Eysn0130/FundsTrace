//! Scheduling decisions for a single desktop. All input is local to this
//! invocation. Never change a loaded model, its prompt or an existing DB loan.
use pyo3::prelude::*;

#[pyfunction]
fn qwen_layers(total_mib: u32, free_mib: u32) -> u32 {
    if free_mib > total_mib || total_mib < 7500 || free_mib < 6400 {
        0
    } else if total_mib >= 11264 && free_mib >= 10240 {
        33
    } else {
        24
    }
}

#[pyfunction]
fn reread_growth(growth: u64, available: u64, reserve: u64) -> u64 {
    growth.min(available.saturating_sub(reserve).saturating_sub(1 << 30))
}

pub(super) fn register(m: &Bound<'_, PyModule>) -> PyResult<()> {
    m.add_function(wrap_pyfunction!(qwen_layers, m)?)?;
    m.add_function(wrap_pyfunction!(reread_growth, m)?)?;
    Ok(())
}
