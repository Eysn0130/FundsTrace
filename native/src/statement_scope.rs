//! Necessary conditions only. A retained owner goes to the original reader
//! with every posting, including witnesses and rivals outside the scan.
//! No mapping of accounts, verdict, time or amount tolerance here.
use std::collections::HashSet;

use pyo3::prelude::*;
use pyo3::pybacked::PyBackedStr;
use pyo3::types::PyList;

const PAGE: usize = 8192;
const VALUES: usize = 65_536;
const OWNERS: usize = 4096;
type Row = (PyBackedStr, PyBackedStr, PyBackedStr, Option<i128>);
type Scope = Option<Vec<String>>;

// Two equal readings under the statement reader must have identical
// sequences of ASCII digits on this subset. Ignoring the letters, separators
// and leading zeros can only send extra accounts to the full comparison.
fn digits(number: &str) -> Option<(u64, usize)> {
    if number.len() > 128 {
        return None;
    }
    let (mut value, mut count) = (0, 0);
    for byte in number.bytes() {
        match byte {
            b'0'..=b'9' if count < 19 => {
                count += 1;
                value = 10 * value + u64::from(byte - b'0');
            }
            b'a'..=b'z' | b'A'..=b'Z' | b' ' | b'.' | b'-' | b'_' | b'/' => (),
            _ => return None,
        }
    }
    (count != 0).then_some((value, count))
}

#[derive(Default)]
struct Owners {
    required: bool,
    omitted: bool,
    keep: Vec<String>,
}

impl Owners {
    fn end(&mut self, owner: &str) {
        if !self.required {
            self.omitted = true;
        } else if self.keep.len() <= OWNERS {
            self.keep.push(owner.to_owned());
        }
        self.required = false;
    }

    fn result(&mut self) -> Scope {
        (self.omitted && self.keep.len() <= OWNERS).then(|| std::mem::take(&mut self.keep))
    }
}

#[pyclass(module = "app._native")]
struct StatementScan {
    min_digits: usize,
    short: usize,
    valid: bool,
    owner: String,
    unit: String,
    numbers: HashSet<u64>,
    balances: HashSet<i128>,
    questions: Owners,
    clocks: Owners,
}

impl StatementScan {
    fn observe(&mut self, owner: &str, unit: &str, number: &str, cents: Option<i128>) -> bool {
        if owner != self.owner || unit != self.unit {
            if owner.is_empty()
                || owner.len() > 256
                || unit.len() > 64
                || (owner, unit) < (self.owner.as_str(), self.unit.as_str())
            {
                return false;
            }
            if owner != self.owner {
                self.end_owner();
                owner.clone_into(&mut self.owner);
            }
            unit.clone_into(&mut self.unit);
            self.numbers.clear();
            self.balances.clear();
        }
        if self.clocks.required && self.questions.required {
            return true;
        }
        if let Some((token, n)) = digits(number) {
            self.questions.required |= n >= self.min_digits || n == number.len() && n <= self.short;
            // Nonempty unequal numbers need an equal, nonzero balance.
            // Even a single exception keeps the whole owner in all units.
            self.clocks.required |= self.numbers.len() >= VALUES
                || !self.numbers.insert(token)
                || cents.is_some_and(|c| c != 0 && !self.balances.insert(c));
        } else {
            self.questions.required = true;
            self.clocks.required = true;
        }
        true
    }

    fn end_owner(&mut self) {
        if !self.owner.is_empty() {
            self.questions.end(&self.owner);
            self.clocks.end(&self.owner);
        }
    }
}

#[pymethods]
impl StatementScan {
    #[new]
    fn new(min_digits: usize, short: usize) -> Self {
        Self {
            min_digits,
            short,
            valid: true,
            owner: String::new(),
            unit: String::new(),
            numbers: HashSet::new(),
            balances: HashSet::new(),
            questions: Owners::default(),
            clocks: Owners::default(),
        }
    }

    fn extend(&mut self, py: Python<'_>, page: &Bound<'_, PyList>) -> PyResult<()> {
        if !std::mem::take(&mut self.valid) || page.len() > PAGE {
            return crate::declined();
        }
        crate::guarded(|| {
            let values: Vec<Row> = page.extract()?;
            self.valid = py.detach(|| values.iter().all(|(o, u, n, c)| self.observe(o, u, n, *c)));
            if self.valid {
                Ok(())
            } else {
                crate::declined()
            }
        })
    }

    fn finish(&mut self) -> PyResult<(Scope, Scope)> {
        if !std::mem::take(&mut self.valid) {
            return crate::declined();
        }
        crate::guarded(|| {
            self.end_owner();
            Ok((self.questions.result(), self.clocks.result()))
        })
    }
}

pub(super) fn register(m: &Bound<'_, PyModule>) -> PyResult<()> {
    m.add_class::<StatementScan>()
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn narrow_subset() {
        for s in ["", "N/A", "0*8", "NO:3", "1２", "12345678901234567890"] {
            assert!(digits(s).is_none());
        }
        assert_eq!(digits("NO.0 LE-23/9_0"), Some((2390, 5)));
        assert_eq!(
            digits("9999999999999999999"),
            Some((9_999_999_999_999_999_999, 19))
        );
    }

    #[test]
    fn independent_conditions_and_currency_boundary() {
        let mut s = StatementScan::new(8, 3);
        assert!(s.observe("A", "E", "X-6", Some(5)));
        assert!(s.observe("A", "F", "X-6", Some(5)));
        assert!(s.observe("A", "F", "X-7", Some(0)));
        assert!(s.observe("A", "F", "X-8", Some(0)));
        assert!(s.observe("B", "E", "000", None));
        assert!(s.observe("C", "E", "X-1", Some(-5)));
        assert!(s.observe("C", "E", "X-2", Some(-5)));
        assert!(s.observe("C", "F", "X-3", None));
        assert!(s.observe("D", "F", "A01", None));
        assert!(s.observe("D", "F", "b/1", None));
        assert!(s.observe("E", "F", "A12345678", None));
        s.end_owner();
        assert_eq!(s.questions.result().unwrap(), ["B", "E"]);
        assert_eq!(s.clocks.result().unwrap(), ["C", "D"]);
        assert!(!s.observe("E", "A", "x", None));
        assert!(!s.observe("A", "F", "x", None));
    }

    #[test]
    fn bounds_keep_complete_groups() {
        let mut s = StatementScan::new(8, 3);
        for i in 0..=VALUES {
            assert!(s.observe("A", "U", &format!("N{i}"), None));
        }
        assert!(s.clocks.required);
        assert!(s.numbers.len() <= VALUES);
        for _ in 0..=OWNERS {
            s.questions.required = true;
            s.questions.end("owner");
        }
        s.questions.end("ignored");
        assert!(s.questions.result().is_none());
    }
}
