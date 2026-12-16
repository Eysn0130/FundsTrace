"""A small replacement in a case with wide retained facts must not hash every memo."""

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
