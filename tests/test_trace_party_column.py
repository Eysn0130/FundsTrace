"""One unread column judged to hold the other party's account: asked once per table, read row by row, taken back whole."""
import io
import json
from types import SimpleNamespace
import zipfile

import pytest

from app import db
from app.services import tracing
from app.services.decisions import calibration, queue, shown_text, trace_column_question as asking, trace_party_column as column, trace_route
from app.services.desktop_model_trial import Choice
from test_destination_verification import restore
from test_proven_destinations import A, B, C, graph, imported, rows_by, trace
from test_trace_answer import _answer
from test_trace_route import _reopen
from test_trace_settled_routes import _case, _drawn, _step, _withdraw, local, ledger  # noqa: F401

HEADING = "交易伙伴账号"
PARTIES = {"SYN甲方材料": "6217000010000011", "SYN乙方运输": "6217000010000022", "SYN丙方劳务": "6217000010000033"}
PAID = [("09:10", "20.01", "SYN甲方材料"), ("09:20", "30.02", "SYN乙方运输"), ("09:30", "1.00", "SYN甲方材料"),
        ("09:40", "1.00", "SYN乙方运输"), ("09:50", "1.00", "SYN丙方劳务"), ("09:55", "1.00", "SYN丙方劳务")]


def _table(heading=HEADING, *, numbers=PARTIES, extra=None):
    """100.03 in, then six payments. The import finds no column of the other party's account: the name stands in its own
    column and the number under ``heading``."""
    raw = ledger(-100, ("2026-05-01 09:00:00", B, "进", "100.03"),
                 *((f"2026-05-01 {clock}:00", C, "出", amount) for clock, amount, _ in PAID))
    lines = [line.split(",") for line in raw.decode().splitlines()]
    paid = iter(PAID)
    for at, line in enumerate(lines):
        if not at:
            added = [heading, *([extra[0]] if extra else [])]
        elif line[3] == C:
            line[4] = next(paid)[2]
            added = [numbers[line[4]], *([extra[1][line[4]]] if extra else [])]
        else:
            added = [line[3], *([line[3][:-2] + "77"] if extra else [])]
        line += added
        del line[3]
    return "".join(",".join(line) + "\n" for line in lines).encode()


def _open(client, make_case, raw=None, name="book.csv"):
    cid, ids, job = _case(client, make_case, raw or _table(), name)
    anchor = _anchor(ids)
    trace(client, cid, anchor, x=1)
    return cid, ids, job, anchor


def _anchor(ids):
    return next(key for (_, _, amount), key in ids.items() if amount == "100.03")


@pytest.fixture
def answers(client, monkeypatch):
    """The two models answer each option order as told; an entry of the calibration stands for the passed sealed test."""
    told = SimpleNamespace(choice=lambda model, options, state: asking.ADOPT, confidence=1.0, seen=[], entry=True)

    def first(provider, state, question, options, active):
        told.seen.append((state, question, tuple(options)))
        return {model: Choice(told.choice(model, options, json.loads(state)), told.confidence) for model in asking.MODELS}

    monkeypatch.setattr(column, "first_answers", first)
    entry = SimpleNamespace(first_threshold=.75, action="write")
    monkeypatch.setattr(column.calibration, "checked_unit", lambda *a: entry if told.entry else None)
    monkeypatch.setattr(column.calibration, "lookup", lambda *a: entry if told.entry else None)
    monkeypatch.setattr(column.calibration, "paused", lambda *a: False)
    return told


def _ask(client, cid, told):
    """What the feed does for this case: every listed table asked, answered and, where it passes, written back.
    Returns the reasons (None: written back)."""
    held = []
    service = SimpleNamespace(submit=held.append, _cancelled_now=lambda item: False)
    patch = pytest.MonkeyPatch()
    patch.setattr(column, "queue", SimpleNamespace(**{**vars(queue), "for_app": lambda app: service}))
    patch.setattr(column.calibration, "model_revision", lambda *a: "0" * 64)
    patch.setattr(column.calibration, "binding", lambda *a: "0" * 64)
    reasons = []
    try:
        for position in column.pending(cid, 0):
            column.ask(client.app, cid, position)
        for item in held:
            item.kept_first = {}
            snapshot = item.evidence()
            assert queue.REQUIRED_BINDING <= set(snapshot.binding)
            decision = item.answer(object(), snapshot)
            if not decision.gate.passed:
                reasons.append(decision.gate.reason)
                continue
            assert item.authorize(decision) is None
            with db.case_transaction(cid):
                reasons.append(item.adopt(decision, snapshot))
    finally:
        patch.undo()
    return reasons


def test_nothing_is_listed_or_asked_while_no_calibration_stands(client, make_case, local, monkeypatch):  # noqa: F811
    monkeypatch.setattr(calibration, "ENTRIES", ())
    runtime = local()
    cid, _, _, anchor = _open(client, make_case)
    assert not queue._calibrated("trace")
    assert _step(client, cid, anchor)["status"] == "pending"
    assert queue.for_app(client.app).wait_idle(120) and not runtime.seen
    assert not db.q_raw("select 1 from trace_party_columns where case_id=?", [cid])


def test_the_judged_column_names_the_party_of_every_row_and_never_an_amount(client, make_case, answers):
    cid, ids, _, anchor = _open(client, make_case)
    before = _step(client, cid, anchor)
    flows = db.q_raw("select * from flows where case_id=? order by id", [cid])
    assert before["status"] == "pending"
    assert _ask(client, cid, answers) == [None]
    # One column, in both option orders, with its heading and no cell of the table.
    [(state, question, options), (again, _, turned)] = answers.seen
    assert state == again and turned == options[::-1] and HEADING in state
    assert not any(value in state for value in (*PARTIES, *PARTIES.values()))
    for cold in (False, True):
        if cold:
            _reopen()
        step = _step(client, cid, anchor)
        assert (step["status"], step["party_basis"], step["answer"]["party"]) == ("proven", "judged", True)
        assert [(part["lower"], part["upper"]) for part in step["proof"]["allocations"]] == [(paid, paid) for _, paid, _ in PAID]
        assert f"“{HEADING}”列写着：{PARTIES['SYN甲方材料']}。据判断这一列是对方账号，金额仍只按余额核算。" in step["proof"]["sentence"]
        assert int(anchor) in _drawn(client, cid) and not graph(client, cid)["trace_pending"]
    assert db.q_raw("select * from flows where case_id=? order by id", [cid]) == flows
    assert column.pending(cid, 0) == [] and _ask(client, cid, answers) == []


@pytest.mark.parametrize("dissent", [("d1-2b", 0), ("d1-2b", 1), ("d3-nano", 0), ("d3-nano", 1)])
def test_one_answer_of_four_that_says_otherwise_leaves_the_step_open(client, make_case, answers, dissent):
    cid, _, _, anchor = _open(client, make_case)
    model, order = dissent
    answers.choice = lambda who, options, state: "OWN" if who == model and (next(iter(options)) != "PARTY") == bool(order) else "PARTY"
    assert _ask(client, cid, answers) == [column.NOT_PARTY]
    assert _step(client, cid, anchor)["status"] == "pending" and not column.states(cid)


def test_without_an_entry_of_the_calibration_nothing_is_written(client, make_case, answers):
    cid, _, _, anchor = _open(client, make_case)
    answers.entry = False
    assert _ask(client, cid, answers) == ["first_vote_unmeasured"]
    assert _step(client, cid, anchor)["status"] == "pending" and not column.states(cid)
    # The question was measured without the models' confidence, so none is asked for.
    answers.confidence, answers.entry = .4, True
    assert _ask(client, cid, answers) == [None]


def test_a_column_whose_numbers_do_not_follow_the_party_fails_the_check(client, make_case, answers):
    shared = dict.fromkeys(PARTIES, "6217000010000011")
    cid, _, _, anchor = _open(client, make_case, _table(numbers=shared))
    assert _ask(client, cid, answers) == [column.CHECK_FAILED]
    assert _step(client, cid, anchor)["status"] == "pending" and not column.states(cid)


def test_two_columns_that_both_pass_leave_the_table_open(client, make_case, answers, monkeypatch):
    monkeypatch.setattr(column, "_settles", lambda *a: True)  # Else such a table is not even asked (below).
    other = {name: number[:-2] + "77" + number[-1] for name, number in PARTIES.items()}
    cid, _, _, anchor = _open(client, make_case, _table(extra=("对面银行账号", other)))
    assert _ask(client, cid, answers) == [column.NOT_ONLY]
    assert _step(client, cid, anchor)["status"] == "pending" and not column.states(cid)


def test_a_table_no_answer_would_settle_is_not_asked(client, make_case, answers):
    """Two columns name two parties: whichever one were the account, the other one would keep the step open."""
    other = {name: number[:-2] + "77" + number[-1] for name, number in PARTIES.items()}
    cid, _, _, _ = _open(client, make_case, _table(extra=("他方账号", other)))
    assert _ask(client, cid, answers) == [] and not answers.seen


@pytest.mark.parametrize("heading", ["原交易伙伴账号", "商户账号", "号码1", "OPP_ACCT_NO", "交易伙伴证件账号", "交易伙伴账号请选择交易对方的账号或卡号"])
def test_a_heading_that_says_whose_it_is_or_nothing_is_never_asked(client, make_case, answers, heading):
    cid, _, _, _ = _open(client, make_case, _table(heading))
    assert _ask(client, cid, answers) == [] and not answers.seen


@pytest.mark.parametrize("why,headings", [
    (None, "交易伙伴账号 交易伙伴卡号 往来客户账号 他方账户号码 对面银行账号 交易夥伴賬號 交易伙伴 账号"),
    ("no_account", "会籍号 登记号码 客户档号 交易伙伴号码 交易伙伴户口号"), ("telling", "原交易伙伴账号 商户账号 客户编号账号 本方附属账号 交易伙伴证件账号"),
    ("neutral", "号码1 账号 卡号2 备用号码"), ("latin", "OPP_ACCT_NO 123"), ("long", "交易伙伴账号请选择交易对方的账号或卡号")])
def test_which_headings_are_asked_about(why, headings):
    for heading in headings.split() if why else [*headings.split()[:-2], "交易伙伴 账号"]:
        assert asking.ruled(heading, shown_text.kept) == why, heading


def _adopt(cid):
    """The column judged without asking: what a step reads from it is the question here."""
    [rows] = column._tables(cid).values()
    headings, _, _ = column._read_table(cid, rows[0])
    with db.case_transaction(cid):
        assert column.adopt(cid, rows[0], [name for name, _ in headings].index(HEADING) + 1, HEADING)


@pytest.mark.parametrize("cell,status", [("6217000010000033", "proven"), ("", "proven"), ("支付宝", "pending"), ("张三", "pending"), ("123", "pending"),
                                         ("尾号12", "pending"), ("6217****0033", "pending"), (A, "pending")])
def test_only_a_blank_cell_of_the_judged_column_names_no_one(client, make_case, cell, status):
    cid, _, _, anchor = _open(client, make_case, _table(numbers={**PARTIES, "SYN丙方劳务": cell}))
    _adopt(cid)
    step = _step(client, cid, anchor)
    assert step["status"] == status
    assert ("原件未写对方账号" in step["proof"]["sentence"] or "其余原件未写对方账号" in step["proof"]["sentence"]) == (cell == "")


@pytest.mark.parametrize("cell", ["支付宝", "张三", A])
def test_another_column_does_not_outrank_what_the_judged_one_writes(client, make_case, cell):
    beside = ("对方信息", dict(PARTIES))
    cid, _, _, anchor = _open(client, make_case, _table(numbers={**PARTIES, "SYN丙方劳务": cell}, extra=beside).replace(
        b"6222000050000077", b"6222000050000005").replace(b"6222000020000077", b"6222000020000002"))
    _adopt(cid)
    assert _step(client, cid, anchor)["status"] == "pending"


@pytest.mark.parametrize("mapped", [False, True])
def test_no_rule_reads_a_refused_column_in_any_reading(client, make_case, monkeypatch, mapped):
    """往来单位账号 is a heading a rule reads by itself. Refused, it names no one, whether or not the import mapped a party."""
    from app import analysis_snapshot, ledger_navigation
    raw = _table("往来单位账号") if not mapped else _table("往来单位账号").replace("本方户名,".encode(), "本方户名,对方账号,".encode(), 1).replace(
        ",甲,".encode(), ",甲,,".encode())
    cid, _, _, anchor = _open(client, make_case, raw)

    def told():
        with ledger_navigation.one_reading():
            window = trace_route._read(cid, int(anchor), analysis_snapshot.revision(cid))
            return window and window.told

    before = told()
    assert bool(before) is mapped  # Without a mapped column the table is not read at all.
    [locator] = [row for row in trace_route.trace_review._locators(cid, [int(anchor)], include_ledger=True)]
    header = raw.decode().splitlines()[0].split(",")
    with db.case_transaction(cid):
        column.refuse(cid, [column.place(locator, header.index("往来单位账号") + 1, "往来单位账号")])
    assert not told()


def test_an_answer_about_one_step_leaves_the_column_as_judged(client, make_case):
    cid, ids, _, anchor = _open(client, make_case)
    _adopt(cid)
    step = _step(client, cid, anchor)
    with db.case_transaction(cid):
        tracing._judge(cid, int(anchor), "target", [int(anchor)])
    assert set(column.states(cid).values()) == {column.READ}
    with db.case_transaction(cid):
        tracing._refuse_parties(cid, [int(anchor)], "target")
    assert step["status"] == "proven" and set(column.states(cid).values()) == {column.REFUSED}


def test_another_reading_that_maps_the_party_is_not_read_through_the_judged_column(client, make_case, monkeypatch):
    cid, _, _, anchor = _open(client, make_case)
    _adopt(cid)
    assert _step(client, cid, anchor)["status"] == "proven"
    real = trace_route.trace_review._counterparty_region
    monkeypatch.setattr(trace_route.trace_review, "_counterparty_region", lambda *a: real(*a) or [
        {"field": "counter_account", "column": "对方账号", "column_index": "99", "basis": "exact_header_alias", "header_row": "1"}])
    from app import analysis_snapshot, ledger_navigation
    with ledger_navigation.one_reading():
        window = trace_route._read(cid, int(anchor), analysis_snapshot.revision(cid))
        result = window and trace_route.rule_result(cid, window)
    assert window is not None and not window.columns and not (result and result.get("told"))


def test_taking_it_back_opens_every_step_of_the_table_and_holds_for_the_file_imported_again(client, make_case, answers):
    cid, ids, job, anchor = _open(client, make_case)
    copy = client.post("/api/canvases/clone", json={"case_id": cid, "from_canvas": 0, "name": "SYN copy", "snapshot": {}}).json()["canvas_id"]
    assert _ask(client, cid, answers) == [None]
    kept = lambda: {row["canvas_id"] for row in db.q_raw(
        "select canvas_id from trace_requests where case_id=? and route_receipt_json is not null", [cid])}
    assert kept() == {0, copy}
    _answer(client, cid, anchor, "open")
    assert not any(json.loads(row["r"]).get("columns") for row in db.q_raw(
        "select route_receipt_json r from trace_requests where case_id=? and route_receipt_json is not null", [cid]))
    assert _step(client, cid, anchor)["status"] == "pending" and set(column.states(cid).values()) == {column.REFUSED}
    assert {row["canvas_id"] for row in db.q_raw("select canvas_id from trace_pending where case_id=?", [cid])} == {0, copy}
    assert _ask(client, cid, answers) == []
    _withdraw(client, cid, job)
    imported(client, cid, _table(), "again.csv")
    anchor = _anchor(rows_by(client, cid))
    trace(client, cid, anchor, x=1)
    assert _step(client, cid, anchor)["status"] == "pending" and _ask(client, cid, answers) == []


def test_the_judgment_and_its_refusal_travel_with_the_case_and_go_with_it(client, make_case, answers):
    cid, _, _, anchor = _open(client, make_case)
    export = lambda: client.get(f"/api/cases/{cid}/export").content
    assert not any("party_columns" in name for name in zipfile.ZipFile(io.BytesIO(export())).namelist())
    assert _ask(client, cid, answers) == [None]
    for refused in (False, True):
        if refused:
            _answer(client, cid, anchor, "open")
        restored = restore(client, export())
        assert column.states(cid) and column.states(restored) == column.states(cid)
        # Without the originals the step rests on nothing the case could show again: it does not stand as settled by the column.
        [row] = db.q_raw("select anchor_id from trace_requests where case_id=? and direction='target'", [restored])
        step = _step(client, restored, row["anchor_id"])
        assert step["status"] == "pending" and step["answer"]["open"] and "party_basis" not in step
        client.delete(f"/api/cases/{restored}").raise_for_status()
        assert not column.states(restored) and column.states(cid)


def test_an_original_that_is_gone_or_changed_asks_nothing(client, make_case, answers):
    cid, _, job, _ = _open(client, make_case)
    db.x("update import_sessions set source_state='missing' where case_id=? and import_id=?", [cid, job["source_id"]])
    assert _ask(client, cid, answers) == [] and not answers.seen
