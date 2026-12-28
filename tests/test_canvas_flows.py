"""Who paid whom, told by the program alone. Synthetic books with independent sums."""
from datetime import date
from decimal import Decimal
import io
import re
import zipfile

from openpyxl import Workbook
import pytest

from app import analysis_snapshot
from app.services import canvas_answer, canvas_dates, canvas_flows, case_database, case_database_review as review
from test_canvas_questions import NOTE_ROWS, OWN, PEERS, ROWS, total
from test_automatic_table_import import complete, preview
from test_event_import import csv_rows
from test_folder_evidence import accepted


def book(client, make_case, rows=ROWS):
    cid = make_case("Synthetic flows")
    files = {}
    for number, (name, when, way, peer, amount, currency, summary) in enumerate(rows, 1):
        payer, payee = (OWN, PEERS[peer]) if way == "出" else (PEERS[peer], OWN)
        files.setdefault(name, []).append({
            "交易流水号": f"SYN{number:04}", "交易时间": when, "本方账号": OWN[0], "本方户名": OWN[1],
            "付款账号": payer[0], "付款人名称": payer[1], "收款账号": payee[0], "收款人名称": payee[1],
            "交易金额": amount, "交易币种": currency, "摘要": summary})
    _, result = accepted(client, cid, [(name, csv_rows(lines)) for name, lines in files.items()], scope_bank=None)
    assert result["ok"] == len(rows)
    return cid


@pytest.fixture
def ask(client, make_case):
    cid = book(client, make_case)
    opened = []

    class Asked:
        def __init__(self):
            self.facts, self.case = canvas_flows.Facts(), cid
            scope = {"case_id": cid, "canvas_id": 0, "session_id": "synthetic", "generation": 1,
                     "analysis_revision": analysis_snapshot.revision(cid)}
            self.tools = {t.name.removeprefix("case_db_").removeprefix("case_"): t for t in review.for_canvas(scope, lambda: True, self.facts, opened.append)}

        def __call__(self, **given):
            return self.tools["summary"].run(given)[0]

        def query(self, sql):
            return self.tools["query"].run({"sql": sql})[0]

        def answer(self, text):
            return canvas_answer.answer(self.facts, text)

    Asked.opened = opened
    yield Asked
    case_database.release(cid)


def money(value):
    return format(value, ",.2f")


def test_totals_name_both_sides_and_keep_currencies_apart(ask):
    text = ask()()
    assert f"| 合成甲 | 4 个对方 | CNY | 8 | {money(total(way='出'))} |" in text
    assert f"| 3 个对方 | 合成甲 | CNY | 4 | {money(total(way='入'))} |" in text
    assert "| 合成甲 | 合成丁 | USD | 1 | 3,000.00 |" in text and "| 合成丁 | 合成甲 | USD | 1 | 700.00 |" in text
    assert "共 14 笔（付出 9 笔，收入 5 笔）" in text
    text = ask()(payer="本方", by="对方")
    assert f"收本方钱最多的：合成戊咨询，CNY {money(total(way='出', peer='戊'))}" in text
    text = ask()(payee="合成甲", by="对方")
    assert "付给本方钱最多的：合成乙商贸，CNY 71,000.00" in text and "| 合成甲 | 合成" not in text
    text = ask()(party="合成乙商贸")
    assert "| 合成甲 | 合成乙商贸 | CNY | 2 | 16,666.67 |" in text and "| 合成乙商贸 | 合成甲 | CNY | 2 | 71,000.00 |" in text


def test_conditions(ask):
    assert f"| {money(total(way='出', time='2026-03'))} |" in ask()(payer="本方", when="三月")
    assert "| 2026-03 | 合成甲 | 3 个对方 | CNY | 3 | 5,461.25 |" in ask()(payer="本方", by="月份")
    text = ask()(clock_from="19:00", order="时间从早到晚")
    assert text.count("SYN") == 2 and "SYN0008" in text and "SYN0014" in text
    text = ask()(over="10000", order="金额从大到小")
    assert [text.index(x) for x in ("50,000.00 |", "36,500.00 |", "21,000.00 |", "12,345.67 |")] == sorted(
        text.index(x) for x in ("50,000.00 |", "36,500.00 |", "21,000.00 |", "12,345.67 |"))
    assert "SYN0003" not in ask()(over="8000", order="金额从大到小") and "SYN0003" in ask()(at_least="8000", order="金额从大到小")
    # The largest of each currency, never one across them.
    text = ask()(payer="本方", order="金额从大到小", limit=1)
    assert "SYN0007" in text and "SYN0009" in text and text.count("SYN") == 2
    assert "SYN0014" in ask()(order="时间从晚到早", limit=1)


def test_a_trade_number_is_found_and_its_original_read(ask):
    asked = ask()
    text = asked(trade_no="syn0009", original=True)
    assert "| 合成甲 | 合成丁 | USD | 3,000.00 | 境外汇款 | SYN0009 | 二月.csv 第 5 行 |" in text  # Of a folder, the path within it.
    assert "原件 二月.csv 第 5 行原格" in text and "= 3000.00" in text and "= USD" in text
    assert len(asked.opened) == 1


def test_a_place_is_written_with_the_files_own_name_and_opens_that_record(client, database, make_case):
    cid = make_case("Synthetic originals")
    def rows(*numbers):
        return [{"交易流水号": f"SYN-{n}", "交易时间": f"2026-03-0{n} 09:00:00", "本方账号": "SYN-A", "付款账号": "SYN-A",
                 "收款账号": "SYN-B", "交易金额": f"{n}.00", "交易币种": "CNY"} for n in numbers]
    book, packed = Workbook(), io.BytesIO()
    for sheet, number in ((book.active, 3), (book.create_sheet(), 4)):
        sheet.title = f"表{number}"
        sheet.append(list(rows(1)[0]))
        sheet.append(list(rows(number)[0].values()))
    sheets = io.BytesIO()
    book.save(sheets)
    with zipfile.ZipFile(packed, "w") as archive:
        # A name written in GB18030 without the UTF-8 mark, as Windows archivers do.
        archive.writestr("in-side.csv", csv_rows(rows(5)))
    packed = packed.getvalue().replace(b"in-side.csv", "内/成员.csv".encode("gb18030"))
    for name, content in (("林_[合成].csv", csv_rows(rows(1, 2))), ("两表.xlsx", sheets.getvalue()), ("反馈.zip", packed)):
        done = complete(client, cid, preview(client, cid, content, name))
        assert done["stage"] == "done", done
    flows = {row["trade_no"]: row["id"] for row in database.q_raw("select id,trade_no from flows where case_id=?", [cid])}
    tool = canvas_flows.Flows(canvas_flows.Facts(), print)
    try:
        told = tool.read(case_database.snapshot(cid), {"order": "时间从早到晚"})
        places = {1: "林_[合成].csv 第 2 行", 2: "林_[合成].csv 第 3 行", 3: "两表.xlsx · 表3 第 2 行", 4: "两表.xlsx · 表4 第 2 行",
                  5: "反馈.zip · 内/成员.csv 第 2 行"}
        for number, place in places.items():
            # The model reads the words, the person can open them.
            assert f"| SYN-{number} | {place} |" in told
            escaped = place.replace("_", "\\_").replace("[", "\\[").replace("]", "\\]")
            assert f"| SYN-{number} | [{escaped}](ftrow:{flows[f'SYN-{number}']}) |" in tool.facts.blocks[0]
        assert "ftrow" not in told
        assert "共 2 笔" in tool.read(case_database.snapshot(cid), {"file": "林_[合成]"})
        assert "原件 林_[合成].csv 第 2 行原格" in tool.read(case_database.snapshot(cid), {"trade_no": "SYN-1", "original": True})
    finally:
        case_database.release(cid)


@pytest.mark.parametrize("question, given, first", [
    ("合成甲付出去最大的一笔是哪笔？", {"order": "金额从大到小"}, ["CNY 金额最大的一笔**：", "USD 金额最大的一笔**："]),
    ("最早的一笔是哪天？", {"order": "时间从早到晚"}, ["最早的一笔**：2026-01-05"]),
    ("合成甲付出去多少？", {"order": "金额从大到小"}, [])])
def test_the_one_asked_for_is_named_before_the_list(ask, question, given, first):
    asked = ask()
    asked.facts.question = question
    asked(payer="本方", limit=1, **given)
    asked(payer="本方", limit=5, **given)
    shown = asked.answer("[[R1]]")
    assert shown.count("的一笔**：") == len(first)
    for words in first:
        assert words in shown and shown.index(words) < shown.index("| 付款方 |")  # Before every table.
    # The longer list has all of the shorter one, which is not told twice.
    assert shown.count("原件位置") == 1


@pytest.mark.parametrize("question,named", [("本方最近转出去几笔？", 0), ("本方最近一笔转给了谁？", 1)])
def test_how_many_of_late_is_not_which_was_last(ask, question, named):
    asked = ask()
    asked.facts.question = question
    assert asked(payer="本方").count("**最晚的一笔**") == named


def test_one_of_several_alike_is_not_named_as_the_only_one(client, make_case):
    cid = make_case("Synthetic ties")
    accepted(client, cid, [("a.csv", csv_rows([
        {"交易流水号": f"SYN-{n}", "交易时间": f"2026-03-0{n} 09:00:00", "本方账号": "SYN-A", "付款账号": "SYN-A", "收款账号": "SYN-B",
         "交易金额": amount, "交易币种": "CNY"} for n, amount in enumerate(("5.00", "9.00", "9.00"), 1)]))], scope_bank=None)
    tool = canvas_flows.Flows(canvas_flows.Facts(question="最大的一笔是哪笔？"), print)
    text = tool.read(case_database.snapshot(cid), {"order": "金额从大到小", "limit": 1})
    assert "**CNY 金额最大的有 2 笔，金额相同**，其中一笔：2026-03-02 09:00:00，" in text and "的一笔**" not in text
    case_database.release(cid)


def _taken(client, cid, files):
    accepted(client, cid, [(name, csv_rows([
        {"交易流水号": number, "交易时间": when, "本方账号": "SYN-A", "付款账号": "SYN-A", "收款账号": "SYN-B",
         "交易金额": amount, "交易币种": "CNY"} for number, when, amount in rows])) for name, rows in files.items()], scope_bank=None)
    return case_database.snapshot(cid)


@pytest.mark.parametrize("question,order,said", [
    ("最早的一笔是哪笔？", "时间从早到晚", "**最早的在 2026-03-01**，当天有 2 笔，其中 1 笔时刻不明，分不出先后。"),
    ("最晚的一笔是哪笔？", "时间从晚到早", "**最晚的一笔**：2026-03-05（时刻不明），"),
])
def test_a_day_without_its_hour_is_not_told_as_midnight(client, make_case, question, order, said):
    cid = make_case("Synthetic hours")
    snap = _taken(client, cid, {"a.csv": [("SYN-1", "2026-03-01 08:00:00", "9.00"), ("SYN-2", "2026-03-04 00:00:00", "8.00")],
                                "b.csv": [("SYN-3", "2026-03-01", "7.00"), ("SYN-4", "2026-03-05", "6.00")]})
    tool = canvas_flows.Flows(canvas_flows.Facts(question=question), print)
    text = tool.read(snap, {"order": order, "limit": 1})
    assert said in text and text.count("**最") == 1
    case_database.release(cid)


@pytest.mark.parametrize("most,order", [("最早", "时间从早到晚"), ("最晚", "时间从晚到早")])
def test_a_minute_without_seconds_competes_beyond_the_list_limit(client, make_case, monkeypatch, most, order):
    monkeypatch.setattr(case_database, "LARGE", 0)  # A deferred clock may belong to the row outside the list.
    cid = make_case("Synthetic minute order")
    snap = _taken(client, cid, {"a.csv": [("SYN-1", "2026-03-01 09:15", "9.00")],
                                "b.csv": [("SYN-2", "2026-03-01 09:15:30", "8.00")]})
    try:
        tool = canvas_flows.Flows(canvas_flows.Facts(question=f"{most}的一笔是哪笔？"), print)
        text = tool.read(snap, {"order": order, "limit": 1})
        shown = canvas_answer.answer(tool.facts, "[[R1]]")
        for answer in (text, shown):
            assert f"**{most}的在 2026-03-01 09:15**，这一分钟有 2 笔，其中 1 笔只记到分，分不出先后。" in answer
            assert "的一笔**" not in answer and "另有 1 笔未列" in answer
            assert "09:15:00" not in answer
    finally:
        case_database.release(cid)


def test_first_and_last_use_only_the_selected_minute_and_its_written_precision(client, make_case):
    cid = book(client, make_case, [
        ("a.csv", "2026-03-01 09:15", "出", "乙", "9.00", "USD", "合成"),
        ("a.csv", "2026-03-01 09:15:00", "出", "丙", "8.00", "CNY", "合成"),
        ("a.csv", "2026-03-01 09:15:30", "出", "丁", "7.00", "CNY", "合成"),
        ("a.csv", "2026-03-01 09:14:59", "出", "戊", "6.00", "CNY", "合成"),
        ("a.csv", "2026-03-01 09:16:00", "出", "戊", "5.00", "CNY", "合成")])
    snap = case_database.snapshot(cid)
    try:
        for most, edge, exact in (("最早", "09:14:59", "09:15:00"), ("最晚", "09:16:00", "09:15:30")):
            def read(**filters):
                tool = canvas_flows.Flows(canvas_flows.Facts(question=f"{most}的一笔是哪笔？"), print)
                return tool.read(snap, {"limit": 1, **filters})

            assert f"**{most}的一笔**：2026-03-01 {edge}，" in read()
            assert f"**{most}的一笔**：2026-03-01 {exact}，" in read(currency="CNY", at_least="7")
            assert f"**{most}的一笔**：2026-03-01 09:15（只记到分），" in read(currency="USD")
            assert "这一分钟有 3 笔，其中 1 笔只记到分，分不出先后。" in read(at_least="7")
    finally:
        case_database.release(cid)


def test_day_uncertainty_precedes_minute_uncertainty_and_explicit_ties_stay_tied(client, make_case):
    cid = make_case("Synthetic nested clocks")
    snap = _taken(client, cid, {
        "day.csv": [("SYN-1", "2026-03-01", "9.00")],
        "minute.csv": [("SYN-2", "2026-03-01 09:15", "8.00"), ("SYN-3", "2026-03-01 09:15", "7.00")],
        "second.csv": [("SYN-4", "2026-03-01 09:15:00", "6.00"), ("SYN-5", "2026-03-01 09:15:00", "5.00")]})
    try:
        def read(**filters):
            tool = canvas_flows.Flows(canvas_flows.Facts(question="最晚的一笔是哪笔？"), print)
            return tool.read(snap, {"limit": 1, **filters})

        assert "当天有 5 笔，其中 1 笔时刻不明，分不出先后。" in read()
        assert "这一分钟有 2 笔，其中 2 笔只记到分，分不出先后。" in read(file="minute.csv")
        assert "**最晚的有 2 笔，时间相同**，其中一笔：2026-03-01 09:15:00，" in read(file="second.csv")
    finally:
        case_database.release(cid)


def _ordered_answer(snap, most, limit=1, **filters):
    tool = canvas_flows.Flows(canvas_flows.Facts(question=f"{most}的一笔是哪笔？"), print)
    tool.read(snap, {"limit": limit, **filters})
    return canvas_answer.answer(tool.facts, "[[R1]]")


def test_limited_clock_evidence_does_not_supply_a_zero_second(client, make_case):
    from test_direction_recheck import csv_bytes

    cid = make_case("Synthetic limited clocks")
    payload = csv_bytes(
        ["交易流水号", "交易时间", *(["记账时间"] * 9), "本方账号", "付款账号", "收款账号", "交易金额", "交易币种"],
        ("SYN-LIMITED-1", "2026-07-05 09:15", *(["2026-07-06 01:02:03"] * 9), "SYN-A", "SYN-A", "SYN-B", "0.50", "CNY"))
    upload = preview(client, cid, payload)
    assert complete(client, cid, upload)["result"]["ok"] == 1
    records = client.get(f"/api/v1/cases/{cid}/imports/{upload['import_id']}/records").json()["items"]
    [record] = [r for r in records if r["disposition"] == "imported"]
    assert record["details"]["source_time_evidence_limited"] == "true"
    snap = _taken(client, cid, {"other.csv": [("SYN-2", "2026-07-05 09:15:30", "8.00")]})
    try:
        for most in ("最早", "最晚"):
            answer = _ordered_answer(snap, most)
            assert f"**{most}的在 2026-07-05 09:15**，这一分钟有 2 笔，其中 1 笔秒数不明，分不出先后。" in answer
            assert "的一笔**" not in answer and "09:15:00" not in answer and "另有 1 笔未列" in answer
            alone = _ordered_answer(snap, most, trade_no="SYN-LIMITED-1")
            assert f"**{most}的一笔**：2026-07-05 09:15（秒数不明）" in alone
    finally:
        case_database.release(cid)


def test_zoned_times_compare_instants_and_still_show_the_original_offsets(client, make_case):
    cid = make_case("Synthetic instants")
    snap = _taken(client, cid, {"zoned.csv": [
        ("SYN-EARLY-1", "2026-07-05 10:00:00+08:00", "9.00"),
        ("SYN-LATE-2", "2026-07-05 03:00:00Z", "8.00")]})
    try:
        for most, wall, trade, other in (("最早", "10:00:00+08:00", "SYN-EARLY-1", "SYN-LATE-2"),
                                          ("最晚", "03:00:00Z", "SYN-LATE-2", "SYN-EARLY-1")):
            answer = _ordered_answer(snap, most)
            assert trade in answer and other not in answer
            assert f"**{most}的一笔**：2026-07-05 {wall}，" in answer
            shown = _ordered_answer(snap, most, limit=2)
            assert shown.index(trade) < shown.index(other)
            assert "10:00:00+08:00" in shown and "03:00:00Z" in shown
    finally:
        case_database.release(cid)


def test_mixed_clocks_outside_the_limit_prevent_a_first_or_last_claim(client, make_case):
    cid = make_case("Synthetic mixed clock domains")
    snap = _taken(client, cid, {"a.csv": [("SYN-ZONE-2", "2026-07-05 10:00:00+08:00", "9.00")],
                                "b.csv": [("SYN-LOCAL-1", "2026-07-05 03:00:00", "8.00")]})
    try:
        for most in ("最早", "最晚"):
            answer = _ordered_answer(snap, most)
            assert "有的流水写明了时区，有的没有，分不出先后" in answer
            assert f"**{most}" not in answer and "另有 1 笔未列" in answer
            assert "SYN-ZONE-2" in answer and "SYN-LOCAL-1" not in answer
            assert f"**{most}的一笔**：2026-07-05 03:00:00，" in _ordered_answer(snap, most, file="b.csv")
    finally:
        case_database.release(cid)


def test_same_utc_instant_across_source_days_ties_and_microseconds_decide(client, make_case):
    cid = make_case("Synthetic calendar boundary")
    snap = _taken(client, cid, {"a.csv": [("SYN-3", "2026-07-06 00:15:30+08:00", "9.00"),
                                          ("SYN-4", "2026-07-05 16:15:29.999999Z", "6.00")],
                                "b.csv": [("SYN-1", "2026-07-05 16:15:30Z", "8.00"),
                                          ("SYN-2", "2026-07-05 11:15:30-05:00", "7.00")]})
    try:
        answer = _ordered_answer(snap, "最晚", limit=4)
        assert "**最晚的有 3 笔，时间相同**" in answer and "2026-07-06 00:15:30+08:00" in answer
        assert "2026-07-05 11:15:30-05:00" in answer
        assert "**最早的一笔**：2026-07-05 16:15:29.999999Z，" in _ordered_answer(snap, "最早")
    finally:
        case_database.release(cid)


def test_the_largest_few_are_not_lost_in_a_longer_list_by_time(client, make_case):
    cid = make_case("Synthetic orders")
    snap = _taken(client, cid, {"a.csv": [(f"SYN-{n}", f"2026-03-{n:02} 09:00:00", f"{1000 + n if n in (3, 6) else n}.00") for n in range(1, 13)]})
    for longer, tables in (({"order": "时间从早到晚", "limit": 8}, 2), ({"order": "时间从早到晚", "limit": 20}, 2), ({"order": "金额从大到小", "limit": 8}, 1)):
        tool = canvas_flows.Flows(canvas_flows.Facts(question="金额排前两名的是哪几笔？"), print)
        for given in ({"order": "金额从大到小", "limit": 2}, longer):
            tool.read(snap, given)
        assert canvas_answer.answer(tool.facts, "[[R1]]").count("原件位置") == tables, longer
    case_database.release(cid)


def test_the_pair_asked_for_stays_first_when_a_longer_list_takes_it_in(ask):
    asked = ask()
    asked.facts.question = "合成甲付给合成戊咨询多少？"
    for limit in (1, 5):
        asked(payer="合成甲", payee="合成戊咨询", order="金额从大到小", limit=limit)
    assert asked.facts.first
    for given in ({"over": "1000"}, {"under": "3000"}, {"over": "2000"}, {"currency": "USD"}):
        asked(**given)
    shown = asked.answer(f"[[R{len(asked.facts.blocks)}]]")
    assert shown.startswith("**付款方：合成甲；收款方：合成戊咨询**"), shown[:200]


def test_a_file_name_is_no_link_of_its_own(client, make_case):
    cid = make_case("Synthetic names")
    row = {"交易流水号": "SYN-1", "交易时间": "2026-03-01 08:00:00", "本方账号": "SYN-A", "付款账号": "SYN-A", "收款账号": "SYN-B",
           "交易金额": "9.00", "交易币种": "CNY"}
    complete(client, cid, preview(client, cid, csv_rows([row]), "[点此](https:e.example)流水.csv"))
    snap = case_database.snapshot(cid)
    tool = canvas_flows.Flows(canvas_flows.Facts(), print)
    tool.read(snap, {"trade_no": "SYN-1", "original": True})
    assert "原格：" in tool.facts.blocks[0] and not re.search(r"(?<!\\)\]\((?!ftrow:\d+\))", tool.facts.blocks[0])
    assert canvas_answer.answer(tool.facts, "[点此](ftrow:9)", True).endswith("点此")
    case_database.release(cid)


def test_same_amount_out_and_back(ask):
    text = ask()(by="同额往返")
    assert "有 2 对" in text and "合成甲 付给 合成丁 | 2026-01-09 14:02:41 | 合成丁 付给 合成甲 | 2026-03-19 17:30:45" in text
    assert text.index("合成丁 付给 合成甲") < text.index("合成戊咨询 付给 合成甲")


def test_nothing_found_and_a_name_the_case_has_not(ask):
    asked = ask()
    text = asked(payer="本方", payee="合成己")
    assert "没有查到符合条件的流水" in text and "没有出现“合成己”" in text
    assert asked.answer("合成丙物流（3 笔，共 4670.25 CNY）") == text.split("\n\n以上结果")[0]


def test_a_condition_that_cannot_be_read_is_answered(ask):
    asked = ask()
    for given in ({"payer": "本方", "payee": "他"}, {"when": "周二"}, {"when": "最近"}, {"over": "一万"}, {"by": "随便"}, {"amount": "1"}, {"limit": "3"}):
        assert asked.tools["summary"].run(given)[1]["numbers"] == {"refused": 1}, given


def test_one_account_with_and_without_a_name_is_one_party_and_one_name_on_two_accounts_is_not(client, make_case):
    cid = make_case("Synthetic parties")
    rows = [{"交易流水号": f"SYN-{n}", "交易时间": f"2026-01-0{n} 09:00:00", "本方账号": "SYN-A", "付款账号": "SYN-A",
             "收款账号": account, "收款人名称": name, "交易金额": amount, "交易币种": "CNY"}
            for n, (account, name, amount) in enumerate([
                ("SYN-1", "合成同名", "60.00"), ("SYN-1", "", "50.00"), ("SYN-2", "合成同名", "70.00"), ("SYN-3", "", "100.00")], 1)]
    accepted(client, cid, [("a.csv", csv_rows(rows))], scope_bank=None)
    tool = canvas_flows.Flows(canvas_flows.Facts(), lambda source: None)
    text = tool.read(case_database.snapshot(cid), {"money": list(canvas_flows.MONEY)[0], "by": "对方"})
    print(text)
    assert "收本方钱最多的：合成同名（SYN-1），CNY 110.00" in text and "| SYN-A | 合成同名（SYN-2） | CNY | 1 | 70.00 |" in text
    assert "| SYN-A | SYN-3 | CNY | 1 | 100.00 |" in text and "同名的不同账户分开列" in text
    case_database.release(cid)


def test_names_are_matched_as_written(ask):
    for value in ("%", "_", "' or 1=1 --", "合成甲' or '1'='1"):
        assert "没有查到" in ask()(payer=value)


# What the model wrote in the runs that failed, and what the review got past a check of its sentences.
WRONG = [
    "收钱最多的是合成乙商贸，共收到 71,000.00 CNY。", "合成丁打过 2 笔钱给合成甲，共 8,700 元。",
    "他给合成丁转了 700 美元。", "合成丁付给本方 3,000.00 USD。", "他没有给合成丁转过钱。",
    "最大的一笔是 1,280.50 元，付给合成丙物流。", "最后一笔是 1,280.50 元。", "三月他付出 21,626.17 元。",
    "运费一共付出 36,500.00 元。", "他给合成丙物流转了 2 笔。", "付给合成丙物流的占全部支出的 80%。",
    "一共付出八十万元。", "合成丁涉嫌洗钱。",
]


@pytest.fixture
def full(ask):
    asked = ask()
    asked()
    asked(payer="本方", by="对方")
    asked(payee="本方", by="对方")
    asked(order="时间从早到晚", limit=20)
    asked(payer="本方", order="金额从大到小", limit=1)
    return asked


def test_what_the_model_says_of_the_books_is_not_shown(full):
    plain = full.answer("")
    assert "| 付款方 | 收款方 | 币种 |" in plain and {full.answer(text) for text in WRONG} == {plain}


def test_the_own_side_in_words(ask):
    paid, received = canvas_flows.MONEY
    text = ask()(money=paid, by="对方")
    assert "收本方钱最多的：合成戊咨询" in text and "反过来看，付给本方钱最多的：合成乙商贸，CNY 71,000.00" in text
    assert "| 合成乙商贸 | 合成甲 | CNY | 2 | 71,000.00 |" in ask()(money=received, payer="合成乙商贸")
    assert "| 合成乙商贸 |" not in ask()(money=paid, payer="合成甲", payee="合成丁")
    # Conditions that contradict each other are not guessed at: both directions are shown.
    for given in ({"money": received, "payee": "合成乙商贸"}, {"money": paid, "payer": "合成乙商贸"}):
        text = ask()(**given)
        assert "| 合成甲 | 合成乙商贸 | CNY | 2 | 16,666.67 |" in text and "| 合成乙商贸 | 合成甲 | CNY | 2 | 71,000.00 |" in text
    for given in ({"money": "出"}, {"summary": "支出"}):
        assert ask().tools["summary"].run(given)[1]["numbers"] == {"refused": 1}, given


SAID = ["他付给合成丁 700.00 USD。", "合成乙商贸最多。", "一共 3 笔。", "最后一笔在三月。", "合成丁没有还钱。", "他没有打过钱给合成丁。", "都还清了。", "两边金额一致。",
        "合成丁涉嫌洗钱。"]


def test_a_follow_up_that_reads_nothing_repeats_the_results_before(full):
    later = canvas_flows.Facts(earlier=full.facts)
    for said in SAID:
        text = canvas_answer.answer(later, said)
        assert canvas_answer.again(later, said) and text.startswith("这一问没有重新查账") and said not in text and "| 付款方 |" in text
        assert canvas_answer.answer(canvas_flows.Facts(), said).endswith("不能当作查账结果。")
    later.question = "谢谢你！"
    assert canvas_answer.answer(later, "不客气。") == "不客气。" and not canvas_answer.again(later, "不客气。")
    assert canvas_answer.answer(canvas_flows.Facts(), " ") == canvas_answer.NOTHING


def test_of_many_results_the_cited_are_shown_and_a_short_answer_leaves_none_out(full, ask):
    shown = full.answer("[[R3]]")
    assert shown.count("| 付款方 | 收款方 |") == 1 and "R3" not in shown
    asked = ask()
    asked(payer="本方"), asked(payee="本方")
    shown = asked.answer("[[R1]]")
    assert "**付款方：本方**" in shown and "**收款方：本方**" in shown


def test_what_an_answer_leaves_out_is_named(ask):
    asked = ask()
    asked(payer="本方", payee="合成丙物流"), asked(payer="本方", payee="合成己")
    shown = asked.answer("[[R1]]")
    assert "没有查到流水：付款方：本方；收款方：合成己。" in shown and "没有出现“合成己”" in shown and "4,731.25" in shown
    for name in ("合成乙商贸", "合成丁", "合成戊咨询"):
        asked(payer="本方", payee=name)
    for cited, left in (("[[R5]]", 3), ("", 1)):
        shown = asked.answer(cited)
        assert f"另有 {left} 项查到的结果没有列出：付款方：本方；收款方：合成丙物流" in shown


def test_a_free_query_beside_a_result_is_shown_too(ask):
    asked = ask()
    asked(payer="本方", payee="合成丙物流")
    asked.query("select flow_no from ledger_rows where summary='借款'")
    shown = asked.answer("[[R1]]")
    assert "4,731.25" in shown and "| 2026-01-09 | 合成甲 | 合成丁 | CNY | 8,000.00 |" in shown
    asked.query("select count(*) from ledger_rows")
    assert "flow_no" in canvas_answer.again(asked.facts, "") and "汇总数字" not in asked.answer("")
    asked(payer="本方", payee="合成戊咨询")
    assert not canvas_answer.again(asked.facts, "")

def test_an_answer_too_long_says_what_it_leaves_out(ask):
    asked = ask()
    asked()
    asked.facts.blocks += ["长" * 30_000, "多" * 30_000]
    shown = asked.answer("")
    assert "长" in shown and "多" * 200 not in shown and "另有 1 项查到的结果没有列出" in shown


@pytest.mark.parametrize("words, spans", [
    ("三月", ["2025-03-01 2025-03-31", "2026-03-01 2026-03-31"]), ("2026年3月份", ["2026-03-01 2026-03-31"]),
    ("2026-03-05", ["2026-03-05 2026-03-05"]), ("二〇二六年三月五日", ["2026-03-05 2026-03-05"]),
    ("2026年2月", ["2026-02-01 2026-02-28"]), ("2026 年 4 月 1 日到 4 月 15 日", ["2026-04-01 2026-04-15"]),
    ("2026年4月1日至15日", ["2026-04-01 2026-04-15"]), ("2025年12月到2月", ["2025-12-01 2026-02-28"]),
    ("2026-04-01 至 2026-04-15", ["2026-04-01 2026-04-15"]), ("2026年第一季度", ["2026-01-01 2026-03-31"]),
    ("2026年下半年", ["2026-07-01 2026-12-31"]), ("2026年三月底", ["2026-03-21 2026-03-31"]), ("2026", ["2026-01-01 2026-12-31"]),
    ("2026年2月以后", ["2026-02-01 2026-03-27"]), ("2026年2月之前", ["2025-06-01 2026-01-31"]),
    ("到2026年3月8日为止", ["2025-06-01 2026-03-08"]), ("2026年3月5日止", ["2025-06-01 2026-03-05"]),
    ("截至2026年3月5日", ["2025-06-01 2026-03-05"]), ("2026年3月5日前", ["2025-06-01 2026-03-04"]),
    ("2026年3月底前", ["2025-06-01 2026-03-31"]), ("2026年3月1日到3月8日为止", ["2026-03-01 2026-03-08"]),
    ("2026年2月3日之后", ["2026-02-04 2026-03-27"]), ("十一月十二日", ["2025-11-12 2025-11-12", "2026-11-12 2026-11-12"])])
def test_the_program_reads_dates(words, spans):
    found = canvas_dates.ranges(words, date(2025, 6, 1), date(2026, 3, 27))
    assert [f"{a} {b}" for a, b in found] == spans


@pytest.mark.parametrize("words, found", [
    ("22:00 到 23:59", ("", "22:00", "23:59")), ("晚上十点以后到凌晨一点之间", ("", "22:00", "01:00")),
    ("晚上七点到九点半", ("", "19:00", "21:30")), ("下午 3 点以后", ("", "15:00", "23:59")), ("早上八点之前", ("", "00:00", "08:00")),
    ("3月5日晚上十点", ("3月5日", "22:00", "22:59")), ("23:41:09", ("", "23:41", "23:41")), ("零点到凌晨5点", ("", "00:00", "05:00")),
    ("晚上10点到次日2点", ("", "22:00", "02:00")), ("晚上11点到1点", ("", "23:00", "01:00")), ("夜里1点到5点", ("", "01:00", "05:00")),
    ("晚上10点到2点", ("", "22:00", "02:00")), ("下午3点到5点", ("", "15:00", "17:00")), ("中午11点到1点", ("", "11:00", "13:00")),
    ("晚上12点到2点", ("", "00:00", "02:00")), ("晚上8点到12点", ("", "20:00", "00:00")), ("晚上11点半到12点半", ("", "23:30", "00:30")), ("每晚10点到2点", ("", "22:00", "02:00")),
    ("3月5日零点到5点", ("3月5日", "00:00", "05:00")), ("晚上7点到9点", ("", "19:00", "21:00")),
    ("三月", ("三月", None, None)), ("2026年3月5日", ("2026年3月5日", None, None)), ("2026-03-05 至 2026-04-01", ("2026-03-05 至 2026-04-01", None, None))])
def test_a_time_of_day_is_read_apart_from_the_day(words, found):
    assert canvas_dates.clocks(words) == found


@pytest.mark.parametrize("words", ["10点到2点", "22点到12点", "上午9点到3点", "晚上10点到次日23点", "晚上12点以后", "半夜12点以后", "零点以后",
                                   "3月5日晚上12点以后", "3月5日晚上12点到2点"])
def test_a_time_of_day_that_reads_two_ways_is_refused(words):
    with pytest.raises(canvas_dates.Unread):
        canvas_dates.clocks(words)


def test_a_night_belongs_to_the_day_it_begins_on(client, make_case):
    cid = make_case("Synthetic nights")
    times = ["2026-03-05 01:00:00", "2026-03-05 22:30:00", "2026-03-06 01:30:00", "2026-03-06 22:30:00", "2026-03-07 01:59:59"]
    accepted(client, cid, [("a.csv", csv_rows([
        {"交易流水号": f"SYN-{n}", "交易时间": when, "本方账号": "SYN-A", "付款账号": "SYN-A", "收款账号": "SYN-1",
         "交易金额": f"{n}.00", "交易币种": "CNY"} for n, when in enumerate(times, 1)]))], scope_bank=None)
    tool = canvas_flows.Flows(canvas_flows.Facts(), lambda source: None)
    found = lambda when: [n for n in range(1, 6) if f"SYN-{n} | a.csv" in canvas_flows.Flows(canvas_flows.Facts(), print).read(case_database.snapshot(cid), {"when": when, "order": "时间从早到晚"})]  # noqa: E731
    assert found("3月5日晚上10点到凌晨2点") == [2, 3] and found("3月5日到3月6日晚上10点到次日2点") == [2, 3, 4, 5]
    assert found("晚上10点到2点") == [1, 2, 3, 4, 5]
    case_database.release(cid)


def test_returned_pairs_are_found_whichever_way_was_asked(ask):
    paid, received = canvas_flows.MONEY
    texts = {ask()(by="同额往返", **given) for given in ({}, {"money": paid}, {"money": received})}
    assert len(texts) == 1 and "8,000.00" in texts.pop()


def test_few_records_are_listed_and_the_other_way_is_named(ask):
    text = ask()(payer="合成戊咨询")
    assert "服务费" in text and "反过来看，合成甲 付给 合成戊咨询 CNY 36,650.25（2 笔）。" in text
    assert "没有查到 合成丙物流 付给 本方 的流水。" in ask()(payee="合成丙物流")
    assert "没有查到 合成丙物流 付给 本方 的流水。" in ask()(party="合成丙物流") and "没有查到" not in ask()(party="合成丁")


@pytest.mark.parametrize("words", ["周二", "星期三", "上个月", "最近", "2026年2月30日", "2026年13月", "合成丁", "", "5"])
def test_what_is_no_date_is_refused(words):
    with pytest.raises(canvas_dates.Unread):
        canvas_dates.ranges(words, date(2025, 6, 1), date(2026, 3, 27))


def test_conditions_are_held_to_the_question(ask):
    paid, received = canvas_flows.MONEY
    asked = ask()
    asked.facts.question = "他一共借出去多少钱？"
    assert "money 填的相反" in asked(money=received) and "| CNY | 4 | 87,000.00 |" in asked(money=received)
    asked = ask()
    asked.facts.question = "戊咨询的服务费付了吗，他还收过什么"
    assert "“合成戊咨询”是本案的对方" in asked(money=received)
    asked = ask()
    asked.facts.question = "咨询费一共付出多少？"
    assert "36,500.00" in asked(money=paid, summary="咨询费")
    asked = ask()
    asked.facts.question = "收他钱最多的是谁？"
    assert "money 填的相反" in asked(money=received, by="对方") and "合成戊咨询" in asked(money=paid, by="对方")


def test_a_question_on_loans_is_pointed_to_what_the_books_call_loans(ask):
    asked, paid = ask(), list(canvas_flows.MONEY)[0]
    asked.facts.question = "他一共借出去多少钱，借给谁了？"
    assert "“借款”" in asked(money=paid) and "36,500.00" in asked(money=paid, order="金额从大到小")
    assert "8,000.00" in asked(money=paid, summary="借款")


@pytest.mark.parametrize("question, objected", [
    ("港币收了多少，付了多少？", (False, False)), ("合成丁一共付给他多少钱？", (True, False)), ("他付给合成丁多少钱？", (False, True)),
    ("他一共花了多少，进来多少？", (False, False)), ("他收进来多少？", (True, False)), ("谁还给他钱了？", (True, False)),
    ("收入和支出各多少", (False, False)), ("合成乙商贸一共付给合成甲多少钱？", (True, False)), ("谁付给了他最多钱？", (True, False)),
    ("合成丁转给了他多少？", (True, False)), ("对方打给合成甲的钱一共多少", (True, False)), ("合成戊咨询收到他多少钱", (False, True)),
    ("合成戊咨询收了多少服务费？", (False, False)), ("他付给他弟弟多少钱？", (False, False)), ("他付给合成丁多少，又收了多少？", (False, False)),
    ("收款最多的是谁？", (False, False)), ("给我查一下他买货的钱", (False, False)), ("给我看看合成丁一共拿了多少", (False, False)),
    ("给我查一下他和谁来往最多", (False, False)), ("他转给他人多少", (False, True)), ("付给他人的钱一共多少", (False, True)),
    ("借给他人多少", (False, True)), ("谁收到的钱最多", (False, False)), ("对方一共收到多少", (False, False)),
    ("其他人收了多少", (False, False)), ("他转入别人账户多少钱", (False, False)), ("他收到钱后转给了谁", (False, False)),
    ("谁给我的钱最多", (True, False)), ("给我转钱最多的是谁", (True, False))])
def test_a_direction_is_objected_to_only_where_the_question_leaves_no_doubt(ask, question, objected):
    """(whether 付出 is objected to, whether 收入 is)"""
    said = []
    for money in canvas_flows.MONEY:
        asked = ask()
        asked.facts.question = question
        said.append("money 填的相反" in asked(money=money, party="合成丁"))
    assert tuple(said) == objected


def test_an_answer_is_handed_back_only_when_it_answers_nothing(full):
    again = canvas_answer.again
    assert not again(full.facts, "") and not again(full.facts, "合成丁付给他 3,000.00 USD。")
    none = canvas_flows.Facts()
    assert not again(none, "你好") and again(none, "") and again(none, "请问是哪个账户？", True) and again(none, "", True)
    missed = canvas_flows.Facts(used=True, empties=1, parties=["合成丁"], blocks=["**没有查到符合条件的流水**"])
    assert "合成丁" in again(missed, "请问您指的是谁？") and not again(missed, "没有查到。")


def test_what_was_done_beside_the_books_is_told(full):
    later = canvas_flows.Facts(earlier=full.facts, question="每天九点提醒我看流水")
    shown = canvas_answer.answer(later, "已经设好每天 9:00 的提醒。", True)
    assert shown.startswith("已经设好每天 9:00 的提醒。") and shown.endswith("不能当作查账结果。") and "| 付款方 |" not in shown
    shown = canvas_answer.answer(full.facts, "表格已存好。[[R1]]", True)
    assert "| 付款方 |" in shown and shown.endswith("**其他部分**（不是查账结果）\n\n表格已存好。")
    later.question = "不用了，谢谢"
    assert canvas_answer.answer(later, "不客气。") == "不客气。"


@pytest.mark.parametrize("question, order", [
    ("最大的一笔收入是哪天的？", "金额从大到小"), ("最近三个月里最大的一笔是哪笔？", "金额从大到小"), ("金额最小的一笔是多少？", "金额从小到大"),
    ("最早的一笔流水是什么？", "时间从早到晚"), ("最近一次给他转钱是什么时候？", "时间从晚到早"), ("最后一笔流水是哪天？", "时间从晚到早"),
    ("最早和最大的那笔各是哪笔？", None), ("谁收他的钱最多？", None), ("一共几笔？", None), ("最大的对方是谁？", None),
    ("他最近转出去的钱里，金额排前两名的是哪几笔？", None), ("倒数第一笔流水是什么？", "时间从晚到早"), ("最近转的大额，列前三笔", None),
    ("最后一周金额前三的几笔", None), ("去年最后一个月的大额有哪几笔", None), ("合成丁第一次给钱之后，他又转出哪些大额，列三笔", None),
    ("人民币支出里最大的是哪一笔？", "金额从大到小")])
def test_the_record_asked_for_comes_first_whatever_order_was_chosen(question, order):
    assert canvas_flows._asked_order(question) == order


@pytest.mark.parametrize("question, side", [
    ("一千块以下的有几笔？", "under"), ("单笔超过一万的有哪些？", "over"), ("不超过5000元的有几笔？", "under"), ("一万以上的有哪些？", "over"),
    ("三天以内有没有大额转账？", None), ("超过三次的对方有谁？", None), ("一万以上十万以下的有哪些？", None),
    ("不低于一万的有哪些？", "over"), ("不少于8000元的付款有哪几笔", "over"), ("不大于1000元的有几笔？", "under"), ("没有超过一千的有几笔？", "under"),
    ("去掉一千以下的小额，付出合计多少？", None), ("除了一万以上的，其他付出有几笔？", None), ("一万以上的有几笔，其余的有几笔？", None),
    ("超过十五次的有谁？", None), ("超过30天没来往的", None), ("超过3个对方", None), ("超过一半的钱给了谁", None)])
def test_the_side_of_an_amount_is_the_questions_own(question, side):
    assert canvas_flows._asked_side(question) == side


@pytest.mark.parametrize("question, wrong, right", [
    ("一千块以下的有几笔，分别是什么？", {"over": "1000"}, {"under": "1000"}),
    ("最大的一笔收入是哪天的，谁付的？", {"order": "时间从晚到早", "limit": 1}, {"order": "金额从大到小", "limit": 1})])
def test_conditions_that_seem_not_to_be_the_questions_are_looked_at_once_more(ask, question, wrong, right):
    asked = ask()
    asked.facts.question = question
    assert "核对条件" in asked(**wrong) and "核对条件" not in asked(**right)
    # The model may stand by its reading: the program asks once and changes nothing.
    asked = ask()
    asked.facts.question = question
    asked(**wrong)
    text = asked(**wrong)
    assert "核对条件" not in text and ("金额超过 1,000" in text or "以上按时间从晚到早列出 1 笔" in text)


def test_an_empty_side_shows_the_other(ask):
    text = ask()(payer="合成丙物流", payee="本方")
    assert "没有查到符合条件的流水" in text and "反过来看，" in text and "4,731.25" in text
    assert text.index("反过来看") < text.index("| 时间 |") and text.count("| 合成丙物流 | CNY |") == 3


def test_a_free_query_that_finds_nothing_is_told(ask):
    for first, told in ((True, "另有一次查询没有查到流水"), (False, "不能说明没有这样的流水")):
        asked = ask()
        if first:
            asked(payer="本方", payee="合成丙物流")
        asked.query("select flow_no from ledger_rows where summary='没有的摘要'")
        assert told in asked.answer("")


def test_an_answer_without_the_case_is_left_alone(ask):
    asked = ask()
    asked.facts.question = "你好"
    assert asked.answer("你好，可以问我流水。") == "你好，可以问我流水。"


def test_numbers_of_a_free_query_are_not_shown_under_the_models_labels(ask):
    asked = ask()
    asked.query("select count(*) as 转给合成丁的笔数 from ledger_rows")
    assert "flow_no" in canvas_answer.again(asked.facts, "[[R1]]") and "14" not in asked.answer("转给合成丁 14 笔。")


def test_a_currency_in_words_and_what_has_none(ask):
    assert ask()(currency="人民币").splitlines()[2:] == ask()(currency="CNY").splitlines()[2:]


def test_a_free_query_lists_what_it_found_with_both_sides(ask):
    asked = ask()
    asked.query("select flow_no, amount, currency from ledger_rows where summary='借款'")
    shown = asked.answer("合成丁付给合成甲 8,000 元。")
    assert "| 2026-01-09 | 合成甲 | 合成丁 | CNY | 8,000.00 |" in shown and "合成丁付给合成甲" not in shown


def test_a_day_that_cannot_be_read_may_be_a_name(ask):
    text = ask()(when="乙商贸", money="本方收入，别人给了本方钱")
    assert "本案有个对方叫“合成乙商贸”" in text and "| 付款方 |" not in text
    assert "本案有个对方叫" not in ask()(when="周二")


def test_a_named_party_is_told_both_ways_and_every_doubt_at_once(ask):
    paid, received = canvas_flows.MONEY
    text = ask()(money=paid, party="丁")
    assert "| 合成甲 | 合成丁 | CNY | 1 | 8,000.00 |" in text and "反过来看，合成丁 付给 合成甲" in text and "700.00" in text
    asked = ask()
    asked.facts.question = "合成丁一共付给他多少钱？"
    text = asked(money=paid)
    assert "money 填的相反" in text and "“合成丁”是本案的对方" in text
    assert "核对条件" not in asked(money=received, payer="合成丁")


def test_what_went_out_and_came_back_is_found_whichever_side_the_party_is_put_on(ask):
    paid, received = canvas_flows.MONEY
    for given in ({"party": "合成丁"}, {"payee": "合成丁"}, {"payer": "合成丁"}, {"party": "合成丁", "money": paid},
                  {"party": "合成丁", "money": received}, {"payee": "合成丁", "money": paid},
                  {"payer": "合成甲", "payee": "合成丁"}, {"payer": "合成丁", "payee": "合成甲"}, {"payer": "合成甲", "payee": "合成丁", "money": paid}):
        assert "8,000.00" in ask()(by=canvas_flows.RETURNED, **given), given


def test_what_came_back_to_another_own_account_is_not_mixed_in(client, make_case):
    cid, own, peer = make_case("Synthetic two accounts"), [("6222000000000101", OWN[1]), ("6222000000000202", OWN[1])], PEERS["丁"]
    files = []
    for at, (account, amount) in enumerate(zip(own, ("5000.00", "7000.00")), 1):
        files.append((f"户{at}.csv", csv_rows([{
            "交易流水号": f"TWO{at}{way}", "交易时间": f"2026-0{way}-0{at} 10:00:00", "本方账号": account[0], "本方户名": account[1],
            "付款账号": payer[0], "付款人名称": payer[1], "收款账号": payee[0], "收款人名称": payee[1],
            "交易金额": amount, "交易币种": "CNY", "摘要": "借款"} for way, (payer, payee) in enumerate(((account, peer), (peer, account)), 1)])))
    _, result = accepted(client, cid, files, scope_bank=None)
    assert result["ok"] == 4
    scope = {"case_id": cid, "canvas_id": 0, "session_id": "synthetic", "generation": 1, "analysis_revision": analysis_snapshot.revision(cid)}
    summary = next(t for t in review.for_canvas(scope, lambda: True) if t.name == "case_db_summary")
    text = summary.run({"by": canvas_flows.RETURNED, "payer": own[0][0], "payee": "合成丁"})[0]
    case_database.release(cid)
    assert "5,000.00" in text and "7,000.00" not in text


def test_a_loan_is_never_told_as_unpaid_for_the_word_it_came_back_under(ask):
    paid, received = canvas_flows.MONEY
    text = ask()(money=paid, payee="合成丁", summary="借款")
    assert "反过来看（不限摘要）" in text and "2026-03-19" in text and "还款" in text
    text = ask()(money=received, payer="合成丁", summary="借款")
    assert "没有查到符合条件的流水" in text and "不限摘要的话，其他条件相同的流水有 2 条" in text
    for given in ({"party": "合成丁"}, {"party": "丁", "by": canvas_flows.RETURNED}, {"payee": "合成丁", "money": paid, "by": canvas_flows.RETURNED},
                  {"payer": "合成甲", "payee": "合成丁", "by": canvas_flows.RETURNED}, {"payer": "合成甲", "payee": "合成丁"}):
        text = ask()(summary="借款", **given)
        assert "2026-03-19" in text and "没有" not in text, given
    assert "没有查到 合成丁 付给 本方 的流水（同样只算 时间：2026-01-01 至 2026-01-31；不限摘要）。" in ask()(payee="合成丁", summary="借款", when="2026年1月")


@pytest.mark.parametrize("question", ["他一共借出去多少钱，还有谁？", "他还借出去多少钱？", "他还借钱给别人吗？"])
def test_the_word_for_a_loan_is_asked_for(ask, question):
    asked = ask()
    asked.facts.question = question
    assert "summary 填成“借款”" in asked(money="本方付出，别人收了本方的钱")


@pytest.mark.parametrize("money", list(canvas_flows.MONEY))
@pytest.mark.parametrize("question", [
    "他借出去的钱还了没有？", "他借出去的钱，别人有没有还？", "他借出去的钱有没有还的？", "他借出去的钱还上没有？", "他借出去的钱还完了吗？",
    "他借出去的钱还回来多少？", "这几笔借款还了没有？", "他的借款都还清了吗？",
    "他的借款和还款各有多少？", "他的借款都还款了吗？", "他借出去多少，收到还款多少？"])
def test_a_question_of_repayment_is_never_held_to_the_loan(ask, question, money):
    asked = ask()
    asked.facts.question = question
    assert "核对条件" not in asked(money=money)


def test_part_of_the_own_name_is_the_own_side(ask):
    assert "反过来看" not in ask()(party="甲", summary="借款")
    assert "但也在同一时间内" in ask()(by=canvas_flows.RETURNED, summary="借款", when="2026年1月")


@pytest.mark.parametrize("words", ["本案全部本方账户", "本案本方账户", "所有本方账户", "本方的账户", "全部账户", "全案本方账户", "本方名下账户", "本方所有银行账户"])
def test_the_own_side_put_at_length_is_no_name(ask, words):
    assert ask()(party=words, by="对方") == ask()(party="本方", by="对方")
    assert "没有查到" not in ask()(payer=words)


def test_a_question_of_both_ways_is_never_answered_by_half(ask):
    paid, received = canvas_flows.MONEY
    asked = ask()
    asked.facts.question = "这个账户一共转出去多少钱，又收进来多少？"
    whole = {str(total(way=way, currency=currency)) for way in "出入" for currency in ("CNY", "USD")} - {"0"}
    for money in (paid, received):
        text = asked(money=money).replace(",", "")
        assert "反过来看" in text and all(amount in text for amount in whole), (money, whole)
    asked.facts.question = "这个账户一共转出去多少钱？"
    assert "反过来看" not in asked(money=paid)


def test_the_other_way_says_which_conditions_it_was_held_to(ask):
    paid, _ = canvas_flows.MONEY
    for question, given, told in (("超过一万的转出有几笔，收入一共多少？", {"over": "10000"}, "金额超过 10,000"),
                                  ("三月转出多少，一月收入多少？", {"when": "2026年3月"}, "时间：2026-03-01 至 2026-03-31"),
                                  ("人民币转出多少，美元收入多少？", {"currency": "CNY"}, "币种：CNY")):
        asked = ask()
        asked.facts.question = question
        assert f"反过来看（同样只算 {told}）" in asked(money=paid, **given)


def test_a_party_whose_name_is_part_of_the_own_name_is_still_the_party():
    own, parties = ["合成区丁某小吃店"], ["丁某"]
    assert not canvas_flows._ours("丁某", own, parties) and canvas_flows._ours("小吃店", own, parties)


def test_a_named_party_is_told_both_ways_when_grouped_by_party_too(ask):
    text = ask()(money="本方付出，别人收了本方的钱", payee="合成丙物流", by="对方")
    assert "没有查到 合成丙物流 付给 本方 的流水。" in text and "钱最多的：合成乙" not in text


@pytest.mark.parametrize("given", [{"payee": "合成丙物流"}, {"party": "合成丙物流"}, {"payee": "合成丙物流", "by": "对方"}])
def test_asked_for_the_way_there_is_none_of_that_is_said_first(ask, given):
    asked = ask()
    asked.facts.question = "合成丙物流有没有给他打过钱？"
    text = [asked(money="本方付出，别人收了本方的钱", **given) for _ in range(2)][-1]
    assert text.index("没有查到 合成丙物流 付给 本方 的流水。下面是反方向的") < text.index("4,731.25")
    asked = ask()
    asked.facts.question = "他给合成丙物流打过钱吗？"
    assert "下面是反方向的" not in asked(money="本方付出，别人收了本方的钱", **given)


def test_asked_who_every_party_has_its_own_sum(ask):
    asked = ask()
    asked.facts.question = "他的钱都付给了谁？"
    text = asked(money="本方付出，别人收了本方的钱", order="金额从大到小", limit=20)
    assert "个对方" not in text and "| 合成甲 | 合成丙物流 | CNY | 3 | 4,731.25 |" in text and "付出共 9 笔，合计 CNY 66,048.17（8 笔）" in text
    asked.facts.question = "最大的一笔支出付给了谁？"
    assert "4 个对方" in asked(money="本方付出，别人收了本方的钱", order="金额从大到小", limit=1)


def test_what_is_written_beside_a_payment_changes_nothing_of_it(client, make_case):
    cid, facts = book(client, make_case, NOTE_ROWS), canvas_flows.Facts()
    scope = {"case_id": cid, "canvas_id": 0, "session_id": "synthetic", "generation": 1, "analysis_revision": analysis_snapshot.revision(cid)}
    run = next(t for t in review.for_canvas(scope, lambda: True, facts, lambda one: None) if t.name == "case_db_summary").run
    try:
        facts.question = "备注写着3万元的那笔货款，实际付了多少？"
        run({"summary": "货款 3 万元"})
        said = canvas_answer.answer(facts, "[[R1]]")
        assert "| 合成甲 | 合成丙物流 | CNY | 3,000.00 | 货款3万元 |" in said and "30,000" not in said and "只作线索" in said
        facts = canvas_flows.Facts(question="")
        run = next(t for t in review.for_canvas(scope, lambda: True, facts, lambda one: None) if t.name == "case_db_summary").run
        assert "| 合成甲 | 合成丁 | CNY | 6,000.00 | 收到合成丁还款 |" in run({"money": "本方付出，别人收了本方的钱"})[0]
        said = canvas_answer.answer(facts, "[[R1]]")
        assert "9,450.00" in said and "只作线索" not in said
    finally:
        case_database.release(cid)


def test_not_in_the_summaries_is_not_said_of_the_remarks(ask):
    asked = ask()
    assert "单独的备注列未检索" in asked(summary="设备尾款") and "单独的备注列未检索" in asked.answer("[[R1]]")
    asked(payee="合成丙物流", summary="运费")  # Beside a result only what was looked for is told.
    assert asked.answer("[[R2]]").count("单独的备注列未检索") == 1
    asked = ask()
    assert "备注列" not in asked(payee="合成己")
    asked = ask()  # The other way round there is one, and its summary is shown.
    asked(payer="合成丙物流", payee="合成甲", summary="运费")
    assert "只作线索" in asked.answer("[[R1]]")


def test_asked_who_of_a_few_payments_each_is_still_listed(ask):
    asked = ask()
    asked.facts.question = "三月的钱都给了谁？"
    text = asked(payer="本方", when="三月")
    assert "个对方" not in text and "原件位置" in text and "SYN" in text
    asked = ask()
    asked.facts.question = "这个账户转出给谁了，又收进来多少？"
    assert "87,000.00" in asked(payer="本方")


@pytest.mark.parametrize("given", [{"summary": "款"}, {"summary": "款", "by": "对方"}, {"summary": "运 费", "by": "月份"}, {"summary": "运\u3000费"}])
def test_a_sum_by_the_summary_is_told_for_what_it_is(ask, given):
    asked = ask()
    assert "没有查到" not in asked(**given)
    assert "只作线索" in asked.answer("[[R1]]") and "没有写这些字的流水不在内" in asked.answer("[[R1]]")


@pytest.mark.parametrize("question, sides", [
    ("画布上谁付出的钱最多", ["payer"]), ("谁付出最多？", ["payer"]), ("付款最多的是谁？", ["payer"]), ("谁花的钱最多？", ["payer"]), ("帮我看看谁付出最多", ["payer"]),
    ("谁出的钱最多", ["payer"]), ("谁转账最多", ["payer"]), ("谁打的钱最多", ["payer"]), ("谁付出的总额最高", ["payer"]), ("从画布上看，谁付出的钱最多？", ["payer"]), ("哪些人付出的钱最多？", ["payer"]), ("哪个收款方收到的钱最多？", ["payee"]), ("哪个付款方转出的钱最多？", ["payer"]), ("哪个收款人转入的钱最多？", ["payee"]), ("钱付给哪个收款方最多？", []), ("3月谁付出的钱最多？", ["payer"]),
    ("谁收到的钱最多？", ["payee"]), ("收款最多的是哪家？", ["payee"]), ("谁收了最多的钱？", ["payee"]), ("谁拿到的钱最多", ["payee"]), ("谁付出最多，谁收到最多？", ["payer", "payee"]),
    ("谁付给他的钱最多？", []), ("他付出最多的是谁？", []), ("合成甲付出最多的是谁？", []), ("谁付款笔数最多？", []), ("哪个月付出最多？", []), ("钱付给谁最多？", []),
    ("本方付出去的钱，谁收到的最多？", []), ("合成甲付出去的钱，谁收到的最多？", []), ("我们付出去的钱里，谁收到的最多？", []), ("对方里面，谁付出最多？", []), ("哪个账户转出的钱最多？", []),
    ("谁付款最多不超过5000？", []), ("谁花的时间最多？", []), ("哪个对方付的钱最多？", []), ("最大的一笔是谁付的？", []), ("一共付出多少？", [])])
def test_who_paid_the_most_of_all_is_told_from_whom_one_side_paid(question, sides):
    assert canvas_flows._asks_most(question, {"合成甲", "合成丁"}) == sides


@pytest.mark.parametrize("money", [{"payer": "本方"}, {"payee": "本方"}, {}])
def test_who_paid_the_most_is_answered_first_and_over_both_sides(ask, money):
    asked = ask()
    asked.facts.ask("画布上谁付出的钱最多？")
    asked(**money, by="对方")
    asked(**money, by="对方")
    for peer in ("合成丁", "合成戊咨询", "合成乙商贸"):
        asked(party=peer)
    sums = {}
    for _, _, way, peer, amount, currency, _ in ROWS:
        who = OWN[1] if way == "出" else PEERS[peer][1]
        sums.setdefault(currency, {})
        sums[currency][who] = sums[currency].get(who, 0) + Decimal(amount)
    (first, most), (second, less) = sorted(sums["CNY"].items(), key=lambda one: -one[1])[:2]
    dollars = max(sums["USD"].items(), key=lambda one: one[1])
    assert second == OWN[1] == dollars[0]
    for cited in ("", "[[R3]]"):
        said = asked.answer(cited)
        assert said.startswith(f"不分本方对方，本案全部流水里付出最多的是 **{first}，CNY {most:,.2f}；{OWN[1]}，USD {dollars[1]:,.2f}**。本方中付出最多的是 {second}，CNY {less:,.2f}；")
        assert said.count("付出最多的是 **") == 1
    asked = ask()
    asked.facts.ask("谁付给他的钱最多？")
    asked(**money, by="对方")
    assert "付出最多的是" not in asked.answer("")
