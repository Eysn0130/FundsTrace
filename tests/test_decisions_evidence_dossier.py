"""The shared dossier, the side-by-side cells and the structured answers of same-pair and trace questions."""
from datetime import datetime
import json

import pytest

from app import account_keys, analysis_snapshot, db, mirror_pairs
from app.services import official_review_wire as wire
from app.services.decisions import (evidence, evidence_dossier, evidence_import, evidence_pair, evidence_trace,
                                    investigate, procedures, shown_text)
from app.services.decisions.evidence_dossier import Row, compare, divergence
from app.services.decisions.evidence_pair import ArgumentError, Record
from test_cross_source_support import register
from test_mirror_second_review import A, B, Z, book, row

NEW = {"R2": "第2条", "R3": "第3条", "DEFER": "证据不足，保留待核"}


def _group_case(client, make_case):
    """A pays 43.00 once; B books two receipts of 43.00 seconds apart, only the first naming A's serial."""
    cid = make_case("Synthetic dossier group")
    register(client, cid, book("debit.csv", [
        row("09:00:00", A, Z, "借", 1, 1000), row("10:00:00", A, B, "借", 43, 957, "SN-P008", "本次收款行交易流水号 SN-R009")]))
    register(client, cid, book("credit.csv", [
        row("09:00:00", B, Z, "贷", 1, 500), row("10:00:45", B, A, "贷", 43, 543, "SN-R009", "本次付款行交易流水号 SN-P008"),
        row("10:00:50", B, A, "贷", 43, 586, "SN-R011", "货款")]))
    ids = [str(item["id"]) for item in db.q_raw(
        "select id from effective_flows where case_id=? and amount=43 order by trade_time", [cid])]
    assert len(ids) == 3
    binding = {"case_id": cid, "analysis_revision": analysis_snapshot.revision(cid), "policy": mirror_pairs.POLICY,
               "member_ids": ids, "group_key": mirror_pairs.group_key(ids)}
    return cid, binding, evidence_pair.load(cid, ids, neighbours=False)


def test_the_pair_dossier_states_registered_uses_once_and_every_original_value(client, make_case):
    cid, _binding, group = _group_case(client, make_case)

    found, rows = evidence_pair.dossier(cid, group, 0, NEW)

    assert found.over is None and found == evidence_pair.dossier(cid, group, 0, NEW)[0]
    packet = json.loads(found.text)
    assert packet["版本"] == evidence_pair.DOSSIER and packet["锚点"] == "R1" and len(packet["表"]) == 2
    uses = {heading: use for _column, heading, use in packet["表"]["T1"]["列号、原表头、用途"]}
    assert uses["交易金额"] == "金额" and "对方账号" in uses.values() and "本方账号" in uses.values()
    assert packet["记录"]["R2"]["表"] == packet["记录"]["R3"]["表"] == "T2"
    assert (packet["记录"]["R1"]["收付"], packet["记录"]["R2"]["收付"]) == ("支出", "收入")
    assert packet["记录"]["R2"]["原行"] == 3 and "543" in packet["记录"]["R2"]["按列顺序的原值"]
    assert [item["代码"] for item in packet["竞争清单"]] == list(found.rivals) == [
        "row:R2", "row:R3", "two:separate", "outside:rows"]
    # A record is cited whole. A free-text cell is cited by its column only where the question is shown its
    # text: asked without declaring the remark, the dossier lists a marker and offers no code for it.
    assert found.refs["R1"] == tuple(group.records[0].source)

    def remark_codes(dossier):
        return [code for code in dossier.refs
                if code.startswith("R2C") and rows[1].cells[int(code[3:]) - 1][3] == ("summary",)]

    assert remark_codes(found) == [] and "本次收款行" not in found.text and "本次付款行" not in found.text
    memo = evidence_pair.dossier(cid, group, 0, NEW, evidence=("summary",))[0]
    [text] = remark_codes(memo)
    assert memo.refs[text] == (*group.records[1].source, int(text[3:])) and memo.digest != found.digest
    assert "本次付款行交易流水号 SN-P008" in memo.text


def test_a_same_side_record_is_a_rival_for_the_chosen_one(client, make_case):
    _cid, _binding, group = _group_case(client, make_case)
    rivals = evidence_pair.competition(group, 1)
    assert set(rivals) == {"row:R1", "row:R3", "two:separate", "outside:rows"}
    assert "同侧" in rivals["row:R3"] and "同侧" not in rivals["row:R1"]


def test_compare_cells_sets_two_ledgers_beside_each_other_by_the_transfers_ends(client, make_case):
    _cid, binding, group = _group_case(client, make_case)
    tool = evidence_pair.TOOLS["compare_cells"]

    found = tool.run(binding, {"record": 1, "other": 2})

    assert isinstance(found, evidence.OriginalCells) and found == tool.run(binding, {"record": 1, "other": 2})
    # A's own account is B's other end: the payer and payee agree, though the columns are swapped.
    assert "付款账号或卡号" in found.text.split("；")[0] and "收款账号或卡号" in found.text.split("；")[0], found.text
    assert "不同交易时间" in found.text and "相差45秒" in found.text and "各账自记余额" in found.text, found.text
    assert found.numbers["differ"] >= 2 and all(type(value) is int for value in found.numbers.values())
    assert {place[:2] for place in found.cited} == {tuple(item.source) for item in group.records[:2]}
    assert all(len(place) == 3 for place in found.cited)
    with pytest.raises(ArgumentError):
        tool.run(binding, {"record": 1, "other": 1})
    with pytest.raises(evidence.Unavailable):
        tool.run({**binding, "analysis_revision": "0" * 32}, {"record": 1, "other": 2})


def test_the_pair_review_sees_the_other_end_and_same_amount_rows_with_the_range_searched(client, make_case):
    _cid, binding, _group = _group_case(client, make_case)

    end = evidence_pair.TOOLS["counterpart_cells"].run(binding, {"record": 1})
    near = evidence_pair.TOOLS["same_amount_rivals"].run(binding, {"record": 1, "window": "day"})

    assert end.numbers["mirror_rows"] == 2 and "前后3天内" in end.text, end.text
    assert near.numbers["rows"] == near.numbers["in_question"] == 2 and "本组R2" in near.text, near.text
    for text in (end.text, near.text):
        assert "查询范围：本案已入账记录" in text and text.endswith("未查到不等于没有。")
        assert len(text) <= evidence_pair.LIST
    assert "group_list" not in evidence_pair.REVIEW_TOOLS
    assert evidence_pair.schema("same_amount_rivals", 1)["properties"]["record"]["enum"] == [1]
    with pytest.raises(ArgumentError):
        evidence_pair.TOOLS["same_amount_rivals"].run(binding, {"record": 1, "window": "week"})
    schemas = {name: evidence_pair.schema(name, 3) for name in evidence_pair.REVIEW_TOOLS}
    lent = investigate.as_review_tools({name: evidence_pair.TOOLS[name] for name in schemas}, schemas, binding)
    assert wire.check_tools(lent)


# --- the comparison's own rules, on rows written by hand ---------------------------------------------------------

_T = datetime(2026, 1, 1, 10)
_USES = ("trade_time", "self_account", "counter_account", "direction", "amount", "balance")


def _row(code, way, own, other, *, stamp=_T, amount="100.00", written=None, currency="CNY", day_only=False, extra=()):
    record = Record(id=code[1:], side="payer" if way == "out" else "payee", way=way, account=own, counterpart=other,
                    time=stamp, day_only=day_only, utc=False, amount=amount, currency=currency, balance="7.00",
                    source=("S" + code, 1), wall=stamp)
    values = (str(stamp), own, other, "借" if way == "out" else "贷", written or amount, "7.00")
    cells = tuple((number, use, value, (use,)) for number, (use, value) in enumerate(zip(_USES, values), 1))
    return Row(code, "", record, "synthetic.csv", None, 1, 2, cells + tuple(
        (len(cells) + number, heading, value, uses) for number, (heading, value, uses) in enumerate(extra, 1)))


FULL, ACCOUNT = "6222020200112233445", "4000012345678901"


@pytest.mark.parametrize("theirs,kind", [
    ("6222 0202 0011 2233 445", "equal"), ("622202******3445", "open"), ("6222020200112233449", "differ")])
def test_account_spellings_are_equal_open_or_different_never_guessed(theirs, kind):
    found = compare(_row("R1", "out", FULL, "SYN-B"), _row("R2", "in", "SYN-B", theirs))
    assert found.numbers[kind] >= 1, found.text
    assert (found.numbers["equal"], found.numbers["open"], found.numbers["differ"]) == tuple(
        int(kind == name) for name in ("equal", "open", "differ")), found.text


@pytest.mark.parametrize("other,kind", [
    ({"written": "100"}, "equal"),
    # The same digits in another currency, or a figure whose currency is unknown, are never the same amount.
    ({"currency": "USD"}, "differ"), ({"currency": ""}, "open"), ({"amount": "1.00", "written": "100"}, "differ")])
def test_amounts_are_compared_by_registered_figure_and_currency(other, kind):
    found = compare(_row("R1", "out", "SYN-A", "SYN-B"), _row("R2", "in", "SYN-B", "SYN-A", **other))
    assert found.numbers[kind] == 1 and found.numbers["same"] == 3, found.text


def test_a_row_with_only_a_date_is_not_told_apart_by_time():
    found = compare(_row("R1", "out", "SYN-A", "SYN-B"),
                    _row("R2", "in", "SYN-B", "SYN-A", stamp=datetime(2026, 1, 1), day_only=True))
    assert found.numbers["open"] == 1 and "至少一方没有时刻" in found.text


def test_rows_of_one_ledger_are_compared_from_that_ledgers_side():
    found = compare(_row("R1", "out", "SYN-A", ACCOUNT), _row("R2", "out", "SYN-A", FULL))
    assert "不同对方账号或卡号" in found.text and "付款账号" not in found.text, found.text


def test_divergence_names_only_the_cells_that_tell_the_chosen_records_apart():
    rows = tuple(_row(code, "in", "SYN-B", "SYN-A", extra=(("摘要", text, ("summary",)),))
                 for code, text in (("R2", "货款"), ("R3", "退款")))
    text = divergence(rows, {"d1-2b": "R2", "d3-nano": "R3"}, evidence=("summary",))
    assert "R2列7" in text and "货款" in text and "退款" in text and "对方账号" not in text
    assert len(text) <= evidence_dossier.DIVERGENCE_CHARS
    # A question that is not about the remark learns that the remarks differ, not what they say.
    hidden = divergence(rows, {"d1-2b": "R2", "d3-nano": "R3"})
    assert "R2列7" in hidden and hidden.count(shown_text.MARK) == 2 and "货款" not in hidden and "退款" not in hidden
    assert divergence(rows, {"d1-2b": "R2", "d3-nano": "DEFER"}) == divergence(rows, {"d1-2b": "R2", "d3-nano": "R2"}) == ""


def _end(code, way, *cells, registered="CNY", **record):
    """A row of bare end cells: (use, value) pairs beside the registered facts."""
    base = _row(code, way, record.pop("account", "SYN-A" if way == "out" else "SYN-B"),
                record.pop("counterpart", ""), currency=registered)
    return base._replace(record=base.record._replace(**record), cells=tuple(
        (number, use, value, (use,)) for number, (use, value) in enumerate(cells, 1)))


@pytest.mark.parametrize("left,right,kind,said", [
    # One end's card on one book, its account on the other: the number is found in either column.
    ((("self_account", ACCOUNT), ("self_card", FULL)), (("counter_account", FULL),), "equal", ""),
    ((("self_account", ACCOUNT), ("self_account", ACCOUNT + "001")), (("counter_account", ACCOUNT),), "equal", ""),
    # A number not written in full is never the same number, even where both books write it alike.
    ((("self_account", "6222****3445"),), (("counter_account", "6222****3445"),), "open", "号码未写全"),
    ((("self_account", "6.22202E+18"),), (("counter_account", "6.22202E+18"),), "open", "号码未写全"),
    ((("self_account", "6222*3445"),), (("counter_account", "62220011223445"),), "open", "号码未写全"),
    ((("self_name", "张三"),), (("counter_name", "张*"),), "open", "户名未写全"),
    ((("currency", "CNY"),), (("currency", "人民币"),), "equal", "")])
def test_two_ways_of_writing_one_end_are_never_called_different(left, right, kind, said):
    found = compare(_end("R1", "out", *left), _end("R2", "in", *right))
    assert found.numbers[kind] == 1 and found.numbers["differ"] == found.numbers["same"] == 0, found.text
    assert found.numbers["one"] == 0 and said in found.text, found.text


OTHER = "9000012345678902"


@pytest.mark.parametrize("left,right,kind,said", [
    # An account beside a card tells nothing until the program registers whose card it is.
    ((("self_account", ACCOUNT),), (("counter_card", FULL),), "open", "未登记对应关系"),
    # A zero or a blank word is no number: it neither joins two payees nor tells two rows apart.
    ((("self_account", ACCOUNT), ("self_card", "0")), (("counter_account", OTHER), ("counter_card", "0")), "differ", ""),
    ((("self_account", ACCOUNT),), (("counter_account", "000000"),), "open", "没有可核对的号码"),
    ((("self_card", "0"),), (("counter_card", "0"),), "open", "没有可核对的号码"),
    ((("self_card", FULL),), (("counter_card", "6222020200112233452"),), "differ", "多张卡"),
    ((("self_account", "6222XXXX3445"),), (("counter_account", "62220011223445"),), "open", "号码未写全"),
    ((("self_account", "6222＊3445"),), (("counter_account", "6222＊3445"),), "open", "号码未写全")])
def test_only_numbers_of_one_kind_written_in_full_can_differ(left, right, kind, said):
    found = compare(_end("R1", "out", *left), _end("R2", "in", *right))
    assert found.numbers[kind] == 1 and found.numbers["same"] == found.numbers["equal"] == 0, found.text
    assert found.numbers["open"] + found.numbers["differ"] == 1 and said in found.text, found.text


@pytest.mark.parametrize("blank", ["0", "无", "/", "-", "NULL"])
def test_a_placeholder_neither_joins_two_payees_nor_tells_two_rows_apart(blank):
    across = compare(_end("R1", "out", ("self_account", ACCOUNT)), _end("R2", "in", ("counter_account", blank)))
    alike = compare(_end("R1", "out", ("self_account", blank)), _end("R2", "in", ("counter_account", blank)))
    for found in (across, alike):
        assert found.numbers["open"] == 1 and "没有可核对的号码" in found.text, found.text
    payees = [_end(code, "out", ("counter_account", number), ("counter_card", blank), account="SYN-A", counterpart=number)
              for code, number in (("R1", ACCOUNT), ("R2", OTHER))]
    assert compare(*payees).numbers["differ"] == 1
    text = divergence(payees, {"d1-2b": "R1", "d3-nano": "R2"})
    assert ACCOUNT in text and OTHER in text, text


def test_a_card_column_registered_as_the_partys_account_still_writes_cards():
    headed = _end("R2", "in", ("counter_account", FULL))
    for heading in ("对方卡号", "对方 卡号", "账户信息·对方卡号"):
        cells = ((1, heading, FULL, ("counter_account",)),)
        found = compare(_end("R1", "out", ("self_account", ACCOUNT)), headed._replace(cells=cells))
        assert found.numbers["open"] == 1 and "未登记对应关系" in found.text, found.text


def test_one_spelling_registered_as_two_accounts_stays_in_the_divergence():
    rows = [_end(code, "out", ("counter_account", text), account="SYN-A", counterpart=text)
            for code, text in (("R1", "6222-0000-1111-22"), ("R2", "6222-0000-1111-2-2"))]
    assert "对方账号或卡号" in divergence(rows, {"d1-2b": "R1", "d3-nano": "R2"})


def test_a_node_of_an_unfinished_number_is_not_a_registered_account():
    node = "6.22202E+18·张三·摘要"
    found = compare(_end("R1", "out", ("self_account", "6.22202E+18"), account=node),
                    _end("R2", "in", ("counter_account", "6.22202E+18"), counterpart=node))
    assert found.numbers["open"] == 1 and "号码未写全" in found.text and "已登记" not in found.text


def test_full_accounts_alike_up_to_a_dot_stay_two_accounts():
    first, second = "4000012345678901·01", "4000012345678901·02"
    payees = [_end(code, "out", ("counter_account", number), account="SYN-A", counterpart=number)
              for code, number in (("R1", first), ("R2", second))]
    found = compare(*payees)
    assert found.numbers["differ"] == 1 and "同一账户" not in found.text, found.text


def test_a_name_left_as_a_placeholder_is_open():
    for own in ("张三", "无"):
        found = compare(_end("R1", "out", ("self_name", own)), _end("R2", "in", ("counter_name", "无")))
        assert found.numbers["open"] == 1 and "户名未填写" in found.text, found.text


def test_a_card_number_in_an_account_column_is_not_a_different_account():
    card = next(number for tail in range(10) if account_keys.identifier_shape(number := FULL[:-1] + str(tail)) == "card")
    found = compare(_end("R1", "out", ("self_account", "1234567890123")), _end("R2", "in", ("counter_account", card)))
    assert found.numbers["open"] == 1 and "可能是卡号" in found.text


def test_an_end_registered_as_one_account_is_not_told_apart_by_its_two_numbers():
    left = _end("R1", "out", ("self_account", ACCOUNT), account=ACCOUNT)
    other = _end("R2", "in", ("counter_account", FULL), counterpart=ACCOUNT)
    assert "已登记为同一账户" in compare(left, other).text and compare(left, other).numbers["open"] == 1
    assert compare(left, _end("R2", "in", ("counter_account", FULL), counterpart=FULL)).numbers["differ"] == 1


def test_currencies_registered_apart_differ_and_an_unregistered_one_is_open():
    cells = ("currency", "CNY")
    assert compare(_end("R1", "out", cells), _end("R2", "in", ("currency", "USD"), registered="USD")).numbers["differ"]
    assert compare(_end("R1", "out", cells), _end("R2", "in", cells, registered="")).numbers["open"] == 1


def test_a_minute_beside_a_second_is_open_in_either_case():
    at = lambda code, way, second, minute: _end(code, way, ("trade_time", f"10:00:{second}"), minute_only=minute,
                                                time=_T.replace(second=second), wall=_T.replace(second=second))
    for second in (0, 50):
        found = compare(at("R1", "out", 0, True), at("R2", "in", second, False))
        assert found.numbers["open"] == 1 and "先后不定" in found.text, found.text


def test_the_registered_directions_are_always_stated():
    split = lambda code, way, use, account: _end(code, way, (use, "43.00"), account=account)
    refund = compare(split("R1", "out", "expense_amt", "SYN-A"), split("R2", "in", "income_amt", "SYN-A"))
    assert "同一账本内一收一支" in refund.text
    assert "不是一付一收" in compare(split("R1", "out", "expense_amt", "SYN-A"),
                                split("R2", "out", "expense_amt", "SYN-B")).text
    # Within one ledger the direction and the balance are true differences, across two they are each book's own.
    cells = lambda way, text, balance: (("direction", text), ("balance", balance))
    one = compare(_end("R1", "out", *cells("out", "借", "1.00"), account="SYN-A", balance="1.00"),
                  _end("R2", "in", *cells("in", "贷", "2.00"), account="SYN-A", balance="2.00"))
    two = compare(_end("R1", "out", *cells("out", "借", "1.00"), balance="1.00"),
                  _end("R2", "in", *cells("in", "贷", "2.00"), balance="2.00"))
    assert (one.numbers["differ"], one.numbers["own"], two.numbers["differ"], two.numbers["own"]) == (2, 0, 0, 2)


def test_ends_of_rows_without_a_direction_are_not_matched():
    ends = lambda own, other: (("self_account", own), ("counter_account", other))
    found = compare(_end("R1", None, *ends("SYN-A1", "SYN-B1"), account="SYN-A1"),
                    _end("R2", None, *ends("SYN-B1", "SYN-A1"), account="SYN-B1"))
    assert found.numbers["open"] == 2 and found.numbers["differ"] == 0 and "对不齐两端" in found.text, found.text


def test_long_texts_are_shown_where_they_part():
    note = lambda code, way, last: _end(code, way, ("summary", "货款" * 20 + last))
    with shown_text.about(("summary",)):
        text = compare(note("R1", "out", "甲"), note("R2", "in", "乙")).text
    assert "货款甲" in text and "货款乙" in text and "第35字起" in text, text
    # Not about the remark: both are named by the marker, whole, and no cell of them is cited.
    hidden = compare(note("R1", "out", "甲"), note("R2", "in", "乙"))
    assert hidden.text.count(shown_text.MARK) == 2 and "货款" not in hidden.text and not hidden.cited


def test_a_missing_last_cell_keeps_its_columns_registered_use(client, make_case):
    from io import BytesIO
    from openpyxl import Workbook

    sheet = Workbook()
    for values in (["交易时间", "本方账号", "对方账号", "借贷标志", "交易金额", "余额", "币种", "摘要"],
                   ["2041-03-02 09:00:00", A, B, "借", "43.00", "957.00", "CNY", "货款"],
                   ["2041-03-02 10:00:00", A, B, "借", "43.00", "914.00", "CNY", None]):
        sheet.active.append(values)
    out = BytesIO()
    sheet.save(out)
    cid = make_case("Synthetic missing last cell")
    register(client, cid, ("short.xlsx", out.getvalue()))
    ids = [str(item["id"]) for item in db.q_raw("select id from effective_flows where case_id=? order by trade_time", [cid])]
    records = evidence_pair.load(cid, ids, neighbours=False).records
    # Alone, the short row has no neighbour to learn the use from.
    for chosen in (records, records[1:]):
        rows = evidence_dossier.rows(cid, chosen, [f"R{n}" for n in range(len(chosen))], [""] * len(chosen))
        assert rows[-1].cells[-1][1:] == ("摘要", None, ("summary",))
        packet = json.loads(evidence_dossier.build("t", {}, rows, {}, {}).text)
        assert len(packet["表"]) == 1 and packet["表"]["T1"]["列号、原表头、用途"][-1] == [8, "摘要", "摘要"]


def test_nothing_searched_names_no_range(client, make_case):
    cid = make_case("Synthetic no other end")
    blank = [row("09:00:00", A, B, "借", 43, 957), row("10:00:00", A, B, "借", 43, 914)]
    for item in blank:
        item[3] = item[4] = ""
    register(client, cid, book("blank.csv", blank))
    ids = [str(item["id"]) for item in db.q_raw("select id from effective_flows where case_id=? order by trade_time", [cid])]
    record = evidence_pair.load(cid, ids, neighbours=False).records[0]
    text = evidence_trace.counterpart(cid, record, "R1").text
    assert "未查询对方账本" in text and "查询范围" not in text


def _build(count, width, *, unregistered=0):
    # A dossier grows by what it shows: the remark is shown to a question about it, and a column without a
    # registered use shows a number (a long text there is one marker).
    rows = tuple(_row(f"R{number}", "in", "SYN-B", "SYN-A",
                      extra=(("摘要", "X" * width, ("summary",)), *(("网点", "9" * unregistered, ()),) * bool(unregistered)))
                 for number in range(1, count + 1))
    return evidence_dossier.build("test-v1", {}, rows, {"two:separate": "两笔"}, NEW, evidence=("summary",))


def test_a_long_dossier_drops_only_unregistered_columns_names_them_and_never_a_record():
    short, long, over = _build(10, 10, unregistered=10), _build(10, 200, unregistered=60), _build(10, 600)
    assert "未列出的列号" not in short.text and '"未定"' in short.text
    packet = json.loads(long.text)
    assert not any(code.endswith("C8") for code in long.refs)
    assert packet["表"]["T1"]["未列出的列号"] == [8] and len(packet["记录"]) == len(json.loads(short.text)["记录"]) == 10
    assert (over.over, over.text) == ("chars", None)
    assert _build(25, 1).over == "rows"
    # Too many free-text cells to list: the answer cites records only.
    assert sum("C" in code for code in _build(24, 1).refs) == 24


# --- the structured final answers ----------------------------------------------------------------------------------

def test_a_pair_answer_stands_on_both_records_and_must_have_reread_them(client, make_case):
    cid, _binding, group = _group_case(client, make_case)
    found, _rows = evidence_pair.dossier(cid, group, 0, NEW)
    asked = evidence_pair.inquiry(found, "R1", NEW, "DEFER")
    submission = investigate.Submission(tuple(NEW), asked.spec)
    good = {"answer": "R2", "confidence": 0.9, "basis": ["R1", "R2"],
            "excluded": [{"rival": "row:R3", "why": "serial_differs", "refs": ["R1", "R3"]}]}

    answer, refusal, _repeats = investigate.read_submission(good, submission)
    assert refusal is None and answer["answer"] == "R2"
    # A record on the anchor's own side is never offered as its other end.
    with pytest.raises(ValueError):
        evidence_pair.inquiry(evidence_pair.dossier(cid, group, 1, {"R3": "x"})[0], "R2", {"R3": "x"}, "DEFER")
    # The chosen record is no rival of itself; an answer without the anchor does not hold together.
    for bad in ({**good, "excluded": [{"rival": "row:R2", "why": "serial_differs", "refs": ["R2"]}]},
                {**good, "basis": ["R2"]}):
        assert investigate.read_submission(bad, submission)[1] == "contradiction"
    assert investigate.read_submission({**good, "answer": "DEFER", "basis": ["R1"], "excluded": []}, submission)[1] is None

    verdict = investigate.read_verdict({**good, "excluded": []}, asked.spec)
    places = {code: (*found.refs[code], 7) for code in ("R1", "R2", "R3")}
    assert asked.cites_original(verdict, [("compare_cells", "d", (places["R1"], places["R2"]))])
    assert not asked.cites_original(verdict, [("compare_cells", "d", (places["R1"], places["R3"]))])
    # The case database and a derived list only locate rows: neither stands for the original.
    assert not asked.cites_original(verdict, [("case_db_query", "d", (places["R1"], places["R2"])),
                                              ("same_time", "d", (places["R1"], places["R2"]))])
    assert not asked.cites_original(None, [])
    # A record cited only to exclude a rival was read too, and a comparison that showed no cell of a row is no reading.
    excluding = investigate.read_verdict(good, asked.spec)
    first = ("compare_cells", "d", (places["R1"], places["R2"]))
    assert not asked.cites_original(excluding, [first])
    assert asked.cites_original(excluding, [first, ("compare_cells", "d", (places["R1"], places["R3"]))])
    assert not asked.cites_original(verdict, [("compare_cells", "d", (found.refs["R1"], found.refs["R2"]))])
    with pytest.raises(ValueError):
        evidence_pair.inquiry(found, "R1", {"R9": "不在组内", "DEFER": "待核"}, "DEFER")


def test_an_interval_stands_on_every_candidate(client, make_case):
    _cid, _rows, binding = _question_case(client, make_case)
    options = {"ALL": "全部", "RANGE": "区间", "DEFER": "待核"}
    found, _ = evidence_trace.destination_dossier(evidence_trace._question(binding), options)
    asked = evidence_trace.destination_inquiry(found, options, "DEFER")
    submission = investigate.Submission(tuple(options), asked.spec)
    reply = {"answer": "RANGE", "confidence": 0.9, "basis": ["R0", "R1", "R2"], "excluded": []}

    assert investigate.read_submission({**reply, "basis": ["R0"]}, submission)[1] == "contradiction"
    verdict = investigate.read_verdict(reply, asked.spec)
    assert asked.cites_original(verdict, [("route_bounds", "d", tuple(found.refs[code] for code in reply["basis"]))])
    # The arrival's own cells say nothing about the outflows, and a record without a shown cell is no reading.
    assert not asked.cites_original(verdict, [("counterpart_cells", "d", ((*found.refs["R0"], 3),))])
    assert not asked.cites_original(verdict, [("counterpart_cells", "d", tuple(found.refs.values()))])


def _question_case(client, make_case):
    from test_decisions_evidence_trace import _question_case as case
    return case(client, make_case)


def test_a_destination_question_shows_uses_and_holds_each_option_to_its_own_rivals(client, make_case):
    cid, _rows, binding = _question_case(client, make_case)
    options = {"R1": "仅R1", "R2": "仅R2", "ALL": "全部", "RANGE": "区间", "DEFER": "待核"}

    found, rows = evidence_trace.destination_dossier(evidence_trace._question(binding), options)
    asked = evidence_trace.destination_inquiry(found, options, "DEFER")

    packet = json.loads(found.text)
    assert packet["版本"] == "trace-dossier-v4" and packet["本笔入账"] == "R0" and len(packet["表"]) == 1
    assert [row.part for row in rows] == ["到账", "候选出账", "候选出账"]
    assert found.rivals == ("row:R1", "row:R2", "opening:balance")
    against = asked.spec.against
    assert against["R1"] == ("row:R2", "opening:balance") and against["ALL"] == ("opening:balance",)
    assert against["RANGE"] == against["DEFER"] == ()
    assert set(asked.spec.requires["ALL"]) == set(asked.spec.requires["RANGE"]) == {"R0", "R1", "R2"}
    with pytest.raises(ValueError):
        evidence_trace.destination_inquiry(found, {**options, "R9": "不在题内"}, "DEFER")

    compared = evidence_trace.RECORD_TOOLS["compare_cells"].run(binding, {"record": 1, "other": 2})
    assert "R1与R2原格按用途比对" in compared.text and "不同对方账号或卡号" in compared.text, compared.text
    with pytest.raises(ArgumentError):
        evidence_trace.RECORD_TOOLS["compare_cells"].run(binding, {"record": 1, "other": 3})


def test_a_column_answer_names_shown_columns_and_its_own_contenders():
    spec = evidence_import.column_spec(3, [3, 5, 12], ("amount", "balance", "NONE"), {"amount": [12, 5], "balance": [], "NONE": []}, "NONE")
    assert spec.refs == ("C3", "C5", "C12") and spec.rivals == ("column:5", "column:12")
    assert spec.against == {"amount": ("column:5", "column:12"), "balance": (), "NONE": ()}
    submission = investigate.Submission(("amount", "balance", "NONE"), spec)
    reply = {"answer": "balance", "confidence": 0.8, "basis": ["C3"], "excluded": []}
    assert investigate.read_submission(reply, submission)[1] is None
    named = [{"rival": "column:5", "why": "balance_mismatch", "refs": ["C5"]}]
    assert investigate.read_submission({**reply, "excluded": named}, submission)[1] == "contradiction"
    assert investigate.read_submission({**reply, "answer": "amount", "excluded": named}, submission)[1] is None
    with pytest.raises(ValueError):
        evidence_import.column_spec(3, [3, 5], ("amount", "NONE"), {"amount": [9], "NONE": []}, "NONE")
    with pytest.raises(ValueError):
        evidence_import.column_spec(3, [3, 5], ("amount", "balance", "NONE"), {"amount": [5], "NONE": []}, "NONE")


def test_the_whole_exchange_reads_the_originals_and_hands_in_one_structured_answer(client, make_case):
    """Through the real gate: dossier, procedure, one side-by-side read, then submit_verdict."""
    from types import SimpleNamespace
    import test_official_review_mcp as gate
    from app.services.official_review_gateway import OfficialReviewProvider
    from test_investigation_protocol import Host
    from test_official_review_tools import calls

    cid, binding, group = _group_case(client, make_case)
    found, rows = evidence_pair.dossier(cid, group, 0, NEW)
    asked = evidence_pair.inquiry(found, "R1", NEW, "DEFER")
    reads = []

    def tracked(name, tool):
        def run(bound, target):
            finding = tool.run(bound, target)
            reads.append((name, "", finding.cited))
            return finding
        return tool._replace(run=run)

    tools = {name: tracked(name, evidence_pair.TOOLS[name]) for name in evidence_pair.REVIEW_TOOLS}
    schemas = {name: evidence_pair.schema(name, len(group.records)) for name in tools}
    good = {"answer": "R2", "confidence": 0.9, "basis": ["R1", "R2"], "excluded": []}
    host = Host(lambda session: session.review(prompt=host.prompt))
    with gate._model([calls("compare_cells", {"record": 1, "other": 2}), calls(wire.SUBMIT, good, "c2")]) as (port, seen):
        provider = OfficialReviewProvider({gate.MODEL: ("127.0.0.1", port)}, host, wire.CHAT)
        result = investigate.agent(provider, SimpleNamespace(first={}), found.text, "哪条与锚点是同一笔？", NEW, tools,
                                   schemas, binding, lambda: True, require_confidence=True, verdict=asked.spec,
                                   supplement=divergence(rows, {"d1-2b": "R2", "d3-nano": "R3"}))

    assert (result.reason, result.answer) == (None, "R2"), result
    assert found.text in host.prompt and procedures.block("pair-correspondence") in host.prompt
    assert "首判分歧点：R2与R3" in host.prompt
    assert "原格按用途比对" in seen[1]["messages"][-1]["content"]
    assert asked.cites_original(result.verdict, reads)
