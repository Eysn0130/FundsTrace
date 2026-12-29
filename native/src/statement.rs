//! Bounded fast paths for ordinary statement cells. Declining leaves the
//! versioned spelling, unit, precision and error rules to the original reader.
use pyo3::prelude::*;

/// At most 16 integral places and two fractional places in base units.
/// Preserve negative zero and the exponent of the Python cent quantizer.
#[pyfunction]
fn statement_amount(value: &str) -> Option<String> {
    if value.len() > 24 {
        return None;
    }
    let token = value.strip_prefix(['￥', '¥']).unwrap_or(value);
    let unsigned = token.strip_prefix(['+', '-']).unwrap_or(token);
    let (whole, fraction) = unsigned.split_once('.').unwrap_or((unsigned, ""));
    if whole.is_empty()
        || whole.len() > 16
        || fraction.len() > 2
        || !whole
            .bytes()
            .chain(fraction.bytes())
            .all(|c| c.is_ascii_digit())
    {
        return None;
    }
    let mut result = String::with_capacity(20);
    if token.starts_with('-') {
        result.push('-');
    }
    result.push_str(whole);
    result.push('.');
    result.push_str(fraction);
    result.push_str(&"00"[fraction.len()..]);
    Some(result)
}

/// Only fixed-width year-first forms. Python constructs the datetime and
/// validates Gregorian dates. Never infer a time from a compact date.
#[pyfunction]
fn statement_clock(value: &str) -> Option<(u16, u8, u8, u8, u8, u8)> {
    let s = value.as_bytes();
    if !matches!(s.len(), 10 | 16 | 19)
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
        19 if s[16] == b':' => pair(17)?,
        19 => return None,
        _ => 0,
    };
    Some((year, month, day, hour, minute, second))
}

/// Common source-account spelling. The caller retains its single
/// placeholder vocabulary and the Unicode classification for other cells.
#[pyfunction]
fn ascii_placeholder(
    value: &str,
    name: bool,
    words: &Bound<'_, pyo3::types::PyTuple>,
    longest: usize,
) -> PyResult<bool> {
    if !value.is_ascii() {
        return crate::declined();
    }
    let space = |b: u8| matches!(b, b' ' | b'\t'..=b'\r');
    if value.bytes().all(space) {
        return Ok(false);
    }
    let compact = || {
        value
            .bytes()
            .filter(|b| !space(*b))
            .map(|b| b.to_ascii_lowercase())
    };
    // A long identifier does not need a second owned spelling. Even
    // after exceeding the word length, a string of zeros is a placeholder.
    let mut core = String::new();
    let mut zeros = true;
    for ch in compact().filter(u8::is_ascii_alphanumeric) {
        zeros &= ch == b'0';
        if core.len() < longest {
            core.push(char::from(ch));
        } else if !zeros {
            return Ok(false);
        }
    }
    if zeros {
        return Ok(true);
    }
    if name && core == "na" {
        return Ok(compact().eq(b"n/a".iter().copied()));
    }
    words.contains(core)
}

/// Only a complete, literal wallet identifier can bind an endpoint. Text
/// outside this grammar remains available for display and source lookup.
#[pyfunction]
fn wallet_identifier(value: &str) -> bool {
    let token = value.as_bytes();
    if token.is_empty()
        || token.len() > 150
        || token[0] == b'-'
        || token
            .iter()
            .any(|c| !c.is_ascii_alphanumeric() && !matches!(c, b'_' | b'@' | b'.' | b'-'))
        || !token.iter().any(u8::is_ascii_alphanumeric)
        || token.iter().all(|c| matches!(c, b'0' | b'-' | b'.'))
        || value.contains("..")
        || token
            .windows(3)
            .any(|part| part.eq_ignore_ascii_case(b"xxx"))
        || ["null", "none", "nan", "unknown"]
            .iter()
            .any(|s| value.eq_ignore_ascii_case(s))
    {
        return false;
    }
    // The token grammar already excludes a plus sign.
    let digits = |s: &str| !s.is_empty() && s.bytes().all(|b| b.is_ascii_digit());
    if let Some((number, exponent)) = value.split_once(['e', 'E']) {
        let base = match number.split_once('.') {
            Some((whole, fraction)) => digits(whole) && digits(fraction),
            None => digits(number),
        };
        if base && digits(exponent.strip_prefix('-').unwrap_or(exponent)) {
            return false;
        }
    }
    true
}

pub(super) fn register(m: &Bound<'_, PyModule>) -> PyResult<()> {
    m.add_function(wrap_pyfunction!(ascii_placeholder, m)?)?;
    m.add_function(wrap_pyfunction!(wallet_identifier, m)?)?;
    m.add_function(wrap_pyfunction!(statement_amount, m)?)?;
    m.add_function(wrap_pyfunction!(statement_clock, m)?)?;
    Ok(())
}
