//! Texts, amounts and times that are read many times: for `app/table_import.py`,
//! `app/table_structure_reading.py`, `app/money.py` and `app/bank_posting_pairs.py`.

use pyo3::prelude::*;
use pyo3::sync::PyOnceLock;
use pyo3::types::{PyString, PyType};

use crate::{declined, guarded};

/// What `str.isspace` and `\s` say of an ASCII character.
fn blank(c: char) -> bool {
    matches!(c, '\t'..='\r' | '\x1c'..='\x1f' | ' ')
}

/// One character in NFKC, for the characters that never combine with a neighbour and that
/// every Unicode version writes alike: ASCII, common Chinese and the full-width forms of ASCII.
fn composed(c: char) -> Option<char> {
    match c {
        '\0'..='\x7f' | '¥' | '、' | '。' | '\u{4e00}'..='\u{9fff}' => Some(c),
        '\u{3000}' => Some(' '),
        '\u{ffe5}' => Some('¥'),
        '\u{ff01}'..='\u{ff5e}' => char::from_u32(c as u32 - 0xfee0),
        _ => None,
    }
}

fn folded<'py>(text: &Bound<'py, PyString>, heading: bool) -> PyResult<Bound<'py, PyString>> {
    let Ok(read) = text.to_str() else { return declined() };
    let mut out = String::new();
    // No character grows, so this is the only allocation.
    out.try_reserve_exact(read.len()).or_else(|_| declined())?;
    for c in read.chars() {
        let Some(c) = composed(c) else { return declined() };
        if blank(c) || heading && matches!(c, '_' | '-') {
            continue;
        }
        out.push(if heading { c.to_ascii_lowercase() } else { c });
    }
    Ok(PyString::new(text.py(), &out))
}

/// `table_structure_reading.plain`: the text in NFKC without white space.
#[pyfunction]
fn plain_text<'py>(text: &Bound<'py, PyString>) -> PyResult<Bound<'py, PyString>> {
    guarded(|| folded(text, false))
}

/// `table_import._norm` before 帐 is read as 账: `plain_text` in lower case, without `_` and `-`.
#[pyfunction]
fn heading_text<'py>(text: &Bound<'py, PyString>) -> PyResult<Bound<'py, PyString>> {
    guarded(|| folded(text, true))
}

static DECIMAL: PyOnceLock<Py<PyType>> = PyOnceLock::new();

/// The amount in yuan and two decimals, for figures of at most 15 digits before the point and two
/// behind it, with an optional sign and thousands separators.
fn cents(raw: &[u8]) -> Option<String> {
    let (sign, figures) = match raw.first()? {
        b'-' => ("-", &raw[1..]),
        b'+' => ("", &raw[1..]),
        _ => ("", raw),
    };
    let point = figures.iter().position(|&c| c == b'.').unwrap_or(figures.len());
    let (whole, decimals) = (&figures[..point], figures.get(point + 1..).unwrap_or_default());
    if whole.is_empty() || whole.len() > 19 || decimals.len() > 2 || !decimals.iter().all(u8::is_ascii_digit) {
        return None;
    }
    let mut out = String::from(sign);
    if whole.contains(&b',') {
        // 1,234,567.89: a point with nothing behind it is no amount here.
        if point < figures.len() && decimals.is_empty() {
            return None;
        }
        for (place, group) in whole.split(|&c| c == b',').enumerate() {
            let sized = if place == 0 { (1..=3).contains(&group.len()) } else { group.len() == 3 };
            if !sized || !group.iter().all(u8::is_ascii_digit) {
                return None;
            }
            out.extend(group.iter().map(|&c| char::from(c)));
        }
    } else if whole.len() <= 15 && whole.iter().all(u8::is_ascii_digit) {
        out.extend(whole.iter().map(|&c| char::from(c)));
    } else {
        return None;
    }
    out.push('.');
    out.extend(decimals.iter().map(|&c| char::from(c)));
    out.extend(std::iter::repeat_n('0', 2 - decimals.len()));
    Some(out)
}

/// `table_import._historical_money` of a plain amount in yuan. Every other text is left to Python.
#[pyfunction]
fn plain_amount<'py>(text: &Bound<'py, PyString>) -> PyResult<Bound<'py, PyAny>> {
    guarded(|| {
        let Some(amount) = text.to_str().ok().and_then(|raw| cents(raw.as_bytes())) else { return declined() };
        DECIMAL.import(text.py(), "decimal", "Decimal")?.call1((amount,)).or_else(|_| declined())
    })
}

/// Whether Python writes a Decimal of two decimals as this text: no exponent, at most 15 digits before the point.
fn written_cents(raw: &[u8]) -> bool {
    let figures = raw.strip_prefix(b"-").unwrap_or(raw);
    let Some(whole) = figures.len().checked_sub(3) else { return false };
    (1..=15).contains(&whole)
        && figures.iter().enumerate().all(|(place, c)| if place == whole { *c == b'.' } else { c.is_ascii_digit() })
}

/// `money.money_decimal` of a plain decimal text, or of a Decimal that already has two decimals.
#[pyfunction]
fn money_decimal<'py>(value: &Bound<'py, PyAny>) -> PyResult<Bound<'py, PyAny>> {
    guarded(|| {
        let decimal = DECIMAL.import(value.py(), "decimal", "Decimal")?;
        if value.get_type().is(decimal) {
            let written = value.str().or_else(|_| declined())?;
            let raw = written.to_str().or_else(|_| declined())?.as_bytes();
            // A zero with a minus sign becomes a plain one in Python.
            if written_cents(raw) && !(raw[0] == b'-' && raw[1..].iter().all(|c| matches!(c, b'0' | b'.'))) {
                return Ok(value.clone());
            }
            return declined();
        }
        let Ok(text) = value.cast_exact::<PyString>() else { return declined() };
        let Some(amount) = text.to_str().ok().filter(|raw| !raw.contains(',')).and_then(|raw| cents(raw.as_bytes())) else {
            return declined();
        };
        let zero = amount.bytes().all(|c| matches!(c, b'-' | b'0' | b'.'));
        let amount = if zero { "0.00" } else { &amount };
        decimal.call1((amount,)).or_else(|_| declined())
    })
}

/// `bank_posting_pairs._identifier`: the number a bank wrote for a posting, or nothing.
#[pyfunction]
fn identifier<'py>(value: &Bound<'py, PyAny>) -> PyResult<Bound<'py, PyString>> {
    guarded(|| {
        let Ok(text) = value.cast_exact::<PyString>() else { return declined() };
        let Ok(read) = text.to_str() else { return declined() };
        let (mut size, mut named, mut mark) = (0, false, false);
        let trimmed = read.trim_matches(blank);
        for c in trimmed.chars() {
            match c {
                'A'..='Z' | 'a'..='z' | '0'..='9' | '\u{4e00}'..='\u{9fff}' => named = true,
                ' '..='~' => {}
                _ => return declined(),
            }
            mark |= !matches!(c, '0' | '.' | '-' | '_' | ' ');
            size += 1;
        }
        let none = ["null", "none", "nan", "n/a", "unknown"].iter().any(|word| trimmed.eq_ignore_ascii_case(word))
            || ["未知", "不详", "无"].contains(&trimmed);
        if size > 128 || !named || !mark || none {
            Ok(PyString::new(text.py(), ""))
        } else if trimmed.len() == read.len() {
            Ok(text.clone())
        } else {
            Ok(PyString::new(text.py(), trimmed))
        }
    })
}

fn number(digits: &[u8]) -> Option<u32> {
    digits.iter().try_fold(0, |sum, byte| byte.is_ascii_digit().then(|| sum * 10 + u32::from(byte - b'0')))
}

/// Year, month, day, hour, minute and second of 2024-01-05, 2024/01/05 09:05(:03), 20240105,
/// 20240105090503 and 20240105 090503. Whether the day exists is asked of `datetime`.
fn moment(raw: &[u8]) -> Option<[u32; 6]> {
    let mut found = [0; 6];
    let places: &[(usize, usize)] = match raw.len() {
        8 => &[(0, 4), (4, 6), (6, 8)],
        14 => &[(0, 4), (4, 6), (6, 8), (8, 10), (10, 12), (12, 14)],
        15 if raw[8] == b' ' => &[(0, 4), (4, 6), (6, 8), (9, 11), (11, 13), (13, 15)],
        10 | 16 | 19 => {
            let day = |c: u8| matches!(c, b'-' | b'/' | b'.');
            if !day(raw[4]) || !day(raw[7]) || raw.len() > 10 && (!matches!(raw[10], b' ' | b'T') || raw[13] != b':')
                || raw.len() > 16 && raw[16] != b':' {
                return None;
            }
            &[(0, 4), (5, 7), (8, 10), (11, 13), (14, 16), (17, 19)][..match raw.len() { 10 => 3, 16 => 5, _ => 6 }]
        }
        _ => return None,
    };
    for (value, &(from, to)) in found.iter_mut().zip(places) {
        *value = number(&raw[from..to])?;
    }
    Some(found)
}

/// `table_import._historical_time` of a date, or date and clock, written in full. Every other text is left to Python.
#[pyfunction]
fn plain_moment<'py>(text: &Bound<'py, PyString>) -> PyResult<Bound<'py, PyAny>> {
    static DATETIME: PyOnceLock<Py<PyType>> = PyOnceLock::new();
    guarded(|| {
        let Some([year, month, day, hour, minute, second]) = text.to_str().ok().and_then(|raw| moment(raw.as_bytes())) else {
            return declined();
        };
        DATETIME.import(text.py(), "datetime", "datetime")?
            .call1((year, month, day, hour, minute, second))
            .or_else(|_| declined())
    })
}

pub fn register(m: &Bound<'_, PyModule>) -> PyResult<()> {
    m.add_function(wrap_pyfunction!(plain_text, m)?)?;
    m.add_function(wrap_pyfunction!(heading_text, m)?)?;
    m.add_function(wrap_pyfunction!(plain_amount, m)?)?;
    m.add_function(wrap_pyfunction!(plain_moment, m)?)?;
    m.add_function(wrap_pyfunction!(money_decimal, m)?)?;
    m.add_function(wrap_pyfunction!(identifier, m)?)
}
