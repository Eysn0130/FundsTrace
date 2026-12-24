"""A reversal and its original in two files of one case (2026-12-24)."""
import itertools

import pytest

from app import case_reversals, db, source_ledger
from test_amount_direction_rules import A, B, C, _csv, _import, _money_flows

HEAD = ["交易时间", "本方账号", "本方户名", "对方账号", "对方户名", "收付标志", "交易金额", "余额", "币种", "摘要", "交易流水号"]


def _row(time, way, amount, balance, other, summary, number, own=A):
    return [f"2026-{time}", own, "甲", other, "乙", way, amount, balance, "CNY", summary, number]


BEFORE = [_row("01-05 10:00:00", "进", "9000.00", "19000.00", C, "转账", "N1"),
          _row("01-06 10:00:00", "出", "500.00", "18500.00", B, "转账", "N2")]
PAID = _row("01-10 10:00:00", "出", "300.00", "18200.00", B, "转账", "N3")
BACK = _row("01-10 10:06:00", "进", "300.00", "18500.00", B, "冲正", "N4")
AFTER = [_row("01-15 10:00:00", "进", "33.00", "18533.00", C, "转账", "N5")]
WHOLE = [*BEFORE, PAID, BACK, *AFTER]
LEFT = [("0000SYNA", "0000SYNB", "500.00"), ("0000SYNC", "0000SYNA", "33.00"), ("0000SYNC", "0000SYNA", "9000.00")]


def _load(client, cid, **files):
    for name, rows in files.items():
        _import(client, cid, f"{name}.csv", _csv(HEAD, rows))


def _edges(client, cid):
    ids = [int(row["id"]) for row in client.get(f"/api/v1/cases/{cid}/flows", params={"granularity": "observations"}).json()["items"]]
    assert client.post("/api/track", json={"case_id": cid, "flow_ids": ids}).status_code == 200
    return client.get("/api/graph", params={"case_id": cid}).json()["edges"]


def _dots(client, cid):
    return sum(edge.get("possible_reversal", {}).get("count", 0) for edge in _edges(client, cid))


@pytest.mark.parametrize("order", list(itertools.permutations(("a", "b"))))
def test_a_reversal_in_the_next_file_takes_its_original_back(client, make_case, order):
    cid, files = make_case("跨文件冲正"), {"a": [*BEFORE, PAID], "b": [BACK, *AFTER]}
    _load(client, cid, **{name: files[name] for name in order})
    assert _money_flows(client, cid) == LEFT
    edges = _edges(client, cid)
    assert not any(edge.get("possible_reversal") for edge in edges) and sum(edge["cnt"] for edge in edges) == 3
    assert source_ledger.question_counts(int(cid))["possible_reversal"] == 0
    pairs = db.q_raw("select flow_id,role from case_reversals where case_id=? and paired", [int(cid)])
    assert sorted(row["role"] for row in pairs) == ["reversal", "reversed"]
    notes = [source_ledger.direction_question_note(int(cid), row["flow_id"]) for row in pairs]
    assert all("同一对冲正" in note for note in notes) and {"a.csv" in note for note in notes} == {True, False}


def test_the_original_imported_later_ends_the_question_and_its_withdrawal_asks_again(client, make_case):
    cid = make_case("补导入原件")
    _load(client, cid, b=[BACK, *AFTER])
    assert _dots(client, cid) == 1 and ("0000SYNB", "0000SYNA", "300.00") in _money_flows(client, cid)
    _load(client, cid, a=[*BEFORE, PAID])
    assert _money_flows(client, cid) == LEFT and _dots(client, cid) == 0
    batch = db.q_raw("""select distinct f.batch_id from flows f join flow_sources s on s.case_id=f.case_id and s.flow_id=f.id
        join import_sources p on p.case_id=s.case_id and p.source_id=s.source_id where f.case_id=? and p.filename='a.csv'""", [int(cid)])[0]["batch_id"]
    from app.services import imports
    imports.withdraw_batch(int(cid), batch)
    assert ("0000SYNB", "0000SYNA", "300.00") in _money_flows(client, cid) and _dots(client, cid) == 1


@pytest.mark.parametrize("order", list(itertools.permutations(("a", "b", "w"))))
def test_two_exports_of_one_ledger_hold_one_pair(client, make_case, order):
    cid, files = make_case("两份导出"), {"a": [*BEFORE, PAID], "b": [BACK, *AFTER], "w": WHOLE}
    _load(client, cid, **{name: files[name] for name in order})
    assert _money_flows(client, cid) == LEFT and _dots(client, cid) == 0


@pytest.mark.parametrize("part", ([*BEFORE, PAID], [BACK, *AFTER]))
def test_a_file_that_repeats_one_half_of_a_pair_adds_nothing(client, make_case, part):
    cid = make_case("只重复一半")
    _load(client, cid, w=WHOLE, part=part)
    assert _money_flows(client, cid) == LEFT and _dots(client, cid) == 0


def test_the_same_original_in_two_exports_is_taken_back_once(client, make_case):
    """A second payment of the amount, of another day, stands."""
    cid, other = make_case("两份原交易"), _row("01-07 09:00:00", "出", "300.00", "18200.00", B, "转账", "N2A")
    paid, back = [*PAID], [*BACK]
    paid[7], back[7] = "17900.00", "18200.00"
    _load(client, cid, a=[*BEFORE, other, paid], again=[other, paid], b=[back])
    assert _money_flows(client, cid).count(("0000SYNA", "0000SYNB", "300.00")) == 1
    assert ("0000SYNB", "0000SYNA", "300.00") not in _money_flows(client, cid) and _dots(client, cid) == 0


@pytest.mark.parametrize("paid", (
    _row("01-10 10:00:00", "出", "300.00", "18200.00", C, "转账", "N3"),    # another party
    _row("01-10 10:30:00", "出", "300.00", "18200.00", B, "转账", "N3"),    # after its reversal
    _row("01-10 10:00:00", "出", "301.00", "18199.00", B, "转账", "N3"),    # another amount
    _row("01-10 10:00:00", "进", "300.00", "18800.00", B, "转账", "N3"),    # the same way
))
def test_what_is_no_original_within_a_file_is_none_in_another(client, make_case, paid):
    cid, back = make_case("不是原交易"), [*BACK]
    if paid[5] == "进":
        back[7] = "19100.00"
    _load(client, cid, a=[*BEFORE, paid], b=[back, *AFTER])
    assert len(_money_flows(client, cid)) == 5 and _dots(client, cid) == 1


def test_another_account_answers_no_reversal(client, make_case):
    cid = make_case("别的账户")
    _load(client, cid, a=[_row("01-10 10:00:00", "出", "300.00", "18200.00", B, "转账", "N3", own="0000SYNZ")], b=[BACK, *AFTER])
    assert ("0000SYNB", "0000SYNA", "300.00") in _money_flows(client, cid) and _dots(client, cid) == 1


def test_an_unworded_return_in_another_file_counts(client, make_case):
    cid, back = make_case("没写冲正"), [*BACK]
    back[9] = "转账"
    _load(client, cid, a=[*BEFORE, PAID], b=[back, *AFTER])
    assert len(_money_flows(client, cid)) == 5 and _dots(client, cid) == 0


def test_a_reversal_that_names_its_original_finds_it_months_before(client, make_case):
    cid, back = make_case("写明原流水号"), _row("03-02 10:06:00", "进", "300.00", "", B, "冲正 原流水号 TX20260110003", "N44")
    paid = [*PAID[:-1], "TX20260110003"]
    _load(client, cid, b=[back], a=[*BEFORE, paid])
    assert _money_flows(client, cid) == LEFT[:1] + LEFT[2:]


def test_one_half_that_nothing_proves_the_same_counts_with_a_dot(client, make_case):
    """Neither a balance nor a number: the payment of another export may be the one taken back there."""
    cid, bare = make_case("证明不了同一笔"), lambda rows: [[*row[:7], "", *row[8:10], ""] for row in rows]
    _load(client, cid, w=bare(WHOLE), a=bare([PAID]))
    assert _money_flows(client, cid).count(("0000SYNA", "0000SYNB", "300.00")) == 1
    [edge] = [edge for edge in _edges(client, cid) if edge.get("possible_reversal")]
    assert edge["possible_reversal"]["count"] == 1 and source_ledger.question_counts(int(cid))["possible_reversal"] == 1
    assert "待判定" in source_ledger.direction_question_note(int(cid), int(edge["possible_reversal"]["ids"][0]))


@pytest.mark.parametrize("way,amount,balance", (("出", "-300.00", "18500.00"), ("出", "-300.00", ""), ("出", "300.00", "18500.00"),
                                               ("", "300.00", ""), ("进", "300.00", "")))
def test_a_reversal_written_any_way_finds_its_original(client, make_case, way, amount, balance):
    cid = make_case("冲正的写法")
    _load(client, cid, a=[*BEFORE, PAID], b=[_row("01-10 10:06:00", way, amount, balance, B, "冲正", "N4"), *AFTER])
    assert _money_flows(client, cid) == LEFT and _dots(client, cid) == 0
    counts = source_ledger.question_counts(int(cid))
    assert not counts["direction"] and not counts["possible_reversal"]


def test_a_restored_case_finds_the_pair_again(client, make_case):
    cid = make_case("案件包")
    _load(client, cid, a=[*BEFORE, PAID], b=[BACK, *AFTER])
    package = client.get(f"/api/cases/{cid}/export")
    assert package.status_code == 200, package.text
    restored = client.post("/api/cases/import", files={"file": ("synthetic.fundcase", package.content)}).json()["case_id"]
    assert _money_flows(client, restored) == LEFT and _dots(client, restored) == 0


def test_whether_an_original_is_one_or_two_is_asked_before_it_is_taken(client, make_case):
    """Two exports write the payment, one without its number: both wait for the user, then the one payment goes."""
    cid, again = make_case("原交易两份编号不同"), [*PAID]
    again[10] = ""
    _load(client, cid, a=[PAID], c=[*BEFORE, again], b=[BACK])
    pending = db.q_raw("select left_id,right_id,group_key from same_side_group_pairs where case_id=? and judged is null", [int(cid)])
    assert len(pending) == 1 and not db.q_raw("select 1 from case_reversals where case_id=?", [int(cid)])
    from app import analysis_snapshot, same_side_pairs
    same_side_pairs.decide(int(cid), pending[0]["group_key"], [pending[0]["left_id"], pending[0]["right_id"]], "same",
                           analysis_snapshot.revision(int(cid)))
    assert _money_flows(client, cid) == [row for row in LEFT if row[2] != "33.00"]


def test_the_questions_of_a_long_file_are_read_within_a_small_memory(client, make_case):
    """Each source is read once: never every row of a file beside every other row of it."""
    cid = int(make_case("长账本"))
    db.x("insert into flow_sources select ?,'long',n,n,'imported' from range(1,30001) t(n)", [cid])
    db.x("insert into flow_sources values (?,'next',1,30001,'imported')", [cid])
    db.x("""insert into same_side_group_pairs(case_id,group_key,left_id,right_id,relation) values
            (?,'a',7,30001,'same'),(?,'b',8,9,'same')""", [cid, cid])
    limit = db.q_raw("select current_setting('memory_limit') m")[0]["m"]
    db.x("set memory_limit='400MB'")
    try:
        with db.import_transaction():  # As an import reads them: joins in their declared order.
            assert case_reversals._undecided(cid, set(range(1, 30002))) == {7, 30001}
    finally:
        db.x(f"set memory_limit='{limit}'")
