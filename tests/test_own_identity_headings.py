"""F78 (table-structure-reading-v6): further own identity headings.

The user's ruling of 2026-12-16: an own account or an own card column names
the statement's owner under any of these exact headings, and either one is
enough. Headings naming the counterparty are never the owner. Earlier readings
replay without them. All data is synthetic.
"""
import pytest

from app import table_structure_reading
from test_automatic_table_import import preview
from test_feedback_import_api import complete

TAIL = ["交易时间", "对方户名", "收付标志", "交易金额", "币种", "余额"]
ROWS = [["2024-01-05 09:00:00", "李四", "收", "100.00", "CNY", "1100.00"],
        ["2024-01-06 09:00:00", "王五", "付", "20.00", "CNY", "1080.00"]]


def lines(*rows):
    return ("\n".join(",".join(row) for row in rows) + "\n").encode()


def table(heading, value="6222000011112222"):
    return lines([heading, *TAIL], *([value, *row] for row in ROWS))


def own(view):
    return {(item["field"], item["column_index"]) for item in view["table_summary"]["mapping_evidence"]
            if item["field"] in ("self_account", "self_card")}


@pytest.mark.parametrize("heading,field", [
    ("调单账号", "self_account"), ("本人账号", "self_account"), ("主端账号", "self_account"),
    ("客户帐号", "self_account"), ("公司账号", "self_account"),
    ("交易账卡号", "self_account"), ("账/卡号", "self_account"), ("查询涉及账（卡）号", "self_account"),
    ("已调单卡号", "self_card"), ("主端卡号", "self_card"), ("本人卡号", "self_card")])
def test_an_own_identity_heading_names_the_owner(client, make_case, heading, field):
    view = preview(client, make_case(heading), table(heading))
    assert own(view) == {(field, "1")} or own(view) == {(field, 1)}, own(view)
    assert view["table_summary"]["reason_counts"] == {"transaction_valid": 2}


@pytest.mark.parametrize("heading", ["对方调单账号", "对端账号", "对手卡号", "对方本人账号", "对方账/卡号",
                                     "交易对方账卡号"])
def test_a_counterparty_heading_never_names_the_owner(client, make_case, heading):
    view = preview(client, make_case(heading), table(heading))
    assert not own(view)
    assert view["table_summary"]["accepted"] == 0


def test_a_card_column_alone_posts_each_row_for_its_owner(client, make_case):
    case = make_case()
    view = preview(client, case, table("已调单卡号"))
    assert complete(client, case, view)["stage"] == "done"
    flows = client.get(f"/api/v1/cases/{case}/flows?granularity=observations").json()["items"]
    assert sorted(row["amount"] for row in flows) == ["100.00", "20.00"]


def test_a_query_account_beside_a_query_card_is_one_owner(client, make_case):
    content = lines(["查询账号", "查询卡号", *TAIL],
                    *(["SYN-ACCT-01", "6222000011112222", *row] for row in ROWS))
    view = preview(client, make_case(), content)
    assert {field for field, _ in own(view)} == {"self_account", "self_card"}
    assert view["table_summary"]["reason_counts"] == {"transaction_valid": 2}


def test_merchant_fields_beside_a_counterparty_account_do_not_block_a_query_account(client, make_case):
    content = lines(["查询账号", *TAIL, "对方账号", "商户名称"],
                    *(["SYN-ACCT-01", *row, "SYN-B", ""] for row in ROWS))
    view = preview(client, make_case(), content)
    assert {field for field, _ in own(view)} == {"self_account"}
    assert view["table_summary"]["reason_counts"] == {"transaction_valid": 2}


def test_a_bound_card_statement_keeps_the_payment_guard(client, make_case):
    content = lines(["查询卡号", "支付账号", *TAIL, "商户名称"],
                    *(["6222000011112222", "SYN-PAY-01", *row, "某商户"] for row in ROWS))
    view = preview(client, make_case(), content)
    assert ("self_card", 1) not in own(view) and ("self_card", "1") not in own(view)


def test_without_any_own_column_the_table_is_not_posted(client, make_case):
    view = preview(client, make_case(), lines(TAIL, *ROWS))
    assert not own(view) and view["table_summary"]["accepted"] == 0


def test_an_earlier_reading_replays_without_the_new_headings():
    for version in (2, 3, 4, 5):
        with table_structure_reading.reading(version):
            assert not table_structure_reading.own_identity_headings()
    with table_structure_reading.reading(True):
        assert table_structure_reading.own_identity_headings()
    assert table_structure_reading.POLICIES[-1] == "table-structure-reading-v6"
    assert table_structure_reading.session_reading(5) == 5
    assert table_structure_reading.session_reading(6) is True
