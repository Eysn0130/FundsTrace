"""Lock every actual financial readback and live inference observation before scoring."""
import json
import math
import re
import sys

from . import fresh, matrix, packet_audit, settlement
from .engine import require
from .freeze import HERE

OBSERVATIONS = HERE / "observations.json"
ROLES = ("d1-2b", "d3-nano")


def hash_ok(digest):
    return isinstance(digest, str) and re.fullmatch(r"[0-9a-f]{64}", digest) is not None


def question(packet):
    """Check the delivered, synthetic system-one body against the original product serializer."""
    from app.services import desktop_model_trial as trial
    text = packet["request_json"]
    require(type(text) is str and len(text) <= 65536 and not any(substr in text.lower() for substr in
            ("/workspace/", "file://", "authorization:", "bearer ", "api_key", "dsh_home", "review_key")),
            "unexpected content in synthetic packet")
    raw = text.encode("utf-8")
    require(fresh.digest(raw) == packet["request_sha256"] and len(raw) == packet["request_bytes"],
            "unbound system-one bytes")
    data = json.loads(text, object_pairs_hook=trial._distinct_keys)
    prompt = data["questions"]["choice"]
    options = prompt["criteria"]
    require(type(data["state"]) is str and data["state"] and type(prompt["instructions"]) is str
            and prompt["instructions"] and type(options) is dict and list(options) == packet["options"]
            and all(type(v) is str and v for v in options.values())
            and trial._first_packet(data["state"], prompt["instructions"], options) == raw, "native schema")


def response(packet, role, receipt):
    from app.services import desktop_model_trial as trial
    raw = receipt["response_json"]
    require(type(raw) is str and len(raw) <= 65536 and fresh.digest(raw.encode("utf-8")) == receipt["response_sha256"],
            "unbound native answer")
    body = json.loads(raw, object_pairs_hook=trial._distinct_keys)
    checked = trial._checked_response(role, body, frozenset(packet["options"]))
    require(body["usage"] == {k:receipt[k] for k in ("input_tokens","output_tokens") if k in receipt}
            and all(type(v) is int and v >= 0 for v in body["usage"].values())
            and checked.choice == receipt["choice"] and checked.confidence == receipt["confidence"],
            "reparsed answer differs")


def native(packet, measurement, arm):
    roles = ROLES[:1] if arm == "single" else ROLES
    same = packet["request_sha256"], packet["request_bytes"]
    require(measurement["arm"] == arm and same == (measurement["request_sha256"], measurement["request_bytes"])
            and hash_ok(same[0]) and type(same[1]) is int and same[1] > 0 and all(
                type(measurement[key]) in (float,int) and math.isfinite(measurement[key]) and measurement[key] >= 0
                for key in ("elapsed_s","lease_setup_s")), "different packet")
    posts = measurement["posts"]
    require(all(set(post) == {"sha256", "bytes", "sent_s", "path"} and hash_ok(post["sha256"])
                and post["bytes"] > 0 and post["path"] in ("/v1/systemone", "/v1/chat/completions", "/tokenize")
                for post in posts), "invalid delivery")
    first = [post for post in posts if post["path"] == "/v1/systemone"]
    require(all((post["sha256"], post["bytes"]) == same for post in first), "first material mismatch")
    require([p["sent_s"] for p in posts] == sorted(p["sent_s"] for p in posts)
            and all(0 <= p["sent_s"] <= measurement["elapsed_s"] + .01 for p in posts),
            "out of order delivery")
    if "failure" in measurement:
        partial = measurement["partial"]
        require(not measurement.get("first") and len(first) <= len(roles)
                and measurement["failure"] in ("ProviderError","TimeoutError","InterruptedError")
                and type(measurement["deadline_reached"]) is bool
                and sorted(partial) == measurement["completed_transports"]
                and set(partial) <= set(roles) and len(partial) <= len(first), "credited failure")
        for item in partial.values():
            require(set(item) <= {"request_sha256","request_bytes","input_tokens","output_tokens"}
                    and (item["request_sha256"],item["request_bytes"]) == same and item["output_tokens"] == 0,
                    "different partial request")
        return
    answers = measurement["first"]
    require(len(first) == len(roles) and set(answers) == set(roles), "incomplete native answers")
    for role in roles:
        item = answers[role]
        require(set(item) <= {"request_sha256", "request_bytes", "response_sha256", "choice", "confidence",
                              "input_tokens", "output_tokens", "response_json"}
                and same == (item["request_sha256"], item["request_bytes"])
                and item["choice"] in packet["options"] and item["output_tokens"] == 0
                and hash_ok(item["response_sha256"]), "inconsistent native result")
        response(packet, role, item)
        value = item["confidence"]
        require(value is None or (type(value) in (int, float) and math.isfinite(value) and 0 <= value <= 1),
                "confidence")
    if arm == "single":
        require(len(posts) == 1, "single arm made extra requests")
        return
    from app.services.decisions import gates
    from app.services.desktop_model_trial import Choice
    named = {tag: Choice(value["choice"], value["confidence"]) for tag, value in answers.items()}
    options = dict(threshold=packet["threshold"], abstain=(packet["abstain"],))
    check = gates.first_agreement(named, **options)
    require(fresh.binary(check._asdict()) == fresh.binary(measurement["first_gate"])
            and gates.reviewable(named, check, **options) is measurement["review_eligible"], "routing changed")
    review = measurement["review"]
    chats = sum(post["path"] == "/v1/chat/completions" for post in posts)
    require(all(type(review[key]) is bool for key in ("terminal_match","disclosed_after_blind","blind_delivered")),
            "invalid review flags")
    require(review["turns"] == chats and bool(chats) == review["blind_delivered"] and
            (not review["host_invocations"] or measurement["review_eligible"]), "wrong review path")
    require(len(review["host"]) == review["host_invocations"] <= 2 and
            0 <= review["forwarded_tool_reads"] <= review["attempted_tool_reads"], "tool progress")
    for host in review["host"]:
        require(set(host) <= {"payload","bytes","exit","stdout","timeout","sdk_and_http_ms"} and hash_ok(host["payload"])
                and host["bytes"] > 0 and ("stdout" not in host or hash_ok(host["stdout"])), "host fields")
    require("stopped" in measurement or not measurement["proof"]["assessed"], "unexpected model authority")
    if review["terminal_match"]:
        require(chats and hash_ok(review["native_response_sha256"])
                and review["stage"] == "terminal_matched" and review.get("blind") in packet["options"],
                "invalid terminal")
    require(review["disclosed_after_blind"] == (chats >= 2), "unexpected post-blind turn")
    if review["disclosed_after_blind"]:
        require(review["host_invocations"] == 2 and review["blind_delivered"]
                and review["host"][0].get("exit") == 0 and review["blind"] in packet["options"]
                and review.get("offered") and len(set(review["offered"])) == len(review["offered"]),
                "missing blind turn or scoped tools")
    if review["terminal_match"]:
        require(sorted(review["lent"]) == review.get("offered", [])
                and review["attempted_tool_reads"] == review["forwarded_tool_reads"] == review["tools_forwarded"],
                "unmatched tool read")
    for call in review.get("calls", []):
        require(set(call) == {"name", "refused", "result_sha256"} and call["name"] in review["lent"]
                and (call["refused"] or hash_ok(call["result_sha256"])), "unscoped result")
    require(not (measurement.get("review_gate") or {}).get("passed"), "unmeasured review accepted")


def check_model(item, sample):
    require(item["sources"] == sample.identity(), "wrong model source")
    if "unavailable" in item:
        require(set(item) == {"sources", "unavailable", "reason"}, "partially available position")
        return
    require(set(item) == {"sources", "request_bytes", "request_sha256", "abstain", "threshold", "targets",
                          "options", "single", "two", "presentation", "request_json"}, "unexpected public fields")
    question(item)
    packet_audit.check(item, sample)
    require(item["threshold"] == .75 and item["abstain"] in item["options"]
            and len(set(item["options"])) == len(item["options"])
            and set(item["targets"]) <= set(item["options"]), "invalid options")
    form = item["presentation"]
    require(hash_ok(form["full_request_sha256"]) and form["full_request_bytes"] > 0, "missing full material")
    coverage = form["coverage"]
    physical = sum(len(raw.decode().splitlines())-1 for raw in sample.bodies)
    require(coverage["rows"] == physical-int(sample.kind == "window") and all(
        coverage["columns"] == len(raw.decode().splitlines()[0].split(",")) for raw in sample.bodies),
        "source coverage")
    if sample.kind == "direction":
        shown = coverage["shown"]
        require(form["format"] == "native_preview" and form["full_request_sha256"] == item["request_sha256"]
                and shown and len(set(shown)) == len(shown) and all(2 <= n <= physical+1 for n in shown)
                and 3 in coverage["shown_columns"], "different preview")
    else:
        require(form["format"] == matrix.LAYOUT, "unregistered rendering")
    if sample.kind == "issuer":
        expected = physical-1
        require(coverage["rivals"] == expected, "missing rival")
        positions = [tuple(p) for p in item["targets"].values()]
        require(len(set(positions)) == len(positions) == expected, "excluded rival")
    elif sample.kind == "window":
        require(len([p for p in item["targets"].values() if type(p) is int]) == coverage["targets"] == len(sample.ids)-1,
                "excluded flow")
    for arm in ("single", "two"):
        native(item, item[arm], arm)


def arm_reference(model, arm):
    """A measurement locator only, without a proposal, evidence, grant or writable packet."""
    require(arm in fresh.ARMS, "unknown arm")
    if arm == "rules":
        return None
    if "unavailable" in model:
        return {"status":"no_live_question", "digest":fresh.digest(fresh.binary(model))}
    turn = model[arm]
    return dict(status="transport_failed" if turn.get("failure") else "measured",
                request=model["request_sha256"], digest=fresh.digest(fresh.binary(turn)))


def prior_rules(home, tasks):
    """Freeze the actual rules-first outcome for every input before starting any measurements."""
    results = fresh.read(home/"business-rules.json")
    require(set(results) == set(tasks) and all(
        item["sources"] == tasks[key].identity() and item["measurement"] is None and
        "cold_after_final_withdrawal" in item["checks"] and item["authority"] == "no_model_write_authority"
        for key,item in results.items()), "incomplete rules comparator")
    return dict(positions=len(results), rules_sha256=fresh.digest(fresh.binary(results)))


def from_run(home):
    from .compare import completed
    from .composition import RUNS
    samples = fresh.verify(home)
    design = fresh.read(home / "design.json")
    require(fresh.read(home/"before-inference.json") == prior_rules(home,samples), "changed baseline")
    observed = fresh.read(home / "observed.json")
    require(set(observed) == set(samples), "incomplete model observations")
    positions = {}
    for key, sample in samples.items():
        row = observed[key]
        require(row == fresh.read(home / f"native-{key}.json"), "changed native checkpoint")
        check_model(row, sample)
        from app.services import official_review_wire as wire
        if "two" in row:
            for number,host in enumerate(row["two"].get("review",{}).get("host",[])):
                budget = host.get("sdk_and_http_ms")
                limit = wire.DECISION_SECONDS if number else wire.REVIEW_SECONDS
                require(type(budget) is int and 0 < budget <= limit * 1000,
                        "missing native deadline binding")
        positions[key] = dict(model=row, business={})
    stores = set()
    for arm in fresh.ARMS:
        financial = fresh.read(home / f"business-{arm}.json")
        require(set(financial) == set(samples), "different denominator")
        for kind in fresh.POLICY:
            store = RUNS / fresh.read(home / f"store-{arm}-{kind}.json")["name"]
            require(store not in stores, "application store reused")
            stores.add(store)
            require(fresh.read(store / "cohort.json") == {"trial": home.name, "kind": kind, "arm": arm}
                    and completed(store) == {k:financial[k] for k,v in samples.items() if v.kind == kind},
                    "inconsistent lifecycle observations")
        for key, result in financial.items():
            require(result["sources"] == samples[key].identity()
                    and result["authority"] == "no_model_write_authority", "unauthorized writing")
            expected = arm_reference(positions[key]["model"],arm)
            require(result["measurement"] == expected, "different measurement and arm")
            status = result["answer"]["status"]
            require(status in ("withheld", "supported"), "unknown disposition")
            checks = result["checks"]
            require(checks.count("cold_after_final_withdrawal") == 1, "missing last cold read")
            if status == "supported":
                require("cold" in checks and "stale_withdraw" in checks and "withdraw" in checks,
                        "no independent lifecycle")
            positions[key]["business"][arm] = dict(
                status=status, measurement=expected, normalized_sha256=settlement.check(samples[key],result),
                checks=checks, answer=result["answer"], receipt=result["receipt"],
                actor="rule" if status == "supported" else None)
    return dict(build=design["build"], revision=design["revision"], positions=positions)


def main():
    local, = sys.argv[1:]
    result = from_run(fresh.folder(local))
    raw = fresh.binary(result)
    if OBSERVATIONS.exists():
        require(OBSERVATIONS.read_bytes() == raw, "immutable observation set differs")
    else:
        with OBSERVATIONS.open("xb") as stream:
            stream.write(raw)
    print("observations", len(result["positions"]), fresh.digest(raw))


if __name__ == "__main__":
    main()
