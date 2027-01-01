"""A balance interval belongs to its table. Any sheet may spend the same money."""
from contextlib import contextmanager
from contextvars import ContextVar
from decimal import Decimal
import io
import json

from openpyxl import Workbook
import pytest

from app import account_identity, return_interval, table_import
from app.services import imports, upgrade_reread
from test_automatic_table_import import preview
from test_cross_source_support import cold_reopen, withdraw
from test_mirror_pending_groups import export_import
from test_repayment_lifecycle import receipt
from test_return_interval_boundaries import _rows
from test_review_direction_fixes import _commit
from test_upgrade_reread import facts, revert_current, status


A, B, C, D = "0000SYNA", "0000SYNB", "0000SYNC", "0000SYND"
HEAD = "交易时间 本方账号 对方账号 交易金额 收付标志 余额 交易币种 交易流水号 摘要 交易状态".split()


def local(closing="79.77", end="2031-07-13 10:00:00", serial=""):
    # 98 + 2 = 100. A debit reaches 82.77, the reversal returns to 100.
    # Each is printed twice, so the print counts alone prove no residual.
    payment = ["2031-07-12", A, B, "17.23", "出", "82.77", "CNY", serial, "转账", "成功"]
    back = ["2031-07-12", A, B, "17.23", "进", "100.00", "CNY", serial, "冲正", "成功"]
    return [HEAD.copy(),
            ["2031-07-11 17:00:00", A, B, "2.00", "进", "100.00", "CNY", "", "转账", "成功"],
            payment, back, back.copy(), payment.copy(),
            [end, A, B, "3.00", "出", closing, "CNY", "", "转账", "成功"]]


def other(when="2031-07-13 08:00:00", own=A, unit="CNY", status="成功", balance="82.77", serial="X-440991"):
    return [HEAD.copy(), [when, own, C, "17.23", "出", balance, unit, serial, "支付", status]]


def workbook(*sheets):
    book = Workbook()
    try:
        for index, rows in enumerate(sheets):
            sheet = book.create_sheet() if index else book.active
            sheet.title = f"明细{index + 1}"
            for row in rows:
                sheet.append(row)
        data = io.BytesIO()
        book.save(data)
        return data.getvalue()
    finally:
        book.close()


def read(data, version=None):
    return table_import.parse(data, suffix=".xlsx", _amount_sign=True, _structure_reading=True,
                              _return_interval=version)


def members(rows):
    assert all(isinstance(r["amount"], (str, Decimal)) for r in rows)
    return sorted((r["payer_account"], r["payee_account"], r["currency"], Decimal(r["amount"])) for r in rows)


BASE = [(B, A, "CNY", Decimal("2.00")), (A, B, "CNY", Decimal("3.00"))]
RETRY = (A, B, "CNY", Decimal("17.23"))
SPENT = (A, C, "CNY", Decimal("17.23"))


@pytest.mark.parametrize("order", ["together", "last", "first"])
def test_the_only_outstanding_debit_belongs_to_c(order):
    sections = {"together": [local() + other()], "first": [other(), local()], "last": [local(), other()]}
    plan = read(workbook(*sections[order]))
    assert len(plan["records"]) == (8 if order == "together" else 7)
    assert [r["source_row"] for r in plan["records"] if r["reason_code"] == "repeated_header"] == (
        [8] if order == "together" else [])
    assert members(plan["rows"]) == sorted([*BASE, SPENT])
    net = sum((amount if payee == A else -amount for _, payee, _, amount in members(plan["rows"])), Decimal(0))
    assert net == Decimal("-18.23") and Decimal("98.00") + net == Decimal("79.77")
    assert sum((r["amount"] for r in plan["rows"]), Decimal(0)) == Decimal("22.23")


@pytest.mark.parametrize("version", [False, 1, 2])
def test_frozen_readings_and_receipts(version):
    # Same-header competition within a printed minute was added in v2.
    # A separate sheet was out of view in both registered readings.
    for separate in (False, True):
        main = local(end="2031-07-13 10:00")
        row = other("2031-07-13 10:00:01")
        data = workbook(main, row) if separate else workbook(main + row[1:])
        plan = read(data, version)
        repeated = [RETRY] if version and (separate or version == 1) else []
        assert members(plan["rows"]) == sorted([*BASE, *repeated, SPENT])
        assert len(plan["records"]) == 7
        readings = table_import.source_readings(plan)
        if version:
            assert readings["return_interval"] == f"return-interval-v{version}"
        else:
            assert "return_interval" not in readings


@pytest.mark.parametrize("when,end,additional", [
    ("2031-07-11 16:59:59", "10:00:00", True),
    ("2031-07-11 17:00:00", "10:00:00", False),
    ("2031-07-12", "10:00:00", False),
    ("2031-07-13", "10:00:00", False),
    ("2031-07-13 00:00:00", "10:00:00", False),
    ("2031-07-13 10时", "10:00:00", False),
    ("2031-07-13 11时", "10:00:00", True),
    ("2031-07-13 10:00", "10:00:54", False),
    ("2031-07-13 10:00:01", "10:00", False),
    ("2031-07-13 10:00:01", "10:00:00", True),
    ("2031-07-13 10:00:00.000001", "10:00:00", False),
    ("2031-07-13 10:00:00.654321", "10:00:00.654321", False),
    ("2031-07-13 10:00:00.654322", "10:00:00.654321", True),
    ("2031-07-13T11:00:00+08:00", "10:00:00", False),
])
def test_competition_includes_both_boundaries_at_source_precision(when, end, additional):
    prior = "98.00" if when < "2031-07-11 17:00:00" else "62.54"
    plan = read(workbook(other(when, balance=prior if additional else "82.77"),
                         local(end="2031-07-13 " + end)))
    assert len(plan["records"]) == 7
    assert members(plan["rows"]) == sorted([*BASE, SPENT, *([RETRY] if additional else [])])


def column(section, name, value):
    return [[*section[0], name], *([*row, value] for row in section[1:])]


@pytest.mark.parametrize("own,unit,card,additional", [
    (D, "CNY", "SYNBOOK_1", True),     # same serial and card, different explicit account
    (A, "USD", "SYNBOOK_1", True),
    (A, "CNY", "SYNBOOK_2", True),     # separate subaccounts even if each sheet has just one
    (A, "CNY", "SYNBOOK_1", False),
    (A, "CNY", "", False),
    (A, "CNY", "ANOTHERCARD", False),  # different cards can use one account balance
])
def test_same_serial_cannot_supply_identity(own, unit, card, additional):
    serial = "12345678"
    a = column(local(serial=serial), "本方卡号", "SYNBOOK_1")
    b = column(other(own=own, unit=unit, serial=serial), "本方卡号", card)
    expected = [*BASE, (own, C, unit, Decimal("17.23")), *([RETRY] if additional else [])]
    for pages in ((a, b), (b, a)):
        plan = read(workbook(*pages))
        assert len(plan["records"]) == 7
        assert members(plan["rows"]) == sorted(expected)


def test_another_subaccount_cannot_use_up_the_interval_search_limit():
    page = column(local(), "本方卡号", "SYNBOOK_1")
    # A whole second ledger in the same minute. Its 513 entries are
    # outside the proof's scope, including at the 512-row review limit.
    debits = [other(balance=str(Decimal("9000.00") - Decimal("17.23") * i),
                    serial=f"P-{i:07d}")[1] for i in range(1, 514)]
    second = column([HEAD, *debits], "本方卡号", "SYNBOOK_2")
    plan = read(workbook(page, second))
    assert len(plan["records"]) == 519
    assert members(plan["rows"]) == sorted([*BASE, RETRY] + [SPENT] * 513)


@pytest.mark.parametrize("field,value", [("本方卡号", "SYNBOOK_2"), ("本方开户行", "乙银行")])
def test_a_different_ledger_cannot_close_the_proof(field, value):
    first = column(local(), field, "甲银行" if "行" in field else "SYNBOOK_1")
    assert members(read(workbook(first))["rows"]) == sorted([*BASE, RETRY])
    first[-1][-1] = value
    assert members(read(workbook(first))["rows"]) == sorted(BASE)


@pytest.mark.parametrize("payer,payee,unit,additional", [
    (A, C, "CNY", False), (C, A, "CNY", False),
    (D, C, "CNY", True), (A, C, "USD", True), ("SYN-CARD", C, "CNY", False),
    (A, C, "不明币种", False),
])
def test_a_two_ended_row_on_either_side_of_the_book(payer, payee, unit, additional):
    head = "交易时间 付款方账号 收款方账号 交易金额 交易币种 交易流水号 摘要".split()
    row = ["2031-07-13 08:00:00", payer, payee, "17.23", unit, "X-440991", "支付"]
    plan = read(workbook(column(local(), "本方卡号", "SYN-CARD"), [head, row]))
    expected = [*BASE, (payer, payee, unit, Decimal("17.23")), *([RETRY] if additional else [])]
    assert members(plan["rows"]) == sorted(expected)


def test_ambiguous_account_and_conflicting_currency_are_not_exclusions():
    conflicting = column(other(own=D), "交易账号", A)
    ambiguous = read(workbook(local(), conflicting))
    assert members(ambiguous["rows"]) == sorted([*BASE, (D, C, "CNY", Decimal("17.23"))])
    assert "identity_conflict" in ambiguous["records"][-1]["details"]
    for currencies in (("CNY", "USD"), ("USD", "CNY")):
        page = column(other(unit=currencies[0]), "币种", currencies[1])
        plan = read(workbook(local(), page))
        assert members(plan["rows"]) == sorted(BASE)
        assert plan["records"][-1]["reason_code"] == "invalid_currency"
    unknown = read(workbook(local(), other(unit="不明币种")))
    assert members(unknown["rows"]) == sorted([*BASE, (A, C, "不明币种", Decimal("17.23"))])
    assert json.loads(unknown["records"][-1]["details"]["amount_sign_question"])["field"] == "currency"


def test_only_a_card_or_a_mask_can_still_refer_to_this_account():
    own = "6200000000001234"
    page = local()
    for row in page[1:]:
        row[1] = own
    base = [(B, own, "CNY", Decimal("2.00")), (own, B, "CNY", Decimal("3.00"))]
    for spelling, additional in [("6200 0000 0000 1234", False), ("6200****1234", False), ("6100****9999", True)]:
        plan = read(workbook(page, other(own=spelling)))
        assert members(plan["rows"]) == sorted([*base, (spelling, C, "CNY", Decimal("17.23")),
                                                *([(own, B, "CNY", Decimal("17.23"))] if additional else [])])
    page[0][1] = "本方卡号"
    plan = read(workbook(page, column(other(), "本方卡号", own)))
    assert members(plan["rows"]) == sorted([*base, SPENT])


@pytest.mark.parametrize("own", [A, D])
@pytest.mark.parametrize("index,literal,reason", [
    (0, "损坏", "invalid_time"), (3, "金额残缺", "invalid_amount"), (3, "=1+1", "formula_value"),
])
def test_damaged_rows_keep_their_own_scope(own, index, literal, reason):
    page = other(own=own)
    page[1][index] = literal
    plan = read(workbook(page, local()))
    assert members(plan["rows"]) == sorted([*BASE, *([RETRY] if own == D else [])])
    assert (plan["records"][0]["disposition"], plan["records"][0]["reason_code"]) == ("unresolved", reason)


def test_failed_and_unsettled_rows_are_distinct():
    failed = read(workbook(local(), other(status="失败")))
    assert members(failed["rows"]) == sorted([*BASE, RETRY])
    assert failed["records"][-1]["reason_code"] == "failed_transaction"
    waiting = read(workbook(local(), other(status="处理中")))
    assert members(waiting["rows"]) == sorted([*BASE, SPENT])
    assert json.loads(waiting["records"][-1]["details"]["amount_sign_question"])["field"] == "status"


def test_an_unrelated_failure_under_the_same_header_cannot_cancel_a_proved_retry():
    page = local(serial="608") + other(own=D, status="失败", serial="608")[1:]
    plan = read(workbook(page))
    assert members(plan["rows"]) == sorted([*BASE, RETRY])
    assert plan["records"][-1]["reason_code"] == "failed_transaction"


def test_a_later_hour_cannot_become_a_competitor_under_the_same_header():
    page = local() + other(when="2031-07-13 11时", balance="62.54")[1:]
    plan = read(workbook(page))
    assert members(plan["rows"]) == sorted([*BASE, RETRY, SPENT])
    assert plan["rows"][-1]["trade_time"].isoformat(" ") == "2031-07-13 00:00:00"


def test_only_closed_local_evidence_can_authorize_a_retry():
    assert members(read(workbook(local()))["rows"]) == sorted([*BASE, RETRY])
    assert members(read(workbook(local("97.00")))["rows"]) == sorted(BASE)
    page = local()
    split = read(workbook(page[:-1], [HEAD, page[-1]]))
    assert members(split["rows"]) == sorted(BASE)
    assert len(split["records"]) == 6
    # The later debit really happened, once. Its own source proves a new
    # payment to B after the returns, not a third print of the old one.
    later = other(serial="R-993047")
    later[1][2] = B
    plan = read(workbook(later, page))
    assert members(plan["rows"]) == sorted([*BASE, RETRY])
    assert [r["trade_no"] for r in plan["rows"] if r["amount"] == Decimal("17.23")] == ["R-993047"]
    # One similar print alone has no independent local closure.
    partial = read(workbook(page, [HEAD, page[2]]))
    assert members(partial["rows"]) == sorted([*BASE, RETRY])
    assert partial["records"][-1]["disposition"] == "accepted"
    assert all(r["reason_code"] == "reversal_pair" for r in partial["records"][1:5])


@pytest.mark.parametrize("pattern", ["simple", "copy", "copied_triple", "offset", "marked_time", "distinct_refs"])
@pytest.mark.parametrize("reverse", [False, True])
def test_normal_retry_rows_keep_their_effect_beside_another_ledger(pattern, reverse):
    page = _rows(pattern)
    unrelated = other(own=D)
    pages = (unrelated, [page[0], *page[:0:-1]]) if reverse else (page, unrelated)
    plan = read(workbook(*pages))
    assert len(plan["records"]) == len(page)
    expected = [*BASE, (D, C, "CNY", Decimal("17.23"))]
    # After the last 3.00, a 97.00 close settles at zero retried,
    # a 79.77 close at one retry, regardless of the number of prints.
    if pattern != "offset":
        expected.append(RETRY)
    assert members(plan["rows"]) == sorted(expected)


def test_repeated_complete_intervals_and_conflicting_closes():
    copies = read(workbook(local(), local()))
    assert members(copies["rows"]) == sorted([*BASE, RETRY] * 2)
    assert len(copies["records"]) == 12
    disagreement = read(workbook(local("97.00"), local()))
    assert members(disagreement["rows"]) == sorted([*BASE, *BASE, RETRY])
    [question] = [r for r in disagreement["records"] if r["details"].get("reversal_note") == return_interval.CONFLICT]
    assert json.loads(question["details"]["amount_sign_question"])["field"] == "status"
    # All complete copies must see an independent posting, even when the
    # row number coincides with an opening row and one copy is reversed.
    third = read(workbook(local(), other(), [HEAD, *local()[:0:-1]]))
    assert len(third["records"]) == 13
    assert members(third["rows"]) == sorted([*BASE, *BASE, SPENT])


def book(client, cid, data):
    view = preview(client, cid, data, "returns.xlsx")
    job = _commit(client, cid, view)
    assert job["stage"] == "done", job
    return job["result"]


def current(client, cid):
    account_identity.ensure_all()
    assert account_identity.wait_idle(60) and account_identity.unread(int(cid)) is None
    base = f"/api/v1/cases/{cid}"
    flows = client.get(base + "/flows", params={"granularity": "observations"}).raise_for_status().json()
    assert len(flows["items"]) == flows["total"]
    assert all(isinstance(r["amount"], str) for r in flows["items"])
    stats = client.get(base + "/stats").raise_for_status().json()
    return members(flows["items"]), stats["certainty"]


def exact(client, cid, rows):
    seen, certainty = current(client, cid)
    assert seen == sorted(rows)
    assert certainty["open"] == {"cnt": 0, "amount_totals": []}
    gross = sum((entry[3] for entry in rows), Decimal(0))
    assert certainty["confirmed"] == {"cnt": len(rows), "amount_totals": [
        {"currency": "CNY", "count": len(rows), "amount": str(gross)}]}


@pytest.mark.parametrize("reverse", [False, True])
def test_booking_cold_lookup_and_withdrawal(client, database, make_case, reverse):
    cid = make_case("FT147 合成冲正")
    data = workbook(*([other(), local()] if reverse else [local(), other()]))
    booked = book(client, cid, data)
    assert booked["ok"] == 3
    source = booked["source_id"]
    base = f"/api/v1/cases/{cid}"
    expected = [*BASE, SPENT]
    for reopened in (False, True):
        if reopened:
            cold_reopen(database)
        exact(client, cid, expected)
        assert receipt(database, cid)["return_interval"] == "return-interval-v5"
        assert client.get(f"{base}/sources/{source}/file").raise_for_status().content == data
        records = database.q_raw("""select r.member_path, r.source_row, r.disposition, r.reason_code,
                                          f.payer_account, f.payee_account, f.amount
            from import_records r left join flow_sources s on s.case_id=r.case_id and s.source_id=r.source_id
                        and s.source_row=r.record_no
            left join flows f on f.case_id=r.case_id and f.id=s.flow_id
            where r.case_id=? and r.source_id=? order by r.member_path, r.source_row""", [cid, source])
        lead, extra = ("worksheets/0002", "worksheets/0001") if reverse else ("worksheets/0001", "worksheets/0002")
        assert all(r["disposition"] == ("imported" if r["amount"] is not None else "non_transaction")
                   for r in records)
        assert [(r["member_path"], r["source_row"], r["reason_code"], r["payer_account"], r["payee_account"],
                 r["amount"]) for r in records] == sorted([
            (lead, 2, "transaction_valid", B, A, Decimal("2.00")),
            *((lead, row, "reversal_pair", None, None, None) for row in range(3, 7)),
            (lead, 7, "transaction_valid", A, B, Decimal("3.00")),
            (extra, 2, "transaction_valid", A, C, Decimal("17.23"))])
    _, restored = export_import(client, cid)
    exact(client, restored, expected)
    assert receipt(database, restored) == receipt(database, cid)
    assert not upgrade_reread._eligible(int(restored))
    if reverse:
        repeated = book(client, cid, data)
        assert (repeated["ok"], repeated["rows_dup"]) == (0, 3)
        assert repeated["source_id"] != source
        exact(client, cid, expected)
        assert withdraw(client, cid, booked) == 200
        cold_reopen(database)
        exact(client, cid, expected)
        assert receipt(database, cid)["return_interval"] == "return-interval-v5"
        assert client.get(f"{base}/sources/{repeated['source_id']}/file").raise_for_status().content == data
        booked = repeated
    assert withdraw(client, cid, booked) == 200
    cold_reopen(database)
    assert current(client, cid)[0] == []
    exact(client, restored, expected)


@contextmanager
def previous(monkeypatch, version=2):
    with monkeypatch.context() as old:
        old.setattr(return_interval, "_ACTIVE", ContextVar("prior_interval", default=return_interval.saved(version)))
        old.setattr(upgrade_reread, "REREAD_GENERATION", 113)
        old.setitem(imports._READING_GATES, return_interval.RECEIPT_KEY, (version, return_interval.REPREVIEW))
        yield


def test_frozen_preview_must_be_rechecked(client, database, make_case, monkeypatch):
    cid = make_case("FT147 合成旧预览")
    data = workbook(local(), other())
    with previous(monkeypatch):
        view = preview(client, cid, data, "frozen.xlsx")
    refused = _commit(client, cid, view)
    assert refused["stage"] == "error" and return_interval.REPREVIEW in json.dumps(refused)
    assert not any(facts(database, cid).values())
    book(client, cid, data)
    exact(client, cid, [*BASE, SPENT])


def test_v2_receipt_and_source_survive_until_the_new_preview(client, database, make_case, monkeypatch, tmp_path):
    cid = make_case("FT147 合成原件重读")
    data = workbook(local(), other())
    with previous(monkeypatch):
        before = book(client, cid, data)
    old = receipt(database, cid)
    assert old["return_interval"] == "return-interval-v2"
    historic = [*BASE, RETRY, SPENT]
    exact(client, cid, historic)
    saved = facts(database, cid)
    cold_reopen(database)
    assert upgrade_reread.run_pending() == {"reread": 1, "skipped": 0}
    [held] = status(client, cid)["needs_review"]
    assert held["reason"] == upgrade_reread.LOSES and held["source_id"] == before["source_id"]
    cold_reopen(database)
    assert receipt(database, cid) == old and facts(database, cid)["flows"] == saved["flows"]
    rows, money = current(client, cid)
    assert rows == sorted(historic)
    assert money["confirmed"] == {"cnt": 3, "amount_totals": [{"currency": "CNY", "count": 3, "amount": "22.23"}]}
    assert money["open"] == {"cnt": 1, "amount_totals": [{"currency": "CNY", "count": 1, "amount": "17.23"}]}
    assert not upgrade_reread.run_pending()["reread"]
    url = f"/api/v1/cases/{cid}/reread/sources/{held['source_id']}/preview"
    # Keep the synthetic original untouched. A same-size substitute cannot
    # serve as a new preview, even after the loss review was authorized.
    path = imports._path(held["source_id"], ".xlsx")
    assert path.is_relative_to(tmp_path) and path.read_bytes() == data
    original = path.rename(tmp_path / "original.xlsx")
    try:
        path.write_bytes(data[:-1] + bytes([data[-1] ^ 1]))
        damaged = client.post(url)
        assert damaged.status_code == 409 and damaged.json()["error"]["code"] == "source_changed"
        assert receipt(database, cid) == old and facts(database, cid)["flows"] == saved["flows"]
    finally:
        original.replace(path)
    view = client.post(url).raise_for_status().json()
    changed = _commit(client, cid, view)
    assert changed["stage"] == "done", changed
    cold_reopen(database)
    exact(client, cid, [*BASE, SPENT])
    assert receipt(database, cid)["return_interval"] == "return-interval-v5"
    assert not status(client, cid)["needs_review"]
    assert withdraw(client, cid, changed["result"]) == 200
    assert current(client, cid)[0] == []


def test_upgrade_of_an_additional_payment_can_be_reverted(client, database, make_case, monkeypatch):
    # The hour after the 10:00 closing payment cannot explain its opening
    # balance. V2 saw only the day and left out B, v3 can prove both debits.
    cid = make_case("FT147 合成整点")
    data = workbook(local() + other(when="2031-07-13 11时", balance="62.54"))
    with previous(monkeypatch):
        book(client, cid, data)
    exact(client, cid, [*BASE, SPENT])
    saved, old = facts(database, cid), receipt(database, cid)
    assert old["return_interval"] == "return-interval-v2"
    assert upgrade_reread.run_pending() == {"reread": 1, "skipped": 0}
    cold_reopen(database)
    exact(client, cid, [*BASE, RETRY, SPENT])
    assert receipt(database, cid)["return_interval"] == "return-interval-v5"
    assert not upgrade_reread.run_pending()["reread"]
    revert_current(client, cid).raise_for_status()
    cold_reopen(database)
    assert receipt(database, cid) == old and facts(database, cid) == saved
    exact(client, cid, [*BASE, SPENT])
    assert not upgrade_reread.run_pending()["reread"]


def test_unrelated_case_and_account_with_reused_serial(client, database, make_case):
    serial = "608"
    one, two = make_case("FT147 合成一"), make_case("FT147 合成二")
    a = book(client, one, workbook(local(serial=serial), other(own=D, serial=serial)))
    b = book(client, two, workbook(other(serial=serial), local(serial=serial)))
    independent = [*BASE, RETRY, (D, C, "CNY", Decimal("17.23"))]
    cold_reopen(database)
    exact(client, one, independent)
    exact(client, two, [*BASE, SPENT])
    assert withdraw(client, two, a) == 404
    assert withdraw(client, two, b) == 200
    cold_reopen(database)
    exact(client, one, independent)
    assert current(client, two)[0] == []
