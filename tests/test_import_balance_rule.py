"""The import's balance-chain rule at the preview: columns it proves are mapped
before any question, with no model. Synthetic originals only."""
import json
import re

import pytest
from decimal import Decimal

from app import db
from test_automatic_table_import import preview
from test_folder_evidence import complete

AMOUNTS = ("100.25", "22.50", "3.00", "48.10", "7.77", "250.00", "19.99", "61.30", "5.05", "13.40")


def ledger(heading="交易时间,交易金额,标记,账号,对方,余额", rows=24, *, flags=("收", "付"), balance=Decimal("1000.00"),
           reverse=False, account="SYN-A", extra=None):
    """A ledger whose balance closes with its amounts read by the 收/付 flags."""
    lines = []
    for n in range(rows):
        amount = Decimal(AMOUNTS[n % len(AMOUNTS)])
        side = flags[n % 3 == 2]
        balance += amount if side == flags[0] else -amount
        cells = [f"2026-01-01 10:{n:02d}:00", str(amount), side, account, f"SYN-{n % 5}", str(balance)]
        if extra:
            cells += extra(n, amount, side, balance)
        lines.append(",".join(cells))
    if reverse:
        lines.reverse()
    return (heading + "\n" + "\n".join(lines) + "\n").encode()


def evidence(view, field):
    return [(int(item["column_index"]), item["basis"]) for item in view["table_summary"]["mapping_evidence"]
            if item["field"] == field]


def frozen(view):
    request = json.loads(db.q_raw("select request_json from import_sessions where import_id=?",
                                  [view["import_id"]])[0]["request_json"])
    return [(entry["field"], entry["column"], entry["basis"], entry["decided_by"])
            for entry in request.get("_column_decision_v1", {}).get("decisions", ())]


# A heading no rule names; 当前余额 itself is read by its name since 2026-12-29 (administrator's templates).
OPEN_BALANCE = "交易时间,交易金额,收付标志,账号,对方,Ledger Balance"
OPEN_DIRECTION = "交易时间,交易金额,标记,账号,对方,余额"


def test_the_one_closing_balance_column_is_mapped_by_the_rule(client, make_case):
    view = preview(client, make_case("open balance"), ledger(OPEN_BALANCE))
    assert evidence(view, "balance") == [(6, "rule_verified")]
    assert frozen(view) == [("balance", 6, "rule_verified", "rule")]
    assert view["table_summary"]["reason_counts"] == {"transaction_valid": 24}
    # A rule asks nothing of the user.
    assert view["automatic"] is True


def test_the_one_flag_column_whose_reading_closes_is_the_direction(client, make_case):
    view = preview(client, make_case("open direction"), ledger(OPEN_DIRECTION))
    assert frozen(view) == [("direction", 3, "rule_verified", "rule")]
    assert view["table_summary"]["reason_counts"] == {"transaction_valid": 24}
    job = complete(client, make_case_id(view), view, ready=True)
    assert job["stage"] == "done" and job["result"]["ok"] == 24
    flows = client.get(f"/api/v1/cases/{view['case_id']}/flows?granularity=observations").json()["items"]
    # Every third row is the 付 side: the account pays.
    assert sum(row["payer_account"] == "SYN-A" for row in flows) == 8


def make_case_id(view):
    return view["case_id"]


def test_a_too_short_ledger_decides_nothing(client, make_case):
    for heading, rows, missing in ((OPEN_BALANCE, 20, None), (OPEN_DIRECTION, 10, "missing_direction")):
        view = preview(client, make_case(f"short {rows}"), ledger(heading, rows=rows))
        assert frozen(view) == []
        assert missing is None or missing in view["table_summary"]["reason_counts"]


def _asked(case):
    """[(source row, how it counts, its question's reason, its answer)] of the rows that ask or were answered."""
    from app import table_amount_sign as sign
    found = []
    for row in db.q_raw("""select r.source_row,r.details_json,f.payer_account=f.self_account paid from import_records r
            join import_source_operations o on o.case_id=r.case_id and o.source_id=r.source_id and o.active
            join flow_sources l on l.case_id=r.case_id and l.source_id=r.source_id and l.source_row=r.record_no
            join flows f on f.case_id=l.case_id and f.id=l.flow_id where r.case_id=? order by r.source_row""", [case]):
        details = json.loads(row["details_json"])
        reason, given = json.loads(details.get(sign.QUESTION) or "{}").get("reason"), sign.answered(details.get(sign.ANSWER))
        if reason or given:
            found.append((row["source_row"], "out" if row["paid"] else "in", reason, given))
    return found


def _ways(case):
    return {row["source_row"]: "out" if row["paid"] else "in" for row in db.q_raw("""select r.source_row,f.payer_account=f.self_account paid
        from import_records r join import_source_operations o on o.case_id=r.case_id and o.source_id=r.source_id and o.active
        join flow_sources l on l.case_id=r.case_id and l.source_id=r.source_id and l.source_row=r.record_no
        join flows f on f.case_id=l.case_id and f.id=l.flow_id where r.case_id=?""", [case])}


def _booked(client, case, data):
    view = preview(client, case, data)
    assert complete(client, view["case_id"], view, ready=True)["stage"] == "done"
    return view


@pytest.mark.parametrize("reverse", [False, True])
def test_ten_steps_are_enough_for_the_direction_and_the_row_no_step_reaches_asks(client, make_case, reverse):
    view = _booked(client, make_case("short direction"), ledger(OPEN_DIRECTION, rows=11, reverse=reverse))
    assert frozen(view) == [("direction", 3, "rule_verified", "rule")]
    assert [item.get("decided_by") for item in view["table_summary"]["mapping_evidence"] if item["field"] == "direction"] == ["balance"]
    [(row, way, reason, given)] = _asked(view["case_id"])
    assert (row, way, given) == (12 if reverse else 2, "in", None) and "有 1 行前后没有余额可核对" in reason


def test_a_known_heading_asks_nothing(client, make_case):
    view = _booked(client, make_case("known"), ledger("交易时间,交易金额,收付标志,账号,对方,余额", rows=24))
    assert not _asked(view["case_id"])


def test_one_answer_speaks_for_every_row_no_balance_reaches(client, make_case):
    from test_row_direction_answer import settle
    lone = [f"2026-01-02 09:0{n}:00,{20 + n}.00,{'收付'[n % 2]},SYN-L{n},SYN-9,500.00" for n in range(4)]
    view = _booked(client, make_case("lone accounts"), ledger(OPEN_DIRECTION, rows=16) + ("\n".join(lone) + "\n").encode())
    case, before = view["case_id"], _ways(view["case_id"])
    assert frozen(view) == [("direction", 3, "rule_verified", "rule")] and len(before) == 20
    [(row, way, reason, _)] = asked = _asked(case)
    assert (row, way) == (2, "in") and "有 5 行" in reason
    assert [before[n] for n in (18, 19, 20, 21)] == ["in", "out", "in", "out"]
    settle(client, db, case, "in", row=2)
    assert _ways(case) == before and _asked(case) == [(2, "in", None, "in")]
    settle(client, db, case, "out", row=2)
    turned = {2, 18, 19, 20, 21}
    assert _ways(case) == {n: {"in": "out", "out": "in"}[way] if n in turned else way for n, way in before.items()}
    assert _asked(case) == [(2, "out", None, "out")]
    settle(client, db, case, None, row=2)
    assert _ways(case) == before and _asked(case) == asked


LONE = tuple(f"2026-01-02 09:0{n}:00,{20 + n}.00,{'收付'[n % 2]},SYN-L{n},SYN-9,500.00" for n in range(4))


def _table(lines, *more, heading=OPEN_DIRECTION, mark=""):
    return ("\n".join([heading, *(line + mark for line in lines), *more]) + "\n").encode()


def _lines(rows=16, **options):
    return ledger(OPEN_DIRECTION, rows=rows, **options).decode().splitlines()[1:]


def _turns(client, case, *, row, way="out"):
    """The rows whose way the answer to ``row`` changed."""
    from test_row_direction_answer import settle
    before = _ways(case)
    settle(client, db, case, way, row=row)
    after = _ways(case)
    settle(client, db, case, None, row=row)
    assert _ways(case) == before
    return {n for n in before if after[n] != before[n]}


@pytest.mark.parametrize("first, status", [("不详", ""), (None, "处理中"), (None, "交易失败")])
def test_a_row_that_counts_asks_for_the_table(client, make_case, first, status):
    """The first row has no time that can be read, or did not go through: the next one no balance reaches asks."""
    lines = _lines()
    if first:
        lines[0] = first + lines[0][19:]
    lines = [line + "," + (status if status and not n else "成功") for n, line in enumerate(lines)]
    data = _table(lines, *(line + ",成功" for line in LONE), heading=OPEN_DIRECTION + ",交易状态")
    case = _booked(client, make_case("first row out"), data)["case_id"]
    [(row, way, reason, _)] = [item for item in _asked(case) if "表头没有写明" in (item[2] or "")]
    follows = {18, 19, 20, 21} | ({2} if status == "处理中" else set())    # That one counts and asks how it ended.
    assert (row, way) == (18, "in") and f"有 {len(follows)} 行" in reason
    assert _turns(client, case, row=18) == follows


def test_a_row_no_balance_reaches_that_asks_how_it_ended_waits_for_its_direction_first(client, make_case):
    from test_row_direction_answer import settle
    data = _table([line + ("," + ("成功" if n else "处理中")) for n, line in enumerate(_lines())], heading=OPEN_DIRECTION + ",交易状态")
    case = _booked(client, make_case("nobody else to ask"), data)["case_id"]
    assert 2 not in _ways(case) and len(_ways(case)) == 15
    settle(client, db, case, "in", row=2)
    [(row, way, reason, given)] = _asked(case)
    assert (row, way, given) == (2, "in", "in") and "表头没有写明" not in reason


def test_a_status_word_nobody_knows_on_every_row_leaves_one_question_each_for_status_and_direction(client, make_case):
    data = _table(_lines(), *(line + ",Z9" for line in LONE), heading=OPEN_DIRECTION + ",交易状态", mark=",Z9")
    case = _booked(client, make_case("one unknown status"), data)["case_id"]
    asked = _asked(case)
    assert len(_ways(case)) == 20 and len(asked) == 2
    [(row, _, reason, _)] = [item for item in asked if "表头没有写明" in item[2]]
    assert row == 2 and "有 5 行" in reason and _turns(client, case, row=2) == {2, 18, 19, 20, 21}


@pytest.mark.parametrize("last", ["卡号", "账号"])
def test_two_cards_of_one_account_are_one_ledger_whichever_column_comes_first(client, make_case, last):
    """The balances close over the account; the cards take turns row by row."""
    lines = []
    for n, line in enumerate(_lines()):
        cells, card = line.split(","), "6222000000000018" if n % 2 else "6222000000000026"
        lines.append(",".join([*cells[:3], *((cells[3],) if last == "卡号" else (card,)), *cells[4:], card if last == "卡号" else cells[3]]))
    heading = OPEN_DIRECTION.replace("账号", "账号" if last == "卡号" else "卡号") + "," + last
    case = _booked(client, make_case("two cards"), _table(lines, heading=heading))["case_id"]
    [(row, *_)] = _asked(case)
    assert row == 2 and _turns(client, case, row=2) == {2}


def test_an_answer_moves_no_row_a_balance_step_reaches(client, make_case):
    # Newest first, and the two newest cancel out: read from the top, both would close as well.
    lines = _lines(14)
    last = Decimal(lines[-1].rsplit(",", 1)[1])
    lines += [f"2026-01-01 11:00:00,5.00,付,SYN-A,SYN-1,{last - 5}", f"2026-01-01 11:01:00,5.00,收,SYN-A,SYN-1,{last}"]
    case = _booked(client, make_case("newest first"), _table(lines[::-1]))["case_id"]
    [(row, *_)] = _asked(case)
    assert row == 17 and _turns(client, case, row=17) == {17}
    # The first row moved nothing; the second starts from its balance.
    case = _booked(client, make_case("zero"), _table(["2026-01-01 09:00:00,0.00,收,SYN-A,SYN-1,1000.00", *_lines(14)], *LONE))["case_id"]
    [(row, *_)] = _asked(case)
    assert row == 17 and _turns(client, case, row=17) == {17, 18, 19, 20}
    # Two tables of one account in one file, each with a first row of its own.
    lines = [*_lines(14), OPEN_DIRECTION, *(line.replace("2026-01-01", "2026-02-01") for line in _lines(14, balance=Decimal("7000.00")))]
    case = _booked(client, make_case("two regions"), _table(lines))["case_id"]
    assert [item[0] for item in _asked(case)] == [2, 17] and _turns(client, case, row=17) == {17}


def test_a_lone_reversal_follows_the_answer_and_a_pair_does_not(client, make_case):
    lone = [LONE[0] + ",转账", "2026-01-02 09:05:00,31.00,付,SYN-L7,SYN-9,500.00,冲正", LONE[1] + ",转账"]
    case = _booked(client, make_case("reversal"), _table(_lines(), *lone, heading=OPEN_DIRECTION + ",摘要", mark=",转账"))["case_id"]
    [(row, _, reason, _)] = [item for item in _asked(case) if "表头没有写明" in (item[2] or "")]
    assert row == 2 and "有 4 行" in reason and _turns(client, case, row=2) == {2, 18, 19, 20}


def test_the_row_answered_for_its_table_says_who_told_it(client, make_case):
    from app import table_amount_sign as sign
    from test_row_direction_answer import settle
    case = _booked(client, make_case("its note"), _table(_lines(), *LONE))["case_id"]
    settle(client, db, case, "out", row=2)
    notes = {row["source_row"]: json.loads(row["details_json"]).get("sign_convention") for row in db.q_raw("""select r.source_row,r.details_json
        from import_records r join import_source_operations o on o.source_id=r.source_id and o.active where r.case_id=?""", [case])}
    assert notes[2] == sign.ANSWER_CONVENTION and notes[18] == sign.FOLLOWED_CONVENTION


@pytest.mark.parametrize("known", [True, False])
def test_a_first_row_another_file_holds_can_still_be_answered(client, make_case, known):
    """The other file states the way the row moved, or leaves it open too: confirming is always possible."""
    from test_row_direction_answer import settle
    lines, case = _lines(), make_case("held before")
    _booked(client, case, _table(lines[:14], heading=OPEN_DIRECTION.replace("标记", "收付标志") if known else OPEN_DIRECTION))
    view = _booked(client, case, _table(lines, *LONE))
    before = _ways(case)
    started = client.post(f"/api/v1/cases/{case}/imports/{view['import_id']}/row-directions",
                          json={"rows": [{"member_path": "table.csv", "source_row": 2, "direction": "in"}]})
    assert started.status_code == 200, started.text
    from test_row_direction_answer import waited
    assert not waited(db, started.json()["import_id"])["error_code"] and _ways(case) == before


def test_a_column_that_says_the_opposite_in_every_row_leaves_both_open(client, make_case):
    """Of a balance owed the other side's flag closes: the figures cannot tell the two apart."""
    data = ledger(OPEN_DIRECTION + ",记号", extra=lambda n, amount, side, balance: ["付" if side == "收" else "收"])
    view = preview(client, make_case("two flags"), data)
    assert frozen(view) == [] and "missing_direction" in view["table_summary"]["reason_counts"]
    # So it does where a few of its cells are blank or say nothing.
    data = ledger(OPEN_DIRECTION + ",记号", extra=lambda n, amount, side, balance: ["" if n == 4 else "—" if n == 9 else "付" if side == "收" else "收"])
    assert frozen(preview(client, make_case("two flags with blanks"), data)) == []
    # One row alike, and it is another kind of mark.
    data = ledger(OPEN_DIRECTION + ",记号", extra=lambda n, amount, side, balance: ["付" if side == "收" and n else "收"])
    assert frozen(preview(client, make_case("another mark"), data)) == [("direction", 3, "rule_verified", "rule")]


def test_one_way_movements_decide_nothing(client, make_case):
    content = ledger(OPEN_DIRECTION, flags=("收", "收"))
    view = preview(client, make_case("one way"), content)
    assert frozen(view) == []


def test_two_closing_balance_columns_decide_nothing(client, make_case):
    content = ledger(OPEN_BALANCE + ",核对值", extra=lambda n, amount, side, balance: [str(balance)])
    view = preview(client, make_case("two balances"), content)
    assert evidence(view, "balance") == [] and frozen(view) == []


@pytest.mark.parametrize("before", [True, False])
def test_accounts_that_repeat_one_payment_do_not_tell_the_balance_before_from_the_one_after(client, make_case, before):
    lines = []
    for account, move in enumerate((10, -11, 12, -13, 14)):
        lines += [f"2026-01-{5 * account + n + 1:02d} 10:00:00,{abs(move)}.00,{'收' if move > 0 else '付'},SYN-{account},SYN-X,"
                  f"{1000 + move * (n if before else n + 1)}.00" for n in range(5)]
    view = preview(client, make_case(), (OPEN_BALANCE + "\n" + "\n".join(lines) + "\n").encode())
    assert not evidence(view, "balance") and not frozen(view)


MOVES = (11, 7, -5, 20, -9, 13, -31, 8, 40, -6, 17, -12, 25, -3, 9, -14, 30, -2, 6, -21, 15, 4, -10, 33)
PAIRS = (*(move for size in range(1, 23) for move in ((-size, size) if size % 2 else (size, -size))), 23)


def _written(moves, *, before=False, turned=False, owed=False, blank=(), day=1, own="SYN-A", signed=False, clock=False):
    """Rows of one day whose balance stands ``before`` or after each payment."""
    lines, balance = [], 1000
    for n, move in enumerate(moves):
        shown, balance = (balance if before else balance + move), balance + move
        shown = -shown if owed else shown
        way = "收" if (move > 0) != turned else "付"
        amount = f"{-move if turned else move}.00" if signed else f"{abs(move)}.00,{way}"
        time = f"2026-01-{day:02d}" + (f" {8 + n // 60:02d}:{n % 60:02d}:07" if clock else "")
        lines.append(f"{time},{amount},{own},SYN-X{n},{'' if n in blank else f'{shown}.00'}")
    return lines


def _of(heading, *lines):
    return (heading + "\n" + "\n".join(line for part in lines for line in part) + "\n").encode()


BOTH_OPEN = OPEN_BALANCE.replace("收付标志", "标记")
SIGNED = OPEN_BALANCE.replace("收付标志,", "")
ZEROS = [(0, 0, 0, 0, move) for move in (10, -11, 12, -13, 14)]


@pytest.mark.parametrize("heading, moves, first, second", [
    # Each step moves nothing in all, so the balance never changes.
    (OPEN_BALANCE, PAIRS, [_written(PAIRS, before=True, blank=range(1, 44, 2))], [_written(PAIRS)]),
    (OPEN_BALANCE, sum(ZEROS, ()), [_written(moves, before=True, day=n + 1, own=f"SYN-{n}") for n, moves in enumerate(ZEROS)],
     [_written(moves, day=n + 1, own=f"SYN-{n}") for n, moves in enumerate(ZEROS)]),
    # The sides turned and the file read backwards are the same equation as the truth, and no clock tells.
    (BOTH_OPEN, MOVES, [_written(MOVES, before=True, turned=True)], [_written(MOVES)]),
    (SIGNED, MOVES, [_written(MOVES, before=True, turned=True, signed=True)], None),
    # What is owed before each payment, beside marks that are right.
    (OPEN_BALANCE, MOVES, [_written(MOVES, before=True, owed=True)], [_written(MOVES, owed=True)]),
], ids=["pairs", "zeros", "turned marks", "turned signs", "owed"])
def test_a_balance_written_before_the_payment_is_not_adopted_and_a_second_copy_counts_once(client, make_case, heading, moves, first, second):
    case = make_case()
    view = preview(client, case, _of(heading, *first))
    assert not evidence(view, "balance") and not frozen(view)
    if second is None:
        return
    if view["table_summary"]["accepted"]:
        complete(client, case, view, ready=True)
    complete(client, case, preview(client, case, _of(OPEN_BALANCE.replace("Ledger Balance", "余额"), *second), filename="again.csv"), ready=True)
    [booked] = db.q_raw("select count(*) n, sum(amount) total, count(*) filter (payer_account=self_account) paid from flows where case_id=? and amount<>0", [case])
    moves = [move for move in moves if move]
    assert (booked["n"], int(booked["total"]), booked["paid"]) == (len(moves), sum(map(abs, moves)), sum(move < 0 for move in moves))


def test_a_clock_still_proves_the_direction_with_the_balance_and_newest_first_with_blanks(client, make_case):
    case = make_case()
    lines = _written(MOVES, clock=True, blank=(4, 9, 10))
    assert {field for field, *_ in frozen(preview(client, case, _of(BOTH_OPEN, lines[::-1])))} == {"balance", "direction"}
    assert [field for field, *_ in frozen(preview(client, case, _of(SIGNED, _written(MOVES, clock=True, signed=True))))] == ["balance"]


def test_one_account_whose_times_move_is_enough_beside_one_of_a_single_second(client, make_case):
    single = [line.replace("2026-01-02", "2026-01-02 09:00:00") for line in _written((3, -2, 9), day=2, own="SYN-B")]
    view = preview(client, make_case(), _of(BOTH_OPEN, _written(MOVES, clock=True), single))
    assert {field for field, *_ in frozen(view)} == {"balance", "direction"} and view["table_summary"]["accepted"] == 27


@pytest.mark.parametrize("change, accepted", [(("交易金额", "交易金额(账面)"), 25), (("交易金额", "数目"), 0)])
def test_accounts_that_repeat_one_payment_still_prove_the_amount_beside_a_known_balance(client, make_case, change, accepted):
    unit = "余额(元)" if "账面" in change[1] else "余额"
    lines = [_written([move] * 5, clock=True, day=n + 1, own=f"SYN-{n}") for n, move in enumerate((10, -11, 12, -13, 14))]
    view = preview(client, make_case(), _of(OPEN_BALANCE.replace("Ledger Balance", unit).replace(*change), *lines))
    assert view["table_summary"]["accepted"] == accepted


def test_reverse_physical_order_closes_too(client, make_case):
    view = preview(client, make_case("reverse"), ledger(OPEN_BALANCE, reverse=True))
    assert frozen(view) == [("balance", 6, "rule_verified", "rule")]


def test_each_own_account_closes_on_its_own(client, make_case):
    first, second = (ledger(OPEN_BALANCE, account=account, balance=Decimal(start)).decode().splitlines()
                     for account, start in (("SYN-A", "1000.00"), ("SYN-B", "50000.00")))
    lines = [line for pair in zip(first[1:], second[1:]) for line in pair]
    content = (first[0] + "\n" + "\n".join(lines) + "\n").encode()
    view = preview(client, make_case("two accounts"), content)
    assert frozen(view) == [("balance", 6, "rule_verified", "rule")]


def test_a_blank_balance_carries_its_movement_to_the_next(client, make_case):
    lines = ledger(OPEN_BALANCE).decode().splitlines()
    for n in (5, 9, 14):
        lines[n] = lines[n].rsplit(",", 1)[0] + ","
    view = preview(client, make_case("blank balance"), ("\n".join(lines) + "\n").encode())
    assert frozen(view) == [("balance", 6, "rule_verified", "rule")]


@pytest.mark.parametrize("heading", ["可用余额", "交易前余额", "上笔余额", "期初余额"])
def test_a_balance_other_than_the_book_balance_after_never_feeds_the_chain(client, make_case, heading):
    # The book-balance heading holds other values; only the excluded column closes.
    content = ledger(f"交易时间,交易金额,收付标志,账号,对方,{heading},Ledger Balance",
                     extra=lambda n, amount, side, balance: [str(balance + 7)]).decode().splitlines()
    content = [line.rsplit(",", 2) for line in content]
    swapped = [f"{head},{right},{left}" if n else f"{head},{left},{right}" for n, (head, left, right) in enumerate(content)]
    lines = [line.split(",") for line in swapped]
    for n in range(1, len(lines)):
        lines[n][6] = str(Decimal(lines[n][6]) + n)
    view = preview(client, make_case(f"excluded {heading}"), ("\n".join(",".join(line) for line in lines) + "\n").encode())
    assert evidence(view, "balance") == [] and frozen(view) == []


def test_a_fee_is_never_pieced_into_the_movement(client, make_case):
    # The balance moves by the amount and its fee: no single column closes it.
    fee = Decimal("0.50")
    lines, balance = [], Decimal("1000.00")
    for n in range(24):
        amount = Decimal(AMOUNTS[n % len(AMOUNTS)])
        side = "付" if n % 3 == 2 else "收"
        balance += amount if side == "收" else -(amount + fee)
        lines.append(f"2026-01-01 10:{n:02d}:00,{amount},{side},SYN-A,SYN-{n % 5},{fee if side == '付' else '0.00'},{balance}")
    content = (OPEN_BALANCE.replace(",Ledger Balance", ",手续费,Ledger Balance") + "\n" + "\n".join(lines) + "\n").encode()
    view = preview(client, make_case("fee"), content)
    assert frozen(view) == []


def test_the_user_remapping_wins_and_a_repreview_keeps_the_rule(client, make_case):
    case = make_case("remap")
    view = preview(client, case, ledger(OPEN_BALANCE))
    url = f"/api/v1/cases/{case}/imports/{view['import_id']}/preview"
    revision = view["ready_evidence"]["revision"]
    same = client.post(url, json={"mode": view["mode"], "mapping": view["mapping"],
                                  "ready_revision": revision}).raise_for_status().json()
    assert frozen(same) == [("balance", 6, "rule_verified", "rule")]
    assert same["table_summary"]["reason_counts"] == view["table_summary"]["reason_counts"]
    mapping = {field: column for field, column in view["mapping"].items() if field != "balance"}
    remapped = client.post(url, json={"mode": view["mode"], "mapping": mapping,
                                      "ready_revision": same["ready_evidence"]["revision"]}).raise_for_status().json()
    assert frozen(remapped) == [] and evidence(remapped, "balance") == []


@pytest.mark.parametrize("refused", [False, True])
def test_a_package_is_ruled_as_its_table_alone_and_a_refusal_leaves_nothing(client, make_case, monkeypatch, refused):
    import io
    import zipfile

    packed = io.BytesIO()
    with zipfile.ZipFile(packed, "w") as archive:
        archive.writestr("ledger.csv", ledger(OPEN_BALANCE))
    if refused:
        from app.services import imports

        def refuse(*_args, **_options):
            raise imports.ServiceError(422, "column_decision_unsupported", "synthetic refusal")
        monkeypatch.setattr(imports, "repreview", refuse)
    view = preview(client, make_case("package"), packed.getvalue(), filename="synthetic.zip")
    assert frozen(view) == ([] if refused else [("balance", 6, "rule_verified", "rule")])
    if refused:
        assert not db.q_raw("select 1 from import_column_decisions where import_id=?", [view["import_id"]])


def committed_by_a_stopped_process(client, case, monkeypatch):
    """A rule-decided import committed by a worker that never ran, as a stopped process leaves it."""
    from app.services import imports

    view = preview(client, case, ledger(OPEN_BALANCE))
    assert frozen(view) == [("balance", 6, "rule_verified", "rule")]
    with monkeypatch.context() as patch:
        patch.setattr(imports.threading, "Thread", lambda **kwargs: type("Idle", (), {"start": lambda self: None})())
        client.post(f"/api/v1/cases/{case}/imports/{view['import_id']}/commit",
                    json={"mode": view["mode"], "mapping": view["mapping"], "mark_accounts": [],
                          "ready_revision": view["ready_evidence"]["revision"]}).raise_for_status()
    db.x("update import_sessions set owner_token='previous-process' where import_id=?", [view["import_id"]])
    return view["import_id"]


def test_an_interrupted_rule_import_on_the_same_version_commits_as_proved(client, make_case, monkeypatch):
    from app.services import imports
    from test_import_column_decision import finished

    case = make_case("redo same")
    import_id = committed_by_a_stopped_process(client, case, monkeypatch)
    assert imports.recover_interrupted()["resumed"] == 1
    job = finished(client, case, import_id)
    assert (job["stage"], job["result"]["ok"]) == ("done", 24)
    assert [(item["field"], item["basis"], item["decided_by"]) for item in job["result"]["model_mapping"]] == [
        ("balance", "rule_verified", "rule")]


def test_an_interrupted_rule_import_after_a_program_update_waits_with_nothing_written(client, make_case, monkeypatch):
    from app.services import imports
    from test_import_column_decision import finished

    case = make_case("redo updated")
    import_id = committed_by_a_stopped_process(client, case, monkeypatch)
    request = json.loads(db.q_raw("select request_json from import_sessions where import_id=?", [import_id])[0]["request_json"])
    request[imports._CODE_IDENTITY_KEY] = "0" * 32
    db.x("update import_sessions set request_json=? where import_id=?", [json.dumps(request), import_id])
    imports.recover_interrupted()
    job = finished(client, case, import_id)
    assert job["stage"] == "error"
    assert client.get(f"/api/v1/cases/{case}/flows").raise_for_status().json()["total"] == 0


def test_an_upgrade_re_read_leaves_a_rule_import_for_review(client, make_case):
    from app.services import import_column_decision, imports

    view = preview(client, make_case("re-read"), ledger(OPEN_BALANCE))
    request = json.loads(db.q_raw("select request_json from import_sessions where import_id=?",
                                  [view["import_id"]])[0]["request_json"])
    # A rule decision stands on its proof: a newer program never replays it, as for a model's proof.
    assert import_column_decision.needs_proof(request)
    assert not imports._fresh_upload_reproduces({"surface": "v1", "filename": "synthetic.csv"}, request)


@pytest.mark.parametrize("currency, amounts", [("", "钱数"), ("币种", "钱数"), ("币种", "折人民币")])
def test_a_chain_leaves_an_amount_under_words_no_rule_knows_to_the_question(client, make_case, currency, amounts):
    """F93 opens a ledger whose amount is headed in words no rule knows. What closes the balance may be the principal of
    a payment or the difference of two sub-accounts as well, so it is asked about and nothing counts until then."""
    original = amounts == "折人民币"
    heading = f"交易时间,{amounts},收付标志,账号,对方,余额" + (",原币金额" if original else "") + (f",{currency}" if currency else "")
    view = preview(client, make_case(f"opened {amounts} {currency}"), ledger(heading, extra=lambda n, amount, side, balance: [
        *([str(amount / 5)] if original else []), *(["USD"] if currency else [])]))
    assert view["table_summary"]["documents"][0]["header_row"] == 1
    assert evidence(view, "amount") == [] and view["table_summary"]["accepted"] == 0
    assert [(place["field"], place["rows"]) for place in view["table_summary"]["documents"][0]["open_columns"]] == [("amount", 24)]


def _seven(amount, value):
    return [str(amount * 7 + 3) if item is None else item for item in value]


@pytest.mark.parametrize("amount, extra, value, booked", [
    # What the chain moves by says itself that it is converted, or another column of figures may be what USD names.
    ("折人民币", "钱数,币种", (None, "USD"), 0), ("人民币", "钱数,币种", (None, "USD"), 0),
    ("折人民币金额", "交易数值,币种", (None, "USD"), 0), ("本币数额", "款项,币种", (None, "USD"), 0),
    ("钱数", "外汇,币种", (None, "USD"), 0), ("折人民币金额", "币种", ("USD",), 0),
    *[("钱数", f"{other},币种", (None, "USD"), 0) for other in ("本次发生", "交易货币金额", "币种金额", "Paid", "Nominal",
                                                                     "交易流水(美元)", "流水(元)", "Paid to date")],
    ("钱数", "本次发生,币种", ("USD703", "USD"), 0), ("钱数", "本次发生,币种", ("12345678", "USD"), 0),
    ("钱数", "本次发生(万元),币种", ("0.0703", "USD"), 0), ("钱数", "外币余额,币种", (None, "USD"), 0),
    # The account's own currency is written, and differently.
    ("钱数", "交易币种,账户币种", ("USD", "CNY"), 0),
    # A row number is no sum.
    ("记账金额", "序号,币种", ("12", "USD"), 24), ("记账金额", "柜员,币种", ("0012", "USD"), 24),
    # A second column of figures no rule reads may be the payment of which the sum that moves the balance is a part.
    ("钱数", "款项,币种", (None, "CNY"), 0)])
def test_a_chain_never_books_an_amount_in_a_currency_that_may_be_another_sums(
        client, make_case, amount, extra, value, booked):
    raw = ledger(f"交易时间,{amount},收付标志,账号,对方,余额,{extra}", extra=lambda n, a, side, balance: _seven(a, value))
    view = preview(client, make_case(f"{amount} {extra}"), raw)
    assert view["table_summary"]["accepted"] == booked


@pytest.mark.parametrize("amount", ("变动金额", "交易金额"))
def test_a_balance_alone_is_still_named_beside_the_original_amount(client, make_case, amount):
    raw = ledger(f"交易时间,{amount},收付标志,账号,对方,账面余额,原币金额,币种",
                 extra=lambda n, a, side, balance: _seven(a, (None, "USD")))
    view = preview(client, make_case(amount), raw)
    # 账面余额 is read by its name where its cells change from row to row.
    assert [index for index, _basis in evidence(view, "balance")] == [6]
    assert set(view["table_summary"]["currency_totals"]) == {"CNY"}


@pytest.mark.parametrize("extra, value, currency", [
    ("交易币种,账户币种", ("USD", "CNY"), "CNY"), ("交易币种", ("USD",), "CNY"), ("币种", ("USD",), "USD"),
    ("币种代码", ("USD",), "USD"), ("currency", ("USD",), "USD"), ("币种,账户币种", ("USD", ""), "USD")])
def test_the_booked_amount_a_chain_names_is_in_the_account_currency(client, make_case, extra, value, currency):
    raw = ledger(f"交易时间,记账金额,收付标志,账号,对方,余额,{extra}", extra=lambda n, a, side, balance: value)
    view = preview(client, make_case(extra), raw)
    assert set(view["table_summary"]["currency_totals"]) == {currency} and view["table_summary"]["accepted"] == 24


@pytest.mark.parametrize("own", ("CNY", "HKD"))
@pytest.mark.parametrize("written", (lambda n: n == 0, lambda n: n % 5))
def test_an_account_currency_left_blank_on_some_rows_is_the_one_the_others_write(client, make_case, own, written):
    raw = ledger("交易时间,记账金额,收付标志,账号,对方,余额,币种,账户币种",
                 extra=lambda n, a, side, balance: ["USD", own if written(n) else ""])
    view = preview(client, make_case(own), raw)
    assert set(view["table_summary"]["currency_totals"]) == {own} and view["table_summary"]["accepted"] == 24


@pytest.mark.parametrize("heading, money", [
    ("币种,账户币种", False), ("交易币种,账户币种", False), ("交易币种,账户币种,交易金额", True), ("币种,账户币种,交易金额", True)])
def test_an_account_of_two_currencies_reads_a_blank_account_currency_from_the_rows_own(client, make_case, heading, money):
    def codes(n, a, side, balance):
        code = "USD" if n < 12 else "HKD"
        return [code, "" if n in (3, 15) else code, *([str(a)] if money else [])]
    raw = ledger(f"交易时间,记账金额,收付标志,账号,对方,余额,{heading}", extra=codes)
    amounts = [Decimal(line.split(",")[1]) for line in raw.decode().splitlines()[1:]]
    view = preview(client, make_case(heading), raw)
    assert view["table_summary"]["accepted"] == 24
    assert view["table_summary"]["currency_totals"] == {
        "USD": str(sum(amounts[:12])), "HKD": str(sum(amounts[12:]))}


def test_a_blank_account_currency_that_nothing_settles_is_held(client, make_case):
    def codes(n, a, side, balance):
        return ["EUR", "" if n in (3, 15) else "USD" if n < 12 else "HKD"]
    view = preview(client, make_case("held"), ledger(
        "交易时间,记账金额,收付标志,账号,对方,余额,交易币种,账户币种", extra=codes))
    assert view["table_summary"]["accepted"] == 22
    assert set(view["table_summary"]["currency_totals"]) == {"USD", "HKD"}


@pytest.mark.parametrize("currency", ("币种", "交易币种"))
def test_the_currency_of_another_amount_never_fills_a_blank_account_currency(client, make_case, currency):
    def codes(n, a, side, balance):
        own, other = ("USD", "HKD") if n < 12 else ("HKD", "USD")
        return [other, "" if n in (3, 15) else own, str(a * 7)] if n in (3, 15, 20) else [own, own, str(a)]
    raw = ledger(f"交易时间,记账金额,收付标志,账号,对方,余额,{currency},账户币种,交易金额", extra=codes)
    amounts = [Decimal(line.split(",")[1]) for line in raw.decode().splitlines()[1:]]
    view = preview(client, make_case(currency), raw)
    assert view["table_summary"]["accepted"] == 22
    assert view["table_summary"]["currency_totals"] == {
        "USD": str(sum(amounts[:12]) - amounts[3]), "HKD": str(sum(amounts[12:]) - amounts[15])}


def test_what_an_answer_moved_never_counts_both_ways_with_another_file(client, make_case):
    from test_row_direction_answer import settle, waited
    lone = [f"2026-01-02 09:0{n}:00,{20 + n}.00,{'收付'[n % 2]},SYN-L{n},SYN-9,500.00" for n in range(4)]
    data = ledger(OPEN_DIRECTION, rows=16) + ("\n".join(lone) + "\n").encode()
    known = ("\n".join([OPEN_DIRECTION.replace("标记", "收付标志"), *lone]) + "\n").encode()

    def lone_ways(case):
        return sorted((row["self_account"], row["paid"]) for row in db.q_raw("""select f.self_account,f.self_account=f.payer_account paid
            from case_source_effective_flows(?) f where f.self_account like 'SYN-L%'""", [case]))
    # The other file comes after the answer: its prints of the payments wait.
    case = _booked(client, make_case("answered first"), data)["case_id"]
    settle(client, db, case, "out", row=2)
    moved = lone_ways(case)
    _booked(client, case, known)
    assert lone_ways(case) == moved and len(moved) == 4
    # It is there before: the answer is refused, for the payments would count both ways.
    case = _booked(client, make_case("other file first"), known)["case_id"]
    view, before = _booked(client, case, data), lone_ways(case)
    started = client.post(f"/api/v1/cases/{case}/imports/{view['import_id']}/row-directions",
                          json={"rows": [{"member_path": "table.csv", "source_row": 2, "direction": "out"}]})
    if started.status_code == 200:
        assert waited(db, started.json()["import_id"])["error_code"] == "row_direction_shared"
    assert lone_ways(case) == before


@pytest.mark.parametrize("heading", ["交易对手姓名/名称", "对方记账账号名"])
def test_two_plain_headings_name_the_other_party(client, make_case, heading):
    data = f"交易时间,交易金额,收付标志,账号,对方账号,{heading},余额\n2026-01-01 10:00:00,5.00,收,SYN-A,SYN-B,合成甲,105.00\n".encode()
    assert evidence(preview(client, make_case("party name"), data), "counter_name") == [(6, "reading_header_alias")]


@pytest.mark.parametrize("booked_first", [False, True])
def test_the_party_of_the_trade_is_named_wherever_its_column_stands(client, make_case, booked_first):
    names = [("对方交易账号名", "合成甲", ""), ("对方记账账号名", "合成乙", "合成丙")][::-1 if booked_first else 1]
    heading = "交易时间,交易金额,收付标志,账号,对方账号,余额," + ",".join(name for name, *_ in names)
    rows = [",".join((f"2026-01-01 10:0{n}:00,{amount},收,SYN-A,SYN-B,{left}", *(cells[n] for _, *cells in names)))
            for n, (amount, left) in enumerate((("5.00", "105.00"), ("6.00", "111.00")))]
    case = _booked(client, make_case("two names"), _table(rows, heading=heading))["case_id"]
    assert [row["payer_name"] for row in db.q_raw("select payer_name from flows where case_id=? order by trade_time", [case])] == ["合成甲", ""]


NAMELESS = "交易时间,{amount},收付标志,账号,对方,余额"


def _paid(n, amount, side, balance):
    """What the payment of a loan came to: the principal beside it plus the interest of most rows."""
    return [str(amount + (Decimal("12.34") if n % 4 else 0))]


@pytest.mark.parametrize("amount, other", [
    ("动用款项", "MOV_VAL"), ("动用款项", "实付款"), ("本次数额", "实付款"), ("本金", "还款金额"), ("钱数", "付款合计A")])
def test_a_sum_that_moves_the_balance_is_not_booked_beside_another_that_may_be_the_payment(client, make_case, amount, other):
    """The balance of a loan falls by the principal; the payment stands in the next column."""
    raw = ledger(NAMELESS.format(amount=amount) + f",{other}", extra=_paid)
    view = preview(client, make_case(f"{amount} {other}"), raw)
    assert (2, "rule_verified") not in evidence(view, "amount") and frozen(view) == []


@pytest.mark.parametrize("amount", ("动用款项", "MOV_VAL", "数目", "款数A", "钱数", "本笔款额", "划付数额", "本次发生钱数", "本行数额", "动用数", "本次数额差", "应还数额", "日合计数额"))
def test_a_heading_with_a_word_the_rules_do_not_know_is_never_the_amount_by_the_balances_alone(client, make_case, amount):
    view = preview(client, make_case(amount), ledger(NAMELESS.format(amount=amount)))
    assert evidence(view, "amount") == [] and view["table_summary"]["accepted"] == 0


@pytest.mark.parametrize("amount", ("记账金额",))
def test_a_heading_the_rules_know_for_the_amount_is_the_amount_the_balances_prove(client, make_case, amount):
    view = preview(client, make_case(amount), ledger(NAMELESS.format(amount=amount)))
    assert evidence(view, "amount") == [(2, "rule_verified")] and view["table_summary"]["accepted"] == 24


@pytest.mark.parametrize("extra", ("借据号", "剩余本金", "子账户序号"))
def test_a_table_that_speaks_of_another_book_books_no_amount_by_its_balances(client, make_case, extra):
    raw = ledger(NAMELESS.format(amount="记账金额") + f",{extra}", extra=lambda n, amount, side, balance: ["SYN-L1"])
    view = preview(client, make_case(extra), raw)
    assert evidence(view, "amount") == [] and view["table_summary"]["accepted"] == 0


def test_one_line_a_day_and_side_may_be_the_totals_of_days(client, make_case):
    lines = ledger(NAMELESS.format(amount="记账金额")).decode().splitlines()
    raw = "\n".join([lines[0], *(line.replace("2026-01-01", f"2026-01-{n + 1:02d}") for n, line in enumerate(lines[1:]))])
    view = preview(client, make_case("totals of days"), (raw + "\n").encode())
    assert evidence(view, "amount") == [] and view["table_summary"]["accepted"] == 0


def test_two_lines_a_day_at_the_same_two_hours_may_be_the_totals_of_half_days(client, make_case):
    lines = ledger(NAMELESS.format(amount="记账金额")).decode().splitlines()
    raw = "\n".join([lines[0], *(re.sub(r"^[^,]*", f"2026-01-{n // 2 + 1:02d} {('12:00:00', '23:59:59')[n % 2]}", line)
                                 for n, line in enumerate(lines[1:]))])
    view = preview(client, make_case("totals of half days"), (raw + "\n").encode())
    assert evidence(view, "amount") == [] and view["table_summary"]["accepted"] == 0


def test_a_balance_under_words_no_rule_knows_is_not_the_books_by_its_steps_alone(client, make_case):
    view = preview(client, make_case("unknown balance"), ledger("交易时间,交易金额,收付标志,账号,对方,剩余数"))
    assert evidence(view, "balance") == [] and view["table_summary"]["accepted"] == 24
