//! A scope is an entire original member/region, account, card and currency.
//! Keep every simultaneous alternative: a predecessor is usable only when
//! both it and the target are unique. Physical positions never settle a tie.
use pyo3::exceptions::{PyMemoryError, PyValueError};
use pyo3::prelude::*;

#[pyclass(frozen, module = "app._native")]
struct PostingOrder {
    // Stable source slots are indices into the validated, deduplicated book.
    rows: Vec<(i64, u32)>,
}

#[pymethods]
impl PostingOrder {
    #[new]
    fn new(py: Python<'_>, times: Vec<i64>) -> PyResult<Self> {
        if times.len() > u32::MAX as usize {
            return Err(PyValueError::new_err("posting count out of range"));
        }
        py.detach(move || {
            let mut rows = Vec::new();
            rows.try_reserve_exact(times.len())
                .map_err(|_| PyMemoryError::new_err("posting index"))?;
            rows.extend(
                times
                    .into_iter()
                    .enumerate()
                    .map(|(i, time)| (time, i as u32)),
            );
            rows.sort_unstable();
            Ok(Self { rows })
        })
    }

    // -1: no earlier entry. -2: not uniquely ordered or absent.
    fn previous(&self, time: i64) -> i64 {
        let i = self.rows.partition_point(|row| row.0 < time);
        if self.rows.get(i).map(|row| row.0) != Some(time)
            || self.rows.get(i + 1).is_some_and(|row| row.0 == time)
        {
            return -2;
        }
        if i == 0 {
            return -1;
        }
        if i >= 2 && self.rows[i - 2].0 == self.rows[i - 1].0 {
            return -2;
        }
        i64::from(self.rows[i - 1].1)
    }

    /// One exact movement per source slot. A zero line can be the
    /// predecessor, but carries no movement of its own. A repeated clock
    /// on either side keeps every competing slot out of the proof.
    fn witnessed(
        &self,
        py: Python<'_>,
        ledger: Vec<(Option<i64>, Option<i64>)>,
    ) -> PyResult<Vec<u32>> {
        if ledger.len() != self.rows.len() {
            return Err(PyValueError::new_err("incomplete balance witness"));
        }
        py.detach(move || {
            let mut result = Vec::new();
            result
                .try_reserve(ledger.len())
                .map_err(|_| PyMemoryError::new_err("balance witnesses"))?;
            for i in 1..self.rows.len() {
                let (earlier, before) = self.rows[i - 1];
                let (time, current) = self.rows[i];
                if earlier == time
                    || (i > 1 && self.rows[i - 2].0 == earlier)
                    || self.rows.get(i + 1).is_some_and(|row| row.0 == time)
                {
                    continue;
                }
                if let (Some(open), (Some(close), Some(delta))) =
                    (ledger[before as usize].0, ledger[current as usize])
                {
                    if delta != 0 && i128::from(close) - i128::from(open) == i128::from(delta) {
                        result.push(current);
                    }
                }
            }
            Ok(result)
        })
    }
}

pub(super) fn register(m: &Bound<'_, PyModule>) -> PyResult<()> {
    m.add_class::<PostingOrder>()
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn neither_side_of_a_balance_witness_may_be_tied() {
        let order = PostingOrder {
            rows: vec![(1, 3), (2, 1), (2, 2), (3, 0), (4, 4)],
        };
        assert_eq!(order.previous(0), -2);
        assert_eq!(order.previous(1), -1);
        assert_eq!(order.previous(2), -2);
        assert_eq!(order.previous(3), -2);
        assert_eq!(order.previous(4), 0);
    }
}
