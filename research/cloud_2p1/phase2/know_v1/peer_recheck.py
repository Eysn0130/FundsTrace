"""Independently read back two builds made by the peer's unmodified offline driver.

No runtime implementation, reconfiguration, activation, binary replacement or
authority. The historical mismatching package remains separately identifiable.
"""
from argparse import ArgumentParser
from hashlib import sha1
import json
from pathlib import Path

from .. import fresh
from ..engine import require
from . import data, guard, peer_package as original

PEER="7df574cd21ac7af0c09dc2c1f55e9cd3bd833d09"
PACKAGE="fc2ffa3c3349cba8f0b485c5ebc9d70ff64faad3324e10c6135cb30c1ffe1bfa"
BASE="b1ea3bab4766d65628bc59e0aee9d3bd9068cf0c3a2cad66ed11fac6358e6ff8"
PROBE="43e330901fa22446fdfd08f72907c201c3a978ee95f1b67ef64c67309d8ac24b"
PROOF="70ba5b06827a8f74804f28a390fb9f58b5de3c45d8229996a57105934e417f15"
DRIVERS={"ft25/rebuild.py":"f3e530ee09799b82ec297747f5d00a05b7487a48bb5c25259c88109dad069e65",
         "ft25/rebuild_v2.py":"9639d5d9f7ff2c67441220f9d212026ad7ef176f2a04c62d5d125cb116cb213a"}
ROOT=data.ROOT/("peer_"+PEER[:8]+"_recheck")
RUNS=("first","repeat")
REPORT=data.HERE/"peer_reproduction.json"


def digest_at(path):
    require(path.resolve()==path and path.is_relative_to(ROOT) and path.is_file(),"wrong artifact")
    return fresh.digest(path.read_bytes())


def driver():
    receipt=ROOT/"receipt.json"
    require(digest_at(receipt)==PACKAGE,"changed public drivers")
    package=fresh.read(receipt)
    require(package["ref"]==PEER and set(package["files"])==set(DRIVERS) and
            package["base"]=="research/cloud_ai_runtime/","different public scope")
    for name,sha in DRIVERS.items():
        p=ROOT/"source"/name
        require(digest_at(p)==sha and not p.stat().st_mode & 0o222,"driver changed")
        raw=p.read_bytes()
        require(package["files"][name]==dict(sha256=sha,bytes=len(raw),
                blob=sha1(b"blob "+str(len(raw)).encode()+b"\0"+raw).hexdigest()),"Git object mismatch")
    probe=ROOT/"probe.json"
    require(digest_at(probe)==PROBE and json.loads(probe.read_bytes())==
            dict(driver=2,input_sha256=BASE,before="absent",after="14.2.0"),"compiler probe")
    return package["files"]


def executable(run):
    require(run in RUNS,"unknown output")
    return ROOT/run/"build/target/release/ft25-runtime"


def evidence():
    previous=original.verify()
    drivers=driver()
    expected=dict(driver=2,bytes=1155160,sha256=original.ADVERTISED,input_sha256=BASE,mode="canonical",
                  registry_path_present=True,source_path_present=True,same_bytes=True)
    outputs=[]
    for run in RUNS:
        copy=ROOT/(run+".json")
        receipt=ROOT/run/"receipt.json"
        binary=executable(run)
        require(digest_at(copy)==digest_at(receipt)==PROOF and copy.read_bytes()==receipt.read_bytes()
                and json.loads(receipt.read_bytes())==expected,"changed canonical receipt")
        require(digest_at(binary)==original.ADVERTISED and binary.stat().st_size==expected["bytes"]
                and binary.stat().st_mode & 0o777==0o700,"unexpected controller bytes or permissions")
        outputs.append(binary)
    a,b=outputs
    require(not a.samefile(b) and a.read_bytes()==b.read_bytes() and
            all(not p.samefile(original.EXECUTABLE) for p in outputs) and
            original.LOCAL!=original.ADVERTISED,"independent executable comparison")
    return dict(revision=PEER,drivers=drivers,prior=previous,prior_binary=original.LOCAL,
                probe_sha256=PROBE,receipt_sha256=PROOF,observed=expected,
                independent_builds=len(outputs),byte_identical=True,earlier_mismatch=True,
                execution=False,selected=False,production=False,synthetic_only=True)


def verify():
    result=evidence()
    require(fresh.binary(result)==REPORT.read_bytes(),"independent verification mismatch")
    return fresh.digest(REPORT.read_bytes())


if __name__=="__main__":
    cli=ArgumentParser()
    cli.add_argument("--record",action="store_true")
    if cli.parse_args().record:
        guard.record(REPORT,evidence())
    print("two identical offline peer outputs",verify())
