//! Portable offline policy simulator. This never enumerates or opens hardware.
use ft_lab::laptop::{simulate, Vector};
use std::io::{self, Read};
fn main() {
    let mut input = Vec::new();
    io::stdin()
        .take(65537)
        .read_to_end(&mut input)
        .expect("fixture");
    let result = (input.len() <= 65536)
        .then(|| serde_json::from_slice::<Vector>(&input).ok())
        .flatten()
        .and_then(|x| simulate(&x).ok());
    match result {
        Some(v) => println!("{v}"),
        None => {
            eprintln!("invalid synthetic probe fixture");
            std::process::exit(2);
        }
    }
}
