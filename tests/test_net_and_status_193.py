"""An inferred amount needs three distinct sums and a signed chain in every book."""
from collections import Counter
from decimal import Decimal
import io

import openpyxl
import pytest

from app import account_identity, table_import, table_structure_reading, table_unseen_headings
from test_automatic_table_import import preview
from test_cross_source_support import cold_reopen, withdraw
from test_folder_evidence import complete
from test_statements_of_unseen_banks import workbook
from test_table_currency_region_lifecycle import receipt


A, B, OTHER = "680000000001001", "680000000001002", "680000000002001"
HEAD = ("本方账号", "币种", "交易时间", "收付标志", "合计数", "通道费", "甲", "账面余额", "对方账号")
# Source strings and independent signed cents. Balances start at 700.00 and 2100.00 respectively.
FIRST = (
    (A, "CNY", "2026-05-03 09:00:01", "收", "35.10", "0.09", "35.01", "735.01", OTHER),
    (A, "CNY", "2026-05-03 09:01:02", "付", "20.00", "0.00", "20.00", "715.01", OTHER),
    (A, "CNY", "2026-05-04 10:01:02", "收", "60.11", "0.10", "60.01", "775.02", OTHER),
)
SECOND = (
    (B, "USD", "2026-05-03 09:00:01", "付", "9.99", "0.01", "9.98", "2090.02", OTHER),
    (B, "USD", "2026-05-03 09:01:02", "收", "1.02", "0.01", "1.01", "2091.03", OTHER),
    (B, "USD", "2026-05-04 10:01:02", "付", "40.00", "0.00", "40.00", "2051.03", OTHER),
)
FIRST_CENTS = (3501, -2000, 6001)
SECOND_CENTS = (-998, 101, -4000)


def sheets(*tables):
    book = openpyxl.Workbook()
    book.remove(book.active)
    for name, lines in tables:
        sheet = book.create_sheet(name)
        for line in lines:
            sheet.append(list(line))
    out = io.BytesIO()
    book.save(out)
    return out.getvalue()


def replace(row, **columns):
    assert set(columns) <= set(HEAD)
    return tuple(columns.get(heading, value) for heading, value in zip(HEAD, row, strict=True))


def interleaved(left, right):
    return [row for pair in zip(left, right, strict=True) for row in pair]


def read(raw, version=True):
    return table_import.parse(raw, suffix=".xlsx", _structure_reading=version, _amount_sign=True,
                              _source_name="synthetic.xlsx")


def net_columns(plan):
    return [(entry["column_index"], entry["basis"]) for entry in plan["mapping_evidence"]
            if entry["field"] == "amount"]


def postings(rows):
    """Account, currency and signed cents. Refuse even an extra offsetting pair."""
    result = []
    for row in rows:
        value = Decimal(row["amount"]) * 100
        assert value == int(value) and value > 0
        owner = row["self_account"]
        assert {row["payer_account"], row["payee_account"]} == {owner, OTHER}
        result.append((owner, row["currency"], int(value) if row["payee_account"] == owner else -int(value)))
    return result


def refuse(*rows):
    plan = read(workbook(*rows))
    assert not net_columns(plan) and "amount" not in plan["mapping"]
    assert not plan["rows"]
    assert plan["records"] and all(r["disposition"] != "accepted" for r in plan["records"])


@pytest.mark.parametrize("owner,unit", [(A, "USD"), (B, "CNY"), (B, "USD")])
@pytest.mark.parametrize("reverse", [False, True])
def test_interleaved_signed_steps_and_shuffled_columns(owner, unit, reverse):
    second = [replace(row, 本方账号=owner, 币种=unit) for row in SECOND]
    rows = interleaved(FIRST, second)
    truth = interleaved([(A, "CNY", v) for v in FIRST_CENTS], [(owner, unit, v) for v in SECOND_CENTS])
    if reverse:
        rows.reverse()
        truth.reverse()
    order = (7, 8, 6, 5, 1, 2, 4, 3, 0)
    plan = read(workbook(*([row[i] for i in order] for row in [HEAD, *rows])))
    assert net_columns(plan) == [(3, "gross_less_fee_moves_the_balance")]
    assert postings(plan["rows"]) == truth
    assert [r["source_row"] for r in plan["records"]] == list(range(2, 8))


def test_an_account_above_the_header_and_a_signed_net_are_positive_evidence():
    rows = [FIRST[0], replace(FIRST[1], 甲="-20.00"), FIRST[2]]
    raw = workbook([f"本方账号：{A}"], *[row[1:] for row in [HEAD, *rows]])
    plan = read(raw)
    assert net_columns(plan) == [(6, table_unseen_headings.NET_BASIS)]
    assert postings(plan["rows"]) == [(A, "CNY", v) for v in FIRST_CENTS]
    refuse(*[row[1:] for row in [HEAD, *rows]])


@pytest.mark.parametrize("changes", [
    {"本方账号": B}, {"本方账号": A + "-01"}, {"本方账号": ""}, {"本方账号": "000000"},
    {"币种": "USD"}, {"币种": "ZZZ"}, {"收付标志": "收"}, {"收付标志": "?"},
    {"交易时间": "2026-05-03 08:59:59"}, {"交易时间": "2026-05-05 10:00:00"},
    {"账面余额": "715.02"}, {"账面余额": "715.011"}, {"合计数": "20.01"},
    {"通道费": "0.001"}, {"通道费": "-0.01", "合计数": "19.99"},
])
def test_a_single_unproved_row_cannot_borrow_the_other_rows(changes):
    refuse(HEAD, FIRST[0], replace(FIRST[1], **changes), FIRST[2])


def test_a_whole_chain_in_one_book_cannot_cover_a_broken_or_short_second_chain():
    refuse(HEAD, *FIRST, *SECOND[:2])
    refuse(HEAD, *interleaved(FIRST, [*SECOND[:2], replace(SECOND[2], 账面余额="2051.02")]))
    refuse(HEAD, FIRST[0], replace(FIRST[1], 交易时间="2026-02-30"), *FIRST[1:])
    refuse(HEAD, FIRST[0], FIRST[1][:-1], *FIRST[1:])
    refuse(HEAD, *[replace(row, 本方账号="68****1234") for row in FIRST])
    refuse(HEAD, *[replace(row, 本方账号="6.800001E+17") for row in FIRST])
    refuse(HEAD, *[replace(row, 本方账号="") for row in FIRST])
    refuse(HEAD, *[replace(row, 甲="-35.01") if i == 0 else row for i, row in enumerate(FIRST)])


@pytest.mark.parametrize("column,other", [
    ("甲", "原凭证号"), ("甲", "原凭证号（元）"), ("甲", "交易流水编号"), ("甲", "客户序号"),
    ("甲", "Voucher ID"), ("甲", "OrderNo"), ("甲", "Row Index"), ("甲", "税费金额"),
    ("甲", "MDR Fee"), ("甲", "commissionamount"), ("甲", "利息"), ("甲", "折算汇率"), ("甲", "积存积分"),
    ("合计数", "订单号"), ("合计数", "客户编号"), ("合计数", "凭证号码(元)"),
    ("合计数", "Other Commission"), ("合计数", "手续费"), ("合计数", "本金"),
    ("通道费", "手续费率"), ("通道费", "Tax ID"), ("通道费", "Fee code"),
    ("通道费", "代扣税号"), ("通道费", "费用序号"), ("通道费", "费用(分)"),
    ("甲", "实收(USD)"), ("甲", "甲(分)"), ("甲", "入账日期编号"),
])
def test_ineligible_role_even_if_the_numbers_fit(column, other):
    refuse(replace(HEAD, **{column: other}), *FIRST)


def test_no_double_use_no_ambiguous_net_and_no_unsupported_currency_or_card():
    # Every gross is twice the fee. A page number completes the count of numeric columns.
    gross = ("70.02", "40.00", "120.02")
    fees = [replace(row, 合计数=total, 通道费=row[6], 甲=str(at)) for at, (row, total) in enumerate(zip(FIRST, gross), 1)]
    refuse(replace(HEAD, 甲="页次"), *fees)
    refuse(replace(HEAD, 甲="另一手续费"), *[replace(row, 甲=row[5]) for row in fees])
    refuse([*HEAD, "乙"], *[[*row, row[6]] for row in FIRST])
    refuse([*HEAD, "账户币种"], *[[*row, code] for row, code in zip(FIRST, ("CNY", "USD", "CNY"))])
    refuse([*HEAD, "本方卡号"], *[[*row, card] for row, card in zip(FIRST, (A, B, A))])
    refuse(HEAD, *[replace(row, 通道费="0.00", 合计数=row[6]) for row in FIRST])


def test_two_physical_sums_and_a_matching_fee_are_enough_even_beside_identifiers():
    headers = (*replace(HEAD, 合计数="订单金额", 甲="实际入账金额"), "凭证序号", "流水参考号")
    plan = read(workbook(headers, *[[*row, row[6], row[4]] for row in FIRST]))
    assert postings(plan["rows"]) == [(A, "CNY", v) for v in FIRST_CENTS]
    assert net_columns(plan) == [(7, "gross_less_fee_moves_the_balance")]


def test_replay_retains_the_old_mapping_even_when_the_current_proof_fails():
    raw = workbook(HEAD, FIRST[0], replace(FIRST[1], 币种="USD"), FIRST[2])
    for version in range(28, 34):
        old = read(raw, version)
        assert net_columns(old) == [(7, table_unseen_headings.NET_BASIS)]
        assert postings(old["rows"]) == [(A, "CNY", 3501), (A, "USD", -2000), (A, "CNY", 6001)]
        assert table_import.source_readings(old)["table_structure"] == f"table-structure-reading-v{version}"
    assert not read(raw)["rows"]


def saved_batch(client, database, cid, raw, name, totals, count):
    """Take the import dialog's normal automatic path, then read the receipt and exact input back."""
    view = preview(client, cid, raw, name)
    assert view["automatic"]
    for key, expected in (("currency_totals", totals), ("accepted", count)):
        assert view["table_summary"][key] == expected
    job = complete(client, cid, view, ready=bool(view.get("ready_evidence") or view.get("layout_review")))
    assert job["stage"] == "done", job
    result = job["result"]
    assert result["ok"] == count
    assert result["table_summary"]["currency_totals"] == totals
    assert result["readings"]["table_structure"] == table_structure_reading.POLICY
    assert account_identity.wait_idle(60)
    cold_reopen(database)
    source = view["import_id"]
    assert receipt(client, cid, source) == result
    url = f"/api/v1/cases/{cid}/sources/{source}"
    assert client.get(url + "/file").raise_for_status().content == raw
    return result, client.get(url + "/report").raise_for_status().json()["items"]


def check_books(client, cid, truth, confirmed, opened):
    base = f"/api/v1/cases/{cid}"
    rows = client.get(base + "/flows", params={"granularity": "observations"}).raise_for_status().json()["items"]
    assert Counter(postings(rows)) == Counter(truth)
    stats = client.get(base + "/stats").raise_for_status().json()
    assert stats["flows"] == len(truth)
    assert stats["certainty"]["state"] == "settled", stats
    for name, amounts in (("confirmed", confirmed), ("open", opened)):
        section = stats["certainty"][name]
        assert section["cnt"] == sum(count for count, _ in amounts.values())
        assert section["amount_totals"] == [{"currency": code, "count": count, "amount": total}
                                            for code, (count, total) in sorted(amounts.items())]


def test_proved_and_declined_nets_through_withdrawal(client, database, make_case):
    cid, other_case = make_case("Synthetic ledger"), make_case("Separate synthetic ledger")
    raw = workbook(HEAD, *interleaved(FIRST, SECOND))
    totals = {"CNY": "115.02", "USD": "50.99"}
    truth = [(A, "CNY", v) for v in FIRST_CENTS] + [(B, "USD", v) for v in SECOND_CENTS]
    confirmed = {"CNY": (3, "115.02"), "USD": (3, "50.99")}
    source, report = saved_batch(client, database, cid, raw, "two-books.xlsx", totals, 6)
    assert [(r["source_row"], r["disposition"]) for r in report] == [(n, "imported") for n in range(2, 8)]
    assert len({r["flow_id"] for r in report}) == 6
    assert client.get(f"/api/v1/cases/{other_case}/sources/{source['source_id']}/file").status_code == 404
    check_books(client, cid, truth, confirmed, {})
    # The same numeric coincidence in an unproved statement has no impact on the independent support.
    bad = workbook(HEAD, FIRST[0], replace(FIRST[1], 本方账号=B), FIRST[2])
    held, report = saved_batch(client, database, cid, bad, "different-books.xlsx", {}, 0)
    assert {2, 3, 4} <= {r["source_row"] for r in report if r["disposition"] == "unresolved"}
    assert all(r["flow_id"] is None for r in report)
    check_books(client, cid, truth, confirmed, {})
    assert withdraw(client, cid, held) == 200
    assert account_identity.wait_idle(60)
    cold_reopen(database)
    check_books(client, cid, truth, confirmed, {})
    assert withdraw(client, cid, source) == 200
    assert account_identity.wait_idle(60)
    cold_reopen(database)
    check_books(client, cid, [], {}, {})


@pytest.mark.parametrize("role,bad_names", [
    ("甲", ("IBAN", "单据", "电子回单", "客户资料", "卡尾四位", "下单日", "Stamp", "备付金额（万美元）", "到账数（笔）",
            "净额美元", "实收/分", "净额万元", "净额(万)", "凭单", "卡号（净额）", "结算终端ID", "回单编号末位")),
    ("通道费", ("税前金额", "免税金额", "费后净额", "含手续费金额", "手续费万元", "手续费/分", "Tax invoice",
             "费目", "累计手续费", "未扣手续费", "税点", "手续费USD", "Taxable Amount", "含税价")),
    ("合计数", ("IBAN", "电子回单", "客户资料", "原结算金额(美元)", "订单总额万元", "客户参考代码")),
])
def test_ancillary_or_differently_scaled_values_do_not_prove_a_sum(role, bad_names):
    for name in bad_names:
        refuse(replace(HEAD, **{role: name}), *FIRST)


@pytest.mark.parametrize("gross,fee,net", [
    ("Gross Amount", "MDR Fee", "Net Paid"), ("合计数（元）", "通道费（元）", "结算实额（元）"),
    ("订单总金额", "转账费用", "款项净额"), ("Total", "Commission", "X"),
])
def test_money_words_and_equal_units_remain_usable(gross, fee, net):
    raw = workbook(replace(HEAD, 合计数=gross, 通道费=fee, 甲=net), *FIRST)
    plan = read(raw)
    assert net_columns(plan) == [(7, "gross_less_fee_moves_the_balance")]
    assert postings(plan["rows"]) == [(A, "CNY", v) for v in FIRST_CENTS]


def test_only_eligible_steps_may_witness_a_net():
    for name in ("子账号", "子账户序号", "分户号", "卡尾号", "账户后缀"):
        refuse((*HEAD, name), *[(*row, str(i)) for i, row in enumerate(FIRST, 1)])
    refuse((*HEAD, "交易账号"), *[(*row, B) for row in FIRST])
    refuse((*HEAD, "交易状态"), *[(*row, word) for row, word in zip(FIRST, ("成功", "已撤销", "成功"))])
    refuse(HEAD, *[replace(row, 本方账号="68XXXX9012") for row in FIRST])
    refuse(["信用卡账单"], HEAD, *FIRST)
    refuse(["通道费币种：美元"], HEAD, *FIRST)
    refuse(["通道费单位：万元"], HEAD, *FIRST)
    refuse(*(row[:3] + row[4:] for row in (HEAD, *FIRST[:2], replace(FIRST[2], 合计数="-60.11"))))


def test_reprinted_heading_needs_its_own_proof():
    later = [replace(row, 本方账号=str(int(B) + i)) for i, row in enumerate(SECOND)]
    plan = read(workbook(HEAD, *FIRST, HEAD, *later))
    assert postings(plan["rows"]) == [(A, "CNY", v) for v in FIRST_CENTS]
    assert [r["source_row"] for r in plan["records"] if r["disposition"] == "unresolved"] == [6, 7, 8]
    assert net_columns(plan) == [(7, "gross_less_fee_moves_the_balance")]
    good = read(workbook(HEAD, *FIRST, HEAD, *SECOND))
    assert postings(good["rows"]) == [(A, "CNY", v) for v in FIRST_CENTS] + [(B, "USD", v) for v in SECOND_CENTS]


def test_written_opening_and_per_row_before_balance_must_agree():
    for lines in (FIRST, FIRST[::-1]):
        plan = read(workbook(["期初余额：700.00"], HEAD, *lines))
        assert sorted(postings(plan["rows"])) == sorted((A, "CNY", v) for v in FIRST_CENTS)
        refuse(["期初余额：700.01"], HEAD, *lines)
        refuse(["期初余额：700.00"], ["上期余额：699.99"], HEAD, *lines)
    headers = (*HEAD, "交易前余额")
    rows = [(*row, before) for row, before in zip(FIRST, ("700.00", "735.01", "715.01"))]
    assert postings(read(workbook(headers, *rows))["rows"]) == [(A, "CNY", v) for v in FIRST_CENTS]
    refuse(headers, (*FIRST[0], "700.01"), *rows[1:])


def test_no_loss_of_one_cent_above_the_binary_integer_boundary():
    rows = [replace(row, 账面余额=value) for row, value in zip(
        FIRST, ("9007199254740999.31", "9007199254740979.31", "9007199254741039.32"))]
    assert postings(read(workbook(HEAD, *rows))["rows"]) == [(A, "CNY", v) for v in FIRST_CENTS]
    refuse(HEAD, *rows[:2], replace(rows[2], 账面余额="9007199254741039.31"))


def test_an_unproved_region_first_must_not_hide_a_proved_one_below_it():
    doubtful = [replace(row, 本方账号=str(int(B) + i)) for i, row in enumerate(SECOND)]
    plan = read(workbook(HEAD, *doubtful, HEAD, *FIRST))
    assert postings(plan["rows"]) == [(A, "CNY", v) for v in FIRST_CENTS]
    assert [r["source_row"] for r in plan["records"] if r["disposition"] == "unresolved"] == [2, 3, 4]
    # A later header may move the physical fee and net. Each needs a fresh proof.
    shifted = [(*row[:5], row[6], row[5], *row[7:]) for row in (HEAD, *SECOND)]
    both = read(workbook(HEAD, *FIRST, *shifted))
    assert postings(both["rows"]) == [(A, "CNY", v) for v in FIRST_CENTS] + [(B, "USD", v) for v in SECOND_CENTS]
    assert net_columns(both) == [(7, "gross_less_fee_moves_the_balance"), (6, "gross_less_fee_moves_the_balance")]


def test_same_magnitude_is_not_the_same_physical_column():
    rows = [replace(row, 合计数=total, 通道费=row[6]) for row, total in zip(FIRST, ("70.02", "40.00", "120.02"))]
    plan = read(workbook(HEAD, *rows))
    assert postings(plan["rows"]) == [(A, "CNY", v) for v in FIRST_CENTS]
    assert net_columns(plan) == [(7, "gross_less_fee_moves_the_balance")]


def test_unproved_money_never_reappears_at_public_commit(client, database, make_case):
    """Four sections with no admissible net. Do not stop at a zero-accepted preview."""
    cid = make_case()
    doubled = [replace(row, 合计数=total, 通道费=row[6], 甲=str(i))
               for i, (row, total) in enumerate(zip(FIRST, ("70.02", "40.00", "120.02")), 1)]
    raw = sheets(("分户", [HEAD, FIRST[0], replace(FIRST[1], 本方账号=B), FIRST[2]]),
                 ("多币", [HEAD, FIRST[0], replace(FIRST[1], 币种="USD"), FIRST[2]]),
                 ("缺少净额", [replace(HEAD, 甲="页次"), *doubled]),
                 ("凭证", [replace(HEAD, 甲="原凭证号"), *FIRST]))
    source, report = saved_batch(client, database, cid, raw, "no-proof.xlsx", {}, 0)
    held = [(r["member_path"], r["source_row"]) for r in report if r["source_row"] > 1 and r["disposition"] == "unresolved"]
    assert len(set(held)) == len(held) == 12
    assert all(r["flow_id"] is None for r in report)
    check_books(client, cid, [], {}, {})
    assert withdraw(client, cid, source) == 200
    assert account_identity.wait_idle(60)
    cold_reopen(database)
    check_books(client, cid, [], {}, {})


def test_repeated_net_public_commit_binds_only_its_proved_section(client, database, make_case):
    cid = make_case()
    doubtful = [replace(row, 币种=code) for row, code in zip(SECOND, ("USD", "HKD", "CNY"))]
    raw = workbook(HEAD, *FIRST, HEAD, *doubtful)
    source, report = saved_batch(client, database, cid, raw, "reprint.xlsx", {"CNY": "115.02"}, 3)
    assert [r["source_row"] for r in report if r["flow_id"]] == [2, 3, 4]
    assert [r["source_row"] for r in report if r["disposition"] == "unresolved"] == [6, 7, 8]
    check_books(client, cid, [(A, "CNY", v) for v in FIRST_CENTS], {"CNY": (3, "115.02")}, {})
    assert withdraw(client, cid, source) == 200
    assert account_identity.wait_idle(60)
    cold_reopen(database)
    check_books(client, cid, [], {}, {})


def test_stale_net_mapping_is_not_a_manual_choice(client, make_case, monkeypatch):
    from test_printed_clock_118 import _before_hour_reading

    cid = make_case()
    raw = workbook(HEAD, FIRST[0], replace(FIRST[1], 币种="HKD"), FIRST[2])
    with monkeypatch.context() as old:
        _before_hour_reading(old, 33, 115)
        view = preview(client, cid, raw, "prior-net.xlsx")
        assert view["table_summary"]["accepted"] == 3
        assert view["mapping"]["amount"] == "甲"
    job = complete(client, cid, view, ready=bool(view.get("ready_evidence") or view.get("layout_review")))
    assert (job["stage"], job["error_code"]) == ("error", table_structure_reading.REPREVIEW)
    assert client.get(f"/api/v1/cases/{cid}/stats").raise_for_status().json()["flows"] == 0
    fresh = preview(client, cid, raw, "prior-net.xlsx")
    assert fresh["table_summary"]["accepted"] == 0 and "amount" not in fresh["mapping"]


def test_integer_minor_units_and_currency_spellings_are_proved_in_exact_cents():
    head = replace(HEAD, 合计数="合计数(分)", 通道费="通道费(分)", 甲="甲(分)", 账面余额="余额(分)")
    rows = [replace(FIRST[0], 合计数="3510", 通道费="9", 甲="3501", 账面余额="73501", 币种="人民币"),
            replace(FIRST[1], 合计数="2000", 通道费="0", 甲="2000", 账面余额="71501", 币种="CNY"),
            replace(FIRST[2], 合计数="6011", 通道费="10", 甲="6001", 账面余额="77502", 币种="156")]
    plan = read(workbook(head, *rows))
    assert net_columns(plan) == [(7, table_unseen_headings.NET_BASIS)]
    assert postings(plan["rows"]) == [(A, "CNY", value) for value in FIRST_CENTS]
    assert [row["balance"] for row in plan["rows"]] == [Decimal(value) for value in ("735.01", "715.01", "775.02")]
    refuse(head, *rows[:2], replace(rows[2], 账面余额="77501"))
