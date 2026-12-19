"""Verify two native Wiki summaries from ONE long source without an additional model request."""
import json
from pathlib import Path
import re
import secrets
import sys
sys.path.insert(0,str(Path(__file__).resolve().parent))

from accept import text
import agent
from check_notes import duplicate
import evidence
import library
import materials
import notes
import review
import runtime as rt
import vault


def check(label):
    if not re.fullmatch("testlong[a-f0-9]{6}",label):
        raise ValueError("Select a long-document experiment")
    rt.check_target()
    test=rt.ROOT/("testsegments"+secrets.token_hex(3))
    duplicate(label,test)
    report={"complete":False,"sample":label,"workspace":test.name}
    with library.own(test):
        start=library.state(test)
        head=start["head"]
        base=library.snapshot(test,head)
        doc,=base["documents"]
        assert len(doc["parts"])==2
        shown=review.project(base,test/head)
        rows=sorted((p for p in shown["pages"] if p.get("part")),key=lambda p:p["part"])
        assert [p["part"] for p in rows]==[1,2]
        assert set(rows[0]["anchors"][doc["id"]]).isdisjoint(rows[1]["anchors"][doc["id"]])
        assert materials.read_original(test/head,doc)==(rt.ROOT/"samples/extended/archive.txt").read_bytes()
        report["first_last_distinct"]=True
        print(test.name,"distinct physical parts",flush=True)
        cmd=notes.prepare(test,start,dict(title="两段原文对照",aliases=[],
            content="首段 [[archive.txt · 摘要 1]]\n\n末段 [[archive.txt · 摘要 2]]"))
        candidate,change=notes.save(test,start,cmd,lambda *args,**kw:None)
        library.activate(test,start,candidate)
        current=library.state(test)
        v=library.verify_snapshot(test,candidate)
        projection=review.project(v,test/candidate)
        note=next(p for p in projection["pages"] if p["id"]==change["id"])
        assert set(note["out_links"])=={p["slug"] for p in rows}
        backlinks={p["slug"] for p in projection["pages"] if note["slug"] in (p.get("in_links") or [])}
        assert backlinks==set(note["out_links"])
        report["linked_summaries"]=len(backlinks)
        directory=vault.export(test,current["sequence"],projection)
        manifest=rt.read(directory/"manifest.json")
        assert len(manifest["pages"])==len(v["pages"]) and not manifest["unlinked"]
        report["export_pages"]=len(manifest["pages"])
        with library.serve(test,candidate) as service:
            for ident,index in (("BC-3017",0),("XY-7642",1)):
                found=agent.mcp(service,"search_knowledge",{"query":ident,"mode":"keyword","limit":4})
                pairs=evidence.matched_chunks([doc],[json.dumps(text(found))])
                assert any(c["knowledge_id"]==doc["parts"][index]["id"] and ident in c["content"] for _,c in pairs)
        assert library.rollback(test,current)==base
        assert library.restore(test,library.state(test))==v
        report.update(complete=True,cold_mcp=True,rollback=True,restore=True)
        rt.write(rt.ROOT/"logs"/(test.name+".json"),report)
        print("Segment checks",report,flush=True)


if __name__=="__main__":
    check(sys.argv[1])
