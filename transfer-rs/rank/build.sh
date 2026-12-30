#!/bin/sh
set -eu
cd "$(dirname "$0")"
# Both editions share one implementation. Keep the sender's baseline WASM.
compile() {
    rustc lib.rs --edition=2021 --target wasm32-unknown-unknown --crate-type=cdylib \
        -C panic=abort -C opt-level=3 -C lto=fat -C strip=symbols \
        -C link-arg=-zstack-size=65536 -C link-arg=--max-memory="${cap:-2359296}" "$@"
}
compile -o ../../static/rank.wasm
compile -C target-feature=+simd128 -o rank-vector.wasm
# FTQ2 has up to 1984 symbols of 1024 bytes and a 1984 x 1984 bit basis.
cap=2686976
compile --cfg 'feature="square"' -o ../../static/rank-square.wasm
compile --cfg 'feature="square"' -C target-feature=+simd128 -o rank-square-vector.wasm

# FTQ3 uses a single 15 MiB payload arena, at most eight bounded matrices.
cap=17825792
compile --cfg 'feature="volume"' -o ../../static/rank-volume.wasm
