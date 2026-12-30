#!/bin/sh
set -eu
cd "$(dirname "$0")"
rustc ftgrid.rs --edition 2021 --target wasm32-unknown-unknown --crate-type=cdylib -C opt-level=3 -C panic=abort -C lto=fat -C strip=symbols -o ftbands.wasm
