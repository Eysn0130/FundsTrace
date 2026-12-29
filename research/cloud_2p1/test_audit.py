"""Negative controls for the verifier. No snapshots from ignored files."""
from copy import deepcopy
from hashlib import sha256
import json

import pytest

from . import books, cards, verify, wire


@pytest.fixture(scope="module")
def native():
    pair, _ = cards.pair(books.pairs()["p02"])
    return wire.probe(pair, [("R2", .9), ("R3", .91)])


def reseal(probe, text):
    probe["wire"] = text
    probe["sha256"] = sha256(text.encode()).hexdigest()
    for receipt in probe["transport"].values():
        receipt.update(request_sha256=probe["sha256"], request_bytes=len(text.encode()))


@pytest.mark.parametrize("failure", [
    "absent", "stale", "output", "bool_tokens", "duplicate", "reordered", "omitted", "added",
    "abstain_removed", "free_text", "nested", "instructions",
])
def test_tampering_is_detected_even_if_both_requests_match(native, failure):
    event = deepcopy(native)
    packet = verify.validate_wire(event, "pair")
    choice = packet["questions"]["choice"]
    criteria = choice["criteria"]
    if failure == "absent":
        del event["transport"]["d1-2b"]
    elif failure == "stale":
        event["transport"]["d3-nano"]["request_sha256"] = "0"*64
    elif failure == "output":
        event["transport"]["d3-nano"]["output_tokens"] = 1
    elif failure == "bool_tokens":
        event["transport"]["d1-2b"]["output_tokens"] = False
    elif failure == "duplicate":
        reseal(event, '{"state":"concealed",'+event["wire"][1:])
    else:
        if failure == "reordered":
            choice["criteria"] = dict(reversed(list(criteria.items())))
        elif failure == "omitted":
            del criteria["R3"]
        elif failure == "added":
            packet["questions"]["leak"] = choice
        elif failure == "abstain_removed":
            del criteria["DEFER"]
        elif failure == "free_text":
            choice["type"] = "string"
        elif failure == "nested":
            packet["state"] = {"state": packet["state"]}
        else:
            choice["instructions"] = ""
        reseal(event, json.dumps(packet, ensure_ascii=False))
    with pytest.raises(ValueError, match="blocked: "):
        verify.validate_wire(event, "pair")
