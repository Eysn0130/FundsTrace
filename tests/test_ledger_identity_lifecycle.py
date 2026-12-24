"""The reading of a case's ledgers beside an upgrade re-read and its revert, and beside a process that ends.

Synthetic rows only. Which identifiers are one ledger is in test_ledger_identity.
"""
import pytest

from app import account_identity, analysis_snapshot
from app.services import upgrade_reread
from test_cross_source_support import register
from test_ledger_identity import ACCOUNT, CARD, _book, _busy, _read
from test_upgrade_reread import HEADER, ROWS, counted, load, revert_current, status, upgrade


@pytest.fixture(autouse=True)
def _former_amount_sign(former_amount_sign_reading):
    """The reading the synthetic upgrade of test_upgrade_reread stands beside: it leaves the signed row open."""


def _case(client, make_case, name):
    """One ledger exported under two numbers, and a statement of another account the upgrade reads otherwise."""
    cid = make_case(name)
    register(client, cid, _book("acc.csv", "本方账号", ACCOUNT, _busy()))
    register(client, cid, _book("card.csv", "本方卡号", CARD, _busy()))
    load(client, cid, HEADER + ROWS)
    joined, held, legs = _read(cid)
    assert len(joined) == 1 and held == {} and legs == {"records": 120, "legs": 60, "held": 0}
    return cid


def test_a_reread_can_be_reverted_once_its_ledgers_were_read(client, database, make_case, monkeypatch):
    """What the re-read left is read for one ledger under two numbers after it has committed. That moves the
    analysis revision and writes nothing of the case: the previous revision can still be restored."""
    cid = _case(client, make_case, "identity reread revert")
    before = counted(client, cid)
    upgrade(monkeypatch)
    assert upgrade_reread.run_pending() == {"reread": 1, "skipped": 0}
    written = analysis_snapshot.revision(cid)
    assert len(_read(cid)[0]) == 1 and counted(client, cid) == (before[0] + 1, "%.2f" % (float(before[1]) + 20))
    # The reading took place after the re-read, not within it.
    assert account_identity.unread(cid) is None
    current = status(client, cid)
    assert current["revert_available"] is True and current["revert_blocked"] is None
    assert current["revert_revision"] == analysis_snapshot.revision(cid)
    assert written is not None
    assert revert_current(client, cid).status_code == 200
    assert status(client, cid)["state"] == "reverted"
    assert len(_read(cid)[0]) == 1 and counted(client, cid) == before


def test_a_write_after_the_reread_still_blocks_the_revert(client, database, make_case, monkeypatch):
    """The user's own import after the re-read, read for its ledgers in turn, is not taken for the re-read's."""
    cid = _case(client, make_case, "identity reread written")
    upgrade(monkeypatch)
    upgrade_reread.run_pending()
    assert account_identity.wait_idle(120)
    load(client, cid, HEADER + "2026-03-02 09:00:00,000101,000505,7.00,支,CNY\n", "later.csv")
    assert account_identity.wait_idle(120)
    current = status(client, cid)
    assert current["revert_available"] is False and current["revert_blocked"] == upgrade_reread.BLOCKED


def test_a_reverted_case_has_its_ledgers_read_without_a_restart(client, database, make_case, monkeypatch):
    """The snapshot was taken of a case whose ledgers no version had read. Reverting to it must not leave
    every posting counted twice until the next start."""
    cid = _case(client, make_case, "identity revert unread")
    before = counted(client, cid)
    with database.transaction():
        for table in ("ledger_identities", "ledger_identity_pairs", "ledger_leg_folds", "ledger_identity_state"):
            database.x(f"delete from {table} where case_id=?", [cid])
    upgrade(monkeypatch)
    upgrade_reread.run_pending()
    assert account_identity.wait_idle(120)
    assert revert_current(client, cid).status_code == 200
    # No start and no other write: the revert itself has the case read (``ensure_all`` is not called).
    assert account_identity.wait_idle(120)
    assert account_identity.unread(cid) is None
    assert len(database.q_raw("select 1 from standing_ledger_identities where case_id=?", [cid])) == 1
    assert counted(client, cid) == before
