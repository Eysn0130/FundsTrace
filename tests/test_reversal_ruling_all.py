"""Every reversal case of the review of 2027-01-02 in one place: each as one file, as two files in both orders, and with a second
export of a part. Prints only what differs from the ruling; every row is invented.

    pytest -q -s tests/test_reversal_ruling_all.py                 (5 to 7 minutes a group with the other groups beside it; -k alike, words, proof, ends, books, status)
    ONLY="third posting" pytest -q -s ...                          (only the cases whose name holds these words)
    SINGLE=1 ONLY="..." pytest -q -s ...                           (each case in files of its own)

WRONG = a total is wrong and nobody is asked, or a pair left that the ruling keeps. ASKS = a question where the ruling lets the
pair leave (safe, but ruling 1: no reversal that leaves correctly today may turn into a question). HALF = the pair left
in one file, a second print of one of its rows still counts, and it is asked. Only WRONG fails the test.
Expected: leave = the pair leaves; ask = every row counts and it is asked; either = leaves or is asked, never counted in silence;
count = every row counts, asked or not; remains = no payment leaves; out = both rows are payments, asked or not; asked = whatever counts, it is asked."""
import itertools
import os
import time
from collections import namedtuple

import pytest
from app import db, source_ledger
from test_ordinary_role_headers import preview

P, Q = "6222000000000000099", "6222000000000000077"
NAMES = {P: "某某超市", Q: "虚构丙", "": ""}
Row = namedtuple("Row", "t amount way balance text number peer file status", defaults=("", "", P, 0, "成功"))
Case = namedtuple("Case", "name expect rows pair own", defaults=(None, None))
BETWEEN, COUNT = "2 10:03:00", itertools.count()


def opening(run): return Row("1 09:00:00", 1000, "进", 1000 if run else None, "工资", "", Q)
def last(balance): return Row("4 09:00:00", 9, "出", balance, "", "", Q, 1)
def paid(text="货款", number="", balance=None, t="2 10:00:00", peer=P, **more): return Row(t, 300, "出", balance, text, number, peer, **more)
def back(text, number="", balance=None, t="2 10:05:00", peer=P, file=1, way="进", amount=300, **more):
    return Row(t, amount, way, balance, text, number, peer, file, **more)


def frame(*rows, run=False, end=None):
    return [opening(run), *rows, last(end if end is not None else None)]


WORDS = ["冲正", "冲账", "冲销货款", "冲销借款", "冲正-酒店房费", "调账", "账务调整", "抹账", "撤销", "红冲", "客户撤单"]
PURE = {"冲正", "抹账", "撤销", "红冲"}  # The bank's own word and nothing beside it.


def words():
    """A word of a reversal with each kind of proof."""
    for word in WORDS:
        original = "借款" if "借款" in word else "货款"
        between = Row(BETWEEN, 40, "出", None, "", "", Q)
        moved = between._replace(balance=660)
        # One number of the bank on exactly two postings (ruling 2 and 3).
        yield Case(f"{word}: one number", "leave" if word != "客户撤单" else "either", frame(paid(original, "K2024#07"), between, back(word, "K2024#07")))
        yield Case(f"{word}: one number, balances between", "leave" if word != "客户撤单" else "either", frame(
            paid(original, "K2024#07", 700), moved, back(word, "K2024#07", 960), run=True, end=951))
        # The balances show that the money came back and nothing stands between.
        yield Case(f"{word}: balances, nothing between", "either", frame(paid(original, "", 700), back(word, "", 1000), run=True, end=991))
        # Without a number, with another payment between, or with nothing at all (ruling 4). What leaves today may go on leaving.
        weak = "either" if word in PURE else "ask"
        yield Case(f"{word}: balances, a payment between", weak, frame(paid(original, "", 700), moved, back(word, "", 960), run=True, end=951))
        yield Case(f"{word}: no proof", weak, frame(paid(original), between, back(word)))
        yield Case(f"{word}: no proof, a minus", weak, frame(
            paid(original), between, back(word, way="出", amount=-300)))
        yield Case(f"{word}: a minus, balances, a payment between", "either", frame(
            paid(original, "", 700), moved, back(word, "", 960, way="出", amount=-300), run=True, end=951))
        # The balances prove that the second row took money out once more: both are payments.
        yield Case(f"{word}: a minus, the balance fell again", "out", frame(
            paid(original, "", 700), back(word, "", 400, way="出", amount=-300), run=True, end=391))


def proof():
    """What a number proves and what stops it (ruling 2)."""
    n, between = "K2024#07", Row(BETWEEN, 40, "出", None, "", "", Q)
    for word in ("冲正", "冲销货款", "冲账"):
        weak = "either" if word == "冲正" else "ask"
        pair = (paid("货款", n), between, back(word, n))
        for name, third in {
                "another day": Row("1 11:00:00", 300, "出", None, "货款", n), "another day, second file": Row("3 11:00:00", 300, "出", None, "货款", n, P, 1),
                "another amount": Row("1 11:00:00", 55, "出", None, "货款", n), "another amount, second file": Row("3 11:00:00", 55, "出", None, "货款", n, P, 1),
                "another party": Row("2 11:00:00", 300, "出", None, "货款", n, Q, 1)}.items():
            yield Case(f"{word}: a third posting with the number, {name}", weak, frame(*pair, third))
        yield Case(f"{word}: a second payment without a number", "leave", frame(*pair, paid("货款", "", t="2 10:01:00")))
        yield Case(f"{word}: a short number", weak, frame(paid("货款", "0~"), between, back(word, "0~")))
        yield Case(f"{word}: two numbers", "either", frame(paid("货款", n), between, back(word, "K2024#08")))
        yield Case(f"{word}: a day later, one number", "leave", frame(paid("货款", n), between, back(word, n, t="3 10:05:00")))
        yield Case(f"{word}: two reversals with one number", "asked", frame(*pair, back(word, n, t="2 10:06:00")))
        yield Case(f"{word}: another party on the reversal", "ask", frame(paid("货款", n, 700), back(word, n, 1000, peer=Q), run=True, end=991))
        yield Case(f"{word}: no party on the reversal", "leave", frame(paid("货款", n), between, back(word, n, peer="")))
        yield Case(f"{word}: both rows one way, one number, blank", "either", frame(paid("货款", n), between, back(word, n, way="出")))
        yield Case(f"{word}: both rows one way, money moved back", "leave", frame(
            paid("货款", n, 700), back(word, n, 1000, way="出"), run=True, end=991))
        yield Case(f"{word}: one number, the balance fell again", "out", frame(
            paid("货款", n, 700), back(word, n, 400, way="出"), run=True, end=391))
        yield Case(f"{word}: two equal payments, no number", "either" if word == "冲正" else "ask", frame(
            paid(), paid(t="2 10:01:00"), back(word)))
        yield Case(f"{word}: a receipt taken back", "leave", frame(
            paid("货款", n, 1300)._replace(way="进"), back(word, n, 1000, way="出"), run=True, end=991))
        yield Case(f"{word}: before the payment", "count" if word != "冲正" else "either", frame(
            Row("2 10:00:00", 300, "进", None, word, n), paid("货款", n, t="2 10:05:00", file=1)))
    yield Case("冲账: five days later, one number", "ask", [opening(False), paid("货款", n), between, back("冲账", n, t="7 10:05:00"), last(None)._replace(t="8 09:00:00")])
    for word in ("冲正后重付", "冲正后重汇"):
        yield Case(f"{word}: paid once more", "count", frame(paid("货款", n, 700), back(word, n, 400, way="出"), run=True, end=391))
    for word in ("退汇", "退款", "退货款"):
        yield Case(f"{word}: is no reversal", "count", frame(paid("货款", n, 700), back(word, "K2024#08", 1000), run=True, end=991))
    yield Case("冲正: the text names the number", "leave", frame(paid("货款", n), between, back("冲正 原交易流水号：" + n, "K2024#08")))
    yield Case("冲正: the text names a number the case does not hold", "ask", frame(paid("货款", n), between, back("冲正 原交易流水号：K2024#55", "K2024#08")))
    for balance in (0, 5990):
        yield Case(f"冲账: both print {balance}", "ask", frame(paid("货款", "", balance), back("冲账", "", balance)))
        yield Case(f"冲正: both print {balance}, one number", "leave", frame(paid("货款", n, balance), back("冲正", n, balance)))


def alike():
    """Payment and reversal printed alike, 0.00 or nothing for a balance: the next balance decides, then the number, then a question."""
    label = "交易对手:某某超市，"
    for word in (label + "网上购物订单 冲正", label + "冲销 货款", label + "冲销 第三季度货单", "冲销 网银转帐", "冲销 第三季度货单", "冲正", "撤销/退款"):
        for name, number in (("one number", "S202503#01"), ("two numbers", "S202503#02")):
            for after, expect in ((900, "leave"), (800, "out"), (850, "ask"), (777, "either")):
                for form in ("0.00", "blank", "reversal first"):
                    if form != "0.00" and after in (850, 777):
                        continue
                    blank = None if form == "blank" else 0
                    one = Row("2 10:00:01", 50, "出", blank, label + "货款", "S202503#01")
                    two = Row("2 10:00:20", 50, "出", blank, word, number, P, 1)
                    both = [two._replace(t="2 10:00:01", file=0), one._replace(file=1)] if form == "reversal first" else [one, two]
                    yield Case(f"{word}: {name}, {form}, then {after}", expect, [
                        opening(True), *both, Row("3 09:00:00", 100, "出", after, "房租", "", Q, 1), Row("4 09:00:00", 10, "出", after - 10, "水费", "", Q, 1)])


def ends():
    """Tables that write payer and payee beside the own account; a reversal is a minus or has its ends turned."""
    between = Row(BETWEEN, 40, "出", 660, "转账", "", P)
    minus = dict(way="出", amount=-300)
    yield Case("a minus, balances", "leave", frame(paid("转账", "", 700), back("冲正", "", 1000, **minus), run=True, end=991))
    yield Case("a minus, balances, a payment between", "leave", frame(paid("转账", "", 700), between, back("冲正", "", 960, **minus), run=True, end=951))
    yield Case("a minus, the balance fell again", "out", frame(paid("转账", "", 700), back("冲正", "", 400, **minus), run=True, end=391))
    yield Case("a minus, the balance fell again after a payment", "out", frame(paid("转账", "", 700), between, back("冲正", "", 360, **minus), run=True, end=351))
    blank = between._replace(balance=None)
    yield Case("a minus, two equal payments", "ask", frame(paid("转账"), paid("转账", t="2 10:02:00"), back("冲正", **minus)))
    yield Case("a minus, an equal payment in the second file", "ask", frame(paid("转账"), back("冲正", file=0, **minus), paid("转账", t="2 10:08:00", file=1)))
    yield Case("a minus a day later", "either", frame(paid("转账"), blank, back("冲正", t="3 10:05:00", **minus)))
    yield Case("a minus for another purpose", "ask", frame(paid("货款"), blank, back("冲正-酒店房费", **minus)))
    yield Case("a minus with another number", "ask", frame(paid("转账", "K2024#07"), blank, back("冲正", "K2024#08", **minus)))
    yield Case("a minus with the number", "leave", frame(paid("转账", "K2024#07"), blank, back("冲正", "K2024#07", **minus)))
    yield Case("ends turned, one number", "leave", frame(paid("转账", "K2024#07"), blank, back("冲正", "K2024#07")))
    yield Case("ends turned, one number, balances", "leave", frame(paid("转账", "K2024#07", 700), between, back("冲正", "K2024#07", 960), run=True, end=951))
    yield Case("ends turned, no proof", "either", frame(paid("转账"), blank, back("冲正")))
    yield Case("ends turned, one number on a third payment", "either", frame(paid("转账", "K2024#07"), blank, back("冲正", "K2024#07"),
                                                                               Row("3 11:00:00", 300, "出", None, "转账", "K2024#07", P, 1)))
    yield Case("ends turned, 退款", "count", frame(paid("转账", "K2024#07"), blank, back("退款", "K2024#08")))


def status():
    """A payment that failed was none: its reversal takes back no other."""
    n = "K2024#07"
    for word in ("冲正", "冲销货款"):
        yield Case(f"{word} of a payment that failed, an equal one went through", "remains", frame(
            paid("货款", n, status="失败"), paid("货款", "K2024#08", t="2 10:02:00"), back(word, n)))
        yield Case(f"{word} of a payment that went through", "leave", frame(paid("货款", n), Row(BETWEEN, 40, "出", None, "", "", Q), back(word, n)))


def books():
    """The pair in the books of both parties (one file each), and the number on a payment of an account that has no part in it."""
    for i, word in enumerate(("冲正", "冲销货款", "冲账"), 1):
        n, far = f"K2024{i}#07", f"62220000000000009{i:02d}"
        ours = frame(paid("货款", n, peer=far), Row(BETWEEN, 40, "出", None, "", "", Q), back(word, n, peer=far, file=0))
        yield Case(f"{word}: our book", "leave", ours, far)
        yield Case(f"{word}: the other party's book", "leave", [Row("2 10:00:00", 300, "进", None, "货款", n, "@", 1), Row("2 10:02:00", 41, "出", None, "", "", Q, 1),
                   Row("2 10:05:00", 300, "出", None, word, n, "@", 1), last(None)], far, far)
        # One number for both cases: "#" would give each case a number of its own.
        n, weak = f"K2025{i}900107", "either" if word == "冲正" else "ask"
        yield Case(f"{word}: the number also on a stranger's payment", weak, frame(
            paid("货款", n), Row(BETWEEN, 40, "出", None, "", "", Q), back(word, n, file=0)), "stranger")
        yield Case(f"{word}: that stranger", "count", [Row("4 10:00:00", 55, "出", None, "货款", n, P, 1), Row("5 10:00:00", 56, "出", None, "", "", Q, 1)], "stranger", "62220000000000008%02d" % i)


GROUPS = {"words": words, "proof": proof, "alike": alike, "ends": ends, "status": status, "books": books}
ONE_SIDE = "本方账号,对方账号,对方户名,交易时间,交易金额,收付标志,余额,交易币种,交易类型,摘要,交易流水号"
TWO_ENDS = "交易时间,付款方账号,收款方账号,交易金额,交易币种,交易流水号,摘要,本方账号,余额"


def _line(group, place, own, row, mate):
    amount = row.amount if row.amount % 50 or group == "alike" else row.amount + (place % 40 + 1) * (1 if row.amount > 0 else -1) * (abs(row.amount) == 300)
    # The balances of a case follow its own amount.
    shift = place % 40 + 1
    balance = row.balance
    if balance is not None and group != "alike" and abs(row.amount) == 300 or row.balance in (660, 360, 951, 351, 391, 400):
        balance = {700: 700 - shift, 400: 400 - 2 * shift, 660: 660 - shift, 360: 360 - 2 * shift, 391: 391 - 2 * shift, 351: 351 - 2 * shift, 1300: 1300 + shift}.get(balance, balance)
    balance = "" if balance is None else f"{balance}.00"
    number, peer = row.number.replace("#", f"{1000 + place}").replace("~", f"{place % 90 + 10}"), mate if row.peer == "@" else row.peer
    day = f"2024-03-0{row.t}"
    if group == "ends":
        ends = (own, peer) if row.way == "出" else (peer, own)
        return ",".join([day, *ends, f"{amount}.00", "CNY", number, row.text, own, balance]), amount
    cells = [own, peer, NAMES.get(peer, "虚构乙"), day, f"{amount}.00", row.way, balance, "CNY", "转账", row.text.replace("#", f"{1000 + place}"), number]
    return ",".join(cells + [row.status] * (group == "status")), amount


def _files(cases, group, arrangement):
    """The files of one way to hand the rows in, and of every row the case it belongs to."""
    header = TWO_ENDS if group == "ends" else ONE_SIDE + ",交易状态" * (group == "status")
    parts = {"one": ["all"], "two files": [0, 1], "two files, second first": [1, 0], "all, then the second part": ["all", 1],
             "the first part, then all": [0, "all"]}[arrangement]
    for part in parts:
        lines, owners = [header], {}
        for place, case, own, mate in cases:
            for row in case.rows:
                if part == "all" or row.file == part:
                    lines.append(_line(group, place, own, row, mate)[0])
                    owners[len(lines)] = place, row.t
        yield ("\n".join(lines) + "\n").encode(), owners


def _judge(case, got, held, asked, copies, times, out):
    rows = sum(row.status == "成功" for row in case.rows)
    gone = [row for row in case.rows if row.status == "成功" and f"2024-03-0{row.t}" not in times]
    seen = f"{got} of {rows} count" + f", {held} wait for an answer" * bool(held) + (", asked" if asked else ", NOT asked") + ", copies open" * copies
    asked = asked or held > 0
    full, without = got == rows or got + held == rows, (
        got == rows - 2 == rows - len(gone) and {abs(row.amount) for row in gone} <= {300, 50})
    if got > rows:
        return ("ASKS" if copies or asked else "WRONG"), seen
    if got == rows - 1 and not held and asked and case.expect != "remains":
        return "HALF", seen
    good = {"leave": without, "ask": full and asked, "either": without or full and asked, "count": full, "asked": asked,
            "out": full and (asked or out == sum(row.way == "出" and row.status == "成功" for row in case.rows)),
            "remains": full or got + 1 == rows and [row.text for row in gone] != ["货款"]}[case.expect]
    if good:
        return None, seen
    return ("ASKS" if case.expect == "leave" and full and asked else "WRONG"), seen


def _commit(client, case_id, view):
    body = {"mode": view["mode"], "mapping": view["mapping"], "mark_accounts": []}
    if ready := view.get("ready_evidence") or view.get("layout_review"):
        body["ready_revision"] = ready["revision"]
    address = f"/api/v1/cases/{case_id}/imports/{view['import_id']}"
    client.post(address + "/commit", json=body).raise_for_status()
    until = time.monotonic() + 900
    while (job := client.get(address).json())["stage"] not in ("done", "error"):
        assert time.monotonic() < until, "the import did not finish in 15 minutes"
        time.sleep(0.2)
    assert job["stage"] == "done", job


def _run(client, make_case, group, cases, arrangement):
    case_id, known, lines = make_case(f"{group} {next(COUNT)}"), set(), {}
    for data, owners in _files(cases, group, arrangement):
        _commit(client, case_id, preview(client, case_id, data))
        for source in {r["source_id"] for r in db.q_raw("select distinct source_id from import_records where case_id=?", [case_id])} - known:
            known.add(source)
            lines |= {(source, line): place for line, place in owners.items()}
    from app import account_identity
    account_identity.ensure_all()
    assert account_identity.wait_idle(300)
    left = db.q_raw("select id,self_account own,payer_account=self_account out,cast(trade_time as varchar) time from effective_flows where case_id=?", [case_id])
    kept = {r["flow_id"]: r["kept_id"] for r in db.q_raw("select flow_id,kept_id from fact_fold_members where case_id=?", [case_id])}
    questions = source_ledger.open_questions(case_id)
    asked = {int(q["flow_id"]) for q in questions if q["flow_id"]}
    pending = set()
    for pair in db.q_raw("select left_id,right_id from same_side_group_pairs where case_id=? and judged is null", [case_id]):
        pending |= set(pair.values())
    pending |= {row["flow_id"] for row in db.q_raw("""select m.flow_id from mirror_groups g join mirror_group_members m
        on m.case_id=g.case_id and m.group_key=g.group_key where g.case_id=? and g.verdict is null""", [case_id])}
    waiting = {}
    for r in db.q_raw("select source_id,source_row,disposition from import_records where case_id=?", [case_id]):
        place = lines.get((r["source_id"], int(r["source_row"])))
        if r["disposition"] == "unresolved" and place is not None:
            waiting.setdefault(place[0], set()).add("2024-03-0" + place[1])
    found = {}
    for place, case, own, _ in cases:
        ids = {r["id"] for r in left if r["own"] == own}
        times = {r["time"][:19] for r in left if r["own"] == own}
        # Only what is asked of the payment and its reversal, not of the rows about them.
        apart = {"2024-03-0" + row.t for row in case.rows if row.text in ("工资", "", "房租", "水费")}
        about = {r["id"] for r in left if r["own"] == own and r["time"][:19] not in apart}
        found[place] = _judge(case, len({kept.get(i, i) for i in ids}), len(waiting.get(place, set()) - times), bool(about & asked),
                             bool(about & pending), times, sum(r["out"] for r in left if r["own"] == own and kept.get(r["id"], r["id"]) == r["id"]))
    return found


@pytest.mark.parametrize("group", GROUPS)
def test_every_reversal_follows_the_ruling(client, make_case, group):
    cases = []
    for place, case in enumerate(GROUPS[group](), 1):
        own = case.own or f"11000000000000{place:05d}"
        cases.append((place, case, own, f"11000000000000{place - 1:05d}"))
    if only := os.environ.get("ONLY"):
        cases = [one for one in cases if only in one[1].name]
    if not cases:
        pytest.skip("no case of this name")
    batches = [[one] for one in cases] if os.environ.get("SINGLE") else [cases]
    wrong, tally = [], {}
    for arrangement in ("one", "two files", "two files, second first", "all, then the second part", "the first part, then all"):
        for batch in batches:
            for place, (verdict, seen) in _run(client, make_case, group, batch, arrangement).items():
                if verdict:
                    tally.setdefault((place, verdict, seen), []).append(arrangement)
    names = {place: case for place, case, *_ in cases}
    for (place, verdict, seen), where in sorted(tally.items(), key=lambda item: (("WRONG", "HALF", "ASKS").index(item[0][1]), item[0][0])):
        line = f"{verdict:5} {group} | {names[place].name} | expected: {names[place].expect} | {seen} | in: {'; '.join(where) if len(where) < 5 else 'every arrangement'}"
        print("\n" + line, end="")
        wrong += [line] * (verdict == "WRONG")
    print(f"\n{group}: {len(cases)} cases in 5 arrangements, {len(wrong)} wrong, {sum(v == 'HALF' for _, v, _ in tally)} half, {sum(v == 'ASKS' for _, v, _ in tally)} ask where the pair could leave")
    assert not wrong
