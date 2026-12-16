"""One reading of an explicit-offset time is one payment whatever carries the two files.

Review of main 99d0198, item 4. Two CSV files of one row each: the same
payer, payee and CNY 100, payment number ``SYN-100`` and row ordinal 1, the
time written ``2026-11-28T09:33:21+08:00`` in one and with a space in the
other. Uploaded one by one they were one payment with two original records;
in one ZIP of two members the write check rejected the duplicate link and
rolled the batch back (import_integrity_failed).

Ruling (coordinator): the write check and the package check accept the same
T/space respelling for a duplicate link of an archive or folder member as for
an ordinary table. Wall clock, instant and offset still agree field by field,
an imported link still agrees letter for letter and the own account and name
are compared as before. Every carrier then reads 1 payment of 100.00.

Expected values are worked by hand from the rows below.
"""
import datetime as dt
import io
import zipfile

import pytest

from test_identity_dedup_p0 import PAYMENT_HEAD, _commit, _flows, _send, _sources, _table
from test_mirror_pending_groups import export_import

HEAD = [*PAYMENT_HEAD, "支付唯一编号", "行号"]
T_TIME = "2026-11-28T09:33:21+08:00"
SPACED_TIME = "2026-11-28 09:33:21+08:00"
FILES = {"t.csv": T_TIME, "spaced.csv": SPACED_TIME}
ORDERS = [("t.csv", "spaced.csv"), ("spaced.csv", "t.csv")]
ORDER_IDS = ["t-first", "space-first"]


def _file(moment):
    return _table([HEAD, [moment, "SYN-PAY-A", "SYN-PAY-B", "100.00", "CNY", "SYN-100", "1"]], "csv")


def _zip(members):
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as archive:
        for name, blob in members:
            archive.writestr(name, blob)
    return out.getvalue()


def _separately(client, case_id, order):
    views = [_send(client, case_id, name, _file(FILES[name])) for name in order]
    return [(view, _commit(client, case_id, view)) for view in views]


def _zipped(client, case_id, order):
    view = _send(client, case_id, "pair.zip", _zip([(name, _file(FILES[name])) for name in order]))
    return [(view, _commit(client, case_id, view))]


def _directory(client, case_id, order):
    response = client.post(f"/api/v1/cases/{case_id}/imports/directory/preview",
                           files=[("files", (name, _file(FILES[name]), "text/csv")) for name in order])
    assert response.status_code == 200, response.text
    view = response.json()
    return [(view, _commit(client, case_id, view))]


CARRIERS = [pytest.param(_separately, id="separate"), pytest.param(_zipped, id="zip"),
            pytest.param(_directory, id="directory")]


def _paid(client, case_id):
    """(payments, CNY total, flow amounts, original records per flow) from statistics and sources."""
    stats = client.get(f"/api/v1/cases/{case_id}/stats")
    assert stats.status_code == 200, stats.text
    funds = stats.json()["funds"]
    totals = {(total["currency"], total["upper"]) for total in funds["totals"]}
    items = _flows(client, case_id)
    records = sorted(len(_sources(client, case_id, item["id"])) for item in items)
    return funds["count"]["upper"], totals, [item["amount"] for item in items], records


ONE_PAYMENT = (1, {("CNY", "100.00")}, ["100.00"], [2])


@pytest.mark.parametrize("order", ORDERS, ids=ORDER_IDS)
@pytest.mark.parametrize("carrier", CARRIERS)
def test_two_files_writing_one_time_with_t_or_a_space_are_one_payment_in_every_carrier(client, make_case, carrier, order):
    case_id = make_case()
    receipts = carrier(client, case_id, order)
    # _commit asserts stage "done": no import_integrity_failed, nothing rolled back.
    assert [sum(result[field] for _, result in receipts) for field in ("ok", "rows_dup")] == [1, 1]
    assert _paid(client, case_id) == ONE_PAYMENT


@pytest.mark.parametrize("order", ORDERS, ids=ORDER_IDS)
@pytest.mark.parametrize("carrier", CARRIERS)
def test_the_respelled_duplicate_of_every_carrier_survives_a_case_package_round_trip(client, make_case, carrier, order):
    case_id = make_case()
    carrier(client, case_id, order)
    [before] = _flows(client, case_id)
    _, restored = export_import(client, case_id)
    assert _paid(client, restored) == ONE_PAYMENT
    [after] = _flows(client, restored)
    # The flow keeps the spelling of the row that wrote it.
    assert after["trade_time"] == before["trade_time"] in (T_TIME, SPACED_TIME)


@pytest.mark.parametrize("moments", [(T_TIME, SPACED_TIME), (SPACED_TIME, T_TIME)], ids=ORDER_IDS)
def test_bank_detail_members_respelled_in_one_zip_are_one_payment_and_restore(client, make_case, moments):
    from test_folder_evidence import table, transaction
    case_id = make_case()
    members = [(f"SYN-R{number}/SYN交易明细信息.csv",
                table("transaction", [transaction(**{"交易时间": moment, "交易金额": "100.00"})]))
               for number, moment in enumerate(moments)]
    result = _commit(client, case_id, _send(client, case_id, "bank.zip", _zip(members)))
    assert (result["ok"], result["rows_dup"]) == (1, 1)
    assert _paid(client, case_id) == ONE_PAYMENT
    _, restored = export_import(client, case_id)
    assert _paid(client, restored) == ONE_PAYMENT


def _reading(row, text):
    """``row`` as the time text ``text`` states it, wall clock, instant and offset alike."""
    from app import transaction_time
    from app.table_time_formats import source_time_value
    evidence = source_time_value(text)
    return {**row, "trade_time_original": text, "trade_time_offset": evidence["offset"],
            "trade_time": transaction_time.parsed(evidence["wall_clock"]),
            "trade_time_utc": dt.datetime.fromisoformat(evidence["utc"].removesuffix("Z"))}


@pytest.mark.parametrize("change,accepted", [
    (None, True),
    # Only the date/clock separator of the duplicate row (the uploaded case): the ruling.
    ({2: SPACED_TIME}, True),
    # Another offset at the same wall clock is another instant.
    ({2: "2026-11-28 09:33:21+09:00"}, False),
    # The same instant at another wall clock and offset.
    ({2: "2026-11-28 10:33:21+09:00"}, False),
    # The row that wrote the flow keeps its text letter for letter.
    ({1: SPACED_TIME}, False),
    # The own account of an archive link is compared as before.
    ({2: ("self_account", "SYN-PAY-A")}, False),
    ({2: ("self_name", "SYN owner")}, False),
], ids=["as-written", "duplicate-respelled", "other-offset", "same-instant-other-clock", "imported-respelled", "own-account", "own-name"])
def test_the_write_check_accepts_only_the_separator_of_a_duplicate_member_link(client, database, make_case, change, accepted):
    from app import import_validation
    case_id = make_case()
    [(view, result)] = _zipped(client, case_id, ORDERS[0])
    assert (result["ok"], result["rows_dup"]) == (1, 1)
    source_id, fields = view["import_id"], import_validation._STORED_FIELDS
    stored = database.q_raw(f"""
        select s.source_row,s.disposition,{','.join('f.' + name for name in fields)}
        from flow_sources s join flows f on f.case_id=s.case_id and f.id=s.flow_id
        where s.case_id=? and s.source_id=? order by s.source_row""", [case_id, source_id])
    assert [(row["source_row"], row["disposition"], row["trade_time_original"]) for row in stored] == [
        (1, "imported", T_TIME), (2, "duplicate", T_TIME)]
    rows = {row["source_row"]: {name: row[name] for name in fields} for row in stored}
    for position, value in (change or {}).items():
        rows[position] = {**rows[position], value[0]: value[1]} if isinstance(value, tuple) else _reading(rows[position], value)
    manifest = {position: import_validation._facts(row) for position, row in rows.items()}
    profile = database.q_raw("select parser_version from import_sources where case_id=? and source_id=?",
                             [case_id, source_id])[0]["parser_version"]
    if accepted:
        import_validation.verify_table_write(case_id, source_id, profile, manifest)
    else:
        with pytest.raises(import_validation.IntegrityError, match="stored facts disagree"):
            import_validation.verify_table_write(case_id, source_id, profile, manifest)
