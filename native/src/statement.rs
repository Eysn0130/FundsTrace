//! Bounded fast paths for ordinary statement cells. Declining leaves the
//! versioned spelling, unit, precision and error rules to the original reader.
use pyo3::prelude::*;
use pyo3::types::{PyDict, PyFloat, PyInt, PyList, PyString, PyTuple};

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

/// A written day boundary, with optional clock and microseconds. A run
/// of digits between the month and a colon has no such boundary. The
/// versioned caller decides whether it is unambiguous. Date and clock
/// ranges are checked together by datetime, just as for statement_clock.
type Calendar = (u16, u8, u8, u8, u8, u8, u32);

fn calendar(value: &str) -> Option<Calendar> {
    if !(8..=32).contains(&value.len()) {
        return None;
    }
    fn digits(text: &str, least: usize, most: usize) -> Option<u32> {
        if !(least..=most).contains(&text.len()) {
            return None;
        }
        text.bytes().try_fold(0, |acc, b| {
            b.is_ascii_digit().then(|| acc * 10 + u32::from(b - b'0'))
        })
    }
    let (y, rest) = value.split_once(['年', '-', '/', '.'])?;
    let (m, rest) = rest.split_once(['月', '-', '/', '.'])?;
    let year = digits(y, 4, 4)? as u16;
    let month = digits(m, 1, 2)? as u8;
    let (d, time) = if let Some((d, clock)) = rest.split_once('日') {
        (d, clock.strip_prefix([' ', 'T']).unwrap_or(clock))
    } else if let Some(pair) = rest.split_once([' ', 'T']) {
        pair
    } else {
        (rest, "")
    };
    let day = digits(d, 1, 2)? as u8;
    if time.is_empty() {
        return (!value.ends_with(['T', ' '])).then_some((year, month, day, 0, 0, 0, 0));
    }
    let (h, rest) = time.split_once(':')?;
    let hour = digits(h, 1, 2)? as u8;
    let (minutes, second, micros) = if let Some((minutes, tail)) = rest.split_once(':') {
        let (seconds, micros) = if let Some((s, f)) = tail.split_once('.') {
            (s, digits(f, 1, 6)? * 10_u32.pow(6 - f.len() as u32))
        } else {
            (tail, 0)
        };
        (minutes, digits(seconds, 2, 2)? as u8, micros)
    } else {
        (rest, 0, 0)
    };
    Some((
        year,
        month,
        day,
        hour,
        digits(minutes, 2, 2)? as u8,
        second,
        micros,
    ))
}

#[pyfunction]
fn statement_calendar(value: &Bound<'_, PyString>) -> Option<Calendar> {
    calendar(value.to_str().ok()?)
}

#[test]
fn retain_day_boundary() {
    assert_eq!(
        calendar("2040年9月3日21:42:19"),
        Some((2040, 9, 3, 21, 42, 19, 0))
    );
    assert_eq!(
        calendar("2040.9.3T8:55:02.0178"),
        Some((2040, 9, 3, 8, 55, 2, 17800))
    );
    assert_eq!(calendar("2040年3月6日"), Some((2040, 3, 6, 0, 0, 0, 0)));
    for raw in [
        "2040-9-112:05",
        "2040-3-1T",
        "2040年9月3日T",
        "2040-9-1 2:05:03.1234567",
        "2040-9-1 2:+2",
    ] {
        assert_eq!(calendar(raw), None);
    }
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

/// Python's isalnum and casefold preserve these unified ideographs.
/// Even one absent from the complete placeholder vocabulary proves
/// the original spelling has a nonzero core that cannot be a placeholder.
#[pyfunction]
fn outside_placeholders(value: &Bound<'_, PyString>, vocabulary: &str) -> bool {
    value.to_str().is_ok_and(|text| {
        text.chars()
            .any(|ch| matches!(ch, '\u{4e00}'..='\u{9fff}') && !vocabulary.contains(ch))
    })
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

/// A page of decoded CSV rows. Negative results only exclude wordings
/// that cannot occur: the Python declaration and status grammars still
/// decide every hit, including negations, scope and party-written cells.
#[pyfunction]
fn statement_language(rows: &Bound<'_, PyAny>) -> Option<(bool, bool, bool)> {
    let mut declaration = false;
    let mut perspective = false;
    let mut receipt = false;
    for row in rows.cast_exact::<PyList>().ok()?.iter() {
        for cell in row.cast_exact::<PyList>().ok()?.iter() {
            if cell.is_none() {
                continue;
            }
            let text = cell.cast_exact::<PyString>().ok()?.to_str().ok()?;
            if text.is_ascii() {
                continue;
            }
            // Every word of _SIGN_WORDS starts with one of these.
            if text.contains(['正', '负', '負', '符']) {
                perspective = true;
                // looks_like requires a literal sign and a direction in
                // the same cell, even at the boundary of two pages.
                declaration |= text.contains("收入") || text.contains("支出");
            }
            receipt |= text.contains("回执") || text.contains("不作为");
            if declaration && perspective && receipt {
                return Some((true, true, true));
            }
        }
    }
    Some((declaration, perspective, receipt))
}

/// Only skip rows whose original cells cannot contain a declaration.
/// Nonliteral cells (including worksheet errors) and characters requiring
/// Unicode normalization always get the complete versioned reading.
fn any_statement_cell(row: &Bound<'_, PyAny>, possible: fn(&str) -> bool) -> bool {
    let Ok(row) = row.cast_exact::<PyList>() else {
        return true;
    };
    for cell in row.iter() {
        if cell.is_none() {
            continue;
        }
        let Ok(text) = cell.cast_exact::<PyString>() else {
            return true;
        };
        if text.to_str().map_or(true, possible) {
            return true;
        }
    }
    false
}

fn stable_word_char(ch: char) -> bool {
    matches!(ch, '\0'..='\u{7f}' | '¥' | '·' | '\u{3000}'..='\u{3003}' | '\u{4e00}'..='\u{9fff}')
}

/// Necessary markers for table_movement_units._statement, adjacent
/// captions and note-only cues. No unit or conversion factor is inferred.
#[pyfunction]
fn may_state_unit(row: &Bound<'_, PyAny>) -> bool {
    any_statement_cell(row, |text| {
        let mut recent = [0u8; 4];
        for ch in text.chars() {
            if !stable_word_char(ch) {
                return true;
            }
            if python_space(ch) {
                continue;
            }
            // A Chinese scale, measure, note or assignment needs at least one
            // of these characters. Multiplication also permits '*10...'.
            if matches!(
                ch,
                '额' | '額'
                    | '位'
                    | '值'
                    | '计'
                    | '分'
                    | '按'
                    | '以'
                    | '万'
                    | '千'
                    | '数'
                    | '乘'
                    | '大'
                    | '本'
            ) {
                return true;
            }
            if ch.is_ascii() {
                recent.rotate_left(1);
                recent[3] = (ch as u8).to_ascii_lowercase();
                // amount, cent, currency, denominat..., scale, *10/100/...
                if matches!(&recent, b"amou" | b"cent" | b"curr" | b"deno" | b"scal")
                    || &recent[1..] == b"*10"
                {
                    return true;
                }
            } else {
                recent = [0; 4];
            }
        }
        false
    })
}

/// Every party group or free-text party label in an upper heading
/// contains one of 方, 端, 手 or 款. Check the row *after* reconstruction.
#[pyfunction]
fn may_name_party(row: &Bound<'_, PyAny>) -> bool {
    any_statement_cell(row, |text| {
        text.chars()
            .any(|ch| !stable_word_char(ch) || matches!(ch, '方' | '端' | '手' | '款'))
    })
}

/// Ordinary strings only, after row merges. Unrecognized cells including
/// typed workbook errors keep the reader's original presence semantics.
#[pyfunction]
fn statement_row(row: &Bound<'_, PyAny>) -> Option<(usize, usize, bool)> {
    let mut written = 0;
    let mut first = 0;
    let mut possible_total = false;
    for (index, cell) in row.cast_exact::<PyList>().ok()?.iter().enumerate() {
        if cell.is_none() {
            continue;
        }
        let text = cell.cast_exact::<PyString>().ok()?.to_str().ok()?;
        // Python str.strip also treats the four information separators
        // as whitespace. Keep the first cell's physical column.
        if !text.chars().any(|ch| !python_space(ch)) {
            continue;
        }
        if written == 0 {
            first = index;
        }
        written += 1;
        // All four total grammars require 计/計. Within this subset NFKC
        // cannot introduce either. Other ranges require full normalization.
        possible_total |= text.chars().any(|ch| {
            matches!(ch, '计' | '計')
                || !matches!(ch, '\0'..='\u{7f}' | '¥' | '\u{3000}'..='\u{303f}' |
                          '\u{4e00}'..='\u{9fff}' | '\u{ff01}'..='\u{ffef}')
        });
    }
    Some((written, first, possible_total))
}

/// These are the only two ways _value obtains a cell: a source component
/// or a physical column. Prove the referenced values are plain text or
/// absent *after* layout and role changes. Never admit string subclasses
/// (in particular typed worksheet errors), anchored names or typed formulas.
#[pyfunction]
fn statement_literals(row: &Bound<'_, PyAny>, candidates: &Bound<'_, PyAny>) -> bool {
    let (Ok(row), Ok(fields)) = (
        row.cast_exact::<PyList>(),
        candidates.cast_exact::<PyDict>(),
    ) else {
        return false;
    };
    let py = row.py();
    let component = pyo3::intern!(py, "source_component");
    let anchor = pyo3::intern!(py, "owner_name_anchor_indices");
    let column = pyo3::intern!(py, "index");
    for (_, items) in fields.iter() {
        let Ok(items) = items.cast_exact::<PyList>() else {
            return false;
        };
        for item in items.iter() {
            let Ok(item) = item.cast_exact::<PyDict>() else {
                return false;
            };
            let cell = match item.get_item(component) {
                Ok(Some(value)) => value,
                Ok(None) => {
                    if !matches!(item.get_item(anchor), Ok(None)) {
                        return false;
                    }
                    let Ok(Some(index)) = item.get_item(column) else {
                        return false;
                    };
                    if !index.is_exact_instance_of::<PyInt>() {
                        return false;
                    }
                    let Ok(at) = index.extract::<usize>() else {
                        return false;
                    };
                    if at >= row.len() {
                        // A missing trailing cell reads as the empty string.
                        continue;
                    }
                    let Ok(value) = row.get_item(at) else {
                        return false;
                    };
                    value
                }
                Err(_) => return false,
            };
            if !cell.is_none() && !cell.is_exact_instance_of::<PyString>() {
                return false;
            }
        }
    }
    true
}

/// The mapped importer's text columns, kept in bounded pages. Borrow
/// already-clean cells instead of allocating another copy of each string.
/// Mixed workbook objects keep _clean_str and its type-specific behavior.
#[pyfunction]
fn mapped_text<'py>(cells: &Bound<'py, PyList>) -> PyResult<Bound<'py, PyList>> {
    crate::guarded(|| {
        let py = cells.py();
        let result = PyList::empty(py);
        let empty = pyo3::intern!(py, "");
        for cell in cells.iter() {
            if cell.is_none()
                || cell
                    .cast_exact::<PyFloat>()
                    .is_ok_and(|v| v.value().is_nan())
            {
                result.append(empty)?;
                continue;
            }
            let Ok(text) = cell.cast_exact::<PyString>() else {
                return crate::declined();
            };
            let raw = text.to_str().or_else(|_| crate::declined())?;
            let value = raw.trim_matches(python_space);
            if value.is_empty()
                || value.eq_ignore_ascii_case("nan")
                || value.eq_ignore_ascii_case("nat")
                || value.eq_ignore_ascii_case("none")
            {
                result.append(empty)?;
            } else if value.len() == raw.len() {
                result.append(&cell)?;
            } else {
                result.append(value)?;
            }
        }
        Ok(result)
    })
}

fn python_space(ch: char) -> bool {
    ch.is_whitespace() || matches!(ch, '\u{1c}'..='\u{1f}')
}

/// Legacy mappings remove exactly these separators before recognizing
/// a number. No rounding happens here. A missing result requests the
/// original Decimal parser, including signs, parentheses and exponents.
#[pyfunction]
fn mapped_amounts(cells: &Bound<'_, PyList>) -> PyResult<Vec<Option<String>>> {
    crate::guarded(|| {
        let mut result = Vec::new();
        result
            .try_reserve_exact(cells.len())
            .or_else(|_| crate::declined())?;
        for cell in cells.iter() {
            let Ok(text) = cell.cast_exact::<PyString>() else {
                return crate::declined();
            };
            let text = text.to_str().or_else(|_| crate::declined())?;
            let parsed = if text.len() > 80 || text.is_empty() {
                None
            } else if text
                .bytes()
                .all(|c| c.is_ascii_digit() || matches!(c, b'.' | b'+' | b'-'))
            {
                statement_amount(text)
            } else {
                let filtered: String = text
                    .chars()
                    .filter(|c| !matches!(c, ',' | '，' | '￥' | '¥' | ' '))
                    .collect();
                statement_amount(&filtered)
            };
            result.push(parsed);
        }
        Ok(result)
    })
}

/// All header cells and literals in one page must match the first row of
/// the entire run exactly. Do not call user equality on a workbook value,
/// coerce two types or equate an empty string with an absent cell.
fn same_row(left: &Bound<'_, PyAny>, right: &Bound<'_, PyAny>) -> Option<bool> {
    let a = left.cast_exact::<PyTuple>().ok()?;
    let b = right.cast_exact::<PyTuple>().ok()?;
    if a.len() != 2 || b.len() != 2 {
        return None;
    }
    for (x, y) in a.iter().zip(b.iter()) {
        let l = x.cast_exact::<PyTuple>().ok()?;
        let r = y.cast_exact::<PyTuple>().ok()?;
        if l.len() != r.len() {
            return Some(false);
        }
        for (s, t) in l.iter().zip(r.iter()) {
            if s.is_none() && t.is_none() {
                continue;
            }
            if !s.is_exact_instance_of::<PyString>() || !t.is_exact_instance_of::<PyString>() {
                return None;
            }
            if !s.eq(t).ok()? {
                return Some(false);
            }
        }
    }
    Some(true)
}

#[pyfunction]
fn same_statement_page(first: &Bound<'_, PyAny>, rows: &Bound<'_, PyAny>) -> PyResult<bool> {
    crate::guarded(|| {
        let Ok(rows) = rows.cast_exact::<PyList>() else {
            return crate::declined();
        };
        if !(1..=1024).contains(&rows.len()) {
            return crate::declined();
        }
        for row in rows.iter() {
            match same_row(first, &row) {
                Some(true) => (),
                Some(false) => return Ok(false),
                None => return crate::declined(),
            }
        }
        Ok(true)
    })
}

pub(super) fn register(m: &Bound<'_, PyModule>) -> PyResult<()> {
    m.add_function(wrap_pyfunction!(same_statement_page, m)?)?;
    m.add_function(wrap_pyfunction!(mapped_text, m)?)?;
    m.add_function(wrap_pyfunction!(mapped_amounts, m)?)?;
    m.add_function(wrap_pyfunction!(statement_language, m)?)?;
    m.add_function(wrap_pyfunction!(statement_literals, m)?)?;
    m.add_function(wrap_pyfunction!(statement_row, m)?)?;
    m.add_function(wrap_pyfunction!(may_state_unit, m)?)?;
    m.add_function(wrap_pyfunction!(may_name_party, m)?)?;
    m.add_function(wrap_pyfunction!(ascii_placeholder, m)?)?;
    m.add_function(wrap_pyfunction!(outside_placeholders, m)?)?;
    m.add_function(wrap_pyfunction!(wallet_identifier, m)?)?;
    m.add_function(wrap_pyfunction!(statement_amount, m)?)?;
    m.add_function(wrap_pyfunction!(statement_clock, m)?)?;
    m.add_function(wrap_pyfunction!(statement_calendar, m)?)?;
    Ok(())
}
