"""A workbook copy of the 37-column uniform feedback keeps its reference roles.

The uniform feedback CSV names its two trailing empty columns "Unnamed: 35/36".
The same export saved as a workbook leaves those two header cells empty. With
the 35 business labels unchanged and both trailing cells empty on every row,
it is the same closed family: the transaction number and the independent
voucher keep separate roles instead of conflicting.
"""
import pytest
from openpyxl import Workbook
import io

from test_cross_source_support import (CSV_HEADERS, HEADERS, base_rows, csv_carrier, funds, posting, register,
                                       supports, withdraw)


def padded_workbook(rows, *, trailing=("", ""), trailing_values=None):
    book = Workbook()
    sheet = book.active
    sheet.append([*HEADERS, *trailing])
    for n, row in enumerate(rows):
        extra = (trailing_values or {}).get(n, ("",) * len(trailing))
        sheet.append([*(row.get(column, "") for column in HEADERS), *extra])
    stream = io.BytesIO()
    book.save(stream)
    return "padded.xlsx", stream.getvalue()


def variants():
    rows = base_rows()
    rows[0].update({"凭证号": "VOUCHER-2"})                       # serial and voucher differ
    rows[1].update({"凭证号": "PUBLIC-3"})                        # serial and voucher equal
    rows[2].update({"交易流水号": "", "凭证号": "VOUCHER-4"})      # voucher only
    rows[3].update({"传票号": "SLIP-5", "日志号": "LOG-5"})        # slip and log never become the number
    return rows


def stored(database, cid):
    return {row["trade_no"] for row in database.q_raw("select trade_no from flows where case_id=?", [cid])}


def outcome(source):
    return {n: (row["disposition"], row.get("reason_code")) for n, row in sorted(source["rows"].items())}


def test_padded_workbook_parses_exactly_like_the_uniform_csv(client, database, make_case):
    left, right = make_case("Synthetic CSV"), make_case("Synthetic workbook")
    csv_source = register(client, left, csv_carrier(variants()))
    book_source = register(client, right, padded_workbook(variants()))
    assert book_source["profile"] == csv_source["profile"]
    assert outcome(book_source) == outcome(csv_source)
    assert stored(database, right) == stored(database, left)
    assert funds(client, left) == funds(client, right)
    assert "PUBLIC-2" in stored(database, right) and "VOUCHER-2" not in stored(database, right)
    assert not stored(database, right) & {"SLIP-5", "LOG-5"}


def test_padded_workbook_independently_supports_the_csv_observation(client, make_case):
    cid = make_case("Synthetic two carriers with vouchers")
    first = register(client, cid, csv_carrier(variants()))
    second = register(client, cid, padded_workbook(variants()))
    ids = [first["rows"][n]["flow_id"] for n in (2, 3, 4, 5) if first["rows"][n]["flow_id"]]
    linked = [n for n in (2, 3, 4, 5) if second["rows"][n]["flow_id"] and second["rows"][n]["flow_id"] == first["rows"][n]["flow_id"]]
    assert 2 in linked                                     # the serial/voucher row now has a second source
    observations = funds(client, cid)
    assert withdraw(client, cid, first) == 200
    assert supports(client, cid, first["rows"][2]["flow_id"]) == 1
    assert funds(client, cid)[0] == len(linked) + sum(
        1 for n in (2, 3, 4, 5) if second["rows"][n]["disposition"] == "imported")
    assert observations[0] == len(ids) + sum(1 for n in (2, 3, 4, 5) if second["rows"][n]["disposition"] == "imported")


@pytest.mark.parametrize("trailing", [("附注", ""), ("", "Unnamed: 36"), ("备用", "备用2")])
def test_named_trailing_header_is_not_the_closed_family(client, make_case, trailing):
    cid = make_case("Synthetic named trailing header")
    source = register(client, cid, padded_workbook(variants(), trailing=trailing))
    assert source["profile"] == "funds-trace-table-v69"
    assert source["rows"][2]["reason_code"] == "conflicting_field"


def test_short_or_long_padding_is_not_the_closed_family(client, make_case):
    for width, (name, blob) in enumerate((padded_workbook(variants(), trailing=("",)),
                                          padded_workbook(variants(), trailing=("", "", "")))):
        cid = make_case(f"Synthetic padding width {width}")
        source = register(client, cid, (name, blob))
        assert source["profile"] == "funds-trace-table-v69"
        assert source["rows"][2]["reason_code"] == "conflicting_field"


def test_a_value_in_a_trailing_cell_keeps_that_row_out(client, make_case):
    cid = make_case("Synthetic trailing value")
    source = register(client, cid, padded_workbook(variants(), trailing_values={0: ("", "备注外溢")}))
    assert source["rows"][2]["disposition"] != "imported"
    assert source["rows"][3]["disposition"] == "imported"
