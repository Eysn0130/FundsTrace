"""The program's lines for and against a use of a column. Synthetic tables only."""
import pytest

from app.services.decisions import column_evidence as told
from app.services.decisions import calibration, evidence_import, evidence_lines, import_assessed, investigate
from app.services.decisions.evidence_lines import AGAINST, FOR, UNKNOWN, Line

PEOPLE = ("合成甲贸易有限公司", "李思远", "王秋实", "赵明川", "钱伯庸", "周子衡")


def table(companion, *, asked="兜底人账号", names=PEOPLE, own="陈本户", heads=("兜底人名称",), party="对方户名"):
    """Six rows: the asked column, the party's name and one name column per head."""
    columns = companion if isinstance(companion, list) else [companion]
    rows = [(at + 2, {1: own, 2: f"62290000000000{at:02d}", 3: names[at], **{4 + n: cells[at] for n, cells in enumerate(columns)}})
            for at in range(6)]
    return evidence_import.region("t.csv", 1, {1: "本方户名", 2: asked, 3: party, **{4 + n: head for n, head in enumerate(heads)}},
                                  rows, decided={1: "self_name", 3: "counter_name"})


def stands(*args, **more):
    line = told.companion(table(*args, **more), 2)
    assert line.code == "COMPANION" and not any(name in line.text for name in (*PEOPLE, "陈本户", "吴另人"))
    return line


def changed(at, name):
    return tuple(name if n == at else kept for n, kept in enumerate(PEOPLE))


def test_the_same_people_row_by_row_speak_for_the_column_and_are_counted():
    line = stands(PEOPLE)
    assert line.stands == FOR and line.numbers["people"] == 6 and "6个不同" in line.said


def test_clear_other_people_on_two_rows_speak_against_and_the_rows_are_named():
    # One row alone may be a short form of the name or a slip.
    assert stands(changed(3, "吴另人")).stands == UNKNOWN
    line = stands((*PEOPLE[:3], "吴另人", "郑另人", PEOPLE[5]))
    assert (line.stands, line.rows) == (AGAINST, (5, 6)) and "见第5、6行" in line.text


@pytest.mark.parametrize("name", [(1, "李*远"), (1, "李**"), (0, "合成甲贸易"), (0, "合成甲贸易有限责任公司"), (1, "李思遠"), (1, "李思迈")])
def test_a_mask_a_cut_or_a_spelling_is_not_another_person(name):
    # One wrong character cannot be told from a slip: it speaks for neither side.
    assert stands(changed(*name)).stands == UNKNOWN


def test_brackets_of_another_width_are_the_same_name():
    names = ("合成（甲）公司", *PEOPLE[1:])
    assert stands(("合成(甲)公司", *PEOPLE[1:]), names=names).stands == FOR


def test_one_name_on_every_row_proves_little():
    line = stands(("李思远",) * 6, names=("李思远",) * 6)
    assert line.stands == UNKNOWN and line.numbers["people"] == 1


def test_the_books_own_holder_speaks_against_only_where_the_rows_name_somebody_else():
    line = stands(("陈本户",) * 6)
    assert line.stands == AGAINST and "本账户自己" in line.said
    assert stands(("陈本户",) * 6, names=("陈本户",) * 6).stands == UNKNOWN
    # Filled on the holder's own transfers alone, it agrees wherever it is filled.
    assert stands(("陈本户", "陈本户", "陈本户", "", "", ""), names=("陈本户", "陈本户", "陈本户", *PEOPLE[3:])).stands == UNKNOWN


def test_one_short_form_repeated_is_one_doubt():
    line = stands(("滨海电网",) * 3 + PEOPLE[3:], names=("电网滨海公司",) * 3 + PEOPLE[3:])
    assert line.stands == UNKNOWN


@pytest.mark.parametrize("party", ["陈本户", ""])
def test_a_transfer_between_the_holders_own_accounts_says_nothing_against(party):
    line = stands(changed(3, "陈本户"), names=(*PEOPLE[:3], party, *PEOPLE[4:]))
    assert line.stands == FOR and line.numbers["same_rows"] == 5


def test_only_the_whole_word_makes_a_companion():
    other = ("吴另人",) * 6
    for head in ("兜底名称", "兜底人单位名称", "人名称", "名称", "兜底人地址"):
        assert stands(other, heads=(head,)).stands == UNKNOWN
    for asked, head in (("交易伙伴卡号", "交易伙伴户名"), ("BackerAcctNo", "Backer Name"), ("兜底人的账号", "兜底人的名称"), ("兜底人账户号", "兜底人账户名称")):
        assert stands(other, asked=asked, heads=(head,)).stands == AGAINST, (asked, head)


def test_several_companions_have_to_say_the_same():
    heads, other = ("兜底人名称", "兜底人户名"), ("吴另人",) * 6
    assert stands([PEOPLE, other], heads=heads).stands == UNKNOWN
    assert stands([other, other], heads=heads).stands == AGAINST
    assert stands([PEOPLE, PEOPLE], heads=heads).stands == FOR


def test_rows_without_the_partys_name_are_counted_and_decide_nothing():
    line = stands(PEOPLE, names=("", "") + PEOPLE[2:])
    assert line.stands == FOR and line.numbers["blank_rows"] == 2 and "另有2行" in line.said
    assert stands(PEOPLE, names=("",) * 6).stands == UNKNOWN


def test_the_party_name_column_itself_may_be_the_companion():
    assert stands(PEOPLE, asked="对方账号", heads=("备注",)).stands == FOR


LINES = (Line("BALANCE", FOR, "一"), Line("ONLY", UNKNOWN, "二"))


@pytest.mark.parametrize("lines,cited,needed,reason", [
    (LINES, ("BALANCE",), ("BALANCE",), None), (LINES, ("BALANCE", "HEADING"), ("BALANCE",), None),
    (LINES, (), (), evidence_lines.UNCITED), (LINES, ("HEADING",), ("BALANCE",), evidence_lines.UNCITED),
    (LINES, ("BALANCE", "ONLY"), ("BALANCE",), evidence_lines.UNCITED), (LINES, ("BALANCE", "DAYS"), ("BALANCE",), evidence_lines.UNCITED),
    # Where the domain asks for the heading only, the heading alone is still not enough; one line that speaks for it is.
    (LINES[1:], ("HEADING",), ("HEADING",), evidence_lines.UNCITED), (LINES, ("HEADING",), ("HEADING",), evidence_lines.UNCITED),
    (LINES, ("HEADING", "BALANCE"), ("HEADING",), None),
    # One line against ends it, whatever is cited.
    ((*LINES, Line("DAYS", AGAINST, "三")), ("BALANCE",), ("BALANCE",), evidence_lines.CONTRADICTED),
])
def test_an_answer_stands_only_on_lines_that_speak_for_it(lines, cited, needed, reason):
    assert evidence_lines.refusal(lines, cited, needed) == reason


def test_an_answer_the_program_shows_no_lines_for_may_rest_on_the_heading_and_the_card_says_so():
    lines = {"PARTY": (Line("ALONE", FOR, "一"), Line("BOOKS", UNKNOWN, "二"))}
    options = {"PARTY": "对方的号码", "OWN": "本账户", "THIRD": "别的人或单位", "NOT": "不是账号", "NEW": "不属于以上"}
    card = evidence_lines.cards(lines, options)
    assert "没有列出核对行的答案不受此限" in card and "没有列出核对行的答案不受此限" in investigate.HANDED_BACK["basis_unsupported"]
    # Neither text sends the review to one answer: no option is named but the one whose lines follow.
    assert [name for name in options.values() if name in card] == ["对方的号码"]
    assert not any(said in text for said in ("判不出", *options.values()) for text in (evidence_lines.CARD, investigate.HANDED_BACK["basis_unsupported"]))
    asked = investigate.Submission((*options, "OPEN"), evidence_lines.spec(lines, told.needs), False)
    given_back = {answer for answer in asked.options if investigate.unsupported({"answer": answer, "basis": ["HEADING"]}, asked)}
    assert given_back == {"PARTY"}


def test_the_hand_in_names_lines_and_has_no_field_for_rivals():
    spec = evidence_lines.spec({"balance": LINES}, told.needs)
    assert spec.refs == ("BALANCE", "ONLY", "HEADING") and spec.requires == {"balance": ("BALANCE",)}
    asked = investigate.Submission(("balance", "NONE"), spec, False)
    assert set(investigate.submission_schema(asked)["properties"]) == {"answer", "basis"}
    assert investigate.read_submission({"answer": "balance", "basis": ["BALANCE", "BALANCE"]}, asked) == (
        {"answer": "balance", "basis": ["BALANCE"]}, None, 1)
    assert investigate.read_submission({"answer": "balance", "basis": ["HEADING"]}, asked)[1] == "contradiction"
    assert investigate.read_submission({"answer": "balance", "basis": ["R1"]}, asked)[1] == "out_of_range"
    assert investigate.read_submission({"answer": "balance", "basis": ["BALANCE"], "excluded": []}, asked)[1] == "missing_field"
    assert investigate.read_submission({"answer": "NONE", "basis": ["HEADING"]}, asked)[1] is None


@pytest.mark.parametrize("narrowed,second_book", [(False, False), (True, False), (False, True), (True, True)])
def test_a_calibration_entry_can_name_every_question_the_lines_belong_to(narrowed, second_book):
    named = import_assessed.question(narrowed, second_book)
    assert told.VERSION in named and calibration._QUESTION.fullmatch(named)


def _marks(codes, balances=None):
    heads = "交易时间,交易金额,标记,账号,对方" + (",余额" if balances else "")
    rows = [(at + 2, {1: f"2026-01-01 10:0{at}:00", 2: amount, 3: codes[at], 4: "SYN-A", 5: "SYN-B",
                      **({6: balances[at]} if balances else {})}) for at, amount in enumerate(("100.00", "20.00", "3.00", "4.00"))]
    return evidence_import.region("t.csv", 1, dict(enumerate(heads.split(","), 1)), rows, decided={
        1: "txn_time", 2: "amount", 4: "self_account", 5: "counter_name", **({6: "balance"} if balances else {})})


@pytest.mark.parametrize("codes,balances,stands", [
    # Codes the rules do not know, an empty cell or one code alone: nothing speaks against the use, it cannot be checked.
    (("J", "D", "J", "D"), None, UNKNOWN),
    (("借", "贷", "", "贷"), None, UNKNOWN),
    # One step that does not close happens in the right column too: a payment left out, a reversal under its old word.
    (("贷", "借", "借", "借"), ("1100.00", "1080.00", "1077.00", "1081.00"), UNKNOWN),
    # Every step the wrong way: the holder's own books write the two words the other way round.
    (("借", "借", "贷", "贷"), ("1100.00", "1120.00", "1117.00", "1113.00"), UNKNOWN),
    (("贷", "借", "借", "借"), ("1100.00", "1080.00", "1077.00", "1073.00"), UNKNOWN),
])
def test_a_balance_never_speaks_against_a_direction(codes, balances, stands):
    lines = told.use_lines(0, _marks(codes, balances), "direction", 3, None)
    assert (AGAINST in {line.stands for line in lines}) == (stands == AGAINST)
    assert [line.stands for line in lines if line.code == "BALANCE"] == [stands] * bool(balances)
    assert (evidence_lines.refusal(lines, ("HEADING",), ("HEADING",)) == evidence_lines.CONTRADICTED) == (stands == AGAINST)


def _balances(amounts, stated, *, newest=False):
    """A book with an undecided balance column 3 and another undecided column 4. `stated`: (column 3, column 4) per row."""
    rows = [(f"2026-01-{at + 1:02d}", amount, "贷" if amount > 0 else "借", one, two) for at, (amount, (one, two)) in enumerate(zip(amounts, stated))]
    rows = [(at + 2, dict(enumerate((day, str(abs(amount)), one, two, way), 1))) for at, (day, amount, way, one, two) in enumerate(rows[::-1] if newest else rows)]
    return evidence_import.region("t.csv", 1, {1: "交易日期", 2: "交易金额", 3: "当前余额", 4: "账面余额", 5: "借贷标志"}, rows,
                                  decided={1: "txn_time", 2: "amount", 5: "direction"})


@pytest.mark.parametrize("newest", [False, True])
@pytest.mark.parametrize("blanks", [False, True])
def test_another_column_that_closes_speaks_against_a_balance_and_the_order_of_the_file_does_not(newest, blanks):
    amounts, total, book = [500, -30, 70, -45, 25, -60, 15, -20], 1000, []
    for amount in amounts:
        total += amount
        book.append(str(total))
    shown = ["" if blanks and at % 2 else text for at, text in enumerate(book)]
    region = _balances(amounts, [("7000", text) for text in shown], newest=newest)
    assert import_assessed.broken_steps(region, "balance", 4)[1] == 0
    line = told._broken(region, "balance", 3)
    assert line.stands == AGAINST and "换成第4列" in line.said
    # The right column under a file nobody can order: nothing else closes, so nothing speaks against it.
    mixed = [book[at] for at in (3, 0, 6, 1, 7, 4, 2, 5)]
    region = _balances(amounts, [(text, "7000") for text in mixed])
    assert import_assessed.broken_steps(region, "balance", 3)[1] >= 4
    assert told._broken(region, "balance", 3).stands == UNKNOWN


OWN = "6222000000000018"


@pytest.mark.parametrize("own,cells,stands", [
    ((OWN,) * 6, {}, FOR), ((OWN, "", "", "", "", ""), {}, FOR), ((OWN,) * 6, {3: OWN}, AGAINST),
    ((OWN, "", "", "", "", ""), {3: OWN}, AGAINST),  # written once for all rows
    (("6222********0018",) * 6, {3: OWN}, UNKNOWN), (("",) * 6, {}, UNKNOWN),
    # Two own accounts in one table: the other one is a party like any other.
    ((OWN, OWN, OWN, "6222000000000026", "6222000000000026", "6222000000000026"), {3: OWN}, FOR),
])
def test_the_own_number_line_says_only_what_was_compared(monkeypatch, own, cells, stands):
    monkeypatch.setattr(told.second_book, "partners", lambda *_: {})
    monkeypatch.setattr(told.second_book, "count", lambda *_: None)
    monkeypatch.setattr(told.party, "_holders", lambda *_: {})
    rows = [(at + 2, {1: own[at], 2: cells.get(at, f"62290000000000{at:02d}"), 3: PEOPLE[at]}) for at in range(6)]
    region = evidence_import.region("t.csv", 1, {1: "本方账号", 2: "兜底人账号", 3: "对方户名"}, rows, decided={1: "self_account", 3: "counter_name"})
    [line] = [line for line in told.party_lines(0, region, 2) if line.code == "OWN"]
    assert line.stands == stands


@pytest.mark.parametrize("split,stands", [(1, UNKNOWN), (3, AGAINST)])
def test_the_name_lines_follow_the_proof_in_force(monkeypatch, split, stands):
    monkeypatch.setattr(told.second_book, "partners", lambda *_: {})
    monkeypatch.setattr(told.second_book, "count", lambda *_: None)
    number = lambda at: f"62290000000000{at:02d}"
    # An account whose holder was renamed: the row names one of the two.
    monkeypatch.setattr(told.party, "_holders", lambda *_: {number(5): {"周子衡", "合成旧名商行"}})
    names = [*PEOPLE, *(f"第{word}合成商行" for word in "甲乙丙丁戊己")]
    rows = [(at + 2, {1: number(at), 2: names[at]}) for at in range(12)] + [(at + 14, {1: number(at), 2: "吴另人"}) for at in range(split)]
    region = evidence_import.region("t.csv", 1, {1: "交易伙伴账号", 2: "对方户名"}, rows, decided={2: "counter_name"})
    lines = {line.code: line.stands for line in told.party_lines(0, region, 1)}
    assert lines["PAIRS"] == stands and lines["NAMES"] == UNKNOWN
    assert (stands == AGAINST) == told.party.names_against(region, 1, {})
