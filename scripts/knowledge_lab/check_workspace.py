"""Windows-only checks for the selected workspace, using actual page links and isolated metadata."""
from collections import Counter
import hashlib
import json
from pathlib import Path
import re
import secrets
import sys
from tempfile import TemporaryDirectory

import library
import notes
import organize
import offline
import review
import runtime as rt
import vault

def inspect(label):
    rt.check_target()
    if not re.fullmatch("test[a-z0-9]+", label):
        raise ValueError("Synthetic workspace required")
    root = rt.ROOT/label
    tag = "facts-" + secrets.token_hex(3)
    out = rt.ROOT/"logs"/(tag+".json")
    report = {"id":tag,"complete":False,"checks":{}}
    print(tag,flush=True)
    def check(condition, name):
        report["checks"][name] = bool(condition)
        rt.write(out,report)
        if not condition:
            raise ValueError(name)
    with library.own(root):
        before = library.state(root)
        view = library.snapshot(root,before["head"])
        visible = review.project(view,root/before["head"])
        pages = visible["pages"]
        rows = {p["slug"]:p for p in pages}
        ids = [p["id"] for p in pages]
        directed = {(p["slug"], t) for p in pages for t in p.get("out_links") or []
                    if t in rows and t!=p["slug"]}
        inverse = {(t,p["slug"]) for p in pages for t in p.get("in_links") or []
                   if t in rows and t!=p["slug"]}
        edges = {(e["source"],e["target"]) for e in visible["graph"]["edges"]}
        def same_source(pair):
            a,b=map(rows.get,pair)
            get=lambda p:{r.split("|")[0] for r in p.get("source_refs") or []}
            return a["page_type"]=="summary" and bool(get(a) & get(b))
        supplemental=edges-directed
        report["edges"]={"upstream":len(view["graph"]["edges"]),"case_resolved":visible["resolved_links"],
                         "total":len(edges),"explicit":len(directed & edges),"source":sum(map(same_source,supplemental)),
                         "backlink_difference":len(inverse^directed)}
        check(all(map(same_source,supplemental)), "edge_provenance")
        check(all((e["source"],e["target"]) in inverse & directed for e in visible["graph"]["edges"]
                  if e.get("resolved_by")=="ascii_case"),"resolved_in_both_directions")
        check(not any(t not in rows and any(review.folded_slug(s)==t for s in rows)
                      for page in pages for t in page.get("out_links") or []),"no_unique_uppercase_miss")
        check(not directed-edges, "all_explicit_links_visible")
        check(len(edges)==len(visible["graph"]["edges"]),"unique_edges")
        center=next((p for p in pages if p["title"]=="银行入账回单"),None)
        if center:
            ring=lambda links:{b if a==center["slug"] else a for a,b in links if center["slug"] in (a,b)}
            report["center"]={"direct":len(ring(directed)), "including_sources":len(ring(edges))}
            check(ring(directed)|ring(supplemental)==ring(edges),"neighborhood")
        sheet=next((d for d in view["documents"] if d["name"]=="sheet.xlsx"),None)
        if sheet:
            cmd=notes.prepare(root,before,dict(title="整理样例-"+tag[-6:], aliases=[],
                              content="查看 [[sheet.xlsx · 摘要]] 和 [[000872]]。"))
            check(cmd["content"].count("[[")==2 and "[[summary/" in cmd["content"], "resolve_visible_titles")
        with TemporaryDirectory(dir=rt.ROOT/"scratch") as tmp:
            temp=Path(tmp)
            def meta(action, **body):
                return organize.update(temp,pages,dict(action=action,**body))
            def reject(fn,name):
                try:
                    fn()
                except ValueError:
                    check(True,name)
                else:
                    check(False,name)
            check(meta("favorites",ids=ids[:2],on=True)["favorites"]==ids[:2],"favorite_range")
            check(meta("organized",ids=ids[:2],on=True)["organized"]==ids[:2],"organize_range")
            check(meta("archived",id=ids[0],on=True)["archived"]==ids[:1],"archive")
            reject(lambda:meta("archived",ids=[*ids,"absent"],on=True),"reject_unknown_member")
            check(organize.load(temp)["archived"]==ids[:1],"no_partial_metadata")
            check(meta("tags",id=ids[0],tags=["补件","补件"])["tags"][ids[0]]==["补件"],"unique_tags")
            check(meta("saved",query="补件",on=True)["saved"]==["补件"],"saved_search")
            prefs=organize.reading(temp,True,dict(font=16,compact=True,wide=True,model="9b",widths={"nav":203}))
            check(prefs["font"]==16 and prefs==organize.reading(temp,True),"appearance")
            check(set(prefs)=={"font","wide","compact","model","widths","nine"},"reading_no_case_material")
            check(organize.reading(temp,False)["model"]=="4b","unavailable_model_removed")
            reject(lambda:organize.reading(temp,False,{"model":"9b"}),"absent_model_rejected")
            reject(lambda:organize.reading(temp,True,{"widths":{"nav":90}}),"invalid_width_rejected")
            reject(lambda:organize.reading(temp,True,{"saved":["query"]}),"settings_no_content_write")
            check(organize.reading(temp,True)==prefs and organize.load(temp)["saved"]==["补件"],"settings_atomic")
            desk=meta("properties",id=ids[0],values={"状态":"复查","备注":"[[已有标题]]"})
            check(desk["properties"][ids[0]]=={"状态":"复查","备注":"[[已有标题]]"},"custom_property")
            check(not organize.visible(desk,[])["properties"],"hidden_after_rollback")
            folder=vault.export(temp,before["sequence"],visible,desk)
            manifest=rt.read(folder/"manifest.json")
            docs=[(folder/name).read_text("utf8") for name in manifest["pages"]]
            definitions=manifest["types"]
            check(len(docs)==len(pages) and len(definitions)==len({p["page_type"] for p in pages}),
                  "type_notes_not_knowledge_pages")
            check(all(doc.splitlines()[1].removeprefix("type: ")+".md" in definitions for doc in docs),
                  "tolaria_type_resolved")
            check(all(rt.digest(folder/name)==sha and (folder/name).read_text("utf8").startswith("---\ntype: Type\n_icon: ")
                      and (folder/name).read_text("utf8").endswith("# "+Path(name).stem+"\n")
                      for name,sha in definitions.items()),"tolaria_type_bytes")
            check(all(d["locations"] and all(b["where"] and b["text"] for b in d["locations"])
                      for d in visible["documents"]),"source_locations")
            if sheet:
                cells={c["coordinate"]:c["value"] for d in visible["documents"] if d["id"]==sheet["id"]
                       for b in d["locations"] for c in b["cells"]}
                check([cells[k] for k in ("A2","B2","C2")]==["000872","缴存回执","FX-0472"],"reader_exact_cells")
            check(any(r"\u005b\u005b已有标题\u005d\u005d" in doc for doc in docs),
                  "metadata_is_not_a_body_link")
            check(any(all(s in doc for s in ("_archived: true","_organized: true","_favorite: true",
                                              "备注·状态","补件")) for doc in docs),"portable_metadata")
            value=dict(title="草稿",content="尚未完成",aliases=[],id=None,version=None)
            organize.save_draft(temp,before,view,value)
            check(organize.draft(temp,before)==value,"draft_return")
            check(organize.draft(temp,dict(before,sequence=before["sequence"]+1)) is None,"draft_revision")
            reject(lambda:organize.save_draft(temp,before,view,dict(value,id="other")),"draft_bad_owner")
            organize.save_draft(temp,before,view,None)
            check(organize.draft(temp,before) is None,"draft_clear")
        sources={}
        snapshot=offline.projection(root/before["head"],visible,sources)
        check(not any(x["previews"] for x in sources.values()),"no_images_by_default")
        check(all("draft" not in page for page in snapshot["pages"]),"no_unconfirmed_drafts")
        check(all(not set(doc)&{"chunks","parts","engine_sha256"} for doc in snapshot["documents"]),
              "no_engine_context")
        original=offline.MAX_PREVIEWS
        try:
            if any(d["name"].lower().endswith(".pdf") for d in visible["documents"]):
                previews={}
                offline.projection(root/before["head"],visible,previews,previews=True)
                check(all(len(previews[d["id"]]["previews"])==len(d["locations"]) for d in visible["documents"]
                          if d["name"].lower().endswith(".pdf")), "opt_in_preview_pages")
                offline.MAX_PREVIEWS=1
                reject(lambda: offline.projection(root/before["head"],visible,{},previews=True),"fail_oversized_previews")
        finally:
            offline.MAX_PREVIEWS=original
        sentinel='</script><img src="cross-boundary" onerror="alert(1)">'
        html=offline.render([snapshot],sources,[sentinel]).decode()
        check(sentinel not in html and r'\u003c/script>' in html and "connect-src 'none'" in html and
              'http://127.0.0.1:' not in html and "__FTKB_WINDOW__" not in html, "standalone_reader_boundary")
        journal = root/"desktop-events.jsonl"
        events=[json.loads(line) for line in journal.read_text("utf8").splitlines()] if journal.exists() else []
        report.update(sequence=before["sequence"],documents=len(visible["documents"]),pages=len(pages),
                      notes=len(view.get("note_ids", [])),pending=sum(bool(p.get("pending")) for p in pages),
                      events=Counter(e["event"] for e in events),
                      launches=Counter(e["action"] for e in events if e["event"]=="started"),
                      saved=Counter(e.get("action","upload") for e in events if e["event"]=="published"),
                      operations=Counter(e["action"] for e in events if e["event"]=="organized"),
                      submitted=[{k:e.get(k) for k in ("seq","model","chars","context_rows","input_sha256")}
                                 for e in events if e["event"]=="home_ask"],
                      returns=[{k:e.get(k) for k in ("seq","model","sources","guarded","cited")}
                               for e in events if e["event"]=="home_return"],
                      traces=[e["trace"] for e in events if e["event"]=="answered"],
                      failed=[{k:e.get(k) for k in ("kind","stage","reason_code","requests")}
                              for e in events if e["event"]=="worker_error"],
                      cited=[e["sources"] for e in events if e["event"]=="answered"],
                      pdf=[e["page"] for e in events if e["event"]=="pdf_open"],
                      tolaria_opened=sum(bool(e.get("tolaria")) for e in events),
                      bundle=rt.digest(rt.ROOT/"compiled/desk.js"),styles=rt.digest(rt.ROOT/"compiled/desk.css"))
        check(library.state(root)==before,"no_writes_to_trial")
        report["complete"]=True
        rt.write(out,report)
        print(len(report["checks"]),report["edges"], "saved", report["saved"],flush=True)


if __name__=="__main__":
    inspect(sys.argv[1])
