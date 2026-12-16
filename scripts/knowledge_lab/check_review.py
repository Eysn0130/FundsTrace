"""End-to-end verification of excerpt decisions in a copy of the synthetic trial."""
from pathlib import Path
import secrets
import sys
sys.path.insert(0,str(Path(__file__).resolve().parent))
from accept import fingerprint
from check_notes import duplicate
import library
import review
import runtime as rt
import vault


def run(label):
    rt.check_target()
    workspace=rt.ROOT/("testdecision"+secrets.token_hex(3))
    duplicate(label,workspace)
    receipt=rt.ROOT/"logs"/(workspace.name+".json")
    with library.own(workspace):
        before=library.state(workspace)
        view=library.snapshot(workspace,before["head"])
        previous=review.project(view,workspace/before["head"])
        reviewed=next((p for p in previous["pages"] if p.get("reviewed")),None)
        selected=reviewed or next(p for p in previous["pages"] if p.get("pending"))
        result={"complete":False,"prior":before["sequence"],"verified_prior_decision":bool(reviewed)}
        print(workspace.name,"loaded reviewed",bool(reviewed),"seq",before["sequence"],flush=True)
        def find(pages):
            return next(p for p in pages["pages"] if p["id"]==selected["id"])
        for on in (not bool(reviewed),bool(reviewed)):
            start=library.state(workspace)
            head,change=library.resolve_page(workspace,start,selected["id"],on,lambda *args,**kwargs:None)
            library.activate(workspace,start,head)
            fresh=library.snapshot(workspace,head)
            assert fingerprint(fresh)==fingerprint(view)
            shown=review.project(fresh,workspace/head)
            current=find(shown)
            assert current["reviewed"]==on and current["pending"]!=on and current["content"]==selected["content"]
            if on:
                amended=library.snapshot(workspace,head)
                find(amended)["version"]+=1
                assert find(review.project(amended,workspace/head))["pending"]
                folder=vault.export(workspace,start["sequence"]+1,shown)
                exported="\n".join(p.read_text("utf8") for p in folder.glob("*.md"))
                assert current["draft"] not in exported and "已决定只保留原文摘录" in exported
            print("verified",change["kind"],"original content unchanged",flush=True)
        after=library.state(workspace)
        # A damaged binding passes SQLite's structural check but cannot serve Agent queries.
        binding=workspace/before["head"]/"binding.json"
        held=binding.with_name("binding.check-copy")
        binding.rename(held)
        try:
            try:
                library.rollback(workspace,after,2)
            except ValueError:
                assert library.state(workspace)==after
                result["refused_missing_binding"]=True
            else:
                raise AssertionError("Selected a revision that cannot be opened by WeKnora")
        finally:
            held.rename(binding)
        restored=library.rollback(workspace,after,2)
        assert restored==view and library.state(workspace)["head"]==before["head"]
        pending=library.state(workspace)
        original=workspace/pending["undone"][0]/"originals"/view["documents"][0]["sha256"]
        hidden=original.with_suffix(".disabled")
        original.rename(hidden)
        try:
            try:
                library.restore(workspace,pending)
            except ValueError:
                assert library.state(workspace)==pending
                result["refused_missing_original"]=True
            else:
                raise AssertionError("Restored a revision without original bytes")
        finally:
            hidden.rename(original)
        library.verify_candidate(workspace,pending["head"],restored)
        # A new publication after undo must keep the old future selectable.
        previous_chain=after["lineage"]
        replacement,_=library.resolve_page(workspace,pending,selected["id"],not bool(reviewed),lambda *a,**kw:None)
        library.activate(workspace,pending,replacement)
        new=library.state(workspace)
        assert not new.get("undone") and new["branches"][-1]["lineage"]==previous_chain
        library.select_branch(workspace, new, new["branches"][-1]["number"])
        reopened=library.state(workspace)
        assert reopened["lineage"]==previous_chain and reopened["sequence"]==new["sequence"]+1
        library.select_branch(workspace,reopened,reopened["branches"][-1]["number"])
        assert library.state(workspace)["head"]==replacement
        result["branch_roundtrip"]=True
        result.update(complete=True,review_reopen=True,reset_on_version=True,safe_export=True,unchanged_content=True,
                      rollback=True,workspace=workspace.name)
        rt.write(receipt,result)
        print("Decision checks passed",flush=True)


if __name__=="__main__":
    run(sys.argv[1])
