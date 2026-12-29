//! Typed admission of the ordinary posting envelope. Unsupported encodings
//! are returned to the caller for its full, version-specific validation.
//! In particular JSON numbers never stand in for identifier or money text.
use super::*;
use serde::Deserialize;
use serde_json::Value;
use std::borrow::Cow;

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Agreement<'a> {
    policy: &'a str,
    independent_references: bool,
    source_primary_reference: &'a str,
    source_counterparty_bank: &'a str,
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Ledger<'a> {
    policy: &'a str,
    kind: &'a str,
    header_scope: u32,
    source_currency: &'a str,
    source_direction: &'a str,
    direction: &'a str,
    own_card: &'a str,
    signed_amount: &'a str,
    balance_before: Value,
    issues: Vec<&'a str>,
    #[serde(rename = "reported_status")]
    _reported_status: Cow<'a, str>,
    #[serde(borrow)]
    row: Fields<'a>,
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Fields<'a> {
    trade_no: &'a str,
    payer_account: &'a str,
    payee_account: &'a str,
    self_account: &'a str,
    amount: &'a str,
    balance: Value,
    currency: &'a str,
    trade_time: &'a str,
    trade_time_utc: Value,
    trade_time_original: Value,
    trade_time_offset: Value,
    payer_bank: &'a str,
    payee_bank: &'a str,
    #[serde(rename = "payer_name")]
    _payer_name: Cow<'a, str>,
    #[serde(rename = "payee_name")]
    _payee_name: Cow<'a, str>,
    #[serde(rename = "self_name")]
    _self_name: Cow<'a, str>,
    #[serde(rename = "channel")]
    _channel: Cow<'a, str>,
    #[serde(rename = "summary")]
    _summary: Cow<'a, str>,
}

/// An exact, closed subset of app.bank_posting_pairs._identifier. For
/// non-ASCII punctuation, controls, unusual casing etc. consult that reader.
fn identifier(s: &str) -> Option<&str> {
    if s.is_empty() {
        return Some("");
    }
    if !s
        .chars()
        .all(|c| c.is_ascii_graphic() || c == ' ' || ('\u{4e00}'..='\u{9fff}').contains(&c))
    {
        return None;
    }
    let v = s.trim();
    if v.chars().count() > 128
        || !v.chars().any(|c| c.is_alphanumeric())
        || v.bytes().all(|c| b"0.-_ ".contains(&c))
        || matches!(
            v.to_ascii_lowercase().as_str(),
            "null" | "none" | "nan" | "n/a" | "unknown" | "未知" | "不详" | "无"
        )
    {
        Some("")
    } else {
        Some(v)
    }
}

fn cents(text: &str) -> Option<i128> {
    let (bare, negative) = text.strip_prefix('-').map_or((text, false), |s| (s, true));
    let (a, b) = bare.split_once('.')?;
    if a.is_empty()
        || a.len() > 16
        || b.len() != 2
        || !a.bytes().chain(b.bytes()).all(|b| b.is_ascii_digit())
    {
        return None;
    }
    let c = a.parse::<i128>().ok()? * 100 + b.parse::<i128>().ok()?;
    Some(if negative { -c } else { c })
}

fn timestamp(text: &str) -> Option<i64> {
    let b = text.as_bytes();
    if !(b.len() == 19 || (b.len() == 26 && b[19] == b'.'))
        || b[4] != b'-'
        || b[7] != b'-'
        || !matches!(b[10], b' ' | b'T')
        || b[13] != b':'
        || b[16] != b':'
    {
        return None;
    }
    let digits = |lo: usize, hi: usize| {
        let mut v = 0i64;
        for &ch in &b[lo..hi] {
            if !ch.is_ascii_digit() {
                return None;
            }
            v = v * 10 + i64::from(ch - b'0');
        }
        Some(v)
    };
    let (year, month, day) = (digits(0, 4)?, digits(5, 7)?, digits(8, 10)?);
    let (h, m, s) = (digits(11, 13)?, digits(14, 16)?, digits(17, 19)?);
    let sub = if b.len() == 19 { 0 } else { digits(20, 26)? };
    let leap = year % 4 == 0 && (year % 100 != 0 || year % 400 == 0);
    let days = [
        31,
        if leap { 29 } else { 28 },
        31,
        30,
        31,
        30,
        31,
        31,
        30,
        31,
        30,
        31,
    ];
    if year < 1
        || !(1..=12).contains(&month)
        || day < 1
        || day > days[month as usize - 1]
        || h >= 24
        || m >= 60
        || s >= 60
    {
        return None;
    }
    let y = year - 1;
    let ordinal =
        365 * y + y / 4 - y / 100 + y / 400 + days[..month as usize - 1].iter().sum::<i64>() + day;
    Some(((ordinal - 719163) * 86400 + h * 3600 + m * 60 + s) * 1_000_000 + sub)
}

fn nullable(value: &Value) -> Option<Option<&str>> {
    match value {
        Value::Null => Some(None),
        Value::String(s) => Some(Some(s.as_str())),
        _ => None,
    }
}

pub(super) fn ordinary(
    source: &str,
    pair: Option<&str>,
    authority: bool,
    basis: bool,
) -> Option<Checked> {
    if source.len() > 8 * 1024 * 1024 || pair.is_some_and(|p| p.len() > 2048) {
        return None;
    }
    let proof: Ledger<'_> = serde_json::from_str(source).ok()?;
    let fields = &proof.row;
    let outgoing = match (proof.direction, proof.source_direction) {
        (
            "in",
            "收入" | "收" | "贷" | "入" | "进" | "贷方" | "转入" | "收款" | "入账" | "C" | "c",
        ) => false,
        (
            "out",
            "支出" | "支" | "借" | "出" | "付" | "借方" | "转出" | "付款" | "出账" | "D" | "d",
        ) => true,
        _ => return None,
    };
    let signed = cents(proof.signed_amount)?;
    let amount = cents(fields.amount)?;
    if proof.policy != "source-ledger-observations-v1"
        || proof.kind != "financial"
        || proof.header_scope == 0
        || !proof.issues.is_empty()
        || fields.self_account.is_empty()
        || amount <= 0
        || signed.abs() != amount
        || fields.self_account
            != if outgoing {
                fields.payer_account
            } else {
                fields.payee_account
            }
        || !matches!(proof.source_currency, "" | "CNY" | "USD" | "EUR")
        || (!proof.source_currency.is_empty() && fields.currency != proof.source_currency)
    {
        return None;
    }
    nullable(&fields.trade_time_offset)?;
    nullable(&fields.trade_time_original)?;
    let wall = timestamp(fields.trade_time)?;
    let utc = nullable(&fields.trade_time_utc)?;
    let absolute = if let Some(s) = utc {
        Some(timestamp(s)?)
    } else {
        None
    };
    let balance = nullable(&fields.balance)?;
    let balance_cents = if let Some(value) = balance {
        Some(cents(value)?)
    } else {
        None
    };
    let before = nullable(&proof.balance_before)?;
    if let Some(value) = before {
        cents(value)?;
    }
    let agreement = if let Some(encoded) = pair {
        let a: Agreement<'_> = serde_json::from_str(encoded).ok()?;
        if a.policy != "bank-feedback31-paired-postings-v1"
            || identifier(a.source_primary_reference)? != a.source_primary_reference
            || identifier(a.source_counterparty_bank)? != a.source_counterparty_bank
        {
            return None;
        }
        Some(a)
    } else {
        None
    };
    let permitted = authority && agreement.is_some();
    let (reference, bank) = if let Some(a) = agreement.as_ref().filter(|_| permitted) {
        (a.source_primary_reference, a.source_counterparty_bank)
    } else {
        (
            if basis {
                identifier(fields.trade_no)?
            } else {
                ""
            },
            identifier(if outgoing {
                fields.payee_bank
            } else {
                fields.payer_bank
            })?,
        )
    };
    let values = (
        (
            fields.trade_no.to_owned(),
            fields.payer_account.to_owned(),
            fields.payee_account.to_owned(),
            fields.self_account.to_owned(),
            fields.currency.to_owned(),
            fields.amount.to_owned(),
            balance.map(str::to_owned),
            Some(fields.trade_time.to_owned()),
            utc.map(str::to_owned),
        ),
        (
            proof.header_scope,
            proof.source_currency.to_owned(),
            proof.own_card.to_owned(),
            proof.source_direction.to_owned(),
            proof.direction.to_owned(),
            proof.kind.to_owned(),
            before.is_some(),
        ),
        (signed, amount, balance_cents, Some(wall), absolute),
        (
            identifier(fields.payer_account)?.to_owned(),
            identifier(fields.payee_account)?.to_owned(),
            identifier(fields.self_account)?.to_owned(),
            identifier(proof.own_card)?.to_owned(),
        ),
    );
    Some((
        permitted,
        agreement.is_some_and(|a| a.independent_references),
        reference.to_owned(),
        bank.to_owned(),
        Some(values),
    ))
}

#[derive(Deserialize)]
struct RecordedColumn<'a> {
    #[serde(borrow)]
    column: Cow<'a, str>,
    #[serde(borrow)]
    raw: Option<Cow<'a, str>>,
}

/// Complete array form of the original column declarations. Objects,
/// non-text values and unfamiliar identifier spellings keep the source
/// on the full SQL/Python reader. Missing evidence states no reference.
pub(super) fn primary_columns(input: &str) -> Option<Vec<String>> {
    let fields: Vec<RecordedColumn<'_>> = serde_json::from_str(input).ok()?;
    let mut result = Vec::new();
    for column in fields {
        let label = column.column.replace(r"\t", "");
        if label.trim_matches(|ch: char| ch.is_whitespace() || ('\u{1c}'..='\u{1f}').contains(&ch))
            != "交易流水号"
        {
            continue;
        }
        let reference = identifier(column.raw.as_deref().unwrap_or(""))?;
        if !reference.is_empty() {
            result.push(reference.to_owned());
        }
    }
    Some(result)
}
