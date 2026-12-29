//! Isolated validation of a complete, registered synthetic evidence scope.
//! Only the application can grant an inventory or commit a result.
#![forbid(unsafe_code)]
use serde::Deserialize;
use serde_json::{Value, json};
use sha2::{Digest, Sha256};
use std::collections::{BTreeMap, BTreeSet};

mod direction;
mod issuer;
mod trace;

type Check<T> = Result<T, &'static str>;
type Row<'a> = Vec<&'a str>;

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Source {
    sha256: String,
    csv: String,
}

#[derive(Deserialize)]
#[serde(tag = "kind", rename_all = "snake_case", deny_unknown_fields)]
pub enum Request {
    Direction {
        source: Source,
    },
    Issuer {
        sources: Vec<Source>,
    },
    Window {
        source: Source,
        ids: Vec<String>,
        manifest: Vec<String>,
    },
}

impl Source {
    fn rows(&self, header: &str) -> Check<Vec<Row<'_>>> {
        if self.csv.len() > 2_097_152
            || self.sha256 != format!("{:x}", Sha256::digest(self.csv.as_bytes()))
        {
            return Err("source_digest");
        }
        // Deliberately narrow dialect. Every physical row is exactly one line.
        if !self.csv.ends_with('\n') || self.csv.contains(['"', '\r', '\0']) {
            return Err("dialect");
        }
        let mut lines = self.csv.split_terminator('\n');
        if lines.next() != Some(header) {
            return Err("template");
        }
        let width = header.split(',').count();
        let mut rows = Vec::new();
        for text in lines {
            if rows.len() >= 10000 || text.len() > 8192 {
                return Err("over_budget");
            }
            let cells: Row = text.split(',').collect();
            if cells.len() != width
                || cells
                    .iter()
                    .any(|s| s.trim() != *s || s.chars().any(char::is_control))
            {
                return Err("physical_row");
            }
            rows.push(cells);
        }
        if rows.is_empty() {
            return Err("empty");
        }
        Ok(rows)
    }
}

fn digits(v: &str) -> bool {
    !v.is_empty() && v.bytes().all(|c| c.is_ascii_digit())
}
fn key(v: &str) -> bool {
    digits(v) && v.bytes().any(|b| b != b'0')
}

fn cents(raw: &str) -> Check<i128> {
    let (whole, fraction) = raw.split_once('.').ok_or("precision")?;
    if !digits(whole) || whole.len() > 16 || !digits(fraction) || fraction.len() != 2 {
        return Err("precision");
    }
    Ok(whole.parse::<i128>().map_err(|_| "amount")? * 100
        + fraction.parse::<i128>().map_err(|_| "fraction")?)
}

fn amount(v: &str) -> Check<i128> {
    let n = cents(v)?;
    (n > 0).then_some(n).ok_or("nonpositive")
}
fn money(n: i128) -> String {
    format!("{}.{:02}", n / 100, n % 100)
}
fn currency(v: &str) -> bool {
    matches!(v, "CNY" | "USD")
}

/// Local Gregorian wall time, requiring a real date and exact non-midnight seconds.
fn clock(s: &str) -> Check<i64> {
    if s.len() != 19
        || !s.is_ascii()
        || &s[4..5] != "-"
        || &s[7..8] != "-"
        || &s[10..11] != " "
        || &s[13..14] != ":"
        || &s[16..17] != ":"
    {
        return Err("precision_time");
    }
    let parse = |x: &str| -> Check<i64> {
        if !digits(x) {
            return Err("time");
        }
        x.parse().map_err(|_| "time")
    };
    let (year, month, day) = (parse(&s[..4])?, parse(&s[5..7])?, parse(&s[8..10])?);
    let (hour, min, sec) = (parse(&s[11..13])?, parse(&s[14..16])?, parse(&s[17..])?);
    let leap = i64::from(year % 4 == 0 && (year % 100 != 0 || year % 400 == 0));
    let months = [31, 28 + leap, 31, 30, 31, 30, 31, 31, 30, 31, 30, 31];
    if year == 0
        || !(1..=12).contains(&month)
        || !(1..=months[month as usize - 1]).contains(&day)
        || hour > 23
        || min > 59
        || sec > 59
        || hour + min + sec == 0
    {
        return Err("time");
    }
    let y = year - 1;
    let days = y * 365 + y / 4 - y / 100
        + y / 400
        + months[..month as usize - 1].iter().sum::<i64>()
        + day
        - 1;
    Ok(days * 86400 + hour * 3600 + min * 60 + sec)
}

pub fn evaluate(request: Request) -> Value {
    let result = match &request {
        Request::Direction { source } => direction::check(source),
        Request::Issuer { sources } => issuer::check(sources),
        Request::Window {
            source,
            ids,
            manifest,
        } => trace::check(source, ids, manifest),
    };
    match result {
        Ok(proof) => json!({"status":"supported","proof":proof}),
        Err(reason) => json!({"status":"withheld","reason":reason}),
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn exact_amounts_and_dates() {
        assert_eq!(cents("9007199254740993.01"), Ok(900719925474099301));
        for x in [
            "0.001",
            "NaN",
            "1",
            "-0.01",
            "1.0",
            "０.00",
            "1e4.00",
            "12345678901234567.01",
        ] {
            assert!(cents(x).is_err());
        }
        assert_eq!(
            clock("2024-03-01 00:00:01").unwrap() - clock("2024-02-29 23:59:59").unwrap(),
            2
        );
        for x in [
            "2026-02-29 00:00:01",
            "2024-01-01 00:00:00",
            "2026-04-31 12:00:00",
            "2026-02-02",
            "2026-1-02 12:01:00",
        ] {
            assert!(clock(x).is_err());
        }
    }
}
