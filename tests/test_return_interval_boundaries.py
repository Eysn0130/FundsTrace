"""One account can have more than one header. A header cannot close a balance interval."""
import csv
from decimal import Decimal
import io

import pytest

from app import account_identity, return_interval, table_archive, table_cancellations, table_import
from app.services import imports
from test_closed_retry_end import HEADER, OWN, create
from test_cross_source_support import cold_reopen, register, withdraw
from test_mirror_pending_groups import export_import
from test_minus_without_a_balance import B, C, _read, _row
from test_table_cancellations import round_trip, source, transaction


def _rows(pattern):
    return list(csv.reader(io.StringIO(create(pattern, False)[0].decode("utf-8-sig"))))


def _statement(rows):
    stream = io.StringIO()
    csv.writer(stream).writerows(rows)
    return stream.getvalue().encode("utf-8-sig")


def _summary(client, database, cid):
    account_identity.ensure_all()
    assert account_identity.wait_idle(120) and account_identity.unread(int(cid)) is None
    stats = client.get(f"/api/v1/cases/{cid}/stats").raise_for_status().json()
    payments = database.q_raw("""select payer_account, payee_account, amount from effective_flows
                                  where case_id=? order by amount,payer_account,payee_account""", [cid])
    return stats["flows"], stats["certainty"], payments


@pytest.mark.parametrize("when", ["2031-07-12 16:09:00", "2031-07-13 08:00:00"])
def test_another_section_accounts_for_the_entire_drop(client, database, make_case, when):
    cid = make_case("Synthetic intervening payment")
    # C's payment consumes the only outstanding debit. Returning a payment
    # in B's section to the books as well would overstate the expense.
    other = [when, OWN, "0000SYNC", "17.23", "出", "82.77", "CNY", "X-440991", "支付", "成功"]
    raw = _statement([*_rows("copy"), HEADER, other])
    uploaded = register(client, cid, ("two-regions.csv", raw))
    current = _summary(client, database, cid)
    count, parts, rows = current
    assert count == 3
    assert parts["confirmed"]["amount_totals"] == [{"currency": "CNY", "count": 3, "amount": "22.23"}]
    assert sum(row["amount"] * (-1 if row["payer_account"] == OWN else 1) for row in rows) == Decimal("-18.23")
    assert [row["payee_account"] for row in rows if row["amount"] == Decimal("17.23")] == ["0000SYNC"]
    cold_reopen(database)
    assert _summary(client, database, cid) == current
    _, restored = export_import(client, cid)
    assert _summary(client, database, restored) == current
    assert withdraw(client, cid, uploaded) == 200
    assert _summary(client, database, cid)[0] == 0
    assert _summary(client, database, restored) == current


@pytest.mark.parametrize("pattern", ["copy", "offset"])
def test_repeated_complete_section_or_conflicting_closings(client, database, make_case, pattern):
    # Both copies show the same two movements and the same closing operation.
    # A different closing balance leaves the extra debit in doubt.
    second = _rows(pattern)
    if pattern == "offset":
        second[2:6] = [second[3], second[2], second[5], second[4]]
    packet = _statement([*_rows("copy"), *second])
    cid = make_case("Synthetic repeated full section")
    register(client, cid, ("two-closures.csv", packet))
    initial = _summary(client, database, cid)
    count, parts, _ = initial
    if pattern == "copy":
        assert count == 3 and not parts["open"]["cnt"]
        assert parts["confirmed"]["amount_totals"] == [{"currency": "CNY", "amount": "22.23", "count": 3}]
    else:
        assert parts["open"]["cnt"] >= 1
        disputed = database.q_raw("""select f.amount from import_records r
            join flow_sources s on s.case_id=r.case_id and s.source_id=r.source_id and s.source_row=r.record_no
            join flows f on f.id=s.flow_id and f.case_id=r.case_id
            where r.case_id=? and json_extract_string(r.details_json,'$.reversal_note')=?
             and json_extract_string(json_extract_string(r.details_json,'$.amount_sign_question'),'$.field')='status'""",
            [cid, return_interval.CONFLICT])
        assert [r["amount"] for r in disputed] == [Decimal("17.23")]
        assert Decimal(parts["open"]["amount_totals"][0]["amount"]) >= Decimal("17.23")
    _, restored = export_import(client, cid)
    assert _summary(client, database, restored) == initial


@pytest.mark.parametrize("negative", [False, True])
def test_strict_member_keeps_interval_receipt_through_reparse(monkeypatch, negative):
    rows = [transaction(**{"交易账号": "SYN-LEDGER", "交易时间": entry[0], "收付标志": entry[4],
                            "交易金额": ("-" if negative and entry[8] == "冲正" else "") + entry[3],
                            "摘要说明": entry[8], "交易余额": entry[5], "交易流水号": entry[7]})
            for entry in _rows("copy")[1:]]
    raw, archive = source(rows + round_trip(), path="book.csv")
    recorded = []
    real = table_cancellations.resolve_strict

    def trace(part, payload, reparse, **kwargs):
        observed = part.get(return_interval.PLAN_FLAG)
        repeated = False

        def again(*args, **opts):
            nonlocal repeated
            repeated = True
            return reparse(*args, **opts)

        result = real(part, payload, again, **kwargs)
        if repeated and observed:
            recorded.append(kwargs["record"])
            assert result.get(return_interval.PLAN_FLAG)
        return result

    monkeypatch.setattr(table_cancellations, "resolve_strict", trace)
    plain = imports._standalone_table(raw, suffix=".csv", _amount_sign=True, _structure_reading=True)
    container = table_archive.parse(io.BytesIO(archive), structure_reading=True, amount_sign=True)
    assert False in recorded
    if negative:
        assert True in recorded
    for plan in (plain, container):
        assert table_import.source_readings(plan)[return_interval.RECEIPT_KEY] == return_interval.POLICY


def test_existing_warnings_survive_other_intervals():
    # Give the amount and its sign independently in both directions. An
    # interval about a different party is no answer to a negative amount.
    from itertools import product

    def results(rows):
        return [(n, code, way, info.get("possible_reversal_pair"), info.get("possible_reversal_reason"))
                for n, (code, way, info) in _read(rows).items()]

    for flag, prior, back, amount, when, party in product(
            ("出", "进"), ("出", "进"), ("出", "进"), ("3.00", "20.00"), ("2030-06-03", 3), (B, C)):
        records = [_row(1, B, "20.00", prior), _row(2, C, "7.00", prior), _row(when, B, "-20.00", flag),
                   *[_row(when, party, amount, back, text="冲正")] * 2]
        with return_interval.reading(False):
            historical = results(records)
        assert results(records) == historical
