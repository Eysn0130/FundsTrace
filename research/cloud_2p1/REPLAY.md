# Replaying the cloud evidence

Use the original authorized FundsTrace history and the dedicated branch. Work from `/workspace/FundsTrace`. The driver checks ancestry through the recovered candidate and compares the production tree, selected fixture paths and locks with the base. A source archive without that Git history is insufficient for this check.

## Environment

The measured system is Linux x86-64 with Python 3.11.18, uv 0.13.9, Node 24.22.3 and npm 11.19.1. The Node versions come from [the harness manifest](../../desktop/harness/runtime/package.json). The harness lock requires `@deepseek-ai/dsh` 0.2.3-alpha.4. The installed CLI, review profile, lock files and experiment sources are fingerprinted in the receipt. The profile is copied into a private temporary home for each CLI session. Only scripted loopback providers are used. No API key or local machine is needed.

Set the paths before running tests or the verifier. Keep the existing ignored environment and logs intact.

```bash
set -eu
test "$PWD" = /workspace/FundsTrace
test "$(git branch --show-current)" = codex/cloud-2p1-evidence
R=research/cloud_2p1
export TMPDIR="$PWD/$R/.local"
mkdir -p "$TMPDIR"
export UV_CACHE_DIR="$TMPDIR/uv" UV_PYTHON_INSTALL_DIR="$TMPDIR/python"
export UV_SYSTEM_CERTS=true PYTHONDONTWRITEBYTECODE=1
export OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1
export FUND_DATA_DIR="$TMPDIR/offline" MPLCONFIGDIR="$TMPDIR/offline-mpl"
export npm_config_cache="$TMPDIR/npm" npm_config_update_notifier=false
export PATH="$PWD/$R/.venv/bin:$PATH"
test "$(node --version)" = v24.22.3
test "$(npm --version)" = 11.19.1
```

Only a missing environment needs installation. These guarded commands use the pinned dependencies. Downloads are needed only when the packages are absent from the cache.

```bash
if [ ! -e "$R/.venv" ]
then
  uv venv "$R/.venv" --python 3.11.18
  uv pip sync --require-hashes --python "$R/.venv/bin/python" requirements-dev.lock
fi
if [ ! -e "$TMPDIR/dsh" ]
then
  mkdir "$TMPDIR/dsh"
  cp desktop/harness/runtime/package.json desktop/harness/runtime/package-lock.json "$TMPDIR/dsh/"
  npm --prefix "$TMPDIR/dsh" ci --ignore-scripts --no-audit --no-fund
fi
test "$(python -V)" = "Python 3.11.18"
python -B -m research.cloud_2p1.runtime_facts
```

## Verification depth

1. **Static audit**. Run `python -B -m research.cloud_2p1.evidence`. It verifies canonical JSON, the payload digest, current source files, original inventories, decisions, proof hashes and recomputed scores. For the trace and coverage sources, `test_source_inventory.py` rebuilds the two frozen source digests from the public CSV builders and synthetic positions. The audit checks all represented positions against those digests, including both sides of each combined book. Reopening historical databases and repeating the DSH interaction are outside this static check. A checksum verifies consistency. Git history identifies the revision that published it.
2. **Fresh execution**. Run `python -B -m research.cloud_2p1.verify --check`. This can take hours. Leave assertions enabled. Each stage starts a Python interpreter. The application stages use fresh synthetic stores. DSH runs with scripted responses and the actual host gateway. The verifier compares the full canonical output to the published file byte for byte, including the open controls. A mismatch exits nonzero.
3. **Private diagnostics**. Run `python -B -m research.cloud_2p1.verify` without arguments to print a fresh JSON receipt. It also writes under a new `.local/verify-*` directory. Capture stdout only in a new file under `.local/`. The verifier prints the archive directory to stderr. Never commit these raw stage files, databases, installed packages, temporary profiles or transport logs. Only the compact reviewed receipt belongs in version control.

### Recovery from an interruption

Both default commands start from scratch. If interrupted, the driver keeps the run under `.local/verify-*`. Use the printed directory name with `--resume` to continue a measurement, or `--check --resume` for an interrupted comparison. Only direct private run names are accepted. A new archive is created each time. A successful child exit and a valid JSON object create a completion marker. Each marker binds its stage, raw bytes and preceding marker to the execution, runtime, source fingerprint and comparison target. The driver checks the contiguous prefix and begins again at the first incomplete stage. It rechecks the business assertions. It never changes the old run. Corruption, changed code or a different replay target cannot be carried forward. A completed run cannot seed a new run. The markers detect inconsistency in local scratch and do not authenticate an external source.

For focused diagnostics run the same module entry point as the full verifier. All inputs are invented by the repository or this directory.

```bash
python -B -m research.cloud_2p1.harness status-regression
python -B -m research.cloud_2p1.harness
python -B -m research.cloud_2p1.domain_review
python -B -m research.cloud_2p1.pair_review
python -B -m research.cloud_2p1.trace_review
python -B -m research.cloud_2p1.registered_routes t02 t06 t08 t09 t14 t15
python -B -m research.cloud_2p1.proof_replay
```

Use the registered application readers through `registered_columns`, `lifecycle`, `cold`, `registered_routes`, `balance_conflict`, `cross_books` or `open_readers direction`, `open_readers issuer` and `open_readers window`. A subset is useful for diagnosis. Only a new full run can reproduce the published denominator and service-assigned IDs.

## Regression tests

Use the repository launcher from the same shell. The manifest names public synthetic test cases and files explicitly. The groups can also run individually. Keep the launcher's temporary application data and assertion settings.

```bash
python -B - <<'PY'
import json
from pathlib import Path
import subprocess
import sys

groups = json.loads(Path("research/cloud_2p1/regression-targets.json").read_text())
for group, targets in groups.items():
    print("Checking", group, flush=True)
    subprocess.run([sys.executable, "scripts/test.py", "-q", *targets, "--tb=short"], check=True)
PY
```

The four additional currency tests run six cases. They verify the recorded CNY basis, a genuine unknown value, separate totals beside USD and the source gap in the principal ledger. Keep these diagnostic tests outside the scored questions.

```bash
python -B scripts/test.py -q \
  tests/test_default_currency.py::test_an_unknown_currency_value_never_becomes_cny \
  tests/test_default_currency.py::test_a_blank_currency_cell_is_cny_with_its_own_basis \
  tests/test_default_currency.py::test_blank_and_stated_currencies_of_one_table_stay_apart \
  tests/test_default_currency.py::test_a_blank_cell_counts_as_a_currency_gap_for_the_principal_ledger \
  --tb=short
```

The [continuation record](PROGRESS.md) identifies earlier experiments, first failures, corrections and overlaps. The newly committed tests retain negative cases for the invalid callback status, typed identifiers, altered receipts, stale grants, omitted rivals, unproved adoptions, impossible allocations and substituted beneficiaries. Do not combine overlapping test runs or add the separate open controls to the primary score.
