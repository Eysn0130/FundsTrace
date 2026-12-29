"""Transport retest on precisely the two interrupted development questions.

The first cohorts are immutable. The retest is unscored. Record every outcome
including a timeout or unavailability and count no synthetic gateway closes as
HTTP calls to the model.
"""
from argparse import ArgumentParser
import json

from . import fresh, pilots, review_audit, wire_spec
from .engine import require
from .freeze import HERE

COHORT = ("window","issuer")
ARCHIVE = HERE/"transport.json"
PRIOR = "f350067927b182d4336ed4cd9f149023aa82895803ab9e53d6fa15fdb84e23d8"


def inspect(current):
    raw = pilots.PUBLIC.read_bytes()
    require(fresh.digest(raw) == PRIOR, "changed pilot cohort")
    earlier = json.loads(raw)
    samples = pilots.original(earlier["original"])
    require(set(current) <= set(COHORT) and current, "different diagnostic")
    summary = {}
    for kind,observation in current.items():
        sample = samples[kind]
        previous = earlier["current"][kind]
        require(previous["two"]["review"]["stage"] == "native_http_incomplete", "wrong control")
        wire_spec.test(observation,sample)
        if observation.get("unavailable"):
            summary[kind] = dict(unavailable=observation["unavailable"])
            continue
        require({k:v for k,v in observation.items() if k not in fresh.ARMS} ==
                {k:v for k,v in previous.items() if k not in fresh.ARMS}, "different pilot input")
        result = observation["two"]
        review_audit.budgets(result)
        review = result.get("review",{})
        summary[kind] = dict(stage=review.get("stage"), failure=result.get("failure"),
                    matched=bool(review.get("terminal_match")),
                    gateway_close=review.get("terminal",{}).get("gateway_close",False),
                    blind=review.get("blind"), tools_offered=review.get("offered",[]),
                    reads=review.get("forwarded_tool_reads",0), calls=review.get("turns",0))
        if review.get("terminal_match"):
            wire_spec.denied(observation,sample,
                 lambda d:d["two"]["review"]["terminal"]["model_request_sha256"].pop())
            if review.get("deliveries"):
                wire_spec.denied(observation,sample,
                     lambda d:d["two"]["review"]["deliveries"][0].update(result_sha256="0"*64))
    return dict(compare_with=PRIOR, cases=current, summary=summary, score=None)


def main():
    parser = ArgumentParser()
    parser.add_argument("--store")
    parser.add_argument("--only",choices=COHORT)
    parser.add_argument("--save",action="store_true")
    args = parser.parse_args()
    if args.store:
        records = pilots.load(args.store,[args.only] if args.only else COHORT)
        result = inspect(records)
        if args.save:
            require(args.only is None, "incomplete diagnostic")
            with ARCHIVE.open("xb") as file:
                file.write(fresh.binary(result))
    else:
        require(not args.only and not args.save,"no store selected")
        raw = ARCHIVE.read_bytes()
        records = json.loads(raw)["cases"]
        require(set(records)==set(COHORT), "missing development case")
        result = inspect(records)
        require(fresh.binary(result)==raw,"changed public transport results")
    print(json.dumps(result["summary"],sort_keys=True))


if __name__ == "__main__":
    main()
