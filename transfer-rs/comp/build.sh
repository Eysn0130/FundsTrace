#!/bin/sh
set -eu
cd "$(dirname "$0")"
export TMPDIR="$PWD"
rustc --edition=2021 --target wasm32-unknown-unknown --crate-type=cdylib -Copt-level=3 -Cpanic=abort -Ctarget-feature=+bulk-memory -Cstrip=symbols -Clink-arg=--max-memory=27262976 -Clink-arg=-zstack-size=65536 transform.rs -o ftxform.wasm
