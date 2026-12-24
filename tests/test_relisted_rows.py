"""A row an original lists again is the posting it repeats: of rows that are one posting exactly one counts
(posting-identity-v14, ruling of 2026-12-24). The amounts are counted by hand. Synthetic rows only.
"""
from collections import Counter
from decimal import Decimal
import io
import random
import time
import zipfile

import pytest

from app import db, posting_prints
from app.posting_prints import Line
from test_automatic_table_import import preview
from test_cross_source_support import register
from test_folder_evidence import complete
from test_mirror_pending_groups import export_import
from test_table_structure_reading import workbook_bytes

HEAD = ["交易卡号", "交易账号", "户名", "交易时间", "收付标志", "交易金额", "交易后余额", "币种", "交易流水号", "对方账号", "对方户名", "摘要"]
ACCOUNT = "6000100020003"


def cells(clock, change, balance, **other):
    row = dict(zip(HEAD, ["6222020000000001", ACCOUNT, "合成甲", clock, "收" if change > 0 else "付", f"{abs(change)}.00",
                          f"{balance}.00", "CNY", "", "622200007771", "合成乙", "货款"]))
    return [{**row, **other}[name] for name in HEAD]


def ledger(changes, *, opening=1000, **other):
    """One row a minute, each at its own second, on one running balance."""
    rows, balance = [], opening
    for number, change in enumerate(changes):
        balance += change
        rows.append(cells(f"2025-01-{3 + number // 600:02d} {10 + number % 600 // 60}:{number % 60:02d}:{number % 53 + 1:02d}", change, balance, **other))
    return rows


def table(rows, head=HEAD):
    return ("\n".join(",".join(row) for row in [head, *rows]) + "\n").encode()


def carried(kind, rows, head=HEAD):
    if kind == "zip":
        packed = io.BytesIO()
        with zipfile.ZipFile(packed, "w") as archive:
            archive.writestr("part.csv", table(rows, head))
        return "all.zip", packed.getvalue()
    if kind == "xlsx":
        return "a.xlsx", workbook_bytes([("Synthetic", [head, *rows])])
    return "a.csv", table(rows, head)


def load(client, case, upload):
    name, data = upload
    view = preview(client, case, data, name)
    job = complete(client, case, view, ready=bool(view.get("ready_evidence") or view.get("layout_review")))
    assert job["stage"] == "done", job
    return view["import_id"], job["result"]


def counted(client, case):
    stats = client.get(f"/api/v1/cases/{case}/stats").raise_for_status().json()
    return stats["flows"], [(total["currency"], total["amount"]) for total in stats["amount_totals"]]


def total(changes):
    return len(changes), [("CNY", f"{sum(map(abs, changes))}.00")]


def scattered(rows, draw):
    """``rows`` with short stretches of them listed again anywhere: apart, at no fixed distance, one within another."""
    stretches, at = [], 0
    while at < len(rows):
        size = draw.randint(1, 8)
        stretches.append(rows[at:at + size])
        at += size
    for stretch in draw.sample(stretches, len(stretches) // 2):
        stretches.insert(draw.randint(0, len(stretches)), stretch)
    return [row for stretch in stretches for row in stretch]


CHANGES = [310, -120, 45, 77, -260, 500, -31, 92, -18, 640, -405, 9]


# Through the import ---------------------------------------------------------------

@pytest.mark.parametrize("carrier", ["csv", "xlsx", "zip"])
def test_a_row_listed_again_far_away_counts_once(client, make_case, carrier):
    case = make_case()
    rows = ledger(CHANGES)
    source, result = load(client, case, carried(carrier, [*rows[:9], rows[2], *rows[9:], rows[5], rows[2]]))
    assert (result["ok"], result["rows_dup"], result["table_summary"]["unresolved"]) == (12, 3, 0)
    assert counted(client, case) == total(CHANGES)
    # Every original row stays, on the flow of the row it repeats.
    links = Counter(row["flow_id"] for row in db.q_raw("select flow_id from flow_sources where case_id=?", [case]))
    assert sorted(links.values()) == [1] * 10 + [2, 3]
    again = db.q_raw("""select source_row,json_extract_string(details_json,'$.reason') reason from import_records
                        where case_id=? and disposition='duplicate' order by record_no""", [case])
    assert [row["source_row"] for row in again] == [11, 15, 16]
    assert all("重复列出" in row["reason"] and f"同表第{kept}行" in row["reason"] for row, kept in zip(again, (4, 7, 4)))
    _, restored = export_import(client, case)
    assert counted(client, restored) == total(CHANGES)
    # The same rows again, and then the import withdrawn.
    _, result = load(client, case, ("b.csv", table(rows)))
    assert result["ok"] == 0 and counted(client, case) == total(CHANGES)


@pytest.mark.parametrize("head", ["交易流水号", "凭证号", "交易序号"])
@pytest.mark.parametrize("numbered", [True, False])
def test_stretches_listed_again_anywhere_count_once(client, make_case, head, numbered):
    """Half of the stretches of a ledger come again, some rows have no neighbour left: as many as there are postings."""
    draw = random.Random(7)
    changes = [draw.choice([-1, 1]) * draw.randint(1, 9999) for _ in range(240)]
    rows = ledger(changes, opening=500000)
    if numbered:
        rows = [[*row[:8], f"{70000 + number}", *row[9:]] for number, row in enumerate(rows)]
    gone = set(draw.sample(range(240), 12))
    kept = [change for number, change in enumerate(changes) if number not in gone]
    listed = scattered([row for number, row in enumerate(rows) if number not in gone], draw)
    assert len(listed) > 320
    case = make_case()
    _, result = load(client, case, ("a.csv", table(listed, [*HEAD[:8], head, *HEAD[9:]])))
    assert (result["ok"], result["rows_dup"]) == (228, len(listed) - 228)
    assert counted(client, case) == total(kept)


@pytest.mark.parametrize("carrier", ["csv", "zip"])
@pytest.mark.parametrize("first", ["once", "twice"])
def test_an_export_that_lists_rows_again_meets_one_that_does_not(client, make_case, carrier, first):
    case = make_case()
    rows = ledger(CHANGES)
    exports = [(rows, 12), ([*rows, *rows[3:8]], 12)]
    for listed, _ in exports if first == "once" else exports[::-1]:
        load(client, case, carried(carrier, listed))
        assert counted(client, case) == total(CHANGES)


def test_two_equal_postings_each_with_its_own_balance_stay_two(client, make_case):
    case = make_case()
    changes = [500, -100, -100, 40, -100]
    rows = ledger(changes)
    for row in rows[1:3]:
        row[3] = "2025-01-03 10:01:02"
    _, result = load(client, case, ("a.csv", table(rows)))
    assert result["rows_dup"] == 0 and counted(client, case) == total(changes)


def test_an_account_moved_back_within_the_second_keeps_both_postings(client, make_case):
    """Out, back and out again within one second: the first and the third row are the same in every cell and are two."""
    case = make_case()
    changes = [500, -100, 100, -100, 40]
    rows = ledger(changes)
    for row in rows[1:4]:
        row[3] = "2025-01-03 10:01:02"
    _, result = load(client, case, ("a.csv", table(rows)))
    assert result["rows_dup"] == 0 and counted(client, case) == total(changes)


def test_a_bank_that_prints_the_closing_balance_keeps_both_postings(client, make_case):
    case = make_case()
    rows = ledger([500, -200, 40])
    pair = [cell if name != "交易金额" else "100.00" for name, cell in zip(HEAD, rows[1])]
    _, result = load(client, case, ("a.csv", table([rows[0], pair, pair, rows[2]])))
    assert result["rows_dup"] == 0 and counted(client, case) == (4, [("CNY", "740.00")])


@pytest.mark.parametrize("change", [{"交易后余额": "0.00"}, {"交易后余额": ""}])
def test_a_balance_that_says_nothing_folds_nothing(client, make_case, change):
    case = make_case()
    rows = ledger(CHANGES, **change)
    load(client, case, ("a.csv", table([*rows, rows[2]])))
    assert counted(client, case)[0] == 13


@pytest.mark.parametrize("change", [{"交易后余额": "7.00"}, {"核心记账号": "SYN-2"}])
def test_a_cell_that_tells_postings_apart_keeps_both(client, make_case, change):
    case = make_case()
    rows = [[*row, "SYN-1"] for row in ledger(CHANGES)]
    head = [*HEAD, "核心记账号"]
    other = [change.get(name, cell) for name, cell in zip(head, rows[2])]
    source, _ = load(client, case, ("a.csv", table([*rows, other], head)))
    assert counted(client, case)[0] == 13
    assert not [row for row in db.q_raw("select details_json from import_records where source_id=?", [source])
                if "重复列出" in row["details_json"]]


# The reading itself ---------------------------------------------------------------

def lines(rows, **other):
    """``[(moment, change, balance)]`` in the order of the original; equal rows are the same in every cell."""
    return [Line(number, number, row, row[0], True, None if row[2] is None else Decimal(row[2]), Decimal(row[1]))._replace(**other)
            for number, row in enumerate(rows)]


OPENING = (1, 1000, 1000)


@pytest.mark.parametrize("rows,found", [
    ([OPENING, (2, -100, 900), (3, 50, 950), (2, -100, 900)], {3: 1}),
    ([OPENING, (2, -100, 900), (2, -100, 900)], {2: 1}),
    # The payments before and after it are of the same amount.
    ([(1, 1100, 1100), (2, -100, 1000), (3, -100, 900), (3, -100, 900), (4, -100, 800)], {3: 2}),
    ([(1, 1100, 1100), (2, -100, 1000), (2, -100, 900), (3, -100, 800), (3, -100, 800)], {4: 3}),
    # Out, back, and the first row again: the next balance has room for one of them.
    ([(1, 1021, 1021), (2, 12, 1033), (2, -12, 1021), (2, 12, 1033), (3, 1, 1022)], {3: 1}),
    # Two real postings of one second, printed with the closing balance and listed again.
    ([(1, 1100, 1100), *[(2, -100, 900)] * 4, (3, 50, 950)], {3: 1, 4: 1}),
])
def test_the_balances_leave_room_for_one(rows, found):
    assert posting_prints.relisted([lines(rows)]) == found


@pytest.mark.parametrize("rows", [
    [(1, 1021, 1021), (2, 12, 1033), (2, -12, 1021), (2, 12, 1033), (3, 1, 1034)],
    # Both rows of the second twice: either reading leaves the same balances.
    [(1, 1021, 1021), (2, 12, 1033), (2, -12, 1021), (2, 12, 1033), (2, -12, 1021), (3, 1, 1022)],
    [(1, 1100, 1100), (2, -100, 900), (2, -100, 900), (3, 50, 950)],
    [(1, 5, 0), (2, 5, 0), (2, 5, 0)],
    [(2, -100, 900), (2, -100, 900)],
    # The balance after it fits either way: the bank may print the closing balance beside two payments.
    [(2, -100, 900), (2, -100, 900), (3, 50, 950)],
    # A row between them is missing, and the balance of long ago is the same by chance.
    [(1, 1000, 1000), (2, 77, 5), (3, -100, 900), (3, -100, 900), (4, 50, 950)],
    [(1, 5, 5), (2, -100, 900), (2, -100, 900), (3, 7, 7000)],
    [OPENING, (2, -100, None), (2, -100, None), (3, 50, 850)],
])
def test_what_the_balances_leave_open_counts(rows):
    assert not posting_prints.relisted([lines(rows)])


@pytest.mark.parametrize("rows,found", [
    ([OPENING, (2, -100, 900), (2, -100, 900), (3, 50, 950)], {2: 1}),
    ([OPENING, (2, -100, 900), (2, 30, 930), (2, -100, 900), (3, 50, 980)], {3: 1}),
    # The balance on one side is missing.
    ([OPENING, (2, -100, 900), (2, -100, 900)], {}),
    ([(2, -100, 900), (2, -100, 900), (3, 50, 950)], {}),
    # As much came in on the day.
    ([OPENING, (2, -100, 900), (2, 100, 1000), (2, -100, 900), (3, 50, 950)], {}),
    ([OPENING, (2, -100, 900), (2, 100, 1100), (2, -100, 900), (3, 50, 950)], {}),
])
def test_a_minute_or_a_date_needs_the_balances_of_both_sides_and_nothing_that_moves_back(rows, found):
    assert posting_prints.relisted([lines(rows, exact=False)]) == found


def test_seconds_that_print_each_balance_vouch_for_a_row_without_neighbours():
    alone = [(1, 5, 5), (90, -100, 900), (90, -100, 900), (99, 7, 7000)]
    running = [(second, 10, 10000 + 20 * second + 10 * turn) for second in range(10, 15) for turn in (0, 1)]
    assert posting_prints.relisted([lines([alone[0], *running, *alone[1:]])]) == {12: 11}
    assert not posting_prints.relisted([lines([alone[0], *running[2:], *alone[1:]])])
    closing = [(20, 10, 20010), (20, 20, 20010)]
    assert not posting_prints.relisted([lines([alone[0], *running, *closing, *alone[1:]])])


def test_rows_without_neighbours_follow_a_table_that_lists_its_rows_again():
    whole = [(number, 7, 1000 + 7 * number) for number in range(1, 12)]
    alone = [(1, 5, 5), (2, -100, 900), (2, -100, 900), (3, 7, 7000)]
    apart = [line._replace(pos=100 + line.pos) for line in lines(alone)]
    assert posting_prints.relisted([lines([*whole, *whole[3:9]]), apart])[102] == 101
    assert 102 not in posting_prints.relisted([lines([*whole, *whole[3:6]]), apart])


@pytest.mark.parametrize("listed,found", [(1, 0), (2, 40), (3, 80)])
def test_a_batch_paid_in_one_second_and_listed_again_counts_once(listed, found):
    batch = [(2, -100, 100000 - 100 * number) for number in range(1, 41)]
    rows = [(1, 5, 100000), *batch * listed, (3, 50, 96050)]
    assert len(posting_prints.relisted([lines(rows)])) == found
    # A bank that prints the closing balance beside each of them paid forty times.
    assert not posting_prints.relisted([lines([(1, 5, 100000), *[(2, -100, 96000)] * 40, (3, 50, 96050)])])


def test_a_large_second_that_no_reading_fits_counts_whole():
    batch = [(2, -100, 100000 - 100 * number) for number in range(1, 21)]
    rows = [(1, 5, 7), *batch * 2, (3, 50, 98050)]
    assert not posting_prints.relisted([lines(rows)])


def closing_printed(rows):
    last = {moment: balance for moment, _, balance in rows}
    return [(moment, change, last[moment]) for moment, change, _ in rows]


@pytest.mark.parametrize("closing", [False, True])
@pytest.mark.parametrize("again", [False, True])
def test_no_posting_of_a_whole_ledger_is_lost(closing, again):
    """Random ledgers with equal payments in one second and payments sent back within it: no real posting folds,
    and of the rows listed again all but those whose second moves back to where it was are found."""
    left = extra = 0
    for seed in range(60):
        draw, rows, balance, moment = random.Random(seed), [], 100000, 0
        while len(rows) < 300:
            change = draw.choice([-1, 1]) * draw.choice([100, 200, 500, draw.randint(1, 9999)])
            shape = draw.random()
            moment += 1
            for step in ([change, -change, change] if shape < .01 else [change] * 2 if shape < .03 else [change]):
                balance += step
                rows.append((moment, step, balance))
        if closing:
            rows = closing_printed(rows)
        listed = scattered(rows, draw) if again else rows
        found = posting_prints.relisted([lines(listed)])
        kept = Counter(row for number, row in enumerate(listed) if number not in found)
        assert all(kept[row] >= times for row, times in Counter(rows).items()), seed
        left += sum((kept - Counter(rows)).values())
        extra += len(listed) - len(rows)
    assert left <= extra * .05


def test_a_large_table_is_read_at_once():
    draw, rows, balance = random.Random(3), [], 0
    for number in range(100_000):
        change = draw.randint(-9999, 9999) or 1
        balance += change
        rows.append((number, change, balance))
    listed = lines(scattered(rows, draw))
    start = time.perf_counter()
    found = posting_prints.relisted([listed])
    assert len(found) == len(listed) - 100_000 and time.perf_counter() - start < 20


def test_a_card_that_shares_the_balance_can_move_it_back():
    """The account receives 100, its card pays 100 out and the account receives 100 again, all within one second."""
    account = lines([OPENING, (2, 100, 1100), (2, 100, 1100), (3, -50, 1050)])
    card = [line._replace(pos=100 + line.pos) for line in lines([(2, -100, 1000), (4, -5, 1045)])]
    assert not posting_prints.relisted([account, card])
    # A card with a balance of its own tells nothing about the account.
    card = [line._replace(pos=100 + line.pos) for line in lines([(2, -100, 77), (4, -5, 72)])]
    assert posting_prints.relisted([account, card]) == {2: 1}


def test_a_row_written_to_the_minute_may_fall_within_the_second():
    """Which of them came first is unknown: they are weighed as one, between the balances around both."""
    before, *rows, after = lines([OPENING, (2, 100, 1100), (2, 100, 1100), (3, -50, 1050), (4, 5, 1055)])
    assert posting_prints.relisted([[before, *rows, after]]) == {2: 1}
    assert not posting_prints.relisted([[before._replace(last=2), *rows, after]])
    minute = [*(row._replace(last=3, exact=False) for row in rows[:2]), rows[2]]
    assert posting_prints.relisted([[before, *minute, after]]) == {2: 1}
    assert not posting_prints.relisted([[before, *minute]])
    assert not posting_prints.relisted([[before, *minute[:2], rows[2]._replace(change=Decimal(-100), balance=Decimal(1000)), after]])


@pytest.mark.parametrize("heading", ["摘要", "备注"])
@pytest.mark.parametrize("rows", [CHANGES, CHANGES[:4]], ids=["within", "last row"])
def test_another_text_is_no_other_posting(client, make_case, heading, rows):
    """A remark or a summary tells no postings apart: the balance leaves room for one (rulings of 2026-12-24)."""
    case = make_case()
    listed = [[*row[:-1], "SYN-A"] for row in ledger(rows)]
    again = [*listed[3][:-1], "SYN-B"]
    _, result = load(client, case, ("a.csv", table([*listed, again], [*HEAD[:-1], heading])))
    assert (result["ok"], result["rows_dup"]) == (len(rows), 1)
    assert counted(client, case) == total(rows)


@pytest.mark.parametrize("book,skipped", [
    # The next row leaves its balance blank; a second is missing and a balance further on fits by chance.
    ([(1, 100, 100), (2, -100, 0), (3, 100, 100), (3, -100, 0), (3, 100, 100), (4, -100, None), (5, 50, 50)], "blank"),
    ([(1, 100, 100), (2, -100, 0), (3, 100, 100), (3, -100, 0), (3, 100, 100), (5, 20, 70), (6, -70, 0), (7, 50, 50)], "missing")])
def test_a_payment_returned_and_sent_again_within_one_second_counts_each_time(client, make_case, book, skipped):
    head = "交易时间,本方账号,本方户名,对方账号,对方户名,收付标志,交易金额,余额,币种"
    lines = [f"2025-01-03 10:00:{second:02d},6000100020003,合成甲,62220000777,合成乙,{'收' if change > 0 else '付'},{abs(change)}.00,"
             f"{'' if balance is None else f'{balance}.00'},CNY" for second, change, balance in book]
    case = make_case(f"SYN sent again {skipped}")
    register(client, case, ("again.csv", ("\n".join([head, *lines]) + "\n").encode()))
    assert counted(client, case)[0] == len(book)
