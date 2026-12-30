"""A payment is asked about beside its receipt also where that receipt may be printed twice. Synthetic files only."""
from datetime import timedelta

import pytest

from app import account_identity, db
from test_mirror_pending_groups import export_import
from test_mirror_recheck_fixes import track_all
from test_near_times import DAY, brought

PAYER, BOOK, COPY = "6228480000000000011", "6228480000000000029", "6217000000000000037"
AGAIN = "6217000000000000045"
UNKNOWN = "6228480000000000101"
HEAD = "交易时间,本方账号,本方卡号,本方户名,对方账号,对方户名,借贷标志,交易金额,交易流水号,余额"


def _files(clock, number, called, tables):
    at = DAY if clock else DAY.date()
    line = lambda *cells: ",".join(map(str, cells))
    paid = [line(at - timedelta(days=2), PAYER, "6217000000000000111", "甲某", "6228480000000000901", "戊某", "贷", "9000.00", "1101", "9000.00"),
            line(at, PAYER, "6217000000000000111", "甲某", UNKNOWN, "乙某", "借", "500.00", number, "8500.00")]
    got = lambda own, card: [line(at - timedelta(days=1), own, card, "乙某", "6228480000000000902", "己某", "贷", "70.00", "2000", "3000.00"),
                             line(at, own, card, "乙某", PAYER, called, "贷", "500.00", number, "3500.00")]
    text = lambda *rows: "\n".join([HEAD, *rows])
    one, two = got(BOOK, "6217000000000000222"), got(COPY, "6217000000000000333")
    return [{PAYER: text(*paid)}, *([{BOOK: text(*one, *two)}] if tables == 1 else [{BOOK: text(*one)}, {COPY: text(*two)}])]


def _state(cid):
    """(payments of 500.00 that count, whether the copies are asked, the books of each question of the transfer)."""
    own = {row["id"]: row["self_account"] for row in db.q_raw("select id,self_account from flows where case_id=? and amount=500", [cid])}
    left = {row["flow_id"] for row in db.q_raw("select flow_id from fact_fold_members where case_id=? and flow_id<>kept_id", [cid])}
    asked = db.q_raw("select left_id from same_side_group_pairs where case_id=? and judged is null", [cid])
    groups = db.q_raw("""select list(m.flow_id) ids from mirror_groups g join mirror_group_members m using(case_id,group_key)
        where case_id=? and g.verdict is null group by group_key""", [cid])
    return len(own.keys() - left), any(row["left_id"] in own for row in asked), [{own[flow_id] for flow_id in row["ids"]} for row in groups]


def _answer_copies(client, cid, verdict, own=(BOOK, COPY)):
    [pair] = [row for row in db.q_raw("""select p.group_key,p.left_id,p.right_id from same_side_group_pairs p join flows f on f.id=p.left_id
        where p.case_id=? and f.amount=500 and f.self_account in (?,?)""", [cid, *own])]
    revision = client.get("/api/graph", params={"case_id": cid}).json()["analysis_revision"]
    answered = client.post(f"/api/v1/cases/{cid}/same-side-decisions", json={
        "group_key": pair["group_key"], "verdict": verdict, "analysis_revision": revision, "member_ids": [str(pair["left_id"]), str(pair["right_id"])]})
    assert answered.status_code == 200, answered.text
    account_identity.ensure_all()
    assert account_identity.wait_idle(60)


@pytest.mark.parametrize("answer", ["same", "separate"])
@pytest.mark.parametrize("clock,number,called,tables", [
    (False, "1203", "丁某", 1), (False, "", "丁某", 2), (True, "", "", 1), (True, "8815000000000120331", "丁某", 2),
], ids=["a day and a short number", "a day alone", "a clock and no name", "a bank's number"])
def test_a_payment_stays_asked_while_its_receipt_may_be_printed_twice(client, make_case, clock, number, called, tables, answer):
    cid = make_case()
    brought(client, cid, *_files(clock, number, called, tables))
    assert _state(cid) == (3, True, [{PAYER, BOOK, COPY}])
    _, reopened = export_import(client, cid)
    account_identity.ensure_all()
    assert account_identity.wait_idle(60) and _state(reopened) == _state(cid)

    _answer_copies(client, cid, answer)
    count, open_copies, [books] = _state(cid)
    assert (count, open_copies) == ((2, False) if answer == "same" else (3, False))
    # A question names the prints of a payment too, so the copies stand in it either way.
    assert books == {PAYER, BOOK, COPY}
    if answer == "same":
        [group] = track_all(client, cid)["mirror_pending"]
        [paid] = [row["id"] for row in db.q_raw("select id from flows where case_id=? and amount=500 and self_account=?", [cid, PAYER])]
        [kept] = {row["kept_id"] for row in db.q_raw("""select s.kept_id from same_side_folds s join flows f on f.id=s.flow_id
            where s.case_id=? and f.amount=500""", [cid])}
        revision = client.get("/api/graph", params={"case_id": cid}).json()["analysis_revision"]
        answered = client.post(f"/api/v1/cases/{cid}/mirror-decisions", json={"group_key": group["group_key"], "scope": "pair",
            "member_ids": [str(paid), str(kept)], "verdict": "same", "analysis_revision": revision})
        assert answered.status_code == 200, answered.text
        assert _state(cid) == (1, False, [])


@pytest.mark.parametrize("last", [False, True], ids=["the other print first", "the other print last"])
@pytest.mark.parametrize("clock,number,called,tables", [
    (False, "1203", "丁某", 1), (False, "", "丁某", 2), (True, "", "", 1),
], ids=["a day and a short number", "a day alone", "a clock and no name"])
def test_a_payment_stays_asked_whichever_of_its_prints_is_kept(client, make_case, clock, number, called, tables, last):
    """The payment stands in two books as well and the receipts name one of them: told that both print one payment, the
    case keeps either, and the question about the transfer stays."""
    cid = make_case()
    files = _files(clock, number, called, tables)
    other = {AGAIN: files[0][PAYER].replace(PAYER, AGAIN).replace("6217000000000000111", "6217000000000000444")}
    brought(client, cid, *([*files, other] if last else [other, *files]))
    assert _state(cid)[:2] == (4, True)
    _answer_copies(client, cid, "same", (PAYER, AGAIN))
    count, _, [books] = _state(cid)
    assert count == 3 and books >= {BOOK, COPY} and books & {PAYER, AGAIN}
    _answer_copies(client, cid, "same")
    count, open_copies, [books] = _state(cid)
    assert (count, open_copies) == (2, False) and books & {PAYER, AGAIN} and books & {BOOK, COPY}
    _, reopened = export_import(client, cid)
    account_identity.ensure_all()
    assert account_identity.wait_idle(60) and _state(reopened) == _state(cid)
