//! Whole-column evidence. NFKC is applied at the boundary by the same
//! Unicode library as the versioned reader. Frequencies and citations
//! always use the original spelling and physical row number.
use super::*;
use std::cmp::Reverse;

fn space(ch: char) -> bool {
    ch.is_whitespace() || ('\u{1c}'..='\u{1f}').contains(&ch)
}
fn valid(digits: &[u8]) -> bool {
    digits
        .iter()
        .rev()
        .enumerate()
        .map(|(i, ch)| {
            let value = (ch - b'0') * (1 + (i % 2) as u8);
            u32::from(if value > 9 { value - 9 } else { value })
        })
        .sum::<u32>()
        % 10
        == 0
}

#[pyclass(module = "app._native")]
#[derive(Default)]
pub(super) struct ColumnCensus {
    words: Texts,
    data: Vec<(usize, i64)>,
    lengths: HashMap<usize, usize>,
    written: usize,
    digits: usize,
    cards: usize,
    passed: usize,
}

type Summary = (
    (usize, usize, usize, usize, usize),
    Vec<(usize, usize)>,
    Vec<(String, usize, i64)>,
);
#[pymethods]
impl ColumnCensus {
    #[new]
    fn new() -> Self {
        Self::default()
    }

    fn extend(
        &mut self,
        py: Python<'_>,
        input: Vec<(i64, String, Option<String>)>,
    ) -> PyResult<()> {
        py.detach(move || {
            for (row, text, normalized) in input {
                if text.trim_matches(space).is_empty() {
                    continue;
                }
                let key = self.words.intern(&text)? as usize;
                if key == self.data.len() {
                    self.data.try_reserve(1).map_err(|_| memory())?;
                    self.data.push((0, row));
                }
                self.data[key].0 += 1;
                self.written += 1;
                let bare = normalized
                    .as_deref()
                    .unwrap_or(&text)
                    .trim_matches(space)
                    .as_bytes();
                if !bare.is_empty() && bare.iter().all(u8::is_ascii_digit) {
                    self.digits += 1;
                    *self.lengths.entry(bare.len()).or_default() += 1;
                    if (15..=19).contains(&bare.len()) {
                        self.cards += 1;
                        self.passed += usize::from(valid(bare));
                    }
                }
            }
            Ok(())
        })
    }

    fn report(&self, py: Python<'_>, top: usize) -> Summary {
        py.detach(|| {
            let mut leading = vec![];
            for (i, &(count, row)) in self.data.iter().enumerate() {
                let entry = (Reverse(count), row, i);
                if leading.len() < top || leading.last().is_some_and(|t| *t > entry) {
                    let at = leading.partition_point(|t| *t < entry);
                    leading.insert(at, entry);
                    leading.truncate(top);
                }
            }
            let seen = leading
                .into_iter()
                .map(|(Reverse(n), row, i)| (self.words.get(i as Key).to_owned(), n, row))
                .collect();
            (
                (
                    self.written,
                    self.digits,
                    self.cards,
                    self.passed,
                    self.data.len(),
                ),
                self.lengths.iter().map(|(&k, &v)| (k, v)).collect(),
                seen,
            )
        })
    }
}

fn comparison(normalized: &str) -> (bool, String, Vec<usize>) {
    let trimmed = normalized.trim_matches(space);
    let bare = trimmed
        .strip_prefix("=\"")
        .and_then(|rest| rest.strip_suffix('"'))
        .unwrap_or(trimmed)
        .trim_matches(space)
        .trim_matches('\'');
    let text = bare.trim_matches(space);
    let signed = text.starts_with(['+', '-']) || text.ends_with(['+', '-']) || text.contains('.');
    if !signed {
        let mut key = String::new();
        let mut splits = Vec::new();
        let mut digit = false;
        for c in bare.chars() {
            if c.is_ascii_alphanumeric() {
                digit |= c.is_ascii_digit();
                key.push(c);
            } else if space(c) || c == '-' || c == '\'' {
                if splits.last() != Some(&key.len()) {
                    splits.push(key.len());
                }
            } else {
                digit = false;
                break;
            }
        }
        if digit {
            return (true, key, splits);
        }
    }
    (false, text.chars().filter(|&c| !space(c)).collect(), vec![])
}

fn equivalent(a: &str, b: &str) -> bool {
    if a == b {
        return true;
    }
    let (x, word, left) = comparison(a);
    let (y, other, right) = comparison(b);
    x == y && word == other && (!x || left.is_empty() || right.is_empty() || left == right)
}

/// Absence is determined on the original cell, before normalization.
#[pyfunction]
fn compare_columns(
    py: Python<'_>,
    rows: Vec<(i64, Option<String>, Option<String>, bool)>,
) -> ([usize; 6], Option<i64>) {
    py.detach(move || {
        let mut totals = [0; 6];
        let mut first = None;
        for (row, left, right, same_text) in rows {
            match (left, right) {
                (None, None) => totals[5] += 1,
                (None, Some(_)) => totals[4] += 1,
                (Some(_), None) => totals[3] += 1,
                (Some(a), Some(b)) if equivalent(&a, &b) => {
                    totals[0] += 1;
                    if !same_text {
                        totals[1] += 1;
                    }
                }
                _ => {
                    totals[2] += 1;
                    if first.is_none() {
                        first = Some(row);
                    }
                }
            }
        }
        (totals, first)
    })
}

pub(super) fn register(m: &Bound<'_, PyModule>) -> PyResult<()> {
    m.add_function(wrap_pyfunction!(compare_columns, m)?)
}
