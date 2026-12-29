//! Portable offline replay. Stdin supplies synthetic observations only.
use ft25_device_simulation::{controls, protocol::run};
use serde_json::json;
use std::io::{self, Read};

fn main() {
    if std::env::args_os().len() == 2 {
        let op = std::env::args_os().nth(1).unwrap();
        if op == "--example" {
            println!("{}", controls::example());
            return;
        }
        if op == "--matrix" {
            match controls::matrix() {
                Ok(report) => println!("{report}"),
                Err(_) => std::process::exit(1),
            }
            return;
        }
    }
    let mut data = Vec::new();
    if std::env::args_os().len() != 1
        || io::stdin()
            .take(256 * 1024 + 1)
            .read_to_end(&mut data)
            .is_err()
    {
        std::process::exit(2)
    }
    match run(&data) {
        Ok(r) => println!("{}", json!(r)),
        Err(code) => {
            println!(
                "{}",
                json!({"simulation_only":true,"dispatch_allowed":false,
                         "hardware_qualified":false,"simulation_complete":false,"denied":code})
            );
            std::process::exit(2)
        }
    }
}
