"""Synthetic ledger selections checked through the desktop boundary and the Office transport."""
from collections import Counter
from contextlib import contextmanager
from decimal import Decimal
import re

import pytest

from app import analysis_snapshot
from app.services import canvas_answer, canvas_flows, canvas_kept, case_database
from test_agent_file_ways import export
from test_canvas_confirmed import reopen
from test_canvas_management import create_canvas
from test_canvas_query import PATH, binding, desktop, register, send  # noqa: F401
from test_cross_source_support import register as upload, withdraw
from test_event_import import csv_rows

OWN = "6210000000000011"
NEIGHBOR = "6230000000000021"
MERCHANT = f"合成青石{NEIGHBOR}建材"
MEMO = "画布上的美元和人民币"
OUT = {"payer": "本方"}
IN = {"payee": "本方"}


def payment(n, day, amount, unit, account, name, memo="材料款", way="出"):
    return {"交易时间": f"2026-05-{day:02} 10:00:00", "本方账号": OWN, "本方户名": "合成林甲",
            "对方账号": account, "对方户名": name, "收付标志": way, "交易金额": amount,
            "交易币种": unit, "交易流水号": f"SYN-18{n:02}", "摘要": memo}


ROWS = [
    payment(1, 1, "10.01", "CNY", "6230000000000024", MERCHANT),
    payment(2, 4, "20.02", "USD", NEIGHBOR, "合成远山"),
    payment(3, 9, "30.03", "HKD", "6230000000000026", "合成四季0021商行", MEMO),
    payment(4, 9, "40.04", "CNY", "6230000000000025", MERCHANT),
    payment(5, 4, "50.05", "USD", "0021", "合成另一户", way="入"),
    payment(6, 1, "60.06", "CNY", "6230000000000026", "合成四季0021商行", way="入"),
]


def load(client, database, make_case, rows=ROWS, filename="合成付款.csv", drawn=(1, 5)):
    case = make_case("Synthetic FT182")
    source = upload(client, case, (filename, csv_rows(rows)))
    ids = [int(source["rows"][n + 2]["flow_id"]) for n in range(len(rows))]
    if drawn:
        chosen = [ids[n - 1] for n in drawn]
        assert client.post("/api/track", json={"case_id": case, "flow_ids": chosen}).json()["added"] == len(chosen)
    reopen(database, case)
    return case, ids, source


def owner(client, case):
    return binding(client, {"case_id": case, "analysis_revision": analysis_snapshot.revision(case)})


@contextmanager
def task(desktop, selected):
    key = register(desktop, selected)
    try:
        yield key
    finally:
        send(desktop, {"method": "revoke", "grant": key})


def tool(desktop, key, question, name, args):
    return send(desktop, {"method": "tools/call", "grant": key, "params": {
        "name": "case_db_" + name, "question": question, "arguments": args}})


def chat(desktop, key, question, *searches):
    for search in searches:
        if tool(desktop, key, question, "summary", search)["content"][0]["text"].startswith("核对条件"):
            tool(desktop, key, question, "summary", search)
    reply = tool(desktop, key, question, "answer", {"text": "[[R1]]"})
    if reply.get("again"):
        reply = tool(desktop, key, question, "answer", {"text": "[[R1]]"})
    assert not reply.get("again")
    return reply["content"][0]["text"].partition(canvas_answer.OTHER)[0]


def check(result, expected):
    """Independent physical row labels, exact cents per currency and the transaction identities."""
    rows = [ROWS[i - 1] for i in expected]
    assert result["payment_count"] == result["count"] == len(rows) and not result["more"], result
    assert "范围待核" not in result["title"], result
    assert sorted((r[8], r[5], r[6], r[7]) for r in result["rows"]) == sorted(
        (r["交易流水号"], r["交易币种"], r["交易金额"], r["摘要"]) for r in rows)
    for row in result["rows"]:
        assert f"第 {int(row[8][-2:]) + 1} 行" in row[9]
    for unit in {r["交易币种"] for r in rows}:
        amounts = [Decimal(r["交易金额"]) for r in rows if r["交易币种"] == unit]
        group = [s for s in result["sums"] if s[-3] == unit]
        assert sum(int(s[-2]) for s in group) == len(amounts)
        assert sum(Decimal(s[-1]) for s in group) == sum(amounts)
    assert {s[-3] for s in result["sums"]} == {r["交易币种"] for r in rows}


def check_answer(text, expected):
    assert "不能直接当作答案" not in text, text
    assert Counter(re.findall(r"SYN-18\d{2}", text)) == Counter(ROWS[i - 1]["交易流水号"] for i in expected), text
    for i in expected:
        row = ROWS[i - 1]
        assert f"| {row['交易币种']} | {row['交易金额']} |" in text
    assert f"共 {len(expected)} 笔" in text


def compare(client, desktop, case, phrase, expected, given, *, reverse=()):
    with task(desktop, owner(client, case)) as key:
        text = chat(desktop, key, phrase + "有几笔？", given)
        # The contract appends the other direction, separately labelled, for one named party.
        if reverse:
            assert Counter(re.findall(r"SYN-18\d{2}", text)) == Counter(
                ROWS[i - 1]["交易流水号"] for i in [*expected, *reverse]), text
            text, label, other = text.partition("反过来看")
            assert label and f"（{len(reverse)} 笔）" in other
            assert Counter(re.findall(r"SYN-18\d{2}", other)) == Counter(ROWS[i - 1]["交易流水号"] for i in reverse)
            for i in reverse:
                row = ROWS[i - 1]
                assert f"| {row['交易币种']} | {row['交易金额']} |" in other
        check_answer(text, expected)
    with task(desktop, owner(client, case)) as key:
        result = export(desktop, key, "把" + phrase + "逐笔导出到 result.xlsx", conditions=given, each=True)
        check(result, expected)
        return result


def test_currency_and_drawing_before_sums_and_rows(client, desktop, database, make_case):
    case, _, _ = load(client, database, make_case)
    for words, expected, extra, heading in [
        ("只看人民币", [1, 4], {}, "币种：CNY"),
        ("不包括RMB、美金和CHF", [3], {"currency": "USD"}, "不含CHF、CNY、USD"),
        ("只看XBT和港纸", [3], {}, "HKD、XBT"),
        ("美元以外", [1, 3, 4], {}, "不含USD"),
        ("不含画布上", [2, 3, 4], {}, "画布外"),
        ("画布上不含美元", [1], {}, "当前画布"),
        ("画布外不含美元", [3, 4], {}, "画布外"),
        ("只看未上图的港元和人民币", [3, 4], {}, "画布外"),
        ("只看画布上", [1], {}, "当前画布"),
    ]:
        result = compare(client, desktop, case, words + "的本方付款", expected, {**OUT, **extra})
        assert heading in result["title"]
    with task(desktop, owner(client, case)) as key:
        for words in ("不含画布上的付款", "只看美金的付款"):
            sql = tool(desktop, key, words, "query", {"sql": "select flow_no,trade_no from ledger_rows"})
            assert "case_db_summary" in str(sql) and "SYN-18" not in str(sql)
    for words, expected in [("不含画布上的付款", [2, 3, 4]), ("只看美金的付款", [2]),
                            ("只看5月1日和5月9日的付款", [1, 3, 4])]:
        with task(desktop, owner(client, case)) as key:
            query = tool(desktop, key, words, "query", {"sql": "select flow_no,trade_no from ledger_rows"})
            assert "case_db_summary" in str(query) and "SYN-18" not in str(query)
            check_answer(chat(desktop, key, words), expected)


@pytest.mark.parametrize("left,right", [("“", "”"), ("「", "」"), ("『", "』"), ("‘", "’"), ("'", "'"), ('"', '"'), ("《", "》")])
def test_scope_words_inside_literals(left, right):
    facts = canvas_flows.Facts()
    for phrase in [f"摘要含{left}{MEMO}{right}的付款", f"付款，标题为{left}{MEMO}{right}",
                   f"{left}{MEMO}.csv{right}里的付款", f"把付款导出到 {left}{MEMO}.xlsx{right}"]:
        facts.ask(phrase)
        assert canvas_kept.requested_range(facts) == (False, (), ""), phrase


def test_memo_title_and_input_are_not_other_conditions(client, desktop, database, make_case):
    case, _, _ = load(client, database, make_case, filename=MEMO + ".csv")
    found = compare(client, desktop, case, f"摘要含『{MEMO}』的本方付款", [3], OUT)
    assert "币种：" not in found["title"] and "当前画布" not in found["title"]
    assert f"摘要含“{MEMO}”" in found["title"]
    with task(desktop, owner(client, case)) as key:
        q = f"把「{MEMO}.csv」里的本方付款导出到 result.xlsx，标题为『不含画布上的美元和人民币』"
        result = export(desktop, key, q, conditions=OUT, each=True)
        check(result, [1, 2, 3, 4])
        assert f"文件：“{MEMO}.csv”" in result["title"]
        assert "币种：" not in result["title"] and "当前画布" not in result["title"]


def test_days_are_a_union_including_an_empty_day(client, desktop, database, make_case):
    case, _, _ = load(client, database, make_case)
    for phrase, when in [("5月1日和5月9日", "5月"), ("5月1日、9日", "5月1日"),
                         ("2026-05-01或2026-05-09", "5月1日到5月9日")]:
        item = compare(client, desktop, case, "只看" + phrase + "的付款", [1, 3, 4], {**OUT, "when": when})
        assert "时间：2026-05-01、2026-05-09" in item["title"]
    item = compare(client, desktop, case, "5月1日和5月7日的付款", [1], {**OUT, "when": "5月1日"})
    assert "时间：2026-05-01、2026-05-07" in item["title"]
    with task(desktop, owner(client, case)) as key:
        question = "5月1日付款有几笔？5月7日付款有几笔？5月9日付款有几笔？"
        text = chat(desktop, key, question, {**OUT, "when": "5月"})
        assert "SYN-1802" not in text and "SYN-1805" not in text
        assert "没有查到符合条件的流水" in text and "时间：2026-05-07" in text
        assert set(re.findall(r"SYN-18\d{2}", text)) == {"SYN-1801", "SYN-1803", "SYN-1804"}


def test_an_account_number_inside_a_name_does_not_choose_an_endpoint(client, desktop, database, make_case):
    case, _, _ = load(client, database, make_case)
    for words, term, expected in [
        (MERCHANT, NEIGHBOR, [1, 4]), ("户名" + MERCHANT, "0021", [1, 4]),
        (MERCHANT, ROWS[0]["对方账号"], [1, 4]), (MERCHANT, MERCHANT, [1, 4]),
        ("账号" + NEIGHBOR, NEIGHBOR, [2]), ("合成四季0021商行", "0021", [3]),
    ]:
        result = compare(client, desktop, case, f"5月付给{words}的付款", expected,
                         {**OUT, "payee": term, "when": "5月"}, reverse=[6] if expected == [3] else [])
        if expected == [1, 4]:
            assert {r[4] for r in result["rows"]} == {ROWS[0]["对方账号"], ROWS[3]["对方账号"]}
            assert "收款方：" + MERCHANT in result["title"]
    for label, expected in [("合成四季0021商行", [6]), ("账号0021", [5])]:
        compare(client, desktop, case, f"5月来自{label}的收款", expected, {**IN, "payer": "0021", "when": "5月"},
                reverse=[3] if expected == [6] else [])


def test_unstated_currency_is_qualified_only_for_eligible_rows(client, desktop, database, make_case):
    rows = ROWS + [payment(7, 9, "47.38", "EUR", "6230000000000027", "合成北山"),
                   payment(8, 4, "64.21", "EUR", "6230000000000027", "合成北山"),
                   payment(9, 9, "83.46", "EUR", "6230000000000027", "合成北山", way="入")]
    case, ids, _ = load(client, database, make_case, rows, drawn=(1, 7, 8, 9))
    for uid, value in zip(ids[6:], [None, "", None]):
        database.x("update flows set currency=? where id=? and case_id=?", [value, uid, case])
    reopen(database, case)
    db = case_database.snapshot(case).connection
    assert db.execute("select count(*) from ledger_rows where nullif(trim(currency),'') is null").fetchone() == (3,)
    for words in ("人民币和美元", "非港币"):
        question = f"画布上5月1日和5月9日的{words}付款"
        given = {**OUT, "when": "5月", "currency": "HKD"}
        with task(desktop, owner(client, case)) as key:
            reply = chat(desktop, key, question + "有几笔？", given)
            check_answer(reply, [1])
        with task(desktop, owner(client, case)) as key:
            result = export(desktop, key, "把" + question + "导出到 result.xlsx", conditions=given, each=True)
            check(result, [1])
        for text in (reply, "".join(result["notes"])):
            assert text.count("另有 1 笔 未写币种 47.38 原件没有写明币种，不能确定是否符合，没有计入。") == 1, text
            assert "64.21" not in text and "83.46" not in text


def test_previous_result_is_bounded_to_a_fresh_answer(client, desktop, database, make_case):
    case, ids, source = load(client, database, make_case)

    def first(words, expected):
        selected = owner(client, case)
        with task(desktop, selected) as key:
            check_answer(chat(desktop, key, words, OUT), expected)
        return {**selected, "generation": 2}

    def denied(selected, words="把刚才查到的这一笔付款逐笔导出到 result.xlsx"):
        with task(desktop, selected) as key:
            reply = export(desktop, key, words, conditions=OUT, each=True)
            assert set(reply) == {"refused"} and "上一次" in reply["refused"], reply
            for name, args in [("query", {"sql": "select flow_no,trade_no,amount from ledger_rows"}),
                               ("summary", OUT), ("answer", {"text": "[[R1]]"})]:
                result = tool(desktop, key, words, name, args)
                assert "上一次" in str(result) and "SYN-18" not in str(result)

    drawing = "只算画布上的付款，一共几笔、多少钱？"
    for words, count, expected in [(drawing, "一", [1]), ("只看美元和港币的付款有几笔？", "两", [2, 3])]:
        with task(desktop, first(words, expected)) as key:
            question = f"只把刚才查到的这{count}笔付款逐笔导出到 result.xlsx"
            check(export(desktop, key, question, conditions=OUT), expected)
        with task(desktop, first(words, expected)) as key:
            check_answer(chat(desktop, key, f"刚才这{count}笔付款的明细呢？", OUT), expected)

    denied(owner(client, case))
    denied(first(drawing, [1]), "把刚才查到的这两笔付款逐笔导出到 result.xlsx")
    denied(dict(first(drawing, [1]), generation=4), "把上一问的结果逐笔导出到 result.xlsx")
    other = create_canvas(client, case, "Independent canvas")
    old = first(drawing, [1])
    with task(desktop, dict(old, canvasId=str(other))) as key:
        check(export(desktop, key, "把本方付款导出到 result.xlsx", conditions=OUT, each=True), [1, 2, 3, 4])
    denied(old)
    old = first(drawing, [1])
    with task(desktop, old) as key:
        with task(desktop, dict(old, generation=3)) as newer:
            check(export(desktop, newer, "把本方付款导出到 result.xlsx", conditions=OUT, each=True), [1, 2, 3, 4])
        send(desktop, {"method": "tools/call", "grant": key, "params": {
            "name": "case_db_export", "question": "把刚才查到的这笔付款导出到 result.xlsx",
            "arguments": {"conditions": OUT}}}, 409)
    fresh = first(drawing, [1])
    with task(desktop, fresh) as key:
        check(export(desktop, key, "把本方的全部付款导出到 result.xlsx", conditions=OUT, each=True), [1, 2, 3, 4])
    stale = first(drawing, [1])
    for method in ("POST", "DELETE"):
        assert client.request(method, "/api/track", json={"case_id": case, "flow_ids": [ids[1]]}).is_success
    assert analysis_snapshot.revision(case) == stale["revision"]
    denied(stale)
    changed = first(drawing, [1])
    assert withdraw(client, case, source) == 200
    assert analysis_snapshot.revision(case) != changed["revision"]
    denied(dict(changed, revision=analysis_snapshot.revision(case)))


def test_ordinary_writer_cannot_retry_for_an_unrequested_direction(client, desktop, database, make_case):
    case, _, _ = load(client, database, make_case)
    for phrase, expected in [
        ("只看人民币的付款", [1, 4]), ("不含画布上的付款", [2, 3, 4]),
        ("画布外的非人民币付款", [2, 3]), ("只看5月1日和5月9日的付款", [1, 3, 4]),
        ("只看美元的收款", [5]), (f"摘要含『{MEMO}』的付款", [3]),
    ]:
        with task(desktop, owner(client, case)) as key:
            result = export(desktop, key, "把" + phrase + "逐笔导出到 result.xlsx",
                            conditions={**OUT, "currency": "CNY"})
            check(result, expected)
            assert not {"split", "right", "refused"} & result.keys()


def test_separate_conditions_cannot_be_collapsed_into_one_file(client, desktop, database, make_case):
    case, _, _ = load(client, database, make_case)
    for words, gap in [
        ("把5月1日和5月9日的付款分别", "日期"), ("5月1日的付款和5月9日的付款分别", "日期"),
        ("5月1日付了多少？5月9日付了多少？", "日期"), ("人民币付款多少，美元收款多少？", "币种"),
        ("只看人民币和火星币的付款", "币种"), ("人民币和ZZZZ的付款", "币种"),
        ("只看画布上和画布外的付款各多少", "画布"),
    ]:
        with task(desktop, owner(client, case)) as key:
            result = export(desktop, key, words + "导出到 result.xlsx", conditions={**OUT, "when": "5月1日"}, each=True)
            assert set(result) == {"refused"} and gap in result["refused"], result
    with task(desktop, owner(client, case)) as key:
        text = chat(desktop, key, "人民币付款多少，美元收款多少？", {**OUT, "currency": "CNY"}, {**IN, "currency": "USD"})
        assert "付款方：本方；币种：CNY" in text and "收款方：本方；币种：USD" in text
        first, second = text.split("**收款方：本方；币种：USD**")
        assert Counter(re.findall(r"SYN-18\d{2}", first.partition("反过来看")[0])) == Counter(["SYN-1801", "SYN-1804"])
        assert Counter(re.findall(r"SYN-18\d{2}", second.partition("反过来看")[0])) == Counter(["SYN-1805"])
        assert "不能直接当作答案" not in text and "CNY 50.05" in first and "USD 50.05" in second


def test_paginated_complement_rechecks_the_question_and_membership(client, desktop, database, make_case):
    rows = [payment(n, 1 + n % 9, f"{n}.03", "USD" if n % 4 == 0 else "CNY", NEIGHBOR, "合成远山", "合成附言" * 185)
            for n in range(1, 61)]
    case, ids, _ = load(client, database, make_case, rows, drawn=(1, 2, 3))
    selected = owner(client, case)
    question = "把画布外不含美元的付款逐笔导出到 result.xlsx"
    expected = [(r["交易流水号"], r["交易金额"]) for r in rows[3:] if r["交易币种"] == "CNY"]
    for action in ("complete", "change", "round trip"):
        with task(desktop, selected) as key:
            page = export(desktop, key, question, conditions=OUT, each=True)
            assert "refused" not in page, page
            assert page["more"] and page["count"] == page["payment_count"] == len(expected)
            assert sum(Decimal(r[-1]) for r in page["sums"]) == sum(Decimal(a) for _, a in expected)
            if action == "change":
                changed = export(desktop, key, "把画布上的美元付款导出到 result.xlsx", next=True)
                assert set(changed) == {"refused"} and "范围" in changed["refused"]
            elif action == "round trip":
                for method in ("POST", "DELETE"):
                    assert client.request(method, "/api/track", json={"case_id": case, "flow_ids": [ids[-1]]}).is_success
                result = desktop.post(PATH, json={"method": "tools/call", "grant": key, "params": {
                    "name": "case_db_export", "question": question, "arguments": {"next": True}}})
                assert result.status_code == 409
            else:
                all_rows = list(page["rows"])
                while page["more"]:
                    page = export(desktop, key, question, next=True)
                    all_rows.extend(page["rows"])
                assert sorted((r[8], r[6]) for r in all_rows) == sorted(expected)


@pytest.mark.parametrize("phrase", [
    "把本方付款逐笔导出到画布上的美元和人民币.xlsx",
    "把本方付款逐笔导出到‘画布外的CHF、美元.xlsx’",
    "把『画布上的人民币和美元.csv』里的付款导出至「画布外的CHF.xlsx」",
    "把本方付款导出到 result.xlsx，工作表名为『画布外，非人民币，5月1日和5月9日』",
    "把本方付款导出到 result.xlsx，标题写作 '画布上的美元和人民币'",
    "本方摘要含“画布外不含美元的付款.csv”的付款",
    "摘要含「上一次查到的两笔付款，5月1日和5月9日」的本方付款",
    "付给账号 ABC 的付款", "只看户名『合成美元和人民币商行』的付款",
])
def test_no_scope_is_read_out_of_a_literal_file_or_party(phrase):
    facts = canvas_flows.Facts()
    facts.ask(phrase)
    scope = canvas_kept.selection(facts)
    assert not (scope.drawing or scope.currency or scope.days or scope.issue or scope.separate), scope


@pytest.mark.parametrize("phrase, codes, excluded", [
    ("只看人民币和RMB和CNY的付款", ("CNY",), False),
    ("只看RMB / US$ / HK$的付款", ("CNY", "HKD", "USD"), False),
    ("不包括美金、港纸以及瑞士法郎的付款", ("CHF", "HKD", "USD"), True),
    ("剔除人民币和XBT和JPY的付款", ("CNY", "JPY", "XBT"), True),
    ("除人民币和美元以外的付款", ("CNY", "USD"), True),
    ("只看USD和CAD和ZZZ的付款", ("CAD", "USD", "ZZZ"), False),
])
def test_every_currency_has_the_same_polarity(phrase, codes, excluded):
    facts = canvas_flows.Facts()
    facts.ask(phrase)
    scope = canvas_kept.selection(facts)
    assert not scope.issue and scope.codes == codes and scope.currency.excluded is excluded, scope


def test_scope_cannot_change_between_read_and_answer(client, desktop, database, make_case):
    case, _, _ = load(client, database, make_case)
    with task(desktop, owner(client, case)) as key:
        text = tool(desktop, key, "只看画布上的付款", "summary", OUT)["content"][0]["text"]
        assert "SYN-1801" in text and "SYN-1802" not in text
        for question in ("只看画布外的付款", "只看美元的付款"):
            reply = tool(desktop, key, question, "answer", {"text": "[[R1]]"})["content"][0]["text"]
            assert "范围" in reply and "SYN-18" not in reply and "10.01" not in reply


def test_legacy_code_in_a_closed_list_and_an_empty_drawing(client, desktop, database, make_case):
    case, ids, _ = load(client, database, make_case, drawn=())
    database.x("update flows set currency='XBT' where id=? and case_id=?", [ids[1], case])
    reopen(database, case)
    for words, rows, sums in [
        ("画布外只看人民币和XBT", [1, 2, 4], {"CNY": "50.05", "XBT": "20.02"}),
        ("不含港元及XBT", [1, 4], {"CNY": "50.05"}),
    ]:
        with task(desktop, owner(client, case)) as key:
            result = export(desktop, key, f"把{words}的付款逐笔导出到 result.xlsx", conditions=OUT)
            assert result["count"] == result["payment_count"] == len(rows)
            assert [r[8] for r in result["rows"]] == [ROWS[i - 1]["交易流水号"] for i in rows]
            assert {s[-3]: s[-1] for s in result["sums"]} == sums
    with task(desktop, owner(client, case)) as key:
        missing = export(desktop, key, "把只看画布上的本方付款导出到 result.xlsx", conditions=OUT)
        assert missing["empty"] and "画布上没有流水" in missing["refused"] and "rows" not in missing


def test_numbered_holder_intersects_other_predicates(client, desktop, database, make_case):
    # A different account with a longer name matches both the digits and the shorter merchant prefix.
    rows = ROWS + [payment(7, 9, "96.75", "CNY", "6230000000000099", MERCHANT + "分店")]
    case, _, _ = load(client, database, make_case, rows)
    for words in (f"5月给{MERCHANT}的付款", f"不含美元的5月付给{MERCHANT}的付款",
                  f"5月1日和5月9日付给{MERCHANT}的付款"):
        compare(client, desktop, case, words, [1, 4], {**OUT, "payee": NEIGHBOR, "when": "5月"})
