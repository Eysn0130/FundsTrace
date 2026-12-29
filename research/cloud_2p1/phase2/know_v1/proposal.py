"""A reusable policy contains typed scope and attestation digests only.

The independent publication and lifecycle receipts precede review. No case fact,
document text, proposal, or user choice is a legal rule field. A complete dossier
is still only a proposal. A separate manually authored experimental review pin
and explicit activation are required, with no production API.
"""
from argparse import ArgumentParser
import json

from .. import fresh
from ..engine import BINARY, require
from ..fresh import binary, digest
from . import acceptance, data, interchange, validation

REGRESSION = "b5e01d0c2dc0556ad6567fc4660603b1a9b3ebb74fc9ba58b110e2fef479c353"
ENGINE = "4474921f2306b9d0d44dc45b9bcea1ca5416d478544ab321bdf0ecc9f5d654f1"
COMPONENTS = ("interchange.py", "business.py", "origin.py", "workflow.py", "raw_preview.py",
              "acceptance.py", "local_library.py", "lookup_spec.py", "data.py", "validation.py",
              "proposal.py", "registry.py")
PROOFS = ("discovery.json", "validation.json", "discovery_business.json",
          "validation_business.json", "publication.json", "lookup.json")
RULES = {
    "direction": dict(guard=["physical_column", "balance_per_book", "both_signs", "exact_minor_unit"],
                      counters=["tail","unit","ambiguous","missing","polarity","scale"]),
    "issuer": dict(guard=["reciprocal_accounts","independent_reference","time_order","rival_census"],
                   counters=["recall","day","lost","duplicate","rail","refund"]),
    "window": dict(guard=["opening_balance","all_debits","nonnegative","joint_bounds","manifest"],
                   counters=["prior","balance","incomplete","repeated","currency","clock"]),
}
VERSIONS = {"1.0":("direction",), "1.1":tuple(RULES)}
LIFETIME = 48*60*60


def inventory():
    general = {f:digest((data.HERE/f).read_bytes()) for f in COMPONENTS+PROOFS}
    phase = {f:digest((data.HERE.parent/f).read_bytes()) for f in fresh.AUTH}
    return dict(operator=general, original=digest(binary(phase)), native=digest(BINARY.read_bytes()),
                regression=digest((data.HERE.parent/"differential.json").read_bytes()))


def collect():
    source = inventory()
    require(source["native"] == ENGINE and source["regression"] == REGRESSION, "native baseline changed")
    reference = json.loads((data.HERE.parent/"differential.json").read_bytes())
    require(sum(len(rows) for rows in reference.values()) == 127, "incomplete original regression")
    tests = json.loads((data.HERE/"validation.json").read_bytes())
    lookup = json.loads((data.HERE/"lookup.json").read_bytes())
    require(tests["extra_rejections"] == validation.adversaries() and tests["extra_rejections"] >= 51 and
            set(lookup["controls"]) == set(RULES) and not lookup["model_delivery"] and
            all(entry["original_citations"] == 0 and set(entry["returned"]) == {"knowledge_search","wiki_page"}
                for entry in lookup["controls"].values()), "incomplete controls")
    cohorts = set()
    for split in ("discovery","validation"):
        inputs = data.packets(split)
        scheduled = {v["institution"] for v in inputs.values()}
        require(len(scheduled) == len(inputs) and not cohorts & scheduled, "unsuitable validation")
        cohorts.update(scheduled)
        require(validation.validate(split) == tests[split], "program regressed")
        result = acceptance.verify_open(split)
        require(result["complete"] and result["model_credit"] == 0, "resolution not independently checked")
        for kind, counts in result["by_domain"].items():
            n = (1,1,0) if split == "discovery" else (8,2,6)
            require((counts["positions"],counts["correct_autonomous"],counts["safe_withholds"]) == n and
                    counts["registered_rows"] and not counts["false_adoptions"], "missing lifecycle")
            if split == "validation":
                controls = {c["factor"] for c in result["comparisons"].values() if c["domain"] == kind}
                require(controls == {"intact","reordered",*RULES[kind]["counters"]}, "lost counterexample")
    return dict(schema="synthetic-interchange-rule/1", operator=interchange.OPERATOR,
                guard=dict(contract=interchange.CONTRACT, edition=1, scale=2, currency=["CNY","USD"],
                           registered_transfer_only=True, original_required=True, veto_adverse_remarks=True),
                domains=RULES, receipts=source, max_lifetime_seconds=LIFETIME, trust="private-sandbox-only",
                production=False, activation=False)


def proposed(*, recheck=False):
    raw = (data.HERE/"proposal.json").read_bytes()
    item = json.loads(raw)
    require(item["receipts"] == inventory() and item["domains"] == RULES and
            (not recheck or raw == binary(collect())), "different proposal")
    return digest(raw)


def main():
    parser = ArgumentParser()
    parser.add_argument("--prepare", action="store_true")
    args = parser.parse_args()
    if args.prepare:
        raw = binary(collect())
        with (data.HERE/"proposal.json").open("xb") as file:
            file.write(raw)
    print("proposed only", proposed(recheck=True))


if __name__ == "__main__":
    main()
