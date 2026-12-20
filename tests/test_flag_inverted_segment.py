"""amount-sign-reading-v18: a flag column the balance chain contradicts at every
closing step of one own account and currency (advisor ruling 2026-12-17).
Synthetic data only."""
from decimal import Decimal
import json

import pytest

from app import table_amount_sign
from test_automatic_table_import import preview
from test_folder_evidence import complete
from test_signed_amount_direction import _observations, _records

HEADING = "交易时间,交易金额,借贷标志,交易余额,本方账号,交易对方账号\n"
AMOUNTS = ("100.25", "22.50", "3.00", "48.10", "7.77", "250.00", "19.99", "61.30")


def rows(account, count=24, *, inverted=True, start="1000.00", hour=10, agree_at=None, blank_at=None, minutes=None):
    """Rows whose balance moves as `actual`; the flag states it, or (inverted) the other side."""
    lines, balance = [], Decimal(start)
    for n in range(count):
        amount = Decimal(AMOUNTS[n % len(AMOUNTS)])
        actual = "in" if n % 3 != 2 else "out"
        balance += amount if actual == "in" else -amount
        flagged = actual if not inverted or n == agree_at else ("out" if actual == "in" else "in")
        minute = (minutes or (lambda k: k))(n)
        cell = "" if n == blank_at else str(balance)
        lines.append(f"2026-01-01 {hour:02d}:{minute:02d}:00,{amount},{'进' if flagged == 'in' else '出'},{cell},{account},SYN-PEER{n % 4}")
    return lines


def book(*parts):
    return (HEADING + "\n".join(line for part in parts for line in part) + "\n").encode()


def directions(client, case, account):
    items = client.get(f"/api/v1/cases/{case}/flows?granularity=observations&page_size=200").raise_for_status().json()["items"]
    return sorted((row["trade_time"], "out" if row["payer_account"] == account else "in") for row in items
                  if account in (row["payer_account"], row["payee_account"]))


def imported(client, name, content):
    case = client.post("/api/v1/cases", json={"name": name}).json()["id"]
    view = preview(client, case, content)
    job = complete(client, case, view, ready=True)
    return case, view, job


def actual_directions(count=24):
    return ["in" if n % 3 != 2 else "out" for n in range(count)]


def test_a_segment_contradicted_at_every_step_reads_by_the_chain(client):
    case, view, job = imported(client, "inverted", book(rows("SYN-B")))
    assert job["result"]["readings"]["amount_sign"] == table_amount_sign.READING == "amount-sign-reading-v18"
    # The first row has no earlier balance: it waits, the rest read by the chain.
    found = [direction for _, direction in directions(client, case, "SYN-B")]
    assert found == actual_directions()[1:]
    assert view["table_summary"]["reason_counts"].get(table_amount_sign.FLAG_INVERTED) == 1


def test_one_agreeing_step_keeps_every_flag_as_written(client):
    case, _, _ = imported(client, "one agrees", book(rows("SYN-B", agree_at=7)))
    found = [direction for _, direction in directions(client, case, "SYN-B")]
    expected = [actual if n == 7 else ("out" if actual == "in" else "in") for n, actual in enumerate(actual_directions())]
    assert found == expected


def test_too_few_steps_keep_the_flags(client):
    case, _, _ = imported(client, "short", book(rows("SYN-B", count=12)))
    found = [direction for _, direction in directions(client, case, "SYN-B")]
    assert found == ["out" if actual == "in" else "in" for actual in actual_directions(12)]


def test_an_unclosed_row_in_an_inverted_segment_waits(client):
    content = book(rows("SYN-B", count=30, blank_at=15))
    case, view, job = imported(client, "unclosed", content)
    summary = view["table_summary"]
    # Physical rows: first, missing closing balance and missing opening balance.
    held = {2, 17, 18}
    assert summary["unresolved"] == summary["reason_counts"][table_amount_sign.FLAG_INVERTED] == len(held)
    assert job["result"]["ok"] == 27
    records = _records(client, case, view)
    assert set(records) == set(range(2, 32))
    flows = {flow["id"]: flow for flow in _observations(client, case)}
    assert len(flows) == 27
    for n, actual in enumerate(actual_directions(30)):
        record = records[n + 2]
        if n + 2 in held:
            assert (record["disposition"], record["reason_code"], record["flow_id"]) == (
                "unresolved", table_amount_sign.FLAG_INVERTED, None)
            question = json.loads(record["details"][table_amount_sign.QUESTION])
            assert question["candidates"] == ["in", "out"] and question["reason"] == table_amount_sign.FLAG_INVERTED_REASON
        else:
            assert record["details"]["direction_basis"] == "source_running_balance"
            flow = flows[record["flow_id"]]
            own, peer = "SYN-B", f"SYN-PEER{n % 4}"
            assert (flow["payer_account"], flow["payee_account"]) == ((peer, own) if actual == "in" else (own, peer))
            assert flow["amount"] == AMOUNTS[n % len(AMOUNTS)]
    assert client.get(f"/api/v1/cases/{case}/sources/{view['import_id']}/file").content == content


@pytest.mark.parametrize("cancel", [False, True])
def test_a_gap_never_makes_an_agreeing_or_closing_step(client, cancel):
    lines = rows("SYN-B", count=21)  # exactly 20 independently closed steps
    balance = Decimal(lines[-1].split(",")[3])
    if cancel:
        # Two missing balances cancel out. The apparent +3.00 over the gap
        # does not prove the last step even though it fits the inversion.
        lines += ["2026-01-01 10:21:00,22.50,出,,SYN-B,SYN-X",
                  "2026-01-01 10:22:00,22.50,进,,SYN-B,SYN-Y",
                  f"2026-01-01 10:23:00,3.00,出,{balance + 3},SYN-B,SYN-Z"]
    else:
        # +45.00 then -22.50 appears to agree with the last flag (+22.50)
        # only if the row without a balance disappears from the chain.
        lines += ["2026-01-01 10:21:00,45.00,出,,SYN-B,SYN-X",
                  f"2026-01-01 10:22:00,22.50,进,{balance + Decimal('22.50')},SYN-B,SYN-Y"]
    case, view, job = imported(client, "false step", book(lines))
    assert job["result"]["ok"] == 20
    assert [d for _, d in directions(client, case, "SYN-B")] == actual_directions(21)[1:]
    records = _records(client, case, view)
    assert {row for row, item in records.items() if item["reason_code"] == table_amount_sign.FLAG_INVERTED} == (
        {2, 23, 24, 25} if cancel else {2, 23, 24})


def test_an_account_read_as_written_beside_an_inverted_one_is_untouched(client):
    content = book(rows("SYN-A", inverted=False, hour=8), rows("SYN-B", hour=10))
    case, _, _ = imported(client, "two accounts", content)
    assert [d for _, d in directions(client, case, "SYN-A")] == actual_directions()
    assert [d for _, d in directions(client, case, "SYN-B")] == actual_directions()[1:]


def test_times_that_run_back_keep_the_flags(client):
    # The balances close in the physical order, but the clock runs backwards in the middle.
    content = book(rows("SYN-B", minutes=lambda n: n if n < 12 else 40 - n))
    case, _, _ = imported(client, "clock back", content)
    found = [direction for _, direction in directions(client, case, "SYN-B")]
    assert len(found) == 24 and found != actual_directions()


def swapped_tie(lines, at):
    """Rows `at` and `at + 1` written at one instant, in the physical order opposite to their posting."""
    first, second = lines[at].split(","), lines[at + 1].split(",")
    second[0] = first[0]
    lines[at], lines[at + 1] = ",".join(second), ",".join(first)
    return lines


def test_rows_of_one_instant_written_out_of_order_never_make_a_segment_inverted(client):
    # The flags agree with the balances; one pair of simultaneous rows is written in the other order.
    case, view, _ = imported(client, "tie normal", book(swapped_tie(rows("SYN-B", inverted=False), 10)))
    assert [d for _, d in directions(client, case, "SYN-B")] == actual_directions()
    assert table_amount_sign.FLAG_INVERTED not in view["table_summary"]["reason_counts"]


def test_a_step_between_rows_of_one_instant_neither_agrees_nor_contradicts():
    from app.table_amount_sign import DECIDED, flag_inverted_segments

    def fact(row, minute, amount, balance, flag):
        return {"path": "t.csv", "row": row, "status": DECIDED, "flag": flag, "direction": flag, "column": None,
                "own": "SYN-B", "currency": "CNY", "time": f"2026-01-01T10:{minute:02d}:00", "balance": balance,
                "chain_balance": True, "amount": amount}

    # 21 inverted closing steps, then two rows at one instant whose physical
    # order would make a step that agrees with its flag: it is not counted.
    facts, balance = [], Decimal("1000.00")
    for n in range(22):
        amount = Decimal(AMOUNTS[n % len(AMOUNTS)])
        actual = "in" if n % 3 != 2 else "out"
        balance += amount if actual == "in" else -amount
        facts.append(fact(n + 2, n, str(amount), str(balance), "out" if actual == "in" else "in"))
    facts.append(fact(30, 40, "5.00", str(balance + 10), "in"))  # closes from no earlier row
    facts.append(fact(31, 40, "5.00", str(balance + 15), "in"))  # +5 from row 30: it would agree
    inverted = flag_inverted_segments(facts)
    assert inverted and inverted["t.csv", 31] is None


def test_no_step_into_or_out_of_an_instant_counts_even_where_amounts_happen_to_close():
    from app.table_amount_sign import DECIDED, flag_inverted_segments

    def fact(row, minute, amount, balance, flag):
        return {"path": "t.csv", "row": row, "status": DECIDED, "flag": flag, "direction": flag, "column": None,
                "own": "SYN-B", "currency": "CNY", "time": f"2026-01-01T10:{minute:02d}:00", "balance": balance,
                "chain_balance": True, "amount": amount}

    facts, balance = [], Decimal("1000.00")
    for n in range(22):
        amount = Decimal(AMOUNTS[n % len(AMOUNTS)])
        actual = "in" if n % 3 != 2 else "out"
        balance += amount if actual == "in" else -amount
        facts.append(fact(n + 2, n, str(amount), str(balance), "out" if actual == "in" else "in"))
    # Two rows of one instant (10.00 and 20.00): in physical order the step into
    # the first falsely closes (+10.00) against its flag, and the step out of
    # the second (to a later 20.00 row) falsely closes too.
    facts.append(fact(40, 40, "10.00", str(balance + 10), "out"))
    facts.append(fact(41, 40, "20.00", str(balance + 30), "out"))
    facts.append(fact(42, 50, "20.00", str(balance + 50), "out"))
    inverted = flag_inverted_segments(facts)
    assert inverted["t.csv", 40] is None and inverted["t.csv", 41] is None
    # The row after the instant does not close from it either.
    assert inverted["t.csv", 42] is None


def _stream(count=22):
    """Hand-checked flag-only facts, in their own account and currency."""
    balance = Decimal("1000")
    facts = []
    for n, side in enumerate(actual_directions(count)):
        amount = Decimal(AMOUNTS[n % len(AMOUNTS)])
        balance += amount if side == "in" else -amount
        flag = "out" if side == "in" else "in"
        facts.append(dict(path="sheet", row=n+2, status=table_amount_sign.DECIDED,
                          flag=flag, direction=flag, column=None, own="SYN-B",
                          currency="CNY", time=f"2026-01-01 10:{n:02d}:00", balance=str(balance),
                          chain_balance=True, amount=str(amount)))
    return facts


@pytest.mark.parametrize("barrier", [dict(balance=None), dict(held=True), dict(code="1"),
                                     dict(status="other"), dict(reversal=True),
                                     dict(status_unknown=True), dict(column="income")])
def test_a_row_not_available_to_the_flag_rule_keeps_its_place(barrier):
    facts = _stream(21)
    balance = Decimal(facts[-1]["balance"])
    for n, delta in enumerate((10, -10, 3)):
        balance += delta
        flag = "out" if delta > 0 else "in"
        facts.append(dict(facts[0], row=23+n, time=f"2026-01-01 10:{21+n}:00",
                          flag=flag, direction=flag, amount=str(abs(delta)), balance=str(balance)))
    for fact in facts[-3:-1]:
        fact.update(barrier)
    result = table_amount_sign.flag_inverted_segments(facts)
    assert result["sheet", 3] == "in"
    assert result["sheet", 25] is None  # Two balancing movements cannot vanish.


@pytest.mark.parametrize("change", [dict(currency="USD"), dict(own="SYN-C"), dict(card="SYN-CARD")])
def test_different_books_do_not_share_an_inversion_threshold(change):
    facts = _stream(21)
    for fact in facts[12:]:
        fact.update(change)
    assert not table_amount_sign.flag_inverted_segments(facts)


def test_upgrade_keeps_the_old_receipt_and_reverts_flag_only_postings(client, database, monkeypatch):
    """Simulate a source from before flag inversion, then run P5 on its retained bytes."""
    from app.services import upgrade_reread
    from test_upgrade_reread import facts, status

    original = book(rows("SYN-B", count=30, blank_at=15))
    with monkeypatch.context() as prior:
        prior.setattr(upgrade_reread, "REREAD_GENERATION", 25)
        prior.setattr(table_amount_sign, "flag_inverted_segments", lambda *args: {})
        prior.setattr(table_amount_sign, "READING", "amount-sign-reading-v3")
        cid, view, job = imported(client, "before inversion", original)
    assert job["result"]["ok"] == 30
    assert job["result"]["readings"]["amount_sign"] == "amount-sign-reading-v3"
    before = facts(database, cid)
    base = f"/api/v1/cases/{cid}"
    task = base + f"/imports/{view['import_id']}"
    assert upgrade_reread.run_pending() == {"reread": 1, "skipped": 0}
    assert status(client, cid)["revert_available"] is True
    assert [d for _, d in directions(client, cid, "SYN-B")] == [
        side for n, side in enumerate(actual_directions(30)) if n not in {0, 15, 16}]
    assert client.get(task).raise_for_status().json()["result"] == job["result"]
    assert client.get(base + f"/sources/{view['import_id']}/file").content == original
    from test_upgrade_reread import revert_current
    assert revert_current(client, cid).raise_for_status().json()["state"] == "reverted"
    assert facts(database, cid) == before
    assert upgrade_reread.run_pending() == {"reread": 0, "skipped": 0}
    client.delete(f"/api/batches/{job['result']['batch_id']}", params={"case_id": cid}).raise_for_status()
    assert not _observations(client, cid)
