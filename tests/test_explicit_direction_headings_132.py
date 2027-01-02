"""Independent directions in a dated own-account statement. No model or live data."""
import csv
import json
from decimal import Decimal
from io import BytesIO, StringIO

import pytest

from app import table_amount_sign, table_import

OWN = "6200900000000001"
OTHER = "6200910000000002"


def read(lines, version=True, *, amount_sign=True):
    raw = StringIO(newline="")
    csv.writer(raw).writerows(lines)
    return table_import.parse(BytesIO(raw.getvalue().encode("utf-8-sig")), suffix=".csv",
                              _structure_reading=version, _amount_sign=amount_sign)


def simple(heading, words, extra=()):
    return [["交易时间", "本方账号", "对方账号", heading, "交易金额", *(x[0] for x in extra)],
            *[[f"2026-05-{i:02} 10:00:00", OWN, OTHER, word, f"{i}.09", *(x[1] for x in extra)]
              for i, word in enumerate(words, 1)]]


def signed(lines):
    return [Decimal(row["amount"]) * (1 if row["payee_account"] == OWN else -1) for row in lines["rows"]]


@pytest.mark.parametrize("heading", ["付款方向", "方向"])
@pytest.mark.parametrize("out,into", [("出", "进"), ("转出", "转入"), ("支出", "收入")])
def test_unambiguous_opposite_words_have_their_own_sides(heading, out, into):
    values = simple(heading, [out, into, into, out])
    plan = read(values)
    assert signed(plan) == [Decimal("-1.09"), Decimal("2.09"), Decimal("3.09"), Decimal("-4.09")]
    assert [row["source_row"] for row in plan["records"] if row["disposition"] == "accepted"] == [2, 3, 4, 5]
    assert not signed(read(values, 29))
    assert not signed(read(values, 30))


@pytest.mark.parametrize("heading", ["付款方向", "方向"])
def test_no_guessing_numeric_codes_or_borrowing_a_siblings_value(heading):
    assert not signed(read(simple(heading, ["1", "0", "1", "0"])))
    valid_and_unknown = read(simple(heading, ["进", "情况不详", "出", ""]))
    assert signed(valid_and_unknown) == [Decimal("1.09"), Decimal("-3.09")]
    assert [r["source_row"] for r in valid_and_unknown["records"] if r["disposition"] == "unresolved"] == [3, 5]


@pytest.mark.parametrize("heading", ["付款方向", "方向"])
def test_d_is_provisional_with_one_question_but_d_and_j_are_pinyin(heading):
    provisional = read(simple(heading, ["D"] * 4))
    assert signed(provisional) == [-Decimal(v) for v in ("1.09", "2.09", "3.09", "4.09")]
    details = [r["details"] for r in provisional["records"] if r["disposition"] == "accepted"]
    assert [table_amount_sign.QUESTION in r for r in details] == [True, False, False, False]
    assert all(str(r.get("direction_asked_by")) == "2" for r in details[1:])
    mixed = read(simple(heading, ["D", "J", "J", "D"]))
    assert signed(mixed) == [Decimal("1.09"), Decimal("-2.09"), Decimal("-3.09"), Decimal("4.09")]


@pytest.mark.parametrize("heading", ["对方方向", "对方付款方向", "余额方向", "方向编号", "风向"])
def test_a_non_transaction_heading_is_no_direction(heading):
    assert not signed(read(simple(heading, ["出", "进", "出"])))


def card(title, heading="余额"):
    # A liability of 1000.00 owed to the bank. Opening balance not printed.
    debt = Decimal("1000.00")
    body = []
    for day, amount in enumerate(("-35.01", "110.02", "-25.03", "-15.04", "60.05", "-37.06", "44.07"), 1):
        debt -= Decimal(amount)
        body.append([f"2026-04-0{day} 12:00:00", amount.lstrip("-"),
                     "消费" if amount.startswith("-") else "还款", OWN, OTHER, str(debt)])
    return [[title], ["交易时间", "交易金额", "摘要", "账号", "对方账号", heading], *body]


# In physical order. Only the generator knows the opening debt of 1000.00.
# Without that cell, 1070.02 before a 35.01 credit fits B3 and F3 equally.
CARD_AMOUNTS = tuple(map(Decimal, ("-35.01", "110.02", "-25.03", "-15.04", "60.05", "-37.06", "44.07")))
CARD_BALANCES = tuple(map(Decimal, ("1035.01", "924.99", "950.02", "965.06", "905.01", "942.07", "898.00")))
CARD_HEADINGS = ["余额", "账面余额", "本次余额", "结存余额", "交易余额"]


def check_card_positions(records, cash, heading, *, historical=False, committed=False):
    assert [(r["source_row"], r["record_no"]) for r in records] == [(1, 1), *[(n, n - 1) for n in range(3, 10)]]
    assert set(cash) == set(range(3 if historical else 4, 10))
    for n, (r, amount, balance) in enumerate(zip(records[1:], CARD_AMOUNTS, CARD_BALANCES, strict=True), 3):
        d = json.loads(r["details_json"]) if committed else r["details"]
        assert r["member_path"] == "table.csv" and d["source_row"] == str(n)
        assert d["source_book_kind"] == "liability" and "source_book_named_by" not in d
        [clock] = json.loads(d["source_time_evidence"])["values"]
        assert clock["raw"] == clock["wall_clock"] == f"2026-04-0{n - 2} 12:00:00"
        if not committed:
            identities = json.loads(d["identity_cells"])
            assert identities["self"]["account"] == {"column": 4, "value": OWN}
            assert identities["counter"]["account"] == {"column": 5, "value": OTHER}
        assert d.get("direction_asked_by") == ("3" if historical and n in {5, 6, 8} else None)
        assert (table_amount_sign.QUESTION in d) == (n == 3)
        if n == 3:
            question = json.loads(d[table_amount_sign.QUESTION])
            assert question["field"] == "direction" and question["candidates"] == ["in", "out"]
            assert {c["column"]: (c["heading"], c["raw"]) for c in question["cells"]} == {
                2: ("交易金额", "35.01"), 3: ("摘要", "消费"), 6: (heading, "1035.01")}
            if not historical:
                assert (r["disposition"], r["reason_code"], d["direction_basis"]) == (
                    "unresolved", "missing_direction", "undetermined")
                pending = json.loads(d[table_amount_sign.OPEN_ROW])
                assert "again" not in pending
                assert (pending["amount"], pending["balance"], pending["currency"]) == ("35.01", "1035.01", "CNY")
                continue
        assert r["disposition"] == ("imported" if committed else "accepted")
        assert table_amount_sign.OPEN_ROW not in d
        assert d["direction_basis"] == ("source_card_action" if historical and amount < 0 else "source_running_balance")
        row = cash[n]
        assert (row["amount"], row["balance"], row["currency"]) == (abs(amount), balance, "CNY")
        assert (row["payer_account"], row["payee_account"]) == ((OWN, OTHER) if amount < 0 else (OTHER, OWN))
        if not committed:
            assert row["_source_row"] == r["record_no"] and row["_record_key"] == r["record_key"]
            assert str(row["trade_time"]) == clock["raw"]
    assert sum(row["amount"] for row in cash.values()) == Decimal("326.28" if historical else "291.27")


def check_stored_card(database, cid, source, *, historical=False):
    from test_debt_direction_243 import ledger

    # Commit moves the parser's identity_cells into this separate source table.
    cells = database.q_raw("""select record_no, side, account_column, account_value from import_identity_cells
                             where case_id=? and source_id=? order by record_no, side""", [cid, source])
    assert [(c["record_no"], c["side"], c["account_column"], c["account_value"]) for c in cells] == [
        (n, side, column, value) for n in range(2, 9) for side, column, value in (("counter", 5, OTHER), ("self", 4, OWN))]
    journal = ledger(database, cid)
    actual = database.q_raw("""select trade_time, amount, summary from case_effective_flows(?) order by trade_time""", [cid])
    assert [(str(r["trade_time"]), r["amount"], r["summary"]) for r in actual] == [
        (f"2026-04-0{day} 12:00:00", abs(amount), "消费" if amount < 0 else "还款")
        for day, amount in enumerate(CARD_AMOUNTS, 1) if historical or day != 1]
    check_card_positions(journal, {r["source_row"]: r for r in journal if r["amount"] is not None},
                         "余额", committed=True, historical=historical)


def check_card_plan(plan, heading, *, historical=False):
    positions = {r["record_key"]: r["source_row"] for r in plan["records"]}
    cash = {positions[row["_record_key"]]: row for row in plan["rows"]}
    assert len(cash) == len(plan["rows"])
    check_card_positions(plan["records"], cash, heading, historical=historical)


@pytest.mark.parametrize("heading", CARD_HEADINGS)
def test_card_title_with_both_proved_movements(heading):
    got = read(card("银行卡", heading))
    assert signed(got) == list(CARD_AMOUNTS[1:])
    check_card_plan(got, heading)


@pytest.mark.parametrize("heading", CARD_HEADINGS)
def test_card_title_historical_readings(heading):
    lines = card("银行卡", heading)
    assert not signed(read(lines, 29))
    assert not signed(read(lines, 30))
    old = read(lines, 35, amount_sign=31)
    assert signed(old) == [Decimal(a) for a in ("-35.01", "110.02", "-25.03", "-15.04", "60.05", "-37.06", "44.07")]
    check_card_plan(old, heading, historical=True)


@pytest.mark.parametrize("title", ["普通账户", "银行卡号", "对方银行卡", "借记银行卡", "银行卡存款明细"])
def test_card_evidence_cannot_be_a_fragment_of_another_role(title):
    assert not signed(read(card(title)))


@pytest.mark.parametrize("heading", ["可用余额", "交易后金额"])
def test_explicit_credit_title_does_not_treat_an_unqualified_balance_as_proof(
    client, make_case, database, heading
):
    from test_canvas_confirmed import reopen
    from test_signed_amount_direction import _csv, _import, _records

    lines = card("信用卡对账单", heading)
    lines[0] += [""] * (len(lines[1]) - 1)
    cid = make_case("Credit with no independent book balance")
    preview, _ = _import(client, cid, "card.csv", _csv(lines[0], lines[1:]))
    expected = sum((Decimal(line[1]) for line in lines[2:]), Decimal(0))
    for attempt in range(2):
        if attempt:
            reopen(database, cid)
        records = _records(client, cid, preview)
        included = [record for record in records.values() if record["disposition"] == "imported"]
        assert len(included) == len(lines) - 2
        assert all(r["details"].get("direction_basis") == "source_card_action" for r in included)
        assert sum(bool(row["details"].get(table_amount_sign.QUESTION)) for row in included) == 1
        assert sum(bool(row["details"].get("direction_asked_by")) for row in included) == len(included) - 1
        # Direction cannot change whole-case gross, but every account
        # amount and its directional subtotals remain provisional (A85).
        stats = client.get(f"/api/v1/cases/{cid}/stats").raise_for_status().json()
        split = stats["certainty"]
        assert split["state"] == "settled"
        assert split["confirmed"]["cnt"] == len(included) and split["open"]["cnt"] == 0
        assert sum(Decimal(item["amount"]) for item in split["confirmed"]["amount_totals"]) == expected
        account = client.get("/api/account-registry/profile", params={"case_id": cid, "account": OWN}).raise_for_status().json()
        split = account["certainty"]
        assert split["confirmed"]["cnt"] == 0 and split["open"]["cnt"] == len(included)
        assert sum(Decimal(item["amount"]) for item in split["open"]["amount_totals"]) == expected
        assert account["in_certainty"]["confirmed"]["cnt"] == account["out_certainty"]["confirmed"]["cnt"] == 0
        assert account["in_certainty"]["open"]["cnt"] + account["out_certainty"]["open"]["cnt"] == len(included)


def test_a_new_direction_mapping_waits_for_an_explicit_review(client, make_case, database, monkeypatch):
    from app.services import upgrade_reread
    from test_automatic_table_import import preview
    from test_cross_source_support import cold_reopen
    from test_printed_clock_118 import _before_hour_reading
    from test_same_ledger_repeat import _records
    from test_signed_amount_direction import _csv
    from test_table_currency_region_lifecycle import receipt
    from test_table_structure_reading import committed
    from test_upgrade_reread import status

    cid = make_case("SYN replay of named direction headers")
    data = simple("付款方向", ["出", "进", "转出", "转入"])
    content = _csv(data[0], data[1:])
    with monkeypatch.context() as old:
        _before_hour_reading(old, 30, 110)
        original = preview(client, cid, content)
        saved, _, stats = committed(client, cid, original)
    assert saved["result"]["readings"]["table_structure"] == "table-structure-reading-v30"
    assert stats["flows"] == 0
    source = original["import_id"]
    stored = _records(cid, source)
    cold_reopen(database)
    assert upgrade_reread.run_pending() == {"reread": 1, "skipped": 0}
    summary = status(client, cid)
    # The automatic path may not add a mapped direction to a past
    # confirmation. See P5 and test_upgrade_reread's changed-map rule.
    assert (summary["state"], summary["generation"]) == ("none", 127)
    [request] = summary["needs_review"]
    assert (request["source_id"], request["reason"]) == (source, "reread_needs_review")
    assert _records(cid, source) == stored
    assert receipt(client, cid, source) == saved["result"]
    assert client.get(f"/api/v1/cases/{cid}/stats").raise_for_status().json()["flows"] == 0
    review = client.post(f"/api/v1/cases/{cid}/reread/sources/{source}/preview").raise_for_status().json()
    assert review["mapping"]["direction"] == "付款方向" and review["table_summary"]["accepted"] == 4
    from test_api_v1 import poll
    body = {"mode": review["mode"], "mapping": review["mapping"]}
    if evidence := review.get("layout_review") or review.get("ready_evidence"):
        body["ready_revision"] = evidence["revision"]
    client.post(f"/api/v1/cases/{cid}/imports/{review['import_id']}/commit", json=body).raise_for_status()
    assert poll(client, cid, review["import_id"])["stage"] == "done"
    cold_reopen(database)
    assert upgrade_reread.run_pending() == {"reread": 0, "skipped": 0}
    assert not status(client, cid)["needs_review"]
    stats = client.get(f"/api/v1/cases/{cid}/stats").raise_for_status().json()
    assert stats["flows"] == 4 and stats["amount_totals"] == [{"currency": "CNY", "amount": "10.36"}]
    assert receipt(client, cid, source) == saved["result"]


def test_unmodified_card_mapping_can_be_reread_and_reverted(client, make_case, database, monkeypatch):
    from app import source_ledger
    from app.services import upgrade_reread
    from test_automatic_table_import import preview
    from test_cross_source_support import cold_reopen, withdraw
    from test_debt_direction_243 import ledger, reopen
    from test_row_direction_answer import source as active_source
    from test_printed_clock_118 import _before_hour_reading
    from test_same_ledger_repeat import _records
    from test_signed_amount_direction import _csv
    from test_table_currency_region_lifecycle import receipt
    from test_table_structure_reading import committed
    from test_upgrade_reread import check_batch_switch, facts, revert_current, status

    cid = int(make_case("SYN replay of named direction headers"))
    data = card("银行卡")
    data[0] += [""] * (len(data[1]) - 1)
    content = _csv(data[0], data[1:])
    with monkeypatch.context() as old:
        _before_hour_reading(old, 30, 110)
        original = preview(client, cid, content)
        saved, _, stats = committed(client, cid, original)
    assert saved["result"]["readings"]["table_structure"] == "table-structure-reading-v30"
    assert stats["flows"] == 0
    source = original["import_id"]
    stored = _records(cid, source)
    before = facts(database, cid), ledger(database, cid)
    assert [r["source_row"] for r in before[1] if r["disposition"] == "unresolved"] == list(range(3, 10))
    root = f"/api/v1/cases/{cid}"
    assert client.get(root + f"/sources/{source}/file").raise_for_status().content == content
    cold_reopen(database)
    assert upgrade_reread.run_pending() == {"reread": 1, "skipped": 0}
    assert sum(Decimal(line[1]) for line in data[2:]) == Decimal("326.28")
    summary = status(client, cid)
    assert (summary["state"], summary["generation"]) == ("current", 127), summary
    assert summary["summary"]["by_currency"] == [{"currency": "CNY", "added": 6, "removed": 0, "changed": 0,
                                                 "added_amount": "291.27", "removed_amount": "0.00"}]
    assert receipt(client, cid, source) == saved["result"]
    cold_reopen(database)
    assert upgrade_reread.run_pending() == {"reread": 0, "skipped": 0}
    stats = client.get(f"/api/v1/cases/{cid}/stats").raise_for_status().json()
    assert stats["flows"] == 6 and stats["amount_totals"] == [{"currency": "CNY", "amount": "291.27"}]
    current = active_source(database, cid)
    latest = receipt(client, cid, current)
    assert current != source and latest["batch_id"] != saved["result"]["batch_id"]
    check_batch_switch(client, database, cid, latest, saved["result"], read=receipt)
    assert latest["readings"]["amount_sign"] == "amount-sign-reading-v34"
    assert latest["readings"]["table_structure"] == "table-structure-reading-v38"
    assert latest["table_summary"]["currency_direction_totals"] == {"CNY": {"in": "214.14", "out": "77.13"}}
    assert client.get(root + f"/sources/{current}/file").raise_for_status().content == content
    check_stored_card(database, cid, current)
    assert [(r["source_row"], r["amount"]) for r in source_ledger.open_rows(cid)] == [(3, "35.01")]
    assert [(q["record_no"], q["state"]) for q in source_ledger.open_questions(cid)] == [(2, "pending")]
    assert revert_current(client, cid).raise_for_status().json()["state"] == "reverted"
    cold_reopen(database)
    assert client.get(f"/api/v1/cases/{cid}/stats").raise_for_status().json()["flows"] == 0
    assert _records(cid, source) == stored
    assert receipt(client, cid, source) == saved["result"]
    assert active_source(database, cid) == source and (facts(database, cid), ledger(database, cid)) == before
    check_batch_switch(client, database, cid, saved["result"], latest, returned=True, read=receipt)
    assert client.get(root + f"/sources/{source}/file").raise_for_status().content == content
    assert withdraw(client, cid, saved["result"]) == 200
    reopen(database)
    assert not ledger(database, cid) and not source_ledger.open_rows(cid)
    assert not database.q_raw("select id from case_effective_flows(?)", [cid])


def test_a_balance_side_cannot_turn_a_split_journal_into_a_single_direction():
    # A company cash book has both sides. Every positive closing balance is
    # a debit balance, including on a line paid out of the account.
    values = [["银行存款日记账"], ["账号：" + OWN],
              ["日期", "摘要", "借方", "贷方", "方向", "余额"],
              ["2026-03-01", "入账", "51.00", "", "借", "1051.00"],
              ["2026-03-02", "支出", "", "12.00", "借", "1039.00"],
              ["2026-03-03", "支出", "", "10.00", "借", "1029.00"],
              ["2026-03-04", "入账", "23.00", "", "借", "1052.00"]]
    for row in values[:2]:
        row += [""] * (len(values[2]) - len(row))
    result = read(values)
    assert signed(result) == [Decimal(v) for v in ("51", "-12", "-10", "23")]
    assert not any(r["disposition"] == "unresolved" for r in result["records"])


def test_a_labelled_currency_still_contradicts_a_payment_but_a_bare_note_cannot_override_it():
    def after(note, currency, version=True):
        data = [["交易时间", "本方账号", "对方账号", "收付标志", "交易金额", "币种"],
                ["2026-05-01 01:00:00", OWN, OTHER, "付", "0.01", "CNY"],
                [note, "", "", "", "", ""],
                ["2026-05-02 01:00:00", OWN, OTHER, "付", "0.02", currency]]
        return read(data, version)
    assert signed(after("[USD]", "CNY")) == [Decimal("-0.01"), Decimal("-0.02")]
    assert signed(after("[USD]", "CNY", 31)) == [Decimal("-0.01")]
    assert signed(after("币种：USD", "CNY")) == [Decimal("-0.01")]
    assert not any(r["currency"] == "CNY" and r["amount"] == Decimal("0.02") for r in after("[USD]", "")["rows"])


@pytest.mark.parametrize("with_balance", [False, True])
def test_a_literal_payment_flag_can_still_dispute_the_split(with_balance):
    lines = [
        ["交易时间", "本方账号", "对方账号", "收入金额", "支出金额", "方向"],
        ["2026-02-02 03:04:05", OWN, OTHER, "100.00", "", "出"],
        ["2026-02-03 03:04:05", OWN, OTHER, "", "20.00", "进"],
    ]
    if with_balance:
        for row, value in zip(lines, ("余额", "", "")):
            row.append(value)
    result = read(lines)
    assert not signed(result)
    assert [r["reason_code"] for r in result["records"]] == ["conflicting_direction"] * 2
