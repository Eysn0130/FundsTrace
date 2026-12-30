"""Retention used by financial decisions is distinct from a display hint."""
from hashlib import sha256
import os

import pytest

from app import db, listed_books, statement_offsets
from app.services import imports


@pytest.mark.parametrize("use", ("ledger", "offset"))
def test_retained_statement_content_is_required(use, tmp_path, monkeypatch):
    key = "a"*32
    expected = b"SYN-original"
    monkeypatch.setattr(db, "DATA_DIR", tmp_path)
    session = dict(import_id=key, source_state="retained", suffix=".csv",
                   size_bytes=len(expected), sha256=sha256(expected).hexdigest())
    imports._directory(create=True)
    path = imports._path(key, ".csv")
    monkeypatch.setattr(imports, "_source_session", lambda cid, source: session)

    def available():
        if use == "ledger":
            return listed_books._observe(1, [key])[key]
        return statement_offsets._availability(1, {key: "upload"}, [key])[key]

    path.write_bytes(expected)
    assert available()
    original = path.stat()
    path.write_bytes(expected[:-1] + b"x")
    os.utime(path, ns=(original.st_atime_ns, original.st_mtime_ns))
    assert imports.source_is_available(1, key)
    assert not available()
    path.write_bytes(expected[:-1])
    assert not available()
    path.write_bytes(expected)
    assert available()
    session["source_state"] = "missing"
    assert not available()
    assert statement_offsets._availability(1, {key: "package"}, [key])[key]


def test_ledger_digest_does_not_pin_a_replaced_name(tmp_path, monkeypatch):
    key = "b"*32
    original = b"SYN-original"
    monkeypatch.setattr(db, "DATA_DIR", tmp_path)
    session = dict(import_id=key, source_state="retained", suffix=".csv",
                   size_bytes=len(original), sha256=sha256(original).hexdigest())
    imports._directory(create=True)
    path = imports._path(key, ".csv")
    path.write_bytes(original)
    monkeypatch.setattr(imports, "_source_session", lambda cid, source: session)
    retired = []
    monkeypatch.setattr(imports, "_retire_source_grants", retired.append)
    monkeypatch.setattr(imports.tempfile, "SpooledTemporaryFile", lambda **kw: pytest.fail("unexpected copy"))
    with monkeypatch.context() as changed:
        # The directory entry now names a different file from the
        # descriptor whose digest just matched the original registration.
        changed.setattr(os.path, "samestat", lambda opened, current: False)
        assert not listed_books._observe(1, [key])[key]
    assert retired == [session]
    assert listed_books._observe(1, [key])[key]
