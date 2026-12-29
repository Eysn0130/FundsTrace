"""Read the empty application projection without opening any study material."""
from argparse import ArgumentParser
import json

from .. import fresh
from ..engine import require
from ..fresh import binary, digest
from . import data, guard, native_box as box, peer_package, peer_recheck, timing

RECEIPT=data.HERE/"native_probe.json"
PROOF="4474921f2306b9d0d44dc45b9bcea1ca5416d478544ab321bdf0ecc9f5d654f1"


def validate(report):
    raw=(data.HERE.parent/"linux_pins.json").read_bytes()
    pins=json.loads(raw)
    metadata=json.loads(peer_package.RECEIPT.read_bytes())["packages"][1]
    require(digest(raw)==timing.WORKERS and
            (metadata["ref"],digest(binary(metadata)))==peer_package.PACKAGES[peer_package.HOOKS],
            "different application manifest")
    hooks=metadata["files"]
    expected=dict(subjects=list(box.ROLES),authority="no_model_write_authority",bridge=hooks["bridge_v2.py"]["sha256"],
                  clock=hooks["clock_v1.py"]["sha256"],node=pins["reviewed"]["nodeSha256"],
                  server=pins["server"]["executable"],model_hashes={k:v["sha256"] for k,v in pins["models"].items()},
                  current=PROOF,control=peer_package.ADVERTISED,issuer=1797,direction=911,
                  policies=sorted(fresh.POLICY),projection="linux-public-v1",inference=False,
                  models_started=False,review_ready=True)
    require(binary(report)==binary(expected),"unverified projection, model, host or tool")


def read(label):
    root=box.scratch(label)
    begin=fresh.read(root/"probe-start.json")
    end=fresh.read(root/"probe-exit.json")
    case=fresh.read(root/"questions.json")
    empty=root/"result"
    config,=map(json.loads,(empty/"timeline").read_bytes().splitlines())
    require(set(config)=={"event","case","arm","split","threads","batch","cpus","t"}
            and config["event"]=="verified" and config["arm"] is config["case"] is None
            and config["split"] is True and config["threads"]==config["batch"]==4
            and len(set(config["cpus"]))==len(config["cpus"])==5 and config["t"]>=0,
            "expected only the observer installation event")
    require(case==dict(probe=True,questions=[]) and end["cases"]==digest(binary(case)) and
            begin["stage"]=="probe" and begin["mode"]=="registered" and end["exit"]==0 and
            all(end[k]==v for k,v in begin.items()) and end["log"]==digest((root/"probe.log").read_bytes()) and
            end["mount"]==digest(binary(box.identities())) and
            {f.name for f in empty.iterdir()}=={"timeline","probe.json"},
            "different inventory, emitted events or incomplete probe")
    peer_recheck.verify()
    report=fresh.read(empty/"probe.json")
    validate(report)
    return report


if __name__=="__main__":
    cli=ArgumentParser()
    cli.add_argument("--record")
    args=cli.parse_args()
    if args.record:
        guard.record(RECEIPT,read(args.record))
    raw=RECEIPT.read_bytes()
    validate(json.loads(raw))
    print("empty projection verified",digest(raw))
