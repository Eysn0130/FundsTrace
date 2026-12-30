#!/bin/sh
set -eu
cd "$(dirname "$0")"
export CARGO_TARGET_DIR="${CARGO_TARGET_DIR:-$PWD/target}"
# Fixed paths also keep workstation and account names out of panic strings.
cargo_home="${CARGO_HOME:-$HOME/.cargo}"
if [ -d "$cargo_home" ]; then cargo_home="$(cd "$cargo_home" && pwd -P)"; fi
# Keep the spelling passed to Cargo identical to the remapped prefix.
export CARGO_HOME="$cargo_home"
sep="$(printf '\037')"
export CARGO_ENCODED_RUSTFLAGS="--remap-path-prefix=$cargo_home=/cargo${sep}--remap-path-prefix=$(pwd -P)=/transfer-rs"
cargo build --locked --release --target wasm32-unknown-unknown
cp "$CARGO_TARGET_DIR/wasm32-unknown-unknown/release/transfer_engine.wasm" ../static/transfer-engine.wasm
chmod 644 ../static/transfer-engine.wasm
