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


def test_one_clear_other_person_speaks_against_and_its_row_is_named():
    line = stands(changed(3, "吴另人"))
    assert (line.stands, line.rows) == (AGAINST, (5,)) and "见第5行" in line.text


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


def test_the_books_own_holder_speaks_against_even_where_the_rows_name_it():
    line = stands(("陈本户",) * 6, names=("陈本户",) * 6)
    assert line.stands == AGAINST and "本账户自己" in line.said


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
    # One line against ends it, whatever is cited.
    ((*LINES, Line("DAYS", AGAINST, "三")), ("BALANCE",), ("BALANCE",), evidence_lines.CONTRADICTED),
])
def test_an_answer_stands_only_on_lines_that_speak_for_it(lines, cited, needed, reason):
    assert evidence_lines.refusal(lines, cited, needed) == reason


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
    # Four rows that close leave more than one reading; every step the wrong way is another matter.
    (("借", "借", "贷", "贷"), ("1100.00", "1120.00", "1117.00", "1113.00"), AGAINST),
    (("贷", "借", "借", "借"), ("1100.00", "1080.00", "1077.00", "1073.00"), UNKNOWN),
])
def test_only_a_balance_that_fails_nearly_everywhere_speaks_against_a_direction(codes, balances, stands):
    lines = told.use_lines(0, _marks(codes, balances), "direction", 3, None)
    assert (AGAINST in {line.stands for line in lines}) == (stands == AGAINST)
    assert [line.stands for line in lines if line.code == "BALANCE"] == [stands] * bool(balances)
    assert (evidence_lines.refusal(lines, ("HEADING",), ("HEADING",)) == evidence_lines.CONTRADICTED) == (stands == AGAINST)
