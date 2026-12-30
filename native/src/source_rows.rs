//! Read-only original-table primitives. The reader supplies typed display
//! clocks. No originals, dates, money, business decisions or paths are parsed here.
use crate::{declined, guarded};
use pyo3::prelude::*;
use pyo3::types::PyBytes;

const MAX_ROWS: usize = 1_048_576;

/// A stable order within ONE clock domain/physical region. Native-endian bytes
/// are exchanged in-process only. The physical slot is the final tie break.
#[pyfunction]
fn original_order<'py>(py: Python<'py>, clocks: &[u8]) -> PyResult<Bound<'py, PyBytes>> {
    guarded(|| {
        if clocks.len() % 8 != 0 || clocks.len() / 8 > MAX_ROWS {
            return declined();
        }
        let n = clocks.len() / 8;
        let order = py.detach(move || {
            let mut order = Vec::new();
            order.try_reserve_exact(n).ok()?;
            order.extend((0..n).map(|i| i as u32));
            let key = |i: &u32| {
                let start = *i as usize * 8;
                let mut bytes = [0; 8];
                bytes.copy_from_slice(&clocks[start..start + 8]);
                (u64::from_ne_bytes(bytes), *i)
            };
            if !order.is_sorted_by_key(key) {
                order.sort_unstable_by_key(key);
            }
            Some(order)
        });
        let Some(order) = order else {
            return declined();
        };
        PyBytes::new_with(py, n * 4, |target| {
            for (i, slot) in target.chunks_exact_mut(4).enumerate() {
                slot.copy_from_slice(&order[i].to_ne_bytes());
            }
            Ok(())
        })
    })
    .or_else(|_| declined())
}

/// Every valid UTF-8 cell ends in FE; FF ends a row. Neither sentinel can
/// occur in a UTF-8 code point. Return the first matching column per row.
/// Search uses the same ASCII case-insensitive substring test as Python.
#[pyfunction]
fn original_hits<'py>(
    py: Python<'py>,
    batch: &[u8],
    needle: &[u8],
) -> PyResult<Bound<'py, PyBytes>> {
    guarded(|| {
        if needle.is_empty()
            || std::str::from_utf8(needle).is_err()
            || batch.len() > 4 * 1024 * 1024
            || batch.last() != Some(&255)
        {
            return declined();
        }
        let result = py.detach(move || {
            let key = needle.to_ascii_lowercase();
            // Boyer-Moore-Horspool on the bytes of the phrase. The sentinel
            // check below still walks each row once, independent of matches.
            let mut shift = [key.len(); 256];
            for (i, &b) in key[..key.len() - 1].iter().enumerate() {
                shift[b as usize] = key.len() - 1 - i;
            }
            let mut out = Vec::new();
            let rows = &batch[..batch.len() - 1];
            for (i, row) in rows.split(|&b| b == 255).enumerate() {
                if i >= MAX_ROWS {
                    return None;
                }
                let mut end = key.len();
                while end <= row.len() {
                    let last = row[end - 1].to_ascii_lowercase();
                    let start = end - key.len();
                    if last == key[key.len() - 1] && row[start..end].eq_ignore_ascii_case(&key) {
                        let col = row[..start].iter().filter(|&&b| b == 254).count();
                        out.try_reserve(8).ok()?;
                        out.extend_from_slice(&(i as u32).to_ne_bytes());
                        out.extend_from_slice(&(col as u32).to_ne_bytes());
                        break;
                    }
                    end += shift[last as usize];
                }
            }
            Some(out)
        });
        match result {
            Some(bytes) => Ok(PyBytes::new(py, &bytes)),
            None => declined(),
        }
    })
    .or_else(|_| declined())
}

pub fn register(m: &Bound<'_, PyModule>) -> PyResult<()> {
    m.add_function(wrap_pyfunction!(original_order, m)?)?;
    m.add_function(wrap_pyfunction!(original_plain_rows, m)?)?;
    m.add_function(wrap_pyfunction!(original_hits, m)?)
}

// Accepted only for an unquoted, already-bound UTF-8 source with a single
// time column. A rejected byte or clock returns the entire member to the
// authoritative reader. There is no partial commit and no money conversion.
fn decimal(bytes: &[u8]) -> Option<u64> {
    bytes.iter().try_fold(0u64, |n, &c| {
        if c.is_ascii_digit() {
            Some(n * 10 + (c - b'0') as u64)
        } else {
            None
        }
    })
}

fn view_clock(raw: &[u8]) -> Option<u64> {
    const WALL: u64 = 1 << 60;
    if raw.is_empty() {
        return Some(2 * WALL);
    }
    if raw.len() < 10 || raw[4] != b'-' || raw[7] != b'-' {
        return None;
    }
    let year = decimal(&raw[..4])?;
    let month = decimal(&raw[5..7])? as usize;
    let day = decimal(&raw[8..10])?;
    // Let Python handle the two years in which offsets can cross a calendar
    // boundary, as well as every noncanonical spelling.
    if !(2..=9998).contains(&year) || !(1..=12).contains(&month) {
        return None;
    }
    let leap = year % 4 == 0 && (year % 100 != 0 || year % 400 == 0);
    let lengths = [
        31,
        if leap { 29 } else { 28 },
        31,
        30,
        31,
        30,
        31,
        31,
        30,
        31,
        30,
        31,
    ];
    if day == 0 || day > lengths[month - 1] {
        return None;
    }
    let y = year - 1;
    let before = [0u64, 31, 59, 90, 120, 151, 181, 212, 243, 273, 304, 334];
    let ordinal = y * 365 + y / 4 - y / 100
        + y / 400
        + before[month - 1]
        + u64::from(leap && month > 2)
        + day;
    let mut seconds = ordinal * 86_400;
    let mut micros = 0;
    let mut base = WALL;
    if raw.len() > 10 {
        if raw.len() < 19 || !matches!(raw[10], b' ' | b'T') || raw[13] != b':' || raw[16] != b':' {
            return None;
        }
        let h = decimal(&raw[11..13])?;
        let m = decimal(&raw[14..16])?;
        let s = decimal(&raw[17..19])?;
        if h > 23 || m > 59 || s > 59 {
            return None;
        }
        seconds += h * 3600 + m * 60 + s;
        let mut pos = 19;
        if raw.get(pos) == Some(&b'.') {
            pos += 1;
            let start = pos;
            while raw.get(pos).is_some_and(u8::is_ascii_digit) {
                pos += 1;
            }
            if !(1..=6).contains(&(pos - start)) {
                return None;
            }
            micros = decimal(&raw[start..pos])? * 10u64.pow((6 - (pos - start)) as u32);
        }
        let tail = &raw[pos..];
        if tail == b"Z" {
            base = 0;
        } else if !tail.is_empty() {
            if tail.len() != 6
                || !matches!(tail[0], b'+' | b'-')
                || tail[3] != b':'
                || tail == b"-00:00"
            {
                return None;
            }
            let h = decimal(&tail[1..3])?;
            let m = decimal(&tail[4..])?;
            if h > 23 || m > 59 {
                return None;
            }
            let delta = h * 3600 + m * 60;
            if tail[0] == b'+' {
                seconds -= delta;
            } else {
                seconds += delta;
            }
            base = 0;
        }
    }
    Some(base + seconds * 1_000_000 + micros)
}

fn plain_rows(
    raw: &[u8],
    sep: u8,
    time_col: usize,
    offset: u64,
) -> Option<(Vec<u8>, Vec<u8>, Vec<u8>, usize, u8)> {
    if !matches!(sep, b',' | b'\t' | b';' | b'|')
        || raw.is_empty()
        || raw.len() > 4 * 1024 * 1024
        || time_col >= 256
        || raw.contains(&b'"')
        || std::str::from_utf8(raw).is_err()
    {
        return None;
    }
    let mut packed = Vec::new();
    let mut ends = Vec::new();
    let mut times = Vec::new();
    packed.try_reserve(raw.len()).ok()?;
    let mut max_width = 0;
    let mut bases = 0;
    let mut pieces = raw.split(|&c| c == b'\n').peekable();
    while let Some(part) = pieces.next() {
        if pieces.peek().is_none() && part.is_empty() {
            break;
        }
        let row = part.strip_suffix(b"\r").unwrap_or(part);
        if row.contains(&b'\r') || row.len() > 1024 * 1024 {
            return None;
        }
        let mut stamp = &[][..];
        if !row.is_empty() {
            for (i, value) in row.split(|&c| c == sep).enumerate() {
                if i >= 256 {
                    return None;
                }
                if i == time_col {
                    stamp = value;
                }
                max_width = max_width.max(i + 1);
                packed.extend_from_slice(value);
                packed.push(254);
            }
        }
        packed.push(255);
        let clock = view_clock(stamp)?;
        bases |= 1 << (clock >> 60);
        let end = offset.checked_add(packed.len() as u64)?;
        ends.extend_from_slice(&end.to_ne_bytes());
        times.extend_from_slice(&clock.to_ne_bytes());
        if times.len() / 8 > MAX_ROWS {
            return None;
        }
    }
    Some((packed, ends, times, max_width, bases))
}

#[pyfunction]
fn original_plain_rows<'py>(
    py: Python<'py>,
    raw: &[u8],
    sep: u8,
    time_col: usize,
    offset: u64,
) -> PyResult<(
    Bound<'py, PyBytes>,
    Bound<'py, PyBytes>,
    Bound<'py, PyBytes>,
    usize,
    u8,
)> {
    guarded(|| {
        let result = py.detach(move || plain_rows(raw, sep, time_col, offset));
        let Some((data, ends, times, width, bases)) = result else {
            return declined();
        };
        Ok((
            PyBytes::new(py, &data),
            PyBytes::new(py, &ends),
            PyBytes::new(py, &times),
            width,
            bases,
        ))
    })
    .or_else(|_| declined())
}
