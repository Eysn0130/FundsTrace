"""Only a complete, admitted stream can replace later full reads in one rebuild."""
from collections import Counter
import errno
import gzip
from types import SimpleNamespace

import pytest

from app import evidence_resolution as e
from test_evidence_replay import decisions, list_load
from test_folder_evidence import accepted, complete, preview, table, transaction
from test_import_chunk_transactions import snapshot
from test_scoped_equal_card_account import CARD, members


def observe_pages(database, monkeypatch):
    pages = Counter()

    class Observer:
        def __getattr__(self, name):
            return getattr(database, name)

        def con(self):
            return self

        def execute(self, query, params):
            if query.startswith(e._EVIDENCE_QUERY):
                auxiliary = " and r.disposition='auxiliary'" in query
                pages[auxiliary, params["source_id"], params["first"], params["last"]] += 1
            return database.con().execute(query, params)

    monkeypatch.setattr(e, "db", Observer())
    return pages


@pytest.mark.parametrize("scoped", [False, True])
def test_public_rebuild_reads_each_full_page_once_and_preserves_the_journal(
        client, database, make_case, monkeypatch, scoped):
    cid = make_case("Synthetic full replay pages")
    supplied = members(include_accounts=scoped)
    supplied[0] = (supplied[0][0], table("transaction", [
        transaction(**{"交易流水号": f"SYN-{n}", "交易账号": "", "交易卡号": CARD,
                       "交易金额": "0.01" if n % 2 else "90071992547409.91"})
        for n in range(7)]))
    monkeypatch.setattr(e, "REPLAY_CHUNK", 2)
    pages = observe_pages(database, monkeypatch)
    _, receipt = accepted(client, cid, supplied, scope_bank=None)
    assert len(pages) >= 5
    assert {key[0] for key in pages} == {True, False}
    assert all(count == (2 if auxiliary else 1) for (auxiliary, *_), count in pages.items()), pages
    before = decisions(database, cid)
    with database.transaction(), monkeypatch.context() as reference:
        reference.setattr(e, "_load", lambda case_id: list_load(database, case_id))
        assert e.rebuild(cid) == receipt["resolution"]
    assert decisions(database, cid) == before


@pytest.mark.parametrize("condition", ["partial", "budget", "disk_full"])
def test_unfinished_capture_uses_sql_and_keeps_the_revision(
        client, database, make_case, monkeypatch, condition):
    cid = make_case("Synthetic interrupted resolution replay")
    _, receipt = accepted(client, cid, [("tx.csv", table("transaction", [transaction()]))])
    before = decisions(database, cid)
    pages = observe_pages(database, monkeypatch)
    contextualize, streams = e.contextualize, []

    if condition == "partial":
        def interrupted(reader):
            entries = iter(reader)
            next(entries)
            entries.close()
            return contextualize(reader)
        monkeypatch.setattr(e, "contextualize", interrupted)
    elif condition == "budget":
        monkeypatch.setattr(e, "shutil", SimpleNamespace(disk_usage=lambda path: SimpleNamespace(free=8)))

    temporary = e.tempfile.TemporaryFile

    def capture(**kwargs):
        stream = temporary(**kwargs)
        streams.append(stream)
        if condition == "disk_full":
            write = stream.write
            def full(block):
                if stream.tell():
                    raise OSError(errno.ENOSPC, "synthetic disk full")
                return write(block)
            stream.write = full
        return stream

    monkeypatch.setattr(e, "tempfile", SimpleNamespace(TemporaryFile=capture))
    with database.transaction():
        database.x("delete from resolution_inputs where case_id=?", [cid])  # the whole case, not the part a source touched
        assert e.rebuild(cid) == receipt["resolution"]
    assert decisions(database, cid) == before
    assert streams and all(stream.closed for stream in streams)
    assert [n for (auxiliary, *_), n in pages.items() if not auxiliary] == [3 if condition == "partial" else 2]


@pytest.mark.parametrize("damage", ["truncate", "same_count", "count"])
def test_replay_damage_rolls_back_the_next_public_import(
        client, database, make_case, monkeypatch, damage):
    cid = make_case("Synthetic damaged resolution replay")
    accepted(client, cid, [("old.csv", table("transaction", [transaction()]))])
    before = snapshot(database, cid)
    view = preview(client, cid, [("new.csv", table("transaction", [transaction(**{"交易流水号": "SYN-NEW"})]))])
    finish, streams = e._EvidenceReplay.finish, []

    def damage_snapshot(replay, count):
        assert finish(replay, count)
        stream = replay.stream
        if damage == "truncate":
            stream.truncate(stream.tell() - 1)
        elif damage == "same_count":
            stream.seek(0)
            original = gzip.decompress(stream.read())
            changed = original.replace(b"SYN-C1", b"SYN-C2")
            assert changed != original
            stream.seek(0)
            stream.write(gzip.compress(changed))
            stream.truncate()
        else:
            replay.count += 1
        streams.append(stream)
        return True

    monkeypatch.setattr(e._EvidenceReplay, "finish", damage_snapshot)
    job = complete(client, cid, view)
    assert job["stage"] == "error" and job["done"] == 0
    assert streams and all(stream.closed for stream in streams)
    assert snapshot(database, cid) == before


def test_paired_roles_and_scoped_card_reuse_one_full_scan_after_reopen(
        client, database, make_case, monkeypatch):
    from test_native31_projection import numeric_bank_entries, scoped_pair
    from test_source_ledger import add_source

    cid = make_case("Synthetic four-pass replay")
    accepted(client, cid, members(), scope_bank=None)
    add_source(client, cid, scoped_pair(numeric_bank_entries()), "native.zip")
    before = snapshot(database, cid)
    with database._lock:
        database._con.close()
        database._con = None
    pages = observe_pages(database, monkeypatch)
    iterate, visits = e._CaseEvidence._iterate, []

    def visited(reader, auxiliary):
        visits.append(auxiliary)
        return iterate(reader, auxiliary)

    monkeypatch.setattr(e._CaseEvidence, "_iterate", visited)
    with database.transaction():
        e.rebuild(cid)
    assert Counter(visits) == {True: 2, False: 4}
    assert len({source for auxiliary, source, *_ in pages if not auxiliary}) == 2
    assert all(count == (2 if auxiliary else 1) for (auxiliary, *_), count in pages.items()), pages
    assert snapshot(database, cid) == before
