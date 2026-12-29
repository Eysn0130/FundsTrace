"""Publication and single-use experiment boundaries for FT25 independent controls.

No outcome material, raw telemetry export, controller, grant or model selection
by the experiment. The same sealed cohort is used across declared comparisons.
"""
from argparse import ArgumentParser
from collections import Counter
from functools import lru_cache
import json
import os
import re
import secrets

from .. import composition, fresh, transport
from ..engine import require
from ..fresh import binary, digest
from . import data, guard, native_box, peer_recheck, readiness, timing

PLAN=data.HERE/"native_plan.json"
OBSERVED=data.HERE/"native_observations.json"
CHOICE=data.HERE/"runtime_decision.json"
ENROLL=data.ROOT/"native-authorization.json"
QUESTIONS=data.ROOT/"native-v1"/"questions.json"
COMMITMENT="96138f0c0359cc419ed2983fee9affd20a3b1b11be1038de1928bf0dfc09ead1"
AB=("window","issuer")
STAGES=("measure","withdraw","empty")
PROTOCOL="ft25-acceptance/1"
REVIEWED=("native_author.py","native_commitment.json","native_box.py","native_probe.json",
          "peer_build.json","peer_reproduction.json","peer_package.py","peer_recheck.py",
          "raw_application.py","raw_books.py","raw_posting.py","raw_replay.py","raw_integrity.py",
          "raw_assess.py","raw_checks.json","challenge.py","challenge_spec.py","workflow.py",
          "data.py","guard.py","timing.py","native_lock.py","native_facts.py","native_wire.py",
          "native_observation.py","native_assess.py","outcomes.py","outcomes_spec.py",
          "semantic.py","SEMANTICS.md","NATIVE.md","RAW_PROTOCOL.md","ACCEPTANCE.md",
          "native_probe.py","native_spec.py","native_checks.json","native_practice.py","native_practice.json",
          "subject_tap.py","native_calls.py","physical_tools.py","physical_tools.json",
          "raw_summary.py","raw_summary.json","pinned_cut.py","pinned_cut.json",
          "pinned_reverse.py","pinned_reverse.json","peer_registered.py","peer_reference.py",
          "semantic_delivery.py","semantic_delivery.json")
HISTORICAL_DIGEST="048d2f9360b8e9f072f0567f1fe675fa8796f766312ce37612e9c917055c0fc6"


def build():
    identity=guard.build(REVIEWED+native_box.FOLLOW)
    identity.update(mount=digest(binary(native_box.identities())),peer=peer_recheck.verify(),
                    subjects=digest(binary(native_box.identities(measurement=True))))
    return identity


def commitment():
    marker=data.HERE/"native_commitment.json"
    require(digest(marker.read_bytes())==COMMITMENT,"unapproved study")
    body=guard.committed(marker)
    require(body["author"]==digest((data.HERE/"native_author.py").read_bytes())
            and body["positions"]==6 and body["revision"]=="ft25-controls/1","wrong author")
    return body


def original():
    """Regenerate only the public two-case reproducer. Project no archive or answer."""
    from .. import observe, packet_audit
    raw=transport.ARCHIVE.read_bytes()
    require(digest(raw)==timing.PIN,"different transport")
    archive=json.loads(raw)["cases"]
    examples=observe.development()
    fields=("sources","request_sha256","request_bytes","presentation")
    packets={}
    links={}
    for kind in AB:
        sample=examples[kind]
        prior=archive[kind]
        packet_audit.check(prior,sample)
        require(prior["sources"]==sample.identity() and prior["two"]["review"]["stage"]=="native_http_timeout",
                "different public development input")
        packets[kind]=dict(kind=kind,documents=[b.decode() for b in sample.bodies],
                           ids=list(sample.ids),manifest=list(sample.manifest))
        links[kind]={k:prior[k] for k in fields}
    result=dict(kind="historical",order=list(AB),questions=packets,bindings=links)
    require(digest(binary(result))==HISTORICAL_DIGEST,"different public reconstruction")
    return result


def protocol(head):
    return dict(schema=PROTOCOL,source=head,build=build(),commitment=COMMITMENT,
                inputs=commitment()["questions"],positions=6,domains=dict.fromkeys(fresh.POLICY,2),
                original=dict(ref=timing.REVISION,transport=timing.PIN,inputs=HISTORICAL_DIGEST),
                phases=list(STAGES),new_controls=["business","registered"],historical_control="published",
                authorities=dict(synthetic_only=True,production=False,activation=False,manual=False),
                budgets=dict(decision=1800,first=180,blind=360,turn=240,final=180,context=16384),
                selection=dict(disposition=["not_selected","reference","pinned"],
                               requires_public_decision=True,driver=peer_recheck.PEER,
                               executable=peer_recheck.original.ADVERTISED))


def prepare():
    require(not any(p.exists() for p in (ENROLL,PLAN,OBSERVED)),"experiment already prepared")
    head=guard.public_head()
    original()
    receipt=guard.committed(data.HERE/"native_probe.json",head)
    require(receipt["inference"] is False and receipt["models_started"] is False and
            receipt["review_ready"] is True and receipt["control"]==peer_recheck.original.ADVERTISED,
            "wrong projection probe")
    from . import raw_summary
    summary=guard.committed(raw_summary.OUTPUT,head)
    raw_summary.verify(summary)
    checks=guard.committed(data.HERE/"raw_checks.json",head)
    require(checks["physical_records"]==6 and sum(checks["financial"].values())==85
            and sum(checks["mutations"].values())==210,"incomplete open application controls")
    verified=guard.committed(data.HERE/"native_checks.json",head)
    require(digest(binary(verified))=="2ebff5bccde26eebe5798aba57e22ab4d08f0d0a47b9332c811cb079988c09e3"
            and verified["public"]["application"]==digest(binary(summary))
            and verified["public"]["rehearsal"]==digest(binary(guard.committed(data.HERE/"native_practice.json",head)))
            and verified["model_write_credit"]==0 and verified["new_inference"] is False
            and sum(verified["transport"]["checks"].values())==2767
            and sum(verified["faults"]["denials"].values())==70,"wrong control evidence")
    print("publish before use",guard.record(PLAN,protocol(head)))


@lru_cache(maxsize=1)
def locked(head,stamp):
    plan=guard.check_lock(PLAN,head,stamp,build())
    require(binary(plan)==binary(protocol(plan["source"])),"changed native study")
    return plan


def verify():
    saved=fresh.read(ENROLL)
    require(digest(PLAN.read_bytes())==saved["stamp"],"changed plan")
    return locked(saved["published"],saved["stamp"])


def validate_inputs(packets):
    require(type(packets) is dict and len(packets)==6,"missing population")
    for key,item in packets.items():
        require(re.fullmatch("[0-9a-f]{20}",key) and set(item)=={"kind","documents","ids","manifest"}
                and item["kind"] in fresh.POLICY and type(item["documents"]) is list
                and len(item["documents"])==(2 if item["kind"]=="issuer" else 1)
                and all(type(t) is str and t.endswith("\n") for t in item["documents"])
                and type(item["ids"]) is list and item["ids"]==item["manifest"]
                and len(set(item["ids"]))==len(item["ids"])==(3 if item["kind"]=="window" else 0),
                "unregistered input")
    require(Counter(v["kind"] for v in packets.values())==dict.fromkeys(fresh.POLICY,2),"domain census")


def inputs():
    plan=verify()
    packets=fresh.read(QUESTIONS)
    require(digest(binary(packets))==plan["inputs"],"wrong questions")
    validate_inputs(packets)
    return packets


def samples():
    return readiness.samples(inputs())


def authorize():
    require(not ENROLL.exists() and not OBSERVED.exists(),"one experiment only")
    head=guard.public_head()
    plan=guard.committed(PLAN,head)
    stamp=digest(binary(plan))
    require(locked(head,stamp)==plan,"changed source")
    case=composition.create()
    saved=dict(published=head,stamp=stamp,business=case.name,
               **{k:"ft25-"+secrets.token_hex(12) for k in ("registered","historical","controls")})
    fresh.save(ENROLL,saved)
    from . import raw_replay
    raw_replay.enroll(case,"locked")
    require(len(samples())==6 and verify()==plan,"incomplete binding")
    print("six question commitments matched")


def application(group):
    require(group in ("business","registered","historical","controls"),"unsupported treatment")
    verify()
    saved=fresh.read(ENROLL)
    if group=="business":
        dest=composition.RUNS/saved[group]
        composition.check(dest)
        return dest
    require(len({saved[g] for g in ("registered","historical","controls")})==3,"shared application")
    return native_box.scratch(saved[group])


def decision():
    """A handoff may designate exactly one reviewed treatment or none."""
    selected=guard.committed(CHOICE)
    registered=verify()["selection"]
    mode=selected["disposition"]
    require(set(selected)=={"disposition","revision","handoff_sha256","executable","reason","synthetic_only",
                            "production","activation","adapter","plan"} and
            mode in registered["disposition"] and re.fullmatch("[0-9a-f]{40}",selected["revision"])
            and re.fullmatch("[0-9a-f]{64}",selected["handoff_sha256"])
            and selected["plan"]==digest(PLAN.read_bytes()) and selected["synthetic_only"] is True and
            selected["production"] is False and selected["activation"] is False,
            "unverified handoff")
    if mode=="not_selected":
        require(selected["executable"] is selected["adapter"] is None and
                selected["reason"] in ("no_candidate","incompatible","failed_acceptance","unavailable"),
                "unregistered exclusion")
    else:
        peer=peer_recheck.original
        require(selected["executable"]==registered["executable"] and
                selected["adapter"]==peer.PACKAGES[peer.HOOKS][1] and
                selected["reason"]=="peer_selected","unverified candidate")
    return selected


def cohort(group):
    if group=="registered":
        mode="registered"
    else:
        require(group in ("controls","historical"),"bad comparison")
        mode=decision()["disposition"]
        require(mode in ("reference","pinned"),"no approved treatment")
    if group=="historical":
        return dict(**original(),mode=mode)
    controls=inputs()
    return dict(kind="controls",order=sorted(controls),questions=controls,mode=mode)


def check_permit(folder,stage,mode):
    require(not OBSERVED.exists() and stage in STAGES,"frozen or unknown stage")
    group,=(v for v in ("registered","historical","controls") if application(v)==folder)
    raw=fresh.read(folder/"questions.json")
    require(binary(raw)==binary(cohort(group)) and mode==raw["mode"],"different sealed input")
    require(not (folder/(stage+"-start.json")).exists(),"no duplicate execution")
    for name in STAGES[:STAGES.index(stage)]:
        start=fresh.read(folder/(name+"-start.json"))
        end=fresh.read(folder/(name+"-exit.json"))
        require(end["exit"]==0 and end["cases"]==digest(binary(raw)) and
                all(end[k]==v for k,v in start.items()),"unsuccessful predecessor")


def experiment(group):
    require(not OBSERVED.exists(),"observations closed")
    guard.public_head()
    locked.cache_clear()
    done=fresh.read(application("business")/"observations.json")
    from . import raw_replay, raw_integrity
    require(done==raw_replay.entries(application("business")),"unverified deterministic comparison")
    raw_integrity.census(samples(),done)
    if group!="registered":
        guard.committed(CHOICE,guard.public_head())
        require(fresh.read(application("registered")/"empty-exit.json")["exit"]==0,"incomplete registered cohort")
    body=cohort(group)
    folder=application(group)
    if not folder.exists():
        native_box.create(folder.name[4:])
        fresh.save(folder/"questions.json",body)
    require(fresh.read(folder/"questions.json")==body,"another application")
    for stage in STAGES:
        path=folder/(stage+"-exit.json")
        if not path.exists():
            native_box.execute(folder,stage,body["mode"])
        require(fresh.read(path)["exit"]==0,"failed experiment")
    print("finished",group)


def main():
    os.umask(0o077)
    cli=ArgumentParser()
    opt=cli.add_mutually_exclusive_group(required=True)
    opt.add_argument("--prepare",action="store_true")
    opt.add_argument("--authorize",action="store_true")
    opt.add_argument("--business",choices=("apply","cold","revoked","empty"))
    opt.add_argument("--measure",choices=("registered","historical","controls"))
    opt.add_argument("--observe",action="store_true")
    args=cli.parse_args()
    if args.prepare:
        return prepare()
    if args.authorize:
        return authorize()
    if args.business:
        from . import raw_replay
        require(not OBSERVED.exists(),"study closed")
        return raw_replay.run(application("business"),begin=args.business)
    if args.measure:
        return experiment(args.measure)
    from . import native_observation
    native_observation.publish()


if __name__=="__main__":
    main()
