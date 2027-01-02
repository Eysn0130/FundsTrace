//! The facts of a statement row in little memory, counterpart: the plain dict itself (`app/import_facts.py`).
//!
//! A row leaves about a hundred facts, and nearly all of them repeat those of other rows.
//! A `Fact` holds the few that differ and points to one dict of the rest, which all rows
//! with the same rest share. It reads like the dict it was made from, in the same order.

use std::collections::HashMap;

use pyo3::exceptions::PyKeyError;
use pyo3::ffi;
use pyo3::prelude::*;
use pyo3::types::{PyBool, PyDict, PyInt, PyIterator, PyList, PyString, PyTuple};

use crate::{declined, guarded};

/// The facts that differ from row to row. The last is told only after the row is kept.
const OWN: [&str; 13] = [
    "row", "time", "number", "counter", "counter_name", "amount", "balance", "cells",
    "before_balance", "comparison_utc", "said", "original_number", "interval_seconds",
];
/// So many different rests are always shared. Beyond it a table must repeat each at least `REPEATS` times.
const RESTS: usize = 4096;
const REPEATS: usize = 4;

/// The names of `OWN`, and what stands for their values in a shared dict.
struct Names {
    own: [Py<PyString>; OWN.len()],
    elsewhere: Py<PyAny>,
}

static NAMES: pyo3::sync::PyOnceLock<Names> = pyo3::sync::PyOnceLock::new();

fn names(py: Python<'_>) -> PyResult<&'static Names> {
    NAMES.get_or_try_init(py, || {
        Ok(Names {
            own: OWN.map(|name| PyString::intern(py, name).unbind()),
            elsewhere: py.get_type::<PyAny>().call0()?.unbind(),
        })
    })
}

impl Names {
    fn place(&self, key: *mut ffi::PyObject) -> Option<usize> {
        self.own.iter().position(|name| name.as_ptr() == key)
    }
}

/// Reads like the dict it was made from. A value set later belongs to this row alone.
#[pyclass(module = "app._native", mapping)]
struct Fact {
    shared: Py<PyDict>,
    own: [Option<Py<PyAny>>; OWN.len()],
    /// The other facts set later, each with the hash of its name.
    set: Option<Box<Vec<(isize, Py<PyAny>, Py<PyAny>)>>>,
}

impl Fact {
    fn find<'py>(&self, key: &Bound<'py, PyAny>) -> PyResult<Option<Bound<'py, PyAny>>> {
        let py = key.py();
        let names = names(py)?;
        // Names written in a program are interned, so the address nearly always tells.
        if let Some(value) = names.place(key.as_ptr()).and_then(|place| self.own[place].as_ref()) {
            return Ok(Some(value.bind(py).clone()));
        }
        if let Some(set) = &self.set {
            let hash = key.hash()?;
            for (known, name, value) in set.iter() {
                if name.is(key) || *known == hash && name.bind(py).eq(key)? {
                    return Ok(Some(value.bind(py).clone()));
                }
            }
        }
        if let Some(value) = self.shared.bind(py).get_item(key)? {
            if !value.is(&names.elsewhere) {
                return Ok(Some(value));
            }
        }
        for (name, value) in names.own.iter().zip(&self.own) {
            if name.bind(py).as_any().eq(key)? {
                return Ok(value.as_ref().map(|value| value.bind(py).clone()));
            }
        }
        Ok(None)
    }

    fn dict<'py>(&self, py: Python<'py>) -> PyResult<Bound<'py, PyDict>> {
        let names = names(py)?;
        let all = self.shared.bind(py).copy()?;
        for (name, value) in names.own.iter().zip(&self.own) {
            if let Some(value) = value {
                all.set_item(name, value)?;
            }
        }
        for (_, name, value) in self.set.iter().flat_map(|set| set.iter()) {
            all.set_item(name, value)?;
        }
        Ok(all)
    }
}

#[pymethods]
impl Fact {
    fn __getitem__<'py>(&self, key: &Bound<'py, PyAny>) -> PyResult<Bound<'py, PyAny>> {
        match self.find(key)? {
            Some(value) => Ok(value),
            None => Err(PyKeyError::new_err(key.clone().unbind())),
        }
    }

    #[pyo3(signature = (key, default=None, /))]
    fn get<'py>(&self, key: &Bound<'py, PyAny>, default: Option<Bound<'py, PyAny>>) -> PyResult<Option<Bound<'py, PyAny>>> {
        Ok(self.find(key)?.or(default))
    }

    fn __contains__(&self, key: &Bound<'_, PyAny>) -> PyResult<bool> {
        Ok(self.find(key)?.is_some())
    }

    fn __setitem__(&mut self, key: &Bound<'_, PyAny>, value: &Bound<'_, PyAny>) -> PyResult<()> {
        let py = key.py();
        let names = names(py)?;
        for (name, held) in names.own.iter().zip(self.own.iter_mut()) {
            if name.is(key) || name.bind(py).as_any().eq(key)? {
                *held = Some(value.clone().unbind());
                return Ok(());
            }
        }
        let hash = key.hash()?;
        let set = self.set.get_or_insert_with(Default::default);
        for (known, name, held) in set.iter_mut() {
            if name.is(key) || *known == hash && name.bind(py).eq(key)? {
                *held = value.clone().unbind();
                return Ok(());
            }
        }
        set.push((hash, key.clone().unbind(), value.clone().unbind()));
        Ok(())
    }

    fn keys<'py>(&self, py: Python<'py>) -> PyResult<Bound<'py, PyList>> {
        let shared = self.shared.bind(py);
        let keys = shared.keys();
        for (name, value) in names(py)?.own.iter().zip(&self.own) {
            if value.is_some() && !shared.contains(name)? {
                keys.append(name)?;
            }
        }
        for (_, name, _) in self.set.iter().flat_map(|set| set.iter()) {
            if !shared.contains(name)? {
                keys.append(name)?;
            }
        }
        Ok(keys)
    }

    fn values<'py>(&self, py: Python<'py>) -> PyResult<Bound<'py, PyList>> {
        Ok(self.dict(py)?.values())
    }

    fn items<'py>(&self, py: Python<'py>) -> PyResult<Bound<'py, PyList>> {
        Ok(self.dict(py)?.items())
    }

    fn __iter__<'py>(&self, py: Python<'py>) -> PyResult<Bound<'py, PyIterator>> {
        self.keys(py)?.try_iter()
    }

    fn __len__(&self, py: Python<'_>) -> PyResult<usize> {
        Ok(self.keys(py)?.len())
    }

    fn __eq__<'py>(slf: &Bound<'py, Self>, other: &Bound<'py, PyAny>) -> PyResult<Py<PyAny>> {
        let py = slf.py();
        if slf.is(other) {
            return Ok(PyBool::new(py, true).to_owned().into_any().unbind());
        }
        let other = match other.cast::<Fact>() {
            Ok(fact) => fact.borrow().dict(py)?.into_any(),
            Err(_) if other.is_instance_of::<PyDict>() => other.clone(),
            Err(_) => return Ok(py.NotImplemented()),
        };
        let mine = slf.borrow().dict(py)?;
        Ok(PyBool::new(py, mine.eq(other)?).to_owned().into_any().unbind())
    }

    fn __repr__(&self, py: Python<'_>) -> PyResult<String> {
        Ok(self.dict(py)?.repr()?.to_string())
    }
}

/// The facts of one reading of a source, and the dicts its rows share.
#[pyclass(module = "app._native")]
struct Facts {
    /// Equal strings, numbers, lists and tuples, each as the one object that stands for them.
    texts: Py<PyDict>,
    numbers: Py<PyDict>,
    lists: Py<PyDict>,
    tuples: Py<PyDict>,
    rests: HashMap<Vec<usize>, Py<PyDict>>,
    kept: usize,
}

/// Strings, None, True and False: among these, equal is the same. 1 would equal True.
fn plain<'py>(mut values: impl Iterator<Item = Bound<'py, PyAny>>) -> bool {
    values.all(|value| value.is_none() || value.is_exact_instance_of::<PyString>() || value.is_exact_instance_of::<PyBool>())
}

fn one<'py>(known: &Bound<'py, PyDict>, key: &Bound<'py, PyAny>, value: &Bound<'py, PyAny>) -> PyResult<Bound<'py, PyAny>> {
    if let Some(found) = known.get_item(key)? {
        return Ok(found);
    }
    known.set_item(key, value)?;
    Ok(value.clone())
}

impl Facts {
    /// The object that stands for a value: an equal one of the same type where that is plain to see, else itself.
    fn standing<'py>(&self, value: &Bound<'py, PyAny>) -> PyResult<Bound<'py, PyAny>> {
        let py = value.py();
        if value.is_none() || value.is_exact_instance_of::<PyBool>() {
            return Ok(value.clone());
        }
        if value.is_exact_instance_of::<PyString>() {
            return one(self.texts.bind(py), value, value);
        }
        if value.is_exact_instance_of::<PyInt>() {
            return one(self.numbers.bind(py), value, value);
        }
        if let Ok(list) = value.cast_exact::<PyList>() {
            if plain(list.iter()) {
                return one(self.lists.bind(py), list.to_tuple().as_any(), value);
            }
        }
        if let Ok(tuple) = value.cast_exact::<PyTuple>() {
            if plain(tuple.iter()) {
                return one(self.tuples.bind(py), value, value);
            }
        }
        Ok(value.clone())
    }
}

#[pymethods]
impl Facts {
    #[new]
    fn new(py: Python<'_>) -> Self {
        Facts {
            texts: PyDict::new(py).unbind(),
            numbers: PyDict::new(py).unbind(),
            lists: PyDict::new(py).unbind(),
            tuples: PyDict::new(py).unbind(),
            rests: HashMap::new(),
            kept: 0,
        }
    }

    /// How many different rests the rows kept so far have.
    fn __len__(&self) -> usize {
        self.rests.len()
    }

    /// The facts of a row in little memory. Declined where the rows have too little in common.
    fn keep(&mut self, facts: &Bound<'_, PyDict>) -> PyResult<Fact> {
        guarded(|| {
            let py = facts.py();
            let names = names(py)?;
            if !facts.is_exact_instance_of::<PyDict>() {
                return declined();
            }
            let mut own = [const { None }; OWN.len()];
            let mut rest: Vec<(Bound<'_, PyAny>, Bound<'_, PyAny>)> = Vec::with_capacity(facts.len());
            let mut key: Vec<usize> = Vec::with_capacity(2 * facts.len());
            for (name, value) in facts.iter() {
                if !name.is_exact_instance_of::<PyString>() {
                    return declined();
                }
                let (name, value) = match names.place(name.as_ptr()) {
                    Some(place) => {
                        own[place] = Some(value.unbind());
                        (name, names.elsewhere.bind(py).clone())
                    }
                    None => (self.standing(&name)?, self.standing(&value)?),
                };
                key.extend([name.as_ptr() as usize, value.as_ptr() as usize]);
                rest.push((name, value));
            }
            self.kept += 1;
            let shared = match self.rests.get(&key) {
                Some(shared) => shared.clone_ref(py),
                None => {
                    if self.rests.len() >= RESTS && self.rests.len() * REPEATS > self.kept {
                        return declined();
                    }
                    let shared = PyDict::new(py);
                    for (name, value) in &rest {
                        shared.set_item(name, value)?;
                    }
                    // The dict keeps every object whose address is in the key.
                    self.rests.insert(key, shared.clone().unbind());
                    shared.unbind()
                }
            };
            Ok(Fact { shared, own, set: None })
        })
    }
}

pub fn register(m: &Bound<'_, PyModule>) -> PyResult<()> {
    m.add_class::<Facts>()?;
    m.add_class::<Fact>()
}
