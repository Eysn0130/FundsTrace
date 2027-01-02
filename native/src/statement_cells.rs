//! Narrow readers for ordinary statement cells, adapted from 56091acf05.
//! The field projection reuses these lexical values. Python owns every
//! reading version, financial decision and fallback.
use pyo3::prelude::*;
use pyo3::types::{PyDict, PyList, PyString};

use crate::{declined, guarded};

mod fields;

/// At most 16 integral places and two fractional places in base units.
/// Preserve negative zero and the exponent of the Python cent quantizer.
fn amount(value: &str) -> Option<String> {
    if value.len() > 24 {
        return None;
    }
    let token = value.strip_prefix(['￥', '¥']).unwrap_or(value);
    let unsigned = token.strip_prefix(['+', '-']).unwrap_or(token);
    let (whole, fraction) = unsigned.split_once('.').unwrap_or((unsigned, ""));
    if whole.contains(',') {
        // 1,234,567.80: one to three digits, then groups of exactly three. A
        // point behind groups needs its decimals. Anything else is Python's.
        let mut groups = whole.split(',');
        if !matches!(groups.next()?.len(), 1..=3)
            || groups.any(|group| group.len() != 3)
            || unsigned.ends_with('.')
        {
            return None;
        }
    }
    let digits = whole.bytes().filter(|c| *c != b',');
    if whole.is_empty()
        || digits.clone().count() > 16
        || fraction.len() > 2
        || !digits
            .clone()
            .chain(fraction.bytes())
            .all(|c| c.is_ascii_digit())
    {
        return None;
    }
    let mut result = String::new();
    result.try_reserve_exact(20).ok()?;
    if token.starts_with('-') {
        result.push('-');
    }
    result.extend(digits.map(char::from));
    result.push('.');
    result.push_str(fraction);
    result.push_str(&"00"[fraction.len()..]);
    Some(result)
}

/// Only fixed-width year-first forms. Python constructs the datetime and
/// validates Gregorian dates. Never infer a time from a compact date.
fn clock(value: &str) -> Option<Clock> {
    let s = value.as_bytes();
    if !matches!(s.len(), 10 | 16 | 19 | 21..=26)
        || !matches!(s[4], b'-' | b'.' | b'/')
        || !matches!(s[7], b'-' | b'.' | b'/')
    {
        return None;
    }
    let pair = |i: usize| {
        let (a, b) = (s[i], s[i + 1]);
        (a.is_ascii_digit() && b.is_ascii_digit()).then(|| (a - b'0') * 10 + b - b'0')
    };
    let year = u16::from(pair(0)?) * 100 + u16::from(pair(2)?);
    let (month, day) = (pair(5)?, pair(8)?);
    let (hour, minute) = match s.len() {
        10 => (0, 0),
        _ if matches!(s[10], b' ' | b'T') && s[13] == b':' => (pair(11)?, pair(14)?),
        _ => return None,
    };
    let second = match s.len() {
        19..=26 if s[16] == b':' => pair(17)?,
        19..=26 => return None,
        _ => 0,
    };
    let mut micros = 0u32;
    if s.len() > 19 {
        if s[19] != b'.' || !s[20..].iter().all(u8::is_ascii_digit) {
            return None;
        }
        for digit in &s[20..] {
            micros = micros * 10 + u32::from(*digit - b'0');
        }
        for _ in s.len()..26 {
            micros *= 10;
        }
    }
    Some((year, month, day, hour, minute, second, micros))
}

type Clock = (u16, u8, u8, u8, u8, u8, u32);

#[pyfunction]
fn statement_amount(value: &Bound<'_, PyString>) -> PyResult<Option<String>> {
    guarded(|| Ok(amount(value.to_str().or_else(|_| declined())?)))
}

#[pyfunction]
fn statement_clock(value: &Bound<'_, PyString>) -> PyResult<Option<Clock>> {
    guarded(|| Ok(clock(value.to_str().or_else(|_| declined())?)))
}

/// Decode a bounded window of *lexical* values. The key is the complete
/// original string, never a row number, hash or inferred heading. Equal
/// strings at two positions can reuse a spelling, never a row decision.
#[pyfunction]
fn statement_tokens<'py>(
    py: Python<'py>,
    rows: &Bound<'py, PyList>,
    fields: Vec<(usize, bool)>,
) -> PyResult<(Bound<'py, PyDict>, Bound<'py, PyDict>)> {
    guarded(|| {
        if !rows.is_exact_instance_of::<PyList>()
            || rows.len() > 256
            || fields.len() > 12
            || fields.iter().any(|(k, _)| *k >= 256)
        {
            return declined();
        }
        let stamps = PyDict::new(py);
        let money = PyDict::new(py);
        for row in rows.iter() {
            let Ok(line) = row.cast_exact::<PyList>() else {
                continue;
            };
            for &(k, time) in &fields {
                if k >= line.len() {
                    continue;
                }
                let entry = line.get_item(k)?;
                let Ok(cell) = entry.cast_exact::<PyString>() else {
                    continue;
                };
                if cell.len()? > 26 {
                    continue;
                }
                let Ok(token) = cell.to_str() else { continue };
                if time {
                    if let Some(parts) = clock(token) {
                        stamps.set_item(cell, parts)?;
                    }
                } else if let Some(number) = amount(token) {
                    money.set_item(cell, number)?;
                }
            }
        }
        Ok((stamps, money))
    })
}

pub fn register(m: &Bound<'_, PyModule>) -> PyResult<()> {
    m.add_function(wrap_pyfunction!(fields::statement_spellings, m)?)?;
    m.add_function(wrap_pyfunction!(fields::statement_fields, m)?)?;
    m.add_function(wrap_pyfunction!(statement_tokens, m)?)?;
    m.add_function(wrap_pyfunction!(statement_amount, m)?)?;
    m.add_function(wrap_pyfunction!(statement_clock, m)?)
}
