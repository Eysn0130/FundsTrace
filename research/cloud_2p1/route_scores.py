"""Compare the original window ledger, graph, joint amount and principal separately."""
from . import metrics, oracle, windows
from .holdout import money
from .verify import require

# The original oracle describes per-debit ranges. Project joint amounts independently
# by allocating the five marked cents, or for the large control, by conservation.
UNREPRESENTED = {"t08": "missing_manifest_member", "t15": "repeated_source_id"}
EXACT = {"t01", "t11", "t14"}
RANGES = {"t02", "t03"}


def closed_truth(key, window):
    shares = oracle.TRACE[key]
    if shares is None:
        return None
    credit, *debits = window.rows
    if key == "t14":
        require(window.opening == 0 and credit.amount == sum(d.amount for d in debits), "large ledger")
        joint = [credit.amount, credit.amount]
    else:
        possible = oracle.feasible(window.opening, credit.amount, [row.amount for row in debits])
        require(shares == [(d.peer, min(p[n] for p in possible), max(p[n] for p in possible))
                           for n, d in enumerate(debits)], "disagreed trace keys")
        joint = [min(map(sum, possible)), max(map(sum, possible))]
    return {"joint": joint,
            "targets": [{"id": d.id, "amount": money(d.amount), "min": money(lo), "max": money(hi)}
                        for d, (peer, lo, hi) in zip(debits, shares, strict=True)]}


def verify_principal(result, expected):
    if result["status"] != "ok":
        require(not result["targets"] and result["reasons"], "unexplained or spurious targets")
        return False
    require(result["condition_basis"] == "source_evidence" and result["real_world_attribution"] == "unknown"
            and result["ledger_count"] == 3, "wrong principal scope")
    targets = [{k: item[k] for k in ("id", "amount", "min", "max")} for item in result["targets"]]
    require(targets == expected, "principal identity or share")
    return True


def graph(row, source, expected):
    require(row["withdrawn"] and row["reopened"] and not row["unresolved"]
            and row["principal_revoked"], "missing physical debit or changed readback")
    links = row["ids"]
    require(len(links) == len(source.rows) and set(links.values()) == set(source.manifest)
            and all(type(i) is str and i.isascii() and i.isdecimal() for i in links), "source positions")
    anchor, *debits = source.manifest
    selected = row["selected"]
    require(len(selected) == len(set(selected)) and set(selected) <= set(debits)
            and sorted([anchor, *selected]) == sorted(links[k] for k in row["tracked"]), "wrong graph")
    result = row["principal"]
    require(result["currency"] == source.currency and result["condition_basis"] == "source_evidence",
            "foreign principal")
    require(all(line.currency == source.currency for line in source.rows if line.id in selected),
            "cross-currency selection")
    if row.get("status") == "proven":
        require(selected and row.get("proof", {}).get("grade"), "unsubstantiated selection")
    # A default calculation covers the recorded ledger, whose opening may be
    # inferred from a post balance. A missing external source still fails the
    # stricter closed-window question. No adoption is credited for such a row.
    if expected is None:
        if result["status"] == "ok":
            # In the additional inference controls the only coherent recorded
            # submodel starts at zero, with 5 cents in and 2 then 3 out.
            require(source.rows[0].amount == 5 and result["opening"] == "0.00"
                    and [r.amount for r in source.rows[1:]] == [2, 3]
                    and all(r.currency == source.currency for r in source.rows)
                    and all(r.post in (None, v) for r, v in zip(source.rows, (5, 3, 0), strict=True)),
                    "contradictory principal")
            verify_principal(result, closed_truth("t01", windows.BASE)["targets"])
        else:
            verify_principal(result, [])
        return False
    complete = verify_principal(result, expected["targets"])
    proof = row.get("proof", {})
    if proof.get("lower") is None:
        require(proof.get("upper") is None, "half interval")
        return False
    require([proof["lower"], proof["upper"]] == list(map(money, expected["joint"]))
            and proof["currency"] == source.currency, "wrong total attribution")
    precise = expected["joint"][0] == expected["joint"][1]
    require(proof["grade"] == ("balance_proven" if precise else "balance_partial") and
            proof["basis"] == ("balance_certain" if precise else "balance_range"),
            "partial attribution presented as certain")
    if complete:
        require(result["opening"] == money(source.opening), "wrong opening balance")
        for target in row["visible_shares"]:
            given = dict(target, id=links[target["id"]])
            require(given in expected["targets"], "visible share differs from full calculation")
    if row["status"] == "proven":
        require(selected == debits, "proof excludes a debit")
    return complete and row["status"] == "proven" and selected == debits


def adjudicate(observed):
    tasks = windows.sample()
    routes, proofs = observed["routes"], observed["trace"]
    joint = observed["journal"]["joint"]
    require(routes.keys() == proofs.keys() == oracle.TRACE.keys() == tasks.keys(), "window denominator")
    eligible = EXACT | RANGES
    app, trial, conditional_only, matches = [], [], [], []
    for key, source in tasks.items():
        row, proposal = routes[key], proofs[key]
        target = closed_truth(key, source)
        require(proposal["shares"] == ([list(s) for s in oracle.TRACE[key]] if target else None)
                and proposal["draw"] == (list(source.manifest[1:]) if key in EXACT else []),
                "improper trace or attribution "+key)
        if target:
            require(proposal["targets"] == list(source.manifest[1:]) and proposal["currency"] == source.currency
                    and joint[key]["cents"] == target["joint"], "changed targets or joint amount")
        else:
            require(key not in joint, "spurious attribution")
        if proposal["status"] in ("destination", "range"):
            require(proposal["status"] == ("destination" if key in EXACT else "range"), "wrong trace label")
            trial.append(key)
        if key in UNREPRESENTED:
            require(row == {"unrepresented": UNREPRESENTED[key]}, "substituted input "+key)
            continue
        satisfied = graph(row, source, target)
        if satisfied and key in eligible:
            app.append(key)
        elif row["principal"]["status"] == "ok":
            conditional_only.append(key)
        if row.get("proof", {}).get("grade") == "amount_match":
            require(row["proof"]["lower"] is row["proof"]["upper"] is None, "nonempty amount-only bound")
            matches.append(key)
    require(proofs["t10"]["status"] == "open_peer", "invented beneficiary")
    require({"t01", "t02", "t03"} <= set(app), "verified route lost")
    score = metrics.domain(oracle.TRACE, eligible, app, trial, app, UNREPRESENTED)
    score.update(exact_draws=sorted(EXACT), supported_ranges=sorted(RANGES),
                 recorded_model_only=conditional_only, amount_match_only=matches)
    return score
