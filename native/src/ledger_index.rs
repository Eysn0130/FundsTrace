//! One bounded decode for the non-financial postings and the own-card
//! index. Source activation, PK selection and evidence-version admission
//! stay in the caller's transaction. No financial verdict is made here.
use pyo3::prelude::*;
use pyo3::pybacked::PyBackedStr;
use serde::Deserialize;

#[derive(Deserialize, Default)]
struct Party {
    account: Option<String>,
    name: Option<String>,
    bank: Option<String>,
}
#[derive(Deserialize)]
struct Holder {
    self_account: Option<String>,
}
#[derive(Deserialize)]
struct Support {
    policy: String,
    kind: Option<String>,
    direction: Option<String>,
    own_card: Option<String>,
    row: Option<Holder>,
    counterparty: Option<Party>,
}

type Posting = (i64, Option<String>, Option<String>, Option<String>);
type Card = (i64, &'static str, String, String);
type Page = (Vec<Posting>, Vec<Card>);

/// None leaves the *whole* page to the original view. This includes
/// non-string scalar spellings interpreted by json_extract_string.
#[pyfunction]
fn ledger_index_page(
    py: Python<'_>,
    // Keep the immutable Python page alive while detached. Do not copy
    // every wide evidence string into a second owned UTF-8 buffer.
    rows: Vec<(i64, bool, PyBackedStr)>,
    unoriented: Option<&str>,
    observation: Option<&str>,
) -> PyResult<Option<Page>> {
    if rows.len() > 4096 {
        return Err(pyo3::exceptions::PyValueError::new_err(
            "unbounded ledger page",
        ));
    }
    Ok(py.detach(|| {
        let mut postings = vec![];
        let mut cards = vec![];
        for &(id, cancelled, ref evidence) in &rows {
            let row: Support = serde_json::from_str(evidence).ok()?;
            if Some(row.policy.as_str()) == unoriented || Some(row.policy.as_str()) == observation {
                continue;
            }
            if cancelled || row.kind.as_deref() == Some("ledger") {
                let p = row.counterparty.unwrap_or_default();
                postings.push((id, p.account, p.name, p.bank));
            }
            if let (Some(account), Some(card)) =
                (row.row.and_then(|r| r.self_account), row.own_card)
            {
                if !account.is_empty() && !card.is_empty() {
                    let role = match row.direction.as_deref() {
                        Some("in") => "payee",
                        Some("out") => "payer",
                        _ => "self",
                    };
                    cards.push((id, role, account, card));
                }
            }
        }
        Some((postings, cards))
    }))
}

pub(super) fn register(m: &Bound<'_, PyModule>) -> PyResult<()> {
    m.add_function(wrap_pyfunction!(ledger_index_page, m)?)
}
