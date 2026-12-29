"""Read only the named Cloud 5 synthetic *baseline* on stdin. Never import another branch."""
import json
import sys

from .. import fresh, transport
from ..engine import require
from .timing import PIN, REVISION

BASELINE = "be55cdac36ceb8cfef90579cda4fa54f3cde2ba342676b961e8355da7216fe59"


def check(blob):
    require(fresh.digest(blob) == BASELINE, "need exact v1 baseline")
    data = json.loads(blob)
    raw = transport.ARCHIVE.read_bytes()
    require(fresh.digest(raw) == data["transport_sha256"] == PIN and data["cloud2_base"] == REVISION
            and data["overall_seconds"] == 1800 and set(data["cases"]) == {"window", "issuer"}, "source")
    for name, other in data["cases"].items():
        original = json.loads(raw)["cases"][name]
        trial = original["two"]
        review = trial["review"]
        require(other["bytes"] == original["request_bytes"] and other["source"] == original["sources"]
                and other["request_sha256"] == original["request_sha256"]
                and other["presentation"] == original["presentation"], "input")
        for field in ("deliveries", "host", "stage", "turns", "terminal_match"):
            require(other[field] == review[field], "review trace")
        require(other["score"] is None and other["elapsed_s"] == trial["elapsed_s"] and
                not review["terminal_match"] and other["native"].keys() == trial["first"].keys(), "result")
        for first, event in other["native"].items():
            require(set(event) == {"response_sha256", "input_tokens", "output_tokens"} and
                    all(trial["first"][first][k] == v for k, v in event.items()), "native reply")
        for before, after in zip(trial["posts"], other["timeline"], strict=True):
            require(all(after[k] == v for k, v in before.items()), "different send")
        print(name, len(trial["posts"]), "sends", len(review["deliveries"]), "deliveries match")


if __name__ == "__main__":
    check(sys.stdin.buffer.read(65537))
