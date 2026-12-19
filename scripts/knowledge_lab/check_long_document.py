"""Run one real local 9B long-document workflow without touching a user workspace."""
from pathlib import Path
import json
import secrets
import sys
import time
sys.path.insert(0, str(Path(__file__).resolve().parent))
import agent
import evidence
import library
import materials
import review
import runtime as rt
import vault
from accept import text, fingerprint
from gateway import Provider


def exercise():
    rt.check_target()
    agent.check_runtime()
    label = "testlong" + secrets.token_hex(3)
    root = rt.ROOT / label
    keys = library.seed(root)
    path = rt.ROOT / "logs" / (label + ".json")
    name = "archive.txt"
    source = (rt.ROOT / "samples/extended" / name).read_bytes()
    assert len(source.decode()) > 3500 and b"XY-7642" in source and b"BC-3017" in source
    check = dict(workspace=label, input_bytes=len(source), complete=False, events=[], model=rt.NINE["id"])
    start = time.monotonic()

    def progress(event, **values):
        check["events"].append(dict(event=event, seconds=round(time.monotonic()-start,1), **values))
        rt.write(path,check)
        print(label,event,check["events"][-1]["seconds"],values.get("part",""),values.get("calls",{}).get("wiki",""),flush=True)

    progress("begin")
    calls = []
    try:
        with library.own(root), rt.inference(root,rt.NINE) as chat, rt.inference(root,rt.EMBED) as emb, \
                Provider(chat,emb,keys["key"],keys["port"],rt.NINE["id"]) as provider:
            calls = provider.calls
            view = library.add(root, [(name,source)], provider, progress)
            current = library.state(root)
            folder = root / current["head"]
            public = review.project(view,folder)
            assert len(view["documents"])==len(public["documents"])==1
            doc, = view["documents"]
            assert len(doc["parts"])>=2 and materials.read_original(folder,doc)==source
            assert {x.split("|")[0] for p in public["pages"] for x in p.get("source_refs") or []}=={doc["id"]}
            assert all(0<=n<len(doc["locations"]) for p in public["pages"] for n in p.get("anchors",{}).get(doc["id"],[]))
            check.update(parts=len(doc["parts"]),pages=len(view["pages"]),nodes=len(view["graph"]["nodes"]),
                         edges=len(view["graph"]["edges"]),chunks=len(doc["chunks"]),fingerprint=fingerprint(view))
            with library.serve(root,current["head"]) as store:
                for mark, idx in (("BC-3017",0),("XY-7642",-1)):
                    result=agent.mcp(store,"search_knowledge",{"query":mark,"mode":"keyword","limit":10})
                    matches=evidence.matched_chunks(view["documents"],[json.dumps(text(result))])
                    assert not result.get("isError") and any(mark in c["content"] and
                           c["knowledge_id"] == doc["parts"][idx]["id"] for d,c in matches)
                    progress("confirmed_first" if idx==0 else "confirmed_last")
                assert library.integrity(library.collect(store,[doc]))==library.integrity(view)
                answer, trace=agent.ask(store, provider, "XY-7642 对应的接收窗口是哪里？是否可以确认到账？请列出来源。")
                check["question"] = dict(trace=trace, correct_window="南门三号窗" in answer, limited=bool(
                    ("无法" in answer or "不能" in answer or "未" in answer) and "到账" in answer),
                    verified=doc["id"] in provider.verified_ids)
                progress("question_finished")
            export = vault.export(root, current["sequence"], public)
            check["export_pages"]=len(rt.read(export/"manifest.json")["pages"])
            assert check["export_pages"]==len(view["pages"])
            library.rollback(root,current)
            older=library.state(root)
            assert not older["head"] and not library.snapshot(root,older["head"])["documents"]
            assert fingerprint(library.restore(root,older))==fingerprint(view)
            library.verify_candidate(root,current["head"],view)
            check["roundtrip"]=True
            assert all(check["question"][x] for x in ("correct_window","limited","verified"))
            assert not check["question"]["trace"]["source_guard"]
            check["complete"]=True
            progress("passed")
    finally:
        check["calls"]=[{k:v for k,v in c.items() if k in ("role","ms","code","finish","prompt_tokens",
                       "completion_tokens","transport","error_type")} for c in calls]
        rt.write(path,check)
        print({k:v for k,v in check.items() if k not in ("calls","events","fingerprint")})
        print("Incomplete requests",[c for c in check["calls"] if c.get("code")!=200 or c.get("finish")=="length"][-4:])


if __name__=="__main__":
    exercise()
