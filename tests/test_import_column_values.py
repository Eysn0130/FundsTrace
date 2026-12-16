"""Whole-column statistics for the 2+1 import line (I1, services.import_column_values).

Synthetic tables only; every expected count is read by hand from the rows
written here. Identity values never appear in the answer (advisor review H4).
"""
from decimal import Decimal
import io
import json
import zipfile

import pytest

from app import balance_chain, db
from app.services import import_column_values as columns
from app.services.cases import ServiceError
from test_automatic_table_import import preview
from test_table_structure_reading import lines, workbook_bytes

HEAD = ["交易时间", "本方账号", "查询账号", "对方账号", "收付标志", "交易金额", "币种", "余额"]


def table(count=300):
    rows, balance = [], Decimal("1000.00")
    for number in range(count):
        amount = Decimal(1 + number % 7)
        incoming = number % 3 != 0
        balance = balance + amount if incoming else balance - amount
        own = "6222000011110001" if number % 2 == 0 else "6222000011110002"
        rows.append([f"2024-02-{1 + number // 1440:02d} {number // 60 % 24:02d}:{number % 60:02d}:00",
                     own if number != 5 else "", own if number != 7 else "6222000099990000",
                     f"62220000222{number:05d}", "收" if incoming else "付", f"{amount}.00", "CNY", str(balance)])
    return rows


def revision(view):
    ready = view.get("ready_evidence") or view.get("layout_review")
    if ready:
        return ready["revision"]
    [stored] = db.q_raw("select request_json from import_sessions where import_id=?", [view["import_id"]])
    return json.loads(stored["request_json"])["_ready_evidence_v1"]["revision"]


def by_column(answer):
    return {item["heading"]: item for item in answer["columns"]}


def test_counts_kinds_and_vocabulary_without_identity_values():
    headings = {1: "收付标志", 2: "本方账号", 3: "查询账号"}
    rows = [(2, {1: ("text", "收"), 2: ("text", "6222000011110001"), 3: ("text", "6222000011110001")}),
            (3, {1: ("text", "付"), 2: ("text", ""), 3: ("text", "6222 0000 1111 0001")}),
            (4, {1: ("text", "收"), 2: ("number", "6222000011110002"), 3: ("text", "6222000011119999")})]
    result, seen = columns.profile_rows(headings, rows, compare_with=[3], decided={1: "direction", 2: "self_account"})
    assert seen == {"first_row": 2, "last_row": 4, "scanned_rows": 3}
    direction, own, query = result
    assert direction["enum"] == {"bounded": True, "distinct": 2, "values": [
        {"value": "收", "count": 2, "first_row": 2}, {"value": "付", "count": 1, "first_row": 3}]}
    assert (own["nonempty"], own["blank"], own["digits_only"], own["kinds"]) == (2, 1, 2, {"number": 1, "text": 2})
    assert own["enum"] == {"bounded": True, "distinct": 2, "ordinal_counts": [1, 1]}
    assert "6222" not in json.dumps(result, ensure_ascii=False)
    [same] = own["same_as"]
    assert same == {"column": 3, "both_present": 2, "equal_text": 1, "equal_key": 1, "different": 1,
                    "first_difference": 4, "only_this": 0, "only_other": 1}


def test_an_enumeration_beyond_its_limit_is_not_bounded():
    rows = [(number, {1: ("text", f"类{number}")}) for number in range(2, 40)]
    [item], _seen = columns.profile_rows({1: "交易类型"}, rows, enum_limit=8, decided={1: "channel"})
    assert item["enum"] == {"bounded": False} and item["nonempty"] == 38


def test_only_whitelisted_fields_show_values():
    rows = [(2, {1: ("text", "转账"), 2: ("text", "工资")}), (3, {1: ("text", "转账"), 2: ("text", "房租")})]
    channel, summary = columns.profile_rows({1: "交易方式", 2: "摘要"}, rows, decided={1: "channel", 2: "summary"})[0]
    assert channel["enum"]["values"][0] == {"value": "转账", "count": 2, "first_row": 2}
    assert summary["enum"] == {"bounded": True, "distinct": 2, "ordinal_counts": [1, 1]}


def test_grouping_by_a_column_that_breaks_one_running_balance_lowers_its_rate():
    facts, balance, groups = [], Decimal("100.00"), {2: {}}
    for number in range(2, 26):
        balance += Decimal(5)
        facts.append((number, "CNY", balance_chain.Entry(balance, (Decimal(5),))))
        groups[2][number] = "A" if number % 2 else "B"
    whole, grouped = columns.group_balance_rates(facts, groups)
    assert whole["eligible_rows"] == 24 and Decimal(whole["whole_rate"]) > Decimal("0.9")
    assert grouped[2]["groups"] == 2 and Decimal(grouped[2]["rate"]) < Decimal("0.5")


@pytest.mark.parametrize("carrier", ["csv", "zip", "xlsx"])
def test_a_whole_region_beyond_the_layout_limit_is_profiled(client, make_case, carrier):
    rows = table()
    payload = lines(HEAD, *rows)
    member = "table.csv"
    if carrier == "zip":
        stream = io.BytesIO()
        with zipfile.ZipFile(stream, "w") as archive:
            archive.writestr("ledger.csv", payload)
        upload, member = ("ledger.zip", stream.getvalue()), "ledger.csv"
    elif carrier == "xlsx":
        upload = ("ledger.xlsx", workbook_bytes([("明细", [HEAD, *rows])]))
    else:
        upload = ("ledger.csv", payload)
    case = make_case()
    view = preview(client, case, upload[1], upload[0])
    [document] = view["table_summary"]["documents"]
    answer = columns.column_profile(case, view["import_id"], revision=revision(view),
                                    member_path=document["member_path"], header_row=document["header_rows"][0],
                                    compare_with=[2, 3], balance_group_columns=[2, 3])
    assert answer["coverage"]["complete"] and answer["coverage"]["scanned_rows"] == 300
    assert answer["binding"]["region_last_row"] == 301 and answer["binding"]["source_sha256"]
    found = by_column(answer)
    own, query = found["本方账号"], found["查询账号"]
    assert (own["nonempty"], own["digits_only"]) == (299, 299)
    assert own["enum"] == {"bounded": True, "distinct": 2, "ordinal_counts": [150, 149]}
    [same] = [item for item in own["same_as"] if item["column"] == 3]
    assert (same["both_present"], same["different"], same["first_difference"]) == (299, 1, 9)
    assert found["收付标志"]["enum"]["values"][0]["value"] == "付"
    assert answer["balance"]["eligible_rows"] == 300 and Decimal(answer["balance"]["whole_rate"]) > Decimal("0.9")
    assert Decimal(own["balance_grouped"]["rate"]) < Decimal("0.5")
    assert "62220000" not in json.dumps(answer, ensure_ascii=False)
    # Without a grouping the region the ready preview lists is read without parsing again.
    plain = columns.column_profile(case, view["import_id"], revision=revision(view),
                                   member_path=document["member_path"], header_row=document["header_rows"][0])
    assert plain["coverage"]["scanned_rows"] == 300 and plain["balance"] is None
    assert by_column(plain)["本方账号"]["enum"] == own["enum"]


def test_a_changed_preview_is_refused(client, make_case):
    case = make_case()
    view = preview(client, case, lines(HEAD, *table(30)), "ledger.csv")
    [document] = view["table_summary"]["documents"]
    with pytest.raises(ServiceError) as raised:
        columns.column_profile(case, view["import_id"], revision="0" * 32, member_path=document["member_path"],
                               header_row=document["header_rows"][0])
    assert raised.value.status == 409
