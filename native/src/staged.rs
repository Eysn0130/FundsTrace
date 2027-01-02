//! The staged import codec of `app/import_staging.py`: tagged JSON text and its DEFLATE wrapper.

use std::borrow::Cow;
use std::io::Write;

use flate2::{Compress, Compression, Decompress, FlushCompress, FlushDecompress, Status};
use pyo3::intern;
use pyo3::prelude::*;
use pyo3::sync::PyOnceLock;
use pyo3::types::{PyBool, PyBytes, PyDict, PyFloat, PyInt, PyList, PyString, PyTuple, PyType};

use crate::{declined, guarded};

/// Deeper values are left to Python, whose own recursion limit applies.
const DEPTH: usize = 64;

struct Types {
    decimal: Py<PyType>,
    datetime: Py<PyType>,
    from_iso: Py<PyAny>,
    /// The mappings `_wire` reads through one `copy()`.
    copied: Vec<Py<PyType>>,
}

static TYPES: PyOnceLock<Types> = PyOnceLock::new();

fn types(py: Python<'_>) -> PyResult<&Types> {
    TYPES.get(py).map_or_else(declined, Ok)
}

/// Text that is not valid UTF-8 (a lone surrogate) is left to Python.
fn utf8<'a>(value: &'a Bound<'_, PyString>) -> PyResult<&'a str> {
    value.to_str().or_else(|_| declined())
}

#[pyfunction]
fn configure_staged(py: Python<'_>, copied: Vec<Py<PyType>>) -> PyResult<()> {
    let datetime = py.import("datetime")?.getattr("datetime")?;
    let types = Types {
        decimal: py.import("decimal")?.getattr("Decimal")?.cast_into::<PyType>()?.unbind(),
        from_iso: datetime.getattr("fromisoformat")?.unbind(),
        datetime: datetime.cast_into::<PyType>()?.unbind(),
        copied,
    };
    // A second call keeps the first set: the types never change within a process.
    let _ = TYPES.set(py, types);
    Ok(())
}

const HEX: &[u8; 16] = b"0123456789abcdef";

const WIDE_TEXT: usize = 4096;

/// Find the first byte needing the ordinary JSON quoting or unquoting
/// rules, including any unescaped control before the next quote or slash.
fn plain_prefix(bytes: &[u8]) -> usize {
    let end = memchr::memchr2(b'"', b'\\', bytes).unwrap_or(bytes.len());
    bytes[..end].iter().position(|&b| b < 0x20).unwrap_or(end)
}

/// The text being written. Without memory to grow it is left to Python.
struct Text(Vec<u8>);

impl Text {
    fn new() -> PyResult<Self> {
        let mut out = Text(Vec::new());
        out.reserve(4096)?;
        Ok(out)
    }

    fn reserve(&mut self, size: usize) -> PyResult<()> {
        self.0.try_reserve(size).or_else(|_| declined())
    }

    fn put(&mut self, bytes: &[u8]) -> PyResult<()> {
        self.reserve(bytes.len())?;
        self.0.extend_from_slice(bytes);
        Ok(())
    }

    /// One JSON string as `json.dumps(..., ensure_ascii=False)` writes it.
    fn string(&mut self, value: &str) -> PyResult<()> {
        self.put(b"\"")?;
        let bytes = value.as_bytes();
        let prefix = if bytes.len() >= WIDE_TEXT { plain_prefix(bytes) } else { 0 };
        let mut start = 0;
        for (index, &byte) in bytes[prefix..].iter().enumerate() {
            if byte >= 0x20 && byte != b'"' && byte != b'\\' {
                continue;
            }
            let at = index + prefix;
            // The longest escape is six bytes. Reserve the entire run before
            // copying it so the Vec cannot grow through an infallible append.
            self.reserve(at - start + 6)?;
            self.0.extend_from_slice(&bytes[start..at]);
            start = at + 1;
            match byte {
                b'"' => self.0.extend_from_slice(b"\\\""),
                b'\\' => self.0.extend_from_slice(b"\\\\"),
                b'\n' => self.0.extend_from_slice(b"\\n"),
                b'\r' => self.0.extend_from_slice(b"\\r"),
                b'\t' => self.0.extend_from_slice(b"\\t"),
                0x0c => self.0.extend_from_slice(b"\\f"),
                0x08 => self.0.extend_from_slice(b"\\b"),
                _ => {
                    self.0.extend_from_slice(b"\\u00");
                    self.hex(byte)?;
                }
            }
        }
        self.reserve(bytes.len() - start + 1)?;
        self.0.extend_from_slice(&bytes[start..]);
        self.0.push(b'"');
        Ok(())
    }

    fn hex(&mut self, byte: u8) -> PyResult<()> {
        self.put(&[HEX[usize::from(byte >> 4)], HEX[usize::from(byte & 15)]])
    }

    fn integer(&mut self, value: i64) -> PyResult<()> {
        let mut digits = [0; 20];
        let mut free = &mut digits[..];
        write!(free, "{value}")?;
        let used = 20 - free.len();
        self.put(&digits[..used])
    }
}

fn write_items(out: &mut Text, dict: &Bound<'_, PyDict>, types: &Types, depth: usize) -> PyResult<()> {
    out.put(b"[\"d\",[")?;
    for (at, (key, item)) in dict.iter().enumerate() {
        out.put(if at == 0 { b"[" } else { b",[" })?;
        let Ok(key) = key.cast_exact::<PyString>() else { return declined() };
        out.string(utf8(key)?)?;
        out.put(b",")?;
        write_value(out, &item, types, depth + 1)?;
        out.put(b"]")?;
    }
    out.put(b"]]")?;
    Ok(())
}

fn write_sequence<'py>(
    out: &mut Text,
    tag: u8,
    values: impl Iterator<Item = Bound<'py, PyAny>>,
    types: &Types,
    depth: usize,
) -> PyResult<()> {
    out.put(&[b'[', b'"', tag, b'"', b',', b'['])?;
    for (at, item) in values.enumerate() {
        if at > 0 {
            out.put(b",")?;
        }
        write_value(out, &item, types, depth + 1)?;
    }
    out.put(b"]]")?;
    Ok(())
}

fn write_value(out: &mut Text, value: &Bound<'_, PyAny>, types: &Types, depth: usize) -> PyResult<()> {
    let py = value.py();
    if depth > DEPTH {
        return declined();
    }
    if let Ok(value) = value.cast_exact::<PyString>() {
        out.put(b"[\"v\",")?;
        out.string(utf8(value)?)?;
        out.put(b"]")?;
    } else if value.is_none() {
        out.put(b"[\"v\",null]")?;
    } else if let Ok(value) = value.cast_exact::<PyBool>() {
        out.put(if value.is_true() { b"[\"v\",true]" } else { b"[\"v\",false]" })?;
    } else if value.is_exact_instance_of::<PyInt>() {
        let Ok(value) = value.extract::<i64>() else { return declined() };
        out.put(b"[\"v\",")?;
        out.integer(value)?;
        out.put(b"]")?;
    } else if let Ok(value) = value.cast_exact::<PyFloat>() {
        if !value.value().is_finite() {
            return declined();
        }
        out.put(b"[\"v\",")?;
        out.put(utf8(&value.repr()?)?.as_bytes())?;
        out.put(b"]")?;
    } else if let Ok(value) = value.cast_exact::<PyDict>() {
        write_items(out, value, types, depth)?;
    } else if let Ok(value) = value.cast_exact::<PyTuple>() {
        write_sequence(out, b't', value.iter(), types, depth)?;
    } else if let Ok(value) = value.cast_exact::<PyList>() {
        write_sequence(out, b'l', value.iter(), types, depth)?;
    } else {
        let kind = value.get_type();
        if kind.is(types.decimal.bind(py)) {
            out.put(b"[\"m\",")?;
            out.string(utf8(&value.str()?)?)?;
            out.put(b"]")?;
        } else if kind.is(types.datetime.bind(py)) {
            let written = value.call_method0(intern!(py, "isoformat"))?;
            out.put(b"[\"z\",")?;
            out.string(utf8(written.cast::<PyString>()?)?)?;
            out.put(b"]")?;
        } else if let Ok(value) = value.cast_exact::<PyBytes>() {
            out.put(b"[\"b\",\"")?;
            for byte in value.as_bytes() {
                out.hex(*byte)?;
            }
            out.put(b"\"]")?;
        } else if types.copied.iter().any(|known| kind.is(known.bind(py))) {
            let copy = value.call_method0(intern!(py, "copy"))?;
            let Ok(copy) = copy.cast_exact::<PyDict>() else { return declined() };
            write_items(out, copy, types, depth)?;
        } else if let Ok(value) = value.cast::<PyDict>() {
            // A dict subclass is read as `dict.items(value)`, without its own item access.
            write_items(out, value, types, depth)?;
        } else {
            return declined();
        }
    }
    Ok(())
}

/// `_encode_value`: the same bytes as the Python text.
#[pyfunction]
fn encode_value<'py>(value: &Bound<'py, PyAny>) -> PyResult<Bound<'py, PyBytes>> {
    let py = value.py();
    guarded(|| {
        let mut out = Text::new()?;
        write_value(&mut out, value, types(py)?, 0)?;
        Ok(PyBytes::new(py, &out.0))
    })
}

/// `json.dumps(notes)` for notes that hold only text.
#[pyfunction]
fn encode_notes<'py>(notes: &Bound<'py, PyAny>) -> PyResult<Bound<'py, PyBytes>> {
    guarded(|| {
        let Ok(notes) = notes.cast_exact::<PyDict>() else { return declined() };
        let mut out = Text::new()?;
        out.put(b"{")?;
        for (at, (key, value)) in notes.iter().enumerate() {
            let (Ok(key), Ok(value)) = (key.cast_exact::<PyString>(), value.cast_exact::<PyString>()) else {
                return declined();
            };
            if at > 0 {
                out.put(b",")?;
            }
            out.string(utf8(key)?)?;
            out.put(b":")?;
            out.string(utf8(value)?)?;
        }
        out.put(b"}")?;
        Ok(PyBytes::new(notes.py(), &out.0))
    })
}

/// Room for `text` and one more character, or Python takes over.
fn append(value: &mut String, text: &str) -> PyResult<()> {
    value.try_reserve(text.len() + 4).or_else(|_| declined())?;
    value.push_str(text);
    Ok(())
}

/// A short string at a given point in a row often repeats in the next row.
/// Keep the complete quoted token: neither the field's name nor its position
/// alone is evidence that the value is the same.
const WORDS: usize = 96;
const WORD_BYTES: usize = 96;
type Words = Vec<Option<(Vec<u8>, Py<PyString>)>>;

/// Reads only the compact text this codec writes; anything else is declined.
pub(super) struct Reader<'a> {
    text: &'a str,
    at: usize,
    words: Option<&'a mut Words>,
    slot: usize,
    reverse: bool,
}

impl<'a> Reader<'a> {
    pub(super) fn new(raw: &'a [u8]) -> PyResult<Self> {
        let Ok(text) = std::str::from_utf8(raw) else { return declined() };
        Ok(Reader { text, at: 0, words: None, slot: 0, reverse: false })
    }

    pub(super) fn peek(&self) -> u8 {
        self.text.as_bytes().get(self.at).copied().unwrap_or(0)
    }

    pub(super) fn eat(&mut self, literal: &str) -> PyResult<()> {
        // `value` may have stepped past the end of a cut text.
        match self.text.as_bytes().get(self.at..) {
            Some(rest) if rest.starts_with(literal.as_bytes()) => {
                self.at += literal.len();
                Ok(())
            }
            _ => declined(),
        }
    }

    /// The fields of a tagged mapping; `part` reads the value of each from its tag to its end.
    fn fields(&mut self, mut part: impl FnMut(&mut Self, &str) -> PyResult<()>) -> PyResult<()> {
        self.eat("[\"d\",[")?;
        let mut keys = Vec::new();
        self.list("]", |reader| {
            reader.eat("[")?;
            let key = reader.string()?;
            reader.eat(",")?;
            part(reader, &key)?;
            new_key(&mut keys, key)?;
            reader.eat("]")
        })?;
        self.eat("]")
    }

    /// A text as it is written, quotes and escapes included; None for null.
    fn token(&mut self) -> PyResult<Option<&'a str>> {
        self.eat("[\"v\",")?;
        let start = self.at;
        let found = if self.peek() == b'n' {
            self.eat("null")?;
            None
        } else {
            self.string()?;
            Some(&self.text[start..self.at])
        };
        self.eat("]")?;
        Ok(found)
    }

    /// The text of a `tag` value that is written without an escape: a time or an amount.
    fn tagged(&mut self, tag: &str) -> PyResult<&'a str> {
        self.eat("[\"")?;
        self.eat(tag)?;
        self.eat("\",")?;
        let Cow::Borrowed(text) = self.string()? else { return declined() };
        self.eat("]")?;
        Ok(text)
    }

    /// The value as `json.dumps(..., ensure_ascii=False, separators=(",", ":"))` writes it, or only read past it.
    /// Its texts and whole numbers stand in the staged text as that writes them: `string` and `number` decline others.
    fn plain(&mut self, py: Python<'_>, out: &mut Option<&mut Text>, depth: usize) -> PyResult<()> {
        if depth > DEPTH {
            return declined();
        }
        let put = |out: &mut Option<&mut Text>, bytes: &[u8]| out.as_mut().map_or(Ok(()), |out| out.put(bytes));
        self.eat("[\"")?;
        let tag = self.peek();
        self.at += 1;
        self.eat("\",")?;
        match tag {
            b'v' => {
                let start = self.at;
                match self.peek() {
                    b'"' => self.string().map(|_| ())?,
                    b'n' => self.eat("null")?,
                    b't' => self.eat("true")?,
                    b'f' => self.eat("false")?,
                    _ => {
                        let value = self.number(py)?;
                        if out.is_some() && value.is_instance_of::<PyFloat>() {
                            put(out, value.repr()?.to_str()?.as_bytes())?;
                            return self.eat("]");
                        }
                    }
                }
                put(out, &self.text.as_bytes()[start..self.at])?;
            }
            b'd' | b't' | b'l' => {
                put(out, if tag == b'd' { b"{" } else { b"[" })?;
                self.eat("[")?;
                let (mut first, mut keys) = (true, Vec::new());
                self.list("]", |reader| {
                    if !std::mem::take(&mut first) {
                        put(out, b",")?;
                    }
                    if tag != b'd' {
                        return reader.plain(py, out, depth + 1);
                    }
                    reader.eat("[")?;
                    let start = reader.at;
                    let key = reader.string()?;
                    new_key(&mut keys, key)?;
                    put(out, &reader.text.as_bytes()[start..reader.at])?;
                    put(out, b":")?;
                    reader.eat(",")?;
                    reader.plain(py, out, depth + 1)?;
                    reader.eat("]")
                })?;
                put(out, if tag == b'd' { b"}" } else { b"]" })?;
            }
            _ => return declined(),
        }
        self.eat("]")
    }

    pub(super) fn end(&self) -> PyResult<()> {
        if self.at == self.text.len() { Ok(()) } else { declined() }
    }

    /// The parts between commas up to `close`, which is consumed.
    pub(super) fn list(&mut self, close: &str, mut part: impl FnMut(&mut Self) -> PyResult<()>) -> PyResult<()> {
        if self.peek() != close.as_bytes()[0] {
            loop {
                part(self)?;
                if self.peek() != b',' {
                    break;
                }
                self.at += 1;
            }
        }
        self.eat(close)
    }

    pub(super) fn string(&mut self) -> PyResult<Cow<'a, str>> {
        self.eat("\"")?;
        let bytes = self.text.as_bytes();
        let mut from = self.at;
        if bytes.len() - from >= WIDE_TEXT {
            self.at += plain_prefix(&bytes[from..]);
        }
        let mut owned: Option<String> = None;
        loop {
            match bytes.get(self.at) {
                Some(b'"') => {
                    let tail = &self.text[from..self.at];
                    self.at += 1;
                    return Ok(match owned {
                        None => Cow::Borrowed(tail),
                        Some(mut value) => {
                            append(&mut value, tail)?;
                            Cow::Owned(value)
                        }
                    });
                }
                Some(b'\\') => {
                    let value = owned.get_or_insert_with(String::new);
                    if value.capacity() == 0 {
                        value.try_reserve((bytes.len() - from).min(1024)).or_else(|_| declined())?;
                    }
                    append(value, &self.text[from..self.at])?;
                    let mark = bytes.get(self.at + 1).copied();
                    self.at += 2;
                    // `append` keeps room for this one character.
                    value.push(match mark {
                        Some(b'"') => '"',
                        Some(b'\\') => '\\',
                        Some(b'n') => '\n',
                        Some(b'r') => '\r',
                        Some(b't') => '\t',
                        Some(b'f') => '\x0c',
                        Some(b'b') => '\x08',
                        Some(b'u') => self.control()?,
                        _ => return declined(),
                    });
                    from = self.at;
                }
                Some(byte) if *byte >= 0x20 => self.at += 1,
                _ => return declined(),
            }
        }
    }

    /// The four digits of `\u00XX`, the only such escape the writer makes.
    fn control(&mut self) -> PyResult<char> {
        let digits = self.text.as_bytes().get(self.at..self.at + 4);
        let Some([b'0', b'0', high @ b'0'..=b'1', low @ (b'0'..=b'9' | b'a'..=b'f')]) = digits else {
            return declined();
        };
        self.at += 4;
        let low = if low.is_ascii_digit() { low - b'0' } else { low - b'a' + 10 };
        match (high - b'0') * 16 + low {
            // These five have an escape of their own.
            0x08 | 0x09 | 0x0a | 0x0c | 0x0d => declined(),
            value => Ok(char::from(value)),
        }
    }

    fn digits(&mut self) -> PyResult<()> {
        let start = self.at;
        while self.peek().is_ascii_digit() {
            self.at += 1;
        }
        if self.at == start { declined() } else { Ok(()) }
    }

    /// JSON's number grammar, so a text Python would refuse is not read here.
    pub(super) fn number<'py>(&mut self, py: Python<'py>) -> PyResult<Bound<'py, PyAny>> {
        let start = self.at;
        if self.peek() == b'-' {
            self.at += 1;
        }
        if self.peek() == b'0' {
            self.at += 1;
        } else {
            self.digits()?;
        }
        let whole = self.at;
        if self.peek() == b'.' {
            self.at += 1;
            self.digits()?;
        }
        if matches!(self.peek(), b'e' | b'E') {
            self.at += 1;
            if matches!(self.peek(), b'+' | b'-') {
                self.at += 1;
            }
            self.digits()?;
        }
        let text = &self.text[start..self.at];
        if self.at == whole {
            if text == "-0" {
                return declined();
            }
            let Ok(value) = text.parse::<i64>() else { return declined() };
            return Ok(value.into_pyobject(py)?.into_any());
        }
        match text.parse::<f64>() {
            Ok(value) if value.is_finite() => Ok(PyFloat::new(py, value).into_any()),
            _ => declined(),
        }
    }

    fn integer(&mut self, py: Python<'_>) -> PyResult<i64> {
        self.eat("[\"v\",")?;
        let value = self.number(py)?;
        let Ok(value) = value.cast_exact::<PyInt>() else { return declined() };
        self.eat("]")?;
        value.extract()
    }

    fn scalar<'py>(&mut self, py: Python<'py>) -> PyResult<Bound<'py, PyAny>> {
        match self.peek() {
            b'"' => Ok(self.word(py, false)?.into_any()),
            b'n' => self.eat("null").map(|()| py.None().into_bound(py)),
            b't' => self.eat("true").map(|()| PyBool::new(py, true).to_owned().into_any()),
            b'f' => self.eat("false").map(|()| PyBool::new(py, false).to_owned().into_any()),
            _ => self.number(py),
        }
    }

    fn word<'py>(&mut self, py: Python<'py>, key: bool) -> PyResult<Bound<'py, PyString>> {
        let start = self.at;
        // A joined scan alternates two layouts. Start them at opposite ends of
        // the same bounded table. Wide objects can still use all of its slots.
        let index = if self.reverse && self.slot < WORDS { WORDS - 1 - self.slot } else { self.slot };
        self.slot += 1;
        if let Some(Some((token, value))) = self.words.as_ref().and_then(|words| words.get(index)) {
            if self.text.as_bytes()[start..].starts_with(token) {
                self.at += token.len();
                return Ok(value.bind(py).clone());
            }
        }
        let word = match self.string()? {
            Cow::Borrowed(text) if key => PyString::intern(py, text),
            text => PyString::new(py, &text),
        };
        if self.at - start <= WORD_BYTES {
            if let Some(slot) = self.words.as_mut().and_then(|words| words.get_mut(index)) {
                let token = &self.text.as_bytes()[start..self.at];
                let mut bytes = slot.take().map(|(raw, _)| raw).unwrap_or_default();
                bytes.clear();
                bytes.try_reserve_exact(WORD_BYTES).or_else(|_| declined())?;
                bytes.extend_from_slice(token);
                *slot = Some((bytes, word.clone().unbind()));
            }
        }
        Ok(word)
    }

    fn value<'py>(&mut self, py: Python<'py>, types: &Types, depth: usize) -> PyResult<Bound<'py, PyAny>> {
        if depth > DEPTH {
            return declined();
        }
        self.eat("[\"")?;
        let tag = self.peek();
        self.at += 1;
        // Checked by `eat` on bytes: a cut inside a character cannot match the quote.
        self.eat("\",")?;
        let value = match tag {
            b'v' => self.scalar(py)?,
            b'd' => {
                let dict = PyDict::new(py);
                self.eat("[")?;
                self.list("]", |reader| {
                    reader.eat("[")?;
                    let key = reader.word(py, true)?;
                    reader.eat(",")?;
                    dict.set_item(key, reader.value(py, types, depth + 1)?)?;
                    reader.eat("]")
                })?;
                dict.into_any()
            }
            b't' | b'l' => {
                let mut values = Vec::new();
                self.eat("[")?;
                self.list("]", |reader| {
                    let value = reader.value(py, types, depth + 1)?;
                    if values.try_reserve(1).is_err() {
                        return declined();
                    }
                    values.push(value);
                    Ok(())
                })?;
                if tag == b't' { PyTuple::new(py, values)?.into_any() } else { PyList::new(py, values)?.into_any() }
            }
            // Python reads the whole text before it builds these, so it also reports a refusal.
            b'm' => types.decimal.bind(py).call1((self.string()?.as_ref(),)).or_else(|_| declined())?,
            b'z' => types.from_iso.bind(py).call1((self.string()?.as_ref(),)).or_else(|_| declined())?,
            _ => return declined(),
        };
        self.eat("]")?;
        Ok(value)
    }
}

/// `_decode_value`: an equal value with the same types and key order.
#[pyfunction]
fn decode_value<'py>(py: Python<'py>, raw: &[u8]) -> PyResult<Bound<'py, PyAny>> {
    guarded(|| {
        let mut reader = Reader::new(raw)?;
        let value = reader.value(py, types(py)?, 0)?;
        reader.end()?;
        Ok(value)
    })
}

#[pyfunction]
#[pyo3(signature = (raw, intern_keys=true))]
fn decode_notes<'py>(py: Python<'py>, raw: &[u8], intern_keys: bool) -> PyResult<Bound<'py, PyDict>> {
    guarded(|| {
        let mut reader = Reader::new(raw)?;
        let notes = PyDict::new(py);
        reader.eat("{")?;
        reader.list("}", |reader| {
            let key = reader.word(py, intern_keys)?;
            reader.eat(":")?;
            let value = reader.string()?;
            notes.set_item(key, PyString::new(py, &value))
        })?;
        reader.end()?;
        Ok(notes)
    })
}

fn deflate(encoder: &mut Compress, raw: &[u8], out: &mut Text) -> PyResult<()> {
    loop {
        out.reserve(raw.len() / 2 + 64)?;
        let read = encoder.total_in() as usize;
        match encoder.compress_vec(&raw[read..], &mut out.0, FlushCompress::Finish) {
            // zlib-rs takes at most 4 GiB in one call and would end the stream there.
            Ok(Status::StreamEnd) if encoder.total_in() == raw.len() as u64 => return Ok(()),
            Ok(Status::StreamEnd) => return declined(),
            Ok(_) => {} // The buffer was full.
            Err(_) => return declined(),
        }
    }
}

/// `zlib.compress(raw, 1)`: a zlib stream of the same text, not always the same bytes.
#[pyfunction]
fn compress<'py>(py: Python<'py>, raw: &[u8]) -> PyResult<Bound<'py, PyBytes>> {
    guarded(|| {
        let mut out = Text(Vec::new());
        deflate(&mut Compress::new(Compression::new(1), true), raw, &mut out)?;
        Ok(PyBytes::new(py, &out.0))
    })
}

/// A batch reuses the encoder's workspace. Each item is a complete,
/// independent stream and is frozen before the input iterator advances.
#[pyclass(module = "app._native")]
struct StagedWriter {
    encoder: Option<Compress>,
}

#[pymethods]
impl StagedWriter {
    #[new]
    fn new() -> Self {
        Self { encoder: None }
    }

    fn pack<'py>(&mut self, py: Python<'py>, raw: &[u8]) -> PyResult<Bound<'py, PyBytes>> {
        guarded(|| {
            let mut encoder = match self.encoder.take() {
                Some(mut encoder) => {
                    encoder.reset();
                    encoder
                }
                None => Compress::new(Compression::new(1), true),
            };
            let mut out = Text(Vec::new());
            out.put(&(raw.len() as u64).to_be_bytes())?;
            deflate(&mut encoder, raw, &mut out)?;
            let packed = PyBytes::new(py, &out.0);
            self.encoder = Some(encoder);
            Ok(packed)
        })
    }
}

fn inflate(decoder: &mut Decompress, stream: &[u8], raw: &mut [u8]) -> PyResult<()> {
    let status = decoder.decompress(stream, raw, FlushDecompress::Finish);
    // Only StreamEnd says the checksum was read and matched.
    if matches!(status, Ok(Status::StreamEnd))
        && decoder.total_out() == raw.len() as u64
        && decoder.total_in() == stream.len() as u64
    {
        Ok(())
    } else {
        declined()
    }
}

/// The `size` bytes a zlib stream after `offset` holds. A stream that is damaged or cut,
/// holds another length or is followed by anything is declined, and Python reports it.
#[pyfunction]
fn decompress<'py>(py: Python<'py>, payload: &[u8], offset: usize, size: usize) -> PyResult<Bound<'py, PyBytes>> {
    guarded(|| {
        let Some(stream) = payload.get(offset..) else { return declined() };
        // DEFLATE cannot expand further than this, so a false size allocates nothing large.
        if size / 1032 > stream.len() {
            return declined();
        }
        PyBytes::new_with(py, size, |raw| inflate(&mut Decompress::new(true), stream, raw))
    })
}

/// One plan reuses the inflater and its output buffer. Never read ahead of
/// a yielded alias: it can edit, rebind or delete the next item.
#[pyclass(module = "app._native")]
struct StagedReader {
    decoder: Decompress,
    raw: Vec<u8>,
    words: Words,
}

#[pymethods]
impl StagedReader {
    #[classattr]
    const MAX_SIZE: u64 = 64 * 1024;

    #[new]
    fn new() -> PyResult<Self> {
        guarded(|| {
            let mut words = Vec::new();
            words.try_reserve_exact(WORDS).or_else(|_| declined())?;
            words.resize_with(WORDS, || None);
            Ok(Self { decoder: Decompress::new(true), raw: Vec::new(), words })
        })
    }

    #[pyo3(signature = (payload, limit, journal=false))]
    fn read<'py>(
        &mut self,
        py: Python<'py>,
        payload: &[u8],
        limit: usize,
        journal: bool,
    ) -> PyResult<(usize, Bound<'py, PyAny>)> {
        guarded(|| {
            let size = self.open(payload, limit)?;
            let mut reader = Reader::new(&self.raw)?;
            reader.words = Some(&mut self.words);
            reader.reverse = journal;
            let value = reader.value(py, types(py)?, 0)?;
            reader.end()?;
            Ok((size, value))
        })
    }

    /// A staged record as the journal keeps it: the values of `columns`, its notes as JSON text without the note
    /// `taken`, which is returned beside them, and the bytes of that text. Notes that hold `added` are declined.
    fn journal<'py>(
        &mut self,
        py: Python<'py>,
        payload: &[u8],
        limit: usize,
        columns: Vec<String>,
        taken: &str,
        added: &str,
    ) -> PyResult<(usize, Vec<Bound<'py, PyAny>>, Bound<'py, PyString>, usize, Option<Bound<'py, PyAny>>)> {
        guarded(|| {
            let size = self.open(payload, limit)?;
            let types = types(py)?;
            let mut reader = Reader::new(&self.raw)?;
            let mut found = vec![None; columns.len()];
            let (mut notes, mut cells) = (None, None);
            reader.fields(|reader, key| {
                if key != "details" {
                    let value = reader.value(py, types, 1)?;
                    if let Some(at) = columns.iter().position(|name| name == key) {
                        found[at] = Some(value);
                    }
                    return Ok(());
                }
                let mut out = Text::new()?;
                out.put(b"{")?;
                reader.fields(|reader, key| {
                    if key == added {
                        return declined();
                    }
                    if key == taken {
                        let value = reader.value(py, types, 2)?;
                        cells = if value.is_none() { None } else { Some(value) };
                        return Ok(());
                    }
                    if out.0.len() > 1 {
                        out.put(b",")?;
                    }
                    out.string(key)?;
                    out.put(b":")?;
                    reader.plain(py, &mut Some(&mut out), 2)
                })?;
                out.put(b"}")?;
                notes = Some(out);
                Ok(())
            })?;
            reader.end()?;
            let (Some(values), Some(notes)) = (found.into_iter().collect::<Option<Vec<_>>>(), notes) else {
                return declined();
            };
            let Ok(text) = std::str::from_utf8(&notes.0) else { return declined() };
            Ok((size, values, PyString::new(py, text), notes.0.len(), cells))
        })
    }

    /// A staged record and its row, where they agree: None for a record that books no row; else the record's
    /// `flow_sha256`, the texts `flow_digest` and `_facts` hash (fingerprint, facts, own side) and the transaction
    /// number. What the two Python functions would refuse, and a record with a note of `proofs`, is declined.
    fn agreed<'py>(
        &mut self,
        py: Python<'py>,
        position: i64,
        record: &[u8],
        row: Option<&[u8]>,
        limit: usize,
        proofs: Vec<String>,
    ) -> PyResult<(usize, Option<Agreed<'py>>)> {
        guarded(|| {
            let mut size = self.open(record, limit)?;
            let mut reader = Reader::new(&self.raw)?;
            let (mut number, mut accepted, mut key, mut digest) = (None, None, None, None);
            let mut noted = false;
            reader.fields(|reader, name| match name {
                "record_no" => reader.integer(py).map(|value| number = Some(value)),
                "disposition" => reader.token().map(|text| accepted = text.map(|text| text == "\"accepted\"")),
                "record_key" => reader.token().map(|text| key = text.map(str::to_owned)),
                "details" => reader.fields(|reader, name| {
                    if name == "flow_sha256" {
                        digest = reader.token()?.map(|text| PyString::new(py, text.trim_matches('"')));
                        return Ok(());
                    }
                    if proofs.iter().any(|proof| proof == name) {
                        return declined();
                    }
                    reader.plain(py, &mut None, 2)
                }).map(|()| noted = true),
                _ => reader.plain(py, &mut None, 1),
            })?;
            reader.end()?;
            if !noted || number != Some(position) || accepted != Some(row.is_some()) {
                return declined();
            }
            let Some(row) = row else { return Ok((size, None)) };
            let (Some(key), Some(digest)) = (key, digest) else { return declined() };
            size += self.open(row, limit)?;
            let found = Facts::read(py, &self.raw)?;
            if found.position != Some(position) || found.key != Some(key.as_str()) {
                return declined();
            }
            let (fingerprint, facts, own) = found.texts()?;
            let number = PyString::new(py, &Reader::new(found.texts[0].as_bytes())?.string()?);
            let bytes = |text: Text| PyBytes::new(py, &text.0);
            Ok((size, Some((digest, bytes(fingerprint), bytes(facts), bytes(own), number))))
        })
    }
}

type Agreed<'py> =
    (Bound<'py, PyString>, Bound<'py, PyBytes>, Bound<'py, PyBytes>, Bound<'py, PyBytes>, Bound<'py, PyString>);

impl StagedReader {
    /// Unpack one item into the buffer and return its size.
    fn open(&mut self, payload: &[u8], limit: usize) -> PyResult<usize> {
        let Some((header, stream)) = payload.split_first_chunk::<8>() else { return declined() };
        let size = u64::from_be_bytes(*header);
        // Larger single items use the ordinary reader and leave no large buffer behind.
        if size > Self::MAX_SIZE || size > limit as u64 || size / 1032 > stream.len() as u64 {
            return declined();
        }
        let size = size as usize;
        self.raw.clear();
        self.raw.try_reserve_exact(size.next_power_of_two()).or_else(|_| declined())?;
        self.raw.resize(size, 0);
        self.decoder.reset(true);
        inflate(&mut self.decoder, stream, &mut self.raw)?;
        Ok(size)
    }
}

/// The text fields of a row in the order both fingerprints write them; own account and name follow.
const TEXTS: [&str; 12] = [
    "trade_no", "payer_name", "payer_account", "payer_bank", "payee_name", "payee_account", "payee_bank", "currency",
    "summary", "channel", "self_account", "self_name",
];

/// The facts of a staged row, each text as its JSON token.
struct Facts<'a> {
    texts: [&'a str; 12],
    time: &'a str,
    amount: String,
    balance: Option<String>,
    position: Option<i64>,
    key: Option<&'a str>,
}

/// An amount of at most two decimals as `format(value, ".2f")` writes it. Any other form is left to Python.
pub(super) fn cents(text: &str) -> PyResult<String> {
    let digits = text.strip_prefix('-').unwrap_or(text);
    let (whole, part) = digits.split_once('.').unwrap_or((digits, ""));
    let figures = |text: &str| text.bytes().all(|byte| byte.is_ascii_digit());
    if whole.is_empty() || whole.len() > 1 && whole.starts_with('0') || whole.len() > 20 || part.len() > 2 || digits.ends_with('.') || !figures(whole) || !figures(part) {
        return declined();
    }
    Ok(format!("{}.{part:0<2}", &text[..text.len() - digits.len() + whole.len()]))
}

/// `2026-01-02T03:04:05` with this separator, with or without six decimals: no zone, no year that strftime writes shorter.
pub(super) fn moment(py: Python<'_>, time: &str, separator: u8) -> PyResult<()> {
    let bytes = time.as_bytes();
    let form = bytes.iter().enumerate().all(|(at, byte)| match at {
        4 | 7 => *byte == b'-',
        10 => *byte == separator,
        13 | 16 => *byte == b':',
        19 => *byte == b'.',
        _ => byte.is_ascii_digit(),
    });
    if !matches!(bytes.len(), 19 | 26) || !form || bytes[0] == b'0' {
        return declined();
    }
    // A day or an hour there is not is refused by Python.
    types(py)?.from_iso.bind(py).call1((time,)).map(|_| ()).or_else(|_| declined())
}

/// Of a name written twice Python keeps the last value; the writer never does that, and it is not judged here.
fn new_key<'a>(keys: &mut Vec<Cow<'a, str>>, key: Cow<'a, str>) -> PyResult<()> {
    if keys.contains(&key) {
        return declined();
    }
    keys.try_reserve(1).or_else(|_| declined())?;
    keys.push(key);
    Ok(())
}

impl<'a> Facts<'a> {
    fn read(py: Python<'_>, raw: &'a [u8]) -> PyResult<Self> {
        let mut reader = Reader::new(raw)?;
        let mut texts = [None; 12];
        let (mut time, mut amount, mut balance, mut position, mut key) = (None, None, None, None, None);
        reader.fields(|reader, name| {
            if let Some(at) = TEXTS.iter().position(|field| *field == name) {
                texts[at] = Some(reader.token()?.unwrap_or("\"\""));
                return Ok(());
            }
            match name {
                "trade_time" => time = Some(reader.tagged("z")?),
                "amount" => amount = Some(cents(reader.tagged("m")?)?),
                "balance" if reader.text[reader.at..].starts_with("[\"v\",") => match reader.token()? {
                    None => balance = None,
                    Some(_) => return declined(),
                },
                "balance" => balance = Some(cents(reader.tagged("m")?)?),
                // A time written with an offset has facts of its own.
                "trade_time_utc" | "trade_time_original" | "trade_time_offset" => {
                    if reader.token()?.is_some() {
                        return declined();
                    }
                }
                "_source_row" => position = Some(reader.integer(py)?),
                "_record_key" => key = reader.token()?,
                _ => reader.plain(py, &mut None, 1)?,
            }
            Ok(())
        })?;
        reader.end()?;
        let (Some(time), Some(amount)) = (time, amount) else { return declined() };
        moment(py, time, b'T')?;
        // Zero and less are refused by Python.
        if amount.starts_with('-') || amount.bytes().all(|byte| matches!(byte, b'0' | b'.')) {
            return declined();
        }
        let mut known = [""; 12];
        for (at, text) in texts.into_iter().enumerate() {
            let Some(text) = text else { return declined() };
            known[at] = text;
        }
        Ok(Facts { texts: known, time, amount, balance, position, key })
    }

    /// What `flow_digest` hashes, what `_facts` hashes of the record, and of its own side.
    fn texts(&self) -> PyResult<(Text, Text, Text)> {
        let [number, payer, payer_account, payer_bank, payee, payee_account, payee_bank, currency, summary, channel, own, own_name] =
            self.texts;
        let amount = format!("\"{}\"", self.amount);
        let balance = self.balance.as_ref().map_or("null".to_owned(), |text| format!("\"{text}\""));
        let written = format!("\"{} {}\"", &self.time[..10], &self.time[11..]);
        let precise = format!("\"{}{}\"", self.time, if self.time.len() == 19 { ".000000" } else { "" });
        let list = |parts: &[&str]| {
            let mut out = Text::new()?;
            out.put(b"[")?;
            for (at, part) in parts.iter().enumerate() {
                if at > 0 {
                    out.put(b",")?;
                }
                out.put(part.as_bytes())?;
            }
            out.put(b"]")?;
            Ok::<_, PyErr>(out)
        };
        Ok((
            list(&[number, &written, payer, payer_account, payer_bank, payee, payee_account, payee_bank, &amount, &balance,
                currency, summary, channel])?,
            list(&[&precise, number, payer, payer_account, payer_bank, payee, payee_account, payee_bank, currency, summary,
                channel, &amount, &balance])?,
            list(&[own, own_name])?,
        ))
    }
}

pub fn register(m: &Bound<'_, PyModule>) -> PyResult<()> {
    m.add_class::<StagedReader>()?;
    m.add_class::<StagedWriter>()?;
    m.add_function(wrap_pyfunction!(configure_staged, m)?)?;
    m.add_function(wrap_pyfunction!(encode_value, m)?)?;
    m.add_function(wrap_pyfunction!(decode_value, m)?)?;
    m.add_function(wrap_pyfunction!(encode_notes, m)?)?;
    m.add_function(wrap_pyfunction!(decode_notes, m)?)?;
    m.add_function(wrap_pyfunction!(compress, m)?)?;
    m.add_function(wrap_pyfunction!(decompress, m)?)
}
