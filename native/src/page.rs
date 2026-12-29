//! Read each fetched DuckDB page once. Pin its row tuples, including
//! nested row() fields, for the lifetime of the borrowed strings. Validate
//! every tuple before the consumer detaches or mutates its request state.
use pyo3::exceptions::PyMemoryError;
use pyo3::prelude::*;
use pyo3::types::{PyList, PyTuple};

pub(crate) fn pin<'py>(rows: &Bound<'py, PyAny>) -> PyResult<Bound<'py, PyTuple>> {
    if let Ok(tuple) = rows.cast::<PyTuple>() {
        return Ok(tuple.clone());
    }
    // fetchmany returns a mutable list. Copy references, never the strings.
    Ok(rows.cast::<PyList>()?.to_tuple())
}

pub(crate) fn read<'a, 'py, T: FromPyObject<'a, 'py>>(
    page: &'a Bound<'py, PyTuple>,
) -> PyResult<Vec<T>> {
    let mut result = Vec::new();
    result
        .try_reserve_exact(page.len())
        .map_err(|_| PyMemoryError::new_err("ledger page exceeds addressable storage"))?;
    for i in 0..page.len() {
        result.push(
            page.get_borrowed_item(i)?
                .extract::<T>()
                .map_err(Into::into)?,
        );
    }
    Ok(result)
}
