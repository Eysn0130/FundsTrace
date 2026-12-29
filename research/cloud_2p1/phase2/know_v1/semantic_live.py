"""Public controls for real application source and Knowledge Review bindings.

Use the product's post-lookup liveness callback to withdraw the real publication,
without patching the tool, forging results or passing a claim to the model.
"""
from argparse import ArgumentParser
import os
import subprocess
import sys

from .. import composition, fresh, intake, last_reopen
from ..engine import require
from ..fresh import binary, digest
from . import data, guard, raw_preview, semantic, semantic_spec

OUTPUT=data.HERE/"semantic_live.json"


def confirm(case,packet,links,expect):
    raw_preview.verify(case,packet,links)
    decision=semantic.reconstruct(packet)
    require(decision["answer"]==expect["answer"] and decision["original"]==expect["original"] and
            [x["raw"] for x in decision["coverage"]]==[x["sha256"] for x in links],
            "different raw case, column, rival set or exposure")
    return digest(binary(decision))


def no_payment():
    from app import db
    for table in (*last_reopen.CLEARED,"import_source_operations"):
        require(not db.q_raw(f"select 1 from {table} limit 1"),"lookup produced an application effect")


def exercise(case,kind,publication,raw_check):
    from app import analysis_snapshot, db
    from app.services.decisions import knowledge_review, investigate
    from app.services.knowledge import library, lookup
    from . import local_library as lib
    require(lookup.bind(case)==publication,"wrong initial publication")
    title,body=lib.TEXTS[kind]
    revision=analysis_snapshot.revision(case)
    binding=dict(case_id=case,analysis_revision=revision)
    entries={}
    for name in sorted(knowledge_review.NAMES):
        original=lib.verify(case,kind,publication)
        attempt=[]
        withdraw=False

        def live():
            if withdraw:
                attempt.append("before" if not attempt else "after")
                if len(attempt)==2:
                    # ReviewLibrary.read calls live on entry and again after
                    # obtaining the result. Never replace a tool implementation.
                    with publication.publication_lock:
                        require(lookup.bind(case)==publication,"grant moved early")
                        library.rollback(publication.root,library.state(publication.root),engine=None)
            return analysis_snapshot.revision(case)==revision

        reader=knowledge_review.ReviewLibrary()
        tools,schemas=reader.offer(binding,live,{},{})
        require(set(tools)==knowledge_review.NAMES and reader.grant==publication,"unbound host tool")
        tool,=(v for v in investigate.as_review_tools(tools,schemas,binding) if v.name==name)
        request={"query":title} if name=="knowledge_search" else {"ref":title}
        returned,meta=tool.run(request)
        require(not meta["cited"] and not meta["truncated"] and meta["numbers"]["hits"]==1 and
                body in returned and knowledge_review._HINT in returned and
                meta["finding_sha256"]==digest(returned.encode()),"invented citation or lost lookup")
        require(raw_check(),"missing pre-withdrawal proof")

        def deny():
            try:
                tool.run(request)
            except investigate.ReviewToolFailure as exc:
                require(exc.code=="stale" and len(exc.args)==1,"unverified stale response")
            else:
                raise ValueError("withdrawn result released")

        withdraw=True
        deny()
        withdraw=False
        require(attempt==["before","after"] and not lookup.bind(case).head and not reader.current(),
                "wrong withdrawal boundary")
        deny()
        with publication.publication_lock:
            library.activate(publication.root,library.state(publication.root),publication.head)
        active=lookup.bind(case)
        require(active.head==publication.head and active.sequence>publication.sequence and
                lib.verify(case,kind,active)==original and not reader.current(),"old ticket reinstated")
        deny()
        require(raw_check(),"lost original after publication rollback")
        entries[name]=dict(text_sha256=original,returned_sha256=meta["finding_sha256"],
                           original_citations=0,withdrawn_during_use=True,released_after_withdrawal=False,
                           old_grant_rejected=True,identical_bytes_rebound=True)
        publication=active

    reader=knowledge_review.ReviewLibrary()
    tools,schemas=reader.offer(binding,lambda:analysis_snapshot.revision(case)==revision,{},{})
    require(reader.read(binding,{"query":title}).numbers["hits"]==1,"new grant not usable")
    with db.transaction():
        analysis_snapshot.invalidate(case,refresh_source_index=False)
    require(analysis_snapshot.revision(case)!=revision,"no movement")
    for tool in investigate.as_review_tools(tools,schemas,binding):
        try:
            tool.run({"query":title} if tool.name=="knowledge_search" else {"ref":title})
        except investigate.ReviewToolFailure as exc:
            require(exc.code=="stale","unexpected revision denial")
        else:
            raise ValueError("stale revision read")
    with publication.publication_lock:
        library.rollback(publication.root,library.state(publication.root),engine=None)
    require(not lookup.bind(case).head,"rollback did not clear authority")
    no_payment()
    return dict(tools=entries,revision_rejected=True,rollback=True)


def run(folder,after):
    catalog=semantic_spec.load()
    account=fresh.read(folder/"public-bindings.json") if after else {}
    with composition.application(folder,policy="observe") as client:
        from . import local_library as lib
        report={}
        with lib.session(folder) as select:
            for vector in catalog["examples"][:3]:
                key=vector["correlation_id"]
                packet=semantic_spec.packet_for(catalog,vector)
                kind=packet["kind"]
                print("cold" if after else "exercise",kind,flush=True)
                if after:
                    entry=account[key]
                    case,links=entry["case"],entry["links"]
                    require(not select(case).head,"cold restart restored edition")
                    require(confirm(case,packet,links,vector["expect"])==entry["digest"],"cold evidence drift")
                    report[key]=dict(cold_original=True,empty=True)
                else:
                    case=intake.new_case(client)
                    require(not select(case).head,"not empty")
                    links=raw_preview.preview(client,case,packet)
                    proof=confirm(case,packet,links,vector["expect"])
                    publication=lib.publish(case,kind)
                    result=exercise(case,kind,publication,
                                    lambda:confirm(case,packet,links,vector["expect"])==proof)
                    account[key]=dict(case=case,links=links,digest=proof)
                    report[key]=dict(kind=kind,physical_proof=proof,documents=len(links),**result)
                no_payment()
        if not after:
            fresh.save(folder/"public-bindings.json",account)
        fresh.save(folder/("public-cold.json" if after else "public-active.json"),report)


def main():
    os.umask(0o077)
    cli=ArgumentParser()
    choice=cli.add_mutually_exclusive_group()
    choice.add_argument("--worker",nargs=2)
    choice.add_argument("--record",action="store_true")
    args=cli.parse_args()
    if args.worker:
        name,stage=args.worker
        folder=composition.RUNS/name
        composition.check(folder)
        require(stage in ("live","cold"),"unsupported stage")
        return run(folder,stage=="cold")
    folder=composition.create()
    print("application",folder.name,flush=True)
    for stage in ("live","cold"):
        subprocess.run([sys.executable,"-B","-u","-m",__spec__.name,"--worker",folder.name,stage],check=True)
    report=dict(vectors=semantic_spec.VECTORS,source="synthetic local FTS5 edition",
                public=fresh.read(folder/"public-active.json"),cold=fresh.read(folder/"public-cold.json"),
                model_calls=0,model_delivery=False,adoptions=0,**semantic.FLAGS)
    require(len(report["public"])==3 and set(report["public"])==set(report["cold"]),"missing control")
    if args.record:
        guard.record(OUTPUT,report)
    if OUTPUT.exists():
        require(OUTPUT.read_bytes()==binary(report),"different controls")
    print("verified",digest(binary(report)))


if __name__=="__main__":
    main()
