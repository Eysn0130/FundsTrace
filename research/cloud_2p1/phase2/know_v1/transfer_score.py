"""Compare a complete, remotely committed digest archive in the isolated scoring process."""
from argparse import ArgumentParser
import os

from .. import fresh
from ..engine import require
from ..fresh import binary, digest
from . import acceptance, data, guard, lock, proposal, transfer_receipts as receipt

RESULTS = data.HERE / "transfer_metrics.json"


def eligible():
    published = guard.public_head()
    doc = guard.committed(lock.OBSERVED,published)
    require(doc["schema"] == receipt.PROFILE, "different profile")
    plan = guard.check_lock(lock.PLAN,doc["published"],doc["plan"],lock.build())
    require(plan["publication"] == receipt.PROFILE and plan["policy"] == doc["policy"]
            and doc["inputs"] == plan["positions"]["packets"] and doc["positions"] == 24
            and plan["stages"] == list(receipt.STAGES)
            and plan["experiment"] == "ft2-know-transfer/1", "wrong experiment")
    lock.verified.cache_clear()
    local = fresh.read(receipt.ARCHIVE)
    require(binary(lock.verify()) == binary(plan) and binary(lock.reconstruct()) == binary(local),
            "unverified private evidence")
    receipt.match(doc,local)
    require(published == guard.public_head() and binary(guard.committed(lock.OBSERVED,published)) == binary(doc),
            "publication changed")
    return local, doc


def count():
    local, doc = eligible()
    # No secret or unseen labels may be read before this point.
    from . import disclosure, publisher
    nonce = fresh.read(data.INPUTS / "nonce.json")
    require(digest(binary(nonce)) == data.index()["nonce"], "wrong edition")
    require(binary(fresh.read(data.INPUTS/"unseen-truth.json")) == binary(publisher.publish(nonce)["unseen"][1]),
            "changed independent publication")
    scored = disclosure.score(local,nonce)
    result = scored["report"]
    require(scored["observed"] == doc["archive_sha256"] and scored["distinct_institutions"] == 51
            and result["source"] == doc["application_sha256"] and result["model_credit"] == 0
            and len(result["comparisons"]) == 24 and set(result["by_domain"]) == set(proposal.RULES),
            "different conclusions")
    for counts in result["by_domain"].values():
        require(set(counts) == set(acceptance.METRICS)
                and all(type(n) is int and n >= 0 for n in counts.values()), "unexpected metric")
        require(counts["correct_autonomous"] + counts["safe_withholds"] + counts["false_adoptions"]
                + counts["avoidable_abstentions"] == counts["positions"] == 8, "missing position")
    return dict(schema=receipt.PROFILE+"/metrics",source=digest(binary(doc)),
                comparison_sha256=digest(binary(scored)),by_domain=result["by_domain"],
                distinct_institutions=scored["distinct_institutions"],scope=scored["transfer_scope"],
                complete=result["complete"],synthetic_only=True,production=False,activation=False,
                inference=False,model_credit=0)


def main():
    os.umask(0o077)
    parser = ArgumentParser()
    parser.add_argument("--record",action="store_true")
    args = parser.parse_args()
    if args.record:
        require(not RESULTS.exists(), "already scored")
    else:
        guard.committed(RESULTS)
    metrics = count()
    if args.record:
        guard.record(RESULTS,metrics)
    require(binary(metrics) == RESULTS.read_bytes(), "different aggregate")
    print("checked", digest(binary(metrics)))
    require(metrics["complete"], "missed resolution or financial error")


if __name__ == "__main__":
    main()
