"""Exercise the native WeKnora index-first path, later Wiki generation, and full reversal."""
from contextlib import nullcontext
from pathlib import Path
import json
import re
import secrets
import sys
import time
sys.path.insert(0, str(Path(__file__).resolve().parent))
from accept import fingerprint, text
import agent
import evidence
import library
import materials
from gateway import Provider
import review
import runtime as rt

EXAMPLE = ("青杉资料移交.md",
           "# 青杉资料移交记录\n\n交接凭证编号 QS-3274，登记簿标记为 0032。取件窗口为西厅六号窗。"
           "本记录只证明已移交两份纸质清单，无法据此确认款项到账。".encode())


def run(label, compile_now):
    rt.check_target()
    if not re.fullmatch("testindex[a-z0-9]{6}",label):
        raise ValueError("Use a dedicated index test")
    root=rt.ROOT/label
    report=rt.ROOT/"logs"/(label+("-wiki" if compile_now else "-index")+".json")
    if report.exists():
        raise ValueError("A receipt exists for this sample")
    keys=rt.read(root/"private.json") if compile_now else library.seed(root)
    begin=time.monotonic()
    stats={"workspace":label,"compile":compile_now,"events":[],"complete":False}

    def emit(event, **data):
        elapsed=round(time.monotonic()-begin,1)
        stats["events"].append(dict(event=event,elapsed=elapsed,**data))
        rt.write(report,stats)
        print(label,event,elapsed,data.get("calls",{}).get("wiki",""),flush=True)
    emit("start")
    with library.own(root):
        state=library.state(root)
        old=library.snapshot(root,state["head"])
        if compile_now:
            assert len(old["documents"])==1 and old["documents"][0]["index_only"]
        else:
            assert not old["documents"]
        with (rt.inference(root,rt.NINE) if compile_now else nullcontext(None)) as chat, rt.inference(root,rt.EMBED) as emb, \
                Provider(chat,emb,keys["key"],keys["port"],rt.NINE["id"]) as p:
            ident=old["documents"][0]["id"] if compile_now else None
            try:
                view=library.add(root, [] if compile_now else [EXAMPLE], p, emit,
                                 index_only=not compile_now, compile_id=ident)
            finally:
                stats["requests"]=p.summarize()
                rt.write(report,stats)
            assert (p.summarize()["wiki"] > 0)==compile_now
            current=library.state(root)
            assert len(view["documents"])==1
            doc=view["documents"][0]
            assert bool(doc["index_only"])!=compile_now
            assert not compile_now or doc["id"]==ident and any(doc["id"] in
                   [r.split("|")[0] for r in pg.get("source_refs") or []] for pg in view["pages"])
            assert materials.read_original(root/current["head"],doc)==EXAMPLE[1]
            with library.serve(root,current["head"]) as store:
                kb=store.api("/knowledge-bases/"+store.kb)
                assert kb["wiki_config"]["auto_generate"] is True
                for mode in ("keyword","hybrid"):
                    found=agent.mcp(store,"search_knowledge",{"query":"QS-3274","mode":mode,"limit":4})
                    matches=evidence.matched_chunks([doc],[json.dumps(text(found))])
                    assert any("0032" in c["content"] and "西厅六号窗" in c["content"] for d,c in matches)
                    emit("retrieved_"+mode)
            stats.update(pages=len(view["pages"]),docs=len(view["documents"]),edges=len(view["graph"]["edges"]))
            backup=library.rollback(root,current)
            assert fingerprint(old)==fingerprint(backup)
            assert fingerprint(library.restore(root,library.state(root)))==fingerprint(view)
            library.verify_candidate(root,current["head"],view)
            assert review.project(view,root/current["head"])["documents"][0]["name"]==EXAMPLE[0]
            stats.update(complete=True,roundtrip=True)
            emit("verified")
            print("verified",stats["pages"],stats["docs"],stats["edges"],stats["requests"])


if __name__=="__main__":
    run(sys.argv[1] if len(sys.argv)>1 else "testindex"+secrets.token_hex(3),len(sys.argv)>1)
