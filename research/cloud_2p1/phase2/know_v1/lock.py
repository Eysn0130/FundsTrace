"""Freeze independently reviewed reusable rules and scoring before reading unseen data.

This module has no answer or nonce loader. No promotion, write or disclosure from --prepare.
"""
from argparse import ArgumentParser
from functools import lru_cache
import json
import os

from .. import composition, fresh
from ..engine import require
from ..fresh import binary, digest
from . import data, guard, proposal, registry

PLAN = data.HERE/"transfer_plan.json"
ENROLL = data.ROOT/"transfer-authorization.json"
OBSERVED = data.HERE/"transfer_observations.json"
TARGET = "1.1"
EXTRA = ("publisher.py","catalog_spec.py","review_pin.py","review.json","proposal.json",
         "registry_controls.json","DESIGN.md","guard.py","lock.py","disclosure.py")


def build(*, commitments=False):
    names = proposal.COMPONENTS+proposal.PROOFS+EXTRA
    if PLAN.exists():
        saved = json.loads(PLAN.read_bytes())
        if "publication" in saved:
            from .transfer_receipts import PROFILE
            require(saved["publication"] == PROFILE, "unknown publication")
            commitments = True
    if commitments:
        from . import transfer_receipts
        return transfer_receipts.build(names)
    return guard.build(names)


def prepare(*, commitments=False):
    require(not PLAN.exists() and not ENROLL.exists(), "already prepared")
    head = guard.public_head()
    profile = registry.review(full=True)
    proof = guard.committed(data.HERE/"registry_controls.json",head)
    require(set(proof["cases"]) == set(proposal.VERSIONS[TARGET]) and proof["authority"] == profile and
            not proof["tests"]["production"] and len(proof["checks"]) >= 18, "untested authority")
    index = data.index()
    require(index["source"] == digest((data.HERE/"publisher.py").read_bytes())
            and index["digests"]["unseen"]["count"] == 24, "different publication")
    document = dict(experiment="ft2-know-transfer/1", source=head, build=build(commitments=commitments),
                    policy=profile, target=TARGET,
                    split="unseen", positions=index["digests"]["unseen"], before=proof["checks"],
                    stages=["apply","cold","revoked","empty"], application="controlled native API",
                    manual=False, models=False, promotion=False, differential="full raw layouts on identical bytes")
    if commitments:
        from . import transfer_receipts as receipt
        require(not OBSERVED.exists() and not receipt.ARCHIVE.exists()
                and binary(guard.committed(receipt.CHECKS,head)) == binary(receipt.controls()),
                "existing observation or changed controls")
        document["publication"] = receipt.PROFILE
    print("publish before enrolling",guard.record(PLAN, document))


@lru_cache(maxsize=1)
def verified(revision, stamp):
    plan = guard.check_lock(PLAN, revision, stamp, build())
    require(plan["positions"] == data.index()["digests"]["unseen"] and plan["target"] == TARGET and
            plan["policy"] == registry.review() and not any(plan[k] for k in ("manual","models","promotion")),
            "wrong transfer protocol")
    return plan


def verify():
    saved = fresh.read(ENROLL)
    require(saved["stamp"] == digest(PLAN.read_bytes()), "unapproved implementation")
    return verified(saved["published"], saved["stamp"])


def authorize():
    from . import workflow
    require(not ENROLL.exists() and not OBSERVED.exists(), "one authorized trial")
    actual = guard.public_head()
    plan = guard.committed(PLAN,actual)
    stamp = digest(binary(plan))
    require(verified(actual,stamp) == plan, "wrong plan")
    root = registry.Catalog.create()
    epoch = root.update("activate", TARGET, action=registry.ACTION, lifetime=proposal.LIFETIME)
    folder = composition.create()
    contract = dict(stamp=stamp,published=actual,catalog=root.folder.name,epoch=epoch,application=folder.name)
    fresh.save(ENROLL,contract)
    print("authorized test instance", folder.name, flush=True)
    workflow.enroll(folder, "unseen", root.folder.name)
    require(verify() == plan, "different release")
    return folder


def application():
    from . import workflow
    saved = fresh.read(ENROLL)
    folder = composition.RUNS/saved["application"]
    composition.check(folder)
    config, records = workflow.plan(folder)
    require(config["split"] == "unseen" and config["catalog"] == saved["catalog"] and
            config["inputs"] == verify()["positions"]["packets"] and len(records) == 24, "wrong cohort")
    catalog = registry.Catalog.open(saved["catalog"])
    with catalog.transaction() as con:
        stamp,_,head,versions,retired = registry._ledger(con)
        require(stamp == saved["epoch"] and head == TARGET and set(versions) == {TARGET} and not retired,
                "unexpected transition")
    return folder


def reconstruct():
    from . import workflow, acceptance
    saved = fresh.read(ENROLL)
    folder = application()
    verified.cache_clear()
    plan = verify()
    inputs = data.packets("unseen")
    result = workflow.observe(folder)
    require(result == fresh.read(folder/"observations.json") and set(result["positions"]) == set(inputs)
            and result["inputs"] == plan["positions"]["packets"], "missing or changed observation")
    require(len({item["authority"] for item in result["positions"].values()}) == len(inputs),
            "reused case authority")
    for k,control in inputs.items():
        acceptance.reconcile(result["positions"][k], control)
    archive = dict(observations=result, published=saved["published"], plan=saved["stamp"],
                   policy=plan["policy"], epoch=saved["epoch"])
    if "publication" in plan:
        from . import transfer_receipts as receipt
        require(plan["publication"] == receipt.PROFILE and application() == folder, "different release")
        archive["stages"] = receipt.stages(folder)
    return archive


def observe():
    archive = reconstruct()
    if "stages" in archive:
        from . import transfer_receipts as receipt
        archive = receipt.record_private(archive)
    print("publish without key",guard.record(OBSERVED,archive))


def main():
    os.umask(0o077)
    parser = ArgumentParser()
    command = parser.add_mutually_exclusive_group(required=True)
    command.add_argument("--prepare", action="store_true")
    command.add_argument("--prepare-commitments", action="store_true")
    command.add_argument("--experiment", choices=["isolated-synthetic-only"])
    command.add_argument("--resume",choices=["cold","revoked","empty"])
    command.add_argument("--observe",action="store_true")
    args = parser.parse_args()
    if args.prepare or args.prepare_commitments:
        return prepare(commitments=args.prepare_commitments)
    if args.observe:
        return observe()
    from . import workflow
    if args.experiment:
        require(authorize() == application(), "wrong root")
        return workflow.run(application())
    return workflow.run(application(),begin=args.resume)


if __name__ == "__main__":
    main()
