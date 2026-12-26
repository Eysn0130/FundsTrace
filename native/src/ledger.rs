//! The order of one ledger's rows, for `app/source_ledger.py`.

use pyo3::prelude::*;
use pyo3::types::{PyList, PyString};

use crate::{declined, guarded};

const NONE_BEFORE: i64 = -1;
const ORDER_UNKNOWN: i64 = -2;

fn number(digits: &[u8]) -> Option<u32> {
    digits.iter().try_fold(0, |sum, byte| byte.is_ascii_digit().then(|| sum * 10 + u32::from(byte - b'0')))
}

/// A key that sorts as the time does, for `YYYY-MM-DD HH:MM:SS` (or with `T`) and an optional
/// fraction of six digits, as `datetime.isoformat` writes it. Every other text is left to Python.
fn stamp(text: &[u8]) -> Option<u64> {
    let (whole, micros) = match text.len() {
        19 => (text, 0),
        26 if text[19] == b'.' => (&text[..19], number(&text[20..])?),
        _ => return None,
    };
    if whole[4] != b'-' || whole[7] != b'-' || !matches!(whole[10], b' ' | b'T') || whole[13] != b':' || whole[16] != b':' {
        return None;
    }
    let (year, month, day) = (number(&whole[..4])?, number(&whole[5..7])?, number(&whole[8..10])?);
    let (hour, minute, second) = (number(&whole[11..13])?, number(&whole[14..16])?, number(&whole[17..])?);
    let days = match month {
        2 if year % 4 == 0 && (year % 100 != 0 || year % 400 == 0) => 29,
        2 => 28,
        4 | 6 | 9 | 11 => 30,
        1..=12 => 31,
        _ => return None,
    };
    if year == 0 || day == 0 || day > days || hour > 23 || minute > 59 || second > 59 {
        return None;
    }
    let seconds = [(month, 13), (day, 32), (hour, 24), (minute, 60), (second, 60)]
        .iter()
        .fold(u64::from(year), |sum, &(part, size)| sum * size + u64::from(part));
    Some(seconds * 1_000_000 + u64::from(micros))
}

fn reserved<T>(size: usize) -> PyResult<Vec<T>> {
    let mut items = Vec::new();
    items.try_reserve_exact(size).or_else(|_| declined())?;
    Ok(items)
}

fn preceding(clocks: &Bound<'_, PyList>) -> PyResult<Vec<i64>> {
    let mut order: Vec<(u64, usize)> = reserved(clocks.len())?;
    for (position, clock) in clocks.iter().enumerate() {
        let Ok(text) = clock.cast_exact::<PyString>() else { return declined() };
        let Some(stamp) = text.to_str().ok().and_then(|text| stamp(text.as_bytes())) else { return declined() };
        order.push((stamp, position));
    }
    order.sort_unstable();
    let mut result = reserved(order.len())?;
    result.resize(order.len(), ORDER_UNKNOWN);
    let mut before = NONE_BEFORE;
    for rows in order.chunk_by(|a, b| a.0 == b.0) {
        if let [(_, position)] = *rows {
            result[position] = before;
            before = position as i64;
        } else {
            before = ORDER_UNKNOWN;
        }
    }
    Ok(result)
}

/// `source_ledger.preceding_postings`.
#[pyfunction]
fn preceding_postings<'py>(clocks: &Bound<'py, PyList>) -> PyResult<Bound<'py, PyList>> {
    // The list is built inside the guard: PyO3 panics when Python has no memory for it.
    guarded(|| PyList::new(clocks.py(), preceding(clocks)?))
}

pub fn register(m: &Bound<'_, PyModule>) -> PyResult<()> {
    m.add_function(wrap_pyfunction!(preceding_postings, m)?)
}
