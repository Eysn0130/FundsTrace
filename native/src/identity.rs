//! A bounded alternative to per-record SQLite probes and repeated object
//! decoding. The first pass has already verified the admitted schema. Every
//! subsequent traversal receives newly allocated, insertion-ordered dicts.
//! The caller continues to check the full original gzip stream and digest.
use crate::texts::Texts;
use pyo3::exceptions::{PyMemoryError, PyValueError};
use pyo3::prelude::*;
use pyo3::types::{PyDict, PyString};
use std::collections::{HashMap, HashSet};

fn exhausted() -> PyErr {
    PyMemoryError::new_err("identity replay capacity")
}

fn invalid() -> PyErr {
    PyValueError::new_err("invalid identity replay")
}

#[derive(PartialEq, Eq, Hash)]
struct Occurrence {
    source: u32,
    at: i64,
    flow: Option<i64>,
    digest: [u8; 32],
}

/// No false positives. Once full, check all old entries here and send
/// new ones to the same private SQLite set for the rest of this pass.
#[pyclass(module = "app._native")]
struct Occurrences {
    words: Texts,
    entries: HashSet<Occurrence>,
    sources: usize,
    limit: usize,
}

#[pymethods]
impl Occurrences {
    #[new]
    fn new(limit: usize) -> Self {
        Self {
            words: Texts::default(),
            entries: HashSet::new(),
            limit: limit.min(448_000),
            sources: 0,
        }
    }

    fn admit(
        &mut self,
        source: &str,
        at: i64,
        flow: Option<i64>,
        digest: &[u8],
    ) -> PyResult<Option<bool>> {
        let Ok(digest) = digest.try_into() else {
            return Ok(None);
        };
        let source = match self.words.id(source) {
            Some(key) => key,
            None if self.entries.len() >= self.limit
                || self.sources >= 16_384
                || source.len() > 64 =>
            {
                return Ok(None)
            }
            None => {
                self.sources += 1;
                self.words.intern(source)?
            }
        };
        let entry = Occurrence {
            source,
            at,
            flow,
            digest,
        };
        if self.entries.len() >= self.limit {
            return Ok(self.entries.contains(&entry).then_some(false));
        }
        self.entries.try_reserve(1).map_err(|_| exhausted())?;
        Ok(Some(self.entries.insert(entry)))
    }
}

const NESTED: u32 = u32::MAX;

struct Row {
    source: u32,
    start: u32,
    position: i64,
    flow: Option<i64>,
}

#[pyclass(module = "app._native")]
struct IdentityTape {
    limit: usize,
    words: Texts,
    strings: Vec<Py<PyString>>,
    retained: usize,
    rows: Vec<Row>,
    items: Vec<u32>,
    shapes: HashMap<Vec<u32>, u32>,
    keys: Vec<Vec<u32>>,
    full: bool,
}

type Original<'py> = (Py<PyString>, i64, Option<i64>, Bound<'py, PyDict>);

impl IdentityTape {
    fn word(&mut self, text: &Bound<'_, PyString>) -> PyResult<u32> {
        let literal = text.to_str()?;
        let index = self.words.intern(literal)?;
        if index as usize == self.strings.len() {
            // CPython's widest representation, cached UTF-8, a second
            // UTF-8 copy in Texts, the object header and dictionary index.
            self.retained = self.retained.saturating_add(192 + 8 * literal.len());
            self.strings.try_reserve(1).map_err(|_| exhausted())?;
            self.strings.push(text.clone().unbind());
        }
        Ok(index)
    }

    fn bytes(&self) -> usize {
        self.retained
            + self.rows.capacity() * size_of::<Row>()
            + self.items.capacity() * size_of::<u32>()
            + self.strings.capacity() * size_of::<Py<PyString>>()
    }

    fn capture(&mut self, data: &Bound<'_, PyDict>, depth: usize) -> PyResult<bool> {
        if depth > 2 || data.len() > 16 {
            return Ok(false);
        }
        self.items
            .try_reserve(1 + data.len() * 2)
            .map_err(|_| exhausted())?;
        let start = self.items.len();
        self.items.push(0);
        let mut names = [0; 16];
        let names = &mut names[..data.len()];
        for (slot, (key, value)) in names.iter_mut().zip(data.iter()) {
            let Ok(key) = key.cast_exact::<PyString>() else {
                return Ok(false);
            };
            *slot = self.word(key)?;
            if let Ok(text) = value.cast_exact::<PyString>() {
                let code = self.word(text)?;
                self.items.push(code);
            } else if let Ok(fields) = value.cast_exact::<PyDict>() {
                self.items.push(NESTED);
                if !self.capture(fields, depth + 1)? {
                    return Ok(false);
                }
                // A nested object may have used the room reserved above.
                self.items
                    .try_reserve(data.len() * 2)
                    .map_err(|_| exhausted())?;
            } else {
                return Ok(false);
            }
        }
        // Store each original insertion order once. Values may be equal
        // across subjects; the role, order and nesting still belong to the row.
        let shape = match self.shapes.get(names as &[u32]) {
            Some(&shape) => shape,
            None if self.shapes.len() >= 1024 => return Ok(false),
            None => {
                let index = self.keys.len() as u32;
                self.keys.push(names.to_vec());
                self.shapes.insert(names.to_vec(), index);
                self.retained = self.retained.saturating_add(256);
                index
            }
        };
        self.items[start] = shape;
        Ok(true)
    }

    fn object<'py>(&self, py: Python<'py>, at: &mut usize) -> PyResult<Bound<'py, PyDict>> {
        let data = PyDict::new(py);
        let keys = &self.keys[self.items[*at] as usize];
        *at += 1;
        for &name in keys {
            let code = self.items[*at];
            *at += 1;
            let key = self.strings[name as usize].bind(py);
            if code == NESTED {
                data.set_item(key, self.object(py, at)?)?;
            } else {
                data.set_item(key, self.strings[code as usize].bind(py))?;
            }
        }
        Ok(data)
    }
}

#[pymethods]
impl IdentityTape {
    #[new]
    fn new(limit: usize) -> Self {
        Self {
            limit: limit.min(192 * 1024 * 1024),
            words: Texts::default(),
            strings: Vec::new(),
            retained: 0,
            rows: Vec::new(),
            items: Vec::new(),
            shapes: HashMap::new(),
            keys: Vec::new(),
            full: false,
        }
    }

    fn append(
        &mut self,
        source: &Bound<'_, PyString>,
        position: i64,
        flow: Option<i64>,
        data: &Bound<'_, PyDict>,
    ) -> PyResult<bool> {
        if self.full {
            return Ok(false);
        }
        self.full = true;
        let start = u32::try_from(self.items.len()).map_err(|_| exhausted())?;
        let source = self.word(source)?;
        self.rows.try_reserve(1).map_err(|_| exhausted())?;
        if !self.capture(data, 0)? || self.bytes() > self.limit {
            return Ok(false);
        }
        self.rows.push(Row {
            source,
            start,
            position,
            flow,
        });
        self.full = false;
        Ok(true)
    }

    fn __len__(&self) -> usize {
        self.rows.len()
    }

    fn page<'py>(
        &self,
        py: Python<'py>,
        offset: usize,
        size: usize,
    ) -> PyResult<Vec<Original<'py>>> {
        if self.full || size > 4096 || offset > self.rows.len() {
            return Err(invalid());
        }
        self.rows[offset..]
            .iter()
            .take(size)
            .map(|row| {
                let mut at = row.start as usize;
                Ok((
                    self.strings[row.source as usize].clone_ref(py),
                    row.position,
                    row.flow,
                    self.object(py, &mut at)?,
                ))
            })
            .collect()
    }
}

pub(super) fn register(m: &Bound<'_, PyModule>) -> PyResult<()> {
    m.add_class::<IdentityTape>()?;
    m.add_class::<Occurrences>()
}
