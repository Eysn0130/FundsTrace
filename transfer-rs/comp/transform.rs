//! Bounded reversible, byte-oriented CSV preconditioner for optical part packets.
//! All storage is caller-owned or allocated inside this private module. No imports.
#![no_std]
use core::arch::wasm32::{memory_grow, memory_size};
use core::{ptr, slice};

const LIMIT: usize = 8 * 1024 * 1024 + 153;
const FIELD: usize = 65_535;
const LINES: usize = 262_144;
const COLUMNS: usize = 128;
const CELLS: usize = 2_097_152;
const FRINGE: usize = 262_144;
const HEADER: usize = 24;
// Always write FTC3. Select the decoder strictly from the validated
// envelope magic. Never reinterpret a rejected stream as another version.
const MAGIC: &[u8; 4] = b"FTC3";
const LEGACY: &[u8; 4] = b"FTC2";
const SEP: &[u8] = b",;\t|";
const DICT: u8 = 5;
const TEXT: u8 = 0;
const COPY: u8 = 1;
const DIGITS: u8 = 2;
const MONEY: u8 = 3;
const STAMP: u8 = 4;

fn yes(test: bool) -> Option<()> {
    test.then_some(())
}
fn u32_at(v: &[u8], p: usize) -> Option<usize> {
    Some(u32::from_le_bytes(v.get(p..p + 4)?.try_into().ok()?) as usize)
}
fn set32(v: &mut [u8], p: usize, n: usize) -> Option<()> {
    v.get_mut(p..p + 4)?
        .copy_from_slice(&(n as u32).to_le_bytes());
    Some(())
}
fn packet_start(v: &[u8]) -> Option<usize> {
    let n = *v.first()? as usize;
    let name = v.get(1..1 + n)?;
    let title = core::str::from_utf8(name).ok()?;
    yes(n > 4 && n <= 120 && v.len() > n + 33 && name[n - 4..].eq_ignore_ascii_case(b".csv"))?;
    yes(!title.chars().any(|c|matches!(c,'\0'..='\u{1f}'|'\u{7f}'|'\u{202a}'..='\u{202e}'|'\u{2066}'..='\u{2069}'|'/'|'\\'|':'|'*'|'?'|'"'|'<'|'>'|'|')))?;
    Some(33 + n)
}
// A checksum on the *envelope*, in addition to the existing outer CRC on
// the original and the two SHA-256 checks on part and final file.
// Build the slicing-by-16 tables on the stack. No mutable global state
// or data segment overhead in the mini-program. Isolate this stack frame.
#[inline(never)]
fn crc32(v: &[u8]) -> u32 {
    crc_update(v, 0, &crc_table())
}
type CrcTable = [[u32; 256]; 16];
#[inline(never)]
fn crc_table() -> CrcTable {
    let tab: [[u32; 256]; 16] = {
        let mut t = [[0u32; 256]; 16];
        let mut i = 0;
        while i < 256 {
            let mut b = i as u32;
            let mut k = 0;
            while k < 8 {
                b = (b >> 1) ^ ((b & 1).wrapping_neg() & 0xedb88320);
                k += 1
            }
            t[0][i] = b;
            i += 1;
        }
        let mut r = 1;
        while r < 16 {
            let mut j = 0;
            while j < 256 {
                let a = t[r - 1][j];
                t[r][j] = t[0][a as u8 as usize] ^ (a >> 8);
                j += 1
            }
            r += 1
        }
        t
    };
    tab
}

#[inline(never)]
fn crc_update(v: &[u8], prior: u32, tab: &CrcTable) -> u32 {
    let mut value = !prior;
    let mut chunks = v.chunks_exact(16);
    for q in &mut chunks {
        let a = (u32::from_le_bytes([q[0], q[1], q[2], q[3]]) ^ value).to_le_bytes();
        value = tab[15][a[0] as usize]
            ^ tab[14][a[1] as usize]
            ^ tab[13][a[2] as usize]
            ^ tab[12][a[3] as usize]
            ^ tab[11][q[4] as usize]
            ^ tab[10][q[5] as usize]
            ^ tab[9][q[6] as usize]
            ^ tab[8][q[7] as usize]
            ^ tab[7][q[8] as usize]
            ^ tab[6][q[9] as usize]
            ^ tab[5][q[10] as usize]
            ^ tab[4][q[11] as usize]
            ^ tab[3][q[12] as usize]
            ^ tab[2][q[13] as usize]
            ^ tab[1][q[14] as usize]
            ^ tab[0][q[15] as usize]
    }
    for &b in chunks.remainder() {
        value = (value >> 8) ^ tab[0][(b ^ (value as u8)) as usize]
    }
    !value
}
struct Write<'a> {
    v: &'a mut [u8],
    p: usize,
}
impl Write<'_> {
    #[inline]
    fn add(&mut self, v: &[u8]) -> Option<()> {
        let end = self.p + v.len();
        self.v.get_mut(self.p..end)?.copy_from_slice(v);
        self.p = end;
        Some(())
    }
    #[inline]
    fn one(&mut self, b: u8) -> Option<()> {
        *self.v.get_mut(self.p)? = b;
        self.p += 1;
        Some(())
    }
    fn word(&mut self, x: usize) -> Option<()> {
        self.add(&(x as u32).to_le_bytes())
    }
    #[inline]
    fn binary(&mut self, n: u64, width: usize) -> Option<()> {
        self.add(&n.to_le_bytes()[..width])
    }
    fn varint(&mut self, mut n: u64) -> Option<()> {
        while n >= 128 {
            self.one((n as u8) | 128)?;
            n >>= 7
        }
        self.one(n as u8)
    }
    #[inline]
    fn padded(&mut self, n: u64, width: usize) -> Option<()> {
        let v = self.v.get_mut(self.p..self.p + width)?;
        ascii(v, n)?;
        self.p += width;
        Some(())
    }
    fn decimal(&mut self, x: u64, scale: usize) -> Option<()> {
        let n = x >> 1;
        if x & 1 == 1 {
            self.one(b'-')?
        }
        let len = (if n == 0 { 1 } else { n.ilog10() as usize + 1 }).max(scale + 1);
        let end = self.p + len + 1;
        let v = self.v.get_mut(self.p..end)?;
        ascii(&mut v[..len], n)?;
        v.copy_within(len - scale..len, len - scale + 1);
        v[len - scale] = b'.';
        self.p = end;
        Some(())
    }
}
// Write two digits per division, including leading zero pairs. Reject
// overflows exactly as the scalar loop does. No unchecked table accesses.
const TWO_DIGITS: [[u8; 2]; 100] = {
    let mut a = [[0u8; 2]; 100];
    let mut i = 0;
    while i < 100 {
        a[i] = [b'0' + (i / 10) as u8, b'0' + (i % 10) as u8];
        i += 1;
    }
    a
};
#[inline]
fn ascii(buf: &mut [u8], mut n: u64) -> Option<()> {
    let mut pairs = buf.rchunks_exact_mut(2);
    for pair in &mut pairs {
        pair.copy_from_slice(&TWO_DIGITS[(n % 100) as usize]);
        n /= 100;
    }
    if let Some(first) = pairs.into_remainder().first_mut() {
        yes(n < 10)?;
        *first = b'0' + n as u8;
    } else {
        yes(n == 0)?
    }
    Some(())
}
#[derive(Clone, Copy)]
struct Read<'a> {
    v: &'a [u8],
}
impl<'a> Read<'a> {
    #[inline]
    fn take(&mut self, n: usize) -> Option<&'a [u8]> {
        let (x, rest) = self.v.split_at_checked(n)?;
        self.v = rest;
        Some(x)
    }
    #[inline]
    fn one(&mut self) -> Option<u8> {
        let (x, r) = self.v.split_first()?;
        self.v = r;
        Some(*x)
    }
    fn word(&mut self) -> Option<usize> {
        u32_at(self.take(4)?, 0)
    }
    #[inline]
    fn binary(&mut self, n: usize) -> Option<u64> {
        // Unaligned reads are valid on WASM. Mask any bytes outside this value.
        // The final short window is copied into a local zero-padded word.
        if self.v.len() >= 8 && (1..=8).contains(&n) {
            let bits = u64::from_le_bytes(self.v[..8].try_into().ok()?);
            self.v = &self.v[n..];
            return Some(bits & (u64::MAX >> (8 * (8 - n))));
        }
        let mut v = [0; 8];
        v.get_mut(..n)?.copy_from_slice(self.take(n)?);
        Some(u64::from_le_bytes(v))
    }
    fn varint(&mut self) -> Option<u64> {
        let mut n = 0;
        for k in (0..42).step_by(7) {
            let b = self.one()?;
            n |= ((b & 127) as u64) << k;
            if b < 128 {
                yes(k == 0 || b != 0)?;
                return Some(n);
            }
        }
        None
    }
}
// Return the first separator outside quotes. The quotes are kept verbatim.
// Embedded newlines, bare quotes, NULs and ragged rows opt out.
fn field_len(v: &[u8], sep: u8) -> Option<usize> {
    let mut i = 0;
    if v.first() == Some(&b'"') {
        i = 1;
        loop {
            let b = *v.get(i)?;
            i += 1;
            if b == b'"' {
                if v.get(i) == Some(&b'"') {
                    i += 1;
                    continue;
                }
                yes(i == v.len() || v[i] == sep)?;
                break;
            }
            if matches!(b, 0 | b'\r' | b'\n') {
                return None;
            }
        }
    } else {
        while i < v.len() {
            let b = v[i];
            if b == sep {
                break;
            }
            if matches!(b, b'"' | 0 | b'\r' | b'\n') {
                return None;
            }
            i += 1;
        }
    }
    yes(i <= FIELD)?;
    Some(i)
}
fn detect(first: &[u8]) -> Option<(u8, usize)> {
    let mut best = None;
    let mut max = 1;
    let mut equal = false;
    for &sep in SEP {
        let mut count = 0;
        let mut input = first;
        loop {
            let Some(end) = field_len(input, sep) else {
                count = 0;
                break;
            };
            count += 1;
            if end == input.len() {
                break;
            }
            input = &input[end + 1..]
        }
        if count > max {
            best = Some((sep, count));
            max = count;
            equal = false
        } else if count == max {
            equal = true
        }
    }
    yes(!equal && max <= COLUMNS)?;
    best
}
struct Table<'a> {
    v: &'a [u8],
    ends: &'a [u32],
    first: usize,
    last: usize,
    cols: usize,
    rows: usize,
    sep: u8,
    eol: usize,
}
impl<'a> Table<'a> {
    #[inline]
    fn cell(&self, row: usize, col: usize) -> &'a [u8] {
        let i = row * self.cols + col;
        let start = if i == 0 {
            self.first
        } else {
            self.ends[i - 1] as usize + if col == 0 { self.eol } else { 1 }
        };
        &self.v[start..self.ends[i] as usize]
    }
    fn scan(v: &'a [u8], ends: &'a mut [u32]) -> Option<Self> {
        let start = packet_start(v)?;
        let first = start + v[start..].iter().position(|&b| b == 10)? + 1;
        let last = first + v[first..].iter().rposition(|&b| b == 10)? + 1;
        yes(first - start <= FRINGE && v.len() - last <= FRINGE)?;
        let mut p = first;
        let (mut rows, mut cols, mut sep, mut eol) = (0, 0, 0, 0);
        while p < last {
            let end = p + v[p..last].iter().position(|&b| b == 10)?;
            yes(end > p && end - p <= FRINGE)?;
            let cr = usize::from(v[end - 1] == 13);
            let line = &v[p..end - cr];
            if rows == 0 {
                (sep, cols) = detect(line)?;
                eol = 1 + cr
            }
            yes(cr + 1 == eol && rows < LINES && (rows + 1) * cols <= ends.len())?;
            let mut at = 0;
            for col in 0..cols {
                at += field_len(line.get(at..)?, sep)?;
                yes((at == line.len()) == (col + 1 == cols))?;
                ends[rows * cols + col] = (p + at) as u32;
                at += 1;
            }
            p = end + 1;
            rows += 1
        }
        yes(rows >= 4)?;
        Some(Table {
            v,
            ends,
            first,
            last,
            cols,
            rows,
            sep,
            eol,
        })
    }
}
#[inline]
fn number(v: &[u8]) -> Option<u64> {
    if v.is_empty() || v.len() > 19 {
        return None;
    }
    let mut n = 0;
    for &b in v {
        let d = b.wrapping_sub(b'0');
        if d > 9 {
            return None;
        }
        n = n * 10 + d as u64
    }
    Some(n)
}
// One run of decimal digits, with optional fixed byte prefixes/suffixes.
fn affixes(v: &[u8]) -> Option<(&[u8], &[u8])> {
    let prefix = v.iter().position(u8::is_ascii_digit)?;
    let suffix = v.iter().rposition(u8::is_ascii_digit)? + 1;
    yes(prefix <= 48
        && v.len() - suffix <= 48
        && suffix - prefix <= 34
        && v[prefix..suffix].iter().all(u8::is_ascii_digit))?;
    Some((&v[..prefix], &v[suffix..]))
}
fn digits<'a>(v: &'a [u8], a: &[u8], b: &[u8]) -> Option<&'a [u8]> {
    let d = v.strip_prefix(a)?.strip_suffix(b)?;
    yes((1..=34).contains(&d.len()) && d.iter().all(u8::is_ascii_digit))?;
    Some(d)
}
#[inline]
fn width(n: usize) -> usize {
    (n * 3322).div_ceil(8000)
}
fn cents(v: &[u8], scale: usize) -> Option<u64> {
    let neg = usize::from(v.first() == Some(&b'-'));
    let x = &v[neg..];
    if x.len() < scale + 2 || x.len() > 19 {
        return None;
    }
    let dot = x.len() - 1 - scale;
    if x[dot] != b'.' || (dot > 1 && x[0] == b'0') {
        return None;
    }
    let mut n = 0;
    for (i, &b) in x.iter().enumerate() {
        if i != dot {
            let d = b.wrapping_sub(b'0');
            if d > 9 {
                return None;
            }
            n = n * 10 + d as u64
        }
    }
    Some(n * 2 + neg as u64)
}
fn datefmt(x: &[u8]) -> Option<u8> {
    yes(matches!(x.len(), 10 | 19) && matches!(x[4], b'-' | b'/') && x[7] == x[4])?;
    Some(
        u8::from(x[4] == b'/')
            + if x.len() == 10 {
                0
            } else {
                match x[10] {
                    b' ' => 2,
                    b'T' => 4,
                    _ => return None,
                }
            },
    )
}
fn stamp(x: &[u8], fmt: u8) -> Option<i64> {
    yes(datefmt(x)? == fmt)?;
    let year = number(&x[..4])?;
    let month = number(&x[5..7])?;
    let day = number(&x[8..10])?;
    yes((1..=12).contains(&month) && (1..=31).contains(&day))?;
    let date = ((year * 13 + month) * 32 + day) as i64;
    if x.len() == 10 {
        return Some(date);
    }
    yes(x[13] == b':' && x[16] == b':')?;
    let h = number(&x[11..13])?;
    let m = number(&x[14..16])?;
    let s = number(&x[17..19])?;
    yes(h < 24 && m < 60 && s < 60)?;
    Some(date * 86400 + (h * 3600 + m * 60 + s) as i64)
}
fn unstamp(x: i64, fmt: u8, w: &mut Write) -> Option<()> {
    yes(x >= 0)?;
    let sec = x as u64;
    let date = if fmt < 2 { sec } else { sec / 86400 };
    let day = date % 32;
    let month = (date / 32) % 13;
    yes(day > 0 && month > 0)?;
    let d = if fmt & 1 == 1 { b'/' } else { b'-' };
    let year = date / (32 * 13);
    yes(year < 10000)?;
    let n = if fmt < 2 { 10 } else { 19 };
    let text = w.v.get_mut(w.p..w.p + n)?;
    let y = year as usize;
    text[2..4].copy_from_slice(&TWO_DIGITS[y % 100]);
    text[..2].copy_from_slice(&TWO_DIGITS[y / 100]);
    text[4] = d;
    text[5..7].copy_from_slice(&TWO_DIGITS[month as usize]);
    text[7] = d;
    text[8..10].copy_from_slice(&TWO_DIGITS[day as usize]);
    if fmt >= 2 {
        let daysec = (sec % 86400) as usize;
        text[10] = if fmt < 4 { b' ' } else { b'T' };
        text[11..13].copy_from_slice(&TWO_DIGITS[daysec / 3600]);
        text[13] = b':';
        text[14..16].copy_from_slice(&TWO_DIGITS[daysec / 60 % 60]);
        text[16] = b':';
        text[17..19].copy_from_slice(&TWO_DIGITS[daysec % 60]);
    }
    w.p += n;
    Some(())
}
fn stamp_column(t: &Table, j: usize, w: &mut Write) -> Option<()> {
    let fmt = datefmt(t.cell(0, j))?;
    w.one(fmt)?;
    let mut prev = 0;
    for i in 0..t.rows {
        let n = stamp(t.cell(i, j), fmt)?;
        let d = n - prev;
        w.varint(((d << 1) ^ (d >> 63)) as u64)?;
        prev = n
    }
    Some(())
}

// Store low-cardinality Unicode wholes in an in-band alphabet. The zero
// token terminates a field. Byte values of each scalar survive intact.
const ALPHABET: u8 = 7;
fn alphabet(t: &Table, j: usize, w: &mut Write) -> Option<()> {
    let mut slot = [0u8; 512];
    let mut words = [[0u8; 5]; 255];
    let (mut count, mut plain) = (0, 0);
    let start = w.p;
    for r in 0..t.rows {
        let cell = t.cell(r, j);
        plain += cell.len() + 1;
        let text = core::str::from_utf8(cell).ok()?;
        for ch in text.chars() {
            let hash = (ch as u32).wrapping_mul(2654435761) >> 23;
            let mut token = [0u8; 5];
            token[0] = ch.encode_utf8(&mut token[1..]).len() as u8;
            let mut value = 0;
            for d in 0..12 {
                let at = (hash as usize + d) & 511;
                let id = slot[at];
                if id == 0 {
                    yes(count < 255)?;
                    words[count] = token;
                    count += 1;
                    value = count as u8;
                    slot[at] = value;
                    break;
                }
                if words[id as usize - 1] == token {
                    value = id;
                    break;
                }
            }
            yes(value != 0)?;
            w.one(value)?
        }
        w.one(0)?
    }
    yes(count > 0 && w.p - start + 1 + count * 5 < plain - plain / 8)?;
    let end = w.p;
    w.one(count as u8)?;
    for word in &words[..count] {
        w.add(word)?
    }
    w.v[start..w.p].rotate_left(end - start);
    Some(())
}
fn lane_put(buf: &mut [u8], row: usize, rows: usize, n: u64) {
    for (i, &b) in n.to_le_bytes()[..buf.len() / rows].iter().enumerate() {
        buf[i * rows + row] = b
    }
}
fn lane_get(buf: &[u8], row: usize, rows: usize) -> u64 {
    let mut n = [0; 8];
    for (i, b) in n[..buf.len() / rows].iter_mut().enumerate() {
        *b = buf[i * rows + row]
    }
    u64::from_le_bytes(n)
}
fn digit_column(t: &Table, j: usize, w: &mut Write) -> Option<()> {
    let z = t.cell(0, j);
    let (a, b) = affixes(z)?;
    let mut fixed = z.len() - a.len() - b.len();
    for i in 1..t.rows {
        let x = digits(t.cell(i, j), a, b)?;
        if x.len() != fixed {
            fixed = 0
        }
    }
    w.one(a.len() as u8)?;
    w.one(b.len() as u8)?;
    w.one(fixed as u8)?;
    w.add(a)?;
    w.add(b)?;
    if fixed > 19 {
        let h = fixed - 15;
        let hbytes = t.rows * width(h);
        let end = w.p + hbytes + t.rows * width(15);
        let (hi, lo) = w.v.get_mut(w.p..end)?.split_at_mut(hbytes);
        for i in 0..t.rows {
            let v = t.cell(i, j);
            let digits = &v[a.len()..v.len() - b.len()];
            lane_put(hi, i, t.rows, number(&digits[..h])?);
            lane_put(lo, i, t.rows, number(&digits[h..])?);
        }
        w.p = end;
        return Some(());
    }
    for i in 0..t.rows {
        let v = t.cell(i, j);
        let digits = &v[a.len()..v.len() - b.len()];
        if fixed == 0 {
            w.one(digits.len() as u8)?
        }
        let mut body = digits;
        if body.len() > 19 {
            let (head, tail) = body.split_at(body.len() - 15);
            w.binary(number(head)?, width(head.len()))?;
            body = tail;
        }
        w.binary(number(body)?, width(body.len()))?;
    }
    Some(())
}
fn money_column(t: &Table, j: usize, w: &mut Write) -> Option<()> {
    let v = t.cell(0, j);
    let scale = v.len() - 1 - v.iter().position(|&q| q == b'.')?;
    yes((1..=12).contains(&scale))?;
    let mut mx = 0;
    for i in 0..t.rows {
        mx = mx.max(cents(t.cell(i, j), scale)?)
    }
    let k = (64 - mx.leading_zeros() as usize).div_ceil(8).max(1);
    w.one(scale as u8)?;
    w.one(k as u8)?;
    let end = w.p + t.rows * k;
    let dst = w.v.get_mut(w.p..end)?;
    for i in 0..t.rows {
        lane_put(dst, i, t.rows, cents(t.cell(i, j), scale)?)
    }
    w.p = end;
    Some(())
}
// A compact, per-column dictionary, ordered by first occurrence. Short
// probes keep collision-heavy input bounded. Nothing survives this packet.
fn key_hash(v: &[u8]) -> usize {
    let mut h = 2166136261u32;
    for &b in v {
        h = (h ^ b as u32).wrapping_mul(16777619)
    }
    (h ^ (h >> 16)) as usize
}
fn dict_column(t: &Table, j: usize, w: &mut Write) -> Option<()> {
    let mut lookup = [0u8; 512];
    let mut words = [&[][..]; 255];
    let (mut count, mut sum) = (0, 0);
    let start = w.p;
    // Record individual indices temporarily in the output. Dictionary labels
    // and bit-packed IDs replace them in a second, bounded pass.
    for i in 0..t.rows {
        let cell = t.cell(i, j);
        let hash = key_hash(cell);
        let mut value = 0;
        for off in 0..12 {
            let slot = (hash + off) & 511;
            let id = lookup[slot];
            if id == 0 {
                count += 1;
                sum += cell.len();
                yes(count <= 255 && sum <= 65535)?;
                words[count - 1] = cell;
                value = count as u8;
                lookup[slot] = value;
                break;
            }
            if cell == words[id as usize - 1] {
                value = id;
                break;
            }
        }
        yes(value > 0)?;
        w.one(value - 1)?
    }
    yes(count > 1 && count * 3 <= t.rows)?;
    let width = (usize::BITS - (count - 1).leading_zeros()) as usize;
    let mut shift = 0;
    let mut cache = 0usize;
    w.p = start;
    for i in 0..t.rows {
        cache |= (w.v[start + i] as usize) << shift;
        shift += width;
        if shift >= 8 {
            w.one(cache as u8)?;
            shift -= 8;
            cache >>= 8
        }
    }
    if shift > 0 {
        w.one(cache as u8)?
    }
    let end = w.p;
    w.one(count as u8)?;
    let mut top = 0u16;
    for cell in &words[..count] {
        top += cell.len() as u16;
        w.add(&top.to_le_bytes())?
    }
    for cell in &words[..count] {
        w.add(cell)?
    }
    w.v[start..w.p].rotate_left(end - start);
    Some(())
}
fn offset(v: &[u8], id: usize) -> Option<usize> {
    if id == 0 {
        return Some(0);
    }
    let n = id * 2;
    Some(u16::from_le_bytes(v.get(n - 2..n)?.try_into().ok()?) as usize)
}

// Optional predictor for any two equally scaled numeric columns with a
// previously seen key. A hash collision merely costs an explicit value.
// Exact literals are always available. A packet can use one predictor.
const PRED: u8 = 6;
const SLOTS: usize = 65536;
static mut HISTORY: [u64; SLOTS] = [0; SLOTS];
fn predict_column(t: &Table, j: usize, w: &mut Write, kinds: &[u8]) -> Option<()> {
    yes(!kinds.contains(&PRED) && t.rows >= 1024)?;
    let money = kinds.iter().rposition(|&k| k == MONEY)?;
    let key = kinds.iter().position(|&k| k == DIGITS)?;
    let a = t.cell(0, j);
    let scale = a.len() - 1 - a.iter().position(|&x| x == b'.')?;
    yes((1..=12).contains(&scale))?;
    let mut mx = 0;
    for i in 0..t.rows {
        mx = mx.max(cents(t.cell(i, j), scale)?)
    }
    let bytes = (64 - mx.leading_zeros() as usize).div_ceil(8).max(1);
    w.add(&[key as u8, money as u8, scale as u8, bytes as u8])?;
    let p = w.p;
    w.p += t.rows.div_ceil(4);
    w.v.get_mut(p..w.p)?.fill(0);
    let seen = unsafe { &mut *ptr::addr_of_mut!(HISTORY) };
    seen.fill(u64::MAX);
    let mut hits = 0;
    for i in 0..t.rows {
        let slot = key_hash(t.cell(i, key)) & (SLOTS - 1);
        let prev = seen[slot];
        let diff = cents(t.cell(i, money), scale)?;
        let val = cents(t.cell(i, j), scale)?;
        let code = if (prev | diff | val) & 1 != 0 {
            0
        } else if prev + diff == val {
            1
        } else if val + diff == prev {
            2
        } else {
            0
        };
        if code == 0 {
            w.binary(val, bytes)?
        } else {
            hits += 1;
            w.v[p + i / 4] |= code << ((i % 4) * 2)
        }
        seen[slot] = val
    }
    yes(bytes * hits > t.rows / 3 + 4)
}
fn undo_predict(c: &mut Column<'_>, w: &mut Write<'_>, starts: &[usize], row: usize) -> Option<()> {
    let key = c.a[0] as usize;
    let amount = c.a[1] as usize;
    let k = &w.v[starts[key]..starts[key + 1] - 1];
    let delta = cents(&w.v[starts[amount]..starts[amount + 1] - 1], c.n)?;
    let seen = unsafe { &mut *ptr::addr_of_mut!(HISTORY) };
    let slot = key_hash(k) & (SLOTS - 1);
    let prev = seen[slot];
    let code = (c.b[row / 4] >> ((row % 4) * 2)) & 3;
    if code > 0 {
        yes((prev | delta) & 1 == 0)?
    }
    let val = match code {
        0 => c.body.binary(c.k)?,
        1 => prev.checked_add(delta)?,
        2 => prev.checked_sub(delta)?,
        _ => return None,
    };
    yes(val < 2_000_000_000_000_000_000)?;
    seen[slot] = val;
    w.decimal(val, c.n)
}

fn column(t: &Table, j: usize, w: &mut Write, kinds: &mut [u8]) -> Option<()> {
    let start = w.p;
    w.one(TEXT)?;
    w.word(0)?;
    let p = w.p;
    let first = t.cell(0, j);
    let mut kind = TEXT;
    if (1..t.rows).all(|i| t.cell(i, j) == first) {
        kind = COPY;
        w.add(first)?;
    } else {
        for k in [DICT, STAMP, DIGITS, PRED, MONEY, ALPHABET] {
            w.p = p;
            let ok = match k {
                ALPHABET => alphabet(t, j, w),
                PRED => predict_column(t, j, w, &kinds[..j]),
                DICT => dict_column(t, j, w),
                STAMP => stamp_column(t, j, w),
                DIGITS => digit_column(t, j, w),
                _ => money_column(t, j, w),
            };
            if ok.is_some() {
                kind = k;
                break;
            }
        }
        if kind == TEXT {
            w.p = p;
            for i in 0..t.rows {
                w.add(t.cell(i, j))?;
                w.one(b'\n')?
            }
        }
    }
    kinds[j] = kind;
    w.v[start] = kind;
    set32(w.v, start + 1, w.p - p)
}
fn pack_csv(src: &[u8], out: &mut [u8], ends: &mut [u32]) -> Option<usize> {
    let t = Table::scan(src, ends)?;
    let mut w = Write { v: out, p: 0 };
    w.add(MAGIC)?;
    w.word(src.len())?;
    w.word(t.first)?;
    w.word(src.len() - t.last)?;
    w.word(t.rows)?;
    w.add(&(t.cols as u16).to_le_bytes())?;
    w.one(t.sep)?;
    w.one(t.eol as u8)?;
    w.add(&src[..t.first])?;
    w.add(&src[t.last..])?;
    let mut kinds = [TEXT; COLUMNS];
    for j in 0..t.cols {
        column(&t, j, &mut w, &mut kinds)?
    }
    let crc = crc32(&w.v[..w.p]);
    w.word(crc as usize)?;
    yes(w.p < src.len())?;
    Some(w.p)
}

#[derive(Clone, Copy)]
struct Column<'a> {
    lanes: &'a [u8],
    kind: u8,
    body: Read<'a>,
    a: &'a [u8],
    b: &'a [u8],
    n: usize,
    k: usize,
    prev: i64,
}
const EMPTY: Column<'static> = Column {
    lanes: &[],
    kind: TEXT,
    body: Read { v: &[] },
    a: &[],
    b: &[],
    n: 0,
    k: 0,
    prev: 0,
};
impl<'a> Column<'a> {
    fn parse(r: &mut Read<'a>, sep: u8, rows: usize, legacy: bool) -> Option<Self> {
        let kind = r.one()?;
        let len = r.word()?;
        yes(!legacy || kind <= PRED)?;
        let mut c = Self {
            kind,
            body: Read { v: r.take(len)? },
            ..EMPTY
        };
        match kind {
            DICT => {
                let count = c.body.one()? as usize;
                yes(count > 1 && count * 3 <= rows)?;
                c.a = c.body.take(count * 2)?;
                c.b = c.body.take(offset(c.a, count)?)?;
                for i in 0..count {
                    let v = c.b.get(offset(c.a, i)?..offset(c.a, i + 1)?)?;
                    yes(field_len(v, sep)? == v.len())?
                }
                c.n = (usize::BITS - (count - 1).leading_zeros()) as usize;
                let bits = rows * c.n;
                yes(c.body.v.len() == bits.div_ceil(8))?;
                if bits % 8 != 0 {
                    yes((*c.body.v.last()?) >> (bits % 8) == 0)?
                }
            }
            PRED => {
                c.a = c.body.take(2)?;
                c.n = c.body.one()? as usize;
                c.k = c.body.one()? as usize;
                yes((1..=12).contains(&c.n) && (1..=8).contains(&c.k))?;
                c.b = c.body.take(rows.div_ceil(4))?;
                if rows % 4 != 0 {
                    yes(*c.b.last()? >> (2 * (rows % 4)) == 0)?
                }
            }
            ALPHABET => {
                let count = c.body.one()? as usize;
                yes(count > 0)?;
                c.a = c.body.take(count * 5)?;
                c.k = 1;
                for token in c.a.chunks_exact(5) {
                    // Valid multibyte UTF-8 scalars contain no ASCII delimiter.
                    if token[0] == 1 && (token[1] == sep || matches!(token[1], b'"' | 0 | 10 | 13))
                    {
                        c.k = 0;
                    }
                    let len = token[0] as usize;
                    yes((1..=4).contains(&len))?;
                    let text = core::str::from_utf8(&token[1..=len]).ok()?;
                    yes(text.chars().count() == 1 && token[len + 1..].iter().all(|&v| v == 0))?
                }
                yes(c.body.v.len() >= rows)?;
            }
            TEXT => yes(len >= rows)?,
            COPY => {
                c.a = c.body.take(len)?;
                yes(field_len(c.a, sep)? == len)?
            }
            STAMP => {
                c.n = c.body.one()? as usize;
                yes(c.n <= 5 && len >= 1 + rows)?
            }
            DIGITS => {
                let a = c.body.one()? as usize;
                let b = c.body.one()? as usize;
                c.n = c.body.one()? as usize;
                yes(c.n <= 34 && a <= 48 && b <= 48)?;
                c.a = c.body.take(a)?;
                c.b = c.body.take(b)?;
                // The middle always contains 1..34 ASCII digits, none of
                // which can terminate, open, escape, or split a field. Check
                // the fixed surrounding syntax once for the entire column.
                // Even the longest field is bounded by 48 + 34 + 48.
                if a + b > 0 {
                    let mut field = [b'0'; 97];
                    field[..a].copy_from_slice(c.a);
                    field[a + 1..a + b + 1].copy_from_slice(c.b);
                    yes(field_len(&field[..a + b + 1], sep)? == a + b + 1)?;
                }
                yes(c.body.v.len() >= rows)?;
                if !legacy && c.n > 19 {
                    c.k = rows;
                    c.lanes = c.body.take(rows * (width(c.n - 15) + width(15)))?;
                }
            }
            MONEY => {
                c.n = c.body.one()? as usize;
                c.k = c.body.one()? as usize;
                yes((1..=12).contains(&c.n)
                    && (1..=8).contains(&c.k)
                    && c.body.v.len() == rows * c.k)?;
                if !legacy {
                    c.lanes = c.body.take(rows * c.k)?
                }
            }
            _ => return None,
        }
        Some(c)
    }
    #[inline]
    fn cell(&mut self, w: &mut Write, sep: u8) -> Option<()> {
        match self.kind {
            TEXT => {
                let n = self.body.v.iter().position(|&b| b == 10)?;
                let v = self.body.take(n + 1)?;
                yes(field_len(&v[..n], sep)? == n)?;
                w.add(&v[..n])?
            }
            COPY => w.add(self.a)?,
            ALPHABET => {
                let start = w.p;
                let mut p = w.p;
                let mut used = 0;
                for &id in self.body.v {
                    used += 1;
                    if id == 0 {
                        break;
                    }
                    let id = id as usize;
                    let token = self.a.get((id - 1) * 5..id * 5)?;
                    let len = token[0] as usize;
                    // Copy the already validated zero-padded token in one write
                    // if possible. Following fields overwrite padding. At the
                    // end of the destination only copy the actual token bytes.
                    yes(p - start + len <= FIELD)?;
                    if let Some(slot) = w.v.get_mut(p..p + 4) {
                        slot.copy_from_slice(&token[1..5]);
                    } else {
                        w.v.get_mut(p..p + len)?.copy_from_slice(&token[1..=len]);
                    }
                    p += len;
                }
                yes(used > 0 && self.body.v[used - 1] == 0)?;
                self.body.v = &self.body.v[used..];
                if self.k == 0 {
                    yes(field_len(&w.v[start..p], sep)? == p - start)?
                }
                w.p = p;
            }
            DICT => {
                if self.k < self.n {
                    self.prev |= (self.body.one()? as i64) << self.k;
                    self.k += 8;
                }
                let id = self.prev as usize & ((1 << self.n) - 1);
                self.prev >>= self.n;
                self.k -= self.n;
                w.add(self.b.get(offset(self.a, id)?..offset(self.a, id + 1)?)?)?
            }
            STAMP => {
                let raw = self.body.varint()?;
                self.prev = self
                    .prev
                    .checked_add(((raw >> 1) as i64) ^ -((raw & 1) as i64))?;
                unstamp(self.prev, self.n as u8, w)?
            }
            DIGITS => {
                w.add(self.a)?;
                let mut n = if self.n == 0 {
                    self.body.one()? as usize
                } else {
                    self.n
                };
                yes((1..=34).contains(&n))?;
                if !self.lanes.is_empty() {
                    let (hi, lo) = self.lanes.split_at(self.k * width(n - 15));
                    w.padded(lane_get(hi, self.prev as usize, self.k), n - 15)?;
                    w.padded(lane_get(lo, self.prev as usize, self.k), 15)?;
                    self.prev += 1;
                } else {
                    if n > 19 {
                        let h = n - 15;
                        w.padded(self.body.binary(width(h))?, h)?;
                        n = 15
                    }
                    w.padded(self.body.binary(width(n))?, n)?;
                }
                w.add(self.b)?;
            }
            MONEY => {
                let n = if self.lanes.is_empty() {
                    self.body.binary(self.k)?
                } else {
                    let n = lane_get(self.lanes, self.prev as usize, self.lanes.len() / self.k);
                    self.prev += 1;
                    n
                };
                yes(n < 2_000_000_000_000_000_000)?;
                w.decimal(n, self.n)?
            }
            _ => return None,
        }
        Some(())
    }
}
// The whole-packet and incremental receivers share every envelope and
// row validation. In either case the envelope CRC must be checked first.
struct Layout<'a> {
    prefix: &'a [u8],
    suffix: &'a [u8],
    rows: usize,
    cols: usize,
    sep: u8,
    eol: &'static [u8],
}
fn parse_columns<'a>(
    data: &'a [u8],
    expected: usize,
    table: &mut [Column<'a>; COLUMNS],
) -> Option<Layout<'a>> {
    let legacy = data.starts_with(LEGACY);
    yes(data.len() > HEADER + 4
        && (data.starts_with(MAGIC) || legacy)
        && u32_at(data, 4)? == expected)?;
    let content = data.len() - 4;
    let first = u32_at(data, 8)?;
    let tail = u32_at(data, 12)?;
    let rows = u32_at(data, 16)?;
    let cols = u16::from_le_bytes([data[20], data[21]]) as usize;
    let sep = data[22];
    let eol = match data[23] {
        1 => b"\n".as_slice(),
        2 => b"\r\n".as_slice(),
        _ => return None,
    };
    yes(SEP.contains(&sep)
        && first <= FRINGE + 153
        && tail <= FRINGE
        && (4..=LINES).contains(&rows)
        && (2..=COLUMNS).contains(&cols)
        && rows * cols <= CELLS)?;
    let mut r = Read {
        v: &data[HEADER..content],
    };
    let prefix = r.take(first)?;
    let suffix = r.take(tail)?;
    let start = packet_start(prefix)?;
    yes(
        prefix[start..].iter().position(|&b| b == 10)? + start + 1 == first
            && !suffix.contains(&10),
    )?;
    let mut predicted = false;
    for i in 0..cols {
        let c = Column::parse(&mut r, sep, rows, legacy)?;
        if c.kind == PRED {
            let key = c.a[0] as usize;
            let m = c.a[1] as usize;
            yes(!predicted
                && key < i
                && m < i
                && table[key].kind == DIGITS
                && table[m].kind == MONEY
                && table[m].n == c.n)?;
            predicted = true;
            unsafe { (&mut *ptr::addr_of_mut!(HISTORY)).fill(u64::MAX) }
        }
        table[i] = c;
    }
    yes(r.v.is_empty())?;
    Some(Layout {
        prefix,
        suffix,
        rows,
        cols,
        sep,
        eol,
    })
}
fn restore_rows(
    table: &mut [Column<'_>],
    w: &mut Write,
    begin_row: usize,
    end_row: usize,
    sep: u8,
    eol: &[u8],
    budget: usize,
) -> Option<usize> {
    let limit = w.p.saturating_add(budget);
    let mut starts = [0usize; COLUMNS];
    for row in begin_row..end_row {
        let begin = w.p;
        for (i, c) in table.iter_mut().enumerate() {
            if i != 0 {
                w.one(sep)?
            }
            starts[i] = w.p;
            if c.kind == PRED {
                undo_predict(c, w, &starts, row)?
            } else {
                c.cell(w, sep)?
            }
        }
        yes(w.p > begin && w.p - begin + eol.len() - 1 <= FRINGE)?;
        w.add(eol)?;
        if w.p >= limit {
            return Some(row + 1);
        }
    }
    Some(end_row)
}
fn unpack_csv(data: &[u8], out: &mut [u8]) -> Option<usize> {
    let content = data.len().checked_sub(4)?;
    yes(u32_at(data, content)? == crc32(&data[..content]) as usize)?;
    let mut table = [EMPTY; COLUMNS];
    let Layout {
        prefix,
        suffix,
        rows,
        cols,
        sep,
        eol,
    } = parse_columns(data, out.len(), &mut table)?;
    let mut w = Write { v: out, p: 0 };
    w.add(prefix)?;
    yes(restore_rows(&mut table[..cols], &mut w, 0, rows, sep, eol, usize::MAX)? == rows)?;
    yes(table[..cols].iter().all(|c| c.body.v.is_empty()))?;
    w.add(suffix)?;
    yes(w.p == w.v.len())?;
    Some(w.p)
}

// Private, non-reentrant module. No heap, files, callbacks or system imports.
extern "C" {
    static __heap_base: u8;
}
fn base() -> usize {
    ptr::addr_of!(__heap_base) as usize
}
static mut LIVE: usize = 0;
static mut REQUEST: (usize, usize) = (0, 0);
#[no_mangle]
pub extern "C" fn abi() -> usize {
    0x46544333
}
#[no_mangle]
pub extern "C" fn clear() {
    #[cfg(feature = "receiver")]
    paced::reset();
    unsafe {
        (&mut *ptr::addr_of_mut!(HISTORY)).fill(0);
        if LIVE > 0 {
            ptr::write_bytes(base() as *mut u8, 0, LIVE)
        }
        LIVE = 0;
        REQUEST = (0, 0)
    }
}
#[no_mangle]
pub extern "C" fn prepare(n: usize, expected: usize) -> usize {
    clear();
    if !(39..=LIMIT).contains(&n) || expected > LIMIT || expected != 0 && n >= expected {
        return 0;
    }
    let needed = if expected == 0 {
        (n * 2).next_multiple_of(4) + 4 * CELLS.min(n)
    } else {
        n + expected
    };
    let pages = (base() + needed).div_ceil(65536);
    let current = memory_size::<0>();
    if pages > current && memory_grow::<0>(pages - current) == usize::MAX {
        return 0;
    }
    unsafe {
        LIVE = needed;
        REQUEST = (n, expected)
    }
    base()
}
#[no_mangle]
pub extern "C" fn run() -> usize {
    execute(None)
}
// Verify the exact inverse before JS copies it out of this linear memory.
// There is no fallback when the inverse or its original packet CRC fails.
#[no_mangle]
pub extern "C" fn restore_checked(checksum: u32) -> usize {
    if unsafe { REQUEST.1 } == 0 {
        return 0;
    }
    execute(Some(checksum))
}
fn execute(check: Option<u32>) -> usize {
    let (n, expected) = unsafe {
        let r = REQUEST;
        REQUEST = (0, 0);
        r
    };
    if n == 0 {
        return 0;
    }
    let p = base() as *mut u8;
    let src = unsafe { slice::from_raw_parts(p, n) };
    let result = if expected == 0 {
        let out = unsafe { slice::from_raw_parts_mut(p.add(n), n) };
        let ends = unsafe {
            slice::from_raw_parts_mut(p.add((n * 2).next_multiple_of(4)) as *mut u32, CELLS.min(n))
        };
        pack_csv(src, out, ends)
    } else {
        let out = unsafe { slice::from_raw_parts_mut(p.add(n), expected) };
        unpack_csv(src, out)
            .filter(|&len| len == expected && check.map_or(true, |c| crc32(out) == c))
    };
    result.unwrap_or(0)
}
#[panic_handler]
fn panic(_: &core::panic::PanicInfo) -> ! {
    core::arch::wasm32::unreachable()
}

#[cfg(feature = "receiver")]
mod paced;
