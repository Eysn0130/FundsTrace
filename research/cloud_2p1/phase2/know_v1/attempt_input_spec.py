"""Check refusal codes on the public AB and BA archives with both input paths."""
from argparse import ArgumentParser
from pathlib import Path

from ..engine import require
from ..fresh import binary, digest
from . import attempt_crosswalk as history, attempt_spec as spec, data, guard
from . import semantic as v1, semantic_spec as first
from .attempt_input import TypedComparison

VECTORS = data.HERE / "alias_vectors.json"


def headers(rules):
    amount = 0
    for kind in first.RULE_FIELDS:
        names = v1.capabilities(kind)
        row = history.project(first.load(), ("schema", "evidence_revision", "operator", *v1.FLAGS))
        row.update(kind=kind, capabilities=sorted(names))
        for invalid in rules["invalid"]:
            result = v1.inspect(binary(dict(row, correlation_id=invalid)), frozenset(names), None, None)
            first.refusal(result, rules["present"])
            require(result["correlation_id"] is None, "echoed invalid correlation")
            amount += 1
        first.refusal(v1.inspect(binary(row), frozenset(names), None, None), rules["absent"])
        amount += 1
    return amount


def check(raw):
    cases = v1.parse(VECTORS.read_bytes())
    rules = cases["correlation_id"]
    require(cases["schema"] == history.PROFILE and all(cases[k] is v for k, v in v1.FLAGS.items()),
            "different profile")
    known = guard.committed(spec.OUTPUT)
    session = spec.Exercise()
    reader = TypedComparison(raw, session.before)
    supplied = reader.observations()
    result = reader.reconcile(supplied, session.live)
    require(session.at == 2 and len(result["observations"]) == 4 and binary(result)
            == binary(history.project(known, tuple(result))), "changed positive comparison")
    spec.check_code(lambda: reader.reconcile(supplied, session.live), cases["repeat"])
    changed = retained = 0

    def refuse(factory, party, index, fix, code):
        test = spec.Exercise()
        next_read = factory(raw, test.before)
        records = next_read.observations()
        fix(records[party][index])
        run = lambda: next_read.reconcile(records, test.live)
        spec.check_code(run, code)
        spec.check_code(run, cases["repeat"])
        require(test.at == 1, "unexpected live grant reuse")

    for party in history.PARTIES:
        for index in range(4):
            for invalid in rules["invalid"]:
                def replace(row):
                    row["correlation_id"] = invalid
                if type(invalid) in (list, dict):
                    refuse(history.Comparison, party, index, replace, rules["historical_container"])
                    retained += 1
                refuse(TypedComparison, party, index, replace, rules["present"])
                changed += 1
            refuse(TypedComparison, party, index, lambda row: row.pop("correlation_id"), rules["absent"])
            changed += 1

    for event in ("before_read", "late_change", "late_withdrawal"):
        live = spec.Exercise()
        current = TypedComparison(raw, live.before)
        records = current.observations()
        one = records["runtime"][0]
        if event == "before_read":
            live.status = "revoked"
            one["correlation_id"] = []
        elif event == "late_change":
            live.change = lambda: one.update(correlation_id={})
        else:
            live.change = lambda: setattr(live, "status", "revoked")
        run = lambda: current.reconcile(records, live.live)
        spec.check_code(run, cases[event])
        spec.check_code(run, cases["repeat"])
        require(live.at == (1 if event == "before_read" else 2), "wrong deadline boundary")
    types = headers(rules)
    require((retained, changed, types) == (16, 88, 33), "changed protocol coverage")
    return dict(schema=history.PROFILE, vectors=digest(VECTORS.read_bytes()), identical_histories=4,
                header_refusals=types, historical_container_refusals=retained, typed_refusals=changed,
                authority_refusals=3, repeated_use_refusals=1+retained+changed+3,
                measured_financial_write=None, **v1.FLAGS)


if __name__ == "__main__":
    parser = ArgumentParser()
    parser.add_argument("public", type=Path, nargs=5)
    options = parser.parse_args()
    print(binary(check(tuple(p.read_bytes() for p in options.public))).decode(), end="")
