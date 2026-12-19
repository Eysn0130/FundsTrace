"""Exercise desktop writes in one throw-away workspace, including a failed diagnostic stream."""
from pathlib import Path
import secrets
import sys
import time

sys.path.insert(0, str(Path(__file__).resolve().parent))
from check_scopes import workspace
import library
import runtime as rt


def check():
    rt.check_target()
    label = "testreceipt" + secrets.token_hex(3)
    root = rt.ROOT / label
    library.seed(root)
    # On Windows opening this directory for append always fails. Neither the
    # new library nor the test reads or truncates a pre-existing journal.
    (root / "desktop-events.jsonl").mkdir()
    prefix = "/__lab/knowledge/"
    checks = []

    def expect(ok, what):
        if not ok:
            raise AssertionError(what)
        checks.append(what)
        print("OK", what, flush=True)

    print(label, flush=True)
    with workspace(label) as (client, case, _):
        def post(op, request, code=200):
            response = client.post(prefix + op, json=request)
            assert response.status_code == code, (op, response.status_code)
            return response.json()

        def open_window():
            compiled = (rt.ROOT / "compiled/desk.js").read_text("utf8")
            left, right = compiled.split("__FTKB_WINDOW__")
            current = client.get(prefix+"rail.js").text
            assert current.startswith(left) and current.endswith(right)
            return post("bind",dict(window=current[len(left):-len(right)],case=case,generation=1,request=1,scope="case"))

        def start(session,seq,title):
            params = dict(session=session,seq=seq)
            result = post("note",dict(**params,title=title,content="合成笔记 · 原文不变",aliases=[]))
            assert result["started"]
            return params

        def commit(params):
            deadline = time.monotonic()+90
            while time.monotonic() < deadline:
                current = post("status",params)
                if not current["busy"]:
                    assert current["event"] == "published" and current["diagnostics_unavailable"]
                    return current["manifest"]
                time.sleep(.2)
            raise TimeoutError("The app remained busy")

        fresh = open_window()
        expect(fresh["diagnostics_unavailable"] and fresh["seq"]==0, "diagnostic_failure_visible")
        active = commit(start(fresh["session"],0,"第一篇"))
        before = library.state(root)
        expect(active["seq"] == before["sequence"] == 1 and active["view"]["pages"][0]["title"] == "第一篇",
               "started_published_without_journal")
        again = open_window()
        expect(again["seq"]==1 and again["view"]["pages"]==active["view"]["pages"],"publication_reopen")
        session = again["session"]
        undone = post("rollback",dict(session=session,seq=1))
        expect(undone["diagnostics_unavailable"] and not undone["view"]["pages"] and
               undone["seq"]==library.state(root)["sequence"]==2,"rollback_without_journal")
        again = open_window()
        expect(again["seq"]==2 and again["restorable"]==1 and not again["view"]["pages"],"rollback_reopen")
        session = again["session"]
        restored = post("restore",dict(session=session,seq=2))
        expect(restored["seq"]==3 and restored["view"]["pages"]==active["view"]["pages"],"restore_exact")
        post("rollback",dict(session=session,seq=3))
        branch = commit(start(session,4,"第二篇"))
        expect(branch["seq"]==5 and len(branch["branches"])==1,"alternate_publication")
        prior = root / before["head"] / "view.json"
        held = prior.with_suffix(".held")
        prior.rename(held)
        try:
            other = open_window()
            expect(other["seq"]==5 and other["branches"][0].get("unavailable") and
                   other["view"]["pages"][0]["title"]=="第二篇","damaged_branch_isolated")
            params = dict(session=other["session"],seq=5)
            post("branch",dict(**params,number=other["branches"][0]["number"]),409)
            expect(library.state(root)["sequence"]==5,"missing_branch_refused")
        finally:
            held.rename(prior)
        final = open_window()
        expect(not final["branches"][0].get("unavailable") and final["seq"]==5,"recovered_branch_visible")
        before_cancel = library.state(root)
        params = start(final["session"],5,"临时稿")
        task = post("status",params)
        deadline = time.monotonic()+30
        while not list(root.glob(".preparing-*.json")) and time.monotonic()<deadline:
            time.sleep(.025)
        assert task["busy"] and list(root.glob(".preparing-*.json"))
        post("cancel",dict(**params,run=task["run"]))
        deadline = time.monotonic()+15
        while list(root.glob(".preparing-*.json")) and time.monotonic()<deadline:
            time.sleep(.1)
        expect(not list(root.glob(".preparing-*.json")) and library.state(root)==before_cancel and
               not post("status",params)["busy"], "cancel_during_copy_did_not_publish")
    with library.own(root):
        version = library.state(root)
        verified = library.verify_snapshot(root,version["head"])
        expect(version==before_cancel and verified["pages"][0]["title"]=="第二篇" and
               len(list(root.glob("edition-*")))==2, "cold_open_and_no_interrupted_directory")
    rt.write(rt.ROOT / "logs" / (label+".json"), dict(workspace=label,complete=True,checks=checks))
    print("Desktop transaction checks passed",len(checks))


if __name__=="__main__":
    check()
