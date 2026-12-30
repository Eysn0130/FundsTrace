"""A time without an offset is China's; one with an offset is read into it, so that both print one payment (ruling of
2026-12-30). Synthetic files only."""
from datetime import datetime, timedelta
from decimal import Decimal

import pytest

from app import account_identity, db, table_structure_reading
from app.services import upgrade_reread
from test_mirror_pending_groups import export_import
from test_near_times import account, brought, counted

HEAD = "本方账号,本方户名,交易时间,支出金额,收入金额,账户余额,对方户名,对方账号,摘要"
PLAIN = "%Y-%m-%d %H:%M:%S"
DAY = datetime(2025, 3, 1, 1, 30, 5)
# How the second file writes the times of the first, and by how many hours its clock is another.
SAME = {"+08:00": (PLAIN + "+08:00", 0), "a blank before it": (PLAIN + " +08:00", 0), "+08": (PLAIN + "+08", 0),
        "a day with /": ("%Y/%m/%d %H:%M:%S+08:00", 0), "+0800": ("%Y-%m-%dT%H:%M:%S+0800", 0),
        "Z": ("%Y-%m-%dT%H:%M:%SZ", -8), "a blank before Z": (PLAIN + " Z", -8), "-05:00": (PLAIN + "-05:00", -13)}
# The clock of the first file beside an offset that is not China's.
LABELLED = {"Z": ("%Y-%m-%dT%H:%M:%SZ", 0), "+00:00": (PLAIN + "+00:00", 0), "-05:00": (PLAIN + "-05:00", 0)}
ROWS = 6


def _text(own, form, shift, balances, index):
    held, lines = Decimal(50000) + 100 * index, [HEAD]
    for place in range(ROWS):
        moved = Decimal(f"{100 + 7 * place + 100 * index}.{13 + place}") * (1 if place % 3 == 2 else -1)
        held += moved
        at = DAY + timedelta(days=place, hours=4 * place + shift)
        lines.append(",".join([own, "虚构甲", at.strftime(form), "" if moved > 0 else f"{-moved}", f"{moved}" if moved > 0 else "",
                               str(held) if balances else "", f"虚构乙{place}", f"600099000000000{place:02d}", "转账"]))
    return "\n".join(lines) + "\n"


def _files(forms):
    """``({(form, balances): account}, the file without offsets, the one with them)``."""
    owns = {(name, balances): account(index) for index, (name, balances) in enumerate((name, balances) for name in forms for balances in (True, False))}
    return owns, *({own: _text(own, *(forms[name] if zoned else (PLAIN, 0)), balances, index)
                    for index, ((name, balances), own) in enumerate(owns.items())} for zoned in (False, True))


def _state(case, owns):
    found = counted(case)
    return {place: found[own] for place, own in owns.items()}


@pytest.mark.parametrize("order", [1, -1], ids=["offsets later", "offsets first"])
@pytest.mark.parametrize("forms", [SAME, LABELLED], ids=["one moment", "local time under another offset"])
def test_a_payment_counts_once_beside_its_time_with_an_offset(client, database, make_case, forms, order):
    case, (owns, plain, zoned) = make_case("offsets"), _files(forms)
    brought(client, case, *(plain, zoned)[::order])
    # Only the balance proves that an offset beside local time is wrong; without one both count, and are asked.
    expected = {(name, balances): (ROWS, 0) if forms is SAME or balances else (2 * ROWS, ROWS) for name, balances in owns}
    assert _state(case, owns) == expected

    _, reopened = export_import(client, case)
    account_identity.ensure_all()
    assert account_identity.wait_idle(120) and _state(reopened, owns) == expected
    with db._lock:
        db._con.close()
        db._con = None
    account_identity.ensure_all()
    assert account_identity.wait_idle(120) and _state(case, owns) == expected


def test_the_original_text_and_its_offset_stay_beside_the_time(client, make_case):
    case, own = make_case("texts"), account(1)
    brought(client, case, {own: _text(own, "%Y-%m-%dT%H:%M:%SZ", -8, True, 1)})
    for held in (case, export_import(client, case)[1]):
        rows = sorted(client.get(f"/api/v1/cases/{held}/flows").json()["items"], key=lambda row: row["trade_time_wall"])
        first = rows[0]
        assert (first["trade_time"], first["trade_time_offset"], first["trade_time_wall"], first["trade_time_utc"]) == (
            "2025-02-28T17:30:05Z", "Z", "2025-03-01 01:30:05", None)
        day = client.get("/api/flows", params={"case_id": held, "tfrom": "2025-03-01", "tto": "2025-03-01"}).json()
        at = client.get("/api/flows", params={"case_id": held, "tfrom": "2025-02-28T17:30:05Z", "tto": "2025-03-01T01:30:05+08:00"}).json()
        assert [str(row["id"]) for row in day["rows"]] == [str(row["id"]) for row in at["rows"]] == [first["id"]]


def test_a_payment_of_the_very_moment_comes_before_one_of_the_written_clock(client, make_case):
    """The file without offsets holds two equal payments eight hours apart; 10:00Z is the later one, not the earlier."""
    case, own = make_case("two"), account(1)
    line = lambda at, held: f"{own},虚构甲,{at},50.00,,{held},虚构乙,60009900000000001,转账\n"
    brought(client, case, {own: HEAD + "\n" + line("2025-03-01 10:00:00", "950.00") + line("2025-03-01 18:00:00", "900.00")},
            {own: HEAD + "\n" + line("2025-03-01T10:00:00Z", "900.00")})
    assert counted(case) == {own: (2, 0)}


@pytest.mark.parametrize("at", ["2025-03-01 10:00:07", "2025-03-01T02:00:07Z", "2025-03-01 10:00:07 +08:00"], ids=["neither", "Z", "+08:00"])
def test_the_two_books_of_a_transfer_meet_beside_an_offset(client, make_case, at):
    case, one, other = make_case("transfer"), account(1), account(2)
    line = lambda own, name, peer, called, at, out, into, held: f"{own},{name},{at},{out},{into},{held},{called},{peer},转账\n"
    brought(client, case, {one: HEAD + "\n" + line(one, "虚构甲", other, "虚构乙", at, "50.00", "", "950.00")},
            {other: HEAD + "\n" + line(other, "虚构乙", one, "虚构甲", "2025-03-01 10:00:07", "", "50.00", "70.00")})
    # The rows are compared as the two books of one transfer, whatever the receipt of one row each proves.
    assert db.q_raw("select count(*) n from mirror_group_members where case_id=?", [case]) == [{"n": 2}]


def test_an_existing_case_is_read_again_and_counts_once(client, make_case, monkeypatch):
    """Two clocks kept both prints of every payment, without a question."""
    case, (owns, plain, zoned) = make_case("earlier"), _files({name: SAME[name] for name in ("+08:00", "Z")})
    with monkeypatch.context() as earlier:
        earlier.setattr(table_structure_reading, "one_clock", lambda: False)
        earlier.setattr(table_structure_reading, "POLICY", "table-structure-reading-v25")
        brought(client, case, plain, zoned)
    assert set(_state(case, owns).values()) == {(2 * ROWS, 0)}
    db.x("update case_rereads set generation=1 where case_id=?", [case])
    assert upgrade_reread.run_pending()["reread"] == 1
    account_identity.ensure_all()
    assert account_identity.wait_idle(120)
    assert set(_state(case, owns).values()) == {(ROWS, 0)}
    assert upgrade_reread.status(case)["summary"]["verdicts_to_confirm"] == 0
