"""Fail-closed supplementary accounting for a frozen concrete-exception mismatch.

No grant, repair of an answer, change of label or replacement score. The
historical guard must reject the incident shape in its unmodified reader.
"""
from collections import Counter
import math

from .. import compare, fresh, review_audit, seal
from ..engine import require
from ..fresh import binary, digest
from . import data, guard

INCIDENT = data.HERE / "transport_incident.json"
PIN = "3483251ec17f339c3830eda918976a3cb005d7636c6da7301a0a928b947d5691"
PUBLISHED = "b85e11fb14fa91341572a7657f2d4d024f2fbe01"
VERSION = "ft2-failure-audit/1"
FAILURE = "original_guard_rejected"
ORIGINAL = "original_guard_passed"
NO_AUTHORITY = "no_model_write_authority"


def fixed():
    record = guard.committed(INCIDENT, PUBLISHED)
    require(digest(binary(record)) == PIN and record["original_accepted_as_complete"] is False
            and record["production"] is record["reference_opened"] is record["activation"] is False
            and record["synthetic_only"] is True, "different incident")
    return record


def unavailable(packet):
    """Only the authenticated archive can supply an application comparison.

    Two POSTs and partial token counts do not establish a reply. Require the
    precise failed transport envelope and explicitly prohibit response fields.
    """
    from app.services import desktop_model_trial as trial, model_runtime as runtime
    from app.services import official_review_wire as wire
    require(issubclass(runtime.Unavailable, trial.ProviderError)
            and runtime.ProviderError is trial.ProviderError, "changed exception contract")
    m = packet["two"]
    require(set(m) == {"request_sha256", "request_bytes", "arm", "failure", "partial", "completed_transports",
                       "posts", "stage", "lease_setup_s", "elapsed_s", "deadline_reached"}
            and m["arm"] == "two" and m["failure"] == runtime.Unavailable.__name__
            and m["stage"] == "review_unavailable" and m["deadline_reached"] is False,
            "not the original failure class")
    require(all(type(m[k]) in (float, int) and math.isfinite(m[k]) and m[k] >= 0
                for k in ("lease_setup_s", "elapsed_s")) and m["elapsed_s"] < wire.DECISION_SECONDS,
            "unmeasured or over-budget failure")
    size = packet["request_bytes"]
    sha = packet["request_sha256"]
    require(seal.hash_ok(sha) and type(size) is int and 0 < size <= 65536 and type(m["request_bytes"]) is int
            and (m["request_bytes"], m["request_sha256"]) == (size, sha), "changed request")
    posts = m["posts"]
    require(type(posts) is list and len(posts) == len(seal.ROLES) == 2, "wrong failure coverage")
    previous = 0
    for post in posts:
        require(type(post) is dict and set(post) == {"sha256", "bytes", "sent_s", "path"}
                and post["path"] == "/v1/systemone" and type(post["bytes"]) is int
                and (post["sha256"], post["bytes"]) == (sha, size)
                and type(post["sent_s"]) in (int, float) and math.isfinite(post["sent_s"])
                and previous <= post["sent_s"] <= m["elapsed_s"] + .01, "changed send")
        previous = post["sent_s"]
    partial = m["partial"]
    require(type(partial) is dict and set(partial) == set(seal.ROLES)
            and m["completed_transports"] == sorted(partial), "different participants")
    for receipt in partial.values():
        require(type(receipt) is dict and set(receipt) == {"input_tokens", "output_tokens",
                "request_bytes", "request_sha256"} and type(receipt["request_bytes"]) is int
                and (receipt["request_sha256"], receipt["request_bytes"]) == (sha, size)
                and type(receipt["output_tokens"]) is int and receipt["output_tokens"] == 0
                and type(receipt["input_tokens"]) is int and receipt["input_tokens"] >= 0, "different partial")
    locator = seal.arm_reference(packet, "two")
    require(locator["status"] == "transport_failed" and locator["digest"] == digest(binary(m)),
            "attempted credit for a failure")


def classify(packet, sample):
    """Keep the original rejection. The separately measured single must still pass."""
    try:
        seal.check_model(packet, sample)
    except ValueError as failure:
        if failure.args != ("credited failure",):
            raise
        # check_model has already checked the question, inventory and options.
        # Require a complete valid single in its own right. Bind the exact
        # rejection independently to the two-worker branch.
        require("failure" not in packet["single"], "different single failure")
        seal.native(packet, packet["single"], "single")
        try:
            seal.native(packet, packet["two"], "two")
        except ValueError as paired:
            require(paired.args == failure.args, "unexpected paired refusal")
        else:
            raise ValueError("missing frozen paired denial")
        unavailable(packet)
        return FAILURE
    if "two" in packet:
        review_audit.budgets(packet["two"])
    return ORIGINAL


def archive(home):
    """Read only after the entire original run has stopped and been pinned."""
    fixed_record = fixed()
    require(fresh.folder(home.name) == home and not seal.OBSERVATIONS.exists(), "wrong scope")
    for file, prop in (("observed", "observations"), ("design", "design"), ("business-rules", "rules"),
                       ("before-inference", "before_inference")):
        require(digest((home/(file+".json")).read_bytes()) == fixed_record[prop], "changed trial")
    samples = fresh.verify(home)
    design = fresh.read(home/"design.json")
    observed = fresh.read(home/"observed.json")
    require(design["revision"] == fixed_record["source"]
            and design["build"]["source_sha256"] == fixed_record["original_source"]
            and fresh.read(home/"before-inference.json") == seal.prior_rules(home, samples)
            and len(samples) == fixed_record["positions"] == 24 and set(observed) == set(samples)
            and compare.authorization() == NO_AUTHORITY, "changed source or policy")
    require(set(home.glob("native-*.json")) == {home/f"native-{k}.json" for k in samples},
            "extra or missing native measurements")
    singles = set()
    verdicts = {}
    for key, sample in samples.items():
        packet = observed[key]
        require(binary(packet) == (home/f"native-{key}.json").read_bytes(), "different native measurement")
        verdicts[key] = classify(packet, sample)
        if "unavailable" in packet:
            continue
        path = home/f"single-{key}.json"
        singles.add(path)
        first = dict(packet={k: v for k, v in packet.items() if k not in ("single", "two")},
                     single=packet["single"])
        require(path.read_bytes() == binary(first), "different single checkpoint")
    require(singles == set(home.glob("single-*.json")) and len(singles) == 23, "wrong lease coverage")
    require(Counter(verdicts.values()) == {ORIGINAL: 18, FAILURE: fixed_record["frozen_rejections"]}
            and all(samples[k].kind == "window" for k,v in verdicts.items() if v == FAILURE),
            "different incident population")
    return samples, observed, verdicts
