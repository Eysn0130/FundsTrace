"""One payment and one receipt, one closed ledger: from the question to the receipt, readback and withdrawal."""
from decimal import Decimal
import io
import json

import pytest

from app import db, mirror_mutual, mirror_pairs
from app.services.decisions import calibration, card_queue, evidence_pair, pair_assessed, pair_books, pair_group, queue, registry
from test_cross_source_support import cold_reopen, register, withdraw
from test_mirror_pending_groups import decide, name_pairs
from test_mirror_second_review import A, B, HEAD, Z, book, row, state
from test_pair_group import _question
from test_product_card_queue import calibrate, local, _settled
from test_trace_review import review

C = "SYN-C-0003"


@pytest.fixture(autouse=True)
def ruled(monkeypatch):
    """The model path alone: its simplest pairs are ones the mutual rule folds by itself (test_mirror_mutual.py).
    Lists what that rule would have folded after the last import."""
    real, found = mirror_mutual.folds, []

    def folds(*args):
        found[:] = real(*args)
        return []
    monkeypatch.setattr(pair_group, "MODEL_PATH", True)
    monkeypatch.setattr(mirror_mutual, "folds", folds)
    return found


def _books(client, make_case, paid=(), received=(), after=(), summary=("", ""), kind=("转账", "转账"),
           clocks=("10:00:00", "10:00:05"), wide=True, balance=543, extra=None, gap=None, above="", currency=True,
           name="Synthetic one closed ledger"):
    """The payer's ledger closes around its 43, or over the whole reach if wide; the payee's closes only up to it.

    wide="payee": the payee's closes over the whole reach, and the payer's ends at the payment."""
    cid = make_case(name)
    left = [row("2041-02-20 09:00:00" if wide else "09:00:00", A, Z, "借", 1, 1000), *paid,
            row(clocks[0], A, B, "借", 43, 957, "SN-P008", summary[0], kind[0]),
            row("2041-03-20 11:00:00" if wide else "11:00:00", A, Z, "贷", 1, 958)]
    if wide == "payee":
        left.pop()
        received = [row("2041-02-20 09:00:00", B, Z, "借", 1, 500), *received]
        after = [*after, row("2041-03-20 11:00:00", B, Z, "借", 1, 542)]
    else:
        # Whole from days before the receipt on, and nothing after it.
        first = received[0] if received else row(clocks[1], B, A, "贷", 43, balance)
        opening = Decimal(str(first[7])) - (1 if first[5] == "贷" else -1) * Decimal(str(first[6])) if first[7] else 500
        received = [row("2041-02-20 09:00:00", B, Z, "借", 1, opening), *received]
    right = [*received, row(clocks[1], B, A, "贷", 43, balance, "SN-R009", summary[1], kind[1]), *after]
    head = [*HEAD, extra[0]] if extra else HEAD
    right = [[*item, extra[1]] for item in right] if extra else right
    ours_head = HEAD
    if not currency:
        at = HEAD.index("币种")
        ours_head, head, left, right = HEAD[:at] + HEAD[at + 1:], head[:at] + head[at + 1:], *(
            [[*item[:at], *item[at + 1:]] for item in rows] for rows in (left, right))
    ours = register(client, cid, book("debit.csv", left, head=ours_head))
    credit, blob = book("credit.csv", right, head=head)
    theirs = register(client, cid, (credit, (above + "\n").encode() + blob if above else blob))
    if gap:
        head, rows, kind, title = (*gap, ".csv", "")[:4] if len(gap) < 4 else gap
        gap_name, blob = book("gap.csv", rows, head=head)
        if kind == ".xlsx":
            from openpyxl import Workbook
            workbook = Workbook()
            for item in (head, *rows):
                workbook.active.append(list(item))
            stream = io.BytesIO()
            workbook.save(stream)
            gap_name, blob = "gap.xlsx", stream.getvalue()
        register(client, cid, (gap_name, (title + "\n").encode() + blob if title else blob))
    return cid, int(ours["rows"][3 + len(paid)]["flow_id"]), int(theirs["rows"][2 + bool(above) + len(received)]["flow_id"])


def _unread(item):
    """The row without its own account: registered, never entered."""
    return [item[0], "", *item[2:]]


def _other(stamp, own, way, balance, serial, number="", name="", amount="43.00"):
    """A 43 of this ledger whose other end writes only what is given."""
    return [stamp, own, "合成甲" if own == A else "合成乙", number, name, way, amount, str(balance), "CNY", serial, "转账", ""]


def _runtime(local, monkeypatch, path=pair_assessed.PAYER_PATH, choice="R2"):
    runtime = local()
    entry = calibrate(monkeypatch, runtime, "pair", pair_assessed.CLAIM, path, _question())
    runtime.response = choice
    return runtime, entry


def _decisions(cid):
    return db.q_raw("select actor,verdict,basis_json from mirror_decisions where case_id=? order by seq", [cid])


def test_an_assessed_pair_is_written_read_back_cold_and_overturned(client, database, make_case, local, monkeypatch):
    cid, anchor, peer = _books(client, make_case)
    before = state(client, cid)
    assert before[2] == 1
    runtime, entry = _runtime(local, monkeypatch)
    card = review(client, cid, anchor)
    assert _settled(client, cid, "pair")["outcome"] == "adopted" and len(runtime.seen) == 2
    [written] = _decisions(cid)
    proof = json.loads(written["basis_json"])["model_proof"]
    assert (written["actor"], written["verdict"], proof["level"]) == ("model", "same", "assessed")
    assert (proof["claim"], proof["path"], proof["unit"]) == (entry.claim, entry.path, calibration.unit_code(entry))
    assert not any(text in written["basis_json"] for text in (A, B, "SN-P008", "SN-R009"))
    folded = state(client, cid)
    assert folded[0] == before[0] - 1 and folded[2] == 0
    cold_reopen(database)
    assert state(client, cid) == folded
    [group] = review(client, cid, peer)["mirror_groups"]
    assert group["verdict"] == "same" and not calibration.paused(entry)
    assert decide(client, cid, group, "separate").status_code == 200
    assert state(client, cid) == (*before[:2], 0) and calibration.paused(entry)
    # The unit writes nothing more, in any case of this computer.
    other, second, _ = _books(client, make_case, name="Synthetic second case")
    review(client, other, second)
    assert _settled(client, other, "pair")["reason"] == "assessed_paused" and not _decisions(other)
    assert registry.reason_class("assessed_paused") == "improvable"


@pytest.mark.parametrize("answered_by", ["model", "user"])
def test_a_models_answer_taken_back_pauses_its_unit_and_the_users_own_does_not(client, make_case, local, monkeypatch, answered_by):
    cid, anchor, peer = _books(client, make_case)
    before = state(client, cid)
    _, entry = _runtime(local, monkeypatch)
    if answered_by == "model":
        review(client, cid, anchor)
        assert _settled(client, cid, "pair")["outcome"] == "adopted"
    else:
        [group] = mirror_pairs.groups_for_rows(cid, [anchor])
        assert decide(client, cid, group, "same").status_code == 200
    assert [row["actor"] for row in _decisions(cid)] == [answered_by]
    [group] = mirror_pairs.groups_for_rows(cid, [peer])
    assert group["verdict"] == "same" and not calibration.paused(entry)
    assert decide(client, cid, group, "open").status_code == 200
    assert state(client, cid) == before and calibration.paused(entry) == (answered_by == "model")


def test_models_never_write_that_a_pair_is_two_payments(client, make_case, local, monkeypatch):
    """The question offers the other row or no answer. Two models sure that it is not the other row change nothing: both rows
    count, the question stays open for the user, and the write itself refuses such an answer from a model."""
    cid, anchor, peer = _books(client, make_case)
    before = state(client, cid)
    offered = []
    real = card_queue._offer
    monkeypatch.setattr(card_queue, "_offer", lambda question, options: offered.append(set(options)) or real(question, options))
    runtime, _ = _runtime(local, monkeypatch, choice=card_queue._ABSTAIN)
    review(client, cid, anchor)
    assert _settled(client, cid, "pair")["outcome"] != "adopted" and runtime.seen
    assert offered and all(codes == {"R2"} for codes in offered)
    assert state(client, cid) == before and before[2] == 1 and not _decisions(cid)
    [group] = review(client, cid, anchor)["mirror_groups"]
    assert group["verdict"] is None
    from app import analysis_snapshot
    with pytest.raises(ValueError):
        mirror_pairs.decide(cid, group["group_key"], (anchor, peer), "separate", analysis_snapshot.revision(cid),
                            scope="pair", actor="model", model_proof={"revision": "x"})
    assert state(client, cid) == before and not _decisions(cid)
    # The user may.
    assert decide(client, cid, group, "separate").status_code == 200
    assert [(row["actor"], row["verdict"]) for row in _decisions(cid)] == [("user", "separate")]


def test_without_a_calibrated_unit_nothing_is_written(client, make_case, local, monkeypatch):
    cid, anchor, _ = _books(client, make_case)
    _runtime(local, monkeypatch, path=pair_assessed.PAYEE_PATH)
    review(client, cid, anchor)
    assert _settled(client, cid, "pair")["reason"] == "first_vote_unmeasured" and not _decisions(cid)


@pytest.mark.parametrize("change,reason", [
    ({"summary": ("", "代付货款")}, "pair_text_objects"),
    ({"summary": ("退回", "")}, "pair_text_objects"),
    ({"summary": ("第 1 期 AB01", "第 2 期 AB02")}, "pair_text_objects"),
    *[({"summary": ("", word)}, "pair_text_objects") for word in ("冲帐", "退票")],
    # Keep the original CI selectors. Reading v28 marks these two summaries as reversals
    # before the text check (docs/automatic-import.md, 摘要类各列与标志列).
    pytest.param({"summary": ("", "红冲")}, "pair_shape_unsupported", id="change5-pair_text_objects"),
    *[({"summary": ("", word)}, "pair_text_objects") for word in ("原路返还", "撤回", "REFUND")],
    pytest.param({"summary": ("", "Reversal")}, "pair_shape_unsupported", id="change9-pair_text_objects"),
    # 抹帐 states a reversal in every spelling (ruling of 2026-12-24, PR 469): a reversal is no plain pair to begin with.
    ({"summary": ("", "抹帐")}, "pair_shape_unsupported"),
    *[({"kind": ("转账", word)}, "pair_text_objects") for word in ("代付", "退款", "委托代付")],
    ({"clocks": ("10:01:00", "10:00:05")}, "pair_order_unproved"),
    # The other ledger's balances miss the very amount once more.
    ({"received": [row("09:30:00", B, Z, "借", 1, 457)], "after": [row("10:30:00", B, Z, "借", 1, 542)]},
     "pair_ledger_short"),
    # In one second a payment and the receipt chain in one order only: the balance between them hides the gap.
    ({"received": [row("09:30:00", B, Z, "借", 1, 457), row("10:00:05", B, "SYN-C-0003", "借", 43, 457, "SN-R007")],
      "balance": 500}, "pair_ledger_short"),
    ({"extra": ("交易名称", "退款")}, "pair_text_objects"),
    # More than two minutes apart: one late transfer only where the payer's ledger is whole for three days before.
    ({"wide": False, "clocks": ("10:00:00", "10:30:00")}, "pair_clocks_apart"),
    ({"wide": "payee", "clocks": ("10:00:00", "10:30:00")}, "pair_clocks_apart"),
    ({"wide": True, "clocks": ("10:00:00", "2041-03-05 10:00:01")}, "pair_clocks_apart"),
    # Rows never entered: the counterpart itself, and a payment with its return that balances hide.
    ({"after": [_unread(row("10:00:02", B, A, "贷", 43, 586, "SN-R010"))]}, "pair_unread_open"),
    ({"wide": True, "paid": [_unread(row("09:59:50", A, B, "借", 43, 957, "SN-P001")),
                             _unread(row("09:59:55", A, B, "贷", 43, 1000, "SN-P002"))]}, "pair_unread_open"),
    # A line never split into cells is kept as a note; it is the counterpart all the same.
    ({"after": [[",".join(row("10:00:02", B, A, "贷", 43, 586, "SN-R010"))]]}, "pair_unread_open"),
    ({"after": [["2041-03-02 43.00 700.00 乙 贷"]]}, "pair_unread_open"),
    # The same above the headings, or under a list of freezes.
    ({"above": ",".join(row("10:00:02", B, A, "贷", 43, 586, "SN-R010"))}, "pair_unread_open"),
    ({"gap": (["银行名称", "账号", "冻结金额", "冻结开始日期", "备注"], [["合成银行", "SYN-X-1", "1.00", "2040-01-01", "无"],
                                                         row("10:00:02", B, A, "贷", 43, 586, "SN-R010")], ".xlsx")}, "pair_unread_open"),
    # The same with a date the import does not know, or as many cells as the list has headings.
    ({"above": ",".join(row("02/03/2041", B, A, "贷", 43, 586, "SN-R010"))}, "pair_unread_open"),
    ({"gap": (["银行名称", "账号", "冻结金额", "冻结开始日期", "备注"], [["合成银行", "SYN-X-1", "1.00", "2040-01-01", "无"],
                                                         ["2041-03-02 10:00:02", B, "43.00", A, "转账"]])}, "pair_unread_open"),
    # A line whose amount is lost.
    ({"after": [["2041年3月2日 转账"]]}, "pair_unread_open"),
    # A line never split, 4300, its unit 分 declared above the headings.
    ({"gap": (HEAD, [[*row("2040-10-01 09:00:00", Z, A, "贷", 2, 100)[:6], "200", *row("09:00:00", Z, A, "贷", 2, 100)[7:]],
                     ["2041-03-02 10:00:02,,乙,,甲,贷,4300,58600,CNY,SN-R010,转账,"]],
              ".csv", "本表交易金额单位：分")}, "pair_unread_open"),
    # A date the import could not read, between two rows of January.
    *[({"gap": (HEAD, [row("2041-01-01 09:00:00", Z, A, "贷", 2, 100), [stamp, "", *row("10:00:02", B, A, "贷", 43, 586)[2:]],
                       row("2041-01-02 09:00:00", Z, A, "贷", 2, 102)])}, "pair_unread_open")
      for stamp in ("2041-03-02 25:61:00", "02/03/2041 10:00:02")],
    # 4300, its unit 分 declared above the headings.
    ({"gap": (HEAD, [[*row("2040-10-01 09:00:00", Z, A, "贷", 2, 100)[:6], "200", *row("09:00:00", Z, A, "贷", 2, 100)[7:]],
                     ["2041-03-02 10:00:02", "", *row("10:00:02", B, A, "贷", 43, 586)[2:6], "4300", *row("10:00:02", B, A, "贷", 43, 586)[7:]]],
              ".csv", "本表交易金额单位：分")}, "pair_unread_open"),
    # 0.0043 beside its own unit, 万元.
    ({"gap": ([*HEAD, "金额单位"], [[*row("2040-10-01 09:00:00", Z, A, "贷", 2, 100), "元"],
                                [*_unread(_other("2041-03-02 10:00:02", B, "贷", 586, "SN-R010", A, "合成甲", "0.0043")), "万元"]])},
     "pair_unread_open"),
    # Another number beside no name may be the peer's other card. (Under the peer's name it joins the group.)
    ({"received": [_other("2041-03-02 10:00:03", B, "贷", 500, "SN-R001", "6222020000000001234")]}, "pair_rival_open"),
    # Three calendar days, however many hours; a bare date is its whole day.
    *[({"received": [_other(stamp, B, "贷", 500, "SN-R001")]}, "pair_rival_open")
      for stamp in ("2041-02-27 09:00:00", "2041-02-27")],
    # A receipt of the amount that writes no payer may be the payment's own.
    ({"received": [["2041-03-02 08:00:00", B, "合成乙", "", "", "贷", "43.00", "500", "CNY", "SN-R001", "转账", ""]]},
     "pair_rival_open"),
])
def test_what_the_originals_leave_open_asks_no_model_and_keeps_its_own_reason(
        client, make_case, local, monkeypatch, ruled, change, reason):
    cid, anchor, peer = _books(client, make_case, **change)
    before = state(client, cid)
    assert before[2] == 1
    if "summary" in change:
        # Both 43.00 entries and three 1.00 bookends count. Only an explicit reversal
        # marks the receipt. A refund or an uncorroborated 冲帐 is not that mark.
        assert before == (5, "89.00", 1)
        marked = change["summary"][1] in {"红冲", "Reversal", "抹帐"}
        assert mirror_pairs._reversals(cid) == ({peer} if marked else set(), set())
        if marked:
            # The original text objection still applies independently of the earlier shape veto.
            records = evidence_pair.load(cid, [anchor, peer], neighbours=False).records
            originals = evidence_pair.originals(cid, records)
            rows = db.q_raw("select * from flows where case_id=? and id in (?, ?) order by id", [cid, anchor, peer])
            with pytest.raises(pair_assessed.Refused, match="^pair_text_objects$"):
                pair_assessed._texts(*rows, {"reference_conflict": False, "order_conflict": False}, originals, True)
    runtime, _ = _runtime(local, monkeypatch)
    review(client, cid, anchor)
    assert _settled(client, cid, "pair")["reason"] == reason
    assert not runtime.seen and not _decisions(cid) and state(client, cid) == before
    # Two rows of the payer's own file that name no account could be the payment and its return the rule must know of.
    assert not ruled or "paid" not in change


@pytest.mark.parametrize("wide,path", [
    (True, pair_assessed.PAYER_PATH), ("payee", pair_assessed.PAYEE_PATH)])
def test_each_path_writes_under_its_own_unit(client, make_case, local, monkeypatch, wide, path):
    cid, anchor, _ = _books(client, make_case, wide=wide)
    _runtime(local, monkeypatch, path=path)
    review(client, cid, anchor)
    assert _settled(client, cid, "pair")["outcome"] == "adopted"
    assert json.loads(_decisions(cid)[0]["basis_json"])["model_proof"]["path"] == path


def test_a_ledger_closed_around_the_two_rows_only_leaves_them_open(client, make_case, local, monkeypatch):
    """Cut short, it may lack the earlier payment this receipt is really of."""
    cid, anchor, _ = _books(client, make_case, wide=False)
    runtime, _ = _runtime(local, monkeypatch)
    review(client, cid, anchor)
    assert _settled(client, cid, "pair")["reason"] == "pair_ledger_open" and not runtime.seen and not _decisions(cid)


@pytest.mark.parametrize("change", [
    {"received": [row("08:00:00", B, C, "贷", 43, 500, "SN-R001")]},
    {"received": [row("08:00:00", B, C, "借", 43, 500, "SN-R001")]},
    {"received": [_other("2041-02-26 23:59:59", B, "贷", 500, "SN-R001")]},
    {"after": [_unread(row("10:00:02", B, A, "贷", 44, 587, "SN-R010"))]},
    {"after": [_unread(row("2041-03-20 10:00:02", B, A, "贷", 43, 586, "SN-R010"))]},
])
def test_what_its_own_original_sets_aside_is_no_rival(client, make_case, local, monkeypatch, change):
    cid, anchor, _ = _books(client, make_case, **change)
    _runtime(local, monkeypatch)
    review(client, cid, anchor)
    assert _settled(client, cid, "pair")["outcome"] == "adopted"


@pytest.mark.parametrize("wide", [True, "payee"])
@pytest.mark.parametrize("change", [
    # One payment and two receipts, or two payments and one receipt: the single row of a closed ledger
    # answers to either row of the other.
    {"received": [row("2041-03-01 10:00:05", B, A, "贷", 43, 500, "SN-R001")]},
    {"after": [row("2041-03-04 10:00:05", B, A, "贷", 43, 585, "SN-R010")]},
    {"paid": [row("2041-03-01 10:00:00", A, B, "借", 43, 1000, "SN-P001")]},
])
def test_one_row_that_two_of_the_other_ledger_point_to_is_neithers(client, make_case, local, monkeypatch, change, wide):
    cid, anchor, _ = _books(client, make_case, wide=wide, **change)
    _runtime(local, monkeypatch, path=pair_assessed.PAYEE_PATH if wide == "payee" else pair_assessed.PAYER_PATH)
    review(client, cid, anchor)
    settled = _settled(client, cid, "pair")
    assert settled["outcome"] != "adopted" and not _decisions(cid), settled


@pytest.mark.parametrize("wide,back", [
    # Another movement of the payee's is missing after the receipt, or the rule would take both ledgers for closed.
    (False, row("10:30:00", B, A, "借", 43, 499, "SN-R011")), (True, row("2041-03-02 10:30:00", B, A, "借", 43, 499, "SN-R011")),
    (True, row("2041-03-12 10:30:00", B, A, "借", 43, 499, "SN-R011")),
    # Its other end blank, or booked at or just after the row that closes the balances.
    (True, _other("2041-03-12 10:30:00", B, "借", 499, "SN-R011")), (True, row("2041-03-20 11:00:00", B, A, "借", 43, 499, "SN-R011")),
    (True, row("2041-03-20 11:00:20", B, A, "借", 43, 499, "SN-R011"))])
def test_a_return_the_other_ledger_writes_opens_the_ledger_that_lacks_it(client, make_case, local, monkeypatch, ruled, wide, back):
    """A payment and its return both missing leave the balances closed. The next row that proves them closed can
    stand long after the pair: whatever the other ledger books up to it must be there."""
    cid, anchor, _ = _books(client, make_case, wide=wide, after=[back])
    _runtime(local, monkeypatch, path=pair_assessed.PAYER_PATH)
    review(client, cid, anchor)
    near = back[0] < "2041-03-06"
    assert _settled(client, cid, "pair")["reason"] == ("pair_return_open" if near else "pair_ledger_open")
    assert not _decisions(cid) and not ruled


@pytest.mark.parametrize("stamp,currency,booked,outcome", [
    ("10:30:00", "CNY", False, "pair_return_open"), ("10:30:00", "", False, "pair_return_open"),
    # At or just after the row that proves the balances closed.
    ("2041-03-20 11:00:00", "CNY", False, "pair_ledger_open"), ("2041-03-20 11:00:20", "CNY", False, "pair_ledger_open"),
    ("10:30:00", "CNY", True, None)])
def test_what_a_third_ledger_pays_in_must_be_in_the_payer_s_own(
        client, make_case, local, monkeypatch, ruled, stamp, currency, booked, outcome):
    """The payer's ledger lacks a payment and what a third account sent it: its balances still close."""
    cid = make_case("Synthetic third ledger")
    left = [row("2041-02-20 09:00:00", A, Z, "借", 1, 1000), row("10:00:00", A, B, "借", 43, 957, "SN-P008"),
            *([row("10:30:00", A, C, "贷", 43, 1000, "SN-P009")] if booked else []),
            row("2041-03-20 11:00:00", A, Z, "贷", 1, 1001 if booked else 958)]
    ours = register(client, cid, book("debit.csv", left))
    register(client, cid, book("credit.csv", [row("2041-02-20 09:00:00", B, Z, "借", 1, 500),
                                              row("10:00:05", B, A, "贷", 43, 543, "SN-R009")]))
    sent = row(stamp, C, A, "借", 43, 100, "SN-C001")
    sent[HEAD.index("币种")] = currency
    register(client, cid, book("third.csv", [sent]))
    _runtime(local, monkeypatch)
    review(client, cid, int(ours["rows"][3]["flow_id"]))
    assert _settled(client, cid, "pair")["reason"] == outcome and bool(_decisions(cid)) is (outcome is None)
    # The mutual rule leaves it as well, and folds the pair where the ledger has the row.
    assert bool(ruled) is (outcome is None)


@pytest.mark.parametrize("onward,reason", [
    (row("10:01:40", B, C, "借", 43, 500, "SN-R011"), None),
    # The same holder's other number, and a number beside no name, may still be the payer.
    ([*row("10:01:40", B, C, "借", 43, 500, "SN-R011")[:4], "合成甲", *row("10:01:40", B, C, "借", 43, 500, "SN-R011")[5:]],
     "pair_return_open"),
    ([*row("10:01:40", B, C, "借", 43, 500, "SN-R011")[:4], "", *row("10:01:40", B, C, "借", 43, 500, "SN-R011")[5:]],
     "pair_return_open"),
])
def test_what_the_payee_pays_on_to_somebody_else_is_no_return(client, make_case, local, monkeypatch, onward, reason):
    """The payer's ledger does not write its own holder: the payee's names it beside its number."""
    cid = make_case("Synthetic paid on")
    left = [row("2041-02-20 09:00:00", A, Z, "借", 1, 1000), row("10:00:00", A, B, "借", 43, 957, "SN-P008"),
            row("2041-03-20 11:00:00", A, Z, "贷", 1, 958)]
    for item in left:
        item[2] = ""
    ours = register(client, cid, book("debit.csv", left))
    register(client, cid, book("credit.csv", [row("2041-02-20 09:00:00", B, Z, "借", 1, 500),
                                              row("10:00:05", B, A, "贷", 43, 543, "SN-R009"), onward]))
    _runtime(local, monkeypatch)
    review(client, cid, int(ours["rows"][3]["flow_id"]))
    assert _settled(client, cid, "pair")["reason"] == reason and bool(_decisions(cid)) is (reason is None)


@pytest.mark.parametrize("payer,onward", [
    ("HECHENGJIA", "合成甲"), ("合成乙", "合成甲"), ("待清算", "合成甲"), ("合成甲", "待清算"),
    ("合成甲科技有限公司", "合成甲科技"), ("合成甲科技有限公司", "合成甲科技有限公"),
    ("合成甲科技有限公司", "合成甲公司"), ("HE CHENGJIA", "CHENGJIA HE"),
    ("合成甲", "合成*甲某"), ("合成甲", "无"),
])
def test_a_name_that_may_be_the_payers_leaves_the_return_open(client, make_case, local, monkeypatch, payer, onward):
    """The payer's ledger does not write its holder, and the payee's writes it two ways."""
    cid = make_case("Synthetic holder written two ways")
    left = [row("09:00:00", A, Z, "借", 1, 1000), row("10:00:00", A, B, "借", 43, 957, "SN-P008"),
            row("11:00:00", A, Z, "贷", 1, 958)]
    right = [row("10:00:05", B, A, "贷", 43, 543, "SN-R009"), row("10:01:40", B, C, "借", 43, 500, "SN-R011")]
    for item in left:
        item[2] = ""
    right[0][4], right[1][4] = payer, onward
    ours = register(client, cid, book("debit.csv", left))
    register(client, cid, book("credit.csv", right))
    _runtime(local, monkeypatch)
    review(client, cid, int(ours["rows"][3]["flow_id"]))
    assert _settled(client, cid, "pair")["reason"] == "pair_return_open" and not _decisions(cid)


@pytest.mark.parametrize("lag", [3, 4, 9])
def test_two_transfers_each_sent_back_within_ten_days_are_no_pair(client, make_case, local, monkeypatch, lag):
    """Each ledger lacks what the other books the other way: the two rows are the two returns."""
    cid = make_case("Synthetic both sent back")

    def day(number, clock="12:00:00"):
        return f"2041-03-{number:02} {clock}"
    ours = register(client, cid, book("debit.csv", [
        row(day(9), A, Z, "借", 1, 1000), row(day(10, "10:00:00"), A, B, "借", 43, 957, "SN-P008"),
        row(day(10, "10:30:00"), A, Z, "借", 1, 956), row(day(10 + lag), A, B, "贷", 43, 999, "SN-P010"),
        row(day(25), A, Z, "借", 1, 998)]))
    register(client, cid, book("credit.csv", [
        row(day(10 - lag), B, A, "借", 43, 457, "SN-R001"), row(day(10, "10:00:05"), B, A, "贷", 43, 700, "SN-R009")]))
    _runtime(local, monkeypatch)
    review(client, cid, int(ours["rows"][3]["flow_id"]))
    assert _settled(client, cid, "pair")["reason"] == "pair_return_open" and not _decisions(cid)


@pytest.mark.parametrize("holder,own,peer,note,reason", [
    ("合成丙", C, Z, "", None),
    # The same holder's other number, no holder told, or one of the pair's numbers written anywhere.
    ("合成甲", C, Z, "", "pair_unread_open"), ("", C, Z, "", "pair_unread_open"), ("合成丙", C, B, "", "pair_unread_open"),
    ("合成丙", C, Z, f"转自{A}", "pair_unread_open"),
    # A number without a ledger in the case, or none.
    ("合成丙", "SYN-D-0004", Z, "", "pair_unread_open"), ("合成丙", "", Z, "", "pair_unread_open"),
])
def test_an_unread_row_of_somebody_elses_ledger_is_no_rival(client, make_case, local, monkeypatch, holder, own, peer, note, reason):
    cid, anchor, _ = _books(client, make_case)
    booked, lost = row("2041-03-02 08:00:00", C, Z, "借", 7, 100), row("10:00:02", C, Z, "借", 43, 57)
    booked[2] = lost[2] = holder
    # A flag the import cannot read keeps the row out, as no balance tells its direction.
    lost[1], lost[3], lost[5], lost[7], lost[-1] = own, peer, "未确定", "", note
    register(client, cid, book("third.csv", [booked, lost]))
    _runtime(local, monkeypatch)
    review(client, cid, anchor)
    assert _settled(client, cid, "pair")["reason"] == reason and bool(_decisions(cid)) is (reason is None)


@pytest.mark.parametrize("currency", ["CNY", "未知币"])
@pytest.mark.parametrize("peer,reason", [(Z, None), (B, "pair_rival_open")])
def test_a_counted_row_whose_currency_nobody_can_read_may_be_in_any(client, make_case, local, monkeypatch, currency, peer, reason):
    cid, anchor, _ = _books(client, make_case)
    booked, other = row("2041-03-02 08:00:00", C, Z, "借", 7, 100), row("10:00:02", C, peer, "借", 43, 57)
    other[8] = currency
    third = register(client, cid, book("third.csv", [booked, other]))
    assert len(third["rows"]) == 2
    _runtime(local, monkeypatch)
    review(client, cid, anchor)
    assert _settled(client, cid, "pair")["reason"] == reason and bool(_decisions(cid)) is (reason is None)


@pytest.mark.parametrize("theirs,received,reason", [
    # Each ledger pays and is paid back. Neither row says so, and all four lie within two minutes.
    ("10:00:40", "10:01:30", "pair_return_open"),
    # In one second with the receipt it may stand on either side.
    ("10:00:40", "10:00:40", "pair_return_open"),
    # A second transfer, back, after the first: the same order in both ledgers.
    ("10:01:12", "10:00:05", None),
])
def test_two_payments_each_sent_back_at_once_are_no_pair(client, make_case, local, monkeypatch, ruled, theirs, received, reason):
    cid = make_case("Synthetic crossing")
    ours = register(client, cid, book("debit.csv", [
        row("2041-02-20 09:00:00", A, Z, "借", 1, 1000), row("10:00:00", A, B, "借", 43, 957, "SN-P008"),
        row("10:01:15", A, B, "贷", 43, 1000, "SN-P010"), row("2041-03-20 11:00:00", A, Z, "贷", 1, 1001)]))
    first, second = sorted([(theirs, "借", "SN-R001"), (received, "贷", "SN-R009")])
    left = 500 + (43 if first[1] == "贷" else -43)
    register(client, cid, book("credit.csv", [
        row("2041-02-20 09:00:00", B, Z, "借", 1, 500), row(first[0], B, A, first[1], 43, left, first[2]),
        # Its ledger does not close, or the rule would settle the pair first.
        row(second[0], B, A, second[1], 43, 500, second[2]), row("2041-03-20 11:00:00", B, Z, "贷", 1, 601)]))
    _runtime(local, monkeypatch, path=pair_assessed.PAYER_PATH)
    review(client, cid, int(ours["rows"][3]["flow_id"]))
    assert _settled(client, cid, "pair")["reason"] == reason and bool(_decisions(cid)) is (reason is None)
    # Nor does the mutual rule fold them, where the payee's balances prove a gap.
    assert not ruled


def test_a_receipt_that_may_be_its_own_payment_sent_back_is_left_open(client, make_case, local, monkeypatch):
    """Both ledgers whole: the payee paid the same amount before, the payer received it back long after."""
    cid, anchor, _ = _books(client, make_case, received=[row("08:00:00", B, A, "借", 43, 500, "SN-R001")])
    _runtime(local, monkeypatch)
    review(client, cid, anchor)
    assert _settled(client, cid, "pair")["reason"] == "pair_return_open" and not _decisions(cid)


@pytest.mark.parametrize("received", [
    [],                                                                  # Nothing before the receipt.
    [row("2041-03-01 09:00:00", B, Z, "借", 1, 500)],                     # Not as far back as a counterpart can be.
    [row("2041-02-20 09:00:00", B, Z, "借", 1, 700), row("09:00:00", B, Z, "借", 1, 500)],  # Something is missing.
])
def test_a_payee_whose_days_before_the_receipt_are_not_whole_is_left_open(client, make_case, local, monkeypatch, received):
    """What it does not show may be its own payment of the amount, which this receipt sends back."""
    cid = make_case("Synthetic payee cut short")
    ours = register(client, cid, book("debit.csv", [
        row("09:00:00", A, Z, "借", 1, 1000), row("10:00:00", A, B, "借", 43, 957, "SN-P008"), row("11:00:00", A, Z, "贷", 1, 958)]))
    register(client, cid, book("credit.csv", [*received, row("10:00:05", B, A, "贷", 43, 543, "SN-R009")]))
    _runtime(local, monkeypatch)
    review(client, cid, int(ours["rows"][3]["flow_id"]))
    assert _settled(client, cid, "pair")["reason"] == "pair_payee_open" and not _decisions(cid)


def _against(client, cid, paid, received):
    """The payer's rows from 20 February to 20 March, and the payee's from the same day on: [(stamp, way, amount)]."""
    receipts = []
    for own, peer, opening, items in ((A, B, 1000, paid), (B, A, 500, received)):
        rows, balance = [row("2041-02-20 09:00:00", own, Z, "借", 1, opening)], opening
        for stamp, way, *shown in items:
            if way == "其他":
                balance -= 1
                rows.append(row(stamp, own, Z, "借", 1, balance))
                continue
            balance += 43 if way == "贷" else -43
            rows.append(row(stamp, own, peer, way, 43, balance) if shown != [None] else None)
        rows.append(row("2041-03-20 09:00:00", own, Z, "借", 1, balance - 1))
        receipts.append(register(client, cid, book(f"{own}.csv", list(filter(None, rows)))))
    return receipts


@pytest.mark.parametrize("paid,received,found", [
    # Two days late, and the only payment for it.
    ([("10:00:00", "借")], [("2041-03-04 09:00:00", "贷")], pair_assessed.LATE_PATH),
    # The payment asked about, and a later one the receipt stands before.
    ([("10:00:00", "借"), ("10:04:00", "借")], [("10:00:30", "贷")], pair_assessed.PAYER_PATH),
    # The payee misses one after the receipt: the later payment's.
    ([("10:00:00", "借"), ("10:04:00", "借")], [("10:00:30", "贷"), ("10:04:10", "贷", None)],
     pair_assessed.PAYER_PATH),
    # It misses one, and the payer books no later payment: the receipt may be an older payment's, and this one's lost.
    ([("10:00:00", "借")], [("10:00:30", "贷"), ("10:04:10", "贷", None)], "pair_ledger_short"),
    # One later payment, and two receipts missing at two places.
    ([("10:00:00", "借"), ("10:04:00", "借")],
     [("10:00:30", "贷"), ("10:04:10", "贷", None), ("12:00:00", "其他"), ("13:00:00", "贷", None)], "pair_ledger_short"),
    # Its clock may run minutes behind: the first payment's receipt stands before this one, or is missing there.
    ([("10:00:00", "借"), ("10:04:00", "借")], [("09:56:30", "贷"), ("10:00:30", "贷")], "pair_rival_open"),
    ([("10:00:00", "借"), ("10:04:00", "借")], [("09:56:30", "贷", None), ("10:00:30", "贷")], "pair_rival_open"),
    # An earlier payment, or one within two minutes after the receipt, may be its own; so may a missing one.
    ([("2041-03-01 10:00:00", "借"), ("10:00:00", "借")], [("10:30:00", "贷")], "pair_rival_open"),
    ([("10:00:00", "借"), ("10:02:00", "借")], [("10:00:30", "贷")], "pair_rival_open"),
    ([("2041-03-01 10:00:00", "借", None), ("10:00:00", "借")], [("10:30:00", "贷")], "pair_clocks_apart"),
    # The payment came back, and nothing in the payee's ledger sent it: the receipt is another one's.
    ([("10:00:00", "借"), ("10:20:00", "贷")], [("10:30:00", "贷")], "pair_return_open"),
])
def test_a_payer_whole_and_a_payee_whole_up_to_the_receipt_prove_the_only_payment(
        client, make_case, paid, received, found):
    cid = make_case("Synthetic backwards")
    def full(items):
        return [(stamp if len(stamp) > 8 else f"2041-03-02 {stamp}", *rest) for stamp, *rest in items]
    paid, received = full(paid), full(received)
    ours, theirs = _against(client, cid, paid, received)
    asked = 2 + [item[0] for item in paid if len(item) == 2].index("2041-03-02 10:00:00") + 1
    anchor = int(ours["rows"][asked]["flow_id"])
    mine = [item[0] for item in received if len(item) == 2]
    peer = int(theirs["rows"][3 + mine.index("2041-03-02 10:00:30" if "2041-03-02 10:00:30" in mine else mine[-1])]["flow_id"])
    group = mirror_pairs._GroupPairs(cid, {anchor: "payer", peer: "payee"})
    records = evidence_pair.load(cid, [str(anchor), str(peer)], neighbours=False).records
    held = pair_assessed.verify(cid, group, (anchor, peer), records, evidence_pair.originals(cid, records))
    assert found == (held.path or held.reason)


def test_a_table_without_a_currency_is_held_in_yuan(client, make_case, local, monkeypatch):
    cid, anchor, _ = _books(client, make_case, currency=False)
    _runtime(local, monkeypatch)
    review(client, cid, anchor)
    assert _settled(client, cid, "pair")["outcome"] == "adopted"


@pytest.mark.parametrize("position", [3, 4])
def test_a_competition_that_changes_before_the_write_is_refused(client, make_case, local, monkeypatch, position):
    """The checks are the precheck, the answer's, the authorization's and the write's own."""
    cid, anchor, _ = _books(client, make_case)
    _runtime(local, monkeypatch)
    real, calls = pair_assessed.verify, []

    def verify(*args):
        held = real(*args)
        calls.append(held)
        return held._replace(scope_digest="0" * 64) if len(calls) == position else held

    monkeypatch.setattr(pair_assessed, "verify", verify)
    review(client, cid, anchor)
    _settled(client, cid, "pair")
    assert len(calls) == position and not _decisions(cid)


def test_competition_lists_every_posting_an_independent_search_finds(client, make_case):
    extra = [row("08:00:00", B, A, "贷", 43, 457, "SN-R001"), row("08:10:00", B, C, "贷", 43, 500, "SN-R002"),
             row("08:20:00", B, A, "贷", 7, 507, "SN-R003"), row("08:30:00", B, A, "借", 7, 500, "SN-R004")]
    cid, anchor, peer = _books(client, make_case, received=extra)
    rows = {r["id"]: r for r in db.q_raw("select * from effective_flows where case_id=?", [cid])}
    pair = rows[anchor], rows[peer]
    books = pair_books.Books(pair_books.Case(cid, [(anchor, peer)]), [(anchor, peer)])
    found = {rival.flow_id: rival.why for rival in pair_assessed.competition(books, pair)}
    expected = {key: "names_another" if C in (r["payer_account"], r["payee_account"]) else None
                for key, r in rows.items() if key not in (anchor, peer) and r["amount"] == 43
                and any(r["self_account"] == own["self_account"]
                        and (r["payer_account"] == own["self_account"]) == (own["payer_account"] == own["self_account"])
                        for own in pair)}
    assert len(expected) == 2 and found == expected


def test_the_background_asks_without_a_card_and_an_opened_card_reuses_the_answer(
        client, make_case, local, monkeypatch):
    cid, anchor, peer = _books(client, make_case)
    runtime, _ = _runtime(local, monkeypatch, choice=card_queue._ABSTAIN)
    [position] = pair_group.feed(cid)
    assert pair_group.ask(client.app, cid, position)["state"] == "pending"
    assert _settled(client, cid, "pair")["outcome"] == "undecided" and len(runtime.seen) == 2
    for opened in (anchor, peer):
        assert review(client, cid, opened)["review"]["model_check"]["state"] == "unresolved"
    assert len(runtime.seen) == 2
    assert pair_group.ask(client.app, cid, "group:" + "0" * 64) is None


def test_the_background_writes_what_the_card_would(client, make_case, local, monkeypatch):
    cid, _, _ = _books(client, make_case)
    before = state(client, cid)
    _runtime(local, monkeypatch)
    [position] = pair_group.feed(cid)
    pair_group.ask(client.app, cid, position)
    assert _settled(client, cid, "pair")["outcome"] == "adopted"
    assert state(client, cid)[0] == before[0] - 1 and pair_group.feed(cid) == []


@pytest.mark.parametrize("last", ["same", "separate"])
def test_a_model_never_takes_a_record_the_user_paired(client, make_case, local, monkeypatch, last):
    """The user's own "same" outlives the withdrawal of its other record; only the user takes it back."""
    cid, anchor, peer = _books(client, make_case)
    other = register(client, cid, book("other.csv", [row("2041-03-09 10:00:20", B, A, "贷", 43, 700, "SN-R050")]))
    far = int(other["rows"][2]["flow_id"])
    name_pairs(client, cid, [{"kept": str(anchor), "folded": str(far)}])
    if last == "separate":
        [group] = [g for g in review(client, cid, anchor)["mirror_groups"] if str(far) in g["member_ids"]]
        assert decide(client, cid, group, "separate").status_code == 200
    assert withdraw(client, cid, other) == 200
    assert mirror_pairs._user_paired(cid, {anchor, peer}) is (last == "same")
    _runtime(local, monkeypatch)
    review(client, cid, anchor)
    _settled(client, cid, "pair")
    assert [d for d in _decisions(cid) if d["actor"] == "model"] == [] or last == "separate"


def test_overturning_the_same_rows_imported_again_still_pauses_the_unit(client, make_case, local, monkeypatch):
    cid = make_case("Synthetic imported again")
    ours = register(client, cid, book("debit.csv", [row("2041-02-20 09:00:00", A, Z, "借", 1, 1000),
        row("10:00:00", A, B, "借", 43, 957, "SN-P008"), row("2041-03-20 11:00:00", A, Z, "贷", 1, 958)]))
    receipt = [row("2041-02-20 09:00:00", B, Z, "借", 1, 500), row("10:00:05", B, A, "贷", 43, 543, "SN-R009")]
    theirs, anchor = register(client, cid, book("credit.csv", receipt)), int(ours["rows"][3]["flow_id"])
    _, entry = _runtime(local, monkeypatch)
    review(client, cid, anchor)
    assert _settled(client, cid, "pair")["outcome"] == "adopted"
    monkeypatch.delattr(client.app.state, "model_runtime")
    assert withdraw(client, cid, theirs) == 200
    again = int(register(client, cid, book("credit-again.csv", receipt))["rows"][3]["flow_id"])
    [group] = [g for g in mirror_pairs.groups_for_rows(cid, [anchor]) if str(again) in g["member_ids"]]
    assert group["verdict"] is None and not calibration.paused(entry)
    assert decide(client, cid, group, "separate").status_code == 200
    assert calibration.paused(entry)


def test_the_shipped_domain_still_reports_a_case_over_the_unread_limit(client, make_case, local, monkeypatch):
    from app.services.decisions import pending_clock

    cid, anchor, _ = _books(client, make_case)
    local()
    monkeypatch.setattr(pair_group, "MODEL_PATH", False)
    monkeypatch.setattr(pending_clock, "over_budget", lambda case_id: True)
    review(client, cid, anchor)
    [attempt] = db.q_raw("select outcome,reason from model_attempts where case_id=?", [cid])
    assert (attempt["outcome"], attempt["reason"]) == ("over_budget", "input_over_budget")


_SHORT = ("交易流水号", "交易金额", "摘要")
_MISMATCH, _UNREAD = {"column_count_mismatch"}, {"missing_identity"}


@pytest.mark.parametrize("cells,issues,heads,amount,possible", [
    (["A1", "1,043.00", "x"], _UNREAD, _SHORT, "1043", True),
    (["A1", "44.00", "x"], _UNREAD, _SHORT, "43", False),
    (["A1", "0.00", "x"], _UNREAD, _SHORT, "43", False),
    (["A1", "", "x"], {"missing_amount"}, _SHORT, "43", True),
    (["A1", "586.00", "贷43.00"], _UNREAD, _SHORT, "43", True),
    (["A1", "43,00", "x"], _UNREAD, _SHORT, "43", True),
    (["A1", "", "0.00", "x"], {"missing_amount"}, ("交易流水号", "收入金额", "支出金额", "摘要"), "43", True),
    (["A1", "44.00", "肆拾叁元整"], _UNREAD, _SHORT, "43", True),
    # A unit not known.
    (["A1", "0.0043", "x"], {"unknown_unit"}, _SHORT, "43.21", True),
    (["A1", "4300", "x"], {"unknown_unit"}, _SHORT, "43", True),
    (["A1", "0.0044", "x"], {"unknown_unit"}, _SHORT, "43.21", False),
    # An amount column the program does not know.
    *[(["12", text, "x"], _UNREAD, ("序号", "发生数", "说明"), "43", True)
      for text in ("43.00CR", "CNY43.00", "人民币肆拾叁元整", "4.3E1", "44.00")],
    # Cells that do not fit their headings.
    (["A1", "1", "043.00", "x"], _MISMATCH, _SHORT, "1043", True),
    (["A1", "1", "234", "567", "890.00", "x"], _MISMATCH, _SHORT, "1234567890", True),
    (["A1", "44.00", "x", "y"], _MISMATCH, _SHORT, "43", False),
    (["A1", "x"], _MISMATCH, _SHORT, "43", True),
    (["A1", "合成分局", "4300", "工作单位"], _MISMATCH, _SHORT, "43", False),
    (["A1", "0.0043万元", "x", "y"], _MISMATCH, _SHORT, "43", True),
    (["12", "0.0043", "x", "y"], _MISMATCH, ("交易流水号", "交易金额(万元)", "摘要"), "43", True),
    (["乙 4300 贷"], _MISMATCH, ("交易流水号", "交易金额(分)", "摘要"), "43", True),
    (["2041年3月2日 转账"], {"unknown_table"}, (), "43", True),
    (["20410302", "43.00", "2010-05-01", "x", "y"], _MISMATCH, _SHORT, "43", True),
    # One cell: a line never split, words, or what is left of a row.
    (["2041-03-02 10:00:02,乙,SN-R010,43.00,586.00"], {"unknown_table"}, _SHORT, "43", True),
    (["乙,10:00:02,43.00,贷"], {"unknown_table"}, _SHORT, "43", True),
    (["2041-03-02,乙,贷,43,586"], {"unknown_table"}, _SHORT, "43", True),
    (["人民币肆拾叁元整"], {"unknown_table"}, _SHORT, "43", True),
    (["以下空白"], {"unknown_table"}, _SHORT, "43", False),
    (["", "", "转账"], _UNREAD, _SHORT, "43", True),
    (["2041-03-02 100.00 700.00 乙 贷"], {"unknown_table"}, _SHORT, "100", True),
    (["乙 200543.00 贷"], {"unknown_table"}, _SHORT, "200543", True),
    (["SN-R010,1,043.00,586.00 乙"], {"unknown_table"}, _SHORT, "1043", True),
    (["乙 2041-03-02 10:00:02 44.00"], {"unknown_table"}, _SHORT, "10", True),
    (["SN-R010", "", ""], _UNREAD, _SHORT, "43", True),
    (["2041-03-02 10:00:02", "", ""], {"missing_amount"}, ("交易时间", "交易金额", "摘要"), "43", True),
])
def test_an_unread_row_is_set_aside_only_by_an_amount_positively_read(cells, issues, heads, amount, possible):
    from datetime import date
    from decimal import Decimal
    from app import table_import
    from app.services.decisions import unread_postings

    def as_cells(texts):
        return {n: ("text", text) for n, text in enumerate(texts, 1)}

    reading = unread_postings._read(as_cells(cells), as_cells(heads), table_import.IDENTITY_PROFILE, issues)
    assert unread_postings._possible(reading, Decimal(amount), date(2041, 2, 26), date(2041, 3, 6)) is possible


@pytest.mark.parametrize("texts,possible", [
    (["2041年3月2日 转账"], True), (["2041-03-02 10:00:02", "", "转账"], True), (["6222020000000001234 转账"], True),
    (["打印时间：2041-03-02 10:00:02"], False), (["账号", "6222020000000001234"], False),
    (["起止日期：2041-01-01至2041-03-31"], False), (["查询时间：20410101 - 20410331", "币种：人民币"], False),
    (["以下空白"], False), (["第 43 页 共 43 笔"], False), (["金额 43.00"], True),
    # Beside other figures, which of them was the amount is not told. A day outside only when every date is whole.
    (["2041-03-02 44.00"], True), (["2041-03-02", "####", "SN-Q9001", "586.00"], True), (["2030-01-02 43.00"], False),
    *[(["2030-01-02 43.00 " + day], True) for day in ("03-02", "3月2日", "2041 03 02", "02-MAR-41", "51562", "20410302")],
    # Another cell's whole date says nothing of a time that writes no day.
    (["10:00:02", "43.00", "2040-01-01"], True), (["51562.41668981482", "43.00", "2040-01-01"], True),
    (["10:00:02 贷 43.00 合成甲 2040-01-01"], True), (["10:00:02", "####", "2040-01-01"], True),
    (["2030-01-02 10:00:00,乙,贷,43.00,586.00"], False), (["2030-01-02T10:00:00", "43.00"], False),
    (["交易时间：2041-03-02 10:00:02", "交易金额：####"], True), (["合计 2041-03-02", "####"], False),
])
def test_a_note_is_a_posting_when_it_writes_the_amount_or_lost_its_own(texts, possible):
    from datetime import date
    from decimal import Decimal
    from app import table_import
    from app.services.decisions import unread_postings

    cells = {n: ("text", text) for n, text in enumerate(texts, 1)}
    reading = unread_postings._read(cells, {}, table_import.IDENTITY_PROFILE, {"footer_note"}, note=True)
    assert unread_postings._possible(reading, Decimal(43), date(2041, 2, 26), date(2041, 3, 6)) is possible


def test_a_log_of_queries_is_a_list_of_another_kind():
    """Its rows run one empty cell past the headings and write long numbers and times, never an amount."""
    from datetime import date
    from decimal import Decimal
    from app import table_import
    from app.services.decisions import unread_postings

    names = ["任务流水号", "银行名称", "账卡号", "反馈时间", "反馈结果", "请求单号", "查询结果"]
    log = ["204103020000000000000000001", "合成银行", "6222020000000001234", "2041-03-02 10:00:02", "成功", "", "成功", ""]

    def possible(row, heads=names, listed=True):
        cells, heading = ({n: ("text", text) for n, text in enumerate(texts, 1)} for texts in (row, heads))
        reading = unread_postings._read(cells, heading, table_import.IDENTITY_PROFILE, {"column_count_mismatch"}, listed=listed)
        return unread_postings._possible(reading, Decimal(43), date(2041, 2, 26), date(2041, 3, 6))

    assert not possible(log) and not possible(["失败:[2041030200000000001]|!无返回", ""])
    assert possible([*log[:-1], "43.00"]) and possible([*log[:-1], "####"])
    # An amount frozen has not moved. One under a heading that may be of money moved has, and it may be lost.
    assert not possible(log, [*names[:5], "冻结金额", names[6]])
    assert all(possible(log, [*names[:5], head, names[6]]) for head in ("发生额", "冻结扣划金额", "借方", "扣划金额", "收款金额"))
    # With an amount among its headings, or in a file the import took for a ledger, it is a row like any other.
    assert possible(log, [*names[:-1], "交易金额"]) and possible(log, listed=False)


@pytest.mark.parametrize("texts,possible", [
    (["合成银行", "SYN-X-1", "43.00", "2040-01-01", "无"], True), (["合成银行", "SYN-X-1", "43.00", "", "20410302 转账"], True),
    (["合成银行", "SYN-X-1", "44.00", "2041-03-02", "无"], False), (["合成银行", "SYN-X-1", "####", "", "无"], True),
])
def test_a_row_of_a_list_is_a_posting_only_by_its_amount(texts, possible):
    from datetime import date
    from decimal import Decimal
    from app import table_import
    from app.services.decisions import unread_postings

    cells = {n: ("text", text) for n, text in enumerate(texts, 1)}
    reading = unread_postings._read(cells, {}, table_import.IDENTITY_PROFILE, {"auxiliary_table"}, note=True, listed=True)
    assert unread_postings._possible(reading, Decimal(43), date(2041, 2, 26), date(2041, 3, 6)) is possible


def test_a_unit_is_told_from_a_word_that_holds_its_character():
    from app.services.decisions.unread_postings import _UNIT

    for text in ("单位:分", "以分为单位", "金额以分为单位", "单位 分", "金额均为分", "以万元为单位", "以分计", "(万元)", "分"):
        assert _UNIT.search(text), text
    for text in ("单位:元", "以元为单位", "单位:人民币元", "合成分局", "工作单位 某厂", "上海分行", "均分账户"):
        assert not _UNIT.search(text), text


@pytest.mark.parametrize("heads,other", [
    (("银行名称", "账号", "冻结金额", "冻结开始日期", "备注"), True),
    (("序号", "记账日", "发生数", "对方", "说明"), False),
    (("交易时间", "账号", "备注"), False), (("账号", "交易金额", "备注"), False), (("账号", "", "备注"), False), ((), False),
])
def test_only_headings_that_name_no_posting_make_another_kind_of_table(heads, other):
    from app import table_import
    from app.services.decisions import unread_postings

    heading = {n: ("text", text) for n, text in enumerate(heads, 1)}
    assert unread_postings._another_kind(heading, table_import.IDENTITY_PROFILE) is other


@pytest.mark.parametrize("ours,own", [(("本方账号", "本方户名"), ()), (("渠道", "摘要"), ()), (None, ("SYN-0002",))])
def test_a_number_under_two_rows_of_headings_is_not_taken_for_the_rows_own(client, make_case, ours, own):
    """对方信息 over 账号: the lower row alone reads as the row's own account, and it is the counterparty's. So it
    is read only where a title stands above the headings (``ours`` None)."""
    import io
    from datetime import date
    from decimal import Decimal

    from openpyxl import Workbook

    from app.services.decisions import unread_postings

    workbook = Workbook()
    sheet = workbook.active
    sheet.append(["交易信息", None, None, None, None, "本方信息", None, "对方信息", None] if ours else ["合成流水"])
    sheet.append(["交易时间", "借贷标志", "交易金额", "账户余额", "币种", *(ours or ("渠道", "摘要")), "账号", "户名"])
    for cells in ("A1:E1", "F1:G1", "H1:I1") if ours else ():
        sheet.merge_cells(cells)
    sheet.append(["2041-03-02 10:00:00", "借", "43.00", "957.00", "CNY", "SYN-0001", "合成甲", "SYN-0002", "合成乙"])
    sheet.append(["2041-03-03 10:00:00", "", "44.00", "", "CNY", "", "", "SYN-0002", "合成乙"])
    stream = io.BytesIO()
    workbook.save(stream)
    cid = make_case("SYN two rows of headings")
    register(client, cid, ("two.xlsx", stream.getvalue()))
    [(read, line)] = unread_postings.open_rows(unread_postings.readings(cid), Decimal(44), date(2041, 3, 1), date(2041, 3, 6))
    assert read == own and "SYN-0002" in line
