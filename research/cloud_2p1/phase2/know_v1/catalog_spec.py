"""Lifecycle of disposable, explicit test approvals. Never issues a product financial decision."""
from argparse import ArgumentParser
from contextlib import closing
import json
import os
import sqlite3

from .. import composition, intake
from ..engine import require
from ..fresh import binary, digest, read, save
from . import data, proposal, registry
from .registry import Catalog, Denied

CONTEXT = "isolated-synthetic-only"


def expect(fn, error=Denied):
    try:
        fn()
    except error:
        return
    raise ValueError("unauthorized action succeeded")


def ledger(rows):
    # Memory-only transition tests. No published catalog is edited.
    with closing(sqlite3.connect(":memory:")) as db:
        db.execute("create table history(seq integer primary key,event text,seal text)")
        chain = registry.START
        for ordinal, event in enumerate(rows,1):
            value = event.copy()
            seq = value.pop("seq", ordinal)
            token = digest(binary([chain,seq,value]))
            db.execute("insert into history values(?,?,?)",(seq,binary(value).decode(),token))
            chain = token
        return registry._ledger(db)


def structure():
    item = dict(policy="e"*64, at=100, op="activate",version="1.0",until=200)
    upgrade = dict(item, version="1.1", at=110, until=240)
    undo = dict(item, op="rollback", at=120)
    stop = dict(item, op="revoke", at=130, until=0)
    valid = [item, upgrade, undo, stop]
    current = ledger(valid)
    require(current[2] is None and current[4] == {"1.0"} and ledger(valid[:-1])[2] == "1.0" and
            ledger([item])[0] != ledger(valid[:-1])[0], "wrong version epoch")
    invalid = [
        [dict(item,seq=2)], [dict(item,answer="issued")], [dict(item,at=True)], [dict(item,at=-1)],
        [dict(item,version="9")], [dict(item,until=100)], [dict(item,until=101+proposal.LIFETIME)],
        [item,item], [item,undo], [item, dict(upgrade,at=90)], [item,dict(stop,policy="0"*64)],
        [item,dict(stop,until=200)], [item,upgrade,dict(undo,until=220)], [item,upgrade,dict(undo,at=200)],
        [item,upgrade,dict(undo,policy="0"*64)], [*valid,dict(undo,at=140)], [*valid,stop],
        [*valid,dict(item,at=150)], [dict(item,op="automatic")], [stop], [undo],
    ]
    for rows in invalid:
        expect(lambda:ledger(rows))
    root = Catalog.create()
    with root.transaction() as connection:
        require(registry._ledger(connection)[:3] == (registry.START,0,None), "populated catalog")
    for version in proposal.VERSIONS:
        expect(lambda:root.update("activate", version, lifetime=200))
        for action in ("choice","confirmed","judge", "experiment"):
            expect(lambda:root.update("activate",version,lifetime=100,action=action))
        for value in (True,-1,0,proposal.LIFETIME+1,"100"):
            expect(lambda:root.update("activate",version,action=registry.ACTION,lifetime=value))
        expect(lambda:root.update("revoke", version))
    with root.transaction() as connection:
        require(registry._ledger(connection)[:3] == (registry.START,0,None), "unauthorized record")
    return dict(invalid_chains=len(invalid), denied_inputs=22, production=False)


def activate(root, version, lifetime=proposal.LIFETIME):
    return root.update("activate",version,action=registry.ACTION,lifetime=lifetime)


def token(root, kind):
    with root.hold(kind) as valid:
        result = valid()
    expect(valid)
    return result


def permissions():
    catalog = Catalog.create()
    expect(lambda:token(catalog,"issuer"))
    activate(catalog,"1.0")
    early = token(catalog,"direction")
    expect(lambda:token(catalog,"issuer"))
    expect(lambda:token(catalog,"window"))
    activate(catalog,"1.1")
    assert_issuer = token(catalog,"issuer")
    assert_direction = token(catalog,"direction")
    require(len({assert_issuer,assert_direction,early}) == 3, "policy epoch did not change")
    with catalog.transaction() as con:
        expect(lambda:con.execute("delete from history where seq=1"), sqlite3.IntegrityError)
        expect(lambda:con.execute("update history set event='no' where seq=1"), sqlite3.IntegrityError)
        require(con.execute("select count(*) from history").fetchone()[0]==2, "history changed")
    catalog.update("rollback","1.0")
    prior = token(catalog,"direction")
    require(prior not in (early, assert_direction), "stale authority survived rollback")
    expect(lambda:token(catalog,"issuer"))
    catalog.update("rollback","1.1")
    require(assert_issuer != token(catalog,"issuer"), "stale restored authority")
    catalog.update("revoke","1.0")
    expect(lambda:catalog.update("rollback","1.0"))
    expect(lambda:activate(catalog,"1.0"))
    expect(lambda:activate(catalog,"1.1"))
    expect(lambda:token(catalog,"unrecognized"))
    old = token(catalog,"issuer")
    catalog.update("revoke","1.1")
    expect(lambda:token(catalog,"issuer"))
    expect(lambda:activate(catalog,"1.1"))
    with catalog.transaction() as con:
        _,_,head,_,revoked = registry._ledger(con)
        require(head is None and revoked == set(proposal.VERSIONS), "still in force")
    ephemeral = Catalog.create()
    activate(ephemeral,"1.1",1)
    separate = Catalog.create()
    activate(separate,"1.1")
    require(token(separate,"issuer") != old, "catalog not bound")
    return separate, ephemeral


def qualify(folder):
    with composition.application(folder,policy="observe") as c:
        from app import analysis_snapshot, db
        from app.services.knowledge import library, lookup
        from . import local_library
        root, expired = permissions()
        rows = []
        for kind in proposal.RULES:
            case = intake.new_case(c)
            with root.case(case,kind) as permit:
                key = permit()
                with db.transaction():
                    analysis_snapshot.invalidate(case, refresh_source_index=False)
                # Fresh lookup under the moved revision, same publication. The
                # business Grant separately carries and checks that revision.
                require(key == permit(), "wrong stable version")
            expect(permit)
            with root.case(case,kind) as again:
                require(key == again(), "different authority on identical edition")
            rows.append(dict(kind=kind,case=case,key=key))
            print("verified case knowledge",kind,flush=True)
        expect(lambda:token(expired,"direction"))
        other = intake.new_case(c)
        with root.case(other,"direction") as same_kind:
            require(same_kind() != rows[0]["key"],"cross-case authority")
        with local_library.session(folder) as select:
            grant = select(other)
            with grant.publication_lock:
                library.rollback(grant.root, library.state(grant.root), engine=None)
                require(not lookup.bind(other).head, "edition retained")

        def withdrawn():
            with root.case(other,"direction"):
                pass

        expect(withdrawn)
        require(not db.q_raw("select 1 from flows"), "unrequested payment")
        save(folder/"registry-controls.json",dict(rows=rows,catalog=root.folder.name,policy=registry.review()))


def reopen(folder):
    record = read(folder/"registry-controls.json")
    root = Catalog.open(record["catalog"])
    with composition.application(folder,policy="observe"):
        from app import db
        for row in record["rows"]:
            with root.case(row["case"],row["kind"]) as current:
                require(current() == row["key"], "authority did not survive restart")
        root.update("revoke","1.1")
        for row in record["rows"]:
            def attempted():
                with root.case(row["case"],row["kind"]):
                    pass
            expect(attempted)
        require(not db.q_raw("select 1 from flows"), "registry wrote money")
    result = dict(tests=structure(), authority=registry.review(full=True), scope=CONTEXT,
                  cases=[r["kind"] for r in record["rows"]], checks=[
                  "review","separate_activation","scope","upgrade","expire","rollback","revoke","old_grant",
                  "history","new_catalog","case_isolation","rebind_after_analysis","withdrawn_edition",
                  "closed_handle","same_head","cold_restart","revoked_after_restart","no_money"])
    require(result["authority"] == record["policy"], "release changed")
    path = data.HERE/"registry_controls.json"
    with path.open("xb") as out:
        out.write(binary(result))
    print("verified",digest(path.read_bytes()))


def main():
    os.umask(0o077)
    parser = ArgumentParser()
    select = parser.add_mutually_exclusive_group(required=True)
    select.add_argument("--structure",action="store_true")
    select.add_argument("--qualify",choices=[CONTEXT])
    select.add_argument("--reopen")
    args = parser.parse_args()
    if args.structure:
        print(json.dumps(structure()))
    elif args.qualify:
        registry.review(full=True)
        folder = composition.create()
        print("application",folder.name,flush=True)
        qualify(folder)
    else:
        folder = composition.RUNS/args.reopen
        composition.check(folder)
        reopen(folder)


if __name__ == "__main__":
    main()
