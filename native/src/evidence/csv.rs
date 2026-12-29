//! Locate sparse, registered logical records without constructing every cell
//! of every preceding row. The caller decodes the registered encoding, freezes
//! the actual delimiter, and still passes selected rows to Python's csv.reader.
//! Any unsupported shape abandons this complete selection.
use super::{invalid, memory};
use pyo3::prelude::*;

#[derive(Clone, Copy, PartialEq)]
enum Field {
    AtStart,
    Plain,
    Quoted,
    Closed,
}

type Page = (bool, Vec<(usize, String)>);

#[pyclass(module = "app._native")]
struct OriginalCsv {
    wanted: Vec<usize>,
    delimiter: char,
    record_limit: usize,
    field_limit: usize,
    width_limit: usize,
    index: usize,
    number: usize,
    saved: String,
    state: Field,
    record: usize,
    field: usize,
    columns: usize,
    carriage_return: Option<usize>,
    ended: bool,
}

impl OriginalCsv {
    fn emit(&mut self, rows: &mut Vec<(usize, String)>) -> PyResult<()> {
        if self.wanted.get(self.index) == Some(&self.number) {
            rows.try_reserve(1).map_err(|_| memory())?;
            rows.push((self.number, std::mem::take(&mut self.saved)));
            self.index += 1;
        }
        self.state = Field::AtStart;
        self.record = 0;
        self.field = 0;
        self.columns = 1;
        self.number = self.number.checked_add(1).ok_or_else(invalid)?;
        Ok(())
    }

    fn scan(&mut self, chunk: &str, end: bool) -> PyResult<Option<Page>> {
        let mut rows = Vec::new();
        for line in chunk.split_inclusive('\n') {
            if self.index == self.wanted.len() && self.carriage_return.is_none() {
                break;
            }
            // At a record boundary a complete unquoted line has no CSV
            // state to carry. Its bytes bound both character budgets from
            // above. Ambiguity, oversized bytes and partial lines still go
            // through the character scanner, including CRLF across blocks.
            if self.record == 0
                && self.carriage_return.is_none()
                && self.wanted[self.index] != self.number
                && line.len() <= self.record_limit.min(self.field_limit)
                && line.ends_with('\n')
            {
                let body = &line[..line.len() - 1];
                let body = body.strip_suffix('\r').unwrap_or(body);
                if !body.contains('"') && !body.contains('\r') {
                    if self.width_limit != 0
                        && body.bytes().filter(|&b| b == self.delimiter as u8).count()
                            >= self.width_limit
                    {
                        return Ok(None);
                    }
                    self.number = self.number.checked_add(1).ok_or_else(invalid)?;
                    continue;
                }
            }
            for ch in line.chars() {
                // CRLF is one terminator and two characters of the budget,
                // even if the chunk ended exactly between them.
                if let Some(n) = self.carriage_return.take() {
                    if ch == '\n' {
                        if n >= self.record_limit {
                            return Ok(None);
                        }
                        continue;
                    }
                }
                if self.index == self.wanted.len() {
                    break;
                }
                self.record += 1;
                if self.record > self.record_limit {
                    return Ok(None);
                }
                if self.state != Field::Quoted && matches!(ch, '\r' | '\n') {
                    if ch == '\r' {
                        self.carriage_return = Some(self.record);
                    }
                    self.emit(&mut rows)?;
                    continue;
                }
                if self.wanted[self.index] == self.number {
                    self.saved
                        .try_reserve(ch.len_utf8())
                        .map_err(|_| memory())?;
                    self.saved.push(ch);
                }
                if ch == '"' {
                    self.state = match self.state {
                        Field::AtStart => Field::Quoted,
                        Field::Quoted => Field::Closed,
                        Field::Closed => {
                            self.field += 1;
                            Field::Quoted
                        }
                        // csv.reader also accepts some unquoted literals.
                        // Leave their exact interpretation to the full reader.
                        Field::Plain => return Ok(None),
                    };
                } else if ch == self.delimiter && self.state != Field::Quoted {
                    self.columns += 1;
                    if self.width_limit != 0 && self.columns > self.width_limit {
                        return Ok(None);
                    }
                    self.state = Field::AtStart;
                    self.field = 0;
                } else {
                    self.state = match self.state {
                        Field::AtStart | Field::Plain => Field::Plain,
                        Field::Quoted => Field::Quoted,
                        Field::Closed => return Ok(None),
                    };
                    self.field += 1;
                }
                if self.field > self.field_limit {
                    return Ok(None);
                }
            }
        }
        if end && self.record != 0 {
            if self.state == Field::Quoted {
                return Ok(None);
            }
            self.emit(&mut rows)?;
        }
        let done = end || (self.index == self.wanted.len() && self.carriage_return.is_none());
        Ok(Some((done, rows)))
    }
}

#[pymethods]
impl OriginalCsv {
    #[new]
    fn new(
        wanted: Vec<usize>,
        delimiter: char,
        record_limit: usize,
        field_limit: usize,
        width_limit: usize,
    ) -> PyResult<Self> {
        if wanted.is_empty()
            || wanted[0] == 0
            || !wanted.windows(2).all(|pair| pair[0] < pair[1])
            || !matches!(delimiter, ',' | ';' | '\t' | '|')
            || record_limit == 0
            || record_limit > 2 * 1024 * 1024
        {
            return Err(invalid());
        }
        Ok(Self {
            wanted,
            delimiter,
            record_limit,
            field_limit,
            width_limit,
            index: 0,
            number: 1,
            saved: String::new(),
            state: Field::AtStart,
            record: 0,
            field: 0,
            columns: 1,
            carriage_return: None,
            ended: false,
        })
    }

    fn feed(&mut self, py: Python<'_>, text: &str, end: bool) -> PyResult<Option<Page>> {
        if self.ended {
            return Err(invalid());
        }
        self.ended = true;
        let result = py.detach(|| self.scan(text, end))?;
        self.ended = result.as_ref().is_none_or(|(done, _)| *done);
        Ok(result)
    }
}

pub(super) fn register(m: &Bound<'_, PyModule>) -> PyResult<()> {
    m.add_class::<OriginalCsv>()
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn sparse_rows_are_independent_of_chunk_boundaries() {
        let original = "a,b\r\n1,\"甲\r\n乙\"\nskip,1\r4,\"a\"\"b\"\r\nend";
        let chars: Vec<_> = original.chars().collect();
        for width in 1..=chars.len() {
            let mut scanner = OriginalCsv::new(vec![2, 4, 5], ',', 64, 30, 2).unwrap();
            let mut found = Vec::new();
            for chunk in chars.chunks(width) {
                let text: String = chunk.iter().collect();
                let (_, rows) = scanner.scan(&text, false).unwrap().unwrap();
                found.extend(rows);
            }
            let (done, rows) = scanner.scan("", true).unwrap().unwrap();
            assert!(done);
            found.extend(rows);
            assert_eq!(
                found,
                vec![
                    (2, "1,\"甲\r\n乙\"".into()),
                    (4, "4,\"a\"\"b\"".into()),
                    (5, "end".into())
                ]
            );
        }
    }

    #[test]
    fn budgets_and_mixed_endings_survive_plain_line_skips() {
        let mut reader = OriginalCsv::new(vec![4], ',', 8, 8, 2).unwrap();
        let (_, rows) = reader
            .scan("甲乙丙,1\r\na,b\nc\rd,e\n", true)
            .unwrap()
            .unwrap();
        assert_eq!(rows, vec![(4, "d,e".into())]);
        let mut wide = OriginalCsv::new(vec![2], ',', 20, 20, 2).unwrap();
        assert!(wide.scan("a,b,c\r\n4,5", true).unwrap().is_none());
        let mut last = OriginalCsv::new(vec![1], ',', 4, 4, 1).unwrap();
        assert!(last.scan("a\nb,c\n", false).unwrap().unwrap().0);
    }

    #[test]
    fn a_bad_earlier_row_never_licenses_skipping_it() {
        for original in ["one,\"two\"x\n3,4", "one,two,3\n4,5", "1,\"2\nx"] {
            let mut scanner = OriginalCsv::new(vec![2], ',', 16, 8, 2).unwrap();
            assert!(scanner.scan(original, true).unwrap().is_none());
        }
        let mut scanner = OriginalCsv::new(vec![1], ',', 4, 8, 2).unwrap();
        assert!(!scanner.scan("1,2\r", false).unwrap().unwrap().0);
        assert!(scanner.scan("\n", true).unwrap().is_none());
    }
}
