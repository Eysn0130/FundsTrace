#!/bin/sh
# Rebuild with Rust 1.97.0, LLVM clang 20.1.8 and wasm-ld or rust-lld.
set -eu
cd "$(dirname "$0")"
version=1.5.7
checksum=37d7284556b20954e56e1ca85b80226768902e2edabd3b649e9e72c0c9012ee3
temp=$(mktemp -d "$PWD/.build.XXXXXX")
trap 'rm -rf "$temp"' EXIT
if [ -n "${ZSTD_ARCHIVE:-}" ]; then
    archive=$ZSTD_ARCHIVE
else
    archive=$temp/zstd.tar.gz
    curl -fsSL --proto '=https' --proto-redir '=https' "https://codeload.github.com/facebook/zstd/tar.gz/refs/tags/v$version" -o "$archive"
fi
python3 - "$archive" "$checksum" <<'PY'
import hashlib, pathlib, sys
if hashlib.sha256(pathlib.Path(sys.argv[1]).read_bytes()).hexdigest() != sys.argv[2]:
    sys.exit('Unexpected Zstandard source archive')
PY
tar -xzf "$archive" -C "$temp"
root=$temp/zstd-$version
source=$root/build/single_file_libs
# Single-thread compressor only. Do not carry the decoder, dictionary trainer or thread pool.
(
    cd "$source"
    sed -e '/^#define ZSTD_MULTITHREAD$/d' -e '/^#include "common\/threading.c"/d' \
        -e '/^#include "common\/pool.c"/d' -e '/^#include "decompress\/huf_decompress.c"/,$d' \
        zstd-in.c > encoder-in.c
    python3 combine.py -r ../../lib -x legacy/zstd_legacy.h -o zstd.c encoder-in.c
)
"${CLANG:-clang}" --target=wasm32-unknown-unknown -std=c11 -DNDEBUG -ffreestanding -nostdlib \
    -O3 -mbulk-memory -Iinclude -I"$source" -c encoder.c -o "$temp/codec.o"
output=../../desktop/zstd-encoder.wasm
case "${1:-}" in
    --optical) output=../../static/zstd-encoder.wasm; set -- --cfg optical ;;
    '') set -- ;;
    *) echo 'Expected --optical or no arguments' >&2; exit 1 ;;
esac
rustc "$@" --target wasm32-unknown-unknown --edition 2021 --crate-type lib --emit=obj \
    -C opt-level=3 -C panic=abort -C target-feature=+bulk-memory encoder.rs -o "$temp/rust.o"
if [ -n "${RUST_LLD:-}" ]; then
    set -- "$RUST_LLD" -flavor wasm
else
    set -- "${WASM_LD:-wasm-ld}"
fi
"$@" --no-entry --export-memory --export=input --export=encode --export=size --export=status --export=clear \
    --strip-all --gc-sections -z stack-size=524288 --max-memory=83886080 \
    -o "$temp/codec.wasm" "$temp/rust.o" "$temp/codec.o"
node - "$temp/codec.wasm" <<'JS'
const fs = require('node:fs')
const bytes = fs.readFileSync(process.argv[2])
const codec = new WebAssembly.Module(bytes)
if (WebAssembly.Module.imports(codec).length) throw Error('Unexpected encoder imports')
console.log('zstd-encoder.wasm', bytes.length, require('node:crypto').createHash('sha256').update(bytes).digest('hex'))
JS
cp "$root/LICENSE" ZSTD-LICENSE.txt
cp "$temp/codec.wasm" "$output"
chmod 644 "$output"
