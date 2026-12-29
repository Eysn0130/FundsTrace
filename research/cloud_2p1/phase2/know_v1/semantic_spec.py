"""Conformance against the independent public inputs fixed before the reader.

No nonce, trial, controller, model or live grant. Test clocks and authorities below
exist only to challenge the read boundary. Never assign them application credit.
"""
from argparse import ArgumentParser
from contextlib import contextmanager
from copy import deepcopy
from dataclasses import replace
from pathlib import Path
import json
import subprocess

from ..engine import require
from ..fresh import binary, digest
from . import guard, proposal, semantic as api

HERE=Path(__file__).resolve().parent
VECTORS="46248827e35775e2e543dbd12601dc91e907b3f13190e4c08a995d12ae01c8c6"
REPORT=HERE/"semantic_checks.json"
RULE_FIELDS={"direction":["physical_column","balance_per_book","both_signs","exact_minor_unit"],
             "issuer":["reciprocal_accounts","independent_reference","time_order","rival_census"],
             "window":["opening_balance","all_debits","nonnegative","joint_bounds","manifest"]}
SHARED={"physical_original","case_scope","approval_epoch","revision_moved","exact_minor_unit","withdraw"}


def load():
    raw=(HERE/"semantic_vectors.json").read_bytes()
    require(digest(raw)==VECTORS,"independent expectations changed")
    v=json.loads(raw)
    require(len(set(x["correlation_id"] for x in v["examples"]))==len(v["examples"])==18
            and api.parse(raw)==v and all(proposal.RULES[k]["guard"]==r for k,r in RULE_FIELDS.items()),
            "different declared conformance population")
    return v


def packet_for(data,example):
    packet=deepcopy(data["packets"][example["kind"]])
    for ordinal,row,col,old,new in example["changes"]:
        texts=packet["documents"]
        rows=[r.split(",") for r in texts[ordinal].splitlines()]
        require(rows[row-1][col-1]==old and new!=old,"invalid public substitution")
        rows[row-1][col-1]=new
        texts[ordinal]="".join(",".join(r)+"\n" for r in rows)
    return packet


def sample(label):
    return digest(("public-synthetic-fixture-only/"+label).encode())


class TestAuthority:
    """A local test clock with three read boundaries, never used by product runs."""
    def __init__(self,data,example):
        self.event=example["event"]
        self.packet=packet_for(data,example)
        self.header={k:data[k] for k in ("schema","evidence_revision","operator",
                                         "synthetic_only","production","activation")}
        domain=example["kind"]
        required=SHARED.union(RULE_FIELDS[domain])
        self.header.update(correlation_id=example["correlation_id"],kind=domain,capabilities=sorted(required))
        self.offered=frozenset(required)
        self.grant=dict(purpose="knowledge",scope=dict(session=1,case=2,revision=3,epoch=4,
                                edition=5,grant=6,canvas=0),runtime=api.RUNTIME,
                        source=sample("runtime-source"),permission=sample("permission"))
        if self.event=="wrong_purpose":
            self.grant["purpose"]="pair"
        elif self.event=="unsupported_reader":
            self.header["schema"]="ft25-semantic/91"
        elif self.event=="missing_capability":
            self.offered=self.offered-{"exact_minor_unit"}
        elif self.event=="missing_constraint":
            self.header.pop("evidence_revision")
        self.count=0
        self.ticket=api.Ticket(digest(binary(self.header)),digest(binary(self.packet)),binary(self.grant),
            "1.1",sample("operator"),"knowledge",sample("model"),sample("build"),
            1000,2000,5000,8000,7000)
        self.original=self.ticket
        self.first=api.Live(self.ticket,binary(self.packet),"active",1500,5500)
        self.after=replace(self.first,monotonic_ns=6999)
        if self.event=="edition_expired":
            self.first=replace(self.first,epoch_seconds=2000)
        if self.event=="change_revision":
            scope=dict(self.grant["scope"],revision=4)
            changed=replace(self.ticket,binding=binary(dict(self.grant,scope=scope)))
            self.after=replace(self.after,ticket=changed)
        if self.event=="withdraw_before_release":
            self.after=replace(self.after,status="revoked")
        if self.event=="deadline_at_release":
            self.after=replace(self.after,monotonic_ns=7000)

    @contextmanager
    def live(self):
        self.count+=1
        yield self.first if self.count<3 else self.after

    def run(self,*,side=None):
        return api.inspect(binary(self.header) if side is None else side,self.offered,self.original,self.live)


def refusal(result,reason=None):
    require(result["answer"]=={"status":"withheld"} and result["reason"] and
            (reason is None or result["reason"]==reason) and
            set(result)=={"correlation_id","reason","answer","proposed","verified","adopted","delivered",
                          "production","activation","synthetic_only"} and result["synthetic_only"] is True and
            all(result[k] is False for k in ("verified","proposed","adopted","delivered","production","activation")),
            "invalid release or partial financial evidence")


def inspect(data):
    checks=[]
    for vector in data["examples"]:
        source=TestAuthority(data,vector)
        observation=source.run()
        expected=vector["expect"]
        verdict=observation["answer"]
        require(observation["correlation_id"]==vector["correlation_id"] and
                not any(observation[k] for k in ("adopted","delivered","proposed","production","activation"))
                and observation["synthetic_only"] and api.parse(binary(observation))==observation,
                "incorrect correlation or credit")
        require(all(observation.get(k)==value for k,value in expected.items()),
                "public vector mismatch "+vector["correlation_id"]+" "+str(observation.get("reason")))
        if vector["event"] in ("withdraw_before_release","deadline_at_release","change_revision"):
            require(source.count==3,"did not reach the release boundary")
        if verdict["status"]=="supported":
            require(observation["verified"] is True and source.count==3 and
                    observation["cells"]==sum(m["width"]*m["rows"] for m in observation["coverage"]) and
                    [m["raw"] for m in observation["coverage"]]==
                    [digest(txt.encode()) for txt in source.packet["documents"]],"missing physical source")
        else:
            refusal(observation,expected["reason"])
        checks.append(dict(correlation_id=vector["correlation_id"],kind=vector["kind"],
                           expected=expected["answer"]["status"],verified=observation["verified"],
                           reason=observation.get("reason"),reads=source.count,sha256=digest(binary(observation))))
    return checks


def challenge(data):
    total=0
    for vector in data["examples"][:3]:
        make=lambda:TestAuthority(data,vector)
        for name in make().header:
            context=make()
            del context.header[name]
            refusal(context.run(),"missing_constraint")
            total+=1
        for name in ("schema","operator","evidence_revision"):
            context=make()
            context.header[name]+="-unsupported"
            refusal(context.run(),"unsupported_version")
            total+=1
        for name in ("production","activation","synthetic_only"):
            context=make()
            context.header[name]=int(context.header[name])
            refusal(context.run(),"unsupported_scope")
            total+=1
        for name in make().header["capabilities"]:
            context=make()
            context.offered=context.offered-{name}
            refusal(context.run(),"unsupported_capability")
            total+=1
        for name in make().grant["scope"]:
            context=make()
            updated=deepcopy(context.grant)
            updated["scope"][name]+=1
            context.after=replace(context.after,ticket=replace(context.ticket,binding=binary(updated)))
            refusal(context.run(),"stale")
            total+=1
        for name in ("role","model","source","policy","executable","header","version"):
            context=make()
            context.after=replace(context.after,ticket=replace(context.ticket,**{name:sample("replacement")}))
            refusal(context.run(),"stale")
            total+=1
        for name in ("permission","source","runtime","purpose"):
            context=make()
            other=dict(context.grant,**{name:sample(name+" next")})
            context.after=replace(context.after,ticket=replace(context.ticket,binding=binary(other)))
            refusal(context.run(),"stale")
            total+=1
        for name in ("cancelled","stale","revoked","expired","timeout"):
            context=make()
            context.after=replace(context.after,status=name)
            refusal(context.run(),name)
            total+=1
        for value in (b'{"v":0.1}',b'{"v":NaN}',b'{"v":0,"v":1}',b'{"v":1e0}',b"[]",b"\xff"):
            refusal(make().run(side=value),"malformed")
            total+=1
        context=make()
        context.after=replace(context.after,packet=binary(dict(context.packet,documents=[])))
        refusal(context.run(),"stale")
        context=make()
        context.after=replace(context.after,monotonic_ns=5499)
        refusal(context.run(),"stale")
        context=make()
        context.after=replace(context.after,epoch_seconds=context.ticket.until)
        refusal(context.run(),"expired")
        context=make()
        context.after=replace(context.after,monotonic_ns=context.ticket.end)
        refusal(context.run(),"timeout")
        total+=4
    return total


def revise(authority,*,packet=None,grant=None,**values):
    """Bind before the first use, never repair an existing attempt."""
    if packet is not None:
        values["source"]=digest(binary(packet))
    if grant is not None:
        values["binding"]=binary(grant)
    authority.original=replace(authority.original,**values)
    body=authority.first.packet if packet is None else binary(packet)
    authority.first=replace(authority.first,ticket=authority.original,packet=body)
    authority.after=replace(authority.after,ticket=authority.original,packet=body)


def boundary(data):
    denied=0
    for vector in data["examples"][:3]:
        make=lambda:TestAuthority(data,vector)
        context=make()
        revise(context,version="1.0")
        if vector["kind"]=="direction":
            require(context.run()["answer"]==vector["expect"]["answer"],"prior scope regressed")
        else:
            refusal(context.run(),"unsupported_scope")
            denied+=1
        context=make()
        revise(context,version="1.2")
        refusal(context.run(),"unsupported_version")
        denied+=1
        context=make()
        context.offered=context.offered|{"opaque_extra"}
        require(context.run()["answer"]==vector["expect"]["answer"],"extra inert offer changed decision")
        context=make()
        context.header["capabilities"].append("opaque_extra")
        context.offered=context.offered|{"opaque_extra"}
        refusal(context.run(),"unsupported_capability")
        context=make()
        context.header["capabilities"]*=2
        refusal(context.run(),"malformed")
        context=make()
        context.header["capabilities"].pop()
        refusal(context.run(),"missing_constraint")
        context=make()
        context.header["correlation_id"]="syn-ft25-unbound"
        refusal(context.run(),"stale")
        context=make()
        context.header["answer"]=vector["expect"]["answer"]
        refusal(context.run(),"unsupported_scope")
        denied+=5
        for field in make().packet:
            context=make()
            body=deepcopy(context.packet)
            del body[field]
            revise(context,packet=body)
            refusal(context.run(),"missing_constraint")
            denied+=1
        for field in make().grant:
            context=make()
            grant=deepcopy(context.grant)
            del grant[field]
            revise(context,grant=grant)
            refusal(context.run(),"missing_constraint")
            denied+=1
        for field in make().grant["scope"]:
            for value in (True,-1,1<<64,None):
                context=make()
                grant=deepcopy(context.grant)
                if value is None:
                    del grant["scope"][field]
                else:
                    grant["scope"][field]=value
                revise(context,grant=grant)
                refusal(context.run(),"missing_constraint" if value is None else "unsupported_scope")
                denied+=1
        for name in ("header","source","executable","policy","model"):
            for val in ("0"*64,True,None):
                context=make()
                revise(context,**{name:val})
                refusal(context.run(),"missing_constraint")
                denied+=1
        for value,reason in ((dict(until=173801),"unsupported_scope"),(dict(issued=2000),"unsupported_scope"),
                             (dict(opened=5501),"stale"),(dict(limit=5500),"timeout"),
                             (dict(limit=8001),"unsupported_scope"),(dict(end=1800000005001),"unsupported_scope"),
                             (dict(until=-1),"malformed"),(dict(opened=True),"malformed"),
                             (dict(end=1<<64),"malformed"),(dict(role="pair"),"unsupported_scope")):
            context=make()
            revise(context,**value)
            refusal(context.run(),reason)
            denied+=1
        for thrown,reason in ((TimeoutError(),"timeout"),(subprocess.TimeoutExpired("test",1),"timeout"),
                             (OSError(),"error"),(api.Refusal("revoked"),"revoked"),
                             (api.Refusal("nonpublic failure detail"),"error")):
            context=make()

            @contextmanager
            def failed_close():
                with context.live() as state:
                    yield state
                if context.count==3:
                    raise thrown

            refusal(api.inspect(binary(context.header),context.offered,context.original,failed_close),reason)
            require(context.count==3,"did not invalidate at close")
            denied+=1
        context=make()
        context.after=replace(context.after,epoch_seconds=1499)
        refusal(context.run(),"stale")
        context=make()
        context.after=replace(context.after,ticket=replace(context.ticket,issued=True))
        refusal(context.run(),"stale")
        context=make()
        body=deepcopy(context.packet)
        body["documents"][0]=body["documents"][0].replace("已记账","已撤销",1)
        context.after=replace(context.after,packet=binary(body))
        refusal(context.run(),"stale")
        context=make()
        revise(context,packet=dict(context.packet,edition=True))
        refusal(context.run(),"unsupported_version")
        denied+=4
    return denied


def main():
    args=ArgumentParser()
    args.add_argument("--record",action="store_true")
    args=args.parse_args()
    data=load()
    checks=inspect(data)
    adverse=challenge(data)+boundary(data)
    report=dict(vectors=VECTORS,checks=checks,additional_denials=adverse,
                supported=sum(e["verified"] for e in checks),published_before_reader="28e2b28148339d70232860e573f3d1ae88afb02c",
                inputs={k:digest((HERE/k).read_bytes()) for k in ("SEMANTICS.md","semantic.py","semantic_spec.py")},
                frozen_proof=proposal.ENGINE,model_calls=0,adoptions=0,**api.FLAGS)
    if args.record:
        guard.record(REPORT,report)
    if REPORT.exists():
        require(REPORT.read_bytes()==binary(report),"different report")
    print("public checks",len(checks),"verified",report["supported"],"extra denials",adverse,digest(binary(report)))


if __name__=="__main__":
    main()
