//! Opt-in Linux research control for independent native workers, registered review and retrieval.
pub mod authority;
pub mod positions;
pub mod review;
pub mod vectors;

pub type Checked<T> = Result<T, &'static str>;

pub fn require(ok: bool, reason: &'static str) -> Checked<()> {
    if ok {
        Ok(())
    } else {
        Err(reason)
    }
}

pub fn digest_valid(v: &str) -> bool {
    v.len() == 64
        && v.as_bytes()
            .iter()
            .all(|byte| matches!(byte,b'0'..=b'9'|b'a'..=b'f'))
}
