"""The observations and original cells of a canvas selection, through synthetic imports only."""
import json

import pytest

from app import analysis_snapshot
from app.services import canvas_flows, case_database, materials
from test_canvas_confirmed import ask, first, office, reopen
from test_canvas_query import binding, call, desktop, register as grant, send  # noqa: F401
from test_cross_source_support import flows, pair, register, withdraw
from test_mirror_unequal import ASKED, NAMES, PAYEE, PAYER, questions, several
from test_mirror_unequal_answers import answer
from test_reread_money_effects import _review
from test_unread_files import bring_in, zipped


def statement(number, amount, summary, day=1):
    return ("交易时间,本方账号,本方户名,对方账号,对方户名,收付标志,交易金额,交易币种,交易流水号,摘要\n"
            f"2026-03-{day:02d} 10:00:00,6222000000000018,合成甲,6222000000000026,合成乙,出,{amount},CNY,{number},{summary}\n").encode()


TEN = statement("0000000001", "10.00", "选中的付款")
NINETY = statement("SYN-900", "90.00", "另一笔付款", 2)


def shown(client, desktop, case, question, *, extra=None):
    scope = {"case_id": case, "analysis_revision": analysis_snapshot.revision(case)}
    key = grant(desktop, binding(client, scope))
    try:
        if extra:
            send(desktop, {"method": "tools/call", "grant": key, "params": {
                "name": "case_db_summary", "arguments": extra, "question": question}})
        result = send(desktop, {"method": "tools/call", "grant": key, "params": {
            "name": "case_db_answer", "arguments": {"text": "[[R1]]"}, "question": question}})
        assert "again" not in result
        return result["content"][0]["text"]
    finally:
        send(desktop, {"method": "revoke", "grant": key})


@pytest.mark.parametrize("reverse", [False, True])
def test_standalone_member_placeholder_is_not_a_filename(client, make_case, desktop, database, reverse):
    case = make_case("Synthetic standalone sources")
    files = [("table.csv", TEN), ("other.csv", NINETY)]
    sources = {one[0]: register(client, case, one) for one in (reversed(files) if reverse else files)}
    said = ask(case, file="table.csv", original=True)
    result = office(client, desktop, case, file="table.csv")
    assert [(row[6], row[9]) for row in result["rows"]] == [("10.00", "table.csv 第 2 行")], (first(said), result["sums"])
    assert "other.csv" not in said and "交易金额 = 10.00" in said and "| CNY | 1 | 10.00 |" in said
    assert office(client, desktop, case, file="TABLE.CSV", trade_no="SYN-900")["empty"]
    assert withdraw(client, case, sources["table.csv"]) == 200
    assert office(client, desktop, case, file="table.csv")["empty"]
    reopen(database, case)
    assert "没有查到符合条件的流水" in ask(case, file="table.csv", original=True)
    assert "| CNY | 1 | 90.00 |" in ask(case, file="other.csv")


def test_real_archive_member_keeps_its_container_and_physical_row(client, make_case, desktop, database):
    case = make_case("Synthetic archive")
    register(client, case, ("unrelated.csv", NINETY))
    archive = zipped(**{"sibling.csv": statement("SYN-200", "20.00", "另一成员", 4), "table.csv": TEN,
                        "sub/entry.csv": statement("SYN-300", "30.00", "子目录", 5),
                        "in-side.csv": statement("SYN-400", "40.00", "显示名", 6)})
    # A Windows ZIP without the UTF-8 flag. The displayed name and registered member key differ.
    archive = archive.replace(b"in-side.csv", "内/成员.csv".encode("gb18030"))
    source = bring_in(client, case, "bundle.zip", archive)["result"]
    reopen(database, case)
    for name, path, amount in (("table.csv", "table.csv", "10.00"), ("SUB/ENTRY.CSV", "sub/entry.csv", "30.00"),
                               ("成员.csv", "内/成员.csv", "40.00")):
        result = office(client, desktop, case, file=name)
        place = f"bundle.zip · {path} 第 2 行"
        assert [(row[6], row[9]) for row in result["rows"]] == [(amount, place)]
        said = ask(case, file=name, original=True)
        assert f"原件 {place}原格" in said and f"交易金额 = {amount}" in said
        assert "sibling.csv" not in said and "unrelated.csv" not in said
    assert office(client, desktop, case, file="bundle.zip")["sums"][0][-3:] == ["CNY", "4", "100.00"]
    assert withdraw(client, case, source) == 200
    assert office(client, desktop, case, file="table.csv")["empty"]
    assert "没有查到符合条件的流水" in ask(case, file="entry.csv")


@pytest.mark.parametrize("csv_first", [True, False])
@pytest.mark.parametrize("remove_first", [True, False])
def test_each_active_carrier_can_be_selected(client, make_case, desktop, database, csv_first, remove_first):
    case = make_case("Synthetic selectable support")
    sources = pair(client, case, csv_first)
    names = ("parallel.csv", "equivalent.xlsx") if csv_first else ("equivalent.xlsx", "parallel.csv")
    assert {row["disposition"] for row in sources[1]["rows"].values()} == {"duplicate"}
    amounts = [("PUBLIC-2", "CNY", "40.21"), ("PUBLIC-3", "CNY", "13.44"),
               ("PUBLIC-4", "CNY", "11.16"), ("PUBLIC-5", "USD", "9.36")]

    def check(name, source):
        prefix = name + (" · Sheet" if name.endswith(".xlsx") else "")
        result = office(client, desktop, case, file=name)
        assert result.get("count") == 4, result
        assert sorted((row[8], row[5], row[6], row[9]) for row in result["rows"]) == [
            (*one, f"{prefix} 第 {n} 行") for n, one in enumerate(amounts, 2)]
        assert sorted(row[-3:] for row in result["sums"]) == [["CNY", "1", "40.21"], ["CNY", "2", "24.60"], ["USD", "1", "9.36"]]
        label = materials.source(case, source["source_id"])["material_name"]
        for file in (name, label):
            opened = []
            text = canvas_flows.Flows(canvas_flows.Facts(), opened.append).read(
                case_database.snapshot(case), {"file": file, "trade_no": "PUBLIC-2", "original": True})
            assert opened == [source["source_id"]] and f"原件 {prefix} 第 2 行原格" in text and "交易金额 = 40.21" in text, text

    for file, source in zip(names, sources):
        check(file, source)
    # Both labels match. Both support the same four observations.
    assert office(client, desktop, case, file="号检材")["count"] == 4
    assert office(client, desktop, case, file="worksheets/0001")["empty"]
    removed, kept = (0, 1) if remove_first else (1, 0)
    assert withdraw(client, case, sources[removed]) == 200
    assert office(client, desktop, case, file=names[removed])["empty"]
    reopen(database, case)
    check(names[kept], sources[kept])
    assert "没有查到符合条件的流水" in ask(case, file=names[removed], original=True)
    assert withdraw(client, case, sources[kept]) == 200
    assert "没有查到符合条件的流水" in ask(case, file=names[kept])


@pytest.mark.parametrize("reverse", [False, True])
def test_a_printed_number_is_not_an_observation_id(client, make_case, desktop, database, reverse):
    case = make_case("Synthetic number collision")
    # A column consisting of 1 alone is a row counter. Irregular issued numbers stay printed numbers.
    numbered = TEN + statement("0000000007", "7.00", "另一编号", 3).split(b"\n", 1)[1]
    files = [("other.csv", NINETY), ("wanted.csv", numbered)]
    sources = {file[0]: register(client, case, file) for file in (reversed(files) if reverse else files)}
    assert set(flows(client, case)) == {"SYN-900", "0000000001", "0000000007"}
    other = str(sources["other.csv"]["rows"][2]["flow_id"])
    assert other == ("3" if reverse else "1")
    reopen(database, case)
    number = "0000000001"
    question = f"查一下流水号 {number} 的原件，哪个文件第几行？"
    said = shown(client, desktop, case, question, extra={"trade_no": "SYN-900"})
    result = office(client, desktop, case, trade_no=number)
    assert "other.csv" not in said and "SYN-900" not in said and "90.00" not in said, (said, result["sums"])
    assert "原件 wanted.csv 第 2 行原格" in said and "交易金额 = 10.00" in said and "| 0000000001 |" in said
    assert [row[6:10] for row in result["rows"]] == [["10.00", "选中的付款", number, "wanted.csv 第 2 行"]]
    for missing in ("0000000002", "1"):
        said = shown(client, desktop, case, f"查一下流水号 {missing} 的原件，哪个文件第几行？")
        assert "没有查到符合条件的流水" in said and "原格" not in said and "ftrow:" not in said, said
        assert office(client, desktop, case, trade_no=missing)["empty"]
    # The internal handle still opens its own ledger observation, independent of printed numbers.
    key = grant(desktop, binding(client, {"case_id": case, "analysis_revision": analysis_snapshot.revision(case)}))
    try:
        rows = call(desktop, key, "drill", handle=other)
        assert "SYN-900" in rows and "90.00" in rows and "10.00" not in rows, rows
    finally:
        send(desktop, {"method": "revoke", "grant": key})
    assert withdraw(client, case, sources["wanted.csv"]) == 200
    assert "没有查到符合条件的流水" in shown(client, desktop, case, question)
    assert office(client, desktop, case, trade_no=number)["empty"]


def test_an_exchange_does_not_confirm_a_disputed_payment(client, make_case, desktop, database):
    case, [exchange] = questions(client, make_case, *ASKED["exchange, dollars to yuan"][1])
    source = register(client, case, ("pending.csv", ("交易时间,本方账号,本方户名,对方账号,对方户名,收付标志,交易金额,交易币种,交易状态\n"
             f"2025-03-03 09:00:00,{PAYER},{NAMES[PAYER]},{PAYEE},{NAMES[PAYEE]},出,400.00,CNY,9\n").encode()))
    reopen(database, case)
    both = {"payer": PAYER, "payee": PAYEE}
    gross = "合计 CNY 25,676.78（2 笔）、USD 3,499.00（1 笔）"
    split = "已确认 1 笔 CNY 25,276.78、1 笔 USD 3,499.00，待认定 1 笔 CNY 400.00。"
    waiting = "这不影响各币种的金额，总笔数中 1 笔待认定。"

    def check(target, total, amounts, qualification, count_open):
        said = first(ask(case, **both, **target))
        result = office(client, desktop, case, **both, **target)
        assert total in said, said
        assert sorted(row[-3:] for row in result["sums"]) == amounts
        for text in (said, "".join(result["notes"])):
            assert "各币种的金额已确认" not in text, text
            if qualification:
                assert qualification in text, text
            else:
                assert "待认定" not in text and "可能与另一币种" not in text, text
            assert (waiting in text) == count_open, text
            assert ("待认定 1 笔 CNY 400.00" in text) == ("待认定 1 笔 CNY 400.00" in qualification), text

    cny = ["CNY", "2", "25676.78"]
    usd = ["USD", "1", "3499.00"]
    check({}, "共 3 笔，" + gross, [cny, usd], split, True)
    check({"currency": "CNY"}, "共 2 笔，合计 CNY 25,676.78。", [cny],
          "已确认 1 笔 CNY 25,276.78，待认定 1 笔 CNY 400.00。", False)
    check({"currency": "USD"}, "共 1 笔，合计 USD 3,499.00。", [usd], "", False)
    check({"at_most": "400"}, "共 1 笔，合计 CNY 400.00。", [["CNY", "1", "400.00"]],
          "已确认 0 笔 CNY 0.00，待认定 1 笔 CNY 400.00。", False)
    assert answer(client, case, exchange, "same").status_code == 200
    reopen(database, case)
    check({}, "共 2 笔，" + gross, [cny, usd], split, False)
    assert answer(client, case, exchange, "open").status_code == 200
    assert withdraw(client, case, source) == 200
    reopen(database, case)
    check({}, "共 2 笔，合计 CNY 25,276.78（1 笔）、USD 3,499.00（1 笔）", [["CNY", "1", "25276.78"], usd], waiting, True)


def test_a_number_in_a_remark_does_not_supply_an_original(client, make_case, desktop):
    case = make_case("Synthetic other reference")
    register(client, case, ("memo.csv", statement("SYN-500", "57.00", "参考单号0000000999")))
    for extra in (None, {"summary": "0000000999"}):
        said = shown(client, desktop, case, "查一下流水号 0000000999 的原件，哪个文件第几行？", extra=extra)
        assert "没有查到符合条件的流水" in said and "memo.csv" not in said and "57.00" not in said, said
    assert "memo.csv" in ask(case, summary="0000000999")


def test_an_exchange_leaves_a_fee_open_even_with_the_count_supported(client, make_case, desktop):
    case, groups = several(client, make_case, {key: ASKED[form][1] for key, form in (
        ("fee", "fee in its own column"), ("exchange", "exchange, dollars to yuan"))})
    [fee] = groups["fee"]
    assert len(groups["exchange"]) == 1
    assert answer(client, case, fee, "same").status_code == 200
    _review(case, {fee["ids"][0]})
    target = {"payer": "本方", "at_least": "1000"}
    said = first(ask(case, **target))
    result = office(client, desktop, case, **target)
    notes = "".join(result["notes"])
    assert "共 3 笔，合计 CNY 26,281.78（2 笔）、USD 3,499.00（1 笔）" in said, said
    for text in (said, notes):
        assert "已确认 2 笔 CNY 26,276.78、1 笔 USD 3,499.00，待认定 CNY 5.00。" in text, (said, notes)
        assert "各币种的金额已确认" not in text and "总笔数中 1 笔待认定" in text
    assert "原件重读后仍有金额待核" in notes and "其中有冲突或待核的流水" in notes
    # Without the receipt, the disputed debit has no independent support. Without the debit, the receipt stands.
    for limits, pending, count_open in (
        ({"currency": "CNY"}, "已确认 2 笔 CNY 26,276.78，待认定 CNY 5.00。", False),
        ({"over": "1000"}, "已确认 1 笔 CNY 25,276.78、1 笔 USD 3,499.00，待认定 1 笔 CNY 1,005.00。", True),
        ({"at_most": "1000"}, None, False),
    ):
        subset = {**target, **limits}
        text = first(ask(case, **subset))
        file = office(client, desktop, case, **subset)
        for part in (text, "".join(file["notes"])):
            assert ("总笔数中 1 笔待认定" in part) == count_open, part
            if pending:
                assert pending in part and "各币种的金额已确认" not in part, part
            else:
                assert "待认定" not in part and "重读" not in part
        if not pending:
            assert file["sums"][0][-3:] == ["CNY", "1", "1000.00"]
    _review(case, set())
    case_database.release(case)
    clear = first(ask(case, **target))
    assert "总笔数中 1 笔待认定" in clear and "待认定 CNY 5.00" not in clear and "重读" not in clear


def test_a_file_qualifies_the_automatic_lookup_of_a_printed_number(client, make_case, desktop):
    case = make_case("Synthetic repeated bank number")
    register(client, case, ("other.csv", statement("SYN-210", "90.00", "另一笔付款", 2)))
    source = register(client, case, ("wanted.csv", statement("SYN-210", "10.00", "选中的付款")))
    # Banks can repeat a printed number. Only the original named by the question is evidence for this answer.
    all_matches = office(client, desktop, case, trade_no="SYN-210")
    assert all_matches["count"] == 2
    selection = {"file": "wanted.csv", "trade_no": "SYN-210"}
    found = office(client, desktop, case, **selection)
    assert [(row[6], row[9]) for row in found["rows"]] == [("10.00", "wanted.csv 第 2 行")]
    question = "查一下 wanted.csv 的流水号 SYN-210 的原件，哪个文件第几行？"
    for extra in (None, {"trade_no": "SYN-210", "original": True}, {"trade_no": "SYN-210", "file": "other.csv"}):
        said = shown(client, desktop, case, question, extra=extra)
        assert "wanted.csv 第 2 行原格" in said and "交易金额 = 10.00" in said, said
        assert "other.csv" not in said and "90.00" not in said, said
    request = "把 wanted.csv 里的流水号 SYN-210 导出成 Excel"
    for words, supplied, expected in ((request, {}, found), (request, {"file": "other.csv"}, found),
                                      ("把流水号 SYN-210 导出到 wanted.csv", {}, all_matches)):
        key = grant(desktop, binding(client, {"case_id": case, "analysis_revision": analysis_snapshot.revision(case)}))
        try:
            result = send(desktop, {"method": "tools/call", "grant": key, "params": {
                "name": "case_db_export", "arguments": {"conditions": {"trade_no": "SYN-210", **supplied}}, "question": words}})
            assert json.loads(result["content"][0]["text"])["rows"] == expected["rows"]
        finally:
            send(desktop, {"method": "revoke", "grant": key})
    assert withdraw(client, case, source) == 200
    missing = shown(client, desktop, case, question)
    assert "没有查到符合条件的流水" in missing and "other.csv" not in missing, missing


def test_file_selection_limits_the_unbooked_direction_warning_too(client, make_case, desktop):
    from test_canvas_confirmed import book

    case = make_case("Synthetic files with undecided rows")
    register(client, case, ("table.csv", TEN))
    register(client, case, ("pending.csv", book(("合成乙", "", "777.00", "成功"), ("合成丙", "出", "11.00", "成功"))))
    for name, amount, pending in (("table.csv", "10.00", False), ("pending.csv", "11.00", True)):
        said = ask(case, file=name)
        result = office(client, desktop, case, file=name)
        assert [row[6] for row in result["rows"]] == [amount]
        for text in (said, "".join(result["notes"])):
            assert ("另有 1 笔 CNY 777.00 收付方向待定，没有计入" in text) == pending, text


def test_return_pair_positions_follow_the_selected_support(client, make_case):
    from test_cross_source_support import csv_carrier, posting, workbook_carrier

    case = make_case("Synthetic matched pair in two originals")
    rows = [posting("PUBLIC-2", "2032-06-07 09:00:00", "40.21", "支", 交易余额="159.79"),
            posting("PUBLIC-3", "2032-06-07 09:00:08", "40.21", "收")]
    register(client, case, csv_carrier(rows))
    register(client, case, workbook_carrier(rows))
    said = ask(case, file="parallel.xlsx", by="同额往返")
    assert "有 1 对" in said and "parallel.csv" not in said and "parallel.xlsx · Sheet 第 2 行" in said and "parallel.xlsx · Sheet 第 3 行" in said, said
