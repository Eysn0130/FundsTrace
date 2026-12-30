#!/bin/sh
set -eu
cd "$(dirname "$0")"
# The portable binary is required by the sender and older phone runtimes.
# Both builds have the same ABI, packet format, and verification rules.
compile() {
    rustc ftgrid.rs --edition 2021 --target wasm32-unknown-unknown --crate-type=cdylib \
        -C opt-level=3 -C panic=abort -C lto=fat -C strip=symbols "$@"
}
compile -o ../../static/ftsq.wasm
compile -C target-feature=+simd128 -o ftsq-fast.wasm
