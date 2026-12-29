//! Per-question evidence structures. The caller owns the revision and
//! the original-file check. Neither here nor in Python is an answer cached
//! or inferred from a sample of rows.
use crate::texts::Texts;
use pyo3::exceptions::{PyMemoryError, PyValueError};
use pyo3::prelude::*;
use std::collections::{HashMap, HashSet};

mod books;
mod clocks;
mod column;
mod csv;

type Key = u32;
fn memory() -> PyErr {
    PyMemoryError::new_err("evidence exceeds addressable storage")
}
fn invalid() -> PyErr {
    PyValueError::new_err("invalid evidence scope")
}

/// Disjoint sets with circular lists. Follow a component in output
/// size, without searching all aliases a second time for the next pair.
#[derive(Default)]
struct Components {
    tree: Vec<(Key, Key, Key)>, // parent, size, next
}

impl Components {
    fn add(&mut self, key: Key) -> PyResult<()> {
        if key as usize == self.tree.len() {
            self.tree.try_reserve(1).map_err(|_| memory())?;
            self.tree.push((key, 1, key));
        }
        Ok(())
    }

    fn root(&self, mut k: Key) -> Key {
        while k != self.tree[k as usize].0 {
            k = self.tree[k as usize].0;
        }
        k
    }

    fn join(&mut self, left: Key, right: Key) {
        let (mut a, mut b) = (self.root(left), self.root(right));
        if a == b {
            return;
        }
        if self.tree[a as usize].1 < self.tree[b as usize].1 {
            std::mem::swap(&mut a, &mut b);
        }
        let next = self.tree[b as usize].2;
        self.tree[b as usize].0 = a;
        self.tree[b as usize].2 = self.tree[a as usize].2;
        self.tree[a as usize].2 = next;
        self.tree[a as usize].1 += self.tree[b as usize].1;
    }
}

#[pyclass(module = "app._native")]
struct Relations {
    words: Texts,
    all: Components,
    original: Components,
}

#[pymethods]
impl Relations {
    #[new]
    fn new() -> Self {
        Self {
            words: Texts::default(),
            all: Components::default(),
            original: Components::default(),
        }
    }

    fn link(&mut self, py: Python<'_>, links: Vec<(String, String, bool)>) -> PyResult<()> {
        py.detach(move || {
            for (a, b, original) in links {
                if a.is_empty() || b.is_empty() {
                    return Err(invalid());
                }
                let first = self.words.intern(&a)?;
                let second = self.words.intern(&b)?;
                for key in [first, second] {
                    self.all.add(key)?;
                    self.original.add(key)?;
                }
                self.all.join(first, second);
                if original {
                    self.original.join(first, second);
                }
            }
            Ok(())
        })
    }

    fn related(&self, py: Python<'_>, keys: Vec<String>, originals_only: bool) -> Vec<String> {
        py.detach(move || {
            let index = if originals_only {
                &self.original
            } else {
                &self.all
            };
            let mut result = HashSet::new();
            let mut done = HashSet::new();
            for key in keys {
                if let Some(id) = self.words.id(&key) {
                    if done.insert(index.root(id)) {
                        let mut cursor = id;
                        loop {
                            result.insert(self.words.get(cursor).to_owned());
                            cursor = index.tree[cursor as usize].2;
                            if cursor == id {
                                break;
                            }
                        }
                    }
                } else {
                    result.insert(key);
                }
            }
            result.into_iter().collect()
        })
    }
}

pub(super) fn register(m: &Bound<'_, PyModule>) -> PyResult<()> {
    m.add_function(wrap_pyfunction!(clocks::posting_query, m)?)?;
    m.add_function(wrap_pyfunction!(clocks::source_clocks, m)?)?;
    m.add_function(wrap_pyfunction!(clocks::transaction_second, m)?)?;
    m.add_class::<Relations>()?;
    m.add_class::<books::BookRows>()?;
    m.add_class::<column::ColumnCensus>()?;
    csv::register(m)?;
    column::register(m)
}
