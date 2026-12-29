"""Business readback of the new public reference dispatch. Never run the runtime."""
from argparse import ArgumentParser
import json
from pathlib import Path

from .. import transport
from ..engine import require
from ..fresh import binary, digest
from . import guard, peer_package, peer_registered, semantic_delivery as cross, timing

PUBLIC="9e08472a3ef4fde3678d97d568b40ffef2abcd27"
PINS={
    "ab":("328ceb21fd3e36b4f0c765db823cd544a1a4baba","445326e38993d3e55463148962ad85db18569709b53997fc41eceeb34fd74bf2"),
    "ba":("457f2cd31995af2ccec0fcc3d81e55947c884baf","c451d1d210689537c61fbfa4afd8d82aaae42bd66e47b48b26739c23f151dba8"),
}
OUTPUT=Path(__file__).with_name("reference_readback.json")


def experiment(order,raw,registered):
    """Use the same peer reader, then test the added controller and compare the semantic histories."""
    peer_registered.digest_ok(raw,*PINS[order])
    peer_registered.check("registered_"+order,registered)
    current=json.loads(raw)
    before=json.loads(registered)
    archive=json.loads(transport.ARCHIVE.read_bytes())
    bundle=json.loads(peer_package.RECEIPT.read_bytes())["packages"][1]
    require((bundle["ref"],digest(binary(bundle)))==peer_package.PACKAGES[peer_package.HOOKS],
            "changed observer or controller provenance")
    identity=bundle["files"]
    adapter=current["adapter"]
    require(current["name"]=="reference_"+order and current["version"]=="ft25-replay-2" and
            current["identity_encoding"]=="synthetic-order-v1" and
            current["mode"]==adapter["mode"]=="reference" and
            current["checkout"]=={"ab":cross.BA,"ba":cross.AB}[order]
            and current["overall_seconds"]==1800 and current["transport"]==timing.PIN and
            all(before[k]==current[k] for k in ("order","server","pins","cloud2","procedure")) and
            all(current["code"][k]==v["sha256"] for k,v in identity.items()) and
            current["code"]["ft25-runtime"]==adapter["executable"]==peer_package.ADVERTISED,
            "different runtime, input or scope")
    expected=[(key,arm) for key in current["order"] for arm in ("single","two")]
    require(set(current["cases"])==set(archive["cases"])=={"issuer","window"}
            and [(i["case"],i["arm"]) for i in adapter["arms"]]==expected and adapter["bindings"]==4,
            "missing binding")
    workers=current["workers"]
    require(len(workers)==6 and len({w["pid"] for w in workers})==6,"worker alias collision")
    for row in adapter["arms"]:
        key,arm=row["case"],row["arm"]
        measured=current["cases"][key][arm]
        count=measured["review"]["attempted_tool_reads"] if arm=="two" else 0
        require(len([p for p in measured["posts"] if p["path"]!="/tokenize"])==row["responses"] and
                row["calls"]==count,"wrong tool count or missing response")
        require([p["role"] for p in row["placements"]]==
                (["d1-2b"] if arm=="single" else ["d3-nano","qwen35-9b"]),"unexpected role")
        for p in row["placements"]:
            matches=[w for w in workers if w["role"]==p["role"] and w["pid"]==p["pid"]
                     and w["case"]==key and w["arm"]==arm]
            require(len(matches)==1 and len(set(p["mask"]))==5,"unbound placement")
    cases=[]
    for key,old in archive["cases"].items():
        record=current["cases"][key]
        prior=before["cases"][key]
        analytic=peer_registered.inspect(current,key,old)
        result=cross.history(cross.trace(raw)["cases"][key],old,True)
        require(analytic["same_single_d1"] and analytic["matched_prefix"]==7
                and result["first_gate"]==record["two"]["review"]["first_reason"] and
                result["score"] is None and not result["verified"] and not result["adopted"],
                "policy mismatch")
        tools=record["two"]["review"]["tools"]
        older=prior["two"]["review"]["tools"]
        chain=list(zip(older,tools,strict=True))
        matches={field:sum(x[field]==y[field] for x,y in chain) for field in cross.EVIDENCE}
        same=lambda a,b:all(a[f]==b[f] for f in ("name","arguments_sha256","result_sha256"))
        chats=[m for m in record["two"]["posts"] if m["path"]==cross.CHAT]
        cases.append(dict(kind=key,correlation_id="syn-ft25-"+digest(binary([PUBLIC,order,key]))[:20],
                          registered_elapsed_s=str(prior["two"]["elapsed_s"]),chats=len(chats),
                          request_sha256=old["request_sha256"],request_bytes=old["request_bytes"],
                          match_at_same_turn=matches,identical_name_argument_result=sum(same(a,b) for a,b in chain),
                          repeated_arguments=analytic["repeated_arguments"],repeated_results=analytic["repeated_results"],
                          archive_send_prefix=analytic["matched_prefix"],**result))
    return dict(archive=digest(raw),checkout=current["checkout"],registered=digest(registered),
                bindings=adapter["bindings"],executable=adapter["executable"],cases=cases)


def main():
    cli=ArgumentParser()
    cli.add_argument("receipts",type=Path,nargs=4)
    cli.add_argument("--record",action="store_true")
    args=cli.parse_args()
    bodies=[name.read_bytes() for name in args.receipts]
    observed={k:experiment(k,bodies[i],bodies[2+i]) for i,k in enumerate(("ab","ba"))}
    controls=[c for trial in observed.values() for c in trial["cases"]]
    require(len({c["correlation_id"] for c in controls})==4 and
            sum(c["terminal_match"] for c in controls)==2 and
            sorted(c["reason"] for c in controls)==
            ["investigation_reply_invalid"]*2+["proof_failed","review_vote_unmeasured"],
            "unexpected terminal history")
    record=dict(peer=PUBLIC,projection="synthetic-order-v1",observations=observed,
                selected=False,production=False,activation=False,synthetic_only=True,local_inference=False)
    if args.record:
        guard.record(OUTPUT,record)
    if OUTPUT.exists():
        require(binary(record)==OUTPUT.read_bytes(),"changed reference")
    print("public reference matched",digest(binary(record)))


if __name__=="__main__":
    main()
