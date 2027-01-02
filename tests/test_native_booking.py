"""The module's journal texts and its check of a staged plan against the Python version, which defines both."""
from contextlib import contextmanager
import datetime as dt
from decimal import Decimal
import json
import re
import sqlite3
import random

import pytest

from app import counterparty_copies, import_staging, import_validation, native, source_ledger, table_import

pytestmark = pytest.mark.skipif(native.module is None, reason="the native module is not built")

TAKEN, ADDED = table_import.IDENTITY_CELLS_FIELD, counterparty_copies.CARD
FIELDS = ["record_no", "member_path", "source_row", "record_key", "disposition", "reason_code"]
TEXTS = ("", "合成摘要", "-", "0", "N/A", "换\n行\t\"引号\" \\ 反斜线", "\x00\x1f\x7f", "é 𠮷 \u2028", "x" * 5000, " 前后 ", "null")
NOTES = ("", "合成", None, True, False, 0, -7, 2**63 - 1, 2**70, 1.5, -0.0, 1e300, [], {}, [1, ["二", None]], {"内": {"层": [1.25, "值"]}}, ("a", 1))


def _row(r, number):
    row = {name: r.choice(TEXTS) for name in import_validation._TEXT_FIELDS}
    row.update(self_account=r.choice(TEXTS), self_name=r.choice((None, "合成主体")), currency=r.choice(("CNY", "", None)),
               trade_time=dt.datetime(r.choice((999, 1900, 2026)), 2, 3, r.randrange(24), 5, 6, r.choice((0, 0, 1, 123000))),
               amount=Decimal(r.choice(("0.01", "1", "12.3", "79.33", "1E+3", "99999999999999999999.99", "0.10"))),
               balance=r.choice((None, Decimal("-0.00"), Decimal("-12.5"), Decimal("0"), Decimal("50000079.19"))),
               _source_row=number, _source_sheet="", _source_row_kind="table_record", _record_key=f"{number:064x}")
    if r.random() < .1:
        row.update(trade_time_original="2026-02-03T04:05:06+08:00", trade_time_offset="+08:00",
                   trade_time=dt.datetime(2026, 2, 3, 4, 5, 6), trade_time_utc=dt.datetime(2026, 2, 2, 20, 5, 6))
    elif r.random() < .3:
        row.update(trade_time_original=r.choice((None, "")), trade_time_offset=None, trade_time_utc=None)
    return row


def _plan(seed, count=120):
    r, records, rows = random.Random(seed), [], []
    for number in range(1, count + 1):
        notes = {f"注{i}": r.choice(NOTES) for i in range(r.randrange(6))}
        if r.random() < .7:
            notes[TAKEN] = r.choice((None, '{"policy":"合成"}'))
        if r.random() < .1:
            notes[ADDED] = "合成卡"
        if r.random() < .05:
            notes["reversal_support"] = r.choice(("", "合成凭据"))
        accepted = r.random() < .8
        if accepted:
            rows.append(_row(r, number))
            notes["flow_sha256"] = table_import.flow_digest(rows[-1])
        records.append({"record_no": number, "member_path": "table.csv", "source_row": r.choice((number + 1, None)),
                        "record_key": f"{number:064x}", "disposition": "accepted" if accepted else "non_monetary",
                        "reason_code": "合成", "details": notes})
    return records, rows


@contextmanager
def _staged(records, rows):
    store = import_staging.PlanStore()
    try:
        plan = {"profile": table_import.PROFILE, "_plan_store": store, "records": store.sequence("records")}
        plan["records"].extend(records)
        staged = store.sequence("rows")
        staged.extend(rows)
        yield store, plan, staged
    finally:
        store.close()


def _python(monkeypatch, action):
    with monkeypatch.context() as patch:
        patch.setattr(import_staging.PlanStore, "_plain_reader", lambda *given: None)
        return _outcome(action)


def _outcome(action):
    try:
        return action()
    except Exception as error:  # noqa: BLE001 - the same refusal is the same answer
        return type(error), str(error)


def _journal(plan):
    return [[*entry[:3], entry[3]] for entry in plan["records"].journal_texts(FIELDS, TAKEN, ADDED)]


def _manifest(plan, rows):
    return dict(import_validation.table_manifest(plan, rows))


@pytest.mark.parametrize("seed", range(12))
def test_the_module_answers_as_python_does(seed, monkeypatch):
    with _staged(*_plan(seed)) as (store, plan, rows):
        for action in (lambda: _journal(plan), lambda: _manifest(plan, rows)):
            found, expected = _outcome(action), _python(monkeypatch, action)
            assert found == expected
            assert repr(found) == repr(expected)  # 1, 1.0 and True are equal, and not the same.


def _plain(count):
    rows = [{**_row(random.Random(number), number), "trade_no": f"SYN{number}", "trade_time": dt.datetime(2026, 1, 2, 3, 4, number),
             "amount": Decimal("79.33"), "trade_time_original": None, "trade_time_offset": None, "trade_time_utc": None}
            for number in range(1, count + 1)]
    return [{"record_no": number, "member_path": "table.csv", "source_row": number, "record_key": f"{number:064x}", "disposition": "accepted",
             "reason_code": "合成", "details": {"flow_sha256": table_import.flow_digest(row), TAKEN: "{}"}} for number, row in enumerate(rows, 1)], rows


def test_ordinary_rows_are_all_read_by_the_module(monkeypatch):
    with _staged(*_plain(50)) as (store, plan, rows):
        monkeypatch.setattr(store, "_track", lambda *given: pytest.fail("read by Python"))
        assert len(_journal(plan)) == len(_manifest(plan, rows)) == 50


@pytest.mark.parametrize("change", [
    {"amount": Decimal("79.34")}, {"amount": Decimal("0")}, {"amount": Decimal("-1")}, {"amount": Decimal("1.005")}, {"amount": None},
    {"balance": Decimal("2")}, {"balance": "1.00"}, {"summary": "另一"}, {"summary": 5}, {"trade_time": None}, {"trade_time": "2026-01-01"},
    {"_record_key": "f" * 64}, {"_source_row": 3}, {"trade_time_original": "2026"}, {"trade_time_offset": "+08:00"}, {"self_name": 1},
], ids=str)
@pytest.mark.parametrize("signed", [True, False])
def test_a_row_that_differs_is_refused_alike(change, signed, monkeypatch):
    records, rows = _plain(2)
    rows[1].update(change)
    if signed:  # A record that vouches for what Python refuses for another reason.
        try:
            records[1]["details"]["flow_sha256"] = table_import.flow_digest(rows[1])
        except Exception:  # noqa: BLE001 - nothing can vouch for it
            pytest.skip("no fingerprint")
    with _staged(records, rows) as (_, plan, staged):
        found = _outcome(lambda: _manifest(plan, staged))
        assert found == _python(monkeypatch, lambda: _manifest(plan, staged))
        if not signed:
            assert isinstance(found, tuple)


@pytest.mark.parametrize("change", [{"record_no": 99}, {"disposition": "non_monetary"}, {"record_key": "0" * 64}, {"record_no": "2"}], ids=str)
def test_a_record_that_differs_is_refused_alike(change, monkeypatch):
    records, rows = _plan(5, 6)
    at = rows[1]["_source_row"] - 1
    records[at].update(change)
    with _staged(records, rows) as (_, plan, staged):
        found = _outcome(lambda: _manifest(plan, staged))
        assert isinstance(found, tuple) and found == _python(monkeypatch, lambda: _manifest(plan, staged))
        assert _outcome(lambda: _journal(plan)) == _python(monkeypatch, lambda: _journal(plan))


def test_edits_and_notes_laid_over_a_record_are_read(monkeypatch):
    with _staged(*_plan(8)) as (store, plan, rows):
        plan["records"][4]["details"]["后加"] = {"合成": [1]}
        assert '"后加":{"合成":[1]}' in _journal(plan)[4][1]
        store.flush()
        store._con.execute("update items set binding=? where kind='records' and position=7", ('{"occurrence_scope":"合成范围"}',))
        store._clear_reads()
        assert '"occurrence_scope":"合成范围"' in _journal(plan)[6][1]
        store.set_member_details({"table.csv": {"成员": "合成"}})
        found = _journal(plan)
        assert all('"成员":"合成"' in entry[1] for entry in found)
        assert found == _python(monkeypatch, lambda: _journal(plan))


def test_a_damaged_item_is_refused_as_python_refuses_it(monkeypatch):
    records, rows = _plan(9, 8)
    with _staged(records, rows) as (store, plan, staged):
        store.flush()
        [(payload,)] = store._con.execute("select payload from items where kind='records' and position=2").fetchall()
        raw = import_staging._unpack_value(payload)
        for broken in (raw[:-1], raw + b"]", raw.replace(b'"record_no"', b'"record_no'), raw.replace(b'["v",2]', b'["v",02]'), b"", b"[]"):
            packed = len(broken).to_bytes(8, "big") + import_staging._compress(broken)
            for item in (packed, packed[:-3], packed[:7]):
                store._con.execute("update items set payload=? where kind='records' and position=2", (item,))
                store._clear_reads()
                for action in (lambda: _journal(plan), lambda: _manifest(plan, staged)):
                    found = _outcome(action)
                    store._clear_reads()
                    assert isinstance(found, tuple) and found[0] is _python(monkeypatch, action)[0]
                    store._clear_reads()


def _evidence(**changes):
    row = dict(trade_no="SYN1", trade_time="2026-01-02 03:04:05", payer_name="合成主体", payer_account="A1", payer_bank="", payee_name="合成\"对手\"",
               payee_account="B1", payee_bank="合成银行", amount="79.33", balance="50000079.19", currency="CNY", summary="换\n行", channel="",
               self_account="A1", self_name="合成主体", trade_time_utc=None, trade_time_original=None, trade_time_offset=None)
    value = dict(policy=source_ledger.POLICY, kind="financial", row=row, signed_amount="79.33", source_currency="CNY", header_scope=1,
                 source_direction="支出", direction="out", own_card="", reported_status="unknown", issues=[], balance_before=None)
    for name, item in changes.items():
        place = row if name in row else value
        if item is KeyError:
            place.pop(name, None)
        else:
            place[name] = item
    return source_ledger._json(value)


ODD = (KeyError, None, "", "合成", 0, 1, True, -1, 1.5, [], ["negative_amount"], {}, "0", "0.00", "-79.33", "+79.33", "79.330", "79.3", "1E+2", " 79.33", "NaN",
       "in", "out", "unknown", "收入", "支出", "借", "贷", "存", "来账", "借（支出）", "CNY", "USD", "人民币", "A1", "B1", "financial", "ledger", "context",
       source_ledger.UNORIENTED_POLICY, source_ledger.SOURCE_OBSERVATION_POLICY, "2026-02-30 00:00:00", "2026-01-02T03:04:05",
       "2026-01-02 03:04:05.120000", "2026-01-02 03:04", "0999-01-01 00:00:00", "2026-01-02 03:04:05+08:00", "2026-01-02 24:00:00")


def _accepted(text):
    try:
        return source_ledger.validate(text)
    except Exception:  # noqa: BLE001 - refused, in whatever words
        return None


def test_ordinary_evidence_is_told_without_python():
    assert source_ledger._ordinary(_evidence())
    assert source_ledger._ordinary(_evidence(self_account="B1", direction="in", source_direction="收入", signed_amount="79.33", balance=None))
    assert source_ledger._ordinary(_evidence(signed_amount="-79.33", source_currency="", balance_before="-0.10"))


def test_the_module_takes_no_evidence_that_python_refuses_or_books_otherwise():
    fields = [*json.loads(_evidence()), *json.loads(_evidence())["row"], "counterparty", "direction_heading", "direction_literal", "合成"]
    r, told = random.Random(4), 0
    singles = [{name: item} for name in fields for item in ODD if name != "row"]
    pairs = [{name: r.choice(ODD) for name in r.sample(fields, r.choice((2, 3))) if name != "row"} for _ in range(6000)]
    for changes in singles + pairs:
        text = _evidence(**changes)
        if source_ledger._ordinary(text):
            told += 1
            value = _accepted(text)
            assert value and value["kind"] == "financial", changes
    assert told > 100


@pytest.mark.parametrize("change", [
    lambda text: text[:-1], lambda text: text + " ", lambda text: text.replace(":", ": "), lambda text: text.replace('"issues"', '"issues":[],"issues"'),
    lambda text: text.replace('"amount":"79.33"', '"amount":"1.00","amount":"79.33"'), lambda text: text.replace('"header_scope":1', '"header_scope":01'),
    lambda text: "[" + text + "]", lambda text: "", lambda text: "null", lambda text: None, lambda text: text.replace("合成", "\ud800"),
])
def test_evidence_written_otherwise_is_left_to_python(change):
    assert not source_ledger._ordinary(change(_evidence()))


@pytest.mark.parametrize("changes", [
    {"amount": "-79.33", "signed_amount": "--79.33"}, {"amount": "-0.00", "signed_amount": "--0.00"}, {"signed_amount": "--79.33"},
    {"amount": "-79.33", "signed_amount": "-79.33"}, {"amount": "--79.33"}, {"amount": "079.33"}, {"balance": "00.10"}, {"balance": "--1.00"}, {"balance_before": "--1.00"},
], ids=str)
def test_money_written_otherwise_is_never_ordinary(changes):
    assert not source_ledger._ordinary(_evidence(**changes))


@pytest.mark.parametrize("digits, told", [("1" + "0" * 17, True), ("1" + "0" * 18, False), ("1" + "0" * 5000, False)], ids=["18", "19", "5001"])
def test_a_header_row_of_any_length_is_not_taken(digits, told):
    assert source_ledger._ordinary(_evidence().replace('"header_scope":1', f'"header_scope":{digits}')) is told


def _written(store, kind, position, change):
    """Write one staged item otherwise than the program writes it."""
    store.flush()
    [(payload,)] = store._con.execute("select payload from items where kind=? and position=?", (kind, position)).fetchall()
    text = import_staging._unpack_value(payload).decode()
    changed = change(text)
    assert changed != text
    raw = changed.encode()
    store._con.execute("update items set payload=? where kind=? and position=?",
                       (len(raw).to_bytes(8, "big") + import_staging._compress(raw), kind, position))


@pytest.mark.parametrize("kind, change", [
    ("records", lambda text: re.sub(r',\["details",\["d",.*$', "]]", text)),
    ("records", lambda text: text[:-2] + ',["details",["d",[["注",["v","改"]]]]]]]'),
    ("records", lambda text: text[:-2] + ',["record_no",["v",7]]]]'),
    ("records", lambda text: text.replace('["注",["v","合成"]]', '["注",["v","合成"]],["注",["v","后写"]]')),
    ("records", lambda text: text.replace('["v","合成"]', '["d",[["a",["v",1]],["a",["v",2]]]]')),
    ("records", lambda text: text.replace('"合成"', '"\\u0041"')), ("records", lambda text: text.replace('"合成"', '"\\u000a\\u0009"')),
    ("records", lambda text: text.replace('"合成"', '"\\u0001\\n\\""')), ("records", lambda text: text.replace('"合成"', '"a\\/b"')),
    ("records", lambda text: text.replace('["v","合成"]', '["l",[["v",1.50],["v",-0],["v",1E2],["v",-0.0],["v",1e-7]]]')),
    ("records", lambda text: text.replace('["v","合成"]', '["l",[["v",1.50],["v",1E22],["v",0.1],["v",-3]]]')),
    ("rows", lambda text: text[:-2] + ',["summary",["v","后写"]]]]'),
], ids=lambda value: value if isinstance(value, str) else "")
@pytest.mark.parametrize("position", [2, 3])
def test_an_item_the_program_did_not_write_is_answered_as_python_answers(kind, change, position, monkeypatch):
    records, rows = _plain(4)
    for record in records:
        record["details"]["注"] = "合成"
    records[2].update(disposition="non_monetary")  # A record that books no row.
    del records[2]["details"]["flow_sha256"], rows[2]
    with _staged(records, rows) as (store, plan, staged):
        _written(store, kind, position, change)
        for action in (lambda: _journal(plan), lambda: _manifest(plan, staged)):
            store._clear_reads()
            found = _outcome(action)
            store._clear_reads()
            assert found == _python(monkeypatch, action)


@pytest.mark.parametrize("kind", ["records", "rows"])
@pytest.mark.parametrize("payload", ["short", "a longer text where bytes belong", None, 7, 1.5, b"", b"x"], ids=repr)
def test_an_item_that_is_no_packed_text_is_refused_alike(kind, payload, monkeypatch):
    with _staged(*_plain(3)) as (store, plan, staged):
        store.flush()
        try:
            store._con.execute("update items set payload=? where kind=? and position=2", (payload, kind))
        except sqlite3.IntegrityError:
            pytest.skip("the table takes no such payload")
        for action in (lambda: _journal(plan), lambda: _manifest(plan, staged)):
            store._clear_reads()
            found = _outcome(action)
            store._clear_reads()
            assert found == _python(monkeypatch, action)
            assert isinstance(found, tuple) or (kind == "rows" and isinstance(found, list))


def test_an_amount_with_a_leading_zero_is_read_by_python(monkeypatch):
    records, rows = _plain(3)
    with _staged(records, rows) as (store, plan, staged):
        _written(store, "rows", 2, lambda text: text.replace('["m","79.33"]', '["m","079.33"]'))
        monkeypatch.setattr(store, "_counted", lambda size, calls: read.append(calls))
        read = []
        found = _outcome(lambda: _manifest(plan, staged))
        store._clear_reads()
        assert found == _python(monkeypatch, lambda: _manifest(plan, staged))
        assert len(read) == 2  # The altered row is the one Python reads.


def _bank39(count):
    """A workbook of a bank's 39 registered columns, every cell a text, as the interface uploads it."""
    import io

    from openpyxl import Workbook
    columns = sorted(table_import.BANK_FEEDBACK_39_COLUMNS)
    book = Workbook()
    sheet = book.active
    sheet.append(columns)
    for i in range(count):
        row = {"交易卡号": "0000500000005", "交易账号": "0000300000003", "主户名": "合成户名", "交易日期": "2026-03-04",
               "交易时间": f"2026-03-04 09:{i // 60:02d}:{i % 60:02d}", "交易金额": f"{i + 1}.25", "交易余额": f"{100000 + i * 7}.50",
               "收付标志": "出" if i % 2 else "进", "交易对手账卡号": f"00004000000{i % 9 + 1:02d}", "对手户名": f"合成对手{i % 9}",
               "摘要说明": "合成用途", "交易币种": "CNY", "交易是否成功": "01", "交易流水号": f"SYN{i:05d}"}
        sheet.append([row.get(name, "") for name in columns])
    out = io.BytesIO()
    book.save(out)
    return out.getvalue()


def _single_csv(count):
    lines = ["交易流水号,交易时间,本方账号,对方账号,收支标志,交易金额,交易后余额,币种"]
    lines += [f"SYN{i:05d},2026-03-04 09:{i // 60:02d}:{i % 60:02d},0000300000003,00004000000{i % 9 + 1:02d},"
              f"{'支出' if i % 2 else '收入'},{i + 1}.25,{100000 + i * 7}.50,CNY" for i in range(count)]
    return "\n".join(lines).encode("utf-8-sig")


@pytest.mark.parametrize("name,make", [("合成.xlsx", _bank39), ("合成.csv", _single_csv)])
def test_a_file_uploaded_as_the_interface_does_is_booked_by_the_module(client, make_case, monkeypatch, name, make):
    """Every row of an ordinary single file takes the module in all three steps; none quietly goes back to Python."""
    import time
    from collections import Counter
    taken, count, module = Counter(), 90, native.module
    reader, ordinary = module.StagedReader, module.ordinary_evidence

    class Counting:
        MAX_SIZE = reader.MAX_SIZE

        def __init__(self):
            self.reader = reader()

        def __getattr__(self, name):
            return getattr(self.reader, name)

        def agreed(self, *given):
            found = self.reader.agreed(*given)
            taken["plan"] += 1
            return found

        def journal(self, *given):
            found = self.reader.journal(*given)
            taken["journal"] += 1
            return found

    def evidence(*given):
        found = ordinary(*given)
        taken["sources"] += 1
        return found

    case_id = make_case("合成：原件逐行由模块入账")
    shown = client.post(f"/api/v1/cases/{case_id}/imports/preview", files={"file": (name, make(count))})
    assert shown.status_code == 200, shown.text
    shown = shown.json()
    monkeypatch.setattr(module, "StagedReader", Counting)
    monkeypatch.setattr(module, "ordinary_evidence", evidence)
    path = f"/api/v1/cases/{case_id}/imports/{shown['import_id']}"
    sent = client.post(path + "/commit", json={key: shown[key] for key in ("mode", "mapping", "ready_revision") if key in shown})
    assert sent.status_code in (200, 202), sent.text
    until = time.monotonic() + 60
    while (job := client.get(path).json()).get("stage") not in ("done", "error") and time.monotonic() < until:
        time.sleep(.05)
    assert job["stage"] == "done", job
    assert taken["journal"] == count and taken["sources"] == count and taken["plan"] >= count, taken
