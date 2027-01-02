"""An accounting adjustment can raise a question. It cannot cancel a payment."""
from decimal import Decimal
from hashlib import sha256

import pytest

from app import account_identity, source_ledger, table_amount_sign as sign
from test_cross_source_support import cold_reopen, funds, register, withdraw
from test_mirror_pending_groups import export_import
from test_reversal_spellings import COUNTED, OWN, PARTY, bank, membership, packed, plan, statement
from test_signed_amount_direction import _csv

LABELS = ("冲借", "冲贷", "冲借方", "沖貸方", "账务调整", "帳務調整", "调账", "調賬")
OTHER = "6000990000000000099"
HEADER = ["交易时间", "本方账号", "对方账号", "收付标志", "交易金额", "交易币种", "摘要"]


def posting(clock, way, word="转账", *, day="01", own=OWN, peer=PARTY, amount="10.00", currency="CNY"):
    return [f"2025-03-{day} {clock}", own, peer, way, amount, currency, word]


@pytest.mark.parametrize("label", LABELS)
def test_only_an_equal_payment_raises_one_question(label):
    for amount, expected in (("11.00", ()), ("10.00", (3,))):
        result = plan(statement(label, amount=amount))
        assert membership(result) == (COUNTED, expected)
        assert [(r["record_no"], r["source_row"]) for r in result["records"][-4:]] == [(3, 4), (4, 5), (5, 6), (6, 7)]
        assert [(r["currency"], r["amount"]) for r in result["rows"]] == [
            ("CNY", Decimal(value)) for value in ("50.00", "10.00", amount, "5.00")]
        assert all(sign.ROLE_FIELD not in r["details"] and sign.PAIR_ROW_FIELD not in r["details"]
                   and sign.QUESTION not in r["details"] for r in result["records"])
        if expected:
            detail = result["records"][-2]["details"]
            assert detail[sign.SUSPECT_FIELD] == ""
            assert label in detail[sign.SUSPECT_REASON_FIELD] and "原第 5 行" in detail[sign.SUSPECT_REASON_FIELD]


@pytest.mark.parametrize("word", ("未調賬", "并未冲贷", "非冲借", "不调账", "冲借款", "冲贷款", "调账户",
                                  "账务调整失败", "调账处理中", "调账手续费", "调账申请", "调账后重新付款",
                                  "沖貸方利息", "年度预算调整", "收回借款", "冲消费积分"))
def test_another_purpose_denial_or_failed_adjustment_never_asks(word):
    assert membership(plan(statement(word))) == (COUNTED, ())
    assert membership(plan(bank(word), ".csv")) == (COUNTED, ())


def test_only_current_readings_and_identified_cells_ask():
    raw = bank("調賬")
    for data, suffix in ((statement("調賬", "备注", balance=False), ".xlsx"),
                         (statement("調賬", "交易类型"), ".xlsx"), (raw, ".csv"), (packed(raw), ".zip")):
        for structure, signs in ((36, 32), (True, True), (36, True), (True, 32), (35, 31), (True, True)):
            result = plan(data, suffix, structure=structure, signs=signs)
            assert membership(result) == (COUNTED, (3,) if structure is signs is True else ())
    assert membership(plan(statement("调账", "XQ"))) == (COUNTED, ())
    assert membership(plan(statement("账务调整", between=True)), 5) == ((1, 2, 3, 4, 5), (4,))
    assert membership(plan(statement("调账", other=OTHER))) == (COUNTED, ())
    assert membership(plan(statement("冲正手续费", extra=[("备注", "调账")]))) == (COUNTED, (3,))
    assert plan(statement("冲正手续费", extra=[("备注", "调账")]))["records"][-2]["details"][
        sign.SUSPECT_REASON_FIELD] == sign.OF_THE_REVERSAL


@pytest.mark.parametrize("descending", (False, True))
def test_each_eligible_original_is_named_without_selecting_a_pair(descending):
    # The two nearer debits belong to another party and another currency.
    rows = [posting("09:00:01", "出"), posting("09:01:01", "出", "账务调整"),
            posting("09:02:01", "出", peer=OTHER), posting("09:03:01", "出", currency="USD"),
            posting("09:04:01", "进", "冲借方", day="08"), posting("09:05:01", "出", day="08")]
    if descending:
        rows.reverse()
    result = plan(_csv(HEADER, rows), ".csv")
    assert membership(result, len(rows)) == ((1, 2, 3, 4, 5, 6), (2,) if descending else (5,))
    [record] = [r for r in result["records"] if sign.SUSPECT_FIELD in r["details"]]
    assert record["source_row"] == (3 if descending else 6)
    assert ("原第 6、7 行" if descending else "原第 2、3 行") in record["details"][sign.SUSPECT_REASON_FIELD]
    by_record = {r["record_no"]: r["source_row"] for r in result["records"]}
    assert len(by_record) == 6
    for item in result["rows"]:
        stamp, own, peer, way, value, unit, word = rows[by_record[item["_source_row"]] - 2]
        assert (str(item["trade_time"]), item["currency"], item["amount"], item["summary"]) == (
            stamp, unit, Decimal(value), word)
        assert (item["payer_account"], item["payee_account"]) == ((own, peer) if way == "出" else (peer, own))


@pytest.mark.parametrize("changes", ({"day": "09"}, {"own": OTHER}, {"peer": OTHER}, {"currency": "USD"},
                                     {"amount": "10.01"}, {"way": "出"}, {"clock": "09:00:01"}))
def test_the_wrong_book_peer_unit_direction_amount_or_order_rules_it_out(changes):
    options = {"clock": "09:02:01", "way": "进", "word": "账务调整", **changes}
    rows = [posting("09:01:01", "出"), posting(**options)]
    for lines in (rows, rows[::-1]):
        assert membership(plan(_csv(HEADER, lines), ".csv"), 2) == ((1, 2), ())


def test_a_consumed_original_and_a_failed_payment_are_unavailable():
    paid = posting("09:01:01", "出")
    back = posting("09:02:01", "进", "已撤消")
    adjustment = posting("09:03:01", "进", "调账")
    result = plan(_csv(HEADER, [paid, back, adjustment]), ".csv")
    assert membership(result, 3) == ((3,), ())
    assert sign.reversal_marks(result["records"][0]["details"]) == ("reversed", 3, True)
    failed = _csv([*HEADER, "交易状态"], [[*paid, "失败"], [*adjustment, "成功"]])
    assert membership(plan(failed, ".csv"), 2) == ((2,), ())


def check_book(client, case, raw, sid=None):
    from test_case_reversals import _edges

    assert account_identity.wait_idle(20)
    base = f"/api/v1/cases/{case}"
    assert funds(client, case) == (4, [{"currency": "CNY", "amount": "75.00"}])
    items = client.get(base + "/flows", params={"sort": "time_asc"}).raise_for_status().json()["items"]
    assert len(items) == 4
    [link] = client.get(f"{base}/flows/{items[2]['id']}/sources").raise_for_status().json()["items"]
    assert link["sha256"] == sha256(raw).hexdigest()
    assert (link["source_row"], link["member_row"]) == (5, 6)
    if sid is None:
        assert link["origin"] == "package" and not link["source_available"]
        sid = link["source_id"]
    else:
        assert link["source_id"] == sid and link["source_available"]
        assert client.get(f"{base}/sources/{sid}/file").raise_for_status().content == raw
    journal = client.get(f"{base}/imports/{sid}/records", params={"include_preview": False}).raise_for_status().json()
    assert journal["readings"]["amount_sign"] == "amount-sign-reading-v35"
    assert journal["readings"]["table_structure"] == "table-structure-reading-v39"
    rows = [r for r in journal["items"] if r["source_row"] >= 4]
    assert [(r["source_row"], r["flow_id"], r["disposition"]) for r in rows] == [
        (n, item["id"], "imported") for n, item in enumerate(items, 4)]
    assert [r["source_row"] for r in rows if sign.SUSPECT_FIELD in r["details"]] == [6]
    assert all(sign.ROLE_FIELD not in r["details"] and sign.PAIR_ROW_FIELD not in r["details"] for r in rows)
    for i, item in enumerate(items):
        assert (item["currency"], item["amount"], item["balance"], item["trade_time"], item["summary"]) == (
            "CNY", ("50.00", "10.00", "10.00", "5.00")[i], ("1000.00", "990.00", "1000.00", "995.00")[i],
            "2025-03-01 " + ("09:00:00", "09:30:00", "09:34:00", "11:00:00")[i], "账务调整" if i == 2 else "转账")
        assert (item["payer_account"], item["payee_account"]) == ((OWN, PARTY) if i % 2 else (PARTY, OWN))
    [dot] = [edge["possible_reversal"] for edge in _edges(client, case) if edge.get("possible_reversal")]
    assert dot == {"count": 1, "ids": [items[2]["id"]]}
    # It counts, and stays open until the user answers (ruling of 2027-01-02).
    assert [(q["state"], q["record_no"]) for q in source_ledger.open_questions(case)] == [("counted", rows[2]["record_no"])]
    note = source_ledger.direction_question_note(case, items[2]["id"])
    assert "原第 6 行" in note and "「账务调整」" in note and "原第 5 行" in note
    assert rows[2]["details"][sign.SUSPECT_REASON_FIELD] in note
    return note


def test_the_registered_question_survives_cold_reopen_and_package_only_with_its_source(client, database, make_case):
    case = make_case("Synthetic adjustment")
    raw = statement("账务调整")
    saved = register(client, case, ("adjustment.xlsx", raw))
    note = check_book(client, case, raw, saved["source_id"])
    cold_reopen(database)
    assert check_book(client, case, raw, saved["source_id"]) == note
    _, other = export_import(client, case)
    assert check_book(client, other, raw) == note
    assert withdraw(client, case, saved) == 200 and account_identity.wait_idle(20)
    cold_reopen(database)
    assert funds(client, case) == (0, [])
    assert source_ledger.reversal_counts(case)["possible_reversal"] == 0
    assert check_book(client, other, raw) == note
    again = register(client, case, ("adjustment.xlsx", raw))
    assert again["batch_id"] != saved["batch_id"]
    assert check_book(client, case, raw, again["source_id"]) == note


def test_upgrade_only_adds_the_question_and_return_recovers_the_old_receipt(client, database, make_case, monkeypatch):
    from app.services import imports, upgrade_reread
    from test_reversal_status_upgrade import old_book
    from test_row_direction_answer import source
    from test_upgrade_reread import facts, revert_current

    case = make_case("Synthetic previous adjustment")
    raw = statement("账务调整")
    saved, before, frozen = old_book(client, database, case, monkeypatch, "previous.xlsx", raw)
    sid = saved["source_id"]
    assert frozen["readings"]["table_structure"] == "table-structure-reading-v36"
    assert frozen["readings"]["amount_sign"] == "amount-sign-reading-v32"
    counted = (4, [{"currency": "CNY", "amount": "75.00"}])
    assert funds(client, case) == counted and source_ledger.reversal_counts(case)["possible_reversal"] == 0
    assert upgrade_reread.run_pending()["reread"] == 1 and account_identity.wait_idle(30)
    cold_reopen(database)
    current = source(database, case)
    assert current != sid and funds(client, case) == counted
    assert source_ledger.reversal_counts(case)["possible_reversal"] == 1
    assert imports.progress(case, current)["result"]["readings"]["amount_sign"] == "amount-sign-reading-v35"
    assert imports.progress(case, sid)["result"] == frozen
    assert not upgrade_reread.run_pending()["reread"]
    assert revert_current(client, case).raise_for_status().json()["state"] == "reverted"
    assert account_identity.wait_idle(30)
    cold_reopen(database)
    assert facts(database, case) == before and imports.progress(case, sid)["result"] == frozen
    assert funds(client, case) == counted and source_ledger.reversal_counts(case)["possible_reversal"] == 0
    assert client.get(f"/api/v1/cases/{case}/sources/{sid}/file").raise_for_status().content == raw


def test_a_second_column_cannot_turn_a_fee_or_denial_into_an_adjustment():
    for word, other in (("转账", ("备注", "冲借")), ("转账", ("交易类型", "调账")), ("调账", ("交易渠道", "网银"))):
        assert membership(plan(statement(word, extra=[other]))) == (COUNTED, (3,))
    for other in (("备注", "未调账"), ("用途", "归还贷款"), ("交易类型", "手续费")):
        assert membership(plan(statement("调账", extra=[other]))) == (COUNTED, ())
    for word in ("转账", "调账"):
        result = plan(bank(word, minus=True), ".csv")
        # 调账 with a minus that returns the money of an equal payment asks as one without it does (ruling of 2027-01-02).
        assert membership(result) == (COUNTED, (3,) if word == "调账" else ())
        row = result["records"][-2]
        assert row["details"]["source_signed_amount"] == "-10.00"
        [item] = [item for item in result["rows"] if item["_source_row"] == row["record_no"]]
        assert (item["payer_account"], item["payee_account"], item["amount"]) == (PARTY, OWN, Decimal("10.00"))


def test_current_selectors_cannot_mark_a_frozen_receipt(monkeypatch):
    from app import table_structure_reading as structure

    for module, field, older in ((structure, "POLICY", "table-structure-reading-v36"), (sign, "READING", "amount-sign-reading-v32")):
        with monkeypatch.context() as old:
            old.setattr(module, field, older)
            assert membership(plan(statement("账务调整"))) == (COUNTED, ())
    assert membership(plan(statement("账务调整"))) == (COUNTED, (3,))


def test_batched_and_ordinary_readers_keep_the_same_adjustment_evidence(monkeypatch):
    from app import native, statement_field_plan, table_import
    from test_statement_field_plan_112 import exact

    # The sole equal pair is one microsecond apart. Check the original rows
    # and their directions independently of agreement between the two readers.
    headings = ["交易流水号", "交易时间", "本方账号", "对方账号", "收支标志", "交易金额", "交易后余额", "币种", "摘要", "记录状态"]
    data = _csv(headings, [
        [f"SYN-{i:08d}", f"2032-02-29 13:42:11.{i:06d}", OWN, PARTY, "收入" if i % 2 else "支出",
         "10.12" if i in (16, 17) else f"{i + 20}.12", "", "USD", "帳務調整" if i == 17 else "转账", ""]
        for i in range(64)])

    def read():
        return table_import.parse(data, suffix=".csv", profile=table_import.BANK_SOURCE_ARCHIVE_PROFILE,
                                  _structure_reading=True, _amount_sign=True,
                                  reference_policy=table_import.TRANSACTION_REFERENCE_POLICY)

    with monkeypatch.context() as off:
        off.setattr(native, "module", None)
        ordinary = read()
    accepted = []
    call = statement_field_plan._Window.__call__

    def observe(window, *args, **kwargs):
        value = call(window, *args, **kwargs)
        if window.accepted is not None:
            accepted.append(kwargs["source_row"])
        return value

    monkeypatch.setattr(statement_field_plan._Window, "__call__", observe)
    result = read()
    assert exact(result) == exact(ordinary)
    assert membership(result, 64) == (tuple(range(1, 65)), (18,))
    assert "原第 18 行" in result["records"][17]["details"][sign.SUSPECT_REASON_FIELD]
    for index, row in enumerate(result["rows"]):
        assert row["_source_row"] == index + 1 and row["trade_no"] == f"SYN-{index:08d}"
        assert (row["currency"], row["amount"]) == ("USD", Decimal("10.12" if index in (16, 17) else f"{index + 20}.12"))
        assert (row["payer_account"], row["payee_account"]) == ((PARTY, OWN) if index % 2 else (OWN, PARTY))
    if statement_field_plan.enabled():
        assert 18 in accepted and 19 in accepted


def test_different_units_and_sheets_do_not_supply_an_original():
    from test_ownership_scope_207 import sheet_bytes

    first = [posting("09:01:01", "出"), posting("09:02:01", "进", amount="1.25")]
    last = [posting("09:03:01", "进", "冲贷"), posting("09:04:01", "出", amount="1.25")]
    for unit, adjusted in (("元", "10.00"), ("万元", "100000.00")):
        result = plan(sheet_bytes([("甲", [["单位：元"], HEADER, *first]), ("乙", [["单位：" + unit], HEADER, *last])]))
        assert len(result["rows"]) == 4
        [row] = [r for r in result["rows"] if r["summary"] == "冲贷"]
        assert (row["currency"], row["amount"]) == ("CNY", Decimal(adjusted))
        assert not any(sign.SUSPECT_FIELD in r["details"] or sign.ROLE_FIELD in r["details"] for r in result["records"])


def test_descending_rows_do_not_borrow_a_candidate_from_another_case(client, database, make_case):
    first = posting("09:01:01", "出")
    last = posting("09:03:01", "进", "沖貸方")
    other = posting("09:02:01", "出", currency="USD")
    same, separate = make_case("Synthetic reverse print"), make_case("Synthetic other unit")
    for case, lines in ((same, [last, other, first]), (separate, [last, other])):
        raw = _csv(HEADER, lines)
        saved = register(client, case, ("reverse.csv", raw))
        assert account_identity.wait_idle(30)
        cold_reopen(database)
        rows = saved["rows"]
        assert list(rows) == list(range(2, 2 + len(lines)))
        count, totals = funds(client, case)
        assert count == len(lines)
        assert {item["currency"]: item["amount"] for item in totals} == {
            "CNY": "20.00" if case == same else "10.00", "USD": "10.00"}
        ids = [item["flow_id"] for item in rows.values()]
        marked = source_ledger.reversal_suspects(case, ids)
        assert marked == ({rows[2]["flow_id"]} if case == same else set())
        if case == same:
            note = source_ledger.direction_question_note(case, rows[2]["flow_id"])
            assert "原第 2 行" in note and "「沖貸方」" in note and "原第 4 行" in note
        else:
            assert not source_ledger.direction_question_note(case, rows[2]["flow_id"])


@pytest.mark.parametrize("first,last,expected", [
    ("2025-03-01T11:30:00+08:00", "2025-03-01T05:00:00Z", True),
    ("2025-03-01T09:30:00Z", "2025-03-01T10:00:00+08:00", False),
    ("2025-03-01T05:00:00Z", "2025-03-01T13:00:00+08:00", False),
    ("2025-03-01T05:00:00.000001Z", "2025-03-01T13:00:00.000002+08:00", True),
    ("2025-03-01T00:00:00Z", "2025-03-01T08:00:00.000001+08:00", True),
    ("2025-03-01T23:30:00-08:00", "2025-03-09T10:00:00Z", True),
    ("2025-03-01T00:00:00+08:00", "2025-03-08T20:00:00Z", False),
    ("2025-03-01 09:30:00", "2025-03-01T10:00:00+08:00", False),
    ("2025-03-01T01:30:00Z", "2025-03-01 10:00:00", False),
])
def test_the_same_time_basis_is_required(first, last, expected):
    paid, back = posting("09:00:00", "出"), posting("09:01:00", "进", "調賬")
    paid[0], back[0] = first, last
    for rows, ordinal in (([paid, back], 2), ([back, paid], 1)):
        result = plan(_csv(HEADER, rows), ".csv")
        assert membership(result, 2) == ((1, 2), (ordinal,) if expected else ())
        assert [(str(row["amount"]), row["currency"]) for row in result["rows"]] == [("10.00", "CNY")] * 2
        for row in result["rows"]:
            assert (row.get("trade_time_original") or str(row["trade_time"])) == rows[row["_source_row"] - 1][0]
        assert not any(sign.ROLE_FIELD in row["details"] for row in result["records"])


@pytest.mark.parametrize("word", ["冲正标志", "是否冲正"])
def test_negative_mark_has_precedence(word):
    assert membership(plan(statement("调账", extra=[(word, "否")]))) == (COUNTED, ())
    assert membership(plan(statement("调账", extra=[(word, "是")]))) == ((1, 4), ())


def test_registered_zoned_adjustment_and_independent_denial(client, database, make_case):
    case = make_case("Synthetic clock comparison")
    rows = [
        ["2025-03-01T11:30:00+08:00", OWN, PARTY, "出", "10.00", "CNY", "转账", ""],
        ["2025-03-01T05:00:00Z", OWN, PARTY, "进", "10.00", "CNY", "調賬", ""],
        ["2025-03-01T15:30:00+08:00", OWN, PARTY, "出", "10.12", "USD", "转账", ""],
        ["2025-03-01T11:00:00Z", OWN, PARTY, "进", "10.12", "USD", "冲贷", "否"],
    ]
    data = _csv(HEADER + ["冲正标志"], rows)
    saved = register(client, case, ("clock.csv", data))

    def read(cid, restored=False):
        assert account_identity.wait_idle(30)
        cold_reopen(database)
        count, totals = funds(client, cid)
        assert count == 4 and {r["currency"]: r["amount"] for r in totals} == {"CNY": "20.00", "USD": "20.24"}
        base = f"/api/v1/cases/{cid}"
        entries = client.get(base + "/flows", params={"granularity": "observations"}).raise_for_status().json()["items"]
        assert len(entries) == 4
        by_row = {}
        sources = set()
        for entry in entries:
            [link] = client.get(base + f"/flows/{entry['id']}/sources").raise_for_status().json()["items"]
            assert link["source_available"] is (not restored)
            sources.add(link["source_id"])
            by_row[link["member_row"]] = entry
        assert set(by_row) == {2, 3, 4, 5}
        [sid] = sources
        if not restored:
            assert sid == saved["source_id"]
            assert client.get(base + f"/sources/{sid}/file").raise_for_status().content == data
        page = client.get(base + f"/imports/{sid}/records", params={"include_preview": False}).raise_for_status().json()
        assert [r["source_row"] for r in page["items"] if sign.SUSPECT_FIELD in r["details"]] == [3]
        for i, (stamp, own, peer, way, amount, unit, word, _) in enumerate(rows, 2):
            entry = by_row[i]
            assert (entry["trade_time"], entry["amount"], entry["currency"], entry["summary"]) == (stamp, amount, unit, word)
            assert (entry["payer_account"], entry["payee_account"]) == ((own, peer) if way == "出" else (peer, own))
        assert source_ledger.reversal_suspects(cid, [v["id"] for v in entries]) == {by_row[3]["id"]}
        assert [q["state"] for q in source_ledger.open_questions(cid)] == ["counted"]
        note = source_ledger.direction_question_note(cid, by_row[3]["id"])
        assert "原第 3 行" in note and "原第 2 行" in note and "「調賬」" in note
        return note

    note = read(case)
    _, restored = export_import(client, case)
    assert read(restored, True) == note
    assert withdraw(client, case, saved) == 200 and account_identity.wait_idle(30)
    assert funds(client, case) == (0, [])
    assert read(restored, True) == note
