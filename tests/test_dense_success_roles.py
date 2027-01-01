"""A printed answer keeps its polarity through code discovery and ordinary posting review."""
import csv
import io
import json
from decimal import Decimal
from zipfile import ZipFile

import pytest

from app import account_identity, table_import as table
from test_cross_source_support import cold_reopen, flows, funds, register, withdraw
from test_mirror_pending_groups import export_import
from test_reported_success_roles import _source


def _read(raw, *, previous=False):
    return table.parse(raw, suffix=".csv", _ordinary_source_posting=True,
                       _structure_reading=36 if previous else True, _amount_sign=32 if previous else True)


def _kept(plan):
    return [record["source_row"] for record in plan["records"] if record["disposition"] == "accepted"]


def _questions(records):
    return {record["source_row"]: json.loads(record["details"]["amount_sign_question"])
            for record in records if "amount_sign_question" in record["details"]}


def _flags(letters, heading="success_flag"):
    return _source([heading], {i: [value] for i, value in enumerate(letters, 2)}, count=len(letters))


@pytest.mark.parametrize("heading,marks,kept,asked", [
    ("success_flag", "YNY", [2, 4], []),
    ("success_flag", "YYNYY", [2, 3, 5, 6], []),
    ("success_flag", "YxNY", [2, 3, 5], [3]),
    ("SUCCESS FLAG", ("y", "no", "Y"), [2, 4], []),
    ("是否成功", "YNY", [2, 4], []),
    ("是否失败", "NYN", [2, 4], []),
    ("success_flag", ("", "Ｎ", ""), [2, 4], []),
])
def test_dense_and_sparse_questions_keep_their_own_answers(heading, marks, kept, asked):
    plan = _read(_flags(marks, heading))
    assert _kept(plan) == kept
    assert [r["source_row"] for r in plan["records"]] == list(range(2, len(marks) + 2))
    assert [r["reason_code"] for r in plan["records"] if r["source_row"] not in kept] == ["failed_transaction"]
    assert list(_questions(plan["records"])) == asked
    assert [(row["trade_no"], row["currency"], row["amount"]) for row in plan["rows"]] == [
        (f"BOOL-{i - 2:04d}", "USD", Decimal("10.12")) for i in kept]


def test_current_and_previous_readings_do_not_share_answers():
    raw = _flags("YNY")
    conflict = _source(["交易状态", "success_flag"], {3: ["失败", "Y"]}, count=3)
    for old in (True, False, True, False):
        plan = _read(raw, previous=old)
        assert _kept(plan) == ([2, 3, 4] if old else [2, 4])
        assert list(_questions(plan["records"])) == ([2, 3, 4] if old else [])
        assert _kept(_read(conflict, previous=old)) == ([2, 4] if old else [2, 3, 4])
        if old:
            readings = table.source_readings(plan)
            assert readings["table_structure"] == "table-structure-reading-v36"
            assert readings["amount_sign"] == "amount-sign-reading-v32"


@pytest.mark.parametrize("heading,mark", [
    ("success_flag", "1"), ("success_flag", "０１"), ("success_flag", "１"), ("success_flag", "2"),
    ("账户状态", "成功"), ("result", "退款成功"), ("是否拒付", "否"), ("短信发送成功标志", "Y"),
])
def test_unexplained_digits_and_other_questions_do_not_contradict_failure(heading, mark):
    plan = _read(_source(["交易状态", heading], {3: ["失败", mark]}, count=3))
    assert _kept(plan) == [2, 4]
    assert plan["records"][1]["reason_code"] == "failed_transaction"
    assert not _questions(plan["records"])


@pytest.mark.parametrize("backwards", [False, True])
def test_only_the_disputed_payment_without_balance_needs_a_question(backwards):
    stream = io.StringIO(newline="")
    writer = csv.writer(stream)
    step = -1 if backwards else 1
    headings = ["交易状态", "SUCCESS FLAG"][::step]
    answers = ["失败", "Ｙ"][::step]
    writer.writerow(["交易流水号", "交易时间", "本方账号", "对方账号", "收付标志", "交易金额", "交易币种", "余额", *headings])
    entries = [("5.00", "500.00"), ("30.00", "470.00"), ("7.00", "470.00"), ("20.00", "450.00"), ("11.00", "")]
    for i, (amount, balance) in enumerate(entries, 2):
        writer.writerow([f"DEBIT-{i}", f"2030-04-01 09:0{i}:07", "SYN-001", "SYN-002", "出", amount, "USD",
                         balance, *(answers if i in (3, 4, 6) else ["", ""])])
    plan = _read(stream.getvalue().encode("utf-8-sig"))
    assert _kept(plan) == [2, 3, 5, 6]
    assert plan["records"][2]["reason_code"] == "failed_transaction"
    assert [(r["trade_no"], r["currency"], r["amount"]) for r in plan["rows"]] == [
        (f"DEBIT-{n}", "USD", Decimal(entries[n - 2][0])) for n in (2, 3, 5, 6)]
    assert sum(r["amount"] for r in plan["rows"]) == Decimal("66.00")
    assert {(r["payer_account"], r["payee_account"]) for r in plan["rows"]} == {("SYN-001", "SYN-002")}
    questions = _questions(plan["records"])
    assert list(questions) == [6] and questions[6]["field"] == "status"
    assert sorted((c["column"], c["heading"], c["raw"]) for c in questions[6]["cells"] if c["role"] == "status") == [
        (9, headings[0], answers[0]), (10, headings[1], answers[1])]


@pytest.mark.parametrize("heading", ["处理结果", "记录状态", "result"])
def test_a_third_outcome_does_not_break_the_tie(heading):
    raw = _source(["交易状态", heading, "success_flag"], {3: ["失败", "交易成功", "未入账"]}, count=3)
    plan = _read(raw)
    assert _kept(plan) == [2, 3, 4]
    assert list(_questions(plan["records"])) == [3]


def test_explicit_codes_and_literals_in_the_same_flag_column():
    legend = "success_flag：S=交易成功；F=交易失败\r\n".encode()
    assert _kept(_read(_flags("YNFYS") + legend)) == [2, 5, 6]
    assert _kept(_read(_flags("YNY") + "短信状态：Y=失败；N=成功\r\n".encode())) == [2, 4]
    raw = _source(["交易状态", "success_flag"], {2: ["", "F"], 3: ["失败", "S"], 4: ["", "F"]}, count=3)
    plan = _read(raw + legend)
    assert _kept(plan) == [3] and list(_questions(plan["records"])) == [3]


@pytest.mark.parametrize("heading,statement", [("交易效力说明", "本笔未入账"), ("处理说明", "本笔金额仅为申请金额")])
def test_disputed_answers_cannot_erase_a_separate_posting_objection(heading, statement):
    raw = _source(["交易状态", "success_flag", heading], {3: ["失败", "Y", statement]}, count=3)
    plan = _read(raw)
    assert _kept(plan) == [2, 4]
    assert "R3C12" in plan["records"][1]["details"]["reason"]


@pytest.mark.parametrize("archive", [False, True])
def test_dense_flags_and_conflicts_survive_booking_and_restore(client, database, make_case, archive):
    # One definite failure and one disputed answer. Neither row can stand in for the other.
    data = _source(["交易状态", "success_flag"], {2: ["", "Y"], 3: ["", "N"], 4: ["失败", "Y"]}, count=3)
    if archive:
        buf = io.BytesIO()
        with ZipFile(buf, "w") as package:
            package.writestr("flags.csv", data)
        data = buf.getvalue()
    case = make_case("Synthetic disputed flag")
    file = ("nested.zip" if archive else "flags.csv", data)
    saved = register(client, case, file, timeout=45)
    assert account_identity.wait_idle(45)

    def check(cid, original=None):
        cold_reopen(database)
        assert funds(client, cid) == (2, [{"currency": "USD", "amount": "20.24"}])
        items = flows(client, cid)
        assert sorted(items) == ["BOOL-0000", "BOOL-0002"]
        assert {(f["amount"], f["currency"], f["payer_account"], f["payee_account"]) for f in items.values()} == {
            ("10.12", "USD", "SYN-102", "SYN-101")}
        base = f"/api/v1/cases/{cid}"
        flow_id = items["BOOL-0000"]["id"]
        [source] = client.get(f"{base}/flows/{flow_id}/sources").raise_for_status().json()["items"]
        sid = source["source_id"]
        if original:
            assert sid == original["source_id"]
            assert client.get(f"{base}/sources/{sid}/file").raise_for_status().content == data
        else:
            assert source["origin"] == "package" and source["source_available"] is False
        journal = client.get(f"{base}/imports/{sid}/records", params={"include_preview": False}).raise_for_status().json()
        rows = [r for r in journal["items"] if r["source_row"] >= 2]
        assert [r["source_row"] for r in rows] == [2, 3, 4]
        assert [r["flow_id"] for r in rows] == [flow_id, None, items["BOOL-0002"]["id"]]
        assert rows[1]["reason_code"] == "failed_transaction"
        questions = _questions(rows)
        assert list(questions) == [4] and questions[4]["field"] == "status"
        assert sorted((c["column"], c["heading"], c["raw"]) for c in questions[4]["cells"] if c["role"] == "status") == [
            (10, "交易状态", "失败"), (11, "success_flag", "Y")]

    check(case, saved)
    _, restored = export_import(client, case)
    assert account_identity.wait_idle(45)
    check(restored)
    assert withdraw(client, case, saved) == 200
    assert account_identity.wait_idle(45)
    cold_reopen(database)
    assert funds(client, case) == (0, [])
    again = register(client, case, file, timeout=45)
    assert account_identity.wait_idle(45)
    check(case, again)
    check(restored)


@pytest.mark.parametrize("dense", [True, False])
def test_previous_bookings_are_protected_or_returnable(client, database, make_case, monkeypatch, dense):
    from app.services import imports, upgrade_reread
    from test_reversal_status_upgrade import old_book
    from test_row_direction_answer import source
    from test_upgrade_reread import facts, revert_current, status

    cid = int(make_case("Synthetic previous flag reading"))
    raw = _flags("YNY") if dense else _source(["交易状态", "success_flag"], {3: ["失败", "Y"]}, count=3)
    saved, before, frozen = old_book(client, database, cid, monkeypatch, "flags.csv", raw)
    old = saved["source_id"]
    assert frozen["readings"]["table_structure"] == "table-structure-reading-v36"
    original = (3, [{"currency": "USD", "amount": "30.36"}]) if dense else (2, [{"currency": "USD", "amount": "20.24"}])
    assert funds(client, cid) == original
    assert upgrade_reread.run_pending()["reread"] == 1
    assert account_identity.wait_idle(45)
    cold_reopen(database)
    assert imports.progress(cid, old)["result"] == frozen
    if dense:
        [item] = status(client, cid)["needs_review"]
        assert item["reason"] == "reread_loses_payments"
    else:
        current = source(database, cid)
        assert current != old
        assert funds(client, cid) == (3, [{"currency": "USD", "amount": "30.36"}])
        assert sorted(flows(client, cid)) == ["BOOL-0000", "BOOL-0001", "BOOL-0002"]
        page = client.get(f"/api/v1/cases/{cid}/imports/{current}/records").raise_for_status().json()
        assert list(_questions(page["items"])) == [3]
        assert revert_current(client, cid).raise_for_status().json()["state"] == "reverted"
        assert account_identity.wait_idle(45)
        cold_reopen(database)
    assert facts(database, cid) == before
    assert funds(client, cid) == original
    assert imports.progress(cid, old)["result"] == frozen
    assert client.get(f"/api/v1/cases/{cid}/sources/{old}/file").raise_for_status().content == raw


def test_only_an_unexplained_code_keeps_the_warning_for_its_own_column():
    from app import table_amount_sign as sign

    def warnings(letters, *, legend=True, previous=False, extra=False):
        names = ["success_flag"] + (["冲正标志"] if extra else [])
        cells = {i: [value] + (["X7" if i == 2 else ""] if extra else [])
                 for i, value in enumerate(letters, 2)}
        raw = _source(names, cells, count=len(letters))
        if legend:
            raw += "success_flag：S=交易成功；F=交易失败\r\n".encode()
        plan = _read(raw, previous=previous)
        notes = {r["source_row"]: r["details"][sign.SUSPECT_REASON_FIELD] for r in plan["records"]
                 if sign.SUSPECT_REASON_FIELD in r["details"]}
        return _kept(plan), notes, list(_questions(plan["records"]))

    assert warnings("YNFYS") == ([2, 5, 6], {}, [])
    assert warnings("SNS") == ([2, 4], {}, [])
    assert list(warnings("SNS", previous=True)[1]) == [2]
    for letters, legend in (("YXNY", False), ("SXFS", True)):
        kept, notes, questions = warnings(letters, legend=legend)
        assert (kept, list(notes), questions) == ([2, 3, 5], [3], [3])
    kept, notes, _ = warnings("SNS", extra=True)
    assert kept == [2, 4] and list(notes) == [2] and "冲正标志" in notes[2]


@pytest.mark.parametrize("backwards", [False, True])
@pytest.mark.parametrize("literal", [False, True])
def test_a_second_dictionary_is_read_by_the_posting_check_too(backwards, literal):
    fields = ["交易状态", "success_flag", "处理结果"]
    answers = [["成功", "S", "P"], ["失败", "F", "交易成功" if literal else "P"], ["失败", "F", "D"]]
    legends = ["success_flag：S=交易成功；F=交易失败", "处理结果：P=交易成功；D=交易失败"]
    step = -1 if backwards else 1
    raw = _source(fields[::step], {i: data[::step] for i, data in enumerate(answers, 2)}, count=3)
    raw += ("\r\n".join(legends[::step]) + "\r\n").encode()
    plan = _read(raw)
    assert _kept(plan) == [2, 3]
    assert set(_questions(plan["records"])) == {3}
    assert len(plan["rows"]) == 2
    assert all((row["amount"], row["currency"]) == (Decimal("10.12"), "USD") for row in plan["rows"])


@pytest.mark.parametrize("heading", ["处理码", "业务判定码", "交易判定", "退款状态"])
@pytest.mark.parametrize("backwards", [False, True])
def test_a_named_result_dictionary_stays_bound_to_its_transaction_column(heading, backwards):
    columns = ["交易状态", "success_flag", heading]
    answers = [["成功", "S", "P"], ["失败", "F", "P"], ["失败", "F", "D"]]
    notes = ["success_flag：S=交易成功；F=交易失败", heading + "：P=交易成功；D=交易失败"]
    step = -1 if backwards else 1
    raw = _source(columns[::step], {i: row[::step] for i, row in enumerate(answers, 2)}, count=3)
    raw += ("\r\n".join(notes[::step]) + "\r\n").encode()
    for enforce in (False, True):
        plan = table.parse(raw, suffix=".csv", _ordinary_source_posting=enforce,
                           _structure_reading=True, _amount_sign=True)
        independent = heading == "退款状态"
        assert _kept(plan) == ([2] if independent else [2, 3])
        assert set(_questions(plan["records"])) == (set() if independent else {3})
        assert all((r["amount"], r["currency"]) == (Decimal("10.12"), "USD") for r in plan["rows"])
