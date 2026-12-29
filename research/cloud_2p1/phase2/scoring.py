"""Predeclared scoring. Never invoke disclosure before publishing the complete observation set."""
from argparse import ArgumentParser
from collections import Counter
from hashlib import sha256
import json
import subprocess

from . import fresh, holdbacks, seal, settlement
from .engine import require
from .freeze import HERE

REVEAL = HERE / "reveal.json"
RESULTS = HERE / "comparison.json"


def expected(sample, model, truth):
    """Find the exact answer for proposal diagnostics only. A vote never has financial authority."""
    if "unavailable" in model:
        return
    if truth["status"] == "withheld":
        return model["abstain"]
    target = (truth["column"] if sample.kind == "direction" else
              truth["receiver"] if sample.kind == "issuer" else truth["kind"])
    if sample.kind == "window" and target == "destination" and len(sample.ids) == 2:
        only, = truth["targets"]
        require(only["bounds"] == [only["amount"]]*2, "single choice cannot represent a partial share")
        target = 4
    match, = [code for code, place in model["targets"].items() if place == target]
    return match


def _add(counter, choice, needed, abstain, supported):
    if choice is None:
        return
    counter["received"] += 1
    if choice == abstain:
        counter["abstained"] += 1
    if supported:
        counter["on_supported"] += 1
        counter["exact_on_supported"] += int(choice == needed)
    elif choice != abstain:
        counter["proposed_on_withheld"] += 1
    else:
        counter["abstained_on_withheld"] += 1


def group(keys, observations, questions, truth):
    correct = {arm:Counter() for arm in fresh.ARMS}
    roles = ["single", *seal.ROLES, "agreement_over_threshold", "blind", "investigation"]
    proposals = {r:Counter() for r in roles}
    events, issues = Counter(), {}
    for token in keys:
        sample = questions[token]
        target = truth[token]
        supported = target["status"] == "supported"
        wanted = target if supported else {"status":"withheld"}
        check = fresh.digest(fresh.binary(wanted))
        data = observations[token]
        model = data["model"]
        seal.check_model(model, sample)
        require(set(data["business"]) == set(fresh.ARMS), "missing arm")
        for arm, outcome in data["business"].items():
            require(outcome["measurement"] == seal.arm_reference(model,arm), "mismatched measurement")
            require(settlement.check(sample, outcome) == outcome["normalized_sha256"]
                    and outcome["answer"]["status"] == outcome["status"], "unconfirmed readback")
            task = correct[arm]
            task["positions"] += 1
            task["supported"] += int(supported)
            adopted = outcome["status"] == "supported"
            require(adopted == (outcome["actor"] == "rule"), "unexpected model or manual result")
            exact = outcome["normalized_sha256"] == check and outcome["status"] == wanted["status"]
            if adopted and exact:
                task["correct_autonomous"] += 1
            elif adopted:
                task["incorrect_adoptions"] += 1
            elif supported:
                task["supported_unresolved"] += 1
            else:
                require(exact, "unreported conclusion on an unresolved record")
                task["withheld"] += 1
            if not exact:
                issues.setdefault(token, {})[arm] = "wrong" if adopted else "unresolved"
        if "unavailable" in model:
            events["packet_refused"] += 1
            continue
        needed = expected(sample, model, target)
        events["packets"] += 1
        single, two = model["single"], model["two"]
        for arm, record in [("single",single),("two",two)]:
            events[arm+"_first_posts"] += sum(p["path"] == "/v1/systemone" for p in record["posts"])
            if record.get("failure"):
                events[arm+"_failed"] += 1
                events[arm+"_deadline"] += int(record["deadline_reached"])
                events[arm+"_partial_transports"] += len(record["completed_transports"])
        names = dict(single=single.get("first",{}).get(seal.ROLES[0], {}).get("choice"))
        votes = two.get("first", {})
        names.update({r:x["choice"] for r,x in votes.items()})
        if votes:
            events["complete_pairs"] += 1
            gate = two["first_gate"]
            if gate["passed"]:
                names["agreement_over_threshold"] = gate["choice"]
                events["strong_agreement"] += 1
            else:
                events[gate["reason"]] += 1
            if two.get("stopped"):
                events["program_refusals"] += 1
                events["program_"+two["stopped"]] += 1
            elif not two["program_gate"]["passed"]:
                events["gate_"+two["program_gate"]["reason"]] += 1
            if two.get("review_gate"):
                events["review_gate_"+two["review_gate"]["reason"]] += 1
            events["review_eligible"] += int(two["review_eligible"])
            review = two["review"]
            events["blind_sent"] += int(review["blind_delivered"])
            events["disclosed_after_blind"] += int(review["disclosed_after_blind"])
            events["last_terminal_matched"] += int(review["terminal_match"])
            events["gateway_closes"] += int(review.get("terminal",{}).get("gateway_close",False))
            events["model_chat_posts"] += review["turns"]
            events["tool_reads_attempted"] += review["attempted_tool_reads"]
            events["tool_reads_forwarded"] += review["forwarded_tool_reads"]
            events["tool_panels"] += int(bool(review.get("offered")))
            if review["stage"]:
                events["last_stage_"+review["stage"]] += 1
            for call in review.get("calls", []):
                if call["name"] == "submit_verdict":
                    events["submission_refused" if call["refused"] else "submission_accepted"] += 1
                else:
                    events["tool_refused" if call["refused"] else "tool_"+call["name"]] += 1
            if review.get("blind") is not None:
                names["blind"] = review["blind"]
            if review["disclosed_after_blind"] and review["terminal_match"]:
                final = (two.get("investigation") or {}).get("choice")
                if sample.kind == "direction":
                    final = two.get("review_result")
                if final in model["options"]:
                    names["investigation"] = final
        for role, choice in names.items():
            _add(proposals[role], choice, needed, model["abstain"], supported)

    business = ("positions", "supported", "correct_autonomous", "supported_unresolved", "withheld",
                "incorrect_adoptions", "model_adoptions")
    votes = ("received", "abstained", "on_supported", "exact_on_supported",
             "proposed_on_withheld", "abstained_on_withheld")
    return dict(business={arm:{k:counts[k] for k in business} for arm,counts in correct.items()},
                proposals={role:{k:counts[k] for k in votes} for role,counts in proposals.items()},
                events=dict(sorted(events.items())), exceptions=issues)


def score(observed, seed):
    raw = (HERE / "commitment.json").read_bytes()
    require(sha256(raw).hexdigest() == fresh.PIN and json.loads(raw) == holdbacks.commitment(seed),
            "commitment differs")
    require(observed["build"]["experiment"] == fresh.PIN, "wrong comparison")
    population, truth = holdbacks.split(seed)
    questions = {k:fresh.Sample(q["kind"], tuple(b.encode() for b in q["bodies"]),
                                tuple(q.get("ids",())), tuple(q.get("manifest",())))
                 for k,q in population.items()}
    positions = observed["positions"]
    require(positions.keys() == questions.keys() == truth.keys() and len(questions) == 24, "changed population")
    groups = {}
    for kind in (*fresh.POLICY, "total"):
        keys = [k for k,q in questions.items() if kind == "total" or q.kind == kind]
        groups[kind] = group(keys, positions, questions, truth)
        for row in groups[kind]["business"].values():
            require(row["supported"] == (12 if kind == "total" else 4), "changed support")
    return dict(observations_sha256=fresh.digest(fresh.binary(observed)), revision=observed["revision"],
                design="three application stores per domain, rule authority only, independent live proposal diagnostic",
                groups=groups)


def committed():
    name = str(seal.OBSERVATIONS.relative_to(fresh.ROOT))
    raw = seal.OBSERVATIONS.read_bytes()
    require(subprocess.check_output(["git","show","HEAD:"+name], cwd=fresh.ROOT) == raw, "publish observations first")
    record = json.loads(raw)
    require(fresh.binary(record) == raw and len(record["positions"]) == 24, "not sealed")
    return record


def main():
    parser = ArgumentParser()
    parser.add_argument("--disclose", action="store_true", help="once only, after the sealed observation commit")
    args = parser.parse_args()
    observed = committed()
    if args.disclose:
        require(not REVEAL.exists() and not RESULTS.exists() and observed["build"] == fresh.fingerprint(),
                "different candidate or already disclosed")
        require(fresh.git("rev-parse","HEAD") == fresh.git("ls-remote","--exit-code","origin",
                "refs/heads/codex/cloud-2p1-evidence").split()[0], "verify publication first")
        seed = fresh.read(fresh.PRIVATE / "blind/seed.json")
        key = fresh.read(fresh.PRIVATE / "blind/key.json")
        require(holdbacks.split(seed)[1] == key, "independent answers changed")
        data = score(observed, seed)
        for file, result in [(REVEAL,seed),(RESULTS,data)]:
            with file.open("xb") as out:
                out.write(fresh.binary(result))
    else:
        data = score(observed, json.loads(REVEAL.read_bytes()))
        require(RESULTS.read_bytes() == fresh.binary(data), "different comparison")
    totals = data["groups"]["total"]
    print(json.dumps(totals, sort_keys=True, indent=2))
    require(not totals["exceptions"], "unresolved or incorrect financial result")


if __name__ == "__main__":
    main()
