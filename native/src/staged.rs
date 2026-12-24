//! The staged import codec of `app/import_staging.py`: tagged JSON text and its DEFLATE wrapper.

use std::borrow::Cow;
use std::io::Write;

use flate2::{write::ZlibEncoder, Compression, Decompress, FlushDecompress, Status};
use pyo3::intern;
use pyo3::prelude::*;
use pyo3::sync::PyOnceLock;
use pyo3::types::{PyBool, PyBytes, PyDict, PyFloat, PyInt, PyList, PyString, PyTuple, PyType};

use crate::Declined;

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

fn declined<T>() -> PyResult<T> {
    Err(Declined::new_err("outside the native subset"))
}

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

/// One JSON string as `json.dumps(..., ensure_ascii=False)` writes it.
fn write_text(out: &mut Vec<u8>, value: &str) {
    out.push(b'"');
    let bytes = value.as_bytes();
    let mut start = 0;
    for (at, &byte) in bytes.iter().enumerate() {
        if byte >= 0x20 && byte != b'"' && byte != b'\\' {
            continue;
        }
        out.extend_from_slice(&bytes[start..at]);
        start = at + 1;
        match byte {
            b'"' => out.extend_from_slice(b"\\\""),
            b'\\' => out.extend_from_slice(b"\\\\"),
            b'\n' => out.extend_from_slice(b"\\n"),
            b'\r' => out.extend_from_slice(b"\\r"),
            b'\t' => out.extend_from_slice(b"\\t"),
            0x0c => out.extend_from_slice(b"\\f"),
            0x08 => out.extend_from_slice(b"\\b"),
            _ => out.extend_from_slice(format!("\\u{byte:04x}").as_bytes()),
        }
    }
    out.extend_from_slice(&bytes[start..]);
    out.push(b'"');
}

fn write_items(out: &mut Vec<u8>, dict: &Bound<'_, PyDict>, types: &Types, depth: usize) -> PyResult<()> {
    out.extend_from_slice(b"[\"d\",[");
    for (at, (key, item)) in dict.iter().enumerate() {
        out.extend_from_slice(if at == 0 { b"[" } else { b",[" });
        let Ok(key) = key.cast_exact::<PyString>() else { return declined() };
        write_text(out, utf8(key)?);
        out.push(b',');
        write_value(out, &item, types, depth + 1)?;
        out.push(b']');
    }
    out.extend_from_slice(b"]]");
    Ok(())
}

fn write_sequence<'py>(
    out: &mut Vec<u8>,
    tag: u8,
    values: impl Iterator<Item = Bound<'py, PyAny>>,
    types: &Types,
    depth: usize,
) -> PyResult<()> {
    out.extend_from_slice(&[b'[', b'"', tag, b'"', b',', b'[']);
    for (at, item) in values.enumerate() {
        if at > 0 {
            out.push(b',');
        }
        write_value(out, &item, types, depth + 1)?;
    }
    out.extend_from_slice(b"]]");
    Ok(())
}

fn write_value(out: &mut Vec<u8>, value: &Bound<'_, PyAny>, types: &Types, depth: usize) -> PyResult<()> {
    let py = value.py();
    if depth > DEPTH {
        return declined();
    }
    if let Ok(value) = value.cast_exact::<PyString>() {
        out.extend_from_slice(b"[\"v\",");
        write_text(out, utf8(value)?);
        out.push(b']');
    } else if value.is_none() {
        out.extend_from_slice(b"[\"v\",null]");
    } else if let Ok(value) = value.cast_exact::<PyBool>() {
        out.extend_from_slice(if value.is_true() { b"[\"v\",true]" } else { b"[\"v\",false]" });
    } else if value.is_exact_instance_of::<PyInt>() {
        let Ok(value) = value.extract::<i64>() else { return declined() };
        write!(out, "[\"v\",{value}]")?;
    } else if let Ok(value) = value.cast_exact::<PyFloat>() {
        if !value.value().is_finite() {
            return declined();
        }
        out.extend_from_slice(b"[\"v\",");
        out.extend_from_slice(utf8(&value.repr()?)?.as_bytes());
        out.push(b']');
    } else if let Ok(value) = value.cast_exact::<PyDict>() {
        write_items(out, value, types, depth)?;
    } else if let Ok(value) = value.cast_exact::<PyTuple>() {
        write_sequence(out, b't', value.iter(), types, depth)?;
    } else if let Ok(value) = value.cast_exact::<PyList>() {
        write_sequence(out, b'l', value.iter(), types, depth)?;
    } else {
        let kind = value.get_type();
        if kind.is(types.decimal.bind(py)) {
            out.extend_from_slice(b"[\"m\",");
            write_text(out, utf8(&value.str()?)?);
            out.push(b']');
        } else if kind.is(types.datetime.bind(py)) {
            let written = value.call_method0(intern!(py, "isoformat"))?;
            out.extend_from_slice(b"[\"z\",");
            write_text(out, utf8(written.cast::<PyString>()?)?);
            out.push(b']');
        } else if let Ok(value) = value.cast_exact::<PyBytes>() {
            out.extend_from_slice(b"[\"b\",\"");
            for byte in value.as_bytes() {
                write!(out, "{byte:02x}")?;
            }
            out.extend_from_slice(b"\"]");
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
    let mut out = Vec::with_capacity(4096);
    write_value(&mut out, value, types(py)?, 0)?;
    Ok(PyBytes::new(py, &out))
}

/// `json.dumps(notes)` for notes that hold only text.
#[pyfunction]
fn encode_notes<'py>(notes: &Bound<'py, PyAny>) -> PyResult<Bound<'py, PyBytes>> {
    let Ok(notes) = notes.cast_exact::<PyDict>() else { return declined() };
    let mut out = Vec::with_capacity(4096);
    out.push(b'{');
    for (at, (key, value)) in notes.iter().enumerate() {
        let (Ok(key), Ok(value)) = (key.cast_exact::<PyString>(), value.cast_exact::<PyString>()) else {
            return declined();
        };
        if at > 0 {
            out.push(b',');
        }
        write_text(&mut out, utf8(key)?);
        out.push(b':');
        write_text(&mut out, utf8(value)?);
    }
    out.push(b'}');
    Ok(PyBytes::new(notes.py(), &out))
}

/// Reads only the compact text this codec writes; anything else is declined.
struct Reader<'a> {
    text: &'a str,
    at: usize,
}

impl<'a> Reader<'a> {
    fn new(raw: &'a [u8]) -> PyResult<Self> {
        std::str::from_utf8(raw).map_or_else(|_| declined(), |text| Ok(Reader { text, at: 0 }))
    }

    fn peek(&self) -> u8 {
        self.text.as_bytes().get(self.at).copied().unwrap_or(0)
    }

    fn eat(&mut self, literal: &str) -> PyResult<()> {
        // `value` may have stepped past the end of a cut text.
        match self.text.as_bytes().get(self.at..) {
            Some(rest) if rest.starts_with(literal.as_bytes()) => {
                self.at += literal.len();
                Ok(())
            }
            _ => declined(),
        }
    }

    fn end(&self) -> PyResult<()> {
        if self.at == self.text.len() { Ok(()) } else { declined() }
    }

    /// The parts between commas up to `close`, which is consumed.
    fn list(&mut self, close: &str, mut part: impl FnMut(&mut Self) -> PyResult<()>) -> PyResult<()> {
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

    fn string(&mut self) -> PyResult<Cow<'a, str>> {
        self.eat("\"")?;
        let bytes = self.text.as_bytes();
        let mut from = self.at;
        let mut owned: Option<String> = None;
        loop {
            match bytes.get(self.at) {
                Some(b'"') => {
                    let tail = &self.text[from..self.at];
                    self.at += 1;
                    return Ok(match owned {
                        None => Cow::Borrowed(tail),
                        Some(mut value) => {
                            value.push_str(tail);
                            Cow::Owned(value)
                        }
                    });
                }
                Some(b'\\') => {
                    let value = owned.get_or_insert_with(String::new);
                    value.push_str(&self.text[from..self.at]);
                    let mark = bytes.get(self.at + 1).copied();
                    self.at += 2;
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
        Ok(char::from((high - b'0') * 16 + low))
    }

    fn digits(&mut self) -> PyResult<()> {
        let start = self.at;
        while self.peek().is_ascii_digit() {
            self.at += 1;
        }
        if self.at == start { declined() } else { Ok(()) }
    }

    /// JSON's number grammar, so a text Python would refuse is not read here.
    fn number<'py>(&mut self, py: Python<'py>) -> PyResult<Bound<'py, PyAny>> {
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
            let Ok(value) = text.parse::<i64>() else { return declined() };
            return Ok(value.into_pyobject(py)?.into_any());
        }
        match text.parse::<f64>() {
            Ok(value) if value.is_finite() => Ok(PyFloat::new(py, value).into_any()),
            _ => declined(),
        }
    }

    fn scalar<'py>(&mut self, py: Python<'py>) -> PyResult<Bound<'py, PyAny>> {
        match self.peek() {
            b'"' => Ok(PyString::new(py, &self.string()?).into_any()),
            b'n' => self.eat("null").map(|()| py.None().into_bound(py)),
            b't' => self.eat("true").map(|()| PyBool::new(py, true).to_owned().into_any()),
            b'f' => self.eat("false").map(|()| PyBool::new(py, false).to_owned().into_any()),
            _ => self.number(py),
        }
    }

    /// Field names repeat in every row, so one object is shared by all of them.
    fn key<'py>(&mut self, py: Python<'py>) -> PyResult<Bound<'py, PyString>> {
        Ok(match self.string()? {
            Cow::Borrowed(text) => PyString::intern(py, text),
            Cow::Owned(text) => PyString::new(py, &text),
        })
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
                    let key = reader.key(py)?;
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
                    values.push(reader.value(py, types, depth + 1)?);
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
    let mut reader = Reader::new(raw)?;
    let value = reader.value(py, types(py)?, 0)?;
    reader.end()?;
    Ok(value)
}

#[pyfunction]
fn decode_notes<'py>(py: Python<'py>, raw: &[u8]) -> PyResult<Bound<'py, PyDict>> {
    let mut reader = Reader::new(raw)?;
    let notes = PyDict::new(py);
    reader.eat("{")?;
    reader.list("}", |reader| {
        let key = reader.key(py)?;
        reader.eat(":")?;
        let value = reader.string()?;
        notes.set_item(key, PyString::new(py, &value))
    })?;
    reader.end()?;
    Ok(notes)
}

/// `zlib.compress(raw, 1)`: a zlib stream of the same text, not always the same bytes.
#[pyfunction]
fn compress<'py>(py: Python<'py>, raw: &[u8]) -> PyResult<Bound<'py, PyBytes>> {
    let mut encoder = ZlibEncoder::new(Vec::with_capacity(raw.len() / 2 + 64), Compression::new(1));
    encoder.write_all(raw)?;
    Ok(PyBytes::new(py, &encoder.finish()?))
}

/// The `size` bytes a zlib stream after `offset` holds. A stream that is damaged or cut,
/// holds another length or is followed by anything is declined, and Python reports it.
#[pyfunction]
fn decompress<'py>(py: Python<'py>, payload: &[u8], offset: usize, size: usize) -> PyResult<Bound<'py, PyBytes>> {
    let Some(stream) = payload.get(offset..) else { return declined() };
    // DEFLATE cannot expand further than this, so a false size allocates nothing large.
    if size / 1032 > stream.len() {
        return declined();
    }
    let mut raw = Vec::with_capacity(size + 1);
    let mut decoder = Decompress::new(true);
    let status = decoder.decompress_vec(stream, &mut raw, FlushDecompress::Finish);
    // Only `StreamEnd` says that the checksum was read and matched.
    if !matches!(status, Ok(Status::StreamEnd)) || raw.len() != size || decoder.total_in() != stream.len() as u64 {
        return declined();
    }
    Ok(PyBytes::new(py, &raw))
}

pub fn register(m: &Bound<'_, PyModule>) -> PyResult<()> {
    m.add_function(wrap_pyfunction!(configure_staged, m)?)?;
    m.add_function(wrap_pyfunction!(encode_value, m)?)?;
    m.add_function(wrap_pyfunction!(decode_value, m)?)?;
    m.add_function(wrap_pyfunction!(encode_notes, m)?)?;
    m.add_function(wrap_pyfunction!(decode_notes, m)?)?;
    m.add_function(wrap_pyfunction!(compress, m)?)?;
    m.add_function(wrap_pyfunction!(decompress, m)?)
}
