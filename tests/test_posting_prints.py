"""Of rows that print one posting exactly one counts, however the tables list it (posting-identity-v14).

Rulings of 2026-12-24: a table lists the rows of one account once for each of its cards, or under several holder
names; it lists a whole stretch several times; a copy of a table is imported after one more of its columns is
read. The amounts are counted by hand. Synthetic rows only.
"""
from collections import Counter
from decimal import Decimal
import io
import random
import zipfile

import pytest

from app import db, posting_prints
from app.posting_prints import Line
from test_automatic_table_import import preview
from test_folder_evidence import complete
from test_mirror_pending_groups import export_import
from test_table_structure_reading import workbook_bytes

HEAD = ["交易卡号", "交易账号", "户名", "交易时间", "收付标志", "交易金额", "交易后余额", "币种", "交易流水号", "对方账号", "对方户名", "摘要"]
CARD, SECOND, THIRD = "6222020000000001", "6222020000000002", "6222020000000003"
ACCOUNT = "6000100020003"


def ledger(count=6, **cells):
    """``count`` receipts of 10.00, 11.00 ... on one running balance; ``cells`` are written into every row."""
    rows, balance = [], 1000
    for number in range(count):
        balance += 10 + number
        row = dict(zip(HEAD, [CARD, ACCOUNT, "合成甲", f"2025-01-03 {10 + number // 60}:{number % 60:02d}:07", "收", f"{10 + number}.00",
                              f"{balance}.00", "CNY", f"SYN{number:05d}", f"62220000777{number}", f"合成乙{number}", "货款"]))
        rows.append([{**row, **cells}[name] for name in HEAD])
    return rows


def money(count):
    return f"{sum(range(10, 10 + count))}.00"


def table(rows, head=HEAD):
    return ("\n".join(",".join(row) for row in [head, *rows]) + "\n").encode()


def carried(kind, files):
    """The uploads that carry ``[(head, rows)]``: a file each, or one archive of them."""
    if kind == "zip":
        packed = io.BytesIO()
        with zipfile.ZipFile(packed, "w") as archive:
            for number, (head, rows) in enumerate(files):
                archive.writestr(f"part{number}.csv", table(rows, head))
        return [("all.zip", packed.getvalue())]
    return [(f"part{number}.xlsx", workbook_bytes([("Synthetic", [head, *rows])])) if kind == "xlsx" or kind == "mixed" and number
            else (f"part{number}.csv", table(rows, head)) for number, (head, rows) in enumerate(files)]


def load(client, case, upload, mapping=None):
    name, data = upload
    view = preview(client, case, data, name)
    if mapping:
        response = client.post(f"/api/v1/cases/{case}/imports/{view['import_id']}/preview",
                               json={"mode": view["mode"], "mapping": {**view["mapping"], **mapping}})
        assert response.status_code == 200, response.text
        view = response.json()
    job = complete(client, case, view, ready=bool(view.get("ready_evidence") or view.get("layout_review")))
    assert job["stage"] == "done", job
    return job["result"]


def counted(client, case):
    stats = client.get(f"/api/v1/cases/{case}/stats").raise_for_status().json()
    return stats["flows"], [(total["currency"], total["amount"]) for total in stats["amount_totals"]]


def reasons(case):
    return [row["reason"] for row in db.q_raw(
        "select json_extract_string(details_json,'$.reason') reason from import_records where case_id=? order by source_id,record_no", [case])]


def asked(client, case):
    """Groups of rows the user is asked about."""
    client.get(f"/api/v1/cases/{case}/stats").raise_for_status()
    return db.q_raw("""select count(*) n from same_side_groups g where case_id=? and not coalesce(settled,false) and (oversize or exists
        (select 1 from same_side_group_pairs p where p.case_id=g.case_id and p.group_key=g.group_key and p.judged is null))""", [case])[0]["n"]


# One account listed for each card or holder ------------------------------------

@pytest.mark.parametrize("carrier", ["csv", "xlsx", "zip"])
@pytest.mark.parametrize("missing", [(), ("交易流水号",), ("交易后余额",)], ids=["whole", "no number", "no balance"])
@pytest.mark.parametrize("cells", [
    [{"交易卡号": CARD}, {"交易卡号": SECOND}], [{"户名": "合成甲"}, {"户名": "合成丙"}, {"户名": "合成丁"}],
    [{"交易卡号": CARD}, {"交易卡号": SECOND, "户名": "合成丙"}, {"交易卡号": THIRD}]], ids=["cards", "holders", "both"])
@pytest.mark.parametrize("turned", [False, True], ids=["one after the other", "row by row"])
def test_one_account_listed_for_every_card_and_holder_counts_once_where_proved(client, make_case, carrier, missing, cells, turned):
    case = make_case()
    blank = dict.fromkeys(missing, "")
    listings = [ledger(**{**blank, **change}) for change in cells]
    rows = [row for turn in zip(*listings) for row in turn] if turned else [row for listing in listings for row in listing]
    [upload] = carried(carrier, [(HEAD, rows)])
    result = load(client, case, upload)
    # Rows of two cards need a balance to be one payment, and of two holders a number as well: short of that each counts
    # and its second is asked about (ruling of 2026-12-26). The balance before the first
    # row of a file is not written, so its number is needed too.
    cards, holders = sum("交易卡号" in change for change in cells) - 1, sum("户名" in change for change in cells[1:])
    again = [0] * 6
    if missing and cards > 0:
        again = [cards] * 6 if "交易后余额" in missing else [cards, *[holders] * 5]
    kept, paid = 6 + sum(again), sum((10 + number) * (1 + more) for number, more in enumerate(again))
    assert (result["ok"], result["rows_dup"], result["table_summary"]["unresolved"]) == (kept, len(rows) - kept, 0)
    assert counted(client, case) == (kept, [("CNY", f"{paid}.00")]) and asked(client, case) == sum(map(bool, again))
    assert sum("同表第" in reason for reason in reasons(case)) == len(rows) - kept
    if not any(again):
        assert sum("户名不一致" in reason for reason in reasons(case)) == 6 * holders
    _, restored = export_import(client, case)
    assert counted(client, restored) == (kept, [("CNY", f"{paid}.00")]) and asked(client, restored) == sum(map(bool, again))


def test_the_holder_the_case_names_is_the_one_kept(client, make_case):
    case = make_case()
    db.x("insert into main_accounts(case_id,account,name,source) values (?,?,?,'manual')", [case, ACCOUNT, "合成丙"])
    load(client, case, ("a.csv", table([row for name in ("合成甲", "合成丙") for row in ledger(户名=name)])))
    assert db.q_raw("select distinct self_name,payee_name from flows where case_id=?", [case]) == [
        {"self_name": "合成丙", "payee_name": "合成丙"}]


def test_two_cards_that_nothing_proves_one_listing_both_count_and_are_asked(client, make_case):
    """The yearly fee of two cards: no number, no balance. It may be one listed twice, or two."""
    case = make_case()
    fees = [ledger(1, 交易卡号=card, 交易流水号="", 交易后余额="", 摘要="卡年费")[0] for card in (CARD, SECOND)]
    result = load(client, case, ("fees.csv", table(fees)))
    assert (result["ok"], result["table_summary"]["unresolved"]) == (2, 0)
    assert counted(client, case) == (2, [("CNY", "20.00")]) and asked(client, case) == 1


@pytest.mark.parametrize("change", [{"交易流水号": "SYN9{n}"}, {"交易后余额": "7{n}.00"}], ids=["number", "balance"])
def test_cards_whose_rows_differ_stay_two(client, make_case, change):
    case = make_case()
    [(name, text)] = change.items()
    other = ledger(交易卡号=SECOND)
    for number, row in enumerate(other):
        row[HEAD.index(name)] = text.format(n=10 + number)
    load(client, case, ("a.csv", table(ledger() + other)))
    assert counted(client, case) == (12, [("CNY", "150.00")])


def test_a_posting_each_listing_states_twice_stays_two(client, make_case):
    """Two equal payments with their own numbers, listed for two cards: two postings, not one and not four."""
    case = make_case()
    pair = [ledger(1, 交易流水号=number, 交易后余额=balance)[0] for number, balance in (("SYN-A1", "1010.00"), ("SYN-B2", "1020.00"))]
    listed = [[card, *row[1:]] for card in (CARD, SECOND) for row in pair]
    load(client, case, ("a.csv", table(listed)))
    assert counted(client, case) == (2, [("CNY", "20.00")])


# A stretch listed again ---------------------------------------------------------

BLANK_ENDS = {"对方账号": "", "对方户名": "", "交易流水号": ""}


@pytest.mark.parametrize("times", [2, 5])
@pytest.mark.parametrize("cells", [{}, BLANK_ENDS], ids=["whole", "no counterparty or number"])
def test_a_stretch_listed_again_counts_once(client, make_case, times, cells):
    case = make_case()
    result = load(client, case, ("a.csv", table(ledger(30, **cells) * times)))
    assert (result["ok"], result["rows_dup"], result["table_summary"]["unresolved"]) == (30, 30 * (times - 1), 0)
    assert counted(client, case) == (30, [("CNY", money(30))]) and asked(client, case) == 0
    _, restored = export_import(client, case)
    assert counted(client, restored) == (30, [("CNY", money(30))])


@pytest.mark.parametrize("cells,count,asks", [({}, 30, 0), ({"交易后余额": ""}, 31, 1), ({"交易后余额": "0.00"}, 31, 1)],
                         ids=["balance", "no balance", "still balance"])
def test_two_rows_alike_within_a_stretch(client, make_case, cells, count, asks):
    """Row three is written twice in every copy of the stretch, to the second and without a number. Where the
    balance shows that it moved once it counts once; else once for each of its places in the stretch, never ten times,
    and it is asked about (decision table, row 6)."""
    case = make_case()
    rows = ledger(30, **{**BLANK_ENDS, **cells})
    rows.insert(3, list(rows[2]))
    load(client, case, ("a.csv", table(rows * 5)))
    assert counted(client, case) == (count, [("CNY", f"{sum(range(10, 40)) + 12 * (count - 30)}.00")])
    assert asked(client, case) == asks


@pytest.mark.parametrize("change", [{"摘要": "换了一句"}, {"对方户名": "合＊"}, {"对方账号": ""}, {"交易卡号": SECOND}])
@pytest.mark.parametrize("missing", [(), ("交易流水号",)], ids=["whole", "no number"])
@pytest.mark.parametrize("at", [3, 6])
def test_another_text_beside_one_balance_is_no_second_posting(client, make_case, change, missing, at):
    if missing and "对方账号" in change:
        pytest.skip("the other account decides there: test_a_blank_or_another_text_is_no_second_posting")
    case = make_case()
    rows = ledger(8, **dict.fromkeys(missing, ""))
    rows.insert(at, [change.get(name, cell) for name, cell in zip(HEAD, rows[2])])
    result = load(client, case, ("a.csv", table(rows)))
    assert (result["ok"], result["rows_dup"], result["table_summary"]["unresolved"]) == (8, 1, 0)
    assert counted(client, case) == (8, [("CNY", money(8))]) and asked(client, case) == 0


@pytest.mark.parametrize("kind", ["gap", "still", "holders", "cards"])
def test_rows_that_nothing_proves_one_count_and_are_asked(client, make_case, kind):
    case = make_case()
    rows = ledger(8, 交易流水号="", **{"gap": {}, "still": {"交易后余额": "0.00"}}.get(kind, {"交易后余额": ""}))
    listed = {"gap": [rows[0], rows[3], rows[3], rows[7]], "still": [*rows, rows[2]],
              "holders": [*rows[:2], *([*row[:2], "合成丙", *row[3:]] for row in rows[:2])],
              "cards": [*rows[:2], *([SECOND, *row[1:]] for row in rows[:2])]}[kind]
    result = load(client, case, ("a.csv", table(listed)))
    assert (result["ok"], result["table_summary"]["unresolved"]) == (len(listed), 0)
    assert counted(client, case)[0] == len(listed) and asked(client, case) == (1 if kind in ("gap", "still") else 2)


def lines(rows, *, seconds=True):
    """``[(cells, balance, change)]`` as consecutive sheet rows below one header."""
    return [Line(number, number + 1, cells, cells[0], seconds, balance, change)
            for number, (cells, balance, change) in enumerate(rows, 1)]


def walk(count, *, start=1000, seed=1):
    rows, balance, draw = [], Decimal(start), random.Random(seed)
    for number in range(count):
        change = Decimal(draw.choice([-1, 1]) * draw.randint(1, 400))
        balance += change
        rows.append(((f"t{number}", change, balance), balance, change))
    return rows


def test_a_stretch_is_told_by_its_balances_its_seconds_or_where_it_starts():
    rows = walk(12)
    assert posting_prints.blocks(lines(rows * 3)) == {number: (number - 1) % 12 + 1 for number in range(13, 37)}
    assert len(posting_prints.blocks(lines(rows * 2, seconds=False))) == 12
    # Four rows alike are too few to say so.
    assert not posting_prints.blocks(lines(walk(4) * 2))
    # Without a balance the seconds of twelve rows are those of any schedule. Those of forty are not.
    bare = lambda rows: [(cells, None, change) for cells, _, change in rows]
    assert not posting_prints.blocks(lines(bare(rows) * 2)) and len(posting_prints.blocks(lines(bare(walk(40)) * 2))) == 40


def test_a_day_that_moves_in_a_circle_is_no_stretch_listed_again():
    """Dates only: six movements bring the account back to where it was, and it makes them all again."""
    rows, balance = [], Decimal(0)
    for change in map(Decimal, (100, 70, 30, -80, -90, -30)):
        balance += change
        rows.append((("2025-01-03", change, balance), balance, change))
    assert balance == 0 and not posting_prints.blocks(lines(rows * 2, seconds=False))


def test_rows_between_two_copies_keep_them_from_being_one_stretch():
    rows = walk(8)
    odd = walk(3, start=5, seed=9)
    listed = lines(rows + odd + rows)
    assert posting_prints.blocks(listed) == {number: number - 11 for number in range(12, 20)}
    # The same rows scattered among others follow no single distance.
    mixed, extra = [], iter(walk(40, start=9000, seed=4))
    for number, row in enumerate(rows):
        mixed += [row, *(next(extra) for _ in range(number % 3 + 1))]
    assert not posting_prints.blocks(lines(rows + mixed))


# A table read otherwise, or exported otherwise -----------------------------------

def without(rows, *names):
    return [["" if name in names else cell for name, cell in zip(HEAD, row)] for row in rows]


def named(**names):
    return [names.get(name, name) for name in HEAD]


@pytest.mark.parametrize("carrier", ["csv", "xlsx", "mixed", "zip"])
@pytest.mark.parametrize("first,second", [
    ({"交易后余额": "账面剩"}, {}), ({"交易流水号": "核心记账号"}, {}), ({"摘要": "业务附言"}, {})], ids=["balance", "number", "text"])
@pytest.mark.parametrize("turned", [False, True])
def test_a_column_only_one_file_names_tells_no_two_postings_apart(client, make_case, carrier, first, second, turned):
    """One export heads the column with a name the rules read, the other with one they do not."""
    case = make_case()
    files = [(named(**first), without(ledger(), "交易流水号") if "交易流水号" not in first else ledger()), (named(**second), None)]
    files[1] = files[1][0], files[0][1]
    for upload in carried(carrier, files[::-1] if turned else files):
        load(client, case, upload)
    assert counted(client, case) == (6, [("CNY", money(6))]) and asked(client, case) == 0


@pytest.mark.parametrize("heading,field,blank", [
    ("账面剩", "balance", ("交易流水号",)), ("核心记账号", "trade_no", ("交易后余额",)), ("业务附言", "summary", ("交易流水号", "交易后余额"))])
@pytest.mark.parametrize("later", ["same", "csv", "xlsx"])
def test_a_copy_read_with_one_more_column_counts_once(client, make_case, heading, field, blank, later):
    """The first import leaves a column unread, the user adopts it and imports the file or another copy again.
    Row two is written twice in both: two postings before, two after."""
    case = make_case()
    source = {"balance": "交易后余额", "trade_no": "交易流水号", "summary": "摘要"}[field]
    rows = without(ledger(), *blank)
    rows.insert(2, list(rows[1]))
    head = named(**{source: heading})
    [first] = carried("csv", [(head, rows)])
    load(client, case, first)
    before = counted(client, case)
    [_, second] = carried("mixed" if later == "xlsx" else "csv", [(head, rows)] * 2)
    if later == "csv":
        second = second[0], second[1].replace(b"\n", b"\r\n")
    result = load(client, case, second, {field: heading})
    assert (result["ok"], result["rows_dup"], result["table_summary"]["unresolved"]) == (0, 7, 0)
    assert counted(client, case) == before
    _, restored = export_import(client, case)
    assert counted(client, restored) == before


@pytest.mark.parametrize("carrier", ["csv", "xlsx", "zip"])
@pytest.mark.parametrize("change", [{"摘要": "换了一句"}, {"交易流水号": ""}, {"对方账号": ""}, {"对方户名": "合＊"}],
                         ids=["text", "number", "account", "name"])
def test_a_blank_or_another_text_is_no_second_posting(client, make_case, carrier, change):
    case = make_case()
    for upload in carried(carrier, [(HEAD, ledger()), (HEAD, ledger(**change))]):
        load(client, case, upload)
    assert counted(client, case) == (6, [("CNY", money(6))]) and asked(client, case) == 0


@pytest.mark.parametrize("carrier", ["csv", "zip"])
@pytest.mark.parametrize("texts,clock,counts,asks", [
    ((["货款"], ["往来"]), "2025-01-03 10:02:07", 2, 1),
    ((["货款"], ["往来", "还款"]), "2025-01-03 10:02:07", 3, 1),
    ((["往来", "还款"], ["货款", "货款", "借款"]), "2025-01-03 10:02:07", 5, 1),
    ((["货款"], ["往来"]), "2025-01-03", 2, 1),
])
def test_rows_without_number_and_balance_that_their_summary_tells_apart_count_and_are_asked(
        client, make_case, carrier, texts, clock, counts, asks):
    """A summary proves neither one payment nor two, and nothing else is written that does (decision table, row 9)."""
    case = make_case()
    files = [(HEAD, [ledger(1, 交易时间=clock, 交易流水号="", 交易后余额="", 摘要=text)[0] for text in listed]) for listed in texts]
    for upload in carried(carrier, files):
        load(client, case, upload)
    assert counted(client, case) == (counts, [("CNY", f"{10 * counts}.00")]) and asked(client, case) == asks


def test_two_equal_payments_meet_a_file_that_writes_no_balance(client, make_case):
    """Two payments of one second and amount, told apart by the balance. The other export writes no balance and
    holds a third: three, not two and not five."""
    case = make_case()
    pair = [ledger(1, 交易流水号="", 交易后余额=balance)[0] for balance in ("1010.00", "1020.00")]
    load(client, case, ("a.csv", table(pair)))
    load(client, case, ("b.csv", table(without(pair, "交易后余额") + without(pair[:1], "交易后余额"))))
    assert counted(client, case) == (3, [("CNY", "30.00")])


@pytest.mark.parametrize("change", [{"交易流水号": "SYN-OTHER1"}, {"交易后余额": "5.00"}])
@pytest.mark.parametrize("carrier", ["csv", "zip"])
def test_cells_both_write_and_differ_are_two_postings(client, make_case, change, carrier):
    case = make_case()
    for upload in carried(carrier, [(HEAD, ledger(1)), (HEAD, ledger(1, **change))]):
        load(client, case, upload)
    assert counted(client, case) == (2, [("CNY", "20.00")])


@pytest.mark.parametrize("change,balance,counts", [
    # One number, one balance after it: neither a text nor another end makes a second posting of it.
    ({"摘要": "往来"}, "1010.00", 1), ({"对方账号": "6222000088880", "对方户名": "合成丙"}, "1010.00", 1),
    ({"对方账号": "", "对方户名": "", "摘要": ""}, "1010.00", 1),
    # The balances say nothing: the number does, unless another end is written.
    ({"摘要": "往来"}, "0.00", 1), ({"对方账号": "", "对方户名": "", "摘要": ""}, "0.00", 1), ({"摘要": "往来"}, "", 1),
    ({"对方账号": "6222000088880"}, "0.00", 2),
    # One number on another second, amount or balance is another posting.
    ({"交易时间": "2025-01-03 10:00:08"}, "0.00", 2), ({"交易金额": "11.00"}, "0.00", 2), ({"交易后余额": "1020.00"}, "1010.00", 2),
    ({"交易流水号": "SYN-OTHER1"}, "0.00", 2), ({"交易流水号": "", "摘要": "往来"}, "0.00", 2)])
@pytest.mark.parametrize("fuller", ["first", "last"])
@pytest.mark.parametrize("carrier", ["one table", "csv", "zip"])
def test_a_number_printed_twice_is_one_posting(client, make_case, change, balance, counts, fuller, carrier):
    if carrier == "one table" and balance == "1010.00" and change.get("对方账号"):
        counts = 2  # Two payees at the head of one table, where no balance before leaves room for one alone (ruling of 2027-01-02, fault 8).
    case = make_case()
    row, later = ledger(2)
    row[HEAD.index("交易后余额")] = balance
    other = [change.get(name, cell) for name, cell in zip(HEAD, row)]
    if balance != "1010.00":
        later[HEAD.index("交易后余额")] = balance
    pair = [row, other] if fuller == "first" else [other, row]
    files = [[*pair, later]] if carrier == "one table" else [[pair[0], later], [pair[1]]]
    for upload in carried("zip" if carrier == "zip" else "csv", [(HEAD, rows) for rows in files]):
        load(client, case, upload)
    assert counted(client, case)[0] == counts + 1
    links = db.q_raw("select count(*) n,count(distinct flow_id) flows from flow_sources where case_id=?", [case])
    assert links == [{"n": 3, "flows": counts + 1}]
    booked = db.q_raw("""select disposition,json_extract_string(details_json,'$.reason') reason
                         from import_records where case_id=? order by 1""", [case])
    assert [entry["disposition"] for entry in booked] == ["duplicate"] * (2 - counts) + ["imported"] * (counts + 1)
    assert not any("不新增资金" in entry["reason"] for entry in booked if entry["disposition"] == "imported")
    if carrier == "one table" and counts == 1 and "对方账号" in change:
        # The row that writes more of the posting is the one booked.
        [paid] = db.q_raw("select payer_account from flows where case_id=? and amount=10", [case])
        assert paid["payer_account"] == (pair[0] if change["对方账号"] else row)[HEAD.index("对方账号")]
    _, restored = export_import(client, case)
    assert counted(client, restored) == counted(client, case)


def test_the_kind_of_file_changes_no_cell():
    same = [("1,234.50", 1234.5), ("1234.5", Decimal("1234.50")), ("2025/1/3", "2025-01-03 00:00:00"),
            ("2025-01-03T10:02:07", "2025-01-03 10:02:07"), (" 货款 ", "货款"), ("ＡＢ", "AB"), (None, "")]
    assert all(posting_prints.written(left) == posting_prints.written(right) for left, right in same)
    apart = [("00123", "123"), ("10.10", "10.01"), ("6222020000000001", "6222020000000002"), ("0", "")]
    assert all(posting_prints.written(left) != posting_prints.written(right) for left, right in apart)


# Exactly one ---------------------------------------------------------------------

@pytest.mark.parametrize("seed", range(12))
def test_however_a_ledger_is_listed_every_posting_counts_once(client, make_case, seed):
    """The rule over all of them: a random ledger, listed for several cards and holders, in stretches, in one
    file, several or an archive, with columns left out at random. Never none, and two only where it is asked:
    without a number the balance proves one payment under two cards where the balance right before it leads there,
    and the first row of a file has none (ruling of 2026-12-26, ``docs/money-contract.md``, row 4). Under two cards
    and two holders only a number and a balance prove it."""
    draw = random.Random(seed)
    count = draw.randint(8, 14)
    files, two_holders = [], False
    for number in range(draw.randint(1, 3)):
        blank = draw.choice([(), ("交易流水号",), ("摘要",), ("交易流水号", "摘要"), ("对方户名",)])
        rows = []
        for card, name in draw.sample([(CARD, "合成甲"), (SECOND, "合成甲"), (THIRD, "合成丙"), (CARD, "合成丁")], draw.randint(1, 3)):
            rows += without(ledger(count, 交易卡号=card, 户名=name), *blank)
        two_holders |= "交易流水号" in blank and len({row[0] for row in rows}) > 1 and len({row[2] for row in rows}) > 1
        files.append((HEAD, rows * draw.choice([1, 1, 3])))
    case = make_case()
    for upload in carried(draw.choice(["csv", "xlsx", "mixed", "zip"]), files):
        result = load(client, case, upload)
        assert result["table_summary"]["unresolved"] == 0
    payments, total = counted(client, case)
    paid = Counter(int(float(row["amount"])) for row in client.get(
        f"/api/v1/cases/{case}/flows", params={"page_size": 100}).raise_for_status().json()["items"]
        if row["same_side_role"] != "folded")
    assert (payments, total) == (sum(paid.values()), [("CNY", f"{sum(paid.elements())}.00")])
    twice = {amount for amount, times in paid.items() if times > 1}
    assert sorted(paid) == list(range(10, 10 + count)) and asked(client, case) == len(twice)
    if not two_holders:
        assert twice <= {10}
    links = Counter(row["flow_id"] for row in db.q_raw("select flow_id from flow_sources where case_id=?", [case]))
    assert sum(links.values()) == sum(len(rows) for _, rows in files)
