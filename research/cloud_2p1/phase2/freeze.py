"""Read-only boundary between Phase One and the Phase Two evaluation."""
from hashlib import sha256
import json
from pathlib import Path

HERE = Path(__file__).resolve().parent
ORIGINAL = "53e757aacd565097c9736a8427621f932a6ffa74"
DIGEST = "61d53e53377479a7edbba3ed8b763f6b5f98273f1c5d7df5f0dfad528a6b8977"
DOMAINS = {"import": "direction", "pair": "issuer", "trace": "window"}


def extract():
    data = (HERE.parent / "evidence.json").read_bytes()
    if sha256(data).hexdigest() != DIGEST:
        raise ValueError("different Phase One receipt")
    src = json.loads(data)
    groups = {}
    for name, group in DOMAINS.items():
        prior = src["scores"][name]
        groups[name] = block(src["evidence"][name], prior["positions"],
                             prior["proof_only"]["candidate"], prior["application_rules"]["ids"])
    for group in DOMAINS.values():
        more = src["scores"]["additional_controls"][group]
        groups[group] = block(src["evidence"]["open_readers"][group], more["positions"],
                              more["proof_only"], more["application_complete"])
    if [(len(g["all"]), len(g["priority"])) for g in groups.values()] != [
            (12, 2), (12, 0), (15, 0), (24, 12), (32, 16), (32, 3)]:
        raise ValueError("changed denominators")
    return dict(parent=ORIGINAL, sha256=DIGEST, groups=groups, positions=127, priority=33)


def block(originals, count, proofs, complete):
    keys, positive, prior = map(set, (originals, proofs, complete))
    if not (prior <= positive <= keys and len(keys) == count and len(prior) == len(complete)
            and len(positive) == len(proofs)):
        raise ValueError("inconsistent position sets")
    return dict(all=sorted(keys), baseline=sorted(prior), priority=sorted(positive-prior),
                withheld=sorted(keys-positive))


def checked():
    plan = extract()
    if json.loads((HERE / "positions.json").read_bytes()) != plan:
        raise ValueError("position inventory changed")
    return plan


if __name__ == "__main__":
    print(json.dumps(extract(), indent=2))
