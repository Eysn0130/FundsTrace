"""F79 (table-structure-reading-v7): a split heading with a suffix of its own side. Synthetic data."""
import pytest

from app import table_structure_reading
from test_automatic_table_import import preview


def lines(*rows):
    return ("\n".join(",".join(row) for row in rows) + "\n").encode()


def table(expense, income):
    head = ["交易日期", "账号", "户名", expense, income, "余额"]
    rows = [["2024-01-05", "6222000011112223", "张三", "0", "100.00", "1100.00"],
            ["2024-01-06", "6222000011112223", "张三", "20.00", "0", "1080.00"]]
    return lines(head, *rows)


@pytest.mark.parametrize("expense,income", [("借方发生额_取", "贷方发生额_存"), ("支出金额-支", "收入金额-收"),
                                            ("借方金额取", "贷方金额存")])
def test_a_suffix_of_the_same_side_reads_the_split_pair(client, make_case, expense, income):
    view = preview(client, make_case(expense), table(expense, income))
    assert view["mapping"].get("expense_amt") == expense and view["mapping"].get("income_amt") == income
    assert view["table_summary"]["reason_counts"] == {"transaction_valid": 2}


@pytest.mark.parametrize("expense,income", [("借方发生额_存", "贷方发生额_取"), ("借方发生额_取", "贷方发生额_取")])
def test_a_suffix_of_the_other_side_is_left_to_the_user(client, make_case, expense, income):
    view = preview(client, make_case(expense + income), table(expense, income))
    assert view["table_summary"]["accepted"] == 0


@pytest.mark.parametrize("expense,income", [("借方发生额_现", "贷方发生额_转"), ("发生额_取", "发生额_存")])
def test_an_unlisted_suffix_or_stem_reads_nothing(client, make_case, expense, income):
    view = preview(client, make_case(expense + income), table(expense, income))
    assert view["table_summary"]["accepted"] == 0


def test_an_earlier_reading_replays_without_the_suffixes():
    for version in (2, 3, 4, 5, 6):
        with table_structure_reading.reading(version):
            assert not table_structure_reading.split_suffixes()
    with table_structure_reading.reading(6):
        assert table_structure_reading.own_identity_headings()
    with table_structure_reading.reading(True):
        assert table_structure_reading.split_suffixes() and table_structure_reading.own_identity_headings()
    assert table_structure_reading.POLICIES[-1] == "table-structure-reading-v7"
