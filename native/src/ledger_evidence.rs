//! The ordinary source evidence of `app/source_ledger.py::validate`: a payment that counts, read from one amount cell,
//! without a doubt and with nothing unusual in it. Every other evidence is declined and judged by Python alone.
use std::borrow::Cow;

use pyo3::prelude::*;

use crate::staged::{cents, moment, Reader};
use crate::{declined, guarded};

/// Required texts of the row, then those it may leave open.
const TEXTS: [&str; 13] = [
    "trade_no", "payer_name", "payer_account", "payer_bank", "payee_name", "payee_account", "payee_bank", "amount",
    "currency", "summary", "channel", "self_account", "self_name",
];
const OPEN: [&str; 5] = ["trade_time", "balance", "trade_time_utc", "trade_time_original", "trade_time_offset"];
/// The texts of the evidence itself.
const STATED: [&str; 7] =
    ["policy", "kind", "signed_amount", "source_currency", "source_direction", "direction", "own_card"];

fn optional<'a>(reader: &mut Reader<'a>) -> PyResult<Option<Cow<'a, str>>> {
    if reader.peek() == b'n' {
        reader.eat("null")?;
        return Ok(None);
    }
    reader.string().map(Some)
}

/// Keep a field once: a second one of its name is not judged here.
fn keep<T>(slot: &mut Option<T>, value: T) -> PyResult<()> {
    if slot.replace(value).is_some() { declined() } else { Ok(()) }
}

fn place(names: &[&str], key: &str) -> Option<usize> {
    names.iter().position(|name| *name == key)
}

/// `(source direction, direction, source currency)` of ordinary evidence, for Python's own tests of the three words.
#[pyfunction]
fn ordinary_evidence(text: &str, policy: &str, limit: usize) -> PyResult<(String, String, String)> {
    guarded(|| {
        if text.len() > limit {
            return declined();
        }
        let mut reader = Reader::new(text.as_bytes())?;
        let mut stated: [Option<Cow<str>>; 7] = Default::default();
        let mut texts: [Option<Cow<str>>; 13] = Default::default();
        let mut open: [Option<Option<Cow<str>>>; 5] = Default::default();
        let (mut before, mut scope, mut issues, mut status, mut row) = (None, None, None, None, None);
        reader.eat("{")?;
        reader.list("}", |reader| {
            let key = reader.string()?;
            reader.eat(":")?;
            if let Some(at) = place(&STATED, &key) {
                return keep(&mut stated[at], reader.string()?);
            }
            match key.as_ref() {
                "reported_status" => keep(&mut status, reader.string().map(|_| ())?),
                "balance_before" => keep(&mut before, optional(reader)?),
                "issues" => keep(&mut issues, reader.eat("[]")?),
                "header_scope" => {
                    let digit = reader.peek();
                    if !(b'1'..=b'9').contains(&digit) {
                        return declined();
                    }
                    // Python refuses a number of thousands of digits; no table has a row beyond these.
                    for _ in 0..18 {
                        if reader.peek().is_ascii_digit() {
                            reader.eat(&char::from(reader.peek()).to_string())?;
                        }
                    }
                    keep(&mut scope, ())
                }
                "row" => {
                    reader.eat("{")?;
                    reader.list("}", |reader| {
                        let key = reader.string()?;
                        reader.eat(":")?;
                        if let Some(at) = place(&TEXTS, &key) {
                            keep(&mut texts[at], reader.string()?)
                        } else if let Some(at) = place(&OPEN, &key) {
                            keep(&mut open[at], optional(reader)?)
                        } else {
                            declined()
                        }
                    })?;
                    keep(&mut row, ())
                }
                _ => declined(),
            }
        })?;
        reader.end()?;
        let ([Some(own_policy), Some(kind), Some(signed), Some(source_currency), Some(source_direction), Some(direction), Some(_)],
            [Some(_), Some(_), Some(payer), Some(_), Some(_), Some(payee), Some(_), Some(amount), Some(currency), Some(_), Some(_), Some(own), Some(_)],
            [Some(Some(time)), Some(balance), Some(None), Some(None), Some(None)],
            Some(before), Some(()), Some(()), Some(()), Some(()),
        ) = (stated, texts, open, before, scope, issues, status, row) else {
            return declined();
        };
        let account = match direction.as_ref() {
            "in" => payee,
            "out" => payer,
            _ => return declined(),
        };
        let amount = cents(&amount)?;
        if own_policy != policy
            || kind != "financial"
            || own.is_empty()
            || own != account
            || amount.starts_with('-')
            || amount.bytes().all(|byte| matches!(byte, b'0' | b'.'))
            || signed.starts_with("--")
            || cents(signed.strip_prefix('-').unwrap_or(&signed))? != amount
            || !source_currency.is_empty() && source_currency != currency
        {
            return declined();
        }
        for money in [balance, before].into_iter().flatten() {
            cents(&money)?;
        }
        Python::attach(|py| moment(py, &time, b' '))?;
        Ok((source_direction.into_owned(), direction.into_owned(), source_currency.into_owned()))
    })
}

pub(super) fn register(m: &Bound<'_, PyModule>) -> PyResult<()> {
    m.add_function(wrap_pyfunction!(ordinary_evidence, m)?)
}
