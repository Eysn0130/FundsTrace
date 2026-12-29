//! Check semantic interchange bytes without changing the wire representation.
use crate::{Checked, Reason::Malformed};
use serde::de::{self, Deserialize, Deserializer, MapAccess, SeqAccess, Visitor};
use std::{collections::BTreeSet, fmt};

struct Strict;
impl<'de> Deserialize<'de> for Strict {
    fn deserialize<D: Deserializer<'de>>(d: D) -> Result<Self, D::Error> {
        d.deserialize_any(Strict)
    }
}
impl<'de> Visitor<'de> for Strict {
    type Value = Strict;
    fn expecting(&self, f: &mut fmt::Formatter) -> fmt::Result {
        f.write_str("distinct keys and lossless scalars")
    }
    fn visit_bool<E>(self, _: bool) -> Result<Self, E> {
        Ok(self)
    }
    fn visit_i64<E>(self, _: i64) -> Result<Self, E> {
        Ok(self)
    }
    fn visit_u64<E>(self, _: u64) -> Result<Self, E> {
        Ok(self)
    }
    fn visit_unit<E>(self) -> Result<Self, E> {
        Ok(self)
    }
    fn visit_str<E>(self, _: &str) -> Result<Self, E> {
        Ok(self)
    }
    fn visit_seq<A: SeqAccess<'de>>(self, mut a: A) -> Result<Self, A::Error> {
        while a.next_element::<Self>()?.is_some() {}
        Ok(self)
    }
    fn visit_map<A: MapAccess<'de>>(self, mut a: A) -> Result<Self, A::Error> {
        let mut seen = BTreeSet::new();
        while let Some(k) = a.next_key::<String>()? {
            if !seen.insert(k) {
                return Err(de::Error::custom("duplicate key"));
            }
            a.next_value::<Self>()?;
        }
        Ok(self)
    }
}

/// Reject non-integer metadata before serde_json can perform floating point conversion.
/// Do not apply this semantic format restriction to raw model probability responses.
pub fn check(raw: &[u8]) -> Checked<()> {
    if raw.is_empty() || raw.len() > 16 * 1024 * 1024 {
        return Err(Malformed);
    }
    let mut i = 0;
    let mut quoted = false;
    while i < raw.len() {
        match raw[i] {
            b'"' => quoted = !quoted,
            b'\\' if quoted => i += 1,
            b'-' | b'0'..=b'9' if !quoted => {
                let start = i;
                while i < raw.len()
                    && matches!(raw[i], b'-' | b'+' | b'.' | b'e' | b'E' | b'0'..=b'9')
                {
                    i += 1;
                }
                let digits = std::str::from_utf8(&raw[start..i]).map_err(|_| Malformed)?;
                if digits == "-0"
                    || (digits.parse::<u64>().is_err() && digits.parse::<i64>().is_err())
                {
                    return Err(Malformed);
                }
                continue;
            }
            _ => {}
        }
        i += 1;
    }
    serde_json::from_slice::<Strict>(raw)
        .map(|_| ())
        .map_err(|_| Malformed)
}
