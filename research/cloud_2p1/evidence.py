"""Build and independently rescore a compact, deterministic, synthetic-only receipt."""
from copy import deepcopy
from hashlib import sha256
import json
import re

from . import challenges, conditional, examples, holdout, metrics, open_scores, route_scores, runtime_facts, verify
from .verify import ROOT, require

PUBLISHED = ROOT / "evidence.json"


def encoded(value):
    return json.dumps(value, sort_keys=True, indent=2, ensure_ascii=False, allow_nan=False)+"\n"


def recompute(journal):
    """Recompute the original and decision hashes, without opening an application database."""
    from . import proof_replay, receipts
    bounds = {}
    for group, domain, tasks in proof_replay.decks():
        group_data = journal["groups"][group]
        sources, decisions = {}, {}
        for handle, task in tasks.items():
            body = receipts.source_text(domain, task)
            status, proof = receipts.resolve(domain, body)
            sources[handle] = sha256(body.encode()).hexdigest()
            decisions[handle] = proof_replay.fingerprint({"status": status, "proof": proof})
            require((handle in group_data["verified_ids"]) == (status == "verified"), "different decision")
            if group == "destination":
                proof_replay.trace_truth(group, handle, {**proof, "shares": (
                    None if proof["shares"] is None else list(map(list, proof["shares"])))}, task, None)
                if proof["joint"] is not None:
                    bounds[handle] = proof["joint"]
        require(group_data["originals_sha256"] == proof_replay.fingerprint(sources)
                and group_data["decisions_sha256"] == proof_replay.fingerprint(decisions),
                "changed proof digest "+group)
    require(journal["joint"] == bounds, "incomplete or changed joint witnesses")


def journal(value, scores):
    require(value["store"] == "synthetic SQLite only" and value["total"] == 127 and value["processes"] == 3,
            "proof store")
    groups = value["groups"]
    decks = {"unseen_direction": holdout.decks()[1], "unseen_issuer": challenges.issuer_deck()[1],
             "unseen_window": challenges.window_deck()[1]}
    original = {"direction": "import", "correspondence": "pair", "destination": "trace"}
    require(set(groups) == original.keys() | decks.keys(), "proof groups")
    for name, group in groups.items():
        if name in original:
            domain = scores[original[name]]
            size, positive = domain["positions"], domain["proof_only"]["candidate"]
        else:
            tasks = decks[name]
            size, positive = len(tasks), sorted(key for key in tasks if tasks[key])
        require(group["total"] == size and group["verified_ids"] == positive
                and group["verified"] == len(positive) == size-group["withheld"], "proof inventory "+name)
        for field in ("originals_sha256", "decisions_sha256"):
            require(re.fullmatch("[0-9a-f]{64}", group[field]), "proof digest")
    require(value["audit"] == {"verified": 53, "withheld": 74, "withdrawn": 127}, "revocations")
    recompute(value)


def review_schema(blind, submit):
    require(blind == {"json_schema": verify.choice_schema("trace")}, "blind choice leakage")
    require(submit["type"] == "object" and submit["additionalProperties"] is False
            and submit["required"] == ["answer", "confidence", "basis", "excluded"]
            and set(submit["properties"]) == set(submit["required"]), "review schema")
    spec = submit["properties"]
    slots = {"type": "array", "items": {"type": "string", "enum":
             ["R0", "R1", "R2", "R0C15", "R1C15", "R2C15"]}, "minItems": 1}
    exclusions = spec["excluded"]["items"]
    fields = exclusions["properties"]
    require(spec["answer"] == {"type": "string", "enum": verify.ORDERS["trace"]}
            and spec["confidence"] == {"type": "number", "minimum": 0, "maximum": 1}
            and spec["basis"] == slots and spec["excluded"]["type"] == "array"
            and exclusions["type"] == "object" and exclusions["additionalProperties"] is False
            and exclusions["required"] == ["rival", "why", "refs"] and set(fields) == set(exclusions["required"])
            and fields["refs"] == slots and fields["rival"] == {"type": "string", "enum": [
                "row:R1", "row:R2", "opening:balance"]}
            and fields["why"] == {"type": "string", "enum": [
                "amount_differs", "currency_differs", "account_differs", "time_outside", "order_after",
                "balance_mismatch", "balance_sufficient", "serial_differs", "already_two", "other_ledger",
                "window_outside_scan", "reference_shared", "no_other_side", "values_unfit"]},
            "review basis or rivals")


def protocols(result):
    require(result["native"] == {"path": "/v1/systemone", "keys": ["state", "questions"],
            "questions": ["choice"], "fields": ["type", "instructions", "criteria"],
            "criteria_order": verify.ORDERS, "endpoints": ["d1-2b", "d3-nano"]}, "native protocol")
    probes = result["protocol_probes"]
    require(set(probes) == {"pair", "trace"}, "protocol controls")
    for domain, choice in (("pair", "R2"), ("trace", "R1")):
        reasons = {"conflict": "first_disagree", "reversed": "first_disagree", "weak": "confidence_below_gate",
                   "agreement": None, "abstain": "first_abstained"}
        gates = {name: {"passed": why is None, "choice": choice if why is None else None, "reason": why}
                 for name, why in reasons.items()}
        require(probes[domain]["gates"] == gates and re.fullmatch("[0-9a-f]{64}", probes[domain]["request"]),
                "first votes")
    review_schema(result["blind_schema"], result["submit_schema"])
    cli = result["cli"]
    require(cli.keys() == verify.REVIEW_CASES.keys(), "scripted review inventory")
    turns = cli["refute_both"]["request_sha256"]
    for name, row in cli.items():
        proposal, cites, reason = verify.REVIEW_CASES[name]
        calls = ["submit_verdict"] if name == "no_read" else ["read_window", "submit_verdict"]
        require(row["stage"] == "terminal_matched" and row["version"] == result["runtime"]["dsh"]["package"]
                and row["adopted"] is False and row["blind"] == "RANGE" and row["proposal"] == proposal
                and row["cited"] == cites and row["original_reaches_followup"] is (name != "no_read")
                and all(row[k] is True for k in ("terminal", "both_disclosed", "procedure_delivered",
                                                "blind_isolated", "scripted"))
                and row["native_request_sha256"] == probes["trace"]["request"]
                and row["first_gate"] == probes["trace"]["gates"]["conflict"]
                and row["review_gate"] == {"reason": reason, "choice": None, "passed": False},
                "scripted disposition "+name)
        require(row["tools"] == ["mcp__fundstrace__read_window", "mcp__fundstrace__submit_verdict"]
                and row["calls"] == calls and row["mcp"]["tools/call"] == len(calls)
                and row["request_sha256"] == turns[:len(calls)+1]
                and len(row["request_bytes"]) == len(row["request_sha256"]) == len(calls)+1
                and all(type(n) is int and n > 0 for n in row["request_bytes"]), "review sequence "+name)


def linked(result):
    runtime = result["runtime"]
    require(result["base"] == runtime["base"] == runtime_facts.BASE
            and runtime["recovered"] == runtime_facts.RECOVERED
            and result["synthetic_only"] is True and result["model_accuracy"] is None
            and result["model_adoptions"] == 0 and not runtime["models"]["inference"]
            and runtime["models"]["calibrated_units"] == 0
            and all(runtime["models"][k] is False for k in ("pair_card", "pair_group", "trace_route")),
            "unsupported model claim")
    require(runtime["inputs"] == runtime_facts.original_repository(), "application inputs")
    require(runtime["models"]["first"] == result["native"]["endpoints"]
            and runtime["models"]["providers"] == "scripted loopback" and runtime["models"]["inference"] is False
            and runtime["models"]["first_vote_threshold"] == .75 and runtime["dsh"]["packaged_platform"] is False,
            "unverified platform or endpoints")
    protocols(result)
    require(result["twins"] == {"inputs": 24, "baseline": 0, "candidate": 12, "sample_distinct": 12,
                                "full_distinct": 24}, "changed independent controls")
    runs = result["registered"]
    require(verify.registered(runs["import"], runs["pair"], runs["trace"], runs["invalid_status"]) == runs,
            "delivery evidence")
    restart = result["restart"]
    cases = restart["cases"]
    require(restart["processes"] == 3 and restart["foreign_denied"] and set(cases) ==
            {"i01", "i02", "i03", "confirmed", "mixed", "exact"}, "process coverage")
    for item in cases.values():
        require(item["reopened"] and item["withdrawn"] and item["clear_after_restart"], "restart incomplete")
    for name in ("i01", "i02", "i03"):
        reg = result["columns"][name]
        cold = cases[name]
        require(cold["digest"] == reg["sha256"] and cold["path"] == "default_mapping"
                and len(cold["rows"]) == reg["accepted"]
                and cold["missing_direction"] == ([2] if name == "i01" else [2, 3]), "import replay "+name)
        amounts = [{"currency": "CNY", "amount": "1.05"}]
        if name != "i01":
            amounts.append({"currency": "USD", "amount": "6.21"})
        require(cold["amounts"] == amounts and set(cold["rows"]) ==
                (set("34") if name == "i01" else set("4567")), "default retained positions")
        if name != "i01":
            require(reg["sha256"] == runs["import"][name]["source_sha256"]
                    and result["import"][name]["sample"] == runs["import"][name]["native_sha256"],
                    "source changed between preview and investigation")
    manual = result["manual"]
    require(manual["basis"] == "synthetic_manual_mapping" and manual["accepted"] == [4, 6]
            and manual["amounts"] == [{"currency": "CNY", "amount": "1.06"}, {"currency": "USD", "amount": "12.46"}]
            and len(set(manual["ids"])) == 6 and manual["stale_denied"] and manual["reopened"]
            and manual["withdrawn"], "manual grant")
    require(cases["confirmed"]["path"] == "manual_confirmation"
            and cases["confirmed"]["amounts"] == result["manual"]["amounts"]
            and cases["confirmed"]["digest"] == cases["i02"]["digest"] and
            set(cases["confirmed"]["rows"]) == set("234567") and not cases["confirmed"]["missing_direction"],
            "manual readback")
    for name in ("exact", "mixed"):
        route = result["live_trace"][name]
        require(cases[name]["route"] == route["proof"] and cases[name]["digest"] == route["original"]
                and len(cases[name]["selected"]) == (2 if name == "exact" else 0), "cold route")
    require(runs["trace"]["source_sha256"] == cases["mixed"]["digest"], "wrong route source")
    require(set(result["context"]) == {"tail_marker", "protected_owner", "currency"}, "coverage controls")
    for key, item in result["context"].items():
        a, b = item["intact"], item["changed"]
        require(item["real_preview"] and a["sample"] == b["sample"] and a["source"] != b["source"]
                and ((a["complete"] == b["complete"]) == (key == "protected_owner"))
                and a["candidate"] == "direction" and b["candidate"] is None, "context collision "+key)
    tail = result["context"]["tail_marker"]
    for side, name in (("intact", "i02"), ("changed", "i03")):
        require(tail[side]["source"] == cases[name]["digest"] and
                all(tail[side][k] == result["import"][name][k] for k in ("sample", "complete")), "changed twin")


def combined(cases):
    require(set(cases) == {"local", "empty", "issuer"}, "combined controls")
    digests = [digest for case in cases.values() for digest in case["inputs"]]
    require(len(set(digests)) == len(digests) == 6 and all(re.fullmatch("[0-9a-f]{64}", h) for h in digests)
            and all(len(case["inputs"]) == 2 for case in cases.values()), "combined source drift")
    for name, item in cases.items():
        scoped = name == "issuer"
        require(item["observations"] == 5 and item["folds"] == int(scoped) and item["reopened"]
                and item["withdrawn"] and item["old_revision_denied"], "combined receipt")
        require(item["booked"] == [{"currency": "CNY", "amount": "1.10" if scoped else "1.15"}]
                and item["remaining"] == [{"currency": "CNY", "amount": "1.10"}]
                and len(set(item["retained"])) == 4 and item["anchor"] in item["retained"]
                and item["opposite"] not in item["retained"], "combined funds")
        targets = item["targets"]
        endpoints = [item["anchor"], *targets]
        require(len(targets) == 2 and len(set(endpoints)) == 3 and set(endpoints) <= set(item["retained"])
                and len(item["retained"]) == 4 and item["opposite"] not in endpoints
                and item["before"] == ("proven" if scoped else "pending") and item["after"] == "proven"
                and item["picked"] == (targets if scoped else []), "wrong initial adoption")
        for entries, expected in ((item["identity"], [*endpoints, item["opposite"]]),
                                  (item["retained_identity"], endpoints)):
            require(sorted(e["id"] for e in entries) == sorted(expected)
                    and all(e["typed"] is (name != "local") and e["unsettled"] is (name != "local")
                            for e in entries), "combined party binding")
        shares = item["source_shares"]
        require(item["prior_shares"] == shares, "changed independent principal")
        if name == "local":
            require(shares["status"] == "ok" and not shares["reasons"] and shares["targets"] ==
                    [[targets[0], "0.02", "0.02"], [targets[1], "0.03", "0.03"]], "original shares")
        else:
            require(shares == {"status": "unknown", "reasons": ["account_ledger_identity_unknown"], "targets": []}
                    and any(entry["unsettled"] for entry in item["identity"]), "unverified holder")


# Generated before the full run from the repository CSV constructors.
# test_source_inventory rebuilds both inputs without any measured result.
# Other source digests are recomputed directly in metrics and open_scores.
def source_inventory(result):
    """Bind each represented original, including carrier order and control variants."""
    inputs = {
        "routes": {k: v["sha256"] for k, v in result["routes"].items() if "sha256" in v},
        "variant": result["declared_balance"]["variant"],
        "books": {k: v["inputs"] for k, v in result["cross_books"].items()},
        "live": {k: v["original"] for k, v in result["live_trace"].items()},
        "context": {k: [v["intact"]["source"], v["changed"]["source"]] for k, v in result["context"].items()},
    }
    require(verify.digest(encoded(inputs)) == "6b44c54eaa507f2798b4c6c892ba36fefb09ec8d8b7cb9ce73615580112d8f75",
            "primary source inventory")


def window_inventory(rows):
    inputs = {k: v["sha256"] for k, v in rows.items() if "sha256" in v}
    require(verify.digest(encoded(inputs)) == "b4894074ce27eaf7c22850d5620200c959ea23c17f707e1bcc1a79028db81d26",
            "three-debit source inventory")


def primary(result):
    source_inventory(result)
    linked(result)
    combined(result["cross_books"])
    negative = result["declared_balance"]
    original = result["routes"]["t06"]
    require(negative["changed"] == "R1C9" and negative["original"] == original["sha256"] != negative["variant"]
            and negative["reopened"] and negative["withdrawn"] and negative["principal"] == original["principal"],
            "changed balance comparison")
    from . import chronology, windows
    for key, source in windows.sample().items():
        if key not in route_scores.UNREPRESENTED:
            expected = {r.id: chronology.original(r.clock)["precision"] for r in source.rows}
            entry = result["routes"][key]
            require(entry["precision"] == expected, "missing clock precision "+key)
            if key in route_scores.EXACT | route_scores.RANGES:
                require(entry["trace_pending"] is False and
                        [entry["ids"][i] for i in entry["row_ids"]] == entry["selected"],
                        "unresolved original route "+key)
    scores = {"import": metrics.direction(result), "pair": metrics.correspondence(result),
              "trace": route_scores.adjudicate(result)}
    journal(result["journal"], scores)
    return scores


def score(result):
    scores = primary(result)
    require(result["open_readers"].keys() == open_scores.STUDIES.keys(), "additional reader groups")
    window_inventory(result["open_readers"]["window"])
    extra = scores["additional_controls"] = {}
    for group, records in result["open_readers"].items():
        measured = extra[group] = open_scores.evaluate(group, records)
        saved = result["journal"]["groups"]["unseen_"+group]
        require(measured["positions"] == saved["total"] and measured["proof_only"] == saved["verified_ids"],
                "research proof and registration comparison drift")
    return scores


def translate(value, *, export):
    """Use physical positions for synthetic owners and exact strings for public money."""
    result = deepcopy(value)
    for name, original in examples.statements().items():
        for book in result["import"][name]["proof"].get("books", []):
            n = book["rows"][0]
            if export:
                require(book.pop("account") == original.rows[n-2][4], "owner substitution")
                book["owner_cell"] = f"R{n}C5"
            else:
                require(book.pop("owner_cell") == f"R{n}C5", "owner cell")
                book["account"] = original.rows[n-2][4]
    for row in result["trace"].values():
        if row["shares"] is not None:
            convert = holdout.money if export else conditional.units
            row["shares"] = [[peer, convert(lo), convert(hi)] for peer, lo, hi in row["shares"]]
    for row in result["journal"]["joint"].values():
        convert = str if export else int
        row["cents"] = list(map(convert, row["cents"]))
        row["witnesses"] = [list(map(convert, vector)) for vector in row["witnesses"]]
    return result


def pack(result):
    scores = score(result)
    public = translate(result, export=True)
    require(translate(public, export=False) == result, "lossy public receipt")
    data = {"format": "fundstrace-cloud-2p1-v1", "scores": scores, "evidence": public}
    return {**data, "sha256": sha256(encoded(data).encode()).hexdigest()}


def audit(value):
    """Static consistency check only. A fresh verification independently executes the routes."""
    content = {k: v for k, v in value.items() if k != "sha256"}
    require(value["sha256"] == sha256(encoded(content).encode()).hexdigest(), "receipt digest")
    result = translate(value["evidence"], export=False)
    require(result["runtime"]["research_py_sha256"] == runtime_facts.experiment_id(), "source revision")
    require(pack(result) == value, "published score differs")
    return value["scores"]


if __name__ == "__main__":
    raw = PUBLISHED.read_text()
    data = json.loads(raw, object_pairs_hook=verify.unique_keys)
    require(raw == encoded(data), "noncanonical receipt")
    print(encoded(audit(data)), end="")
