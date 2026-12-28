"""A preview just made is never refused as an old one, and one file reads the same each time.

All data is synthetic.
"""
import pytest

from app import table_import, table_mapping
from test_automatic_table_import import preview
from test_cut_tails_and_twin_headings import (A_HEAD, A_ROWS, C_HEAD, C_ROWS, CARD, D_HEAD, D_ROWS, E_HEAD, E_ROWS, MONEY, booked, tsv)

BANK_HEAD = ("序号 公司账号 子账户序号 交易时间 交易流水 开户机构名称 摘要 交易机构代码 交易机构 借贷标志 现金标志 交易码 交易金额 当前余额 "
             "交易对方账号 交易对方户名 交易对方行名 操作员 复核员 授权员 交易附言 交易信息").split()


def bank_row(number, day, flag, amount, balance, party=("", "", "")):
    return [str(number), CARD, "0001", f"{day} 10:11:12", str(number), "合成支行", "转账", "0101", "合成支行", flag, "转账", "T01",
            amount, balance, *party, "T01", "", "", "", "往来"]


PARTY = ("20010000000000000026", "合成甲", "合成银行")
BANK_ROWS = [bank_row(1, "2024-01-03", "贷", "1200.00", "1200.00", PARTY), bank_row(2, "2024-01-04", "借", "300.50", "899.50"),
             bank_row(3, "2024-01-05", "贷", "100.50", "1000.00", PARTY), bank_row(4, "2024-01-06", "借", "45.00", "955.00")]
# A second heading of the same kind: neither is chosen.
TWO_BANKS = [*BANK_HEAD[:-1], "对手行名"]
SHAPES = {"bank name": (BANK_HEAD, BANK_ROWS), "two bank names": (TWO_BANKS, BANK_ROWS),
          "no party": (BANK_HEAD, [row[:14] + ["", "", ""] + row[17:] for row in BANK_ROWS]),
          "own heading": (A_HEAD, A_ROWS), "two counterparties": (C_HEAD, C_ROWS), "coded flags": (D_HEAD, D_ROWS),
          "two times": (E_HEAD, E_ROWS)}


def read(content, suffix=".tsv"):
    return table_import.parse(content, suffix=suffix, _auto_event_profile=True, _retain_physical_csv=True, _ordinary_source_posting=True,
                              _reported_bank_name_roles=True, _structure_reading=True, _amount_sign=True)


@pytest.mark.parametrize("shape", SHAPES)
def test_one_file_reads_the_same_twice(shape):
    head, rows = SHAPES[shape]
    first, second = (read(tsv(head, *rows)) for _ in range(2))
    assert first["rows"]
    for part in ("mode", "mapping", "columns", "documents", "mapping_evidence", "rows", "records"):
        assert first[part] == second[part]


@pytest.mark.parametrize("shape", SHAPES)
def test_a_preview_just_made_is_committed(client, make_case, shape):
    head, rows = SHAPES[shape]
    case = make_case(f"合成即刻提交 {shape}")
    view = preview(client, case, tsv(head, *rows), "合成.tsv")
    assert not view["table_summary"]["unresolved_examples"]
    assert len(booked(client, case, view)) == len(rows)


@pytest.mark.parametrize("shape", ["bank name", "two bank names"])
def test_a_repeated_preview_is_committed(client, make_case, shape):
    head, rows = SHAPES[shape]
    case = make_case(f"合成重新预览 {shape}")
    view = preview(client, case, tsv(head, *rows), "合成.tsv")
    again = client.post(f"/api/v1/cases/{case}/imports/{view['import_id']}/preview", json={
        "mode": view["mode"], "mapping": view["mapping"], "ready_revision": view["ready_evidence"]["revision"]})
    assert again.status_code < 300, again.text
    assert set(booked(client, case, again.json())) == MONEY


@pytest.mark.parametrize("heading", ["交易对方行名", "交易对手行名", "对手行名", "对手方银行名称", "交易对方银行"])
def test_the_bank_a_heading_gives_the_counterparty_is_read(heading):
    assert table_mapping.reported_counter_bank_name_header(heading)
    head = [heading if name == "交易对方行名" else name for name in BANK_HEAD]
    plan = read(tsv(head, *BANK_ROWS))
    assert plan["mapping"]["counter_bank_name"] == heading
    assert [row["amount"] for row in plan["rows"]] == [row["amount"] for row in read(tsv(BANK_HEAD, *BANK_ROWS))["rows"]]


def test_an_opening_bank_column_keeps_its_place():
    head = [*BANK_HEAD[:-1], "交易对方开户行"]
    plan = read(tsv(head, *BANK_ROWS))
    assert plan["mapping"]["counter_bank"] == "交易对方开户行" and "counter_bank_name" not in plan["mapping"]
