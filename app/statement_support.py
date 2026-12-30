"""Admission to projections whose proof depends on a retained upload.

The reader may refuse a stale view. Only the writer can retire its
authority and publish a new revision. The retained bytes are checked
directly, never inferred from file size, time or a rollback copy.
"""
from contextlib import contextmanager

from fastapi import HTTPException

from . import db


def _requirements(case):
    """The two kinds of proof, including negative observations.

    None means an attestation is invalid. An empty mapping has no
    dependency on the live upload, for example a restored package.
    """
    from . import account_identity, listed_books, statement_offsets
    books = {}
    held = {}
    for row in db.q_raw("""select print, null as sid, null as kept
            from ledger_identity_state where case_id=? and policy=?
            union all select null, source_id, retained from statement_reversal_sources
            where case_id=? and retained is not null""", [case, account_identity.POLICY, case]):
        if row["sid"] is None:
            books = listed_books.required_originals(row["print"])
        else:
            held[row["sid"]] = row["kept"]
    if not held:
        return books, held
    origins = {item["source_id"]: item["origin"] for item in statement_offsets._current(case)}
    if not held.keys() <= origins.keys() or any(
            not kept and origins[key] == "package" for key, kept in held.items()):
        return books, None
    return books, {key: kept for key, kept in held.items() if origins[key] != "package"}


def changed(case):
    """Book and reversal evidence in the caller's committed view."""
    return _changed(case, _requirements(case))


def _changed(case, required):
    from . import listed_books
    books, held = required
    seen = listed_books._observe(case, (books or {}).keys() | (held or {}).keys())

    def different(required):
        return required is None or any(seen[key] != kept for key, kept in required.items())

    return different(books), different(held)


@contextmanager
def reading(case):
    """A review request can span reference lookups and original reads."""
    require(case)
    yield
    require(case)


@contextmanager
def answering(case):
    """Bind the answer to the evidence that made the question possible.

    Use inside the decision transaction. A rebuild can itself retire a
    dependency, so check the starting set again before allowing a commit.
    A failed check rolls back both the journal and its derived effects.
    """
    original = _requirements(case)
    if any(_changed(case, original)):
        _deny(_defer(case))
    yield
    current = _requirements(case)
    if any(_changed(case, original)) or (current != original and any(_changed(case, current))):
        _deny(_defer(case))


def capture(case):
    """Pin only the registrations needed to authorize a cached answer."""
    from .services import imports
    books, held = _requirements(case)
    if books is None or held is None or any(books[key] != held[key] for key in books.keys() & held.keys()):
        _deny(_defer(case))
    expected = books | held
    if not expected:
        return None
    identity = db.q_raw("""select c.created_at,a.revision from cases c
            join analysis_state a on a.case_id=c.id where c.id=?""", [case])
    if not identity:
        raise HTTPException(409)
    return identity, expected, imports.statement_sessions(case, expected)


def authorize(case, registration):
    """Do not pin a read transaction (or take the cache lock) for file I/O.

    A writer may finish in that interval. Never grant an earlier answer
    under a different case, revision, registration or set of witnesses.
    """
    from .services import imports
    if registration is None:
        return
    _, expected, sessions = registration
    if db.in_read_snapshot() or db._lock._is_owned():
        # A caller holding its own transaction cannot release it here.
        raise HTTPException(409)
    observed = {key: key in sessions and imports.session_available(sessions[key], verify=True)
                for key in expected}
    with db.read_snapshot():
        if registration != capture(case):
            raise HTTPException(409)
        if observed != expected:
            _deny(_defer(case))


def stale(case_id):
    """No writes or waits for a worker inside an admitted snapshot."""
    if isinstance(case_id, str):
        if not case_id.isascii() or not case_id.isdecimal() or len(case_id) > 19:
            return None  # the caller's normal case validation
        case_id = int(case_id)
    if not any(changed(case_id)):
        return None
    return _defer(case_id)


def _defer(case_id):
    from . import account_identity
    status = account_identity.unread(case_id)
    if status in ("memory", "failed"):
        return status
    db.after_db_scope(account_identity.verify_later, case_id)
    return "pending"


def require(case_id):
    """Never return stale amounts or honor an earlier export authorization."""
    if status := stale(case_id):
        _deny(status)


def _deny(status):
    if status == "pending":
        raise HTTPException(409, "原件状态已变，账簿需要重新核对。请稍后刷新。",
                            headers={"X-FundsTrace-Canvas-Error": "statement-pending"})
    raise HTTPException(409, "原件状态已变，账簿核对尚未完成。请核实原件后重新打开。",
                        headers={"X-FundsTrace-Canvas-Error": "statement-unavailable"})


def _different_owners(case, source, size):
    """A complete listing needs different owners at rows 1 and n/2+1.

    Use this only to disprove eligibility. Two different owners alone
    cannot authorize a fold. Look at the same registered cells as the
    package reader, without scanning or inferring the other matches.
    """
    import json
    from . import source_ledger

    records = db.q_raw("""select details_json from import_records
            where case_id=? and source_id=? and record_no in (1,?)
              and disposition in ('imported','duplicate')""", [case, source, size // 2 + 1])
    if len(records) != 2:
        return False
    owners = set()
    for record in records:
        details = json.loads(record["details_json"])
        if not details.get(source_ledger.FIELD):
            return False
        value = source_ledger.validate(details[source_ledger.FIELD])
        owners.add(value["row"]["self_account"])
    return len(owners) == 2


def require_package(case):
    """The package has its own physical evidence but no live upload.

    Do not turn a missing upload into a new statement witness on
    restoration. Include potential books while comparison is pending,
    when the last identity print no longer names those sources.
    """
    from . import account_identity, listed_books
    from .services import imports
    from .table_cancellation_links import active_support_sql

    require(case)
    rows = db.q_raw(f"""select p.source_id,p.mapping_json,m.size_,
                    exists (select 1 from statement_reversal_sources r
                       where r.case_id=p.case_id and r.source_id=p.source_id and r.retained is not null) reversal
            from import_sources p
            left join (select case_id,source_id,max(row_count) size_ from import_members where case_id=?
                       group by case_id,source_id having count(*)=1 and max(role)='table'
                         and max(row_count)>=? and max(row_count)%2=0) m using(case_id,source_id)
            where p.case_id=? and p.origin='upload' and p.row_kind='table_record'
              and {active_support_sql('p')}""", [case, 2 * account_identity.WHOLE.moments, case])
    for item in rows:
        source = item["source_id"]
        if not item["reversal"]:
            if not item["size_"] or not listed_books.package_account(item["mapping_json"]):
                continue
            if imports.statement_witness(case, source) or not _different_owners(case, source, item["size_"]):
                continue
        elif imports.statement_witness(case, source):
            continue
        raise HTTPException(409, "账簿核对所需原件缺失或内容已改变，请恢复原件后再导出案件包。")
