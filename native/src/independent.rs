//! Conservative necessary conditions for an ordinary source to add no
//! same-side or opposite-ledger relationship. Eligibility alone grants
//! nothing: the caller verifies the old graph and the entire complement.
use pyo3::prelude::*;
use std::collections::HashSet;

type Posting = (
    Option<String>,
    Option<String>,
    Option<String>,
    Option<i64>,
    Option<String>,
    Option<i64>,
    Option<i64>,
    Option<String>,
);

fn account(text: &str) -> bool {
    !text.is_empty()
        && text.len() <= 128
        && text
            .bytes()
            .all(|b| b.is_ascii_alphanumeric() || matches!(b, b'_' | b'-'))
        && text.bytes().any(|b| b.is_ascii_alphanumeric() && b != b'0')
}

#[pyfunction]
fn independent_accounts(rows: Vec<Posting>) -> Option<Vec<String>> {
    if rows.is_empty() || rows.len() > 4096 {
        return None;
    }
    let owner = rows.first()?.2.clone()?;
    let mut numbers = HashSet::new();
    let mut clocks = HashSet::new();
    let mut references = HashSet::new();
    let mut sides = HashSet::new();
    for (p, q, own, cents, unit, wall, utc, reference) in rows {
        let (p, q, own, unit) = (p?, q?, own?, unit?);
        // Even at different instants, a business or voucher number can
        // refer to another transaction of these ends (F47). Require the
        // side to be unique independently of the amount or interval.
        if own != owner
            || (p == own) == (q == own)
            || !account(&p)
            || !account(&q)
            || cents? <= 0
            || unit.len() != 3
            || !unit.bytes().all(|c| c.is_ascii_uppercase())
            || utc.is_some()
            || !clocks.insert(wall?)
            || !sides.insert((p.clone(), q.clone(), unit))
        {
            return None;
        }
        if let Some(value) = reference {
            let number = value.trim();
            if !number.is_empty() && !references.insert(number.to_owned()) {
                return None;
            }
        }
        numbers.insert(p);
        numbers.insert(q);
    }
    let mut keys: Vec<_> = numbers.into_iter().collect();
    keys.sort_unstable();
    Some(keys)
}

pub(super) fn register(m: &Bound<'_, PyModule>) -> PyResult<()> {
    m.add_function(wrap_pyfunction!(independent_accounts, m)?)?;
    Ok(())
}
