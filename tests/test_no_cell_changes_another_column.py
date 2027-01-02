"""No cell may change what another heading says (user ruling of 2026-12-24).

Every layout below is read once as it stands, then once for each of its
columns with that column's cells written in every other way a bank or a person
writes them. The money, its direction and the parties the other headings name
must stay what they were; no row may leave the count, except one that writes
no own account anywhere. The sweep needs no list of known defects: a rule that
lets a merchant number, a remark, a voucher or a masked account decide another
column turns it red. Every table is synthetic.
"""
import pytest

from app import importer, table_import, table_mapping
from reader_words import reader_words
from test_table_structure_reading import lines

VALUES = ("", "-", "/", "无", "NULL", "N/A", "0", "0000", "00000000", "****8882", "6222****1111", "合成文字", "SYN-OTHER-9",
          "6222021111111111111", "62220211 1111", "1.23E+15", "否", "是", "1", "2", "100.00", "-5", "2024-01-09", "查询",
          "冻结", "失败方", "单位：万元", "币种：美元", "R2C3", "共 3 笔", "合计")
NO_ACCOUNT = {"", "-", "/", "无", "NULL", "N/A", "0", "0000", "00000000"}
WHOLE = ("", "-", "合成文字", "SYN-OTHER-9", "****8882", "1", "失败方")
FACTS = {"交易时间": "2024-01-05 09:00:00", "收付标志": "出", "借贷标志": "借", "交易金额": "100.00", "余额": "900.00", "币种": "CNY",
         "收入金额": "", "支出金额": "100.00", "借方发生额": "100.00", "贷方发生额": "",
         **dict.fromkeys(("本方账号", "查询账号", "账号", "付款账号"), "SYN-OWN-1"),
         **dict.fromkeys(("本方卡号", "查询卡号", "卡号", "付款卡号"), "SYN-CARD-1"),
         **dict.fromkeys(("对方账号", "收款账号"), "SYN-PEER-1"), **dict.fromkeys(("对方卡号", "收款卡号"), "SYN-PC-1"),
         **dict.fromkeys(("本方户名", "付款户名"), "合成甲"), **dict.fromkeys(("对方户名", "收款户名"), "合成乙")}
MONEY = {"交易时间", "收付标志", "借贷标志", "交易金额", "收入金额", "支出金额", "借方发生额", "贷方发生额", "余额", "币种"}
OWN = {"本方账号", "本方卡号", "查询账号", "查询卡号", "账号", "卡号", "付款账号", "付款卡号"}
OTHER = {"对方账号", "对方卡号", "收款账号", "收款卡号"}
BESIDE = ("商户号", "商户名称", "终端号", "备注", "摘要", "交易类型", "交易流水号", "凭证号", "凭证种类", "交易渠道", "IP地址", "MAC地址",
          "交易网点名称", "交易网点代码", "交易柜员号", "现金标志", "日志号", "传票号", "用途", "附言", "序号", "产品名称", "子账号",
          "账户类型", "证件号码", "手机号", "自定列")
LAYOUTS = {
    "own and flag": ("本方账号", "本方户名", "对方账号", "对方户名", "收付标志", "交易金额", "余额", "币种"),
    "account and card": ("本方账号", "本方卡号", "对方账号", "对方卡号", "对方户名", "收付标志", "交易金额", "余额", "币种"),
    "query": ("查询账号", "查询卡号", "对方账号", "对方卡号", "对方户名", "借贷标志", "交易金额", "余额", "币种"),
    "bare": ("账号", "卡号", "对方账号", "对方户名", "借贷标志", "交易金额", "余额"),
    "income and expense": ("本方账号", "本方卡号", "对方账号", "对方户名", "收入金额", "支出金额", "余额", "币种"),
    "debit and credit": ("本方账号", "本方卡号", "对方账号", "对方户名", "借方发生额", "贷方发生额", "余额"),
    "payer and payee": ("付款账号", "付款卡号", "付款户名", "收款账号", "收款卡号", "收款户名", "交易金额", "币种"),
    "own, payer and payee": ("本方账号", "收付标志", "付款账号", "付款户名", "收款账号", "收款户名", "交易金额", "币种"),
    "both sides twice": ("本方账号", "对方账号", "收付标志", "付款账号", "收款账号", "交易金额", "余额"),
}


def read(head, rows, **reading):
    plan = table_import.parse(lines(head, *rows), suffix=".csv", _structure_reading=True, _auto_event_profile=True, **reading)
    flows = iter(plan["rows"])
    read_rows = []
    for record in plan["records"]:
        flow = next(flows) if record["disposition"] == "accepted" else None
        read_rows.append(record["reason_code"] if flow is None else (
            str(flow["amount"]), flow["currency"], flow["payer_account"], flow["payee_account"]))
    return read_rows


@pytest.mark.parametrize("beside", [False, True], ids=["alone", "beside other columns"])
@pytest.mark.parametrize("layout", LAYOUTS)
def test_what_one_column_writes_changes_nothing_another_heading_says(layout, beside):
    core = LAYOUTS[layout]
    head = ["交易时间", *core, *(BESIDE if beside else BESIDE[:3])]
    plain = [FACTS.get(name, "") for name in head]
    own, other = ({plain[head.index(name)] for name in core if name in side} for side in (OWN, OTHER))
    [usual] = read(head, [plain])
    assert usual[:2] == ("100.00", "CNY") and usual[2] in own and usual[3] in other
    wrong = []
    for index, name in enumerate(head):
        if name in MONEY or beside and name in core:
            continue
        files = [("each", VALUES), *((f"all {value!r}", (value,) * 3) for value in WHOLE)]
        for label, cells in files:
            rows = [[*plain[:index], cell, *plain[index + 1:]] for cell in cells]
            for cell, found in zip(cells, read(head, rows), strict=True):
                if isinstance(found, str):
                    # Only a row that writes no own account at all may wait.
                    if not (found == "missing_identity" and cell in NO_ACCOUNT and sum(n in OWN for n in core) == 1 and name in OWN):
                        wrong.append((label, name, cell, found))
                elif (found[:2] != usual[:2] or name not in OWN and found[2] != usual[2]
                      or name not in OTHER and found[3] != usual[3]):
                    wrong.append((label, name, cell, found))
    assert not wrong


@pytest.mark.parametrize("number,layout", enumerate(LAYOUTS))
def test_no_word_the_reader_knows_changes_a_row_from_a_text_column(number, layout):
    """Every trigger word of the program in a text column, one row for each word.

    The columns take turns: each is swept in one layout, 备注 and the holder's
    names in all, by one half of the words in every other layout.
    """
    words = reader_words()
    assert len(words) > 4000
    core = LAYOUTS[layout]
    names = [*(name for name in core if name.endswith("户名")), "备注", *BESIDE[number::len(LAYOUTS)]]
    wrong = []
    for name in dict.fromkeys(names):
        head = ["交易时间", *core, *(() if name in core else (name,))]
        plain = [FACTS.get(column, "") for column in head]
        [usual] = read(head, [plain])
        index, chosen = head.index(name), words[number % 2::2]
        rows = [[f"2024-01-05 {n // 3600:02d}:{n // 60 % 60:02d}:{n % 60:02d}", *plain[1:index], word, *plain[index + 1:]]
                for n, word in enumerate(chosen)]
        wrong.extend((name, word, found) for word, found in zip(chosen, read(head, rows), strict=True) if found != usual)
    assert not wrong, (len(wrong), wrong[:20])


@pytest.mark.parametrize("column", ["交易类型", "摘要", "备注"])
def test_no_word_leaves_a_row_out_of_a_table_without_balances(column):
    """Nothing but the flag and the sum says there whether money moved: 圈存, 解冻扣费 and 冻结 count as any other word."""
    head = ["交易时间", "本方账号", "对方账号", "收付标志", "交易金额", "交易是否成功", column]
    plain = ["2024-01-05 09:00:00", "SYN-OWN-1", "SYN-PEER-1", "出", "100.00", "成功", ""]
    [usual] = read(head, [plain])
    words = [*("校园卡圈存", "电子钱包圈存", "解冻扣费", "圈存", "冻结", "解冻", "止付", "额度调整"), *reader_words()]
    rows = [[f"2024-01-05 {n // 3600:02d}:{n // 60 % 60:02d}:{n % 60:02d}", *plain[1:-1], word] for n, word in enumerate(words)]
    assert not [(word, found) for word, found in zip(words, read(head, rows), strict=True) if found != usual]


@pytest.mark.parametrize("column", ["备注", "摘要", "交易类型", "对方户名"])
def test_no_word_changes_a_short_table_from_one_cell(column):
    """A rule that needs most rows of a table to agree is met in a table of three rows."""
    head = ["交易时间", *LAYOUTS["account and card"], *(("备注", "摘要", "交易类型"))]
    plain = [FACTS.get(name, "") for name in head]
    [usual] = read(head, [plain])
    index, wrong = head.index(column), []
    for word in reader_words()[("备注", "摘要", "交易类型", "对方户名").index(column)::16]:
        rows = [plain, [*plain[:index], word, *plain[index + 1:]], plain]
        if (found := read(head, rows)) != [usual] * 3:
            wrong.append((word, found))
    assert not wrong


def test_the_own_number_on_the_other_side_alone_is_the_only_contradiction():
    """付款账号, 收款账号 beside 本方账号 and 收付标志: what is blank is filled, what differs is counted and kept."""
    head = ["交易时间", "本方账号", "收付标志", "付款账号", "收款账号", "交易金额"]
    day = "2024-01-05 09:00:00"
    assert read(head, [[day, "SYN-A", "出", "SYN-A", "SYN-B", "5"], [day, "SYN-A", "进", "SYN-B", "", "5"],
                       [day, "SYN-A", "进", "", "", "5"], [day, "SYN-A", "出", "SYN-C", "SYN-B", "5"],
                       [day, "SYN-A", "出", "SYN-A", "SYN-A", "5"], [day, "", "出", "SYN-A", "SYN-B", "5"],
                       # Money out of SYN-A by the flag and into it by 收款账号: two headings disagree.
                       [day, "SYN-A", "出", "SYN-B", "SYN-A", "5"], [day, "SYN-A", "进", "SYN-A", "", "5"]]) == [
        ("5.00", "CNY", "SYN-A", "SYN-B"), ("5.00", "CNY", "SYN-B", "SYN-A"), ("5.00", "CNY", "", "SYN-A"),
        ("5.00", "CNY", "SYN-A", "SYN-B"), ("5.00", "CNY", "SYN-A", "SYN-A"), ("5.00", "CNY", "SYN-A", "SYN-B"),
        "conflicting_direction", "conflicting_direction"]


PLAIN = {"trade_time": ("交易时间", "2024-01-05 09:00:00"), "self_account": ("本方账号", "SYN-OWN-1"), "self_card": ("本方卡号", "6222021111111111"),
         "self_name": ("本方户名", "合成甲"), "counter_account": ("对方账号", "SYN-PEER-1"), "counter_card": ("对方卡号", "6222022222222222"),
         "counter_name": ("对方户名", "合成乙"), "counter_bank": ("对方开户行", "合成银行"), "direction": ("收付标志", "出"),
         "amount": ("交易金额", "100.00"), "balance": ("余额", "900.00"), "trade_no": ("交易流水号", "SYN-1"), "summary": ("摘要", "转账"),
         "channel": ("交易类型", "转账"), "status": ("交易状态", "成功")}
ODD = ("", "-", "无", "****8882", "6222****1111", "合成文字", "1.23E+15", "0", "00000000", "1", "01", "冲", "D", "2024-01-09", "A1B2")


def test_every_heading_the_reader_knows_keeps_its_role_whatever_one_of_its_cells_writes():
    """本人账号, 资金收付标志 and their like once lost their role in the whole table to one cell nobody could read."""
    known = {field: set() for field in PLAIN if field not in ("trade_time", "amount", "balance")}
    for source in (importer.FIELD_SYNONYMS, importer.READING_SYNONYMS, table_import._ALIASES, table_import._FINANCIAL_ALIASES,
                   table_import._CONTRACT_ALIASES, table_mapping.ORDINARY_ROLES):
        for field, headings in source.items():
            if field in known:
                known[field].update(headings)
    assert sum(map(len, known.values())) > 150
    either_side = {"收/付方账号", "收付方账号"}
    assert either_side | {"对方账号"} <= known["counter_account"]
    wrong = []
    for field, headings in known.items():
        fields = ["trade_time", *(name for name in ("self_account", "counter_account", "counter_name", "direction", "amount", "balance")
                                  if (field, name) not in {("self_card", "self_account"), ("counter_card", "counter_account")})]
        fields += [] if field in fields else [field]
        index, plain = fields.index(field), [PLAIN[name][1] for name in fields]
        for heading in sorted(headings):
            head = [heading if name == field else PLAIN[name][0] for name in fields]
            if len(set(head)) < len(head):
                continue
            rows = [plain, *([*plain[:index], cell, *plain[index + 1:]] for cell in ODD), plain]
            first, *odd, last = read(head, rows, _amount_sign=True, _ordinary_source_posting=True)
            usual = ("100.00", "CNY", PLAIN[field if field == "self_card" else "self_account"][1],
                     PLAIN[field if field == "counter_card" else "counter_account"][1])
            if field == "counter_account" and heading in either_side:
                # The 2026-12-29 ruling leaves these two headings open from
                # v28. No cell may decide the party or change the payment.
                assert [first, *odd, last] == [(*usual[:3], "")] * len(rows)
                for version in (27, True):
                    plan = table_import.parse(lines(head, *rows), suffix=".csv", _structure_reading=version,
                                              _auto_event_profile=True, _amount_sign=True, _ordinary_source_posting=True)
                    [document] = plan["documents"]
                    if version == 27:
                        assert document["mapping"]["counter_account"] == heading
                        assert [row["payee_account"] for row in plan["rows"]] == [row[index] for row in rows]
                    else:
                        assert "counter_account" not in document["mapping"]
                        [pending] = document["party_columns"]
                        assert (pending["header_row"], pending["column"], pending["heading"]) == (1, index + 1, heading)
                        assert pending["waiting"] == pending["rows"] == 12 and pending["use"] is None
                usual = (*usual[:3], "")
            if first != usual or last != usual:
                wrong.append((field, heading, first, last))
            for cell, found in zip(ODD, odd, strict=True):
                # Its own row alone may wait: no direction, or no own account.
                if isinstance(found, str) and not (field == "direction" and found in {"missing_direction", "invalid_direction"} or
                                                   field in {"self_account", "self_card"} and cell in NO_ACCOUNT and found == "missing_identity"):
                    wrong.append((field, heading, cell, found))
    assert not wrong, (len(wrong), wrong[:20])
