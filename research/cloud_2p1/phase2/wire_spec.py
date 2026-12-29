"""Reject tampering with real development receipts. No model or application is called by this check."""
from argparse import ArgumentParser
from copy import deepcopy
import json

from . import fresh, pilots, seal
from .engine import require


def denied(record, sample, change):
    from app.services.desktop_model_trial import ProviderError
    altered = deepcopy(record)
    change(altered)
    require(record != altered, "unchanged probe")
    try:
        seal.check_model(altered,sample)
    except (ValueError,ProviderError):
        return
    raise ValueError("corruption accepted")


def change_role(record):
    role = seal.ROLES[0]
    result = record["single"]["first"][role]
    parsed = json.loads(result["response_json"])
    parsed["model"] = seal.ROLES[1]
    raw = json.dumps(parsed, ensure_ascii=False, separators=(",",":"))
    result.update(response_json=raw,response_sha256=fresh.digest(raw.encode()))


def duplicate_choice(record):
    raw = record["single"]["first"][seal.ROLES[0]]
    changed = '{"answers":{},'+raw["response_json"].lstrip()[1:]
    raw.update(response_json=changed, response_sha256=fresh.digest(changed.encode()))


def rename_issuer(record):
    rows = record["targets"]
    a,b,*_ = rows
    rows[a],rows[b] = rows[b],rows[a]


def test(record, sample):
    seal.check_model(record,sample)
    denied(record,sample,lambda r: r["sources"]["digests"].pop())
    if record.get("unavailable"):
        return
    denied(record,sample,lambda r: r.update(request_json=r["request_json"]+" "))
    denied(record,sample,lambda r: r.update(threshold=r["threshold"]/2))
    denied(record,sample,lambda r: r["presentation"]["coverage"].update(rows=0))
    if sample.kind == "issuer":
        denied(record,sample,rename_issuer)
    if sample.kind == "window":
        denied(record,sample,lambda r: r["targets"].pop("R1"))
    if sample.kind == "direction":
        denied(record,sample,lambda r: r["presentation"]["coverage"]["shown_columns"].remove(3))
    if "first" in record["single"]:
        denied(record,sample,change_role)
        denied(record,sample,duplicate_choice)
    if "first" in record["two"]:
        denied(record,sample,lambda r: r["two"]["first"].pop("d3-nano"))
        denied(record,sample,lambda r: r["two"]["posts"].pop(0))
        denied(record,sample,lambda r: r["two"].update(review_eligible=not r["two"]["review_eligible"]))
        denied(record,sample,lambda r: r["two"]["review"].update(
            disclosed_after_blind=not r["two"]["review"]["disclosed_after_blind"]))


def main():
    parser = ArgumentParser()
    parser.add_argument("--current", help="check the original Linux development store before publication")
    args = parser.parse_args()
    cohort = (pilots.load(args.current,pilots.OLD) if args.current else
              json.loads(pilots.PUBLIC.read_bytes())["current"])
    for kind,sample in pilots.observe.development().items():
        test(cohort[kind],sample)
        print(kind,"tamper checks passed")


if __name__ == "__main__":
    main()
