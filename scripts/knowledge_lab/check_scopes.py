"""Exercise the real source extension in a disposable synthetic DuckDB on the 32 GiB host."""
from contextlib import contextmanager
from pathlib import Path
import json
import os
import re
import secrets
import sys
import tempfile
import time
from uuid import uuid4
sys.path.insert(0,str(Path(__file__).resolve().parent))
from fastapi import FastAPI
from fastapi.testclient import TestClient
import runtime as rt
import library
import agent
import evidence
from accept import text


@contextmanager
def workspace(label):
    with tempfile.TemporaryDirectory(dir=rt.ROOT/"scratch", ignore_cleanup_errors=True) as temp:
        os.environ.update(FUND_DATA_DIR=temp, FTKB_SAMPLE=label, MPLCONFIGDIR=str(Path(temp)/"plot"))
        os.chdir(rt.ROOT/"host")
        from app import db
        import knowledge_surface
        app=FastAPI()
        assert db.DB_PATH==Path(temp)/"fund.duckdb"
        case=str(db.q("insert into cases(name) values (?) returning id",[knowledge_surface.SAMPLE_NAME])[0]["id"])
        other=str(db.q("insert into cases(name) values (?) returning id",["合成隔离核对"])[0]["id"])
        knowledge_surface.attach(app)
        try:
            with TestClient(app) as api:
                yield api,case,other
        finally:
            app.state.knowledge_owner.close()
            app.state.general_owner.close()
            db._con.close()


def check():
    rt.check_target()
    label="testscope"+secrets.token_hex(3)
    root=rt.ROOT/label
    library.seed(root)
    path=rt.ROOT/"logs"/(label+".json")
    report={"workspace":label,"checks":[],"complete":False}
    print(label,flush=True)
    def passed(name,condition):
        if not condition:
            raise AssertionError(name)
        report["checks"].append(name)
        rt.write(path,report)
        print("OK",name,flush=True)
    prefix="/__lab/knowledge/"
    # The same file name and identifier deliberately mean different things in different scopes.
    originals = {"case":"登记号 QZ-8267，申请人递交了蓝色清单，签收位置为东楼二号窗。只确认纸质材料的交接。",
                 "general":"登记号 QZ-8267 描述的是通用的填写范例。样例中使用绿色清单，填写地点是西楼五号窗。"}
    with workspace(label) as (client,case,other):
        def send(op,body,status=200,**kwargs):
            result=client.post(prefix+op,json=body,**kwargs)
            assert result.status_code==status,(op,result.status_code)
            return result.json()
        def window():
            entry=client.get(prefix+"rail.js")
            assert entry.status_code==200
            template=(rt.ROOT/"compiled/desk.js").read_text("utf-8")
            left,right=template.split("__FTKB_WINDOW__")
            assert entry.text.startswith(left) and entry.text.endswith(right), "Unexpected window script"
            realm=entry.text[len(left):len(entry.text)-len(right)]
            assert re.fullmatch(r"[a-f0-9]{32}",realm), "Invalid window marker"
            return realm
        epoch=window()
        def bind(n,scope="case",c=case,**kwargs):
            return send("bind",{"case":c,"window":epoch,"generation":1,"request":n,"scope":scope},**kwargs)
        def access(state):
            return {"seq":state["seq"],"session":state["session"]}
        def plan(state,raw):
            result=client.post(prefix+"plan",data=access(state),files=[("documents",("guide.txt",raw,"text/plain"))])
            assert result.status_code==200,("plan",result.status_code)
            return result.json()
        def await_publish(state,route):
            deadline=time.monotonic()+200
            while time.monotonic()<deadline:
                current=send("status",access(state))
                if not current["busy"]:
                    assert current["event"]=="published",(route,current.get("reason"))
                    return {**state,**current["manifest"]}
                time.sleep(.85)
            raise TimeoutError("Indexing")
        def ingest(state,scope):
            pre=plan(state,originals[scope].encode())
            assert not pre["items"][0].get("error")
            body={**access(state),"ticket":pre["ticket"],"selected":[0],"model":"4b","index_only":True}
            send("upload",{**body,"selected":[0,0]},409)
            send("upload",body)
            result=await_publish(state,scope)
            passed(scope+"_same_name_exclusive",result["scope"]==scope and not result["view"]["pages"] and
                   originals[scope] in str(result["view"]) and originals[{"general":"case","case":"general"}[scope]]
                   not in str(result["view"]))
            send("upload",body,409)
            return result
        send("home",{"op":"catalog","case":case},403)
        send("home",{"op":"catalog","case":case},403,headers={"x-ftkb-owner":"desktop-main","origin":"https://example.invalid"})
        passed("reject_renderer_home_query",True)
        first=bind(1)
        bind(1,status=409)
        mixed=client.post(prefix+"plan",data=access(first),files=[
            ("documents",("wrong.pdf",originals["case"].encode(),"application/pdf")),
            ("documents",("guide.txt",originals["case"].encode(),"text/plain")),
            ("documents",("empty.txt",b"","text/plain")),
            ("documents",("extra.txt",originals["case"].encode(),"text/plain"))])
        passed("invalid_first_does_not_reserve_hash",mixed.status_code==200 and
               [bool(x.get("error")) for x in mixed.json()["items"]]==[True,False,True,True])
        pending=plan(first,originals["case"].encode())
        bind(2,"unknown",status=400)
        second=bind(3,"general")
        send("source",{**access(first),"id":"unknown"},409)
        send("upload",{**access(second),"ticket":pending["ticket"],"selected":[0],"model":"4b","index_only":True},409)
        passed("old_session_and_ticket_refused",not second["view"]["documents"])
        trial=ingest(bind(4),"case")
        first_doc=trial["view"]["documents"][0]
        passed("published_lease_closed",not list(root.glob(".preparing-*.json")) and
               not any((root/name/".preparing.json").exists() for name in library.state(root)["lineage"]))
        duplicate=plan(trial,originals["case"].encode())
        passed("duplicate_refused",bool(duplicate["items"][0].get("error")))
        second=ingest(bind(5,"general"),"general")
        second_doc=second["view"]["documents"][0]
        send("source",{**access(second),"id":first_doc["id"]},404)
        send("source",{**access(trial),"id":first_doc["id"]},409)
        passed("different_id_same_revision",trial["seq"]==second["seq"] and first_doc["id"]!=second_doc["id"])
        stale=bind(6,"case",other)
        send("status",access(second),409)
        passed("other_case_denied",stale=={"allowed":False})
        case_again=bind(7)
        send("source",{**access(case_again),"id":second_doc["id"]},404)
        reading=send("source",{**access(case_again),"id":first_doc["id"]})
        passed("selected_original_only",reading["blocks"][0]["text"]==originals["case"])
        from html.parser import HTMLParser
        class Snapshot(HTMLParser):
            collecting=False
            data=""
            def handle_starttag(self,tag,attrs):
                self.collecting=tag=="script" and dict(attrs).get("id")=="snapshot"
            def handle_endtag(self,tag):
                if tag=="script":
                    self.collecting=False
            def handle_data(self,data):
                if self.collecting:
                    self.data+=data
        info=send("export",{**access(case_again),"reader":True})
        exported=Snapshot()
        exported.feed((rt.ROOT/info["folder"]).read_text("utf-8"))
        packet=json.loads(exported.data)
        passed("indexed_reader_only_its_scope",info["reader"] and info["count"]==0 and info["files"]==1 and
               not info["previews"] and list(packet["sources"])==[first_doc["id"]] and
               packet["sources"][first_doc["id"]]["blocks"][0]["text"]==originals["case"] and
               originals["general"] not in str(packet))
        withdrawn=send("rollback",access(case_again))
        send("export",{**access(case_again),"reader":True,"previews":True},409)
        passed("stale_export_refused",not withdrawn["view"]["documents"])
        sizes=send("usage",access(withdrawn | {"session":case_again["session"]}))
        passed("undone_counts_only_as_history",sizes["versions"]==1 and sizes["active"]==0 and sizes["history"]>0)
        gen=bind(8,"general")
        sizes=send("usage",access(gen))
        passed("other_scope_not_counted",sizes["versions"]==1 and sizes["history"]==0 and sizes["active"]>0)
        passed("independent_rollback",not withdrawn["view"]["documents"] and len(gen["view"]["documents"])==1)
        restored=send("restore",access(bind(9)))
        passed("restore_exact",restored["view"]["documents"][0]["sha256"]==first_doc["sha256"])
        epoch=window()
        send("status",access(case_again),409)
        restored_state=bind(1)
        passed("new_window_refresh",restored_state["seq"]==restored["seq"])
        if "--ask" in sys.argv:
            agent.check_runtime()
            for scope,expected,wrong in [("case","蓝色","绿色"),("general","绿色","蓝色")]:
                base={"case":case,"scope":scope,"id":str(uuid4())}
                def request(op,**extra):
                    return send("home",{**base,"op":op,**extra},headers={"x-ftkb-owner":"desktop-main"})
                start=request("start",model="9b",question="QZ-8267 材料的清单是什么颜色？列出出处。",skipped=0)
                assert start.get("busy")
                deadline=time.monotonic()+540
                while time.monotonic()<deadline:
                    reply=request("status")
                    if not reply.get("busy"):
                        break
                    time.sleep(1.5)
                passed("DSH_"+scope,reply.get("scope")==scope and expected in reply["text"] and
                       wrong not in reply["text"] and len(reply["references"])==1)
                loc=reply["references"][0]["position"]
                passed("position_"+scope,loc[0]==0 and originals[scope][loc[1]:loc[2]]=="QZ-8267")
    for scope in originals:
        folder=root if scope=="case" else rt.ROOT/(label+"general")
        with library.own(folder):
            version=library.state(folder)
            view=library.snapshot(folder,version["head"])
            with library.serve(folder,version["head"]) as service:
                answer=agent.mcp(service,"search_knowledge",{"query":"QZ-8267","mode":"keyword","limit":3})
                observed=evidence.matched_chunks(view["documents"],[json.dumps(text(answer))])
                passed(scope+"_cold_mcp",len(observed)==1 and originals[scope] in observed[0][1]["content"])
    report.update(complete=True,asked="--ask" in sys.argv)
    rt.write(path,report)
    print("Scoped-library checks passed",len(report["checks"]),label)


if __name__=="__main__":
    check()
