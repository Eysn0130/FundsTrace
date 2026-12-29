"""Public commitments for the open validation exercise. No addresses, operations or individual IDs."""
from argparse import ArgumentParser
import json

from ..engine import require
from ..fresh import binary,digest
from . import acceptance,data,guard,proposal

PRIVATE_NAME="validation_business.json"
PROOF=data.HERE/PRIVATE_NAME
OUTPUT=data.HERE/"validation_summary.json"


def recount():
    """Only an already-reconciled complete validation ledger is eligible."""
    contents=PROOF.read_bytes()
    archive=json.loads(contents)
    require(binary(archive)==contents and len(archive["observations"]["positions"])==24,
            "changed validation")
    result=acceptance.verify_open("validation")
    require(result["complete"] is True and result["model_credit"]==0 and
            set(result["by_domain"])==set(proposal.RULES),"unverified validation")
    for domain,measure in result["by_domain"].items():
        require(set(measure)==set(acceptance.METRICS) and all(type(x) is int and x>=0 for x in measure.values()),
                "different metric")
        require(measure["correct_autonomous"]==measure["additional_correct"]==measure["supported"]==2
                and measure["safe_withholds"]==6 and measure["positions"]==8
                and not any(x for k,x in measure.items() if k.startswith("wrong_") or
                    k in {"error","timeout","false_adoptions","avoidable_abstentions","duplicates",
                          "omissions","model_writes","baseline_admitted"}),"validation failed")
        require({x["factor"] for x in result["comparisons"].values() if x["domain"]==domain}
                =={"intact","reordered",*proposal.RULES[domain]["counters"]},"missing counterexample")
    return dict(schema="ft2-public-validation/1",record_sha256=digest(contents),positions=24,
                observations_sha256=digest(binary(archive["observations"])),checks=digest(binary(result)),
                by_domain=result["by_domain"],production=False,activation=False,synthetic_only=True,
                inference=False,unseen=False)


def verify():
    document=guard.committed(OUTPUT)
    require(binary(document)==binary(recount()) and
            document["record_sha256"]==proposal.inventory()["operator"][PRIVATE_NAME],
            "unpublished validation evidence")
    return document["record_sha256"]


if __name__=="__main__":
    cli=ArgumentParser()
    cli.add_argument("--record",action="store_true")
    args=cli.parse_args()
    report=recount()
    if args.record:
        guard.record(OUTPUT,report)
    require(binary(report)==OUTPUT.read_bytes(),"different validation summary")
    print("verified",digest(binary(report)))
