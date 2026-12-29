"""What a table holds that no rule reads is said the same way after a restart and in a case that was exported and opened again,
where the import's own receipt is gone. Synthetic files only."""
import pytest

from app import case_packages, db
from app.table_unseen_headings import read_unread_note, unread_note
from test_statements_of_unseen_banks import OWN, workbook
from test_unread_files import bring_in

TITLES = ["本方账号", "交易日期", "支出金额", "收入金额", "余额", "对方户名", "摘要"]


def rows(count, first=1, *more):
    held, found = 1000, []
    for n in range(first, first + count):
        held -= 10 * n
        found.append([OWN, f"2025-03-{n:02d}", f"{10 * n}.00", "", f"{held}.00", f"合成乙{n}", "货款", *more])
    return found


def said(client, case):
    """({amount: what is said of the columns nobody read}, whether everything imported was read)."""
    flows = client.get(f"/api/v1/cases/{case}/flows", params={"page_size": 100}).json()["items"]
    notes = {row["amount"]: [note for note in client.get(f"/api/v1/cases/{case}/flows/{row['id']}/sources").json()["account_readings"] if "未读取的列" in note]
             for row in flows}
    return notes, client.get(f"/api/v1/cases/{case}/stats").json()["import_coverage"]["financial_interpretation_complete"]


def after(client, case, again):
    if again == "exported":
        return case_packages.import_package(case_packages.export_package(case)[0])["case_id"]
    db.close(5)
    db._closed = False
    return case


@pytest.mark.parametrize("again", ["restarted", "exported"])
def test_unread_columns_are_named_on_each_payment_of_their_table(client, make_case, again):
    """Two tables in one sheet, the second without such a column."""
    first, second = [*TITLES, "业务说明码", "备用信息"], [*TITLES, "交易渠道", "交易地点"]
    case = make_case("SYN columns")
    bring_in(client, case, "a.xlsx", workbook(first, *rows(3, 1, "K7", "甲类"), second, *rows(3, 4, "网银", "合成市")))
    before = said(client, case)
    named = ["所在表未读取的列：「业务说明码」、「备用信息」。"]
    assert before[0] == {f"{10 * n}.00": [] if 4 <= n <= 6 else named for n in range(1, 7)}
    assert said(client, after(client, case, again)) == before


@pytest.mark.parametrize("again", ["restarted", "exported"])
def test_a_payment_beside_the_table_leaves_the_case_incomplete(client, make_case, again):
    from test_second_table_under_an_unknown_heading import HEAD, OWN, ledger
    beside = [["2025-03-04 10:00:00", "77.10", "合成乙"] if n == 3 else ["", "", ""] for n in range(8)]
    case = make_case("SYN beside")
    bring_in(client, case, "a.csv", ("\n".join(map(",".join, [HEAD + ["", "", ""], *(left + right for left, right in zip(ledger(OWN), beside))])) + "\n").encode())
    before = said(client, case)
    assert not before[1] and said(client, after(client, case, again)) == before


def test_a_long_list_keeps_what_fits_and_says_how_many():
    note = unread_note([[n, "说明" * 20] for n in range(1, 60)])
    columns, total = read_unread_note(note)
    assert len(note.encode("utf-8")) <= 1000 and total == 59 and 5 < len(columns) < 59 and columns[0] == (1, "说明" * 20)
    for wrong in ("", "[]", '{"columns":[],"total":-1}', '{"columns":[[1,2]],"total":1}', '{"columns":[[0,"甲"]],"total":1}', '{"columns":[]}'):
        assert read_unread_note(wrong) is None


def test_a_case_with_long_headings_in_chinese_can_be_exported(client, make_case):
    """A package keeps 1,024 bytes of a note: what does not fit is counted, and a heading that is cut shows it."""
    headings = [f"第{turn}项{'原表备用说明' * 9}" for turn in range(1, 21)]
    case = make_case("SYN long")
    bring_in(client, case, "a.xlsx", workbook([*TITLES, *headings], *rows(4, 1, *(f"K{turn}" for turn in range(20)))))
    before = said(client, case)
    assert all(len(notes) == 1 and f"「{headings[0][:39]}…」" in notes[0] and "等 20 列" in notes[0] for notes in before[0].values())
    assert said(client, after(client, case, "exported")) == before


def test_a_table_read_whole_says_nothing(client, make_case):
    case = make_case("SYN whole")
    bring_in(client, case, "a.xlsx", workbook(TITLES, *rows(4)))
    notes, whole = said(client, case)
    assert whole and set(map(tuple, notes.values())) == {()}
    assert not db.q_raw("select 1 from import_records where contains(details_json,'unread_columns')")
