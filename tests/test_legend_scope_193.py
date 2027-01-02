"""A code says what the source defines for that field. A literal keeps its own meaning."""
from decimal import Decimal
import json

import pytest

from app import account_identity, source_ledger, table_structure_reading
from app.services import upgrade_reread
from test_automatic_table_import import preview
from test_cross_source_support import cold_reopen, withdraw
from test_folder_evidence import complete
from test_net_and_status_193 import A, B, OTHER, check_books, postings, read, saved_batch, sheets
from test_printed_clock_118 import _before_hour_reading
from test_table_currency_region_lifecycle import receipt
from test_upgrade_reread import revert_current, status


PAY = "交易状态：S=交易成功；F=交易失败"
SMS = "短信通知状态：S=失败；F=成功"
PRINT = "打印状态：S=失败；F=成功"
ALL, PAID = (-107, -213, -319), (-107, -319)
HEAD = ("交易时间", "本方账号", "对方账号", "交易金额", "收付标志", "交易状态", "币种")


def statement(values=("S", "F", "S"), *, heading="交易状态", other=(), day=1):
    yield (*HEAD[:5], heading, "币种", *(name for name, _ in other))
    for i, (amount, value) in enumerate(zip(("1.07", "2.13", "3.19"), values, strict=True)):
        yield (f"2026-03-{day + i:02d} 11:10:11", A, OTHER, amount, "出", value, "CNY", *(codes[i] for _, codes in other))


def example(*notes, values=("S", "F", "S"), heading="交易状态", other=(), above=False):
    table = list(statement(values, heading=heading, other=other))
    lines = [(line,) if isinstance(line, str) else line for line in notes]
    return sheets(("流水", lines + table if above else table + lines))


def questions(records):
    return [int(r["source_row"]) for r in records if
            json.loads(r["details"].get("amount_sign_question", "{}")).get("field") == "status"]


def check(raw, cents, failed=(), asked=(), version=True):
    plan = read(raw, version)
    assert postings(plan["rows"]) == [(A, "CNY", amount) for amount in cents]
    records = plan["records"]
    assert [r["source_row"] for r in records if r["reason_code"] == "failed_transaction"] == list(failed)
    assert questions(records) == list(asked)
    return plan


@pytest.mark.parametrize("heading", ["交易状态", "交易结果", "处理结果", "交易是否成功", "交易状态(S-成功;F-失败)"])
@pytest.mark.parametrize("literal", ["已撤销", "交易关闭", "未入账", "拒付", "已作废", "failed", "CLOSED", "cancelled"])
def test_literal_failure_retains_its_status_among_codes(heading, literal):
    plan = check(example("状态说明：S=成功；F=失败", values=("S", literal, "S"), heading=heading), PAID, (3,))
    assert plan["records"][1]["details"]["reported_status"] == "explicit_failure"


@pytest.mark.parametrize("values,cents,failed,asked", [
    (("S", "交易成功", "F"), ALL[:2], (4,), ()),
    (("S", "未失败", "F"), ALL[:2], (4,), ()),
    (("S", "失败，次日已付", "F"), ALL[:2], (4,), (3,)),
    (("S", "处理中", "F"), ALL[:2], (4,), (3,)),
    (("S", "X", "F"), ALL[:2], (4,), (3,)),
    (("S", "-", "F"), ALL[:2], (4,), ()),
    (("交易成功", "F", "未支付"), (-107,), (3, 4), ()),
])
def test_only_actual_codes_use_the_dictionary(values, cents, failed, asked):
    check(example(PAY, values=values), cents, failed, asked)


def test_a_legend_cannot_redefine_a_literal_or_change_a_yes_no_question():
    check(example(PAY, "交易状态：FAILED=成功", values=("S", "FAILED", "S")), PAID, (3,))
    check(example("状态说明：S=成功；F=失败", values=("S", "是", "S"), heading="是否失败"), PAID, (3,))
    check(example("状态说明：S=成功；F=失败", values=("S", "否", "S"), heading="是否成功"), PAID, (3,))


@pytest.mark.parametrize("heading", ["短信通知代码", "打印状态", "出票状态", "批量导出结果", "账号状态", "短信交易状态",
                                      "退款状态", "交易状态推送结果", "系统校验结果", "SMS Status", "Print Result"])
def test_ancillary_meanings_do_not_define_the_payment(heading):
    note = f"{heading}：S=成功；F=失败"
    check(example(note), ALL, asked=(2, 3, 4))
    check(example((heading, "S=成功；F=失败"), above=True), ALL, asked=(3, 4, 5))


@pytest.mark.parametrize("reverse", [False, True])
@pytest.mark.parametrize("layout", ["lines", "one line", "adjacent labels", "columns", "table", "vertical"])
def test_mixed_definitions_never_compete_across_subjects(layout, reverse):
    notes = [PAY, SMS, PRINT]
    if reverse:
        notes.reverse()
    if layout == "lines":
        definitions = [(note,) for note in notes]
    elif layout == "one line":
        definitions = [("；".join(notes),)]
    elif layout == "adjacent labels":
        definitions = [note.split("：") for note in notes]
    elif layout == "columns":
        definitions = list(zip(*(note.split("：") for note in notes), strict=True))
    elif layout == "table":
        headings = [note.split("：")[0] for note in notes]
        definitions = [("代码", *headings), ("S", *("成功" if h == "交易状态" else "失败" for h in headings)),
                       ("F", *("失败" if h == "交易状态" else "成功" for h in headings))]
    else:
        definitions = [("字段", "代码", "含义")]
        for note in notes:
            heading = note.split("：")[0]
            definitions.extend([(heading, "S", "成功" if heading == "交易状态" else "失败"),
                                (heading, "F", "失败" if heading == "交易状态" else "成功")])
    data = ("流水", list(statement(other=(("短信通知状态", "SFS"), ("打印状态", "FSF")))))
    glossary = ("代码说明", definitions)
    raw = sheets(*((glossary, data) if reverse else (data, glossary)))
    check(raw, PAID, (3,))


@pytest.mark.parametrize("reverse", [False, True])
def test_sheet_title_and_note_above_the_codes_belong_to_their_definitions(reverse):
    main = ("流水", list(statement()))
    note = ("短信通知状态", [("S=成功；F=失败",)])
    ordered = [main, note]
    check(sheets(*(ordered[::-1] if reverse else ordered)), ALL, asked=(2, 3, 4))
    mixed = ("代码表", [("短信通知状态",), ("S=失败；F=成功",), ("交易状态",), ("S=成功；F=失败",)])
    check(sheets(*((main, mixed) if reverse else (mixed, main))), PAID, (3,))


@pytest.mark.parametrize("reverse", [False, True])
def test_disagreeing_definitions_leave_only_the_disputed_code_open(reverse):
    notes = [PAY, "交易状态：F=成功"]
    check(example(*(notes[::-1] if reverse else notes)), ALL, asked=(3,))
    check(example("交易状态：F=成功", heading="交易状态(S-成功;F-失败)"), ALL, asked=(3,))
    check(example(PAY, SMS, PRINT, "状态说明：F=成功"), ALL, asked=(3,))


@pytest.mark.parametrize("reverse", [False, True])
def test_a_footer_belongs_to_its_payment_table_not_the_next_one(reverse):
    left = [*statement(), (PAY,)]
    right = [*statement(day=11), ("交易状态：S=失败；F=成功",)]
    tables = [("前账", left), ("后账", right)]
    if reverse:
        tables.reverse()
    for raw in (sheets(*tables), sheets(("账册", [*tables[0][1], *tables[1][1]]))):
        plan = read(raw)
        assert sorted((row["trade_time"].day, row["amount"]) for row in plan["rows"]) == [
            (1, Decimal("1.07")), (3, Decimal("3.19")), (12, Decimal("2.13"))]
        assert not questions(plan["records"])
        assert sum(r["reason_code"] == "failed_transaction" for r in plan["records"]) == 3


@pytest.mark.parametrize("second_unit", ["CNY", "USD"])
@pytest.mark.parametrize("reverse", [False, True])
def test_only_a_movement_of_that_account_and_currency_can_overrule_a_code(second_unit, reverse):
    other_owner = B if second_unit == "CNY" else A
    for moves in (False, True):
        # The other book puts exactly 2.13 of apparent difference before an unmoved payment.
        rows = [(1, A, "CNY", "1.07", "S", "98.93"),
                (2, other_owner, second_unit, "1.22", "S", "101.06"),
                (3, A, "CNY", "2.13", "F", "96.80" if moves else "98.93"),
                (4, other_owner, second_unit, "1.11", "S", "99.95"),
                (5, A, "CNY", "3.19", "S", "93.61" if moves else "95.74")]
        lines = [(f"2026-05-0{i}", own, OTHER, amount, "出", code, unit, balance)
                 for i, own, unit, amount, code, balance in rows]
        plan = read(sheets(("流水", [(*HEAD, "余额"), *(lines[::-1] if reverse else lines), (PAY,)])))
        truth = [(A, "CNY", -107), (other_owner, second_unit, -122), (A, "CNY", -213),
                 (other_owner, second_unit, -111), (A, "CNY", -319)]
        if not moves:
            truth.pop(2)
        assert postings(plan["rows"]) == (truth[::-1] if reverse else truth)
        assert plan["records"][2]["reason_code"] == ("transaction_valid" if moves else "failed_transaction")


def test_true_and_unrelated_codes_keep_their_registered_replays():
    cancelled = example(PAY, values=("S", "已撤销", "S"))
    sms_only = example("短信通知代码：S=成功；F=失败")
    for version in range(28, 35):
        check(cancelled, ALL, asked=(3,), version=version)
        check(sms_only, PAID, failed=(3,), version=version)
    check(cancelled, PAID, (3,))
    check(sms_only, ALL, asked=(2, 3, 4))


def test_status_receipts_and_reopening_keep_the_exact_payment_and_the_original(client, database, make_case):
    cid = make_case()
    cancelled = sheets(("状态说明", [(SMS,), (PAY,)]),
                       ("流水", list(statement(values=("S", "已撤销", "S")))))
    source, report = saved_batch(client, database, cid, cancelled, "mixed.xlsx", {"CNY": "4.26"}, 2)
    assert [(r["source_row"], bool(r["flow_id"])) for r in report if r["reason_code"] == "failed_transaction"] == [(3, False)]
    confirmed = {"CNY": (2, "4.26")}
    before = [(A, "CNY", value) for value in PAID]
    check_books(client, cid, before, confirmed, {})
    assert not source_ledger.open_questions(cid)

    unrelated = sheets(("流水", [*statement(day=11), ("打印状态：S=成功；F=失败",)]))
    later, report = saved_batch(client, database, cid, unrelated, "print.xlsx", {"CNY": "6.39"}, 3)
    assert [r["source_row"] for r in report if r["flow_id"]] == [2, 3, 4]
    check_books(client, cid, before + [(A, "CNY", value) for value in ALL], confirmed, {"CNY": (3, "6.39")})
    assert [q["field"] for q in source_ledger.open_questions(cid)] == ["status"] * 3
    assert withdraw(client, cid, later) == 200
    assert account_identity.wait_idle(60)
    cold_reopen(database)
    check_books(client, cid, before, confirmed, {})
    assert not source_ledger.open_questions(cid)
    assert withdraw(client, cid, source) == 200
    assert account_identity.wait_idle(60)
    cold_reopen(database)
    check_books(client, cid, [], {}, {})


def test_old_status_preview_must_be_made_again_before_booking(client, make_case, monkeypatch):
    cid = make_case()
    original = example(PAY, values=("S", "已作废", "S"))
    with monkeypatch.context() as old:
        _before_hour_reading(old, 33, 115)
        view = preview(client, cid, original, "previous.xlsx")
        assert view["table_summary"]["currency_totals"] == {"CNY": "6.39"}
    job = complete(client, cid, view, ready=bool(view.get("ready_evidence") or view.get("layout_review")))
    assert (job["stage"], job["error_code"]) == ("error", table_structure_reading.REPREVIEW)
    assert client.get(f"/api/v1/cases/{cid}/stats").raise_for_status().json()["flows"] == 0
    assert preview(client, cid, original, "current.xlsx")["table_summary"]["currency_totals"] == {"CNY": "4.26"}


def test_automatic_reread_and_one_click_return_keep_the_prior_receipt(client, database, make_case, monkeypatch):
    cid = make_case()
    original = example("短信通知代码：S=成功；F=失败")
    with monkeypatch.context() as old:
        _before_hour_reading(old, 33, 115)
        saved, _ = saved_batch(client, database, cid, original, "registered.xlsx", {"CNY": "4.26"}, 2)
    source = saved["source_id"]
    assert saved["readings"]["table_structure"] == "table-structure-reading-v33"
    assert upgrade_reread.run_pending() == {"reread": 1, "skipped": 0}
    assert account_identity.wait_idle(60)
    cold_reopen(database)
    state = status(client, cid)
    assert (state["state"], state["generation"]) == ("current", upgrade_reread.REREAD_GENERATION), state
    assert state["summary"]["by_currency"] == [{"currency": "CNY", "removed": 0, "added": 1, "changed": 0,
                                                "added_amount": "2.13", "removed_amount": "0.00"}]
    [active] = database.q_raw("select source_id from import_source_operations where active and case_id=?", [cid])
    assert receipt(client, cid, active["source_id"])["readings"]["table_structure"] == table_structure_reading.POLICY
    check_books(client, cid, [(A, "CNY", v) for v in ALL], {"CNY": (0, "0.00")}, {"CNY": (3, "6.39")})
    assert receipt(client, cid, source) == saved
    assert upgrade_reread.run_pending() == {"reread": 0, "skipped": 0}
    assert revert_current(client, cid).raise_for_status().json()["state"] == "reverted"
    assert account_identity.wait_idle(60)
    cold_reopen(database)
    assert receipt(client, cid, source) == saved
    assert client.get(f"/api/v1/cases/{cid}/sources/{source}/file").raise_for_status().content == original
    check_books(client, cid, [(A, "CNY", v) for v in PAID], {"CNY": (2, "4.26")}, {})


def test_no_automatic_loss_review_against_the_kept_original(client, database, make_case, monkeypatch):
    """P5 must retain a prior payment until the changed reading has been reviewed."""
    cid = make_case()
    original = example(PAY, values=("S", "已撤销", "S"))
    with monkeypatch.context() as old:
        _before_hour_reading(old, 33, 115)
        saved, _ = saved_batch(client, database, cid, original, "cancelled.xlsx", {"CNY": "6.39"}, 3)
    source = saved["source_id"]
    assert saved["readings"]["table_structure"] == "table-structure-reading-v33"
    assert upgrade_reread.run_pending() == {"reread": 1, "skipped": 0}
    assert account_identity.wait_idle(60)
    cold_reopen(database)
    state = status(client, cid)
    assert (state["state"], state["generation"], state["revert_available"]) == ("none", upgrade_reread.REREAD_GENERATION, False)
    [waiting] = state["needs_review"]
    assert (waiting["source_id"], waiting["reason"]) == (source, "reread_loses_payments")
    check_books(client, cid, [(A, "CNY", v) for v in ALL], {"CNY": (2, "4.26")}, {"CNY": (1, "2.13")})
    assert receipt(client, cid, source) == saved
    base = f"/api/v1/cases/{cid}"
    fresh = client.post(f"{base}/reread/sources/{source}/preview").raise_for_status().json()
    assert fresh["table_summary"]["currency_totals"] == {"CNY": "4.26"}
    assert fresh["table_summary"]["reason_counts"]["failed_transaction"] == 1
    job = complete(client, cid, fresh, ready=bool(fresh.get("ready_evidence") or fresh.get("layout_review")))
    assert job["stage"] == "done", job
    assert account_identity.wait_idle(60)
    cold_reopen(database)
    assert job["result"]["readings"]["table_structure"] == table_structure_reading.POLICY
    assert not status(client, cid)["needs_review"]
    check_books(client, cid, [(A, "CNY", v) for v in PAID], {"CNY": (2, "4.26")}, {})
    assert receipt(client, cid, source) == saved
    assert client.get(f"{base}/sources/{source}/file").raise_for_status().content == original


def test_both_sides_of_a_legend_and_the_whole_sheet_title_limit_the_subject():
    for note in (("S=成功；F=失败", "短信通知状态"), ("短信通知状态", "S=成功；F=失败")):
        check(example(note), ALL, asked=(2, 3, 4))
    for name, lines in (("物流配送状态说明", [("S=成功；F=失败",)]),
                        ("打印状态", [("状态", "代码说明"), ("S", "成功"), ("F", "失败")]),
                        ("其他审批状态", [("代码", "含义"), ("S", "成功"), ("F", "失败")])):
        check(sheets((name, lines), ("流水", list(statement()))), ALL, asked=(2, 3, 4))
    check(example(("S=成功；F=失败", "交易状态")), PAID, (3,))
    check(example("交易状态：S=已完成；F=交易关闭"), PAID, (3,))
    check(example("交易状态：S=成功；F=失败，打印时间另列"), PAID, (3,))
    check(example(PAY, values=("FAILED", "F", "CLOSED")), (), (2, 3, 4))


@pytest.mark.parametrize("reverse", [False, True])
def test_a_second_code_on_its_own_line_keeps_the_first_lines_subject(reverse):
    codes = ["S=成功", "F=失败"]
    if reverse:
        codes.reverse()
    note = (f"短信通知状态：{codes[0]}", codes[1])
    check(example(*note), ALL, asked=(2, 3, 4))
    check(example(("短信通知状态", codes[0]), ("", codes[1])), ALL, asked=(2, 3, 4))
    check(sheets(("代码表", [(text,) for text in note]), ("流水", list(statement()))), ALL, asked=(2, 3, 4))
    actual = ["交易状态：S=成功", "F=失败"]
    printing = ["打印状态：S=失败", "F=成功"]
    check(example(*(actual + printing if reverse else printing + actual)), PAID, (3,))


def test_even_a_named_auxiliary_state_has_no_vote_on_the_posting():
    for name in ("物流状态", "订单发货状态", "短信通知状态", "对账结果"):
        extra = ((name, "SFS"),)
        check(example(name + "：S=成功；F=失败", other=extra), ALL, asked=(2, 3, 4))
        check(example(PAY, other=extra), PAID, (3,))
    check(example("短信通知：I=失败；A=成功", values=("A", "I", "A")), ALL, asked=(2,))
    check(example("交易状态：Ｓ＝成功；Ｆ＝失败", values=("Ｓ", "Ｆ", "Ｓ")), PAID, (3,))
    # Two true outcome columns legitimately disagree. Both statements survive for review.
    conflict = example(PAY, "处理结果：S=失败；F=成功", other=(("处理结果", "SFS"),))
    check(conflict, ALL, asked=(2, 3, 4))


@pytest.mark.parametrize("heading", ["status", "Transaction Status"])
def test_registered_english_outcome_names_still_read_their_own_dictionary(heading):
    check(example(f"{heading}: S=success; F=failed", heading=heading), PAID, (3,))
    check(example("Print Status: S=success; F=failed", heading=heading), ALL, asked=(2, 3, 4))
    check(example("状态说明：S=成功；F=失败", values=("S", "已撤销", "S"), heading=heading), PAID, (3,))
