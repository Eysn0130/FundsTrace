"""One account printed once for each of its cards (ruling of 2026-12-25): one posting where number and balance tell, else both and a question.

Since 2026-12-26 the balance tells without a number where the balance right before, in the same file, leads to it with
one payment (``test_two_cards_one_balance.py``); the first posting of a file has none, so there both still count.
"""
import io
import json
import zipfile

import pytest

from app import same_side_pairs
from test_automatic_table_import import preview
from test_folder_evidence import complete
from test_posting_prints import asked, counted

HEAD = ("交易卡号,交易账号,交易时间,交易金额,交易余额,收付标志,交易对手账卡号,现金标志,对手户名,对手身份证号,对手开户银行,摘要说明,交易币种,"
        "交易网点名称,交易发生地,交易是否成功,传票号,IP地址,MAC地址,对手交易余额,交易流水号,日志号,凭证种类,凭证号,交易柜员号,备注,交易类型,查询反馈结果原因").split(",")
CARDS = ("6222000000000011", "6222000000000022")
LEDGER = [("2030-04-01 09:00:01", "进", "100.00", "1100.00", "S1"), ("2030-04-02 09:00:02", "出", "30.00", "1070.00", "S2"),
          ("2030-04-03 09:00:03", "出", "5.00", "1065.00", "S3")]


def _row(card, when, flag, amount, balance, number, **other):
    known = {"交易卡号": card, "交易账号": "9990001000200030004", "交易时间": when, "交易金额": amount, "交易余额": balance, "收付标志": flag,
             "交易对手账卡号": "9990001000200030099", "对手户名": "拟乙", "摘要说明": "转账", "交易币种": "人民币", "交易是否成功": "成功",
             "交易流水号": number, "日志号": f"L{number}", **other}
    return ",".join(known.get(name, "") for name in HEAD)


def _put(client, case, rows, carrier):
    data = "\n".join([",".join(HEAD), *rows, ""]).encode()
    if carrier == "zip":
        box = io.BytesIO()
        with zipfile.ZipFile(box, "w") as archive:
            archive.writestr("ledger.csv", data)
        data = box.getvalue()
    view = preview(client, case, data, f"ledger.{carrier}")
    job = complete(client, case, view, ready=bool(view.get("ready_evidence") or view.get("layout_review")))
    assert job["stage"] == "done", job


def _found(database, case):
    rows = database.q_raw("""select f.amount,f.balance from effective_flows f where case_id=? order by trade_time,balance""", [case])
    held = database.q_raw("select count(*) n from import_records where case_id=? and disposition='unresolved'", [case])[0]["n"]
    asked = database.q_raw("select count(*) n from same_side_group_pairs where case_id=?", [case])[0]["n"]
    return [format(row["amount"], ".2f") for row in rows], held, asked


carriers = pytest.mark.parametrize("carrier", ["csv", "zip"])


@carriers
@pytest.mark.parametrize("mixed", [False, True], ids=["card by card", "row by row"])
def test_a_ledger_printed_for_two_cards_counts_once(client, database, make_case, carrier, mixed):
    case = make_case("Synthetic two prints")
    rows = [_row(card, *line) for card in CARDS for line in LEDGER]
    _put(client, case, [rows[index] for index in (0, 3, 1, 4, 2, 5)] if mixed else rows, carrier)
    assert _found(database, case) == (["100.00", "30.00", "5.00"], 0, 0)


@carriers
def test_two_payments_of_one_moment_printed_twice_stay_two(client, database, make_case, carrier):
    case = make_case("Synthetic fee and payment")
    lines = [LEDGER[0], ("2030-04-02 09:00:02", "出", "30.00", "1070.00", "S2"), ("2030-04-02 09:00:02", "出", "1.00", "1069.00", "S2")]
    _put(client, case, [_row(card, *line) for card in CARDS for line in lines], carrier)
    assert _found(database, case) == (["100.00", "1.00", "30.00"], 0, 0)


@carriers
@pytest.mark.parametrize("missing", ["number", "balance", "both"])
def test_without_a_number_or_a_balance_both_count_and_are_asked(client, database, make_case, carrier, missing):
    case = make_case("Synthetic unproved prints")
    when, flag, amount, balance, number = LEDGER[1]
    line = (when, flag, amount, "" if missing != "number" else balance, "" if missing != "balance" else number)
    _put(client, case, [_row(card, *line, 日志号="") for card in CARDS], carrier)
    assert _found(database, case) == (["30.00", "30.00"], 0, 1)


@carriers
def test_cards_whose_balances_run_on_their_own_are_two(client, database, make_case, carrier):
    case = make_case("Synthetic own balances")
    _put(client, case, [_row(CARDS[0], "2030-04-01 09:00:01", "进", "100.00", "500.00", "S1"), _row(CARDS[0], "2030-04-02 09:00:02", "出", "30.00", "470.00", "S2"),
                        _row(CARDS[1], "2030-04-01 11:00:01", "出", "70.00", "500.00", "S9"), _row(CARDS[1], "2030-04-02 09:00:02", "出", "30.00", "470.00", "S2")], carrier)
    assert _found(database, case) == (["100.00", "70.00", "30.00", "30.00"], 0, 0)


@carriers
def test_a_print_is_met_again_by_a_later_upload(client, database, make_case, carrier):
    case = make_case("Synthetic uploaded again")
    _put(client, case, [_row(CARDS[1], *line) for line in LEDGER], carrier)
    _put(client, case, [_row(card, *line) for card in CARDS for line in LEDGER], carrier)
    assert _found(database, case)[:2] == (["100.00", "30.00", "5.00"], 0)


def _two_holders(client, make_case, numbers=("S1", "S2", "S3"), accounts=("9990001000200030004",) * 2, cards=CARDS, holders=("拟甲", "拟丙")):
    case = make_case("Synthetic two holders")
    rows = [_row(card, when, flag, amount, balance, number, 日志号="", 交易账号=account) + f",{name}"
            for card, name, account in zip(cards, holders, accounts) for (when, flag, amount, balance, _), number in zip(LEDGER, numbers)]
    data = "\n".join([",".join([*HEAD, "本方户名"]), *rows, ""]).encode()
    view = preview(client, case, data, "ledger.csv")
    job = complete(client, case, view, ready=bool(view.get("ready_evidence") or view.get("layout_review")))
    assert job["stage"] == "done", job
    return case


def test_one_account_under_two_holder_names_counts_a_proved_payment_once(client, database, make_case):
    """One complete account number is one account, and one transaction number with one balance is one payment of it,
    whatever holder a row writes (ruling of 2026-12-26). Two files already counted it once; one file counted all six,
    and asked nothing. The two names stay in the rows, and the account says that they differ."""
    case = _two_holders(client, make_case)
    assert _found(database, case) == (["100.00", "30.00", "5.00"], 0, 0)
    names = {row["name"] for row in database.q_raw("""select json_extract_string(json_extract_string(details_json,'$.table_structure_basis'),
        '$.duplicate_support.own_name') name from import_records where case_id=? and disposition='duplicate'""", [case])}
    assert names == {"拟丙"}


def test_two_holder_names_without_a_number_count_and_are_asked(client, database, make_case):
    """The balance alone proves nothing under two cards and two holders: every row counts, none of them silently."""
    case = _two_holders(client, make_case, numbers=("", "", ""))
    assert _found(database, case) == (["100.00", "100.00", "30.00", "30.00", "5.00", "5.00"], 0, 3)


@pytest.mark.parametrize("accounts,cards", [(("99900010****30004",) * 2, CARDS), (("9990001000200030004", "9990001000200030077"), CARDS[:1] * 2),
                                            (("30004", "9990001000200030004"), CARDS[:1] * 2), (("30004",) * 2, CARDS),
                                            (("600010XXXX003",) * 2, CARDS), (("60001000###003",) * 2, CARDS)],
                         ids=["masked", "one card", "short", "short twice", "letters for digits", "signs for digits"])
def test_books_that_share_a_card_or_a_masked_account_are_never_joined_under_two_holders(client, database, make_case, accounts, cards):
    """The other side of that rule: the two rows do not write one complete account number, and two holders. Neither a
    shared card nor a masked or short account joins them, though number and balance are one."""
    case = _two_holders(client, make_case, accounts=accounts, cards=cards)
    assert _found(database, case)[:2] == (["100.00", "100.00", "30.00", "30.00", "5.00", "5.00"], 0)


@pytest.mark.parametrize("turned", [False, True], ids=["first holder first", "second holder first"])
@pytest.mark.parametrize("account,cards", [("30004", CARDS), ("600010XXXX003", CARDS), ("30004", CARDS[:1] * 2)], ids=["short", "letters for digits", "one card"])
@pytest.mark.parametrize("files", [1, 2])
def test_two_holders_of_a_short_or_masked_account_count_and_are_asked(client, database, make_case, account, cards, turned, files):
    """The same in one file and in two: nothing whole says that the books are one, whatever number and balance agree."""
    case = make_case("Synthetic two holders of a short account")
    listed = [[_row(card, when, flag, amount, balance, number, 日志号="", 交易账号=account) + f",{name}" for when, flag, amount, balance, number in LEDGER]
              for card, name in zip(cards, ("拟甲", "拟丙"))][::-1 if turned else 1]
    for number, rows in enumerate([sum(listed, [])] if files == 1 else listed):
        data = "\n".join([",".join([*HEAD, "本方户名"]), *rows, ""]).encode()
        view = preview(client, case, data, f"ledger{number}.csv")
        job = complete(client, case, view, ready=bool(view.get("ready_evidence") or view.get("layout_review")))
        assert job["stage"] == "done", job
    assert _found(database, case) == (["100.00", "100.00", "30.00", "30.00", "5.00", "5.00"], 0, 3)


@pytest.mark.parametrize("carrier", ["csv", "zip"])
def test_two_holders_of_one_whole_account_without_a_number_in_two_files(client, database, make_case, carrier):
    case = make_case("Synthetic two holders two files")
    for turn, (card, name) in enumerate(zip(CARDS, ("拟甲", "拟丙"))):
        rows = [_row(card, *line[:4], "", 日志号="") + f",{name}" for line in LEDGER]
        data = "\n".join([",".join([*HEAD, "本方户名"]), *rows, ""]).encode()
        view = preview(client, case, data, f"ledger{turn}.csv")
        assert complete(client, case, view, ready=bool(view.get("ready_evidence") or view.get("layout_review")))["stage"] == "done"
    assert counted(client, case) == (3, [("CNY", "135.00")]) and asked(client, case) == 0


@pytest.mark.parametrize("order", [(0, 1, 2), (0, 2, 1), (1, 0, 2), (1, 2, 0)])
@pytest.mark.parametrize("bridge", ["张**", ""], ids=["masked", "blank"])
@pytest.mark.parametrize("carrier", ["one file", "files", "zip", "two and one", "two and one, zip"])
def test_a_row_that_may_name_either_holder_joins_no_two(client, make_case, order, bridge, carrier):
    """A masked or blank holder may be either of the two: it is a copy of one of them, and the other counts and is asked."""
    case = make_case("Synthetic three prints")
    names = (bridge, "张三丰", "张四丰")
    files = [("\n".join([",".join([*HEAD, "本方户名"]), *(_row("", *LEDGER[1], 日志号="", 交易账号="30004") + f",{names[at]}" for at in listed), ""])).encode()
             for listed in ([order] if carrier == "one file" else [order[:2], order[2:]] if "two" in carrier else [[at] for at in order])]
    if "zip" in carrier:
        box = io.BytesIO()
        with zipfile.ZipFile(box, "w") as archive:
            for turn, data in enumerate(files):
                archive.writestr(f"part{turn}.csv", data)
        uploads = [("parts.zip", box.getvalue())]
    else:
        uploads = [(f"part{turn}.csv", data) for turn, data in enumerate(files)]
    for name, data in uploads:
        view = preview(client, case, data, name)
        assert complete(client, case, view, ready=bool(view.get("ready_evidence") or view.get("layout_review")))["stage"] == "done"
    assert (counted(client, case), asked(client, case)) == ((2, [("CNY", "60.00")]), 1)


def test_a_masked_writing_of_the_holder_is_no_second_one(client, database, make_case):
    case = _two_holders(client, make_case, accounts=("30004",) * 2, holders=("张三丰", "张*丰"))
    assert _found(database, case) == (["100.00", "30.00", "5.00"], 0, 0)


def test_the_question_can_be_answered(client, database, make_case):
    case = make_case("Synthetic answered")
    when, flag, amount, _, number = LEDGER[1]
    _put(client, case, [_row(card, when, flag, amount, "", number) for card in CARDS], "csv")
    flows = [row["id"] for row in database.q_raw("select id from effective_flows where case_id=? order by id", [case])]
    [group] = same_side_pairs.groups_for_rows(int(case), flows)
    answer = client.post(f"/api/v1/cases/{case}/same-side-decisions", json={
        "group_key": group["group_key"], "member_ids": [str(flow) for flow in flows], "verdict": "same",
        "analysis_revision": client.get("/api/graph", params={"case_id": case}).json()["analysis_revision"], "scope": "pair"})
    assert answer.status_code == 200, answer.text
    assert len(database.q_raw("select * from same_side_folds where case_id=? and flow_id<>kept_id", [case])) == 1


@carriers
@pytest.mark.parametrize("payee_first", [False, True])
def test_the_payees_own_record_is_not_withheld_beside_the_payers(client, database, make_case, carrier, payee_first):
    """Both sides' ledgers of one payment, each with its own number and balance: neither row is withheld."""
    case = make_case("Synthetic both sides")
    one, other = "9990001000200030004", "9990001000200030099"
    sides = [_row(CARDS[0], "2030-04-02 09:00:02", "出", "30.00", "1070.00", "S2", 对手户名=""),
             _row(CARDS[1], "2030-04-02 09:00:02", "进", "30.00", "88.00", "T7", 交易账号=other, 交易对手账卡号=one, 对手户名="")]
    for row in reversed(sides) if payee_first else sides:
        _put(client, case, [row], carrier)
    said = database.q_raw("select disposition,count(*) n from import_records where case_id=? and disposition<>'metadata' group by all", [case])
    assert {row["disposition"]: row["n"] for row in said} == {"imported": 2}


PLAIN = "交易卡号,交易账号,交易时间,交易金额,交易余额,收付标志,交易对手账卡号,对手户名,摘要说明,交易币种,交易流水号".split(",")


def _sheet(rows, extra=(), head=None):
    names = head or [*PLAIN, *extra]
    return [names, *([dict(zip(HEAD, row.split(","))).get(name, "") for name in names] for row in rows)]


def _csv(client, case, rows, extra=(), **options):
    data = "\n".join(",".join(line) for line in [*_sheet(rows, extra), []]).encode()
    view = preview(client, case, data, "ledger.csv")
    job = complete(client, case, view, ready=bool(view.get("ready_evidence") or view.get("layout_review")))
    assert job["stage"] == "done", job
    return view["import_id"], str(job["result"]["batch_id"])


@pytest.mark.parametrize("extra", ["备注", "交易说明", "附言", "用途"])
def test_a_second_text_column_withholds_neither_print(client, database, make_case, extra):
    case = make_case("Synthetic second text")
    _csv(client, case, [_row(card, *line) for card in CARDS for line in LEDGER], [extra])
    assert _found(database, case) == (["100.00", "30.00", "5.00"], 0, 0)


@carriers
def test_a_table_of_zero_balances_states_none(client, database, make_case, carrier):
    case = make_case("Synthetic zero balances")
    _put(client, case, [_row(card, when, flag, amount, "0.00", number) for card in CARDS for when, flag, amount, _, number in LEDGER], carrier)
    amounts, held, asked = _found(database, case)
    assert (sorted(amounts), held, asked) == (["100.00", "100.00", "30.00", "30.00", "5.00", "5.00"], 0, 3)


@carriers
def test_a_posting_both_pages_print_counts_once_though_each_page_reads_on(client, database, make_case, carrier):
    """Each page writes its card's own payments and both the interest: by their time the two are one ledger."""
    case = make_case("Synthetic emptied account")
    interest = ("2030-04-30 23:00:00", "进", "0.50", "0.50", "S9")
    pages = [[("2030-04-01 09:00:01", "进", "1000.00", "1000.00", "S1"), ("2030-04-01 10:00:01", "出", "1000.00", "0.00", "S2"), interest],
             [("2030-04-02 09:00:01", "进", "2000.00", "2000.00", "S3"), ("2030-04-02 10:00:01", "出", "2000.00", "0.00", "S4"), interest]]
    _put(client, case, [_row(card, *line) for card, page in zip(CARDS, pages) for line in page], carrier)
    assert _found(database, case) == (["1000.00", "1000.00", "2000.00", "2000.00", "0.50"], 0, 0)


@pytest.mark.parametrize("known,expected", [("both", (3, 0, 0)), ("number", (6, 0, 3)), ("balance", (4, 0, 1))])
def test_a_sheet_for_each_card_is_read_as_one_file(client, database, make_case, known, expected):
    from openpyxl import Workbook
    case = make_case("Synthetic sheets")
    book = Workbook()
    book.remove(book.active)
    for title, card in zip(("甲", "乙"), CARDS):
        sheet = book.create_sheet(title)
        for line in _sheet([_row(card, when, flag, amount, balance if known != "number" else "", number if known != "balance" else "")
                            for when, flag, amount, balance, number in LEDGER]):
            sheet.append(line)
    data = io.BytesIO()
    book.save(data)
    view = preview(client, case, data.getvalue(), "ledger.xlsx")
    job = complete(client, case, view, ready=bool(view.get("ready_evidence") or view.get("layout_review")))
    assert job["stage"] == "done", job
    amounts, held, asked = _found(database, case)
    assert (len(amounts), held, asked) == expected


def test_the_question_outlives_the_source_that_asked_first(client, database, make_case):
    case = make_case("Synthetic withdrawn")
    rows = [_row(card, *line[:3], "", line[4]) for card in CARDS for line in LEDGER]
    first = _csv(client, case, rows)
    _csv(client, case, rows)
    assert (len(_found(database, case)[0]), *_found(database, case)[1:]) == (6, 0, 3)
    withdrawn = client.delete(f"/api/v1/cases/{case}/sources/{first[0]}/operation", params={"expected_batch_id": first[1]})
    assert withdrawn.status_code == 200, withdrawn.text
    assert (len(_found(database, case)[0]), *_found(database, case)[1:]) == (6, 0, 3)


@carriers
@pytest.mark.parametrize("known,expected", [("both", (1, 0, 0)), ("balance", (3, 0, 3)), ("number", (3, 0, 3))])
def test_a_row_without_its_card_is_told_the_same_way(client, database, make_case, carrier, known, expected):
    case = make_case("Synthetic blank card")
    when, flag, amount, balance, number = LEDGER[1]
    line = (when, flag, amount, balance if known != "number" else "", number if known != "balance" else "")
    _put(client, case, [_row(card, *line, 日志号="") for card in ("", *CARDS)], carrier)
    amounts, held, asked = _found(database, case)
    assert (len(amounts), held, asked) == expected


@carriers
@pytest.mark.parametrize("missing", ["balance", "number"])
@pytest.mark.parametrize("blank_first", [False, True])
def test_a_print_that_alone_leaves_a_cell_blank_counts_and_is_asked(client, database, make_case, carrier, missing, blank_first):
    case = make_case("Synthetic one blank cell")
    when, flag, amount, balance, number = LEDGER[1]
    rows = [_row(CARDS[0], *LEDGER[1], 日志号=""),
            _row(CARDS[1], when, flag, amount, balance if missing != "balance" else "", number if missing != "number" else "", 日志号="")]
    _put(client, case, rows[::-1] if blank_first else rows, carrier)
    assert _found(database, case) == (["30.00", "30.00"], 0, 1)


@carriers
@pytest.mark.parametrize("third,interest_on", [("6222000000000033", 2), ("6222000000000033", 3), ("", 2)])
def test_the_rows_of_every_card_make_the_account_whole(client, database, make_case, carrier, third, interest_on):
    case = make_case("Synthetic third card")
    interest = ("2030-04-30 23:00:00", "进", "0.50", "0.50", "S9")
    pages = [(CARDS[0], [("2030-04-01 09:00:01", "进", "1000.00", "1000.00", "S1"), ("2030-04-01 10:00:01", "出", "1000.00", "0.00", "S2"), interest]),
             (third, [("2030-04-02 09:00:01", "进", "300.00", "300.00", "S3"), *([interest] if interest_on == 3 else [])]),
             (CARDS[1], [("2030-04-03 09:00:01", "进", "200.00", "500.00", "S4"), ("2030-04-03 10:00:01", "出", "500.00", "0.00", "S5"), interest])]
    _put(client, case, [_row(card, *line) for card, page in pages for line in page], carrier)
    assert _found(database, case) == (["1000.00", "1000.00", "300.00", "200.00", "500.00", "0.50"], 0, 0)


def test_every_row_a_blank_print_may_repeat_is_asked(client, database, make_case):
    case = make_case("Synthetic three rows")
    when, flag, amount, balance, _ = LEDGER[1]
    _put(client, case, [_row(card, when, flag, amount, left, "", 日志号="") for card, left in
                        ((CARDS[0], balance), (CARDS[0], balance), (CARDS[1], ""))], "csv")
    # The two rows of one card state no number either: nothing proves them one, and they are asked as well.
    assert _found(database, case) == (["30.00"] * 3, 0, 3)
