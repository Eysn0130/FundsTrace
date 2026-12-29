//! Whole-ledger eligibility for the comparison of many pairs. Each source
//! position retains all its roles, including a third book referring to a
//! spelling of one of the ledgers. The raw row order is not a tiebreaker.
use super::*;
type Written = (
    Option<String>,
    Option<String>,
    Option<String>,
    Option<String>,
    Option<String>,
    Option<String>,
);
type Postings = HashMap<Key, Vec<Key>>;

#[pyclass(module = "app._native")]
#[derive(Default)]
pub(super) struct BookRows {
    words: Texts,
    count: usize,
    endpoints: Postings,
    aliases: HashMap<Key, HashSet<Key>>,
    written: Postings,
    additional: Vec<Key>,
    empty: Vec<Key>,
}

#[pymethods]
impl BookRows {
    #[new]
    fn new() -> Self {
        Self::default()
    }

    fn extend(&mut self, py: Python<'_>, rows: Vec<Option<Written>>) -> PyResult<()> {
        py.detach(move || {
            for row in rows {
                let pos = Key::try_from(self.count).map_err(|_| memory())?;
                self.count += 1;
                let Some((own, payer, payee, raw, p, q)) = row else {
                    self.additional.push(pos);
                    continue;
                };
                if own.is_none() || payer.is_none() || payee.is_none() {
                    self.empty.push(pos);
                }
                for text in [&own, &payer, &payee].into_iter().flatten() {
                    let group = self.endpoints.entry(self.words.intern(text)?).or_default();
                    if group.last() != Some(&pos) {
                        group.push(pos);
                    }
                }
                if let (Some(own), Some(raw)) = (own, raw) {
                    let actual = self.words.intern(&own)?;
                    self.aliases
                        .entry(actual)
                        .or_default()
                        .insert(self.words.intern(&raw)?);
                }
                for text in [p, q].into_iter().flatten() {
                    let group = self.written.entry(self.words.intern(&text)?).or_default();
                    if group.last() != Some(&pos) {
                        group.push(pos);
                    }
                }
            }
            Ok(())
        })
    }

    fn selected(&self, py: Python<'_>, accounts: Vec<Option<String>>, originals: bool) -> Vec<Key> {
        py.detach(move || {
            let mut found = vec![];
            let mut raw = HashSet::new();
            if originals {
                found.extend_from_slice(&self.additional);
            }
            for name in accounts {
                let Some(text) = name else {
                    found.extend_from_slice(&self.empty);
                    continue;
                };
                let Some(key) = self.words.id(&text) else {
                    continue;
                };
                if let Some(ids) = self.endpoints.get(&key) {
                    found.extend_from_slice(ids);
                }
                if originals {
                    if let Some(aliases) = self.aliases.get(&key) {
                        for &id in aliases {
                            if raw.insert(id) {
                                if let Some(ids) = self.written.get(&id) {
                                    found.extend_from_slice(ids);
                                }
                            }
                        }
                    }
                }
            }
            found.sort_unstable();
            found.dedup();
            found
        })
    }
}
