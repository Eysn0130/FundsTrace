"""Post-run scoring boundary. Only read completed receipts and independently fixed keys."""
import json
import sys

from .engine import require
from .freeze import HERE, checked

PARTS = {"columns": ("import", "direction"), "issuer": ("pair", "issuer"), "routes": ("trace", "window")}


def validate(module, results):
    groups = checked()["groups"]
    baseline = json.loads((HERE.parent / "evidence.json").read_bytes())["evidence"]
    differential = json.loads((HERE / "differential.json").read_bytes())
    require(set(results) == set(PARTS[module]), "different domain")
    if module == "routes":
        from . import fixtures, fresh, postings
        originals = fixtures.inputs()
    summary = {}
    for name, answers in results.items():
        group = groups[name]
        require(sorted(answers) == group["all"], "incomplete denominator")
        for key, observed in answers.items():
            ref = differential[name][key]
            proof = ref.get("proof")
            require(observed["status"] == ref["status"]
                    and bool(proof) == (key not in group["withheld"]), f"{name}/{key} changed")
            if module == "columns":
                require([observed["sha256"]] == ref["sources"], "changed carrier")
                if proof:
                    require(observed["actor"] == "rule" and observed["totals"] == proof["totals"]
                            and observed["rows"] == proof["rows"] and observed["version"] == "explicit_before_by_ledger_v1"
                            and set(observed["checks"]) == {"rollback", "case", "source", "region", "stale",
                                "commit", "repeat", "cold", "cold_repeat", "stale_withdraw", "withdraw", "cold_empty"},
                            "column readback")
            if module == "routes":
                book = fixtures.carriers(name, originals[name][key])
                raw, = book.bodies
                require(observed["sources"] == ref["sources"] == [fresh.digest(raw)], "window sources")
                require(observed["postings"] == postings.describe(list(postings.statement(raw)))
                        and observed["manifest_sha256"] == fresh.digest(fresh.binary([book.ids,book.manifest])),
                        "changed ledger or manifest")
                if not proof:
                    require(observed["reason"] == ("unrepresentable_manifest" if ref["reason"] == "manifest"
                            else ref["reason"]), "incorrect reason for withholding")
                    old = baseline["routes"] if name == "trace" else baseline["open_readers"]["window"]
                    limit = old[key].get("unrepresented")
                    require(observed["original_limit"] == limit and (limit is not None) == (ref["reason"] == "manifest")
                            and set(observed["checks"]) == {"automatic_owner", "all_postings", "cold_postings",
                                "source_reopened", "refused",
                                "cold_refused", "stale_withdraw", "withdraw", "cold_empty", "duplicate_withdraw"},
                            "unverified refused manifest or lifecycle")
                    continue
                require(observed["currency"] == proof["currency"] and observed["kind"] == proof["kind"]
                        and observed["joint"] == proof["joint"] and observed["rows"] == 1+len(proof["targets"])
                        and observed["targets"] == [{k: item[k] for k in ("id", "bounds", "amount")}
                                                    for item in proof["targets"]], "wrong allocation")
                expected_draw = [t["id"] for t in proof["targets"]] if proof["kind"] == "destination" else []
                require(observed["selected"] == expected_draw, "unsupported drawing")
                require(observed["original_limit"] is None, "mistaken ledger coverage")
                expected = {"automatic_owner", "all_postings", "cold_postings", "whole_ledger",
                            "review", "graph", "cold", "repeat", "stale_withdraw", "withdraw",
                            "cold_empty", "duplicate_withdraw", "rollback", "stale", "scope_retired"}
                if observed["extended"]:
                    require(proof["kind"] == "range", "new unverified destination")
                require(key not in group["priority"] or observed["extended"], "missing priority adoption")
                require(set(observed["checks"]) == expected, "trace lifecycle")
            if module == "issuer":
                require(observed["sources"] == ref["sources"] and
                        observed["extension"] == (key in group["priority"]), "changed book")
                if name == "pair":
                    former = baseline["pair"][key]
                    require(observed["totals"] == former["amounts"]
                            and observed["remaining"] == former["remaining_amounts"]
                            and observed["rows"] == sum(bool(i) for i in former["links"])
                            and observed["reversed"] == ([[0, 2], [0, 3]] if key == "p04" else []),
                            "primary payment regression")
                else:
                    former = baseline["open_readers"]["issuer"][key]
                    require(not observed["reversed"] and observed["rows"] == len(former["postings"])
                            and (proof or observed["totals"] == former["amounts"]), "issuer regression")
                if proof:
                    require(observed["folds"] == [[proof["payer"], proof["receiver"]]]
                            and observed["other"] == sorted(item["position"] for item in proof["excluded"])
                            and observed["totals"] == [{"currency": proof["currency"], "amount": proof["total"]}]
                            and observed["rows"] == proof["positions"], "wrong issuer adoption")
                else:
                    require(not observed["folds"], "wrong fold")
                expected = {"cold", "stale_withdraw", "withdraw", "cold_remaining", "withdraw_all"}
                if observed["extension"]:
                    expected.update({"rollback", "stale", "rebuild", "complete_census"})
                require(set(observed["checks"]) == expected, "issuer lifecycle")
        summary[name] = dict(positions=len(answers), before=len(group["baseline"]),
                             cold=sum(r["status"] == "supported" for r in answers.values()),
                             withheld=len(group["withheld"]))
    return summary


if __name__ == "__main__":
    for part in sys.argv[1:] or PARTS:
        data = json.loads((HERE / (part + ".json")).read_bytes())
        print(json.dumps(validate(part, data), sort_keys=True))
