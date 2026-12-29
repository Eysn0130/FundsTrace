"""Separate registered-reader scores for open generated controls.

Do not condition the denominator on which carrier the application accepted.
Closed-issuer corroboration, a registered fold, and ledger share bounds are
different outcomes. The synthetic trial has no production write privilege.
"""
from collections import Counter
from hashlib import sha256
import re

from . import books, challenges, conditional, holdout, oracle, synthetic
from .holdout import money
from .verify import require


def direction(source, expected, row):
    from . import mapping
    positions = list(range(2, 12)) if expected else []
    require(len(source.rows) == row["physical_rows"] == sum(row["journal"].values()) == 10
            and row["sha256"] == sha256(synthetic.statement_bytes(source)).hexdigest()
            and row["accepted"] == row["journal"].get("transaction_valid", 0)
            and row["c3_tasks"] == 1 and not row["direction_mapped"]
            and row["admission"] == "confirm_required", "direction position or unexpected adoption")
    require(row["journal"] == {"transaction_valid": 8, "missing_direction": 2}
            and row["reason"] == ("proof_not_available" if expected else "direction_balance_conflict"),
            "registered direction evidence changed")
    require(mapping.baseline(source) is None and row["baseline"] == "none"
            and row["candidate"] == mapping.verify(source)["choice"] == expected
            and row["row_witnesses"] == positions, "open direction truth")
    return "confirmation_required" if expected else "marker_conflict"


def observed_totals(entries):
    grouped = Counter()
    for entry in entries:
        require(entry["currency"] and type(entry["currency"]) is str, "unclassified currency")
        grouped[entry["currency"]] += conditional.units(entry["amount"])
    return [{"currency": key, "amount": money(grouped[key])} for key in sorted(grouped)]


def issuer(files, expected, row):
    from . import pairing
    obs = row["postings"]
    links = [entry["id"] for entry in obs]
    require(row["withdrawn"] and row["reopened"] and len(set(links)) == len(links) == 3
            and all(type(i) is str and i.isascii() and i.isdecimal() for i in links)
            and row["sources"] == [sha256(books.csv(f)).hexdigest() for f in files], "issuer inventory")
    positions = [(m, n, posting) for m, file in enumerate(files) for n, posting in enumerate(file, 2)]
    credits = []
    for entry, (member, physical, posting) in zip(obs, positions, strict=True):
        require((entry["member"], entry["physical"], entry["amount"]) == (member, physical, posting.amount)
                and (entry["currency"] == posting.currency or not posting.currency), "unlinked posting")
        if posting.flag == "贷":
            credits.append(entry)
    require(len(credits) == 2 and row["surviving"] == sorted(e["id"] for e in credits)
            and row["after"] == observed_totals(credits), "credit lost after withdrawal")
    matched = [(i, links.index(e["peer"])) for i, e in enumerate(obs) if e["role"] == "kept"]
    require(len(matched) <= 1, "reused debit")
    roles = {}
    if matched:
        left, right = matched[0]
        require(left != right and positions[left][2].flag == "借" and positions[right][2].flag == "贷",
                "roles do not identify opposing postings")
        roles = {left: ("kept", links[right]), right: ("folded", links[left])}
    require(all((e["role"], e["peer"]) == roles.get(i, (None, None)) for i, e in enumerate(obs))
            and row["amounts"] == observed_totals([e for e in obs if e["role"] != "folded"]), "wrong mirror total")
    decision = pairing.check(files)
    require(len(decision["scope"]) == len(obs), "incomplete issuer scope")
    if not expected:
        require(not decision["pairs"] and not decision.get("exclusions"), "proof accepted a damaged source")
        if matched:
            # A pair on a damaged control is always separately disclosed.
            # The change never moves the original issuer's event to another slot.
            a, b = (positions[i][2] for i in matched[0])
            require(a.ref and a.ref == b.ref and a.serial == b.serial and
                    obs[matched[0][0]]["currency"] == obs[matched[0][1]]["currency"],
                    "incorrect application fold or currency")
            return "fold_on_damaged_input"
        return "damaged_withheld"
    pair = expected["positions"]
    member, line = expected["excluded"]
    require(decision["pairs"] == [pair] and decision["exclusions"] ==
            [{"member": member, "row": line, "column": 12, "basis": "distinct_issuer_event"}]
            and pairing.project(files, [pair]) == expected["totals"], "wrong issuer event or exclusion")
    if not matched:
        return "intact_unfolded"
    require(tuple(sorted(matched[0])) == pair and
            row["amounts"] == [{"currency": k, "amount": v} for k, v in expected["totals"].items()],
            "wrong application fold")
    return "complete"


def stored_route(row, source, expected, individual):
    """A completed mixed route is a committed rule range with no remaining graph question."""
    draw = expected["draw"]
    route = "destination" if draw else "range"
    require(row.get("revalidated") is True and row.get("actor") == "rule"
            and row.get("trace_pending") is False and row.get("kind") == route
            and row.get("settled_range") is (not draw)
            and row["status"] == ("proven" if draw else "pending") and row["selected"] == draw,
            "unsettled rule route or premature draw")
    by_source = {v: k for k, v in row["ids"].items()}
    ids = [by_source[key] for key in source.manifest[1:]]
    require(row["row_ids"] == ids and row["allocations"] == [
        {"flow_id": ident, "source_row": n, "lower": bounds["min"], "upper": bounds["max"]}
        for n, (ident, bounds) in enumerate(zip(ids, individual, strict=True), 4)],
        "missing or redirected physical allocation")
    lo, hi = expected["joint"]
    grade = "balance_proven" if draw else "balance_partial" if lo else "balance_range"
    require(row["proof"] == dict(grade=grade, basis="balance_certain" if draw else "balance_range",
                                 lower=money(lo), upper=money(hi), currency=source.currency),
            "wrong settled interval")
    return "complete" if row["principal"]["status"] == "ok" else "no_unit_bounds"


def interval(source, expected, row):
    from . import joint, tracing
    trial = tracing.trace(source)
    if not expected:
        require(trial == {"shares": None, "draw": [], "status": "coverage"}
                and row == {"unrepresented": "missing_manifest_member"}, "unannounced withdrawal")
        return "missing_manifest_member"
    debits = source.rows[1:]
    targets = list(source.manifest[1:])
    require(len(debits) == 3 and trial["targets"] == targets and trial["draw"] == expected["draw"]
            and trial["shares"] == expected["shares"] and joint.bound(source, trial)["cents"] == expected["joint"],
            "altered three-debit decision")
    selected, links = row["selected"], row["ids"]
    require(row["withdrawn"] and row["reopened"] and not row["unresolved"] and row["principal_revoked"]
            and re.fullmatch("[0-9a-f]{64}", row["sha256"]) and len(links) == len(source.manifest)
            and set(links.values()) == set(source.manifest)
            and row["alias_order"] == sorted(r.peer for r in debits)
            and row["precision"] == {i: "time" for i in source.manifest}, "open trace inventory")
    require(set(selected) <= set(targets) and len(selected) == len(set(selected))
            and sorted([source.manifest[0], *selected]) == sorted(links[k] for k in row["tracked"]),
            "omitted or repeated graph selection")
    expected_rows = [{"id": d.id, "amount": money(d.amount), "min": money(lo), "max": money(hi)}
                     for d, (_, lo, hi) in zip(debits, expected["shares"], strict=True)]
    principal = row["principal"]
    require(principal["condition_basis"] == "source_evidence" and principal["currency"] == source.currency,
            "different ledger basis")
    if principal["status"] == "ok":
        require(principal["real_world_attribution"] == "unknown" and principal["ledger_count"] == 4
                and principal["opening"] == money(source.opening)
                and [{k: t[k] for k in ("id", "amount", "min", "max")} for t in principal["targets"]]
                == expected_rows, "inexact conditional shares")
        for item in row["visible_shares"]:
            require(dict(item, id=links[item["id"]]) in expected_rows, "changed displayed shares")
    else:
        require(principal["reasons"] and not principal["targets"], "unexplained principal")
    if row.get("kind") or row.get("actor"):
        return stored_route(row, source, expected, expected_rows)
    claim = row.get("proof", {})
    if claim.get("lower") is None:
        require(claim.get("upper") is None, "incomplete bound")
        return "no_joint_bound"
    require(row["status"] == "proven" and selected and claim["currency"] == source.currency,
            "unsupported graph bound")
    # Compute the joint extrema for exactly the graph's selection while
    # considering every omitted debit, independently of the app solver.
    allocations = oracle.feasible(source.opening, source.rows[0].amount, [d.amount for d in debits])
    indices = [targets.index(i) for i in selected]
    possible = [sum(a[i] for i in indices) for a in allocations]
    lo, hi = min(possible), max(possible)
    total = sum(debits[i].amount for i in indices)
    grade = "balance_proven" if lo == hi == total else "balance_partial" if lo else "amount_match"
    require([claim["lower"], claim["upper"]] == [money(lo), money(hi)] and claim["grade"] == grade,
            "wrong selected bound or certainty")
    if set(selected) != set(targets):
        return "subset_only"
    require(row.get("trace_pending") is False and [links[i] for i in row["row_ids"]] == selected
            and [lo, hi] == expected["joint"], "wrong three-debit joint bound or outstanding question")
    return "complete" if principal["status"] == "ok" else "no_unit_bounds"


STUDIES = {"direction": (holdout.decks, direction, 24, 12),
           "issuer": (challenges.issuer_deck, issuer, 32, 16),
           "window": (challenges.window_deck, interval, 32, 16)}


def evaluate(group, data):
    generator, inspect, size, positives = STUDIES[group]
    tasks, labels = generator()
    require(data.keys() == labels.keys() == tasks.keys() and len(tasks) == size
            and sum(bool(label) for label in labels.values()) == positives, "open control denominator")
    dispositions = {}
    for key, task in tasks.items():
        try:
            status = inspect(task, labels[key], data[key])
        except ValueError as error:
            raise ValueError(f"{group}/{key} {error}") from error
        require(status != "complete" or labels[key], "unfounded completion")
        dispositions.setdefault(status, []).append(key)
    positive_ids = sorted(k for k in labels if labels[k])
    verified = sorted(dispositions.get("complete", []))
    result = {"positions": size, "application_complete": verified, "dispositions": dispositions,
              "proof_only": positive_ids, "additional_proof": sorted(set(positive_ids)-set(verified)),
              "formal_model_adoptions": 0, "real_2p1": None}
    if group == "direction":
        result["preview"] = {"physical": sum(e["physical_rows"] for e in data.values()),
                             "valid": sum(e["accepted"] for e in data.values())}
    if group == "issuer":
        result["observations"] = sum(len(e["postings"]) for e in data.values())
        result["retained"] = sum(len(e["surviving"]) for e in data.values())
    return result
