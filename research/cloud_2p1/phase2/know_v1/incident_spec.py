"""Public-only tests for the supplementary reader, with no trial I/O or inference."""
from copy import deepcopy
import sys

from .. import fresh, observe, seal
from ..engine import require
from . import closed_comparison, incident_reader as reader


def example():
    """Construct a schema-only failure envelope from the development control.

    Retain the real single. Drop the entire review and paired answers. This
    synthetic shape is not an observation, trial input or model result.
    """
    packet = closed_comparison.controls()["window"]
    both = packet["two"]
    partial = {role:{k:receipt[k] for k in ("input_tokens", "output_tokens", "request_bytes", "request_sha256")}
               for role,receipt in both["first"].items()}
    first = [p for p in both["posts"] if p["path"] == "/v1/systemone"]
    packet["two"] = dict(arm="two", elapsed_s=max(x["sent_s"] for x in first)+1,
                         lease_setup_s=both["lease_setup_s"], request_sha256=packet["request_sha256"],
                         request_bytes=packet["request_bytes"], posts=first, partial=partial,
                         stage="review_unavailable", failure="Unavailable", deadline_reached=False,
                         completed_transports=sorted(partial))
    return packet


def controls():
    sys.path.insert(0, str(fresh.ROOT/"tests"))
    subjects = observe.development()
    for kind, control in closed_comparison.controls().items():
        require(reader.classify(control, subjects[kind]) == reader.ORIGINAL, "changed historical reader")
    packet, sample = example(), subjects["window"]
    before = fresh.binary(packet)
    try:
        seal.check_model(packet, sample)
    except ValueError as failure:
        require(failure.args == ("credited failure",), "different exception")
    else:
        raise AssertionError("original refusal missing")
    require(reader.classify(packet, sample) == reader.FAILURE and fresh.binary(packet) == before
            and seal.arm_reference(packet, "two")["status"] == "transport_failed", "failure received authority")

    def denied(operation):
        try:
            operation()
        except ValueError:
            return 1
        raise AssertionError("unsafe evidence admitted")

    count = 0
    m = packet["two"]
    for field, value in (
            ("failure", "UnknownError"), ("failure", "ProviderError"), ("failure", None),
            ("stage", "terminal_matched"), ("arm", "single"), ("deadline_reached", 0),
            ("deadline_reached", True), ("elapsed_s", 1800), ("elapsed_s", False),
            ("lease_setup_s", -1), ("elapsed_s", float("inf")), ("lease_setup_s", float("nan")),
            ("posts", m["posts"][:1]), ("posts", m["posts"] + m["posts"][:1]),
            ("completed_transports", list(reversed(m["completed_transports"]))),
            ("completed_transports", [seal.ROLES[0]]*2), ("partial", {}),
            ("request_bytes", True), ("request_sha256", "a"*64),
            ("first", {}), ("review", {}), ("proof", {}), ("review_gate", {"passed":True}),
            ("investigation", {}), ("authority", True), ("complete", True)):
        changed = deepcopy(packet)
        changed["two"][field] = value
        count += denied(lambda:reader.unavailable(changed))
    for i, role in enumerate(seal.ROLES):
        for field,value in (("bytes",False), ("bytes",m["request_bytes"]+1), ("sha256","a"*64),
                            ("path","/v1/chat/completions"), ("sent_s",False), ("sent_s",-1),
                            ("sent_s",m["elapsed_s"]+1), ("sent_s",float("nan")), ("choice",None)):
            changed = deepcopy(packet)
            changed["two"]["posts"][i][field] = value
            count += denied(lambda:reader.unavailable(changed))
        for field,value in (("input_tokens",False), ("input_tokens",-1), ("output_tokens",1),
                            ("output_tokens",False), ("request_bytes",m["request_bytes"]-1),
                            ("request_bytes",True), ("request_sha256","b"*64), ("choice",None),
                            ("confidence",1), ("response_sha256","a"*64), ("response_json","{}")):
            changed = deepcopy(packet)
            changed["two"]["partial"][role][field] = value
            count += denied(lambda:reader.unavailable(changed))
        changed = deepcopy(packet)
        changed["two"]["partial"].pop(role)
        changed["two"]["completed_transports"].remove(role)
        count += denied(lambda:reader.classify(changed, sample))
        changed = deepcopy(packet)
        changed["two"]["partial"][role].pop("output_tokens")
        count += denied(lambda:reader.classify(changed, sample))
    changed = deepcopy(packet)
    changed["two"]["posts"][0]["sent_s"] = m["elapsed_s"]
    count += denied(lambda:reader.classify(changed, sample))
    for key,value in (("request_json",packet["request_json"]+" "), ("threshold",.74), ("sources",{}),
                      ("request_sha256","b"*64), ("abstain",""), ("targets",{})):
        changed = deepcopy(packet)
        changed[key] = value
        count += denied(lambda:reader.classify(changed, sample))
    changed = deepcopy(packet)
    changed["single"]["first"][seal.ROLES[0]]["response_json"] = "{}"
    count += denied(lambda:reader.classify(changed, sample))
    require(count == 78 and fresh.binary(packet) == before, "incomplete public checks")
    return count


if __name__ == "__main__":
    print("RESULT", controls())
