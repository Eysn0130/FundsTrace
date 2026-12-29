"""Exercise actual queue and MCP reads on two nearly identical physical columns.

The open source generator defines both signed histories before the question is
posed. Test the result in both orders and the genuinely ambiguous control.
No model, test key, learned preference or write authority is involved.
"""
from argparse import ArgumentParser
from decimal import Decimal,localcontext
import os

from .. import adversaries, composition, intake
from ..engine import require
from ..fresh import binary, digest
from . import data, guard

OUTPUT=data.HERE/"physical_tools.json"


def document(correct):
    require(correct in (3,8,None),"unregistered control")
    demo=adversaries.precise(811219)
    lines=[list(demo.header)+["渠道记号"]]
    for i,row in enumerate(demo.rows,1):
        latest=row[2]
        if i==len(demo.rows) and correct:
            latest="借" if latest=="贷" else "贷"
        original=list(row)+[latest]
        if correct==8:
            original[2],original[7]=original[7],original[2]
        lines.append(original)
    return ("\n".join(",".join(r) for r in lines)+"\n").encode()


def from_balances(body):
    """All original cells, literal account identity and independent decimal math."""
    rows=[r.split(",") for r in body.decode().splitlines()[1:]]
    failures={3:[],8:[]}
    books={}
    with localcontext() as context:
        context.prec=80
        for number,row in enumerate(rows,2):
            total=Decimal(row[1])
            before,after=Decimal(row[6]),Decimal(row[3])
            require(abs(after-before)==total>0 and all(x.as_tuple().exponent==-2 for x in (before,after,total)),
                    "inexact movement")
            books.setdefault((row[4],row[5]),[]).append((row[0],before,after))
            for k in failures:
                if row[k-1]!=("贷" if after>before else "借"):
                    failures[k].append(number)
    for work in books.values():
        history=sorted(work)
        require(all(a[0]<b[0] and a[2]==b[1] for a,b in zip(history,history[1:])),"broken history")
    require(len(books)==2 and len(rows)==16,"incomplete open vector")
    return failures


def run(client,correct):
    from app import db,analysis_snapshot
    from app.services.decisions import evidence, evidence_import as source, import_queue as queue, investigate
    body=document(correct)
    case=intake.new_case(client)
    view=intake.preview(client,case,body,"deposit.csv")
    uid=view["import_id"]
    layout=queue._layout(case,uid,view)
    plan,_=queue.plan(case,uid,view,layout=layout)
    task,=[v for v in plan if v[1][2]=="C3" and "direction" in v[3]["fields"]]
    _,(member,header,_),cols,scope,_=task
    group=queue._region_binding(case,uid,scope)
    ask=queue._question(3,cols,scope["fields"],header,scope["sample_rows"],
                       region_fields=scope["region_fields"] if scope["fields"]!=scope["region_fields"] else None)
    require(not isinstance(ask,str) and {3,8}<=ask.review_columns,"second column not legitimately available")
    group["columns"]=sorted(ask.review_columns)
    last=group["region_last_row"]
    require(header==1 and last==17 and max(scope["sample_rows"])<last and
            group["source_sha256"]==digest(body),"missing unseen tail")
    revision=analysis_snapshot.revision(case)
    active=True

    def live(binding):
        if (not active or {k:v for k,v in binding.items() if k!="seen"}!=group or
                analysis_snapshot.revision(case)!=revision or
                not queue._live(case,uid,group["preview_revision"],group["source_sha256"])):
            raise evidence.Unavailable("stale")

    cell=queue._column_tool(group,ask.review_columns,live,layout[4][member,header],scope["sample_rows"])
    tools={n:source.TOOLS[n] for n in ("column_profile","direction_balance","compare_columns")}
    schemas={n:source.schema(n,group["columns"]) for n in tools}
    tools["column_cell"]=cell
    schemas["column_cell"]=cell.target_schema
    api={v.name:v for v in investigate.as_review_tools(tools,schemas,group)}
    require(set(api)==set(tools),"different tool set")

    def invoke(name,target):
        live(group)
        text,meta=api[name].run(target)
        live(group)
        require(meta["finding_sha256"]==digest(text.encode()) and meta["tool"]==name,"unmatched receipt")
        return meta

    result={}
    proof=from_balances(body)
    for c,other in ((3,8),(8,3)):
        info={}
        for tool in ("column_profile","direction_balance","column_cell"):
            target={"column":c}
            if tool=="column_cell":
                target["row"]=last
            meta=invoke(tool,target)
            reader=tools[tool].run(group,target)
            require(digest(reader.text.encode())==meta["finding_sha256"] and
                    not source.shows_column(reader,group,other),"cited the wrong column")
            if tool=="column_cell":
                value=body.decode().splitlines()[-1].split(",")[c-1]
                require(value in reader.text and tuple(reader.cited)==((member,header,c),(member,last,c))
                        and not meta["truncated"] and source.shows_column(reader,group,c),"wrong physical tail")
            else:
                require(meta["numbers"]["rows"]==16,"tool sampled only a prefix")
            info[tool]=dict(sha256=meta["finding_sha256"],truncated=meta["truncated"],
                            shows_requested=source.shows_column(reader,group,c))
        result[str(c)]=dict(reads=info,contradictions=proof[c])
    compared=invoke("compare_columns",{"column":3,"other":8})
    detail=compared["numbers"]
    require(detail["rows"]==16 and detail["differ_rows"]==int(correct is not None)
            and detail["same_rows"]==16-int(correct is not None)
            and detail.get("first_differ_row")== (last if correct else None),"bad comparison")
    require(all(result["3"]["reads"][k]["sha256"]!=result["8"]["reads"][k]["sha256"]
                for k in result["3"]["reads"]),"indistinguishable responses")
    candidates=[k for k,conflicts in proof.items() if not conflicts]
    require(candidates==([correct] if correct else [3,8]),"unjustified exclusion")
    active=False
    try:
        api["column_cell"].run({"row":last,"column":3})
    except investigate.ReviewToolFailure as exc:
        require(exc.code=="stale","wrong revocation code")
    else:
        raise ValueError("retired read")
    require(not db.q_raw("select 1 from flows where case_id=?",[case]) and
            not db.q_raw("select 1 from import_column_decisions where import_id=?",[uid]),"unexpected decision")
    return dict(source=digest(body),rows=16,tail=last,sampled=len(scope["sample_rows"]),
                comparison=compared["finding_sha256"],first_difference=detail.get("first_differ_row"),
                candidates=candidates,evidence=result,withdrawn=True,selected=correct)


def main():
    os.umask(0o077)
    cli=ArgumentParser()
    cli.add_argument("--record",action="store_true")
    args=cli.parse_args()
    folder=composition.create()
    print("application",folder.name,flush=True)
    with composition.application(folder,policy="observe") as client:
        observed=[run(client,c) for c in (3,8,None)]
    report=dict(positions=observed,source="public-column-tail-v1",inference=False,adoptions=0,
                activation=False,production=False,synthetic_only=True)
    if args.record:
        guard.record(OUTPUT,report)
    if OUTPUT.exists():
        require(OUTPUT.read_bytes()==binary(report),"column readback changed")
    print("verified",digest(binary(report)))


if __name__=="__main__":
    main()
