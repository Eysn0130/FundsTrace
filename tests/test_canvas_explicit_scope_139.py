"""Explicit source and account claims through the canvas and Office. All inputs are synthetic."""
import re

import pytest

from app import analysis_snapshot
from app.services import canvas_asked, canvas_flows, canvas_kept, imports
from test_agent_file_ways import export
from test_canvas_carrier_click_119 import assert_original, question as original_question, target, unavailable
from test_canvas_confirmed import office, reopen
from test_canvas_query import binding, desktop, register as grant, send  # noqa: F401
from test_canvas_scoped_sources_104 import NINETY, NUMBER, OTHER, PAYEE, PAYER, QUESTION, REQUEST, TEN, check_ten, collision, exported
from test_canvas_selection_91 import shown, statement
from test_cross_source_support import base_rows, csv_carrier, register, withdraw, workbook_carrier
from test_unread_files import bring_in, zipped


@pytest.mark.parametrize("source", ["202603.csv", "“202603.csv”"])
def test_numeric_input_and_printed_number(client, make_case, desktop, source):
    case = make_case("Synthetic numeric filename")
    register(client, case, ("202603.csv", TEN))
    register(client, case, ("other.csv", NINETY))
    said = shown(client, desktop, case, QUESTION.replace("wanted.csv", source), extra={"trade_no": NUMBER})
    result = exported(client, desktop, case, REQUEST.replace("wanted.csv", source), trade_no=NUMBER)
    check_ten(result, "202603.csv 第 2 行")
    assert "202603.csv" in result["title"] and "没有用作查询条件" not in said
    assert "| CNY | 1 | 10.00 |" in said and "90.00" not in said and "other.csv" not in said, said
    assert re.findall(r"ftrow:(\d+)", said) == ["1"]
    assert "原件 202603.csv 第 2 行原格" in said and "交易金额 = 10.00" in said
    # A new grant has a fresh random citation. All published content, including the flow, must agree.
    automatic = shown(client, desktop, case, QUESTION.replace("wanted.csv", source))
    [before], [after] = (re.findall(r"\]\(ftrow:1:([0-9a-f]{32})\)", answer) for answer in (said, automatic))
    assert before != after and automatic == said.replace(before, after)
    # The output is named exactly like an input. It may not qualify the search.
    all_rows = exported(client, desktop, case, "把流水号 SYN-210 导出至“202603.csv”", trade_no=NUMBER, file="202603.csv")
    assert [(row[6], row[9]) for row in all_rows["rows"]] == [("10.00", "202603.csv 第 2 行"), ("90.00", "other.csv 第 2 行")]
    excluded = f"不含{source}里的流水，其余的流水号 SYN-210 有几笔？"
    refused = exported(client, desktop, case, excluded, trade_no=NUMBER)
    assert "排除" in refused["refused"] and "rows" not in refused
    said = shown(client, desktop, case, excluded, extra={"trade_no": NUMBER})
    assert "排除" in said and "ftrow:" not in said and "CNY" not in said


def test_withdrawn_explicit_account_is_not_a_name(client, make_case, desktop, database):
    case = make_case("Synthetic withdrawn alphanumeric account")
    first = TEN.decode().replace(PAYEE, "SYN-041")
    second = NINETY.decode().replace(PAYEE, OTHER).replace("合成乙", "合成商户SYN-041号")
    source = register(client, case, ("account.csv", first.encode()))
    register(client, case, ("merchant.csv", second.encode()))
    assert withdraw(client, case, source) == 200
    reopen(database, case)
    question = "付给账号 SYN-041 的有几笔？"
    said = shown(client, desktop, case, question, extra={"payee": "SYN-041"})
    result = exported(client, desktop, case, question, payee="SYN-041")
    assert "没有查到符合条件的流水" in said and "90.00" not in said and "ftrow:" not in said, said
    assert "合同" not in said and "知识库" not in said and "流水号：" not in said
    assert result["empty"], result
    # Bare text remains a legitimate part of the name, even on this same snapshot.
    for name in ("SYN-041", "合成商户", "合成商户SYN-041号"):
        found = office(client, desktop, case, payee=name)
        assert [(r[4], r[6]) for r in found["rows"]] == [(OTHER, "90.00")]
    named = shown(client, desktop, case, "付给合成商户的有几笔？", extra={"payee": "合成商户"})
    assert "| CNY | 1 | 90.00 |" in named and re.findall(r"ftrow:(\d+)", named) == ["2"], named
    for words in ("付给帐号：“SYN-041”的有几笔？", "收款账号为「SYN-041」的流水有几笔？", "涉及卡号 SYN-041 的流水有几笔？"):
        said = shown(client, desktop, case, words, extra={"party": "SYN-041"})
        assert "没有查到符合条件的流水" in said and "ftrow:" not in said and "90.00" not in said, said


def test_numeric_archive_member_remains_qualified(client, make_case, desktop, database):
    case = make_case("Synthetic numbered archives")
    member = "01/202603.csv"
    source = bring_in(client, case, "11.zip", zipped(**{member: TEN}))["result"]
    bring_in(client, case, "22.zip", zipped(**{member: NINETY}))
    reopen(database, case)
    for name in ("202603.csv", member, "11.zip 和 22.zip", "“11.zip/01/202603.csv”和“22.zip/01/202603.csv”"):
        result = exported(client, desktop, case, REQUEST.replace("wanted.csv", name), trade_no=NUMBER)
        assert "refused" in result and "rows" not in result and not result.get("empty"), result
    for name in ("11.zip/01/202603.csv", "『11.zip · 01/202603.csv』", r"11.zip\01\202603.csv"):
        check_ten(exported(client, desktop, case, REQUEST.replace("wanted.csv", name), trade_no=NUMBER, file="22.zip"),
                  "11.zip · 01/202603.csv 第 2 行")
    check_ten(exported(client, desktop, case, "把11.zip/01/202603.csv里的流水号 SYN-210 导出到 22.zip", trade_no=NUMBER),
              "11.zip · 01/202603.csv 第 2 行")
    question = QUESTION.replace("wanted.csv", "“11.zip · 01/202603.csv”")
    said = shown(client, desktop, case, question, extra={"trade_no": NUMBER, "file": "22.zip"})
    assert "原件 11.zip · 01/202603.csv 第 2 行原格" in said and "交易金额 = 10.00" in said and "90.00" not in said, said
    assert withdraw(client, case, source) == 200
    reopen(database, case)
    said = shown(client, desktop, case, question)
    assert "没有查到符合条件的流水" in said and "ftrow:" not in said and "90.00" not in said, said
    assert exported(client, desktop, case, REQUEST.replace("wanted.csv", "11.zip · 01/202603.csv"), trade_no=NUMBER)["empty"]
    assert [row[6] for row in office(client, desktop, case, file="22.zip/" + member)["rows"]] == ["90.00"]


def test_numeric_workbook_proof_cannot_move_to_a_surviving_copy(client, make_case, desktop):
    case = make_case("Synthetic workbook proof")
    name = "000012345678.xlsx"
    register(client, case, csv_carrier(base_rows()))
    _, blob = workbook_carrier(base_rows(), name)
    book = register(client, case, (name, blob))
    assert book["rows"][2]["disposition"] == "duplicate"
    owner, key, answer, link = original_question(client, desktop, case, name)
    assert "parallel.csv" not in answer and f"原件 {name} · Sheet 第 2 行原格" in answer
    send(desktop, {"method": "revoke", "grant": key})
    path, body = target(client, case, owner, link)
    assert_original(client, path, body, book["source_id"], blob, name)
    request = f"把《{name}》里的流水号 PUBLIC-2 导出到 parallel.csv"
    for conditions in ({}, {"trade_no": "PUBLIC-3"}, {"trade_no": "PUBLIC-2", "file": "parallel.csv"}):
        result = exported(client, desktop, case, request, **conditions)
        assert [(row[6], row[8], row[9]) for row in result["rows"]] == [("40.21", "PUBLIC-2", f"{name} · Sheet 第 2 行")]
    kept = imports._path(book["source_id"], ".xlsx")
    fresh = grant(desktop, binding(client, {"case_id": case, "analysis_revision": analysis_snapshot.revision(case)}))
    reading = {"method": "tools/call", "grant": fresh, "params": {"name": "case_db_summary",
               "question": f"查一下 {name} 的流水号 PUBLIC-2 的原件，哪个文件第几行？",
               "arguments": {"trade_no": "PUBLIC-2", "original": True}}}
    assert "交易金额 = 40.21" in send(desktop, reading)["content"][0]["text"]
    missing = kept.rename(kept.with_suffix(".unavailable"))
    try:
        unavailable(client.post(path, json=body))
        assert "content" not in send(desktop, {"method": "tools/call", "grant": fresh, "params": {
            "name": "case_db_answer", "arguments": {"text": "[[R1]]"}, "question": reading["params"]["question"]}}, 409)
    finally:
        missing.rename(kept)
        send(desktop, {"method": "revoke", "grant": fresh})
    unavailable(client.post(path, json=body))
    assert withdraw(client, case, book) == 200
    assert exported(client, desktop, case, request, trade_no="PUBLIC-2")["empty"]
    result = office(client, desktop, case, file="parallel.csv", trade_no="PUBLIC-2")
    assert [(row[6], row[9]) for row in result["rows"]] == [("40.21", "parallel.csv 第 2 行")]


def test_file_number_and_account_must_hold_on_the_same_row(client, make_case, desktop):
    case = make_case("Synthetic intersecting roles")
    card = "SYN-041"
    # A third, unrelated record uses the very same text for its number and memo.
    third = statement(card, "70.00", card, 3).decode().replace(PAYEE, OTHER)
    register(client, case, ("202603.csv", collision(card) + third.split("\n", 1)[1].encode()))
    register(client, case, ("elsewhere.csv", statement(NUMBER, "55.00", "其他文件", 4).replace(PAYEE.encode(), card.encode())))
    for condition, expected, account, row in (("收款账号：“SYN-041”", "10.00", card, 2), ("排除账号 SYN-041", "90.00", OTHER, 3)):
        question = f"查一下 202603.csv 的流水号 SYN-210 的原件，{condition}。"
        said = shown(client, desktop, case, question, extra={"trade_no": card, "file": "elsewhere.csv"})
        assert re.findall(r"ftrow:(\d+)", said) == [str(row - 1)], said
        assert f"原件 202603.csv 第 {row} 行原格" in said and f"交易金额 = {expected}" in said
        assert "70.00" not in said and "55.00" not in said and "合同" not in said, said
        request = f"把 202603.csv 里的流水号 SYN-210 导出到 202604.csv，{condition}"
        result = exported(client, desktop, case, request, trade_no=NUMBER)
        assert [(r[4], r[6], r[8], r[9]) for r in result["rows"]] == [(account, expected, NUMBER, f"202603.csv 第 {row} 行")]
        assert [r[-3:] for r in result["sums"]] == [["CNY", "1", expected]]
        assert "范围待核" not in result["title"]
    question = "把 202603.csv 里付给账号 SYN-041 的流水导出到 202604.csv"
    assert exported(client, desktop, case, question, payee=card, over="20")["empty"]
    assert exported(client, desktop, case, question, payee=card, when="2026年3月2日")["empty"]
    assert exported(client, desktop, case, question, payee=card, currency="USD")["empty"]
    corrected = exported(client, desktop, case, question, payer=card)
    assert corrected["right"] == {"payee": card} and "rows" not in corrected
    for words in ("收款账号SYN-041或账号SYN-042的有几笔？", "付给账号 SYN-041 的有几笔，不含账号 SYN-041？"):
        said = shown(client, desktop, case, words, extra={"trade_no": NUMBER})
        assert "账号" in said and "ftrow:" not in said and "CNY" not in said, said
        result = exported(client, desktop, case, words, trade_no=NUMBER)
        assert "refused" in result and "rows" not in result and not result.get("empty"), result


def test_sparse_identifiers_and_exclusions_keep_their_role(client, make_case, desktop):
    case = make_case("Synthetic short identifiers")
    data = TEN.decode().replace(PAYEE, "0041").replace(",出,", ",入,")
    for day, token in enumerate(("0041", "A_41", "X/41", "B.41", "ALPHA"), 2):
        text = statement(f"SYN-{day}11", f"{day}0.00", "合成对照", day).decode()
        text = text.replace("合成乙", f"合成商户{token}号").replace(PAYEE, OTHER).replace(",出,", ",入,")
        data += text.split("\n", 1)[1]
    register(client, case, ("transactions.tsv", data.replace(",", "\t").encode()))
    for token in ("0041", "A_41", "X/41", "B.41", "ALPHA"):
        words = f"付款帐号为“{token}”的有几笔？"
        said = shown(client, desktop, case, words, extra={"payer": token})
        found = exported(client, desktop, case, words, payer=token)
        if token == "0041":
            assert "| CNY | 1 | 10.00 |" in said and re.findall(r"ftrow:(\d+)", said) == ["1"], said
            assert [(r[2], r[4], r[6]) for r in found["rows"]] == [("0041", PAYER, "10.00")], found
        else:
            assert "没有查到符合条件的流水" in said and "ftrow:" not in said, said
            assert found["empty"] and "rows" not in found
            assert [(r[1], r[2], r[3]) for r in office(client, desktop, case, payer=token)["rows"]] == [
                (f"合成商户{token}号", OTHER, "合成甲")]
    # Office may ask for the two directions separately. Both sections must use the same exclusion.
    for value, total, count in (("0041", "200.00", 5), ("A_41", "210.00", 6)):
        key = grant(desktop, binding(client, {"case_id": case, "analysis_revision": analysis_snapshot.revision(case)}))
        try:
            words = f"把 transactions.tsv 里的流水导出到 202604.xlsx，不含账号：“{value}”"
            parts = export(desktop, key, words, conditions={"payee": "本方"})["split"]
            assert [part["conditions"] for part in parts] == [{"payer": "本方"}, {"payee": "本方"}]
            outgoing, incoming = (export(desktop, key, words, conditions=part["conditions"], each=True) for part in parts)
            assert outgoing["empty"] and "rows" not in outgoing
            assert [row[-3:] for row in incoming["sums"]] == [["CNY", str(count), total]], incoming
            assert len(incoming["rows"]) == count and all(row[2] != value for row in incoming["rows"])
            assert f"不含：{value}" in incoming["title"] and "没有去掉" not in "".join(incoming["notes"])
        finally:
            send(desktop, {"method": "revoke", "grant": key})


@pytest.mark.parametrize("name", [
    "0003.dat", "07.xls", "202603.XLSM", "202603.et", "03.HTM", "2026.docx", "202603.PDF",
    "03.zip · 017/006.csv", "my archive.zip · sub folder/202603.csv", "合成·付款.csv", "账号 202603.csv",
])
def test_quoted_source_and_output_have_distinct_spans(name):
    facts = canvas_flows.Facts()
    facts.ask(f"把『{name}』中的交易流水号：SYN-210 导出到“202603.csv”")
    assert canvas_kept.explicit_files(facts) == [name]
    assert canvas_asked.numbered_file(facts, NUMBER) == name
    assert canvas_asked.account_scope(canvas_asked.book_words(facts)) == ({}, "")
    assert not canvas_asked.only_outputs(facts)
    facts.ask(f"把交易流水号 SYN-210 另存为“{name}”")
    assert canvas_asked.only_outputs(facts) and not canvas_kept.explicit_files(facts)
    assert canvas_asked.numbered_file(facts, NUMBER) is None


def test_numbers_retain_their_roles_at_punctuation_and_overlap():
    text = "付款账号：A_041，收款卡号『SYN-210』，交易流水号：SYN-210"
    assert canvas_asked.account_scope(text) == ({"payer": "A_041", "payee": "SYN-210"}, "")
    assert canvas_asked.numbers(text) == (["SYN-210"], [])
    assert canvas_asked.account_scope("不算账号 0041 和账号 X/42") == ({"without": ("0041", "X/42")}, "")
    assert canvas_asked.account_scope("摘要含“账号 SYN-041”") == ({}, "")
    for words in ("账号 A*41", "付给账号 0007 或 0008", "账号 X-7 与账号 X-8", "付款账号 A，收款账号 B 或 C"):
        roles, reason = canvas_asked.account_scope(words)
        assert reason and not roles, words


def test_adjacent_output_does_not_take_the_trade_number_with_it():
    for destination in ("导出到03.csv", "输出到11.zip/01/03.csv", r"另存为C:\reports\03.csv"):
        facts = canvas_flows.Facts()
        facts.ask(f"把流水号 SYN-210 {destination}")
        assert canvas_asked.only_outputs(facts) and not canvas_kept.explicit_files(facts)
        assert canvas_asked.numbers(canvas_asked.book_words(facts)) == ([NUMBER], [])
        facts.ask(f"把202603.csv里的流水号 SYN-210 {destination}")
        assert canvas_kept.explicit_files(facts) == ["202603.csv"]
        assert canvas_asked.printed_number(facts, "202603.csv") == NUMBER
