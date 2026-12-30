//! Exact union of two distinct account streams, read one at a time.
//! Only visible source keys are retained. Ordinary accounts go
//! straight through the index, with no stored pair or Python set.
use crate::texts::Texts;
use pyo3::prelude::*;

const PAGE: usize = 8192;
const MAX_BYTES: usize = 96 << 20;

fn pin<'py>(batch: &Bound<'py, PyAny>) -> PyResult<Bound<'py, pyo3::types::PyTuple>> {
    if batch.len()? > PAGE {
        return crate::declined();
    }
    let page = crate::page::pin(batch)?;
    if page.len() > PAGE {
        return crate::declined();
    }
    Ok(page)
}

#[pyclass(module = "app._native")]
struct SourceAccounts {
    words: Texts,
    count: u32,
    left: usize,
}

impl SourceAccounts {
    fn retain(&mut self, values: &[(&str,)]) -> PyResult<usize> {
        for (position, &(text,)) in values.iter().enumerate() {
            // Allow for growth of the UTF-8 buffer, its offsets and the
            // hash table of u32 positions. This is a partitioning budget.
            let charge = 32usize.saturating_add(text.len().saturating_mul(2));
            if charge > self.left {
                return Ok(position);
            }
            // DISTINCT is part of the input contract. Texts always checks
            // a hash match against the full string, including embedded NULs.
            if self.words.intern(text)? != self.count {
                return crate::declined();
            }
            self.count += 1;
            self.left -= charge;
        }
        Ok(values.len())
    }

    fn missing(&self, values: &[(&str,)]) -> usize {
        values
            .iter()
            .filter(|(text,)| self.words.id(text).is_none())
            .count()
    }
}

#[pymethods]
impl SourceAccounts {
    #[new]
    fn new(budget: usize) -> Self {
        Self {
            words: Texts::default(),
            count: 0,
            left: budget.min(MAX_BYTES),
        }
    }

    /// Number retained. The next item, if any, is the exclusive boundary.
    fn include(&mut self, py: Python<'_>, batch: &Bound<'_, PyAny>) -> PyResult<usize> {
        crate::guarded(|| {
            let page = pin(batch)?;
            let values = crate::page::read::<(&str,)>(&page)?;
            py.detach(move || self.retain(&values))
        })
    }

    /// Count only ordinary accounts not already counted on the source side.
    fn additional(&self, py: Python<'_>, batch: &Bound<'_, PyAny>) -> PyResult<usize> {
        crate::guarded(|| {
            let page = pin(batch)?;
            let values = crate::page::read::<(&str,)>(&page)?;
            Ok(py.detach(move || self.missing(&values)))
        })
    }
}

pub(super) fn register(m: &Bound<'_, PyModule>) -> PyResult<()> {
    m.add_class::<SourceAccounts>()
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn whole_strings_and_page_breaks() {
        let mut book = SourceAccounts::new(4096);
        assert_eq!(book.retain(&[("01",), ("\0",)]).unwrap(), 2);
        assert_eq!(book.retain(&[("账",), ("Ab",)]).unwrap(), 2);
        assert_eq!(
            book.missing(&[("01",), ("1",), ("账",), ("ab",), ("\0",), ("Ab",)]),
            2
        );
    }

    #[test]
    fn reports_the_first_unstored_value() {
        let mut book = SourceAccounts::new(68);
        assert_eq!(book.retain(&[("a",)]).unwrap(), 1);
        assert_eq!(book.retain(&[("b",), ("c",)]).unwrap(), 1);
        assert_eq!(book.missing(&[("a",), ("b",), ("c",)]), 1);
        assert_eq!(SourceAccounts::new(1).retain(&[("z",)]).unwrap(), 0);
    }
}
