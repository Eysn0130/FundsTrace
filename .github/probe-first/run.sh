#!/usr/bin/env bash
# Temporary measurement on hosted runners: public weights by their pinned digests, synthetic questions.
set -euo pipefail
role=$1; first=$2; minutes=$3; skip=$4; reasoned=$5; set=$6; shift 6
case "$RUNNER_OS" in
  Linux) asset=llama-b12548-bin-ubuntu-$([ "$(uname -m)" = aarch64 ] && echo arm64 || echo x64).tar.gz;;
  macOS) asset=llama-b12548-bin-macos-arm64.tar.gz;;
  Windows) asset=llama-b12548-bin-win-cpu-x64.zip;;
esac
work="$RUNNER_TEMP/probe"; mkdir -p "$work/llama"; 
if [ ! -f "$work/$asset" ]; then
  curl -fsSL --retry 5 -o "$work/$asset" "https://github.com/ggml-org/llama.cpp/releases/download/b12548/$asset"
  if [ "$RUNNER_OS" = Windows ]; then (cd "$work/llama" && 7z x -y ../$asset >/dev/null); else tar xzf "$work/$asset" -C "$work/llama"; fi
fi
server=$(find "$work/llama" -name 'llama-server' -o -name 'llama-server.exe' | head -1)
python - "$role" "$work" <<'PY'
import hashlib, json, subprocess, sys
role, work = sys.argv[1:]
entry = next(f for f in json.load(open("desktop/model-manifest.json"))["files"] if f["id"] == role)
url = next(s["url"] for s in entry["sources"] if s["id"] == "huggingface")
subprocess.run(["curl", "-fsSL", "--retry", "5", "-o", f"{work}/{role}.gguf", url], check=True)
digest = hashlib.sha256()
with open(f"{work}/{role}.gguf", "rb") as source:
    while block := source.read(1 << 24): digest.update(block)
assert digest.hexdigest() == entry["sha256"], "weights differ from the manifest"
PY
runs=(); for run in "$@"; do runs+=(--run "$run"); done
python scripts/model_portability_probe.py --server "$server" --role "$role" --model "$work/$role.gguf" \
  --questions .github/$set/questions.json --first "$first" --minutes "$minutes" --skip "$skip" --reasoned "$reasoned" "${runs[@]}" --out "$work/$role.json"
rm -f "$work/$role.gguf"
echo "REPORT-BEGIN $role"; python -c "import base64,gzip,sys;print(base64.b64encode(gzip.compress(open(sys.argv[1],'rb').read())).decode())" "$work/$role.json" | fold -w 4000; echo; echo "REPORT-END $role"
