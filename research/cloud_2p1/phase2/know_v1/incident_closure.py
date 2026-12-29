"""Label-free receipt for original and strictly separate financial follow-up work."""
from argparse import ArgumentParser
from collections import Counter
import os
import sys

from .. import composition, fresh, review_audit, seal, settlement
from ..engine import require
from ..fresh import binary, digest, read
from . import closed_comparison as closed, data, guard
from . import incident_application as application, incident_boundary as boundary, incident_reader as reader

PROFILE = "ft2-incident-coverage/1"
RECEIPT = data.HERE/"incident_commitments.json"
REPORT = data.HERE/"incident_totals.json"
PRIVATE = boundary.BASE/"evidence.json"
LIMITS = dict(synthetic_only=True, activation=False, production=False, reference_opened=False,
              eligible_for_original_disclosure=False, original_complete=False, model_authority=False)


def application_result(sample, model, arm, record):
    require(set(record) == {"sources", "authority", "answer", "measurement", "receipt", "checks"}
            and record["authority"] == reader.NO_AUTHORITY and record["sources"] == sample.identity()
            and record["checks"].count(settlement.LAST) == 1, "different financial authority")
    measurement = seal.arm_reference(model, arm)
    require(binary(record["measurement"]) == binary(measurement), "different arm or observation")
    status = record["answer"]["status"]
    normalized = settlement.check(sample, record)
    return dict(status=status, measurement=measurement, normalized_sha256=normalized,
                checks=record["checks"], answer=record["answer"], receipt=record["receipt"],
                actor="rule" if status == "supported" else None)


def registered(home, archive):
    samples, observed, verdicts = archive
    rules = read(home/"business-rules.json")
    require(set(rules) == set(samples) and digest(binary(rules)) == closed.RULES, "wrong rules comparator")
    receipts = dict(rules=rules)
    stores, stopped, files = [], [], {}
    for kind in fresh.POLICY:
        folder = boundary.store(home, "rules", kind)
        tasks = {k:s for k,s in samples.items() if s.kind == kind}
        require(binary(boundary.intact(folder, tasks)) == binary({k:rules[k] for k in tasks}),
                "different rules record")
        stores.append(folder)
    for arm in boundary.ARMS:
        result = application.complete(home, arm, archive)
        receipts[arm] = result["full"]
        stores.extend(boundary.store(home, arm, k) for k in ("direction", "issuer"))
        stores.append(composition.RUNS/result["supplement"])
        stopped.append(boundary.store(home, arm, "window"))
    boundary.distinct(stores+stopped)
    boundary.distinct([p/"data"/"fund.duckdb" for p in stores+stopped])
    require(len(stores) == 9 and len(stopped) == 2, "missing or repeated store")
    for folder in stores:
        files[folder.name] = {s:boundary.file_id(folder/(s+".complete")) for s in boundary.STAGES}
    positions = {}
    for key,sample in samples.items():
        model = observed[key]
        arms = {a:application_result(sample, model, a, receipts[a][key]) for a in fresh.ARMS}
        closed.compare_arms(arms)
        positions[key] = dict(model=model, original_guard=verdicts[key], business=arms)
    return dict(positions=positions, checkpoints=files, build=boundary.build(), incident=reader.PIN,
                supplements={a:boundary.file_id(boundary.BASE/(a+"-record.json")) for a in boundary.ARMS})


def leaves(positions):
    require(len(positions) == 24, "incomplete position count")
    result = sorted(digest(binary([PROFILE, k, value])) for k,value in positions.items())
    require(len(set(result)) == 24, "lost position")
    return result


def snapshot(name):
    home = fresh.folder(name)
    archive = reader.archive(home)
    samples = archive[0]
    evidence = registered(home, archive)
    census = Counter(s.kind for s in samples.values())
    require(census == dict.fromkeys(fresh.POLICY, 8) and len(evidence["positions"]) == 24,
            "changed denominator")
    receipt = dict(schema=PROFILE, arms=list(fresh.ARMS), domains=dict(census),
                   original_plan=fresh.PIN, original_source=reader.fixed()["source"],
                   incident=reader.PIN, original_guard_denials=reader.fixed()["frozen_rejections"],
                   original_applications=56, supplemental_applications=16, stopped_before_apply=2,
                   completed_stores=9, build_sha256=digest(binary(evidence["build"])),
                   full_sha256=digest(binary(evidence)), commitments=leaves(evidence["positions"]), **LIMITS)
    return receipt, evidence, samples


def close(name):
    require(not RECEIPT.exists() and not REPORT.exists(), "already closed")
    receipt, evidence, _ = snapshot(name)
    if not PRIVATE.exists():
        fresh.save(PRIVATE, evidence)
    require(binary(read(PRIVATE)) == binary(evidence), "protected data changed")
    print("RESULT commitments", guard.record(RECEIPT, receipt))


def transport(sample, model, classification):
    require(reader.classify(model, sample) == classification, "different original denial")
    if classification == reader.FAILURE:
        # The original reader must keep rejecting. No synthesized replacement
        # packet can enter the historical event counter.
        review_audit.budgets(model["single"])
        counts = Counter(positions=1, packets=1, single_complete=1, pair_failed=1,
                         out_of_budget=int(model["single"]["elapsed_s"] > 1800))
    else:
        counts = closed.events(sample, model)
    counts["guard_rejected"] = int(classification == reader.FAILURE)
    counts["guard_passed"] = int(classification == reader.ORIGINAL)
    for arm in boundary.ARMS:
        result = model.get(arm, {})
        sends = result.get("posts", [])
        counts[arm+"_first_posts"] = sum(r["path"] == "/v1/systemone" for r in sends)
        counts[arm+"_partial_transports"] = len(result.get("completed_transports", []))
        counts[arm+"_deadline_reached"] = int(result.get("deadline_reached") is True)
        counts[arm+"_no_chat_failure"] = int("failure" in result and not any(
            p["path"] == "/v1/chat/completions" for p in sends))
        counts[arm+"_chat_posts"] = sum(r["path"] == "/v1/chat/completions" for r in sends)
        counts[arm+"_over_1800"] = int(result.get("elapsed_s", 0) > 1800)
    require(counts["single_complete"] + counts["single_failed"] ==
            counts["pair_complete"] + counts["pair_failed"] == counts["packets"] ==
            1-counts["unavailable"], "unclassified model outcome")
    return counts


def summarize(samples, evidence):
    domains = {}
    for kind in fresh.POLICY:
        delivery, applications = Counter(), Counter()
        for key,sample in samples.items():
            if sample.kind != kind:
                continue
            item = evidence["positions"][key]
            delivery.update(transport(sample, item["model"], item["original_guard"]))
            applications.update(closed.compare_arms(item["business"]))
        require(delivery["positions"] == applications["positions"] == 8 and applications["cold_empty"] == 24
                and delivery["guard_passed"] + delivery["guard_rejected"] == 8
                and all(applications[a+"_rule_applications"] + applications[a+"_withheld"] == 8
                        for a in fresh.ARMS), "incomplete financial comparison")
        domains[kind] = dict(transport=delivery, application=applications)
    return domains


def totals(name):
    head = guard.public_head()
    published = guard.committed(RECEIPT, head)
    receipt, evidence, samples = snapshot(name)
    require(binary(published) == binary(receipt) and binary(evidence) == binary(read(PRIVATE))
            and guard.public_head() == head, "unverified coverage")
    return dict(schema=PROFILE+"/counts", source=digest(binary(receipt)), domains=summarize(samples, evidence),
                verified_correct=None, incorrect_adoptions=None, avoidable_abstentions=None,
                genuine_unknowns=None, **LIMITS)


if __name__ == "__main__":
    os.umask(0o077)
    sys.path.insert(0, str(fresh.ROOT/"tests"))
    parser = ArgumentParser()
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--close")
    group.add_argument("--totals")
    group.add_argument("--verify")
    args = parser.parse_args()
    if args.close:
        close(args.close)
    else:
        value = totals(args.totals or args.verify)
        if args.totals:
            guard.record(REPORT, value)
        require(binary(value) == REPORT.read_bytes(), "different label-free totals")
        print("RESULT aggregate", digest(binary(value)))
