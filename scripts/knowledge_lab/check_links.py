"""Check the public, pinned WeKnora link repair on a staging copy before using it on new ingests."""
import secrets
import sys
import time

import library
import runtime as rt
from check_notes import duplicate


def inspect(view):
    rows = {p["slug"]:p for p in view["pages"]}
    edges, inbound = library.page_links(view)
    center = next((p["slug"] for p in rows.values() if p["title"]=="银行入账回单"), None)
    relation = {(e["source"], e["target"]) for e in view["graph"]["edges"]}
    def neighbours(links):
        return {a if b==center else b for a,b in links if center in (a,b)}
    center_out={b for a,b in edges if a==center}
    recorded=center_out|{a for a,b in inbound if b==center}
    return dict(pages=len(rows), directed=len(edges), inbound=len(inbound),
                graph=len(relation), extra_graph=len(relation-edges),
                missing=len(edges-inbound), obsolete=len(inbound-edges),
                center_stored=len(recorded), center_explicit=len(neighbours(edges)),
                center_graph=len(neighbours(relation)))


def main():
    rt.check_target()
    tag="facts-"+secrets.token_hex(3)
    root=rt.ROOT/("testlinks"+tag[-6:])
    out=rt.ROOT/"logs"/(tag+".json")
    print(tag,flush=True)
    duplicate(sys.argv[1],root)
    start=time.monotonic()
    with library.own(root):
        base=library.state(root)
        old=library.snapshot(root,base["head"])
        result={"id":tag,"before":inspect(old),"complete":False}
        rt.write(out,result)
        head,folder=library.stage(root,base["head"])
        with library.serve(root,head) as store:
            incoming=library.collect(store,old["documents"])
            if library.integrity(old)!=library.integrity(incoming):
                raise ValueError("Check changed before repair")
            store.api("/knowledgebase/"+store.kb+"/wiki/rebuild-links",{})
            new=library.collect(store,old["documents"])
            result.update(after=inspect(new))
            a,b=library.integrity(old),library.integrity(new)
            scrub=lambda pages:[{k:v for k,v in p.items() if k not in ("in_links","out_links")} for p in pages]
            result["unchanged_pages"]=scrub(a[0])==scrub(b[0])
            result["unchanged_graph"]=a[1:]==b[1:]
            library.preserve_notes(old,new)
            library.check_citations(new)
            rt.write(out,result)
        library.verify_candidate(root,head,new)
        result["cold_verified"]=True
        result["unchanged_pointer"]=library.state(root)==base
        result["complete"]=all(result[key] for key in ("unchanged_pages","unchanged_graph","unchanged_pointer")) and not (
            result["after"]["missing"] or result["after"]["obsolete"])
        result["seconds"]=round(time.monotonic()-start,2)
        rt.write(out,result)
        print(result,flush=True)
        if not result["complete"]:
            raise SystemExit(1)


if __name__=="__main__":
    main()
