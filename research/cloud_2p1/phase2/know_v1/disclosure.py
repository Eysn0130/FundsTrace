"""Score only after all unseen observations have been published on the dedicated remote ref."""
from argparse import ArgumentParser
import json

from .. import fresh
from ..engine import require
from ..fresh import binary, digest
from . import acceptance, data, guard, lock, publisher

REVEAL = data.HERE/"transfer_reveal.json"
RESULTS = data.HERE/"transfer_results.json"


def score(archive, nonce):
    index = data.index()
    require(digest(binary(nonce)) == index["nonce"] and
            digest((data.HERE/"publisher.py").read_bytes()) == index["source"], "invalid publisher")
    rebuilt = publisher.publish(nonce)
    exposed = set()
    for name,(samples, expected) in rebuilt.items():
        require(index["digests"][name] == dict(packets=digest(binary(samples)), truth=digest(binary(expected)),
                                               count=len(samples)), "commitment differs")
        institutions = {entry["institution"] for entry in samples.values()}
        require(len(institutions) == len(samples) and not exposed & institutions,"prior exposure")
        exposed.update(institutions)
    inputs, answers = rebuilt["unseen"]
    require(len(exposed) == 51 and len(inputs) == len(archive["observations"]["positions"]) == 24
            and archive["observations"]["split"] == "unseen", "wrong held-out set")
    result = acceptance.assess(inputs, answers, archive["observations"])
    for control in result["by_domain"].values():
        require(control["positions"] == 8 and control["supported"] == 2 and
                control["baseline_admitted"] == control["model_writes"] == 0, "wrong denominator or authority")
    return dict(report=result, observed=digest(binary(archive)), distinct_institutions=len(exposed),
                transfer_scope="unseen institutions within one declared synthetic interchange family")


def main():
    parser = ArgumentParser()
    parser.add_argument("--disclose", action="store_true")
    reveal = parser.parse_args().disclose
    observed = guard.committed(lock.OBSERVED)
    plan = guard.check_lock(lock.PLAN,observed["published"],observed["plan"],lock.build())
    require(plan["policy"] == observed["policy"] and len(observed["observations"]["positions"]) == 24
            and observed["observations"]["inputs"] == plan["positions"]["packets"], "unverified observations")
    if reveal:
        require(not RESULTS.exists() and not REVEAL.exists(), "already disclosed")
        require(guard.committed(lock.OBSERVED,guard.public_head()) == observed, "publish first")
        nonce = fresh.read(data.INPUTS/"nonce.json")
        require(fresh.read(data.INPUTS/"unseen-truth.json") == publisher.publish(nonce)["unseen"][1],
                "changed synthetic ground truth")
        report = score(observed,nonce)
        guard.record(REVEAL,nonce)
        guard.record(RESULTS,report)
    else:
        report = score(observed,json.loads(REVEAL.read_bytes()))
        require(binary(report) == RESULTS.read_bytes(), "different score")
    print(json.dumps(report["report"]["by_domain"],sort_keys=True))
    require(report["report"]["complete"], "financial error or missed resolution")


if __name__ == "__main__":
    main()
