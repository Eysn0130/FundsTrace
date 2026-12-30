//! Bounded lexical scan of the distinct original account and card cells.
//! The application decides what coincides and rechecks live substitutions.
//! A non-ASCII or decorated value outside the subset uses its usual reader.
use pyo3::prelude::*;
use pyo3::pybacked::PyBackedStr;
use pyo3::types::PyList;

const PAGE: usize = 4096;
type Forms = (Vec<Option<String>>, Vec<usize>, bool);

fn form(raw: &str) -> Option<String> {
    // NFKC is the identity on ASCII. Leave wrappers, unsupported separators
    // and Python-only whitespace to the ordinary normalization.
    if !raw.is_ascii() {
        return None;
    }
    let mut digits = false;
    let mut key = String::with_capacity(raw.len());
    for byte in raw.bytes() {
        match byte {
            b'0'..=b'9' => digits = true,
            b'a'..=b'z' | b'A'..=b'Z' => (),
            b' ' | b'\t'..=b'\r' | b'-' | b'\'' => continue,
            _ => return None,
        }
        key.push(byte as char);
    }
    if !digits {
        key.clear();
    }
    Some(key)
}

fn classify<'a>(page: impl Iterator<Item = &'a str>) -> Forms {
    let mut check = vec![];
    let mut partial = false;
    let mut forms = vec![];
    for (i, raw) in page.enumerate() {
        if !raw.bytes().any(|b| matches!(b, b'1'..=b'9')) {
            check.push(i);
        }
        partial |= !raw.is_ascii() || raw.bytes().any(|b| matches!(b, b'*' | b'e' | b'E'));
        forms.push(form(raw));
    }
    (forms, check, partial)
}

#[pyfunction]
fn account_forms(py: Python<'_>, page: &Bound<'_, PyList>) -> PyResult<Forms> {
    if page.len() > PAGE {
        return Err(pyo3::exceptions::PyValueError::new_err(
            "unbounded account page",
        ));
    }
    crate::guarded(|| {
        let values: Vec<PyBackedStr> = page.extract()?;
        Ok(py.detach(|| classify(values.iter().map(|s| &**s))))
    })
}

pub(super) fn register(m: &Bound<'_, PyModule>) -> PyResult<()> {
    m.add_function(wrap_pyfunction!(account_forms, m)?)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn keeps_case_zeroes_and_positions() {
        let (keys, check, partial) = classify([" Ab-90'0", "000-0", "x", "4\x0b7"].into_iter());
        assert_eq!(
            keys,
            [
                Some("Ab900".into()),
                Some("0000".into()),
                Some(String::new()),
                Some("47".into())
            ]
        );
        assert_eq!(check, [1, 2]);
        assert!(!partial);
    }

    #[test]
    fn unusual_spellings_are_independent_of_masks_and_exponents() {
        let (keys, check, partial) = classify(["９", "12*3", "3E18", "=\"01\"", "0…"].into_iter());
        assert_eq!(keys, [None, None, Some("3E18".into()), None, None]);
        assert_eq!(check, [0, 4]);
        assert!(partial);
    }
}
