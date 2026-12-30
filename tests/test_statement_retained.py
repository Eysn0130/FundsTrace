"""A retained entry can disagree even when the file size and modification time still match."""
from contextlib import contextmanager
import os

from app import analysis_snapshot, db
from app.services import imports
from benchmarks import upgrade_books as books
from test_cross_source_support import register
from test_dual_statement_proof import _check
from test_ledger_witness import _absent, _open, _pending
import test_statement_offsets as offsets


@contextmanager
def _replacement(case, source, generated):
    session = imports._source_session(case, source["source_id"])
    item = imports._path(session["import_id"], session["suffix"])
    assert item.resolve().is_relative_to(db.DATA_DIR.resolve())
    previous = item.stat()
    assert previous.st_size == len(generated)
    # Only touch this test's new registration. Keep both versions apart.
    altered = item.with_suffix(".SYN-change")
    assert not altered.exists()
    with _absent(case, source):
        try:
            with item.open("xb") as stream:
                stream.write(generated[:-1] + bytes([generated[-1] ^ 1]))
            os.utime(item, ns=(previous.st_atime_ns, previous.st_mtime_ns))
            assert item.stat().st_mtime_ns == previous.st_mtime_ns
            yield
        finally:
            item.rename(altered)


def test_listed_book_needs_its_own_bytes(client, database, make_case):
    case = int(make_case("SYN intact statement"))
    file = books._exports(books._statement())[0]
    upload = register(client, case, file)
    _check(case, client, [file])
    initial = analysis_snapshot.revision(case)
    with _replacement(case, upload, file[1]):
        _open(database)
        _pending(case, client)
        missing = analysis_snapshot.revision(case)
        assert missing != initial
        _open(database)
        _pending(case, client)
        assert analysis_snapshot.revision(case) == missing
    _open(database)
    _check(case, client, [file], inspect_export=True)
    assert analysis_snapshot.revision(case) != missing


def test_reversal_needs_both_registered_origins(client, database, make_case):
    case = int(make_case("SYN intact offset"))
    files = offsets._split()
    first, _ = [register(client, case, item) for item in files]
    ids = offsets._check(client, case, full=True)
    with _replacement(case, first, files[0][1]):
        _open(database)
        offsets._no_proof(client, case, offsets._book(), "40.14")
        pending = analysis_snapshot.revision(case)
        _open(database)
        offsets._no_proof(client, case, offsets._book(), "40.14")
        assert analysis_snapshot.revision(case) == pending
    _open(database)
    assert offsets._check(client, case, full=True) == ids
    assert analysis_snapshot.revision(case) != pending
