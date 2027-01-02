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


# {original row: the payments it stands on} before and after a re-read, and what the case gained, lost and reads
# differently. Payments from 90 up carry another amount; payment 0 is one that another original still
# supports, and -1 the same one with another own account written into it.
STOOD = {
    "two payments of one row become one": ({1: [1], 2: [1, 2]}, {1: [8], 2: [8]}, 0, 1, 0),
    "one payment of a row printed twice": ({1: [1], 2: [2]}, {1: [8], 2: [8]}, 0, 1, 0),
    "one payment becomes two": ({1: [1], 2: [1]}, {1: [8], 2: [9]}, 1, 0, 0),
    "one of two rows leaves the same payment": ({1: [1], 2: [1]}, {1: [8]}, 0, 0, 0),
    "a row joins the same payment": ({1: [1]}, {1: [8], 2: [8]}, 0, 0, 0),
    "one lost, and a row joins another": ({1: [1, 2], 2: [3]}, {1: [8], 2: [9], 3: [9]}, 0, 1, 0),
    "a payment of its own is gone": ({1: [1], 2: [2]}, {1: [8]}, 0, 1, 0),
    "a payment of its own is new": ({1: [1]}, {1: [8], 2: [9]}, 1, 0, 0),
    "one payment read as another": ({1: [1], 2: [1]}, {1: [98], 2: [98]}, 0, 0, 1),
    "two unlike payments become one": ({1: [1], 2: [90]}, {1: [8], 2: [8]}, 0, 1, 0),
    "one payment becomes two unlike": ({1: [1], 2: [1]}, {1: [8], 2: [98]}, 1, 0, 0),
    "read as another, and its second row leaves": ({1: [1], 2: [1]}, {1: [98]}, 0, 0, 1),
    "one of two equal payments is read as another": ({2: [1, 2]}, {1: [8], 2: [8, 98]}, 0, 0, 1),
    "a row leaves a payment that still counts": ({1: [1], 2: [0]}, {1: [8]}, 0, 0, 0),
    "a payment that still counts moves to another row": ({1: [0]}, {2: [0]}, 0, 0, 0),
    "an equal payment gives way to one that still counts": ({1: [1], 2: [0]}, {1: [0]}, 0, 1, 0),
    "a payment that still counts reads differently": ({1: [0]}, {1: [-1]}, 0, 0, 1),
    "it does, and so does another": ({1: [0], 2: [1]}, {1: [-1], 2: [98]}, 0, 0, 2),
    "a row leaves one that still counts, and its other reads differently": ({1: [0, 1]}, {1: [98]}, 0, 0, 1),
    "both payments of a row read differently": ({1: [0, 1]}, {1: [-1, 98]}, 0, 0, 2),
    "another takes over what the changed one said": ({1: [90, 0]}, {1: [-1, 8]}, 0, 0, 2),
    "a row leaves a payment that still counts for a new one": ({1: [0]}, {1: [8]}, 1, 0, 0),
}


@pytest.mark.parametrize("before,after,added,removed,changed", STOOD.values(), ids=STOOD)
def test_the_reread_tells_each_payment_gained_or_lost_once(
        client, database, make_case, former_amount_sign_reading, before, after, added, removed, changed):
    cid = make_case("SYN payments counted once")
    source = load(client, cid, HEADER + ROWS, mark_accounts=[])
    with upgrade_reread._rolled_back_cleanly(), database.import_transaction(single_thread=True):
        upgrade_reread._hold(cid, {source: source})
        upgrade_reread._follow(cid)
        database.x("create temp table one_flow as select * from reread_bflows where counted order by flow_id limit 1")
        whole, = database.q_raw("select flow_id, amount from one_flow")
        for side, rows in (("bflows", before), ("aflows", after)):
            stands = [(row, 1000 + flow if flow > 0 else whole["flow_id"], 'own' if flow < 0 else 'other' if flow >= 90 else None)
                      for row, flows in rows.items() for flow in flows]
            database.x(f"drop table reread_{side}")
            database.x(f"""create temp table reread_{side} as select o.* replace(t.r as source_row,t.f as flow_id,
                case when t.f>=1090 then '7.00' else o.amount end as amount,
                case when t.other is not null then hash(t.other) else o.fact_digest end as fact_digest) from one_flow o,
                (select unnest(?::bigint[]) r,unnest(?::bigint[]) f,unnest(?::varchar[]) other) t""", [list(column) for column in zip(*stands)])
        summary = upgrade_reread._diff()
        database.x("drop table one_flow")
        upgrade_reread._release()
    assert (summary["added"], summary["removed"], summary["changed"]) == (added, removed, changed)
    assert summary["total"] == added + removed + changed
    gained, lost = ("7.00" if any(flow >= 90 for flows in side.values() for flow in flows) else whole["amount"]
                    for side in (after, before))
    line = {"added": added, "removed": removed, "changed": changed, "added_amount": f"{float(gained) * added:.2f}",
            "removed_amount": f"{float(lost) * removed:.2f}"}
    assert [{name: entry[name] for name in line} for entry in summary["by_currency"]] == ([line] if summary["total"] else [])
    # A row that moved is a change, even where no payment was gained or lost, and is not shown as one lost.
    assert upgrade_reread._changed(summary)
    if not summary["total"]:
        assert {row["change"] for row in summary["rows"]} == {"other"}
