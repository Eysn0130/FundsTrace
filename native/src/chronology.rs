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

// Consecutive movements that return a balance to its starting point.
// Rows are already in book and clock order. Neither a tie nor an
// unobserved balance can establish a unique transition. The calling
// reader still has to check the actual journals and all rival claims.
type Movement = (i64, Option<i64>, Option<i64>, Option<i64>, bool);

fn returning(rows: &[Movement], i: usize) -> bool {
    let [(book, Some(t0), _, Some(b0), _), (a, Some(t1), Some(x), Some(b1), _), (b, Some(t2), Some(y), Some(b2), true), (c, Some(t3), Some(z), Some(b3), _)] =
        rows[i - 2..=i + 1]
    else {
        return false;
    };
    book == a
        && book == b
        && book == c
        && t0 < t1
        && t1 < t2
        && t2 < t3
        && (i < 3 || rows[i - 3].0 != book || rows[i - 3].1 != Some(t0))
        && !rows
            .get(i + 2)
            .is_some_and(|r| r.0 == book && r.1 == Some(t3))
        && x != 0
        && x.checked_neg() == Some(y)
        && z != 0
        && b0 == b2
        && b0.checked_add(x) == Some(b1)
        && b2.checked_add(z) == Some(b3)
}

#[pyfunction]
fn returning_movements(py: Python<'_>, rows: Vec<Movement>) -> PyResult<Vec<usize>> {
    py.detach(move || {
        let mut indices = Vec::new();
        indices
            .try_reserve(rows.len())
            .map_err(|_| PyMemoryError::new_err("balance window"))?;
        indices.extend(
            (2..rows.len().saturating_sub(1)).filter(|&i| rows[i].4 && returning(&rows, i)),
        );
        Ok(indices)
    })
}

pub(super) fn register(m: &Bound<'_, PyModule>) -> PyResult<()> {
    m.add_function(wrap_pyfunction!(returning_movements, m)?)?;
    m.add_class::<PostingOrder>()
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn a_return_needs_four_ordered_closing_rows() {
        let point = |t, delta, balance| (1, Some(t), Some(delta), Some(balance), t == 3);
        let mut rows = [
            point(0, 2, 11),
            point(1, 5, 16),
            point(2, -10, 6),
            point(3, 10, 16),
            point(4, -1, 15),
            point(5, 7, 22),
        ];
        assert!(returning(&rows, 3));
        for i in 0..5 {
            rows[i].1 = rows[i + 1].1;
            assert!(!returning(&rows, 3));
            rows[i].1 = Some(i as i64);
        }
        rows[1].3 = Some(i64::MIN);
        rows[3].3 = rows[1].3;
        assert!(!returning(&rows, 3));
    }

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
