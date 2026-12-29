//! Request-local UTF-8 dictionary. Even unique references and timestamps
//! cost just their bytes, one boundary, and a 32-bit key in the index.
//! The table hash selects candidates only. An exact text comparison
//! establishes equality, including across growth and randomized hash seeds.
use hashbrown::HashTable;
use pyo3::exceptions::PyMemoryError;
use pyo3::prelude::*;
use std::collections::hash_map::RandomState;
use std::hash::BuildHasher;

type Key = u32;

fn exhausted() -> PyErr {
    PyMemoryError::new_err("text dictionary exceeds addressable storage")
}

#[derive(Clone, Default)]
pub(crate) struct Texts {
    data: String,
    ends: Vec<usize>,
    index: HashTable<Key>,
    hasher: RandomState,
}

fn word<'a>(data: &'a str, ends: &[usize], key: Key) -> &'a str {
    let at = key as usize;
    &data[if at == 0 { 0 } else { ends[at - 1] }..ends[at]]
}

impl Texts {
    pub(crate) fn get(&self, key: Key) -> &str {
        word(&self.data, &self.ends, key)
    }

    pub(crate) fn id(&self, value: &str) -> Option<Key> {
        self.index
            .find(self.hasher.hash_one(value), |&k| self.get(k) == value)
            .copied()
    }

    pub(crate) fn intern(&mut self, value: &str) -> PyResult<Key> {
        let hash = self.hasher.hash_one(value);
        if let Some(&key) = self.index.find(hash, |&k| self.get(k) == value) {
            return Ok(key);
        }
        let key = Key::try_from(self.ends.len())
            .ok()
            .filter(|&k| k != Key::MAX)
            .ok_or_else(exhausted)?;
        self.data
            .try_reserve(value.len())
            .map_err(|_| exhausted())?;
        self.ends.try_reserve(1).map_err(|_| exhausted())?;
        self.data.push_str(value);
        self.ends.push(self.data.len());
        let Self {
            data,
            ends,
            index,
            hasher,
        } = self;
        let rehash = |&k: &Key| hasher.hash_one(word(data, ends, k));
        index.try_reserve(1, rehash).map_err(|_| exhausted())?;
        index.insert_unique(hash, key, rehash);
        Ok(key)
    }
}
