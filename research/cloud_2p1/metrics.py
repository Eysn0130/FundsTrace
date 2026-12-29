"""Score at the frozen original question, never at the number of answers or rows.

Positive controls ask for a supported mapping, an actual fold, or a full
identity-bound interval. A correct refusal earns no completion credit.
"""
from hashlib import sha256

from . import books, examples, oracle, synthetic
from .verify import require


def domain(key, eligible, baseline, proofs, application, untested=()):
    """Reasons here describe the open fixtures under their declared contracts."""
    all_ids = set(key)
    eligible, baseline, proofs, application, untested = map(set, (eligible, baseline, proofs, application, untested))
    require(application <= baseline <= eligible <= all_ids, "incorrect baseline")
    require(proofs == eligible and untested <= all_ids - eligible, "missing or incorrect proof")
    unfinished = dict(improvable=sorted(eligible - application),
                      indeterminate=sorted(all_ids - eligible - untested), untested=sorted(untested))
    require(len(application)+sum(map(len, unfinished.values())) == len(key), "lost decision")
    return {"positions": len(key), "eligible_positive": sorted(eligible),
            "application_rules": {"verified": len(application), "ids": sorted(application), "open": unfinished},
            "proof_only": {"baseline": sorted(baseline), "candidate": sorted(proofs),
                           "additional": sorted(proofs-baseline), "lost": sorted(baseline-proofs)},
            "scripted_formal_adoptions": 0, "real_single": None, "real_2p1": None,
            "real_model_exclusive_rate": None}


def direction(observed):
    registered, trials = observed["columns"], observed["import"]
    require(registered.keys() == trials.keys() == oracle.IMPORT.keys(), "direction denominator")
    eligible, baseline, proofs, accepted = [], [], [], []
    for name, source in examples.statements().items():
        item = registered[name]
        row = trials[name]
        size = len(source.rows)
        require(item["sha256"] == sha256(synthetic.statement_bytes(source)).hexdigest()
                and item["physical_rows"] == size == sum(item["journal"].values())
                and item["accepted"] == item["journal"].get("transaction_valid", 0)
                and item["c3_tasks"] == 1 and item["admission"] == "confirm_required", "column scope "+name)
        supported = oracle.IMPORT[name]
        require(row["proof"]["choice"] == item["candidate"] == supported and
                row["proof"]["rows"] == item["row_witnesses"] == (list(range(2, size+2)) if supported else []),
                "wrong mapping or incomplete witness "+name)
        if supported:
            eligible.append(name)
            require(row["proof"]["column"] == 3, "wrong physical column")
            spans = row["proof"]["books"]
            require(sorted(n for book in spans for n in book["rows"]) == item["row_witnesses"]
                    and all((book["account"], book["currency"]) == source.rows[n-2][4:6]
                            for book in spans for n in book["rows"]), "wrong ledger membership")
        if item["candidate"]:
            proofs.append(name)
        if item["direction_mapped"]:
            accepted.append(name)
        if item["baseline"] == "balance_sign_agreement":
            baseline.append(name)
        require(row["baseline"] == ("direction" if name in baseline else None), "baseline differs")
    require(not accepted and baseline == ["i01"] and registered["i03"]["reason"] == "direction_balance_conflict",
            "reassess registered import baseline")
    score = domain(oracle.IMPORT, eligible, baseline, proofs, accepted)
    score["preview_only"] = {"rows": sum(i["physical_rows"] for i in registered.values()),
                             "valid": sum(i["accepted"] for i in registered.values())}
    require(score["preview_only"] == {"rows": 69, "valid": 37}, "preview changed")
    return score


def correspondence(observed):
    paired = observed["pair"]
    require(paired.keys() == oracle.PAIR.keys(), "payment denominator")
    eligible, rules, proofs, all_flows, survivors = [], [], [], [], []
    for name, files in books.pairs().items():
        row = paired[name]
        count, positions, sums = oracle.PAIR[name]
        links = row["links"]
        require(row["cold"] and not row["issues"] and row["batches"] == len(files)
                and row["sources"] == [sha256(books.csv(f)).hexdigest() for f in files], "payment source "+name)
        require(count == len(links) and [n for n, v in enumerate(links) if v is None]
                == ([0, 1] if name == "p04" else []), "payment lost or added "+name)
        require(row["precision"] == (["date"]*2 if name in ("p05", "p06") else
                ["time"]*sum(i is not None for i in links)), "changed calendar precision")
        require(row["amounts"] == [{"currency": k, "amount": v} for k, v in sums.items()]
                and row["projected"] == row["folds"] == [list(p) for p in positions], "payment identity "+name)
        require(row["remaining"] == sorted(links[len(files[0]):])
                and row["remaining_amounts"] == ([] if len(files) == 1 else [
                    {"currency": files[1][0].currency, "amount": "24.68" if name == "p02" else "12.34"}]),
                "withdrawal effect "+name)
        all_flows.extend(v for v in links if v is not None)
        survivors.extend(row["remaining"])
        if positions:
            eligible.append(name)
        if row["folds"]:
            rules.append(name)
        if row["projected"]:
            proofs.append(name)
    require(len(all_flows) == len(set(all_flows)) == 26 and
            all(type(t) is str and t.isascii() and t.isdecimal() for t in all_flows), "flow identity")
    score = domain(oracle.PAIR, eligible, rules, proofs, rules)
    score["inventory"] = {"observations": sum(len(r["links"]) for r in paired.values()),
                          "batches": sum(r["batches"] for r in paired.values()),
                          "flows": len(all_flows), "retained": len(survivors)}
    require(score["inventory"] == {"observations": 28, "batches": 22, "flows": 26, "retained": 11},
            "payment totals")
    return score
