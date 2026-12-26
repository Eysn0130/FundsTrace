"""Columns the whole-column check decides by itself, on the paths `calibration.RULE_PATHS` opens. Synthetic only."""
from decimal import Decimal
import io
import json
import re
import zipfile

import pytest

from app import db, table_import
from app.services import import_column_decision as decisions
from app.services.decisions import calibration, import_assessed, import_queue, import_verified
from app.services.decisions.evidence_import import Region
from test_automatic_table_import import preview
from test_folder_evidence import complete
from test_import_column_decision import repreview

PROFILE = table_import.VOUCHER_REFERENCE_PROFILE
AMOUNTS = ("100.25", "22.50", "3.00", "48.10", "7.77")


@pytest.fixture(autouse=True)
def short_tables(monkeypatch):
    # Six postings stand for a ledger here; test_import_assessed holds how many an amount really needs.
    monkeypatch.setattr(import_assessed, "_MOVE_STEPS", 5)



@pytest.fixture
def opened(monkeypatch):
    def install(*fields, least_rows=3):
        monkeypatch.setattr(calibration, "RULE_PATHS", calibration._rule_table(*(calibration.RulePath(
            "import", import_assessed.CLAIM, path, import_assessed.RULE_VERSION,
            300, 0, least_rows, "0" * 64) for field in fields for path in import_verified.paths(field))))
    install(*import_verified.FIELDS)
    return install


def book(rows=6, *, currency="币种", values=("人民币",), amount="交易金额", date="交易日期", split=False, extra=(), start=0,
         account="SYN-A"):
    """A closing ledger as CSV text; `extra` is (heading, value by row number)."""
    balance = Decimal("1000.00")
    head = [date, "本方账号", "对方账号", *(("收入金额", "支出金额") if split else ("收付标志", amount)), "账户余额", currency,
            *(name for name, _ in extra)]
    if split and amount != "交易金额":
        head[3:5] = amount
    lines = [",".join(head)]
    for n in range(start, start + rows):
        money, out = Decimal(AMOUNTS[n % 5]), n % 3 == 2
        balance += -money if out else money
        moved = (["", str(money)] if out else [str(money), ""]) if split else ["付" if out else "收", str(money)]
        lines.append(",".join([f"2026-01-{n // 2 + 1:02d} 10:00:{n:02d}", account, f"SYN-{n % 4}", *moved, str(balance),
                               values[n % len(values)], *(str(value(n)) for _, value in extra)]))
    return "\n".join(lines) + "\n"


def evidence(view):
    return {(item["field"], int(item["column_index"])) for item in view["table_summary"]["mapping_evidence"]
            if item["basis"] == "rule_verified"}


def frozen(view):
    return json.loads(db.q_raw("select request_json from import_sessions where import_id=?", [view["import_id"]])[0][
        "request_json"]).get(decisions.KEY, {})


def staged(view):
    return db.q_raw("select position from import_column_decisions where import_id=?", [view["import_id"]])


def test_the_product_table_opens_no_path(client, make_case):
    assert calibration.RULE_PATHS == ()
    view = preview(client, make_case(), book(currency="原币币种", amount="原币金额").encode())
    assert evidence(view) == set() and not staged(view)


@pytest.mark.parametrize("change", [{"fed": 299}, {"passed": 1}, {"least_rows": 0}, {"set_sha256": "x"},
                                    {"path": "Amount"}, {"domain": "other"}])
def test_an_open_path_carries_its_whole_count(change):
    entry = calibration.RulePath("import", import_assessed.CLAIM, "amount__chain_closed", import_assessed.RULE_VERSION,
                                 300, 0, 3, "0" * 64)
    assert calibration._rule_table(entry) == (entry,)
    with pytest.raises(ValueError):
        calibration._rule_table(entry._replace(**change))
    with pytest.raises(ValueError):
        calibration._rule_table(entry, entry)


EXPENSE = {"split": True, "amount": ("收入金额", "本次取出数额")}


def flows(client, case):
    return client.get(f"/api/v1/cases/{case}/flows?granularity=observations").raise_for_status().json()["items"]


def told(text, *, decided, rows=None):
    """One region of `text` with `decided` {heading: field}; the rest is open."""
    head, *lines = [line.split(",") for line in text.strip().splitlines()]
    numbers = tuple(range(2, len(lines) + 2))
    return Region("table.csv", 1, dict(enumerate(head, 1)), numbers,
                  {n: tuple(line[n - 1] for line in lines) for n in range(1, len(head) + 1)},
                  decided={n: decided[name] for n, name in enumerate(head, 1) if name in decided},
                  accepted_rows=frozenset(numbers))


KNOWN = {"交易日期": "trade_time", "本方账号": "self_account", "对方账号": "counter_account", "收付标志": "direction",
         "交易金额": "amount", "收入金额": "income_amt", "支出金额": "expense_amt", "账户余额": "balance", "币种": "currency"}


def settle(text, *fields, decided=KNOWN, least=3):
    found = import_verified.settle(told(text, decided=decided), fields, PROFILE, {
        path: least for field in import_verified.FIELDS for path in import_verified.paths(field)})
    return import_verified.columns(found)


@pytest.mark.parametrize("options, field, column, first", [
    ({"amount": "实际金额"}, "amount", 5, 0), ({"date": "业务时间戳"}, "trade_time", 1, 0), (EXPENSE, "expense_amt", 5, 4), ({"currency": "资金币别代号"}, "currency", 7, 6),
    ({"extra": [("业务时刻", lambda n: f"1{n % 4}:20:3{n % 6}")]}, "time_part", 8, 6)])
def test_the_check_alone_reads_the_column_and_the_ledger_is_whole(client, make_case, opened, options, field, column, first):
    text, case = book(**options), make_case()
    if field == "time_part":
        text = re.sub(r"(?m)^(\d{4}-\d\d-\d\d) [\d:]+", r"\1", text)
    view = preview(client, case, text.encode())
    assert evidence(view) == {(field, column)}
    [entry] = frozen(view)["decisions"]
    assert (entry["field"], entry["basis"], entry["decided_by"], entry["proof_kind"], entry["model_suggested"]) == (
        field, "rule_verified", "rule", "assessed_column", False)
    # A rule's decision: no model was asked, and what the preview accepted before it is recorded.
    assert (entry["decision"]["proof"]["level"], entry["decision"]["first"]) == ("rule", [])
    assert entry["decision"]["proof"]["base"]["accepted"] == first
    assert view["automatic"] is True and view["table_summary"]["reason_counts"] == {"transaction_valid": 6}
    done = complete(client, case, view, ready=True)
    assert done["stage"] == "done" and done["result"]["ok"] == 6
    assert [(item["field"], item["basis"], item["decided_by"]) for item in done["result"]["model_mapping"]] == [
        (field, "rule_verified", "rule")]
    assert sorted(row["amount"] for row in flows(client, case)) == sorted([*AMOUNTS, AMOUNTS[0]])


def test_money_time_and_both_split_sides_are_read_together():
    unknown = book(date="业务时间戳", amount="实际金额", currency="资金币别代号")
    assert settle(unknown, "amount", "trade_time", "currency") == {"amount": 5, "trade_time": 1, "currency": 7}
    split = book(split=True, amount=("本次存入数额", "本次取出数额"))
    assert settle(split, "income_amt", "expense_amt") == {"income_amt": 4, "expense_amt": 5}
    # One side alone names no movement.
    assert settle(split, "income_amt") == {}


def test_a_heading_over_other_content_is_never_read():
    rows = book(extra=[("实际金额", lambda n: f"{n}.00")]).replace("交易金额", "其他", 1)
    assert settle(rows, "amount") == {}
    assert settle(book(currency="资金币别代号", values=("一支行",)), "currency") == {}


@pytest.mark.parametrize("options, lacking", [({"amount": "钱数"}, "missing_amount"), ({"date": "办理时间点"}, "missing_time")])
def test_a_heading_no_rule_knows_is_asked_about_and_never_read_by_its_content(client, make_case, opened, options, lacking):
    text = book(**options)
    assert settle(text, "amount", "trade_time") == {}
    view = preview(client, make_case(), text.encode())
    assert evidence(view) == set() and view["table_summary"]["reason_counts"] == {lacking: 6}


@pytest.mark.parametrize("heading", ["款项发生日", "走账日期", "TXN_WHEN"])
def test_a_heading_that_names_the_posting_is_read_without_a_model(client, make_case, opened, heading):
    text = book(date=heading)
    assert settle(text, "trade_time") == {"trade_time": 1}
    view = preview(client, make_case(), text.encode())
    assert evidence(view) == {("trade_time", 1)}
    assert view["table_summary"]["reason_counts"] == {"transaction_valid": 6}


@pytest.mark.parametrize("heading", ["时间栏", "TRNSFR_TS", "钱款进出那天"])
def test_no_rule_takes_a_heading_that_does_not_name_the_posting(heading):
    assert not [path for path in import_verified.paths("trade_time") if "heading_answered" in path]
    assert settle(book(date=heading), "trade_time") == {}


def test_a_table_smaller_than_any_counted_one_is_not_decided(client, make_case, opened):
    assert settle(book(4, currency="资金币别代号"), "currency", least=5) == {}
    opened("currency", least_rows=7)
    assert evidence(preview(client, make_case(), book(currency="资金币别代号").encode())) == set()


@pytest.mark.parametrize("extra, posted, currency", [
    # The rows are posted in the converted sum; the currency names the other one.
    ([("原币金额", lambda n: "100.00")], "交易金额", "原币币种"), ([], "交易金额", "原币币种"),
    ([("折人民币", lambda n: "700.00")], "交易金额", "资金币别代号")])
def test_a_currency_is_read_only_beside_the_one_sum_it_can_name(client, make_case, opened, extra, posted, currency):
    text = book(amount=posted, currency=currency, values=("USD",), extra=extra)
    assert settle(text, "currency") == {}
    assert evidence(preview(client, make_case(), text.encode())) == set()


def test_a_currency_that_breaks_the_balance_is_left_open():
    # One balance runs through rows of two currencies: read apart, neither closes.
    assert settle(book(9, currency="资金币别代号", values=("CNY", "USD")), "currency") == {}
    assert settle(book(9, currency="资金币别代号"), "currency") == {"currency": 7}


def test_pages_of_one_table_read_a_currency_alike_or_not_at_all(client, make_case, opened):
    page = book(currency="资金币别代号")
    alike = preview(client, make_case(), (page + book(currency="资金币别代号", start=6)).encode())
    assert evidence(alike) == {("currency", 7)} and len(frozen(alike)["decisions"]) == 2
    odd = preview(client, make_case("odd"), (page + book(2, currency="资金币别代号", start=6)).encode())
    assert evidence(odd) == set()


def packed(*texts):
    data = io.BytesIO()
    with zipfile.ZipFile(data, "w") as archive:
        for n, text in enumerate(texts):
            archive.writestr(f"{n}/明细.csv", text)
    return data.getvalue()


def test_members_are_read_as_their_tables_alone(client, make_case, opened):
    case = make_case()
    view = preview(client, case, packed(book(**EXPENSE), book(account="SYN-B", currency="资金币别代号")), filename="合成.zip")
    assert evidence(view) == {("expense_amt", 5), ("currency", 7)}
    # Neither may add a row in the other's table, whatever that one is allowed.
    assert complete(client, case, view, ready=True)["result"]["ok"] == 12


def test_a_further_row_outside_the_opened_region_refuses_the_reading():
    def plan(*rows):
        return {"rows": [{"_source_row": n, "trade_time": __import__("datetime").datetime(2026, 1, 1), "amount": 1} for n in rows],
                "records": [{"record_no": n, "disposition": "accepted", "member_path": "a", "source_row": n} for n in rows],
                "documents": [{"member_path": "a", "header_rows": [1, 10]}]}

    before = import_assessed.base(plan(2, 3))._asdict()
    assert import_assessed.keeps(before, plan(2, 3), set())
    assert import_assessed.keeps(before, plan(2, 3, 12), {("a", 10)})
    assert not import_assessed.keeps(before, plan(2, 3, 12), {("a", 1)})
    assert not import_assessed.keeps(before, plan(2), {("a", 1)})
    assert import_assessed.opened([{"member_path": "a", "header_row": 1, "field": "time_part"},
                                   {"member_path": "a", "header_row": 10, "field": "currency"}]) == {("a", 10)}


def test_the_user_takes_a_column_back_and_no_rule_reads_it_again(client, make_case, opened):
    text = book(**EXPENSE).encode()
    case = make_case()
    view = preview(client, case, text)
    [entry] = frozen(view)["decisions"]
    [shown] = client.get(f"/api/v1/cases/{case}/imports/{view['import_id']}/column-decisions", params={
        "revision": view["ready_evidence"]["revision"]}).raise_for_status().json()["decisions"]
    assert (shown["status"], shown["basis"], shown["agreement"]["withdrawable"]) == ("frozen", "rule_column_proof", True)
    back = repreview(client, case, view, column_decisions=[
        {"receipt_id": entry["receipt_id"], "rejected_by_user": True}]).raise_for_status().json()
    assert evidence(back) == set() and frozen(back)["rejected"][0]["receipt_id"] == entry["receipt_id"]
    assert back["table_summary"]["reason_counts"]["missing_amount"] == 2
    assert evidence(preview(client, make_case("again"), text)) == set()


def test_what_was_read_beside_a_column_goes_with_it(client, make_case, opened):
    case = make_case()
    view = preview(client, case, book(split=True, amount=("收入金额", "本次取出数额"), currency="资金币别代号").encode())
    assert evidence(view) == {("expense_amt", 5), ("currency", 7)}
    receipt = next(item["receipt_id"] for item in frozen(view)["decisions"] if item["field"] == "expense_amt")
    back = repreview(client, case, view, column_decisions=[
        {"receipt_id": receipt, "rejected_by_user": True}]).raise_for_status().json()
    held = frozen(back)
    assert held["decisions"] == [] and [item["field"] for item in held["superseded"]] == ["currency"]
    # Only the column the user took back is remembered as taken back.
    assert [row["field"] for row in db.q_raw("select field from import_column_rejections")] == ["expense_amt"]


def test_a_changed_mapping_takes_back_only_the_column_it_changes(client, make_case, opened):
    case, text = make_case(), book(currency="资金币别代号", extra=[("交易摘要", lambda n: "货款")]).encode()
    view = preview(client, case, text)
    mapping = {**view["mapping"], "summary": ""}
    changed = client.post(f"/api/v1/cases/{case}/imports/{view['import_id']}/preview", json={
        "mode": view["mode"], "mapping": {key: value for key, value in mapping.items() if value},
        "ready_revision": view["ready_evidence"]["revision"]}).raise_for_status().json()
    assert frozen(changed)["decisions"] == []
    assert evidence(preview(client, make_case("again"), text)) == {("currency", 7)}


@pytest.mark.parametrize("stage", ["preview", "repreview", "commit"])
def test_a_path_closed_in_between_writes_nothing(client, make_case, opened, monkeypatch, stage):
    from test_api_v1 import poll

    case = make_case()
    if stage == "preview":
        real = import_queue._admit_rules

        def closed(*args):
            monkeypatch.setattr(calibration, "RULE_PATHS", ())
            return real(*args)
        monkeypatch.setattr(import_queue, "_admit_rules", closed)
        view = preview(client, case, book(**EXPENSE).encode())
        assert evidence(view) == set() and not staged(view)
        return
    view = preview(client, case, book(**EXPENSE).encode())
    monkeypatch.setattr(calibration, "RULE_PATHS", ())
    if stage == "commit":
        response = client.post(f"/api/v1/cases/{case}/imports/{view['import_id']}/commit", json={
            "mode": view["mode"], "mapping": view["mapping"], "ready_revision": view["ready_evidence"]["revision"]})
        assert response.status_code >= 400 or poll(client, case, view["import_id"])["stage"] == "error"
        assert not db.q_raw("select 1 from flows")
        return
    again = repreview(client, case, view).raise_for_status().json()
    assert evidence(again) == set() and frozen(again)["superseded"][0]["field"] == "expense_amt"
    assert again["table_summary"]["reason_counts"]["missing_amount"] == 2


def test_a_reading_the_original_no_longer_supports_is_not_frozen(client, make_case, opened, monkeypatch):
    real = import_verified.settle
    calls = []

    def once(*args):
        calls.append(1)
        return real(*args) if len(calls) == 1 else {}
    monkeypatch.setattr(import_verified, "settle", once)
    view = preview(client, make_case(), book(**EXPENSE).encode())
    assert len(calls) == 2 and evidence(view) == set() and not staged(view)


def test_an_interrupted_import_is_redone_as_decided_and_not_after_an_update(client, make_case, opened, monkeypatch):
    from app.services import imports
    from test_import_column_decision import finished

    def stopped(case):
        view = preview(client, case, book(**EXPENSE).encode())
        with monkeypatch.context() as patch:
            patch.setattr(imports.threading, "Thread", lambda **_: type("Idle", (), {"start": lambda self: None})())
            client.post(f"/api/v1/cases/{case}/imports/{view['import_id']}/commit", json={
                "mode": view["mode"], "mapping": view["mapping"], "mark_accounts": [],
                "ready_revision": view["ready_evidence"]["revision"]}).raise_for_status()
        db.x("update import_sessions set owner_token='previous-process' where import_id=?", [view["import_id"]])
        return view["import_id"]

    case = make_case()
    import_id = stopped(case)
    assert imports.recover_interrupted()["resumed"] == 1
    assert finished(client, case, import_id)["result"]["ok"] == 6
    case = make_case("updated")
    import_id = stopped(case)
    request = json.loads(db.q_raw("select request_json from import_sessions where import_id=?", [import_id])[0]["request_json"])
    assert decisions.needs_proof(request)
    db.x("update import_sessions set request_json=? where import_id=?",
         [json.dumps({**request, imports._CODE_IDENTITY_KEY: "0" * 32}), import_id])
    imports.recover_interrupted()
    assert finished(client, case, import_id)["stage"] == "error" and flows(client, case) == []


def test_a_copy_read_before_and_after_the_path_opened_is_counted_once(client, make_case, opened, monkeypatch):
    """The rows an unread amount held back were never posted, so a later reading adds them once."""
    case, paths = make_case(), calibration.RULE_PATHS
    monkeypatch.setattr(calibration, "RULE_PATHS", ())
    first = complete(client, case, preview(client, case, book(**EXPENSE).encode()), ready=True)
    assert first["result"]["ok"] == 4
    monkeypatch.setattr(calibration, "RULE_PATHS", paths)
    complete(client, case, preview(client, case, book(7, **EXPENSE).encode()), ready=True)
    assert len(flows(client, case)) == 7
