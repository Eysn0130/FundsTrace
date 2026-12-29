//! Portable offline policy simulator. This never enumerates or opens hardware.
use ft_lab::laptop::{simulate, Vector};
use std::io::{self, Read};
fn main() {
    let args: Vec<_> = std::env::args().skip(1).collect();
    if args == ["--matrix"] {
        println!(
            "{}",
            ft_lab::matrix::matrix().expect("simulation invariant")
        );
        return;
    }
    if !args.is_empty() {
        eprintln!("use --matrix or provide one simulation on stdin");
        std::process::exit(2);
    }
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
