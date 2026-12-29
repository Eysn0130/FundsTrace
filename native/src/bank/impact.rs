//! Negative lookup for independent ordinary sources. Only a miss is
//! useful: a collision takes the original complete proof path. Every
//! original primary namespace and every candidate cross-book key enters
//! this index, whether it proved a payment, was held or was excluded.
//! Stable little-endian encoding across the desktop targets. These tags
//! are never evidence or identities. The caller seals the bytes along
//! with the calculation inputs and checks them again before use.
use super::*;
use pyo3::types::PyBytes;

const FIRST: u64 = 0xcbf29ce484222325;
fn extend(mut state: u64, bytes: &[u8]) -> u64 {
    for &byte in bytes {
        state = (state ^ u64::from(byte)).wrapping_mul(0x100000001b3);
    }
    state
}

fn field(hash: u64, value: &str) -> u64 {
    extend(
        extend(hash, &(value.len() as u64).to_le_bytes()),
        value.as_bytes(),
    )
}

fn reference(value: &str) -> u64 {
    field(extend(FIRST, b"R"), value)
}

fn transaction(a: &str, b: &str, currency: &str, value: i128) -> u64 {
    let h = field(field(field(extend(FIRST, b"M"), a), b), currency);
    extend(h, &value.to_le_bytes())
}

impl Journal {
    pub(super) fn impact_index(&self) -> PyResult<Vec<u8>> {
        let mut tags = Vec::new();
        tags.try_reserve(self.candidates.len().saturating_mul(2))
            .map_err(|_| memory())?;
        for &p in &self.candidates {
            let row = self.record(p);
            tags.push(reference(self.text(row.reference)));
            if let Some((a, b, c, n)) = self.entry(row).and_then(|e| e.movement()) {
                tags.push(transaction(self.text(a), self.text(b), self.text(c), n));
            }
        }
        tags.sort_unstable();
        tags.dedup();
        let mut encoded = Vec::new();
        encoded
            .try_reserve_exact(tags.len().saturating_mul(8))
            .map_err(|_| memory())?;
        for tag in tags {
            encoded.extend_from_slice(&tag.to_le_bytes());
        }
        Ok(encoded)
    }
}

fn contains(index: &[u8], needle: u64) -> bool {
    let (mut low, mut high) = (0, index.len() / 8);
    while low < high {
        let mid = low + (high - low) / 2;
        let mut bytes = [0u8; 8];
        bytes.copy_from_slice(&index[8 * mid..8 * mid + 8]);
        match u64::from_le_bytes(bytes).cmp(&needle) {
            Ordering::Less => low = mid + 1,
            Ordering::Greater => high = mid,
            Ordering::Equal => return true,
        }
    }
    false
}

#[pyfunction]
fn touches_postings(
    index: &Bound<'_, PyBytes>,
    references: Vec<String>,
    movements: Vec<(String, String, String, i128)>,
) -> PyResult<bool> {
    let data = index.as_bytes();
    if data.is_empty() || data.len() % 8 != 0 {
        return Err(invalid());
    }
    Ok(references
        .iter()
        .any(|value| contains(data, reference(value)))
        || movements
            .iter()
            .any(|(a, b, c, v)| contains(data, transaction(a, b, c, *v))))
}

pub(super) fn register(m: &Bound<'_, PyModule>) -> PyResult<()> {
    m.add_function(wrap_pyfunction!(touches_postings, m)?)
}
