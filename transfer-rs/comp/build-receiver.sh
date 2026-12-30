#!/bin/sh
set -eu
cd "$(dirname "$0")"
export CARGO_TARGET_DIR="${CARGO_TARGET_DIR:-target}"
home=$(cd "${CARGO_HOME:-$HOME/.cargo}" && pwd -P)
# Keep the spelling passed to Cargo identical to the remapped prefix.
export CARGO_HOME="$home"
sep=$(printf '\037')
export CARGO_ENCODED_RUSTFLAGS="--remap-path-prefix=$home=/cargo${sep}--remap-path-prefix=$(pwd -P)=/ft-csv-receiver${sep}-Ctarget-feature=+bulk-memory${sep}-Clink-arg=--max-memory=27262976${sep}-Clink-arg=-zstack-size=65536"
cargo build --locked --target wasm32-unknown-unknown --features receiver --release
cp "$CARGO_TARGET_DIR/wasm32-unknown-unknown/release/ft_csv_receiver.wasm" ftxform-receiver.wasm
