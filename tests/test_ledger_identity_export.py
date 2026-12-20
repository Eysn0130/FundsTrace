"""A tracked workbook describes the selection at capture, even if a write finishes before encoding."""
from concurrent.futures import ThreadPoolExecutor
from threading import Event, get_ident

from openpyxl import load_workbook
import pytest

from app import account_identity, db, main
from test_cross_source_support import register, withdraw
from test_ledger_identity import ACCOUNT, CARD, _book, _busy
from test_ledger_identity_readers import _elsewhere
from test_mirror_recheck_fixes import graph, track_all


def _sheets(response, path):
    response.raise_for_status()
    path.write_bytes(response.content)
    book = load_workbook(path, read_only=True)
    try:
        return {sheet.title: list(sheet.values) for sheet in book}
    finally:
        book.close()


def _check(sheets, revision, *, both, joined):
    assert dict(sheets["分析修订"])["分析修订"] == revision
    head, *originals = sheets["原始账簿观察"]
    assert len(originals) == (12 if both else 6)
    assert {row[head.index("本方账号")] for row in originals} == ({ACCOUNT, CARD} if both else {ACCOUNT})
    head, *tracked = sheets["追踪流水"]
    amounts = ["42.00", "50.00", "63.00", "76.00", "94.00", "102.00"]
    assert [row[head.index("交易金额")] for row in tracked] == amounts
    head, *pending = sheets["待调取账号"]
    assert [row[head.index("交易总额")] for row in pending] == amounts[::-1]
    head, totals = sheets["资金统计"]
    funds = dict(zip(head, totals))
    assert (funds["修订"], funds["所选原分录数"]) == (revision, len(originals))
    assert (funds["币种"], funds["精确事件金额"], funds["可能上界"]) == ("CNY", None, "427.00")
    numbers = {(row[0], row[-1]) for row in sheets.get("账户卡号", [])[1:] if row[-1]}
    assert numbers == ({(ACCOUNT, CARD)} if joined else set())


@pytest.mark.parametrize("change", ["add", "withdraw", "finish_pending"])
def test_tracked_export_uses_one_ledger_reading(client, make_case, monkeypatch, tmp_path, change):
    cid = make_case()
    register(client, cid, _book("account.csv", "本方账号", ACCOUNT, _busy(6)))
    card = _book("card.csv", "本方卡号", CARD, _busy(6))
    if change != "add":
        second = register(client, cid, card)
    assert account_identity.wait_idle(30)
    shown = track_all(client, cid)
    assert shown["ledgers_unread"] is None
    if change == "finish_pending":
        # An unrelated write leaves the existing ledger standing during its recheck.
        with monkeypatch.context() as pause:
            pause.setattr(account_identity, "_read", lambda case_id: None)
            register(client, cid, _elsewhere(_busy(1)))
            assert account_identity.wait_idle(30)
        shown = graph(client, cid)
        assert shown["ledgers_unread"] == "pending"

    def export(view):
        return client.get("/api/export/tracked.xlsx", params={
            "case_id": cid, "expected_revision": view["analysis_revision"],
            "membership_digest": view["membership_digest"]})

    before = _sheets(export(shown), tmp_path / "before.xlsx")
    encoding, resume = Event(), Event()
    encode, read_lock = main._tracked_workbook, db.read_lock
    encoder_reads = []

    def paused(*args, **kwargs):
        assert not db._lock._is_owned()
        encoding.set()
        assert resume.wait(60)
        encoder = get_ident()

        def observe_read():
            if get_ident() == encoder:
                encoder_reads.append(True)
            return read_lock()

        with monkeypatch.context() as watch:
            watch.setattr(db, "read_lock", observe_read)
            return encode(*args, **kwargs)

    with monkeypatch.context() as patch, ThreadPoolExecutor(max_workers=1) as pool:
        patch.setattr(main, "_tracked_workbook", paused)
        request = pool.submit(export, shown)
        try:
            assert encoding.wait(30)
            if change == "add":
                register(client, cid, card)
            elif change == "withdraw":
                assert withdraw(client, cid, second) == 200
            else:
                account_identity.ensure_all()
            assert account_identity.wait_idle(30)
        finally:
            resume.set()
        during = _sheets(request.result(timeout=30), tmp_path / "during.xlsx")

    current = graph(client, cid) if change == "finish_pending" else track_all(client, cid)
    assert current["ledgers_unread"] is None
    after = _sheets(export(current), tmp_path / "after.xlsx")
    if change != "finish_pending":
        assert current["analysis_revision"] != shown["analysis_revision"]
        assert export({**current, "analysis_revision": shown["analysis_revision"]}).status_code == 409
    _check(before, shown["analysis_revision"], both=change != "add", joined=change == "withdraw")
    _check(after, current["analysis_revision"], both=change != "withdraw", joined=change != "withdraw")
    assert during == before
    assert not encoder_reads, "Workbook encoding queried the database after capture"
