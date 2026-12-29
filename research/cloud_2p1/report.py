"""Synthetic protocol measurements. Run as a module from the checkout root."""
import json
import os
from pathlib import Path
import tempfile

ROOT = Path(__file__).resolve().parent


def imports():
    from . import examples, mapping, oracle, wire
    cases = examples.statements()
    first = (("NEW", .9131), ("NONE", .8321))
    results = {}
    for key, source in cases.items():
        original = mapping.material(source)
        full = mapping.full_packet(source)
        results[key] = dict(baseline=mapping.baseline(source), candidate=mapping.verify(source),
                            original=wire.probe(original, first, "direction"),
                            coverage_only=wire.probe(full, first, "direction"),
                            agreement_control=wire.probe(original, (("direction", .95), ("direction", .96))))
    if results.keys() != oracle.IMPORT.keys() or any(
            item["candidate"]["choice"] != oracle.IMPORT[key] for key, item in results.items()):
        raise ValueError("unscored or wrong import proof")
    return results


def main():
    scratch = ROOT / ".local"
    scratch.mkdir(exist_ok=True)
    with tempfile.TemporaryDirectory(dir=scratch) as directory:
        os.environ.update(FUND_DATA_DIR=directory, MPLCONFIGDIR=directory,
                          FUNDS_TRACE_LICENSE_SECRET="synthetic-regression-key-not-for-use")
        os.environ.pop("FUNDS_TRACE_LICENSE_PUBLIC_KEY_FILE", None)
        report = {"import": imports()}
        print(json.dumps(report, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
