"""Rebuilding only the accounts a changed source touches gives exactly the whole case's projection."""
import json
import random

import pytest

from app import evidence_resolution as e, resolution_delta
from test_cross_source_support import withdraw
from test_folder_evidence import accepted, account, table, transaction

TABLES = {"resolution_entities": "*", "resolved_endpoints": "*", "resolution_subject_aliases": "*", "resolution_state": "*",
          "resolution_inputs": "*", "resolution_projection_versions": "*"}
WHOLE = [f"62220000{index:08}" for index in range(70)]
ODD = ["10086", "0012", "6222****0018", "SYN-A", "000000", "无", "null", "--", "N/A", "0"]
NEAR = [WHOLE[index:index + 5] for index in range(0, 70, 5)]
BANKS = ["", "", "甲银行", "甲银行样例支行", "乙银行"]
BASE = 14


def _stored(database, cid):
    return {name: database.q_raw(f"select {columns} from {name} where case_id=? order by all", [cid]) for name, columns in TABLES.items()}


def assert_as_whole(database, cid, monkeypatch):
    """Rebuild as the case is, then whole: both leave the same rows, summary and revision. Returns whether a part sufficed."""
    outcome = []
    with monkeypatch.context() as patched:
        store = resolution_delta.Touched.store
        def observed(part, *args):
            outcome.append(store(part, *args))
            return outcome[-1]
        patched.setattr(resolution_delta.Touched, "store", observed)
        with database.transaction():
            summary = e.rebuild(cid)
    after = _stored(database, cid)
    with database.transaction():
        database.x("delete from resolution_inputs where case_id=?", [cid])
        whole = e.rebuild(cid)
    expected = _stored(database, cid)
    for name in TABLES:
        assert after[name] == expected[name], name
    assert summary == whole
    return bool(outcome) and outcome[-1] is not None


class Case:
    """Random typed evidence written straight into the journal, so many states can be compared quickly."""
    def __init__(self, database, cid, seed):
        self.db, self.cid, self.random, self.sources, self.flow = database, cid, random.Random(seed), {}, 0

    def number(self, near):
        r = self.random
        if r.random() < .12:
            return r.choice(ODD)
        return r.choice(near) if r.random() < .97 else r.choice(WHOLE)

    def endpoint(self, near):
        r, number = self.random, self.number(near)
        kind = r.choice(("account", "account", "card", "account_or_card"))
        both = r.random() < .3
        return {"account": number if kind != "card" else "", "card": number if kind == "card" else self.number(near) if both else "",
                "identifier_type": kind, "bank": r.choice(BANKS), "name": ""}

    def evidence(self, near, role):
        r, eligible = self.random, self.random.choice(("yes", "yes", "no"))
        if role == "manifest":
            return {"role": role, "scope_eligible": eligible, "request": "REQ", "bank": r.choice(BANKS[2:])}
        if role == "account":
            number = self.number(near)
            return {"role": role, "scope_eligible": eligible, "account": number, "card": r.choice((number, self.number(near), self.number(near), "")),
                    "bank": r.choice(BANKS), "name": r.choice(("", "甲", "乙")), "currency": ""}
        if role == "subaccount":
            return {"role": role, "scope_eligible": eligible, "account": self.number(near), "parent": self.number(near), "bank": r.choice(BANKS), "currency": ""}
        own, empty = r.choice(("payer", "payee", "")), {"account": "", "card": "", "identifier_type": "account", "bank": "", "name": ""}
        self_side, other = self.endpoint(near), self.endpoint(near)
        if own:
            ends = {own: self_side, "payee" if own == "payer" else "payer": other if r.random() < .9 else empty, "self": self_side}
        elif r.random() < .5:
            ends = {"payer": empty, "payee": empty, "self": self_side, "counter": other}
        else:
            ends = {"payer": self_side, "payee": other, "self": r.choice((self_side, empty))}
        return {"role": role, "scope_eligible": eligible, "own_side": own, "endpoints": ends}

    def add(self, rows=None):
        r, source = self.random, f"src{self.cid}-{self.random.randrange(1000):03}-{len(self.sources)}"
        near = r.choice(NEAR)
        family = r.choice(("", source, source, source, "shared"))
        members = r.sample(["a.csv", "REQ/甲银行交易明细信息.csv", "REQ/甲银行账户信息.csv", "REQ/乙银行交易明细信息.csv", "REQ/甲银行关联子账户信息.csv"], 3)
        self.db.x("insert into import_sources(source_id,case_id,filename,sha256,size_bytes,mode,mapping_json,sheet,parser_version) values (?,?,'x','x',1,'m','{}','',?)",
                  [source, self.cid, e.TABLE_PROFILE])
        self.db.x("insert into evidence_sources values (?,?,1,true)", [source and self.cid, source])
        for path in members:
            self.db.x("insert into import_members values (?,?,?,'transaction',?,1,'utf-8',1)",
                      [self.cid, source, path, r.choice(("same", source)) + path])
        records = []
        for position in range(1, (rows or r.randint(1, 6)) + 1):
            role = r.choices(("transaction", "account", "subaccount", "manifest"), (40, 5, 2, .4 if family else 0))[0]
            evidence = self.evidence(near, role)
            known = [item for other in self.sources.values() if other["active"] for item in other["records"] if item["flow"]]
            flow = None
            if role == "transaction" and r.random() < .95:
                twin = r.choice(known) if known and r.random() < .2 else None
                self.flow += twin is None
                flow = twin["flow"] if twin else self.flow
                if twin and r.random() < .8:
                    evidence = json.loads(json.dumps(twin["evidence"]))
                    if r.random() < .6:
                        side = r.choice(sorted(evidence["endpoints"]))
                        evidence["endpoints"][side][r.choice(("account", "card", "bank"))] = r.choice(("", self.number(near)))
                        if "counter" in evidence["endpoints"]:
                            evidence["endpoints"]["payer"] = evidence["endpoints"]["payee"] = {
                                "account": "", "card": "", "identifier_type": "account", "bank": "", "name": ""}
            details = {"资料": "合成"} if r.random() < .03 else {e.DETAIL_FIELD: e._json(evidence), "evidence_family": family}
            records.append({"no": position, "flow": flow, "evidence": evidence, "role": role, "path": r.choice(members), "details": e._json(details)})
        self.sources[source] = {"records": records, "active": True}
        self.db.executemany("insert into import_records values (?,?,?,?,?,?,?,'',?)", [
            [self.cid, source, item["no"], item["path"], item["no"], f"{source}{item['no']}", self.disposition(item), item["details"]] for item in records])
        self.link(source)

    @staticmethod
    def disposition(item):
        return "auxiliary" if item["role"] != "transaction" else "imported" if item["flow"] else "duplicate"

    def link(self, source):
        for item in self.sources[source]["records"]:
            if item["flow"]:
                self.db.x("insert into flow_sources values (?,?,?,?,'imported')", [self.cid, source, item["no"], item["flow"]])

    def turn(self, source):
        """Withdraw a source, or take it back in."""
        held = self.sources[source]
        held["active"] = not held["active"]
        self.db.x("update evidence_sources set active=? where case_id=? and source_id=?", [held["active"], self.cid, source])
        if held["active"]:
            for item in held["records"]:
                self.db.x("update import_records set disposition=? where case_id=? and source_id=? and record_no=?",
                          [self.disposition(item), self.cid, source, item["no"]])
            self.link(source)
        else:
            self.db.x("update import_records set disposition='removed' where case_id=? and source_id=?", [self.cid, source])
            self.db.x("delete from flow_sources where case_id=? and source_id=?", [self.cid, source])

    def reread(self, source):
        """The same source with one record read otherwise."""
        item = self.random.choice(self.sources[source]["records"])
        item["evidence"] = self.evidence(self.random.choice(NEAR), item["role"])
        item["details"] = e._json({e.DETAIL_FIELD: e._json(item["evidence"]), "evidence_family": source})
        self.db.x("update import_records set details_json=? where case_id=? and source_id=? and record_no=?",
                  [item["details"], self.cid, source, item["no"]])

    def step(self):
        r = self.random
        for _ in range(r.choice((1, 1, 1, 2))):
            what = r.random()
            if what < .5:
                self.add()
            elif what < .93:
                self.turn(r.choice(sorted(self.sources)))
            else:
                self.reread(r.choice(sorted(self.sources)))


@pytest.mark.parametrize("seed", range(3))
def test_any_order_of_imports_and_withdrawals_gives_the_whole_projection(database, make_case, monkeypatch, seed):
    monkeypatch.setattr(resolution_delta, "LARGEST_PART", 1)
    cid = make_case(f"SYN random order {seed}")
    case, parts = Case(database, cid, seed), 0
    for _ in range(BASE):
        case.add(rows=8)
    assert not assert_as_whole(database, cid, monkeypatch)
    steps = 12
    for _ in range(steps):
        case.step()
        parts += assert_as_whole(database, cid, monkeypatch)
    # The comparison means something only where a part was rebuilt.
    assert parts >= steps // 2, parts


def test_imports_and_a_withdrawal_replay_only_the_numbers_they_touch(client, database, make_case, monkeypatch):
    """Through the import dialog's own path: registers, plain files and a withdrawal, each against the whole case."""
    cid = make_case("SYN touched numbers")
    replayed = []
    store = resolution_delta.Touched.store
    def observed(part, *args):
        replayed.append(database.q_raw("select count(*) n from _resolution_replay")[0]["n"])
        return store(part, *args)
    monkeypatch.setattr(resolution_delta.Touched, "store", observed)
    accepted(client, cid, [("tx.csv", table("transaction", [transaction(**{
        "交易账号": f"62280000000{index:05}", "交易卡号": "", "交易流水号": f"SYN-T{index}", "交易对手账卡号": f"62170000000{index:05}"})
        for index in range(40)]))], scope_bank=None)
    assert replayed == []  # nothing stored yet
    assert_as_whole(database, cid, monkeypatch)
    replayed.clear()
    # The register gives one of those accounts a card; the second file pays into it.
    accepted(client, cid, [("card.csv", table("account", [account("6228000000000007", "6222000000000018")]))], scope_bank=None)
    receipt = accepted(client, cid, [("more.csv", table("transaction", [transaction(**{
        "交易账号": "6228000000000008", "交易卡号": "", "交易流水号": "SYN-U1", "交易对手账卡号": "6222000000000018"})]))], scope_bank=None)[1]
    assert len(replayed) == 2 and max(replayed) <= 5, replayed
    assert assert_as_whole(database, cid, monkeypatch)
    replayed.clear()
    assert withdraw(client, cid, receipt) == 200
    assert len(replayed) == 1 and replayed[0] <= 5, replayed
    assert assert_as_whole(database, cid, monkeypatch)


@pytest.mark.parametrize("edit", [
    "update resolved_endpoints set state='conflict' where case_id=?", "delete from resolution_inputs where case_id=?",
    "update resolution_projection_versions set card_version='former' where case_id=?"])
def test_a_projection_that_is_not_the_stored_revision_is_rebuilt_whole(client, database, make_case, monkeypatch, edit):
    cid = make_case("SYN stale projection")
    accepted(client, cid, [("tx.csv", table("transaction", [transaction()]))])
    database.x(edit, [cid])
    assert not assert_as_whole(database, cid, monkeypatch)
