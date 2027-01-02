"""What is derived from a case (accounts, events, same-payment pairs), brought up to this program after an update.

The derived rows of a case carry the versions of the rules that wrote them. Opening the database derives the cases
whose rows are of other versions: small ones at once, within a budget of time. A large case would keep the start past
the limit the desktop gives it, each time anew, and an error in one would end it: such a case *waits*. It opens with
the rows it has, says so (``reason``, read by ``account_identity.unread``), and is derived beside the user
(``settle``), who goes first. Each case is one transaction: stopped at any point it is as it was, and the versions it
carries make the next start take it up again.

While a case waits, nothing else recalculates it (``require``): only ``evidence_resolution.ensure_card_projection``
moves the user's marks to the accounts the new rules name. Such a write is refused and rolls back whole. The 2+1 asks
nothing about the case, and no report of it is exported.

A new case has its number cells looked for once, at the start after its first import (``same_side_pairs.unread``). Its
figures follow the rules of this program already: a large one has that done in the background too, and waits for nothing.
"""
from contextlib import nullcontext
import threading
import time

from . import db

# From this many records a case waits for the background, however few cases there are.
OPENING_ROWS = 20_000
# Once the cases derived at this opening took this long together, the others wait too.
OPENING_SECONDS = 60.0

_guard = threading.Lock()
_waiting = {}  # case -> "pending", or why the background could not derive it: "memory", "failed"; guarded by _guard
_unread = set()  # cases that do not wait and still have their number cells looked for; guarded by _guard
_turn = threading.Lock()  # one case at a time
_deriving = threading.local()  # .case: the case this thread derives
_ended = threading.Event()  # the program closes
_running = None  # the background thread that derives a case now

_MESSAGES = {"memory": "内存不足，本案流水未能核对完成。请关闭占用内存的其他应用，再到“案件与导入”页点“重新核对”。",
             "failed": "部分流水未能核对完成，相关数字尚未确认。可在“案件与导入”页点“重新核对”。"}
BUSY = "后台正在核对本案流水，请稍后再试。"


def _steps():
    """(the cases whose rows are of another version, their derivation), in the order they build on one another."""
    from . import event_resolution, evidence_resolution, mirror_pairs, same_side_pairs
    return ((evidence_resolution.stale_card_projections, evidence_resolution.ensure_card_projection),
            (event_resolution.stale_bank_projections, event_resolution.ensure_bank_projection),
            (same_side_pairs.stale, same_side_pairs.ensure), (mirror_pairs.stale, mirror_pairs.ensure))


def reason(case_id):
    """Why the case waits ("pending", "memory" or "failed"), else None."""
    with _guard:
        return _waiting.get(int(case_id))


def waits(case_id):
    return reason(case_id) is not None


def message(why):
    """What a refusal for ``why`` (``reason``, ``account_identity.unread``) says: wait, or what to do once it broke off."""
    return _MESSAGES.get(why, BUSY)


def require(case_id):
    """Refuse to recalculate a case that waits, except to the thread that derives it."""
    if (why := reason(case_id)) is not None and getattr(_deriving, "case", None) != int(case_id):
        from .services.cases import ServiceError
        raise ServiceError(409, "case_waits", message(why))


def refuse_report(case_id):
    """Refuse to hand out figures of a case that waits: a report, a result the page saves as a file, a calculation."""
    if (why := reason(case_id)) is not None:
        from fastapi import HTTPException
        raise HTTPException(409, message(why), headers={"X-FundsTrace-Case": "waits"})


def ending():
    return _ended.is_set()


def _short_of_memory(error):
    # A commit short of memory is a TransactionException.
    return (isinstance(error, (MemoryError, db.duckdb.OutOfMemoryException))
            or isinstance(error, db.duckdb.TransactionException) and "memory" in str(error).lower())


def _derive(case_id, gives_way=None):
    """All steps of one case in one transaction, or nothing."""
    from . import pages_beside
    from .services import upgrade_reread
    _deriving.case = int(case_id)
    try:
        with (db.memory_headroom("case_derivation", relieve=upgrade_reread.models_give_way(case_id)),
              db.case_transaction(case_id) as connection,
              gives_way.writing(connection) if gives_way is not None else nullcontext(),
              db.canvases_beside()):  # no step uses a canvas row
            db.after_db_scope(pages_beside.drop)
            for _, ensure in _steps():
                if _ended.is_set():
                    raise InterruptedError
                ensure(case_id)
    finally:
        _deriving.case = None


def _sizes(cases):
    """{case: its records, or its transactions where those are more}, of the cases that have any."""
    return {row["case_id"]: row["n"] for row in db.q_raw("""select case_id,max(n) n from (
            select case_id,count(*) n from import_records group by all union all select case_id,count(*) from flows group by all)
        where case_id in (select unnest(?::integer[])) group by case_id""", [cases])}


def records(case_id):
    """How large the case is: up to ``OPENING_ROWS`` it is derived in seconds."""
    return _sizes([int(case_id)]).get(int(case_id), 0)


def at_opening():
    """While the database opens (``db.con``): derive the small cases, and note the others as waiting."""
    from . import diagnostics, same_side_pairs
    with _guard:
        _waiting.clear()
        _unread.clear()
    _ended.clear()
    began, derived = time.monotonic(), False
    found = [case_id for stale, _ in _steps() for case_id in stale()]
    cases = sorted(set(found))
    if not cases:
        return
    # Of an earlier version in nothing else: no other step lists it.
    usable = {case_id for case_id in same_side_pairs.unread() if found.count(case_id) == 1}
    sizes = _sizes(cases)
    for case_id in sorted(cases, key=lambda case_id: (sizes.get(case_id, 0), case_id)):
        if sizes.get(case_id, 0) <= OPENING_ROWS and time.monotonic() - began < OPENING_SECONDS:
            try:
                _derive(case_id)
                derived = True
                continue
            except Exception as error:  # noqa: BLE001 - one case never keeps the program from opening
                diagnostics.record("case_derivation_failed", error=error, case_id=case_id,
                                   code="memory" if _short_of_memory(error) else "failed")
        with _guard:
            if case_id in usable:
                _unread.add(case_id)
            else:
                _waiting[case_id] = "pending"
    if derived:
        db.con().execute("checkpoint")


def settle(case_id):
    """Derive a case left at the opening, each time once the user has nothing under way; whether it is derived.

    It gives way as an upgrade re-read does (``upgrade_reread._drain``): ended when a write of the user's waits, it is
    taken again after a quiet that grows, and after the last of these it is derived to its end."""
    from . import account_identity, diagnostics, foreground, pages_beside
    from .services import tracing, upgrade_reread
    from .services.decisions import queue as decision_queue
    global _running
    gave_way, since = 0, 0.0
    while True:
        upgrade_reread._yield_to_user(gave_way, since, requested=False)  # a re-read asked for comes after this
        with _turn:
            with _guard:
                why, unread = _waiting.get(case_id), case_id in _unread
            if why != "pending" and not unread:
                return why is None
            if _ended.is_set():
                return False
            if not db.q_raw("select 1 from cases where id=?", [case_id]):
                with _guard:
                    _waiting.pop(case_id, None)
                    _unread.discard(case_id)
                return False
            gives_way = upgrade_reread._GivesWay(None if gave_way >= len(upgrade_reread.RETRY_AFTER) else threading.Event())
            _running = threading.get_ident()
            try:
                with pages_beside.prepared(case_id, whole=True, gives_way=gives_way.asked is not None):
                    _derive(case_id, gives_way)
            except foreground.GaveWay:
                gave_way, since = gave_way + 1, time.monotonic()
                continue
            except Exception as error:  # noqa: BLE001 - the case stays as it was, and says so; the next start tries again
                if _ended.is_set():
                    return False
                why = "memory" if _short_of_memory(error) else "failed"
                diagnostics.record("case_derivation_failed", error=error, case_id=case_id, code=why)
                with _guard:
                    if not unread:
                        _waiting[case_id] = why
                    _unread.discard(case_id)
                decision_queue.feed(case_id)  # the question of an open card ends, rather than wait on
                return False
            finally:
                _running = None
            with _guard:
                _waiting.pop(case_id, None)
                _unread.discard(case_id)
        # What waited for the case: the comparison of its books, its traced steps, and the 2+1.
        account_identity.read_waiting(case_id)
        if tracing.needs_refresh(case_id):
            tracing.refresh_later(case_id)
        decision_queue.source_changed(case_id)
        return True


def derive_again(case_id):
    """The user asks for a derivation that broke off: the case waits once more and is derived in the background. Whether
    there was one; a case that waits or is being derived is left alone."""
    with _guard:
        if _waiting.get(int(case_id)) not in ("memory", "failed"):
            return False
        _waiting[int(case_id)] = "pending"
    threading.Thread(target=settle, args=(int(case_id),), name="case-derivation", daemon=True).start()
    return True


def settle_all():
    """The background's turn: every case left at the opening and not tried yet, those that wait first."""
    with _guard:
        cases = [*sorted(case_id for case_id, why in _waiting.items() if why == "pending"), *sorted(_unread)]
    if cases:
        from .services import imports
        imports._await_first_screen()
    for case_id in cases:
        settle(case_id)


def stop(timeout=0.0):
    """The program closes: the case being derived ends unwritten at its next statement, and none is begun. Whether none
    is being derived any more, after at most ``timeout`` seconds."""
    _ended.set()
    if _running is not None:
        threading.Thread(target=_interrupt, name="case-derivation-stop", daemon=True).start()
    until = time.monotonic() + timeout
    while _running is not None:
        if time.monotonic() >= until:
            return False
        time.sleep(0.02)
    return True


def _interrupt():
    # One that finds the thread between two statements is lost: again, until it has ended.
    while (running := _running) is not None and _ended.is_set():
        db.interrupt(running)
        time.sleep(0.02)
