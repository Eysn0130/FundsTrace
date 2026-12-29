//! The rows of an XLSX worksheet and its shared strings, for `app/xlsx_cells.py`.
//!
//! Python reads the workbook, its styles and everything around the rows. This module splits
//! the rows into cells and settles the ordinary ones: text, blanks and numbers no date format
//! shows. Every other cell goes back to Python with its own XML. XML outside the plain subset
//! below, well formed or not, is `Declined`; Python then reads the sheet itself.

use std::borrow::Cow;
use std::ops::Range;

use pyo3::exceptions::PyException;
use pyo3::prelude::*;
use pyo3::types::{PyBytes, PyList, PyString};

use crate::{declined, guarded};

const CHUNK: usize = 256 * 1024;
/// Limits no ordinary workbook reaches; past them Python reads the sheet. The first bounds what is
/// held at once: one row or string, or all that stands before or after the rows.
const HELD: usize = 16 * 1024 * 1024;
/// The start tag of the root, and the declaration before it.
const ROOT: usize = 8 * 1024;
const ATTRIBUTES: usize = 64;
const DEPTH: usize = 64;
const MAIN: &[u8] = b"http://schemas.openxmlformats.org/spreadsheetml/2006/main";
/// What may stand inside a cell or a shared string, besides `v`, `f`, `is` and `t`: runs of
/// formatted text and phonetic guides. An element openpyxl handles on its own is not here.
const WITHIN: [&[u8]; 22] = [
    b"r", b"rPr", b"rPh", b"phoneticPr", b"t", b"b", b"i", b"strike", b"condense", b"extend", b"outline", b"shadow",
    b"u", b"vertAlign", b"sz", b"color", b"rFont", b"family", b"charset", b"scheme", b"v", b"f",
];

/// Why a piece of XML was not read.
enum Stop {
    /// It goes on past the bytes read so far.
    Short,
    /// It is outside the subset.
    Outside,
}

type Read<T> = Result<T, Stop>;

fn outside<T>() -> Read<T> {
    Err(Stop::Outside)
}

#[derive(Clone, Copy, PartialEq)]
enum Kind {
    Open,
    Empty,
    Close,
}

#[derive(Clone)]
struct Tag<'a> {
    kind: Kind,
    name: &'a [u8],
    attributes: Vec<(&'a [u8], &'a [u8])>,
}

impl<'a> Tag<'a> {
    fn attribute(&self, name: &[u8]) -> Option<&'a [u8]> {
        self.attributes.iter().find(|(key, _)| *key == name).map(|(_, value)| *value)
    }
}

fn blank(byte: u8) -> bool {
    matches!(byte, b' ' | b'\t' | b'\r' | b'\n')
}

fn name_byte(byte: u8, first: bool) -> bool {
    byte.is_ascii_alphabetic() || byte == b'_' || !first && (byte.is_ascii_digit() || matches!(byte, b'-' | b'.'))
}

/// An ASCII name with at most one prefix.
fn plain_name(name: &[u8]) -> bool {
    let mut parts = 0;
    name.split(|byte| *byte == b':').all(|part| {
        parts += 1;
        !part.is_empty() && part.iter().enumerate().all(|(at, byte)| name_byte(*byte, at == 0))
    }) && parts <= 2
}

fn local(name: &[u8]) -> &[u8] {
    name.iter().position(|byte| *byte == b':').map_or(name, |at| &name[at + 1..])
}

/// Reads tags and the text between them.
struct Xml<'a> {
    data: &'a [u8],
    at: usize,
}

impl<'a> Xml<'a> {
    fn new(data: &'a [u8], at: usize) -> Self {
        Xml { data, at }
    }

    fn peek(&self) -> Read<u8> {
        self.data.get(self.at).copied().ok_or(Stop::Short)
    }

    /// The text up to the next tag.
    fn text(&mut self) -> Read<&'a [u8]> {
        let rest = &self.data[self.at..];
        let Some(size) = rest.iter().position(|byte| *byte == b'<') else { return Err(Stop::Short) };
        self.at += size;
        let text = &rest[..size];
        if text.windows(3).any(|three| three == b"]]>") {
            return outside();
        }
        Ok(text)
    }

    fn name(&mut self) -> Read<&'a [u8]> {
        let start = self.at;
        while !(blank(self.peek()?) || matches!(self.peek()?, b'/' | b'>' | b'=')) {
            self.at += 1;
        }
        let name = &self.data[start..self.at];
        if plain_name(name) { Ok(name) } else { outside() }
    }

    fn skip_blanks(&mut self) -> Read<bool> {
        let start = self.at;
        while blank(self.peek()?) {
            self.at += 1;
        }
        Ok(self.at > start)
    }

    /// The tag at this position. A comment, CDATA section, declaration or instruction is outside.
    fn tag(&mut self) -> Read<Tag<'a>> {
        if self.peek()? != b'<' {
            return outside();
        }
        self.at += 1;
        if self.peek()? == b'/' {
            self.at += 1;
            let name = self.name()?;
            self.skip_blanks()?;
            if self.peek()? != b'>' {
                return outside();
            }
            self.at += 1;
            return Ok(Tag { kind: Kind::Close, name, attributes: Vec::new() });
        }
        let name = self.name()?;
        let mut attributes: Vec<(&[u8], &[u8])> = Vec::new();
        loop {
            let apart = self.skip_blanks()?;
            match self.peek()? {
                b'>' => {
                    self.at += 1;
                    return Ok(Tag { kind: Kind::Open, name, attributes });
                }
                b'/' => {
                    self.at += 1;
                    if self.peek()? != b'>' {
                        return outside();
                    }
                    self.at += 1;
                    return Ok(Tag { kind: Kind::Empty, name, attributes });
                }
                _ if !apart => return outside(),
                _ => {}
            }
            let key = self.name()?;
            self.skip_blanks()?;
            if self.peek()? != b'=' {
                return outside();
            }
            self.at += 1;
            self.skip_blanks()?;
            let quote = self.peek()?;
            if quote != b'"' && quote != b'\'' {
                return outside();
            }
            self.at += 1;
            let start = self.at;
            while self.peek()? != quote {
                if self.peek()? == b'<' {
                    return outside();
                }
                self.at += 1;
            }
            let value = &self.data[start..self.at];
            self.at += 1;
            // Two prefixes may name one namespace, so equal local names are enough to refuse.
            if attributes.iter().any(|(other, _)| local(other) == local(key) && (*other == key || other.contains(&b':') && key.contains(&b':'))) {
                return outside();
            }
            entities(value, |_, _, _| {})?;
            if attributes.len() == ATTRIBUTES {
                return outside();
            }
            attributes.push((key, value));
        }
    }

    /// Everything up to the end tag of an element whose start tag was just read, all of it within `WITHIN`.
    fn skip(&mut self, open: Tag<'a>, names: &Names) -> Read<()> {
        let mut inside = vec![open.name];
        while let Some(last) = inside.last().copied() {
            entities(self.text()?, |_, _, _| {})?;
            let tag = self.tag()?;
            match tag.kind {
                Kind::Close if tag.name == last => {
                    inside.pop();
                }
                Kind::Close => return outside(),
                kind => {
                    names.check(&tag, true)?;
                    if inside.len() == DEPTH {
                        return outside();
                    }
                    if kind == Kind::Open {
                        inside.push(tag.name);
                    }
                }
            }
        }
        Ok(())
    }
}

/// The names in force: the prefix of the main namespace and the prefixes the root declares.
struct Names {
    prefix: Vec<u8>,
    declared: Vec<Vec<u8>>,
}

impl Names {
    /// The names the root element of a part declares, if it is `name` of the main namespace.
    fn of(root: &Tag<'_>, name: &[u8]) -> Read<Names> {
        let prefix = &root.name[..root.name.len() - local(root.name).len()];
        let mut declared = vec![b"xml".to_vec()];
        let mut main = false;
        for (key, value) in &root.attributes {
            if *key == b"xmlns" {
                main |= prefix.is_empty() && *value == MAIN;
            } else if let Some(of) = key.strip_prefix(b"xmlns:") {
                if value.is_empty() || of.starts_with(b"xml") {
                    return outside();
                }
                main |= prefix.strip_suffix(b":") == Some(of) && *value == MAIN;
                declared.push(of.to_vec());
            }
        }
        let names = Names { prefix: prefix.to_vec(), declared };
        if !main || local(root.name) != name {
            return outside();
        }
        names.attributes(root)?;
        Ok(names)
    }

    /// Every prefix of an attribute is declared at the root, and the element declares none itself.
    fn attributes(&self, tag: &Tag<'_>) -> Read<()> {
        for (key, _) in &tag.attributes {
            if let Some(at) = key.iter().position(|byte| *byte == b':') {
                if &key[..at] != b"xmlns" && !self.declared.iter().any(|prefix| prefix == &key[..at]) {
                    return outside();
                }
            }
        }
        Ok(())
    }

    /// The local name of an element of the main namespace.
    fn main<'t>(&self, tag: &Tag<'t>) -> Read<&'t [u8]> {
        match tag.name.strip_prefix(&self.prefix[..]) {
            Some(name) if !name.contains(&b':') => Ok(name),
            _ => outside(),
        }
    }

    /// The end tag of an element of the main namespace.
    fn end(&self, name: &[u8]) -> Vec<u8> {
        [b"</", &self.prefix[..], name, b">"].concat()
    }

    fn check(&self, tag: &Tag<'_>, within: bool) -> Read<()> {
        if tag.attributes.iter().any(|(key, _)| key.starts_with(b"xmlns")) {
            return outside();
        }
        self.attributes(tag)?;
        if within && !WITHIN.contains(&self.main(tag)?) {
            return outside();
        }
        Ok(())
    }
}

/// What a character or entity reference stands for.
fn referred(name: &[u8]) -> Option<char> {
    let (digits, radix) = match name {
        b"amp" => return Some('&'),
        b"lt" => return Some('<'),
        b"gt" => return Some('>'),
        b"quot" => return Some('"'),
        b"apos" => return Some('\''),
        [b'#', b'x', digits @ ..] => (digits, 16),
        [b'#', digits @ ..] => (digits, 10),
        _ => return None,
    };
    if digits.first() == Some(&b'+') {
        return None;
    }
    let one = char::from_u32(u32::from_str_radix(std::str::from_utf8(digits).ok()?, radix).ok()?)?;
    let known = one >= ' ' && one != '\u{fffe}' && one != '\u{ffff}' || matches!(one, '\t' | '\n' | '\r');
    known.then_some(one)
}

/// Calls `found` with the place of every reference and what it stands for.
fn entities(value: &[u8], mut found: impl FnMut(usize, usize, char)) -> Read<()> {
    let mut at = 0;
    while let Some(next) = value[at..].iter().position(|byte| *byte == b'&') {
        let start = at + next;
        let Some(size) = value[start..].iter().take(16).position(|byte| *byte == b';') else { return outside() };
        let Some(one) = referred(&value[start + 1..start + size]) else { return outside() };
        at = start + size + 1;
        found(start, at, one);
    }
    Ok(())
}

/// The characters of a text: references resolved, line ends written `\n`.
fn characters(value: &[u8]) -> Read<Cow<'_, str>> {
    let Ok(text) = std::str::from_utf8(value) else { return outside() };
    if !value.iter().any(|byte| matches!(byte, b'&' | b'\r')) {
        return Ok(Cow::Borrowed(text));
    }
    fn line_ends(mut part: &str, out: &mut String) {
        while let Some(at) = part.find('\r') {
            out.push_str(&part[..at]);
            out.push('\n');
            part = part[at + 1..].strip_prefix('\n').unwrap_or(&part[at + 1..]);
        }
        out.push_str(part);
    }
    // A reference is longer than what it stands for, so this is all the text can take.
    let (mut out, mut from) = (reserved(value.len())?, 0);
    entities(value, |start, end, one| {
        line_ends(&text[from..start], &mut out);
        out.push(one);
        from = end;
    })?;
    line_ends(&text[from..], &mut out);
    Ok(Cow::Owned(out))
}

/// An empty text with room for `size` bytes, if there is memory for them.
fn reserved(size: usize) -> Read<String> {
    let mut out = String::new();
    out.try_reserve_exact(size).or_else(|_| outside())?;
    Ok(out)
}

/// The pieces as one document in memory Python provides.
fn document<'py>(py: Python<'py>, pieces: &[&[u8]]) -> PyResult<Bound<'py, PyBytes>> {
    let made = PyBytes::new_with(py, pieces.iter().map(|piece| piece.len()).sum(), |mut out| {
        for piece in pieces {
            let (to, rest) = out.split_at_mut(piece.len());
            to.copy_from_slice(piece);
            out = rest;
        }
        Ok(())
    });
    made.or_else(|error| refused(py, error))
}

/// Bytes every XML 1.0 text may hold, in UTF-8.
fn allowed(part: &[u8]) -> bool {
    std::str::from_utf8(part).is_ok()
        && !part.iter().any(|byte| *byte < b' ' && !blank(*byte))
        && !part.windows(3).any(|three| three[0] == 0xef && three[1] == 0xbf && three[2] >= 0xbe)
}

/// A count or position written in digits alone.
fn digits(value: &[u8]) -> Read<usize> {
    if value.is_empty() || value.len() > 9 || !value.iter().all(u8::is_ascii_digit) {
        return outside();
    }
    Ok(value.iter().fold(0, |sum, byte| sum * 10 + usize::from(byte - b'0')))
}

/// The column of a cell reference such as `AB12`, from 1.
fn column_of(reference: &[u8]) -> Read<usize> {
    let letters = reference.iter().take_while(|byte| byte.is_ascii_uppercase()).count();
    digits(&reference[letters..])?;
    if !(1..=3).contains(&letters) {
        return outside();
    }
    Ok(reference[..letters].iter().fold(0, |sum, byte| sum * 26 + usize::from(byte - b'A') + 1))
}

enum Body<'a> {
    Blank,
    Value(&'a [u8]),
    Inline(&'a [u8]),
    /// A formula, formatted text or anything else Python reads.
    Other,
}

struct Cell<'a> {
    column: usize,
    kind: &'a [u8],
    style: usize,
    body: Body<'a>,
    xml: &'a [u8],
}

/// The contents of `is` or `si` up to its end tag: its text, or None where Python joins the pieces.
fn joined_text<'a>(xml: &mut Xml<'a>, names: &Names, open: &Tag<'a>) -> Read<Option<&'a [u8]>> {
    let (mut found, mut plain) = (None, open.attributes.is_empty());
    loop {
        entities(xml.text()?, |_, _, _| {})?;
        let tag = xml.tag()?;
        if tag.kind == Kind::Close {
            return if tag.name == open.name { Ok(plain.then(|| found.unwrap_or(&b""[..]))) } else { outside() };
        }
        names.check(&tag, true)?;
        if names.main(&tag)? != b"t" {
            plain = false;
            if tag.kind == Kind::Open {
                xml.skip(tag, names)?;
            }
            continue;
        }
        plain &= found.is_none();
        found = Some(if tag.kind == Kind::Open { leaf(xml, &tag)? } else { &b""[..] });
    }
}

/// The text of an element that holds nothing else, with its end tag.
fn leaf<'a>(xml: &mut Xml<'a>, open: &Tag<'a>) -> Read<&'a [u8]> {
    let text = xml.text()?;
    entities(text, |_, _, _| {})?;
    let close = xml.tag()?;
    if close.kind == Kind::Close && close.name == open.name { Ok(text) } else { outside() }
}

/// Walk the children of a row or cell. An empty tag needs no closing
/// token, an open one must end with a close of exactly the same name.
fn child<'a>(xml: &mut Xml<'a>, parent: &Tag<'a>) -> Read<Option<(usize, Tag<'a>)>> {
    if parent.kind != Kind::Open {
        return Ok(None);
    }
    entities(xml.text()?, |_, _, _| {})?;
    let start = xml.at;
    let tag = xml.tag()?;
    if tag.kind != Kind::Close {
        return Ok(Some((start, tag)));
    }
    if tag.name != parent.name {
        return outside();
    }
    Ok(None)
}

/// The cell whose start tag begins at this position; ``previous`` is the column before it.
fn cell<'a>(xml: &mut Xml<'a>, names: &Names, open: &Tag<'a>, start: usize, previous: usize) -> Read<Cell<'a>> {
    let column = open.attribute(b"r").map_or(Ok(previous + 1), column_of)?;
    if column <= previous || column > 18_278 {
        return outside();
    }
    let kind = open.attribute(b"t").unwrap_or(b"n");
    let style = open.attribute(b"s").map_or(Ok(0), digits)?;
    let mut body = Body::Blank;
    while let Some((_, tag)) = child(xml, open)? {
        let first = matches!(body, Body::Blank);
        let found = match names.main(&tag)? {
            b"v" => {
                names.check(&tag, true)?;
                Body::Value(if tag.kind == Kind::Open { leaf(xml, &tag)? } else { b"" })
            }
            b"is" => {
                names.check(&tag, false)?;
                let text = if tag.kind == Kind::Open {
                    joined_text(xml, names, &tag)?
                } else {
                    tag.attributes.is_empty().then_some(&b""[..])
                };
                text.map_or(Body::Other, Body::Inline)
            }
            b"f" => {
                names.check(&tag, true)?;
                if tag.kind == Kind::Open {
                    leaf(xml, &tag)?;
                }
                Body::Other
            }
            _ => return outside(),
        };
        body = if first { found } else { Body::Other };
    }
    Ok(Cell { column, kind, style, body, xml: &xml.data[start..xml.at] })
}

enum Part<'a> {
    Row { number: usize, cells: Vec<Cell<'a>>, end: usize },
    /// The end tag of the rows, which stays unread.
    End,
}

/// The next row after row ``previous``, or the end of the rows.
fn row<'a>(data: &'a [u8], from: usize, names: &Names, previous: usize) -> Read<Part<'a>> {
    let mut xml = Xml::new(data, from);
    entities(xml.text()?, |_, _, _| {})?;
    let start = xml.at;
    let open = xml.tag()?;
    let name = names.main(&open)?;
    if open.kind == Kind::Close && name == b"sheetData" {
        return if allowed(&data[from..start]) { Ok(Part::End) } else { outside() };
    }
    if open.kind == Kind::Close || name != b"row" {
        return outside();
    }
    names.check(&open, false)?;
    let number = open.attribute(b"r").map_or(Ok(previous + 1), digits)?;
    if number <= previous {
        return outside();
    }
    let (mut cells, mut last): (Vec<Cell<'_>>, usize) = (Vec::new(), 0);
    while let Some((start, tag)) = child(&mut xml, &open)? {
        names.check(&tag, false)?;
        if names.main(&tag)? != b"c" {
            return outside();
        }
        let next = cell(&mut xml, names, &tag, start, last)?;
        last = next.column;
        cells.try_reserve(1).or_else(|_| outside())?;
        cells.push(next);
    }
    if !allowed(&data[from..xml.at]) {
        return outside();
    }
    Ok(Part::Row { number, cells, end: xml.at })
}

/// A number written plainly, as `int` or `float` reads it.
fn plain_number<'py>(py: Python<'py>, text: &[u8]) -> Option<Bound<'py, PyAny>> {
    let unsigned = text.strip_prefix(b"-").unwrap_or(text);
    let whole = unsigned.iter().take_while(|byte| byte.is_ascii_digit()).count();
    if whole == 0 {
        return None;
    }
    let written = std::str::from_utf8(text).ok()?;
    if whole == unsigned.len() {
        let value: i64 = written.parse().ok()?;
        return value.into_pyobject(py).ok().map(Bound::into_any);
    }
    let mut rest = &unsigned[whole..];
    if let Some(fraction) = rest.strip_prefix(b".") {
        rest = &fraction[fraction.iter().take_while(|byte| byte.is_ascii_digit()).count()..];
    }
    if let Some(power) = rest.strip_prefix(b"e").or(rest.strip_prefix(b"E")) {
        let power = power.strip_prefix(b"-").or(power.strip_prefix(b"+")).unwrap_or(power);
        if power.is_empty() || !power.iter().all(u8::is_ascii_digit) {
            return None;
        }
    } else if !rest.is_empty() {
        return None;
    }
    let value: f64 = written.parse().ok()?;
    value.into_pyobject(py).ok().map(Bound::into_any)
}

/// Short texts read before: a statement repeats its accounts, names and currencies on most rows.
struct Repeated(Vec<Option<(Vec<u8>, Py<PyString>)>>);

impl Repeated {
    fn new() -> Self {
        Repeated((0..2048).map(|_| None).collect())
    }

    fn string<'py>(&mut self, py: Python<'py>, raw: &[u8]) -> PyResult<Bound<'py, PyString>> {
        let made = || characters(raw).map(|text| PyString::new(py, &text)).or_else(|_| declined());
        if raw.len() > 64 {
            return made();
        }
        let slot = raw.iter().fold(0xcbf2_9ce4_8422_2325_u64, |sum, byte| (sum ^ u64::from(*byte)).wrapping_mul(0x0100_0000_01b3));
        let slot = &mut self.0[(slot ^ slot >> 32) as usize % 2048];
        if let Some((kept, string)) = slot {
            if kept == raw {
                return Ok(string.bind(py).clone());
            }
        }
        let string = made()?;
        *slot = Some((raw.to_vec(), string.clone().unbind()));
        Ok(string)
    }
}

/// A part of the package read piece by piece.
struct Source {
    read: Py<PyAny>,
    buffer: Vec<u8>,
    /// What stands before this position is done with.
    at: usize,
    ended: bool,
}

impl Source {
    fn new(read: Py<PyAny>) -> Self {
        Source { read, buffer: Vec::new(), at: 0, ended: false }
    }

    /// Reads on, or declines a part that ends too early. A read that fails is repeated, and reported, by Python.
    fn more(&mut self, py: Python<'_>) -> PyResult<()> {
        self.buffer.drain(..self.at);
        self.at = 0;
        if self.ended || self.buffer.len() > HELD {
            return declined();
        }
        let size = CHUNK.max(self.buffer.len()).min(HELD + 1 - self.buffer.len());
        let piece = self.read.call1(py, (size,)).or_else(|error| refused(py, error))?;
        let Ok(piece) = piece.bind(py).cast::<PyBytes>() else { return declined() };
        let piece = piece.as_bytes();
        self.ended = piece.is_empty();
        self.buffer.try_reserve(piece.len()).or_else(|_| declined())?;
        self.buffer.extend_from_slice(piece);
        Ok(())
    }

    /// Reads with ``part`` until it has all it needs; it returns its value and where it stopped.
    fn part<T>(&mut self, py: Python<'_>, part: impl Fn(&[u8], usize) -> Read<(T, usize)>) -> PyResult<T> {
        loop {
            match part(&self.buffer, self.at) {
                Ok((value, at)) => {
                    self.at = at;
                    return Ok(value);
                }
                Err(Stop::Short) => self.more(py)?,
                Err(Stop::Outside) => return declined(),
            }
        }
    }
}

/// An error met on the way to Python's own reading, which will report it; an interruption stays one.
fn refused<T>(py: Python<'_>, error: PyErr) -> PyResult<T> {
    if error.is_instance_of::<PyException>(py) { declined() } else { Err(error) }
}

/// The root element after an optional mark and declaration, which are for Python to check: its names and its start tag.
fn root(data: &[u8], name: &[u8]) -> Read<(Names, Vec<u8>, usize)> {
    let mut xml = Xml::new(data, 0);
    if data.len() < 5 {
        return Err(Stop::Short);
    }
    if data.starts_with(b"\xef\xbb\xbf") {
        xml.at = 3;
    }
    if data[xml.at..].starts_with(b"<?xml") {
        let Some(size) = data[xml.at..].windows(2).position(|two| two == b"?>") else { return Err(Stop::Short) };
        if size > ROOT {
            return outside();
        }
        let declaration = data[xml.at..xml.at + size].to_ascii_lowercase();
        if let Some(at) = declaration.windows(8).position(|word| word == b"encoding") {
            let value: Vec<u8> = declaration[at + 8..].iter().copied().filter(|byte| !blank(*byte)).collect();
            if !value.starts_with(b"=\"utf-8\"") && !value.starts_with(b"='utf-8'") {
                return outside();
            }
        }
        xml.at += size + 2;
    }
    xml.skip_blanks()?;
    let start = xml.at;
    let tag = xml.tag()?;
    if tag.kind != Kind::Open || xml.at - start > ROOT {
        return outside();
    }
    Ok((Names::of(&tag, name)?, data[start..xml.at].to_vec(), xml.at))
}

/// Finds the start tag of the rows below the root; returns the position after it.
fn rows_start(data: &[u8], from: usize, names: &Names) -> Read<(bool, usize)> {
    let mut xml = Xml::new(data, from);
    let mut inside: Vec<&[u8]> = Vec::new();
    loop {
        xml.text()?;
        let tag = xml.tag()?;
        if inside.is_empty() && names.main(&tag).is_ok_and(|name| name == b"sheetData") && tag.kind != Kind::Close {
            names.check(&tag, false)?;
            return if allowed(&data[from..xml.at]) { Ok((tag.kind == Kind::Open, xml.at)) } else { outside() };
        }
        match tag.kind {
            Kind::Open if inside.len() == DEPTH => return outside(),
            Kind::Open => inside.push(tag.name),
            Kind::Empty => {}
            Kind::Close if inside.pop() == Some(tag.name) => {}
            Kind::Close => return outside(),
        }
    }
}

/// Makes the values of cells.
struct Values {
    strings: Py<PyList>,
    formats: Vec<Option<Py<PyAny>>>,
    number: Py<PyAny>,
    cell: Py<PyAny>,
    /// The start and end tags of the root: a cell between them is a document of its own.
    root: (Vec<u8>, Vec<u8>),
    repeated: Repeated,
}

impl Values {
    fn of<'py>(&mut self, py: Python<'py>, row: usize, cell: &Cell<'_>) -> PyResult<Bound<'py, PyAny>> {
        match (&cell.body, cell.kind) {
            // Python judges an error even where its value is missing.
            (Body::Blank, kind) if kind != b"e" => return Ok(py.None().into_bound(py)),
            (Body::Value(b""), b"s" | b"str" | b"n" | b"b" | b"d") => return Ok(py.None().into_bound(py)),
            (Body::Value(text), b"str") | (Body::Inline(text), b"inlineStr") => {
                return Ok(self.repeated.string(py, text)?.into_any());
            }
            (Body::Value(text), b"s") => {
                if let Some(value) = digits(text).ok().and_then(|at| self.strings.bind(py).get_item(at).ok()) {
                    return Ok(value);
                }
            }
            (Body::Value(text), b"n") => {
                if let (Some(Some(format)), Some(value)) = (self.formats.get(cell.style), plain_number(py, text)) {
                    return self.number.bind(py).call1((value, format));
                }
            }
            _ => {}
        }
        self.cell.bind(py).call1((row, cell.column - 1, document(py, &[&self.root.0, cell.xml, &self.root.1])?))
    }
}

/// The rows of one worksheet: an iterator over lists of cell values.
///
/// ``read`` gives the bytes of the part, ``strings`` are the shared strings, ``formats`` holds the
/// number format of each style, or None for a date format. ``number(value, format)`` makes the
/// value of a plain number, ``cell(row, index, xml)`` that of a cell this module does not settle:
/// ``xml`` is the root of the sheet with this cell alone.
#[pyclass(module = "app._native")]
struct Worksheet {
    source: Source,
    names: Names,
    values: Values,
    /// Everything up to the start tag of the rows, with it.
    opening: Vec<u8>,
    /// Whether the rows have an end tag of their own, and whether some may still follow.
    paired: bool,
    open: bool,
    /// The last row given out, and the next one with its number while missing rows stand before it.
    row: usize,
    ahead: Option<(usize, Py<PyList>)>,
}

impl Worksheet {
    fn advance(&mut self, py: Python<'_>) -> PyResult<Option<Py<PyList>>> {
        if self.ahead.is_none() {
            if !self.open {
                return Ok(None);
            }
            let Worksheet { source, names, values, .. } = self;
            let part = loop {
                match row(&source.buffer, source.at, names, self.row) {
                    Err(Stop::Short) => source.more(py)?,
                    Err(Stop::Outside) => return declined(),
                    Ok(part) => break part,
                }
            };
            let Part::Row { number, cells, end } = part else {
                self.open = false;
                return Ok(None);
            };
            let mut made: Vec<Bound<'_, PyAny>> = Vec::new();
            made.try_reserve(cells.last().map_or(0, |cell| cell.column)).or_else(|_| declined())?;
            for cell in &cells {
                made.resize(cell.column - 1, py.None().into_bound(py));
                made.push(values.of(py, number, cell)?);
            }
            source.at = end;
            self.ahead = Some((number, PyList::new(py, made)?.unbind()));
        }
        self.row += 1;
        match self.ahead.take() {
            Some((number, made)) if number == self.row => Ok(Some(made)),
            later => {
                self.ahead = later;
                Ok(Some(PyList::empty(py).unbind()))
            }
        }
    }

}

#[pymethods]
impl Worksheet {
    #[new]
    fn new(
        py: Python<'_>,
        read: Py<PyAny>,
        strings: Py<PyList>,
        formats: Vec<Option<Py<PyAny>>>,
        number: Py<PyAny>,
        cell: Py<PyAny>,
    ) -> PyResult<Self> {
        guarded(|| {
            let mut source = Source::new(read);
            // The buffer keeps its start until the first row: what is read here is also the opening.
            let (names, root, (paired, end)) = source.part(py, |data, from| {
                let (names, start, end) = root(data, b"worksheet")?;
                let rows = rows_start(data, end, &names)?;
                debug_assert_eq!(from, 0);
                Ok(((names, start, rows), 0))
            })?;
            let mut opening = Vec::new();
            opening.try_reserve_exact(end).or_else(|_| declined())?;
            opening.extend_from_slice(&source.buffer[..end]);
            source.at = end;
            let root = (root, names.end(b"worksheet"));
            let values = Values { strings, formats, number, cell, root, repeated: Repeated::new() };
            Ok(Worksheet { source, names, values, opening, paired, open: paired, row: 0, ahead: None })
        })
    }

    fn __iter__(this: PyRef<'_, Self>) -> PyRef<'_, Self> {
        this
    }

    fn __next__(&mut self, py: Python<'_>) -> PyResult<Option<Py<PyList>>> {
        guarded(|| self.advance(py))
    }

    /// The document up to the rows, closed there.
    fn before<'py>(&self, py: Python<'py>) -> PyResult<Bound<'py, PyBytes>> {
        let rows = if self.paired { self.names.end(b"sheetData") } else { Vec::new() };
        guarded(|| document(py, &[&self.opening, &rows, &self.values.root.1]))
    }

    /// After the last row: the whole document without its rows.
    fn without_rows<'py>(&mut self, py: Python<'py>) -> PyResult<Bound<'py, PyBytes>> {
        guarded(|| {
            if self.open || self.ahead.is_some() {
                return declined();
            }
            while !self.source.ended {
                self.source.more(py)?;
            }
            document(py, &[&self.opening, &self.source.buffer[self.source.at..]])
        })
    }
}

/// One string of the table by its place in the buffer: its text where that is plain, else its XML.
enum Entry {
    Plain(Range<usize>),
    Other(Range<usize>),
    End,
}

/// The next shared string, or the end of the table.
fn entry(data: &[u8], from: usize, names: &Names) -> Read<(Entry, usize)> {
    let mut xml = Xml::new(data, from);
    entities(xml.text()?, |_, _, _| {})?;
    let start = xml.at;
    let tag = xml.tag()?;
    let entry = match (names.main(&tag)?, tag.kind) {
        (b"sst", Kind::Close) => Entry::End,
        (b"si", Kind::Empty) if tag.attributes.is_empty() => Entry::Plain(0..0),
        (b"si", Kind::Open) => {
            names.check(&tag, false)?;
            match joined_text(&mut xml, names, &tag)? {
                Some([]) => Entry::Plain(0..0),
                Some(text) => {
                    let at = text.as_ptr() as usize - data.as_ptr() as usize;
                    Entry::Plain(at..at + text.len())
                }
                None => Entry::Other(start..xml.at),
            }
        }
        _ => return outside(),
    };
    if allowed(&data[from..xml.at]) { Ok((entry, xml.at)) } else { outside() }
}

/// openpyxl drops this escape from a shared string wherever it stands.
fn unescaped(text: Cow<'_, str>) -> Read<Cow<'_, str>> {
    const ESCAPE: &str = "x005F_";
    if !text.contains(ESCAPE) {
        return Ok(text);
    }
    let mut out = reserved(text.len())?;
    text.split(ESCAPE).for_each(|piece| out.push_str(piece));
    Ok(Cow::Owned(out))
}

/// The strings of a shared string table as openpyxl reads them. ``read`` gives the bytes of the
/// part; ``check`` parses the table without its strings and raises what it finds wrong; ``other``
/// makes the string of an entry in pieces from a document that holds it alone.
#[pyfunction]
fn shared_strings<'py>(
    py: Python<'py>,
    read: Py<PyAny>,
    check: &Bound<'py, PyAny>,
    other: &Bound<'py, PyAny>,
) -> PyResult<Bound<'py, PyList>> {
    guarded(|| {
        let mut source = Source::new(read);
        let (names, start) = source.part(py, |data, _| root(data, b"sst").map(|(names, start, at)| ((names, start), at)))?;
        let closed = names.end(b"sst");
        check.call1((document(py, &[&source.buffer[..source.at], &closed])?,)).or_else(|error| refused(py, error))?;
        let found = PyList::empty(py);
        loop {
            match source.part(py, |data, from| entry(data, from, &names))? {
                Entry::Plain(place) => {
                    let text = characters(&source.buffer[place]).or_else(|_| declined())?;
                    found.append(PyString::new(py, &unescaped(text).or_else(|_| declined())?))?;
                }
                Entry::Other(place) => {
                    found.append(other.call1((document(py, &[&start, &source.buffer[place], &closed])?,))?)?;
                }
                Entry::End => break,
            }
        }
        while !source.ended {
            source.more(py)?;
        }
        if source.buffer[source.at..].iter().all(|byte| blank(*byte)) { Ok(found) } else { declined() }
    })
}

pub fn register(m: &Bound<'_, PyModule>) -> PyResult<()> {
    m.add_class::<Worksheet>()?;
    m.add_function(wrap_pyfunction!(shared_strings, m)?)
}
