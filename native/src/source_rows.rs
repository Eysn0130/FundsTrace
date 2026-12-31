//! Read-only original-table primitives. The reader supplies typed display
//! clocks. No originals, dates, money, business decisions or paths are parsed here.
use crate::{declined, guarded};
use pyo3::prelude::*;
use pyo3::types::{PyBytes, PyList, PyString};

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

/// If a byte of the phrase is rare, look for that byte across the whole
/// chunk. The two separators cannot occur in UTF-8. Complete matches can
/// therefore neither cross a cell nor start in a different row. A sample
/// only chooses an algorithm. If the distribution changes, rescan from
/// byte zero using the bounded per-row search.
fn sparse_hits(batch: &[u8], key: &[u8]) -> Option<Vec<u8>> {
    if batch.len() < 4096 || key.is_empty() || key.len() > 64 {
        return None;
    }
    let mut freq = [0u16; 256];
    for &byte in &batch[..2048] {
        freq[byte.to_ascii_lowercase() as usize] += 1;
    }
    let pos = (0..key.len()).min_by_key(|&i| freq[key[i] as usize])?;
    let byte = key[pos];
    if freq[byte as usize] > 8 {
        return None;
    }
    if batch.len() > MAX_ROWS && memchr::memchr_iter(255, batch).count() > MAX_ROWS {
        return None;
    }
    let mut out = Vec::new();
    let (mut base, mut row) = (0usize, 0usize);
    let sites = memchr::memchr2_iter(byte, byte.to_ascii_uppercase(), batch);
    for (seen, at) in sites.enumerate() {
        if seen > batch.len() / 80 {
            return None;
        }
        if at < pos || at - pos < base {
            continue;
        }
        let start = at - pos;
        let end = start + key.len();
        if end > batch.len() || !batch[start..end].eq_ignore_ascii_case(key) {
            continue;
        }
        let before = &batch[base..start];
        row += memchr::memchr_iter(255, before).count();
        let first = memchr::memrchr(255, before).map_or(0, |i| i + 1);
        let col = memchr::memchr_iter(254, &before[first..]).count();
        out.try_reserve(8).ok()?;
        out.extend_from_slice(&(row as u32).to_ne_bytes());
        out.extend_from_slice(&(col as u32).to_ne_bytes());
        base = end + memchr::memchr(255, &batch[end..])? + 1;
        row += 1;
    }
    Some(out)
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
            if let Some(matches) = sparse_hits(batch, &key) {
                return Some(matches);
            }
            // For frequent matches, find row separators in bulk. Literal
            // digits and non-ASCII text have no ASCII case variants.
            let literal = !key.iter().any(u8::is_ascii_lowercase);
            let finder = literal.then(|| memchr::memmem::Finder::new(&key));
            let mut shift = [key.len(); 256];
            for (i, &b) in key[..key.len() - 1].iter().enumerate() {
                shift[b as usize] = key.len() - 1 - i;
                shift[b.to_ascii_uppercase() as usize] = key.len() - 1 - i;
            }
            let mut out = Vec::new();
            let mut first = 0;
            for (i, boundary) in memchr::memchr_iter(255, batch).enumerate() {
                if i >= MAX_ROWS {
                    return None;
                }
                let row = &batch[first..boundary];
                first = boundary + 1;
                let mut found = None;
                if let Some(finder) = &finder {
                    found = finder.find(row);
                } else {
                    let mut end = key.len();
                    while end <= row.len() {
                        let last = row[end - 1];
                        let start = end - key.len();
                        if last.to_ascii_lowercase() == key[key.len() - 1]
                            && row[start..end].eq_ignore_ascii_case(&key)
                        {
                            found = Some(start);
                            break;
                        }
                        end += shift[last as usize];
                    }
                }
                if let Some(start) = found {
                    let col = row[..start].iter().filter(|&&b| b == 254).count();
                    out.try_reserve(8).ok()?;
                    out.extend_from_slice(&(i as u32).to_ne_bytes());
                    out.extend_from_slice(&(col as u32).to_ne_bytes());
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

/// The sort order and search results are host-endian arrays used only in this process.
fn word(raw: &[u8]) -> Option<usize> {
    Some(u32::from_ne_bytes(raw.try_into().ok()?) as usize)
}

fn rows_in(order: &[u8]) -> Option<usize> {
    (order.len() % 4 == 0 && order.len() / 4 <= MAX_ROWS).then_some(order.len() / 4)
}

/// Invert display rank -> physical slot without materializing Python integers.
#[pyfunction]
fn original_ranks<'py>(py: Python<'py>, order: &[u8]) -> PyResult<Bound<'py, PyBytes>> {
    guarded(|| {
        let result = py.detach(move || {
            let n = rows_in(order)?;
            let mut ranks = Vec::new();
            ranks.try_reserve_exact(n * 4).ok()?;
            ranks.resize(n * 4, 255u8);
            for (index, row) in order.chunks_exact(4).enumerate() {
                let slot = word(row)?;
                if slot >= n {
                    return None;
                }
                let entry = &mut ranks[slot * 4..slot * 4 + 4];
                if entry != [255u8; 4] {
                    return None;
                }
                entry.copy_from_slice(&(index as u32).to_ne_bytes());
            }
            Some(ranks)
        });
        match result {
            Some(bytes) => Ok(PyBytes::new(py, &bytes)),
            None => declined(),
        }
    })
    .or_else(|_| declined())
}

/// One first-matching column per physical record. Walk the existing display permutation
/// once, without allocating a Python object per match or sorting the matches again.
fn display_hits(
    order: &[u8],
    headings: &[u8],
    batches: &[(usize, usize, &[u8])],
) -> Option<Vec<u8>> {
    // Column 255 is legal. Use wider markers for missing and already consumed positions.
    const MISS: u16 = 256;
    const CONSUMED: u16 = 257;
    let n = rows_in(order)?;
    if headings.len() % 4 != 0 || headings.len() / 4 > n {
        return None;
    }
    let mut columns = Vec::new();
    columns.try_reserve_exact(n).ok()?;
    columns.resize(n, MISS);
    let mut next = 0;
    let mut count = 0;
    for &(start, end, matches) in batches {
        if start != next
            || start >= end
            || end > n
            || matches.len() % 8 != 0
            || matches.len() / 8 > end - start
        {
            return None;
        }
        let mut previous = None;
        for entry in matches.chunks_exact(8) {
            let slot = word(&entry[..4])?;
            let column = word(&entry[4..])?;
            if previous.is_some_and(|before| before >= slot) || slot >= end - start || column > 255
            {
                return None;
            }
            columns[start + slot] = column as u16;
            previous = Some(slot);
            count += 1;
        }
        next = end;
    }
    if next != n {
        return None;
    }
    let mut previous = None;
    for row in headings.chunks_exact(4) {
        let slot = word(row)?;
        if previous.is_some_and(|before| before >= slot) {
            return None;
        }
        *columns.get_mut(slot)? = MISS;
        previous = Some(slot);
    }
    let mut result = Vec::new();
    result.try_reserve_exact(count * 4).ok()?;
    for (rank, row) in order.chunks_exact(4).enumerate() {
        let col = std::mem::replace(columns.get_mut(word(row)?)?, CONSUMED);
        match col {
            CONSUMED => return None,
            MISS => continue,
            _ => result.extend_from_slice(&(((rank as u32) << 8) | u32::from(col)).to_ne_bytes()),
        }
    }
    Some(result)
}

#[pyfunction]
fn original_hit_order<'py>(
    py: Python<'py>,
    order: &[u8],
    headings: &[u8],
    batches: &Bound<'py, PyList>,
) -> PyResult<Bound<'py, PyBytes>> {
    guarded(|| {
        let Some(n) = rows_in(order) else {
            return declined();
        };
        if batches.len() > n {
            return declined();
        }
        // Keep the immutable bytes alive independently of changes to the Python list
        // while the GIL is released. No reference to the workbook or case is retained.
        let mut owned = Vec::new();
        owned
            .try_reserve_exact(batches.len())
            .map_err(|_| crate::Declined::new_err("batch list"))?;
        for item in batches.iter() {
            owned.push(item.extract::<(usize, usize, Py<PyBytes>)>()?);
        }
        let mut slices = Vec::new();
        slices
            .try_reserve_exact(owned.len())
            .map_err(|_| crate::Declined::new_err("batch views"))?;
        for (start, end, bytes) in &owned {
            slices.push((*start, *end, bytes.as_bytes(py)));
        }
        match py.detach(|| display_hits(order, headings, &slices)) {
            Some(bytes) => Ok(PyBytes::new(py, &bytes)),
            None => declined(),
        }
    })
    .or_else(|_| declined())
}

pub fn register(m: &Bound<'_, PyModule>) -> PyResult<()> {
    m.add_function(wrap_pyfunction!(original_order, m)?)?;
    m.add_function(wrap_pyfunction!(original_plain_rows, m)?)?;
    m.add_function(wrap_pyfunction!(original_decoded_rows, m)?)?;
    m.add_function(wrap_pyfunction!(original_ranks, m)?)?;
    m.add_function(wrap_pyfunction!(original_hit_order, m)?)?;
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

// The registered decoder has already interpreted quoting. Use the exact
// year-first subset of the presentation reader and keep every source byte.
// Reject ambiguous day/month order, adjacent clocks and non-ISO offsets.
fn decoded_clock(input: &[u8]) -> Option<u64> {
    let raw = input.trim_ascii();
    if let Some(value) = view_clock(raw) {
        return Some(value);
    }
    if !(8..=26).contains(&raw.len()) || !matches!(raw[4], b'/' | b'-') {
        return None;
    }
    let sep = raw[4];
    let mut rest = &raw[5..];
    fn field(raw: &mut &[u8], fixed: bool) -> Option<[u8; 2]> {
        let first = *raw.first()?;
        if !first.is_ascii_digit() {
            return None;
        }
        *raw = &raw[1..];
        if raw.first().is_some_and(u8::is_ascii_digit) {
            let second = raw[0];
            *raw = &raw[1..];
            Some([first, second])
        } else if fixed {
            None
        } else {
            Some([b'0', first])
        }
    }
    let mut iso = *b"0000-00-00 00:00:00.000000";
    iso[..4].copy_from_slice(&raw[..4]);
    iso[5..7].copy_from_slice(&field(&mut rest, false)?);
    rest = rest.strip_prefix(&[sep])?;
    iso[8..10].copy_from_slice(&field(&mut rest, false)?);
    if rest.is_empty() {
        return view_clock(&iso[..10]);
    }
    if !matches!(rest[0], b' ' | b'T') {
        return None;
    }
    // The reference uses datetime.fromisoformat on a padded, dashed
    // date. In that branch an hour without its leading zero is invalid.
    let fixed_hour = sep == b'-' && raw.len() - rest.len() == 10;
    rest = &rest[1..];
    iso[11..13].copy_from_slice(&field(&mut rest, fixed_hour)?);
    rest = rest.strip_prefix(b":")?;
    iso[14..16].copy_from_slice(&field(&mut rest, true)?);
    if rest.is_empty() {
        return view_clock(&iso[..19]);
    }
    rest = rest.strip_prefix(b":")?;
    iso[17..19].copy_from_slice(&field(&mut rest, true)?);
    if rest.is_empty() {
        return view_clock(&iso[..19]);
    }
    let fraction = rest.strip_prefix(b".")?;
    if !(1..=6).contains(&fraction.len()) || !fraction.iter().all(u8::is_ascii_digit) {
        return None;
    }
    iso[20..20 + fraction.len()].copy_from_slice(fraction);
    view_clock(&iso)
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

/// Pack cells that the registered CSV decoder has already separated. This
/// code does not choose a dialect, interpret money or discard any record.
#[pyfunction]
fn original_decoded_rows<'py>(
    py: Python<'py>,
    rows: &Bound<'py, PyList>,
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
        let count = rows.len();
        if !(1..=512).contains(&count) || time_col >= 256 {
            return declined();
        }
        let mut packed = Vec::new();
        let mut ends = Vec::new();
        let mut times = Vec::new();
        let mut width: usize = 0;
        let mut bases: u8 = 0;
        packed.try_reserve(count * 64).or_else(|_| declined())?;
        ends.try_reserve_exact(count * 8).or_else(|_| declined())?;
        times.try_reserve_exact(count * 8).or_else(|_| declined())?;
        for cells in rows.iter() {
            let cells = cells.cast_exact::<PyList>().or_else(|_| declined())?;
            if cells.len() > 256 {
                return declined();
            }
            width = width.max(cells.len());
            let start = packed.len();
            let mut clock = 2u64 << 60;
            for (col, cell) in cells.iter().enumerate() {
                let cell = cell.cast_exact::<PyString>().or_else(|_| declined())?;
                let raw = cell.to_str().or_else(|_| declined())?.as_bytes();
                if col == time_col {
                    let Some(when) = decoded_clock(raw) else {
                        return declined();
                    };
                    clock = when;
                }
                // Leave unfamiliar, oversized or partial rows to the original
                // caller. Even a late refusal publishes no bytes or clocks.
                if raw.len() > 1 << 20 || packed.len() - start + raw.len() + 2 > 2 << 20 {
                    return declined();
                }
                packed.try_reserve(raw.len() + 2).or_else(|_| declined())?;
                packed.extend_from_slice(raw);
                packed.push(254);
            }
            if packed.len() >= 4 << 20 {
                return declined();
            }
            packed.try_reserve(1).or_else(|_| declined())?;
            packed.push(255);
            let Some(end) = offset.checked_add(packed.len() as u64) else {
                return declined();
            };
            ends.extend_from_slice(&end.to_ne_bytes());
            times.extend_from_slice(&clock.to_ne_bytes());
            bases |= 1 << (clock >> 60);
        }
        Ok((
            PyBytes::new(py, &packed),
            PyBytes::new(py, &ends),
            PyBytes::new(py, &times),
            width,
            bases,
        ))
    })
    .or_else(|_| declined())
}
