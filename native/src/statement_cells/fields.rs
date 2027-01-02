//! Project one bounded window of preselected, ordinary account-ledger
//! columns. There is no header inference here. A hole is a request to read
//! that very row with the Python interpreter, never an omitted record.
use pyo3::exceptions::PyUnicodeError;
use pyo3::prelude::*;
use pyo3::types::{PyDict, PyInt, PyList, PyString, PyTuple};
use std::fmt::Write;

use crate::{declined, guarded};

const LIMIT: usize = 256;

struct Plan {
    width: usize,
    time: usize,
    amount: usize,
    /// None: the table has no column of the currency, and counts as yuan (DEFAULT_CNY_BASIS).
    currency: Option<usize>,
    direction: usize,
    own: usize,
    other: usize,
    balance: Option<usize>,
    number: Option<usize>,
    own_name: Option<usize>,
    other_name: Option<usize>,
    other_bank: Option<usize>,
    summary: Option<usize>,
    channel: Option<usize>,
    status: Option<usize>,
}

fn index(value: &Bound<'_, PyAny>) -> PyResult<usize> {
    if !value.is_exact_instance_of::<PyInt>() {
        return declined();
    }
    value.extract()
}

impl Plan {
    fn compile(columns: &Bound<'_, PyDict>, width: usize) -> PyResult<Self> {
        if !(6..=LIMIT).contains(&width)
            || !(5..=14).contains(&columns.len())
            || columns.keys().iter().any(|k| !k.is_exact_instance_of::<PyString>())
        {
            return declined();
        }
        let mut used = [false; LIMIT];
        let mut column = |name: &str| -> PyResult<Option<usize>> {
            let Some(value) = columns.get_item(name)? else {
                return Ok(None);
            };
            let i = index(&value)?;
            if i >= width || used[i] {
                return declined();
            }
            used[i] = true;
            Ok(Some(i))
        };
        let plan = Self {
            width,
            time: column("trade_time")?.map_or_else(declined, Ok)?,
            amount: column("amount")?.map_or_else(declined, Ok)?,
            currency: column("currency")?,
            direction: column("direction")?.map_or_else(declined, Ok)?,
            own: column("self_account")?.map_or_else(declined, Ok)?,
            other: column("counter_account")?.map_or_else(declined, Ok)?,
            balance: column("balance")?,
            number: column("trade_no")?,
            own_name: column("self_name")?,
            other_name: column("counter_name")?,
            other_bank: column("counter_bank")?,
            summary: column("summary")?,
            channel: column("channel")?,
            status: column("status")?,
        };
        if used.iter().filter(|v| **v).count() != columns.len() {
            return declined();
        }
        Ok(plan)
    }
}

// Literal letters, digits and hyphens only. Require a digit and something
// besides zeros. Python still checks for masked numbers (e.g. embedded XX).
fn identifier(value: &str) -> bool {
    value.len() <= 128
        && value.bytes().any(|c| c.is_ascii_digit())
        && value.bytes().any(|c| c != b'0' && c.is_ascii_alphanumeric())
        && value.bytes().all(|c| c.is_ascii_alphanumeric() || c == b'-')
}

// Exact sorted JSON for _with_identity_cells on two plain accounts. The
// alphabet above needs no JSON quoting. Column numbers are one-based.
fn identity_cells(plan: &Plan, own: &str, other: &str) -> Option<String> {
    let mut json = String::new();
    json.try_reserve_exact(320 + own.len() + other.len()).ok()?;
    for (prefix, column, value) in [
        (r#"{"counter":"#, plan.other, other),
        (r#","policy":"identity-cells-v1","self":"#, plan.own, own),
    ] {
        write!(
            json,
            r#"{prefix}{{"account":{{"column":{},"value":"{value}"}},"card":null,"joined":null,"key_from":"account","others":[]}}"#,
            column + 1
        )
        .ok()?;
    }
    json.push('}');
    Some(json)
}

type Projection<'py> = (Bound<'py, PyTuple>, Bound<'py, PyDict>, &'static str, String);

impl Plan {
    fn project<'py>(
        &self,
        row: &Bound<'py, PyAny>,
        clocks: &Bound<'py, PyDict>,
        money: &Bound<'py, PyDict>,
    ) -> PyResult<Option<Projection<'py>>> {
        let Ok(line) = row.cast_exact::<PyList>() else {
            return Ok(None);
        };
        if line.len() != self.width {
            return Ok(None);
        }
        let py = row.py();
        let cells = PyTuple::new(py, line.iter())?;
        for cell in cells.iter() {
            let Ok(text) = cell.cast_exact::<PyString>() else {
                return Ok(None);
            };
            if text.len()? > 512 {
                return Ok(None);
            }
        }
        let empty = pyo3::intern!(py, "").as_any();
        let get = |i: Option<usize>| i.map_or_else(|| Ok(empty.clone()), |k| cells.get_item(k));
        let time = cells.get_item(self.time)?;
        let amount = cells.get_item(self.amount)?;
        let balance = get(self.balance)?;
        // Keys are the complete unmodified spellings from _prime_window.
        // Only that window constructs datetimes (calendar checked) and exact
        // Decimals from the lexical strings. Never pass through a float.
        let (Some(stamp), Some(total)) = (clocks.get_item(&time)?, money.get_item(&amount)?) else {
            return Ok(None);
        };
        let raw = amount.cast::<PyString>()?.to_str()?;
        if !raw.as_bytes().first().is_some_and(u8::is_ascii_digit)
            || !raw.bytes().any(|c| matches!(c, b'1'..=b'9'))
        {
            return Ok(None);
        }
        let after = if balance.is(empty) || balance.cast::<PyString>()?.len()? == 0 {
            None
        } else {
            let Some(after) = money.get_item(&balance)? else {
                return Ok(None);
            };
            if !balance.cast::<PyString>()?.to_str()?.is_ascii() {
                return Ok(None);
            }
            Some(after)
        };
        let currency = self.currency.map_or_else(|| Ok(pyo3::intern!(py, "CNY").clone().into_any()), |k| cells.get_item(k))?;
        let code = currency.cast::<PyString>()?.to_str()?;
        if code.len() != 3 || !code.bytes().all(|c| c.is_ascii_uppercase()) {
            return Ok(None);
        }
        let flag = cells.get_item(self.direction)?;
        let direction = match flag.cast::<PyString>()?.to_str()? {
            "收入" | "入" | "进" | "收" | "贷" | "转入" => "in",
            "支出" | "出" | "付" | "借" | "转出" => "out",
            _ => return Ok(None),
        };
        if let Some(i) = self.status {
            let state = cells.get_item(i)?;
            if !matches!(state.cast::<PyString>()?.to_str()?, "成功" | "交易成功") {
                return Ok(None);
            }
        }
        let own = cells.get_item(self.own)?;
        let other = cells.get_item(self.other)?;
        let number = get(self.number)?;
        let a = own.cast::<PyString>()?.to_str()?;
        let b = other.cast::<PyString>()?.to_str()?;
        let serial = number.cast::<PyString>()?.to_str()?;
        let key = |c: &u8| *c != b'-';
        if !identifier(a)
            || !identifier(b)
            || a.bytes().filter(key).eq(b.bytes().filter(key))
            || (!serial.is_empty() && !identifier(serial))
        {
            return Ok(None);
        }
        let name = get(self.own_name)?;
        let peer = get(self.other_name)?;
        let bank = get(self.other_bank)?;
        let summary = get(self.summary)?;
        let channel = get(self.channel)?;
        for text in [&name, &peer, &bank, &summary, &channel] {
            let s = text.cast::<PyString>()?.to_str()?;
            // No trimming differences, split names or control characters.
            if s.trim() != s || s.chars().any(char::is_control) {
                return Ok(None);
            }
        }
        let Some(identity) = identity_cells(self, a, b) else {
            return declined();
        };
        let holder = (&name, &own, empty);
        let party = (&peer, &other, &bank);
        let (payer, payee) = if direction == "in" {
            (party, holder)
        } else {
            (holder, party)
        };
        let fields = PyDict::new(py);
        fields.set_item(pyo3::intern!(py, "trade_no"), number)?;
        fields.set_item(pyo3::intern!(py, "payer_name"), payer.0)?;
        fields.set_item(pyo3::intern!(py, "payer_account"), payer.1)?;
        fields.set_item(pyo3::intern!(py, "payer_bank"), payer.2)?;
        fields.set_item(pyo3::intern!(py, "payee_name"), payee.0)?;
        fields.set_item(pyo3::intern!(py, "payee_account"), payee.1)?;
        fields.set_item(pyo3::intern!(py, "payee_bank"), payee.2)?;
        fields.set_item(pyo3::intern!(py, "self_name"), name)?;
        fields.set_item(pyo3::intern!(py, "self_account"), own)?;
        fields.set_item(pyo3::intern!(py, "summary"), summary)?;
        fields.set_item(pyo3::intern!(py, "channel"), channel)?;
        fields.set_item(pyo3::intern!(py, "trade_time"), stamp)?;
        fields.set_item(pyo3::intern!(py, "amount"), total)?;
        fields.set_item(pyo3::intern!(py, "balance"), after)?;
        fields.set_item(pyo3::intern!(py, "currency"), currency)?;
        Ok(Some((cells, fields, direction, identity)))
    }
}

#[pyfunction]
pub(super) fn statement_fields<'py>(
    py: Python<'py>,
    rows: &Bound<'py, PyAny>,
    columns: &Bound<'py, PyAny>,
    width: &Bound<'py, PyAny>,
    clocks: &Bound<'py, PyAny>,
    money: &Bound<'py, PyAny>,
) -> PyResult<Bound<'py, PyList>> {
    guarded(|| {
        let rows = rows.cast_exact::<PyList>()?;
        let columns = columns.cast_exact::<PyDict>()?;
        let clocks = clocks.cast_exact::<PyDict>()?;
        let money = money.cast_exact::<PyDict>()?;
        if rows.len() > LIMIT || clocks.len() > LIMIT || money.len() > LIMIT * 2 {
            return declined();
        }
        let plan = Plan::compile(columns, index(width)?)?;
        let projections = PyList::empty(py);
        for row in rows.iter() {
            // A lone surrogate in a mapped string cannot cross the UTF-8
            // boundary. Leave that row (and any error) to the same reader.
            let projection = match plan.project(&row, clocks, money) {
                Err(error) if error.is_instance_of::<PyUnicodeError>(py) => None,
                other => other?,
            };
            projections.append(projection)?;
        }
        Ok(projections)
    })
    .or_else(|_| declined())
}

/// A bounded set of *all* distinct literal spellings for existential sheet
/// tests. Do not convert the strings to UTF-8 here: that would keep another
/// representation live for every non-ASCII cell until its row is released.
/// No positive claim can be localized by this set. Python must rescan it.
#[pyfunction]
pub(super) fn statement_spellings<'py>(
    py: Python<'py>,
    rows: &Bound<'py, PyAny>,
) -> PyResult<Bound<'py, PyDict>> {
    guarded(|| {
        let rows = rows.cast_exact::<PyList>()?;
        if rows.len() > LIMIT {
            return declined();
        }
        let words = PyDict::new(py);
        let none = py.None();
        for row in rows.iter() {
            let line = row.cast_exact::<PyList>()?;
            if line.len() > LIMIT {
                return declined();
            }
            for value in line.iter() {
                let text = value.cast_exact::<PyString>()?;
                if text.len()? > 512 {
                    return declined();
                }
                words.set_item(text, &none)?;
            }
        }
        Ok(words)
    })
    .or_else(|_| declined())
}
