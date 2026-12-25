"""A small replacement in a case with wide retained facts must not hash every memo."""

import pytest

from app.services import upgrade_reread
from test_upgrade_reread import HEADER, ROWS, load


def test_capture_keeps_all_support_but_limits_flow_facts_to_the_selected_sources(
        client, database, make_case, monkeypatch, former_amount_sign_reading):
    cid = make_case("SYN reading a subset of a wide case")
    source = load(client, cid, HEADER + ROWS, mark_accounts=[])
    # These postings are in this very case, but not in the replacement.
    # Materializing every text column for these would exceed the buffer cap.
    database.x("""insert into flows (case_id, payer_account, payee_account, amount, summary)
               select ?, 'SYN-X', 'SYN-Y', 8.55, repeat(md5(i::varchar), 80)
               from range(40000) t(i)""", [cid])
    database.con().execute("checkpoint")
    before = database._current_limit(database.con())
    monkeypatch.setattr(upgrade_reread, "_DIFF_ROWS", 1)
    try:
        database._set_memory_limit(database.con(), 64 * 1024**2)
        with upgrade_reread._rolled_back_cleanly(), database.import_transaction(single_thread=True):
            upgrade_reread._hold(cid, {source: source})
            upgrade_reread._follow(cid)
            for side in ("before", "after"):
                assert database.q_raw(f"select count(*) n from reread_{side}") == [{"n": 3}]
            for side in ("bflows", "aflows"):
                assert database.q_raw(f"select count(*) n from reread_{side} where counted") == [{"n": 2}]
            assert not upgrade_reread._changed(upgrade_reread._diff())
            upgrade_reread._release()
    finally:
        database._set_memory_limit(database.con(), before)


# {original row: the equal payments it stands on} before and after a re-read, and what the case gained and lost.
STOOD = {
    "two payments of one row become one": ({1: [1], 2: [1, 2]}, {1: [8], 2: [8]}, 0, 1),
    "one payment of a row printed twice": ({1: [1], 2: [2]}, {1: [8], 2: [8]}, 0, 1),
    "one payment becomes two": ({1: [1], 2: [1]}, {1: [8], 2: [9]}, 1, 0),
    "one of two rows leaves the same payment": ({1: [1], 2: [1]}, {1: [8]}, 0, 0),
    "a row joins the same payment": ({1: [1]}, {1: [8], 2: [8]}, 0, 0),
    "one lost, and a row joins another": ({1: [1, 2], 2: [3]}, {1: [8], 2: [9], 3: [9]}, 0, 1),
    "a payment of its own is gone": ({1: [1], 2: [2]}, {1: [8]}, 0, 1),
    "a payment of its own is new": ({1: [1]}, {1: [8], 2: [9]}, 1, 0),
}


@pytest.mark.parametrize("before,after,added,removed", STOOD.values(), ids=STOOD)
def test_the_reread_tells_each_payment_gained_or_lost_once(
        client, database, make_case, former_amount_sign_reading, before, after, added, removed):
    cid = make_case("SYN payments counted once")
    source = load(client, cid, HEADER + ROWS, mark_accounts=[])
    with upgrade_reread._rolled_back_cleanly(), database.import_transaction(single_thread=True):
        upgrade_reread._hold(cid, {source: source})
        upgrade_reread._follow(cid)
        database.x("create temp table one_flow as select * from reread_bflows where counted order by flow_id limit 1")
        amount = database.q_raw("select amount from one_flow")[0]["amount"]
        for side, rows in (("bflows", before), ("aflows", after)):
            # No flow of the case: one that another original still supports stays counted.
            stands = [(row, 1000 + flow) for row, flows in rows.items() for flow in flows]
            database.x(f"drop table reread_{side}")
            database.x(f"""create temp table reread_{side} as select o.* replace(t.r as source_row,t.f as flow_id) from one_flow o,
                (select unnest(?::bigint[]) r,unnest(?::bigint[]) f) t""", [list(column) for column in zip(*stands)])
        summary = upgrade_reread._diff()
        database.x("drop table one_flow")
        upgrade_reread._release()
    assert (summary["added"], summary["removed"], summary["total"]) == (added, removed, added + removed)
    money = {name: f"{float(amount) * count:.2f}" for name, count in (("added_amount", added), ("removed_amount", removed))}
    assert [{name: line[name] for name in money} for line in summary["by_currency"]] == ([money] if added or removed else [])
    # A row that moved is a change, even where no payment was gained or lost.
    assert upgrade_reread._changed(summary)
