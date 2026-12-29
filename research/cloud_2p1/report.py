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


def trials():
    from . import books, cards, holdout, mapping, oracle, pairing, tracing, windows, wire

    results = {"import": imports(), "pair": {}, "trace": {}, "holdout": {}}
    for name, files in books.pairs().items():
        result = pairing.check(files)
        amounts = pairing.project(files, result["pairs"])
        results["pair"][name] = {**result, "amounts": amounts}
    for name, window in windows.sample().items():
        results["trace"][name] = tracing.trace(window)
    tasks, labels = holdout.decks()
    for handle, statement in tasks.items():
        results["holdout"][handle] = {
            "baseline": mapping.baseline(statement),
            "candidate": mapping.verify(statement)["choice"],
            "original": mapping.material(statement).sha256,
            "full": mapping.full_packet(statement).sha256}
    results["protocol_controls"] = {}
    for domain, packet, blind in (
            ("pair", cards.pair(books.pairs()["p02"])[0], "DEFER"),
            ("trace", cards.destination(windows.sample()["t02"])[0], "RANGE")):
        left, right = list(packet.options)[:2]
        results["protocol_controls"][domain] = {
            name: wire.probe(packet, votes, blind)
            for name, votes in {
                "conflict": ((left, .9131), (right, .8321)),
                "reversed": ((right, .8321), (left, .9131)),
                "weak": ((left, .7499), (left, .92)),
                "agreement": ((left, .94), (left, .95)),
                "abstain": (("DEFER", .96), ("DEFER", .98)),
            }.items()}
    # Score after collection. Preserve every original case.
    pairs = {key: (len(r["scope"]), r["pairs"], r["amounts"]) for key, r in results["pair"].items()}
    traces = {key: r["shares"] for key, r in results["trace"].items()}
    predictions = {key: r["candidate"] for key, r in results["holdout"].items()}
    if pairs != oracle.PAIR or traces != oracle.TRACE or predictions != labels:
        raise ValueError("blocked: candidate result or denominator mismatch")
    return results


def main():
    scratch = ROOT / ".local"
    scratch.mkdir(exist_ok=True)
    with tempfile.TemporaryDirectory(dir=scratch) as directory:
        os.environ.update(FUND_DATA_DIR=directory, MPLCONFIGDIR=directory,
                          FUNDS_TRACE_LICENSE_SECRET="synthetic-regression-key-not-for-use")
        os.environ.pop("FUNDS_TRACE_LICENSE_PUBLIC_KEY_FILE", None)
        report = trials()
        print(json.dumps(report, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
