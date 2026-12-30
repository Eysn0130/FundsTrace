"""Process-isolated synthetic ledger upgrade comparison.

Use --make once on the starting revision, then --from-seed for each
comparison. The latter always works on a new copy. --resume reopens
only an interrupted or completed copy of this benchmark. Run with
python -B -m benchmarks.upgrade_open in a standalone process. Reports
contain aggregate measurements only, never names, paths or source text.
"""
from __future__ import annotations

import argparse
from collections import Counter
from contextlib import contextmanager
from decimal import Decimal
import json
import os
from pathlib import Path
import shutil
import sys
import threading
import time

from .runner import require
from . import upgrade_books as fixture, upgrade_cards, upgrade_dense

KIND = "synthetic-upgrade-021-v1"


def _rss():
    if sys.platform.startswith("linux"):
        import resource
        return resource.getrusage(resource.RUSAGE_SELF).ru_maxrss * 1024


def _values():
    return time.perf_counter(), time.process_time(), time.thread_time()


def _delta(a, b):
    return [round(y-x, 6) for x, y in zip(a, b)]


def _role():
    # Never include a worker name, which may contain a source ID.
    name = threading.current_thread().name
    if name in {"MainThread", "trace-refresh", "ledger-identity"}:
        return name
    if name.startswith("import-"):
        return "import"
    if "reread" in name:
        return "reread"
    return "other"


_LOCK_SITES = {
    ("app.services.imports", "_progress"): "receipt_poll",
    ("app.services.imports", "_report_committed"): "receipt_publish",
    ("app.services.imports", "recover_interrupted"): "P6",
    ("app.services.imports", "_run"): "import",
    ("app.services.imports", "_withdraw_batch"): "withdraw",
    ("app.services.upgrade_reread", "_record_count"): "budget_count",
    ("app.account_identity", "_written"): "ledger_lease",
    ("app.services.upgrade_reread", "_mark_due"): "P5_due",
    ("app.services.upgrade_reread", "run_pending"): "P5",
    ("app.services.cases", "stats"): "stats",
    ("app.services.cases", "flows"): "page",
    ("app.account_identity", "_take_up"): "ledger_publish",
    ("app.account_identity", "_compared"): "ledger",
    ("app.analysis_snapshot", "reading"): "interactive_read",
    ("app.db", "read_snapshot"): "snapshot",
    ("app.db", "loop"): "checkpoint",
}


def _operation():
    """Attribute slow waits to a fixed label. Never record stack, paths,
    thread names, source IDs, arguments or any value of the case.
    """
    frame = sys._getframe(1)
    try:
        while frame:
            key = frame.f_globals.get("__name__"), frame.f_code.co_name
            if key in _LOCK_SITES:
                return _LOCK_SITES[key]
            frame = frame.f_back
        return "other"
    finally:
        del frame


def _watch_receipts(imports, read, log):
    """An interrupted report can change stage. Its original receipt
    and attempt must survive P6 byte for byte. Log only a count.
    """
    recover = imports.recover_interrupted

    def checked():
        previous = read("""select case_id,import_id,attempt,result_json from import_sessions
                      where stage='importing' and result_json is not null order by import_id""")
        result = recover()
        if previous:
            saved = read("""select case_id,import_id,attempt,result_json from import_sessions
                            where stage='done' and import_id in (select unnest(?::varchar[])) order by import_id""",
                         [[r["import_id"] for r in previous]])
            require(saved==previous, "Committed receipt changed during recovery")
        log.write("recovered_reports", count=len(previous))
        return result

    imports.recover_interrupted = checked


class _TimedRequests(dict):
    """Observe the initially empty FIFO in the isolated benchmark process.

    Its owner serializes update, deletion and clear under the queue guard.
    Do not log, take any other locks or alter the stored values there.
    A timer starts only when the request has actually been added. Removal
    happens even for a request the worker subsequently decides to skip.
    """

    def __init__(self):
        super().__init__()
        self.entered = {}
        self.local = threading.local()
        self.insertions = self.removals = self.cleared = self.joined = 0
        self.seconds = self.longest = 0.0

    def update(self, *args, **kw):
        additions = args[0] if len(args) == 1 and type(args[0]) is dict and not kw else dict(*args, **kw)
        super().update(additions)
        at = time.perf_counter()
        for case in additions:
            if case in self.entered:
                self.joined += 1
            else:
                self.entered[case] = at
                self.insertions += 1

    def __delitem__(self, case):
        super().__delitem__(case)
        at = time.perf_counter()
        begin = self.entered.pop(case, None)
        waited = None if begin is None else at - begin
        self.removals += 1
        if waited is not None:
            self.seconds += waited
            self.longest = max(self.longest, waited)
        self.local.last = (case, waited)

    def clear(self):
        self.cleared += len(self)
        super().clear()
        self.entered.clear()

    def delay(self, case):
        last = getattr(self.local, "last", None)
        self.local.last = None
        return last[1] if last and last[0] == case else None

    def counters(self):
        return {"inserted": self.insertions, "removed": self.removals, "cleared": self.cleared,
                "joined": self.joined, "waiting": len(self),
                "total_seconds": round(self.seconds, 6), "max_seconds": round(self.longest, 6)}


class Recorder:
    def __init__(self, path, interrupt):
        self.file = path.open("x", encoding="utf-8")
        self.start = _values()
        self.lock = threading.RLock()
        self.active = Counter()
        self.waiting = Counter()
        self.polls = {}
        self.visits = Counter()
        self.pages = Counter()
        self.rows = Counter()
        self.waits = {}
        self.stop = threading.Event()
        self.interrupt = interrupt
        self.requests = None
        self.retries = None
        self.after_first = 0
        self.comparisons = Counter()
        self.steps = 0

    def write(self, kind, **values):
        with self.lock:
            wall, cpu, _ = _delta(self.start, _values())
            event = dict(event=kind, wall=wall, cpu=cpu, rss=_rss(), **values)
            self.file.write(json.dumps(event, sort_keys=True, separators=(",", ":")) + "\n")
            self.file.flush()

    def follow(self):
        while not self.stop.wait(5):
            with self.lock:
                self.write("progress", active=+self.active, steps=self.steps,
                           waiting=len(self.requests) if self.requests is not None else None,
                           retries=self.retries, after_first=self.after_first, locks=self.waits,
                           acquiring=+self.waiting, polls=self.polls)

    def cut(self, where, visit):
        if self.interrupt in (where, f"{where}@{visit}"):
            self.write("interruption", stage=where, attempt=visit)
            os._exit(84)  # this benchmark child alone, leaving the actual journal for recovery

    @contextmanager
    def stage(self, label):
        with self.lock:
            self.active[label] += 1
            self.visits[label] += 1
            visit = self.visits[label]
            self.write("enter", stage=label, attempt=visit)
        self.cut("enter-"+label, visit)
        began = _values()
        error = None
        try:
            yield
        except BaseException as exc:
            error = type(exc).__name__
            raise
        finally:
            elapsed = _delta(began, _values())
            with self.lock:
                self.active[label] -= 1
                self.write("exit", stage=label, seconds=elapsed, error=error)
            if error is None:
                self.cut("exit-"+label, visit)

    def observe(self, target, name, stage, *, once=False, shape=None):
        fn = getattr(target, name, None)
        if fn is None:
            return

        def observed(*a, **kw):
            if once:
                setattr(target, name, fn)
            with self.stage(stage):
                result = fn(*a, **kw)
                if shape:
                    size = shape(result)
                    if size is not None:
                        self.write("size", stage=stage, n=size)
                return result

        setattr(target, name, observed)

    def watch_lock(self, lock, label):
        if lock is None or not hasattr(lock, "__dict__"):
            return
        take = lock.acquire
        summary = self.waits[label] = [0, 0.0, 0.0]

        def acquire(*a, **kw):
            if lock._is_owned():
                return take(*a, **kw)
            role = _role()
            with self.lock:
                self.waiting[role+"."+label] += 1
            start = time.perf_counter()
            try:
                result = take(*a, **kw)
            finally:
                elapsed = time.perf_counter()-start
                with self.lock:
                    self.waiting[role+"."+label] -= 1
            with self.lock:
                summary[0] += 1
                summary[1] += elapsed
                summary[2] = max(summary[2], elapsed)
                if elapsed >= .05:
                    self.write("lock", stage=label, role=role, operation=_operation(),
                               elapsed=round(elapsed, 6), acquired=bool(result))
            return result

        lock.acquire = acquire

    def poll(self, job, elapsed):
        phases = {"等待写入":"wait", "核对历史流水":"history", "写入流水":"write", "核对原件":"source",
                  "核对账户":"keys", "核对同笔":"events", "保存回执":"receipt", "核对同一本账":"ledger",
                  "更新追踪":"trace"}
        if job["stage"] == "importing":
            require(job["result"] is None and not job.get("member_results"), "Premature completion")
        label = phases.get(job["message"], "other")
        with self.lock:
            if label not in self.polls:
                self.write("poll_phase", phase=label)
            current = self.polls.setdefault(label,[0,0.0,0.0])
            current[0] += 1
            current[1] += elapsed
            current[2] = max(current[2],elapsed)

    def watch_queue(self, ledger):
        # Only install before a worker exists and before the first
        # request. Other implementations must not claim a zero wait.
        pending = getattr(ledger, "_pending", None)
        if type(pending) is dict and not pending and getattr(ledger, "_worker", None) is None:
            self.requests = ledger._pending = _TimedRequests()

    def report_start(self, case):
        waited = self.requests.delay(case) if self.requests is not None else None
        if waited is None:
            self.write("unmeasured_queue")
        else:
            self.write("queue", waited=round(waited, 6), retries=self.retries)

    def queue_counts(self):
        return self.requests.counters() if self.requests is not None else None

    def watch_restarts(self, ledger):
        """Count a rejected comparison separately from another legitimate read.

        The local reader runs _read_case a second time if a witness moves.
        Its other retry is queued when the two _written checks disagree.
        Do not infer either event from a second visit after an import.
        Older implementations without these boundaries report no metric.
        """
        if not all(hasattr(ledger, method) for method in ("_read", "_read_case", "_written")):
            return
        self.retries = 0
        read, attempt, check = ledger._read, ledger._read_case, ledger._written
        local = threading.local()

        def retry(reason):
            with self.lock:
                self.retries += 1
                self.write("restart", reason=reason)

        def reading(case, *a, **kw):
            previous = getattr(local, "reading", None)
            local.reading = {"case": case}
            try:
                return read(case, *a, **kw)
            finally:
                local.reading = previous

        def comparing(case, *a, **kw):
            state = getattr(local, "reading", None)
            if state and state["case"] == case:
                if "checks" in state:
                    retry("support")
                state["checks"] = []
            return attempt(case, *a, **kw)

        def written(case, *a, **kw):
            result = check(case, *a, **kw)
            state = getattr(local, "reading", None)
            if state and state["case"] == case and "checks" in state:
                checks = state["checks"]
                if len(checks) < 2:
                    checks.append(result)
                    if len(checks) == 2 and checks[0] != checks[1]:
                        retry("revision")
            return result

        ledger._read, ledger._read_case, ledger._written = reading, comparing, written

    def watch_pages(self, core):
        """Count successful calls and lengths only. Never serialize a page."""
        if core is None:
            return

        def watch(name, fn):
            def measured(page, *args):
                result = fn(page, *args)
                with self.lock:
                    self.pages[name] += 1
                    self.rows[name] += len(page)
                return result
            return measured

        for key in ("account_forms", "ledger_index_page"):
            if hasattr(core, key):
                setattr(core, key, watch(key, getattr(core, key)))
        factory = getattr(core, "StatementScan", None)
        if factory:
            class Counted:
                def __init__(self, *args):
                    scan = factory(*args)
                    self.extend = watch("statement_scan", scan.extend)
                    self.finish = scan.finish

            core.StatementScan = Counted

    def attach(self):
        from app import account_identity as ledger, db, event_resolution, evidence_resolution
        from app import same_side_pairs, mirror_pairs, source_ledger
        from app.services import imports, upgrade_reread, tracing
        _watch_receipts(imports, db.q_raw, self)
        self.watch_lock(db._lock, "writer")
        self.watch_lock(getattr(db, "_loans", None), "memory")
        self.observe(db, "con", "open_database", once=True)
        steps = (
            (imports, "_run", "commit_worker"),
            (imports, "recover_interrupted", "P6_receipts"),
            (imports, "wait_resumed", "P6_wait"),
            (imports, "before_startup_identity", "identity_wait_for_screen"),
            (upgrade_reread, "_mark_due", "P5_due"),
            (upgrade_reread, "run_pending", "P5_worker"),
            (upgrade_reread, "_snapshot", "P5_snapshot"),
            (upgrade_reread, "reread_case", "P5_reread"),
            (upgrade_reread, "_lost_payments", "P5_loss"),
            (upgrade_reread, "_diff", "P5_diff"),
            (evidence_resolution, "ensure_card_projection", "card_projection"),
            (event_resolution, "ensure_bank_projection", "bank_projection"),
            (same_side_pairs, "ensure", "same_side_ensure"),
            (same_side_pairs, "backfill", "number_cells"),
            (same_side_pairs, "rebuild", "same_side_rebuild"),
            (mirror_pairs, "ensure", "mirror_ensure"),
            (mirror_pairs, "rebuild", "mirror_rebuild"),
            (ledger, "ensure_all", "queue_identities"),
            (db, "_migrate", "migration"),
            (db, "_migrate_source_operations", "source_operations"),
            (source_ledger, "refresh_index", "index_refresh"),
            (source_ledger, "_refresh_stale", "stale_index"),
            (source_ledger, "refresh_cards", "card_index"),
            (ledger, "read_now", "postcommit_identity"),
            (ledger, "_take_up", "identity_publish"),
            (ledger, "refresh", "identity_store"),
            (tracing, "refresh_all", "trace_refresh"),
        )
        for module, name, stage in steps:
            self.observe(module, name, stage)

        def sizes(result):
            if isinstance(result, tuple):
                return [len(x) for x in result if isinstance(x, (dict, list, tuple, set))]
            if isinstance(result, (dict, list, set)):
                return len(result)

        for name in ("_candidates", "_groups", "_alike_in_two_books", "_number_or_party", "_numbered", "_two_numbers",
                     "_links", "_shared_numbers", "_numbers_apart", "_halves", "_dated", "_two_ended",
                     "_one_account", "_half_timed", "_marked_otherwise", "_run_alike", "_copied_rows",
                     "_one_number_under_two", "_one_number_written_two_ways", "_resolve"):
            self.observe(same_side_pairs, name, "side"+name, shape=sizes)
        for name in ("_coinciding", "_joined", "_leg_folds", "_references"):
            self.observe(ledger, name, "ledger"+name, shape=sizes)
        from importlib.util import find_spec
        if find_spec("app.mirror_candidates"):
            from app import mirror_candidates, account_keys
            self.observe(mirror_candidates.Roster, "may_meet", "mirror_domain", shape=int)
            self.observe(mirror_candidates, "_sparse", "mirror_shortlist", shape=sizes)
            self.observe(account_keys, "refresh", "account_keys")
            self.observe(account_keys, "_refresh_spellings", "account_spellings")
            self.observe(account_keys, "_refresh_partials", "account_partials")
            if find_spec("app.financial_membership"):
                from app import financial_membership
                self.observe(financial_membership, "unmapped", "unmapped_keys", shape=bool)
            self.observe(account_keys, "_possible_partials", "account_wildcard", shape=bool)
            self.observe(ledger, "_marked_print", "ledger_marks")
            if find_spec("app.own_transfers"):
                from app import own_transfers
                self.observe(own_transfers, "refresh", "internal_transfers")
                self.observe(own_transfers, "_find", "internal_read")
                self.observe(own_transfers, "_facts", "internal_stamps")
                self.observe(own_transfers, "_reported", "internal_reports")
            if find_spec("app.listed_books"):
                from app import listed_books
                self.observe(listed_books, "_disputed", "reference_competition")
                self.observe(listed_books, "fingerprint", "reference_stamps")
            self.observe(ledger, "_sources", "ledger_sources")
        self.observe(ledger, "_print", "ledger_digest")
        if find_spec("app.statement_offsets"):
            from app import statement_offsets
            self.observe(statement_offsets, "ensure", "return_upgrade")
            self.observe(statement_offsets, "refresh", "return_check", shape=bool)
            self.observe(statement_offsets, "_register", "return_register", shape=bool)
            self.observe(statement_offsets, "_candidates", "return_windows", shape=lambda ids: len(ids)//4)
            self.observe(statement_offsets, "_pairs", "return_pairs", shape=len)
        if find_spec("app.statement_questions"):
            from app import statement_questions
            self.observe(statement_questions, "_collect", "weak_collect")
            self.observe(statement_questions, "_issued", "weak_issued")
            self.observe(statement_questions, "scopes", "statement_scope",
                         shape=lambda scopes: [None if owners is None else len(owners) for owners in scopes])
        if find_spec("app.booking_clocks"):
            from app import booking_clocks
            self.observe(booking_clocks, "compare", "booking_clocks", shape=sizes)
            self.observe(booking_clocks, "_slots", "booking_slots", shape=lambda slots: [len(slots), sum(map(len, slots))])
        if hasattr(ledger, "_step"):
            step = ledger._step

            def progress(*args, **kw):
                self.steps += 1
                return step(*args, **kw)

            ledger._step = progress
        self.watch_queue(ledger)
        compare = ledger._compared

        def compare_once(case, *a, **kw):
            with self.lock:
                if self.comparisons[case]:
                    self.after_first += 1
                self.comparisons[case] += 1
            with self.stage("identity_compare"):
                return compare(case, *a, **kw)

        ledger._compared = compare_once
        self.watch_restarts(ledger)
        read = ledger._read

        def compared(case, *a, **kw):
            if threading.current_thread().name != "ledger-identity":
                with self.stage("synchronous_identity"):
                    return read(case, *a, **kw)
            self.report_start(case)
            with self.stage("identity_worker"):
                return read(case, *a, **kw)

        ledger._read = compared
        if hasattr(db, "case_derivation") or "app.case_derivation" in sys.modules:
            from app import case_derivation
            for name in ("at_opening", "_derive", "settle_all"):
                self.observe(case_derivation, name, "derived_"+name)


def _fixtures(variant, width=0):
    if variant in upgrade_dense.MODES:
        return upgrade_dense.tables(variant, width)
    if variant == "range":
        return []
    rows = fixture.extended() if variant == "long" else fixture._statement()
    return fixture._exports(rows)[:1]


def _register(client, case, pair, log):
    url = f"/api/v1/cases/{case}/imports"
    view = client.post(url+"/preview", files={"file": pair}).raise_for_status().json()
    command = {"mode": view["mode"], "mapping": view["mapping"], "mark_accounts": []}
    if ready := view.get("ready_evidence") or view.get("layout_review"):
        command["ready_revision"] = ready["revision"]
    path = url + "/" + view["import_id"]
    client.post(path+"/commit", json=command).raise_for_status()
    committed = time.monotonic()
    deadline = committed + 30
    while time.monotonic() < deadline:
        start = time.perf_counter()
        job = client.get(path).raise_for_status().json()
        finished = time.monotonic()
        log.poll(job, time.perf_counter()-start)
        if job["stage"] in ("done", "error"):
            require(job["stage"] == "done", "Synthetic registration failed")
            # A status read begun in time can itself block past the deadline.
            # The recorder can itself wait for a lock; timestamp the
            # decoded result before recording any of its diagnostics.
            log.write("receipt", observed=round(finished-committed, 6), late=finished > deadline)
            return "late" if finished > deadline else None
        time.sleep(.01)
    log.write("receipt_deadline", seconds=30, observed=round(time.monotonic()-committed, 6))
    # The test still fails. Observe a late durable receipt separately, so
    # the subsequent upgrade experiment has its own starting condition.
    for thread in threading.enumerate():
        if thread.name.startswith("import-"):
            thread.join(120)
    job = client.get(path).raise_for_status().json()
    observed = round(time.monotonic()-committed, 6)
    log.write("postcheck", finished=job["stage"] == "done", observed=observed)
    require(job["stage"] == "done", "Synthetic registration missed 30s and did not drain")
    log.write("receipt", observed=observed, late=True)
    return "late"


def _finish(case, log):
    from app import account_identity, db
    from app.services import tracing, upgrade_reread
    with log.stage("drain"):
        for thread in threading.enumerate():
            if thread.name == "trace-refresh":
                thread.join(7200)
                require(not thread.is_alive(), "Startup trace work unfinished")
        upgrade_reread.wait_idle(7200)
        worker = getattr(upgrade_reread, "_worker", None)
        require(worker is None or not worker.is_alive(), "Reread unfinished")
        require(account_identity.wait_idle(7200), "Identity work unfinished")
        pending = account_identity.unread(case) is not None
        stale = tracing.needs_refresh(case)
        # Same-side and ledger receipts are separate authorities.
        current = db.q_raw("""select policy, recheck is not null recheck from ledger_identity_state
                              where case_id=?""", [case])
        approved = len(current) == 1 and current[0]["policy"] == account_identity.POLICY and not current[0]["recheck"]
        p5 = db.q_raw("select state,count(*) n from case_rereads where case_id=? group by state", [case])
        from app import same_side_pairs
        sides = db.q_raw("select policy from same_side_state where case_id=?", [case])
        fresh = len(sides) == 1 and sides[0]["policy"] == same_side_pairs.POLICY
        log.write("published", pending=pending, stale_trace=bool(stale), identity_current=approved, side_current=fresh,
                  reread={row["state"]: row["n"] for row in p5})
        require(fresh, "Same-side policy unfinished")
        require(approved and not pending, "Empty queue without an applied ledger")
        require(not stale, "Trace revision unfinished")


def _make(client, spec, log):
    from app import db, account_identity
    from .large_ledger import _fixture, with_supports
    with log.stage("create"):
        con = db.con()
        case = con.execute("insert into cases(name) values ('SYN upgrade 021') returning id").fetchone()[0]
        for pair in _fixtures(spec["variant"], spec.get("width", 0)):
            if _register(client, case, pair, log) == "late":
                spec["late"] = True
                log.write("missed", seconds=30)
            account_identity.ensure_all()
            require(account_identity.wait_idle(60), "Prior registration unfinished")
            require(account_identity.unread(case) is None, "Prior ledger failed")
        if spec["background"]:
            generate = with_supports if spec["tied"] else _fixture
            batch = generate(con, case, spec["background"], tied=spec["tied"])
            if spec.get("indexed"):
                upgrade_cards.decorate(con, case, batch, spec["background"])
            spec["batch"] = batch
        spec["case"] = case
        db.x("checkpoint")
    log.write("created", rows=spec["background"] + (2*spec["width"] if spec["variant"] in upgrade_dense.MODES
                                                      else len(_fixtures(spec["variant"]))*88))


def _program(identity):
    """An anonymous program cannot reuse a previous build's derived
    data or frozen requests. Refuse to time it as a repeat opening.
    """
    stamp = identity.load()
    require(isinstance(stamp, dict), "Missing benchmark application identity")
    value = stamp.get("sources")
    require(isinstance(value, str) and len(value)==64 and all(c in "0123456789abcdef" for c in value)
            and stamp==identity.build_manifest(), "Mismatched benchmark application identity")
    return value


def _ownership(links, payments):
    """A permutation of two equal amounts must not pass the tally."""
    position = {row["id"]: (row["source_row"]-2)%44 for row in links}
    require(all(position.get(row["kept"])==position[row["id"]] for row in links),
            "Representative belongs to another posting")
    require({row["id"] for row in links if row["id"]==row["kept"]}==set(payments),
            "Representative is not its own posting")


def _range_postings(case, batch, count, log, *, indexed=False):
    """Check the ordinary financial selection of every unrelated observation.

    The raw ledger and its original positions are checked separately. Keep
    this projection narrow for the same two-GiB database budget.
    """
    from app import db, funds_projection
    source, params = upgrade_cards.projection(case, batch, count, indexed=indexed)
    check, = db.q_raw(funds_projection.cte(source, unique=True, totals=True)+"""
        select count(*) n,count(distinct id) ids,
            count(*) filter(where moved_ or (fact_status,observation_count) is distinct from ('unresolved',1)
                or fact_rep_id is not null
                or (amount,currency,balance) is distinct from
                   (observation_amount,observation_currency,observation_balance)) bad
            from ordinary_facts where background_""", params)
    log.write("background_postings", **check)
    require(check["n"]==check["ids"]==count and not check["bad"], "Unrelated financial postings changed")


def _verify(case, client, spec, log):
    from app import db, same_side_pairs
    from .large_ledger import controls
    with log.stage("verify"):
        count = spec["background"]
        stats = client.get(f"/api/v1/cases/{case}/stats").raise_for_status().json()
        if spec["variant"] in upgrade_dense.MODES:
            return upgrade_dense.verify(case, client, spec, log, stats)
        totals = {r["currency"]: Decimal(r["amount"]) for r in stats["amount_totals"]}
        base = controls(count)
        extras = stats["flows"] - count
        expected = {key: Decimal(value) for key, value in base.items()}
        if spec["variant"] != "range":
            rows = fixture.extended() if spec["variant"] == "long" else fixture._statement()
            active = _statement(case, spec["variant"])
            require(len(active)==1, "Missing or repeated original")
            links = db.q_raw("""select l.source_id,r.source_row,f.id,f.trade_time,f.self_account,f.payer_account,f.payee_account,
                     l.source_row ordinal_,l.disposition,r.disposition recorded_,op.batch_id registered_,f.batch_id,
                     f.amount,f.balance,f.currency,coalesce(f.trade_no,'') serial,coalesce(fold.kept_id,f.id) kept
                from flow_sources l join import_records r on r.case_id=l.case_id and r.source_id=l.source_id and r.record_no=l.source_row
                join import_source_operations op on op.case_id=l.case_id and op.source_id=l.source_id and op.active
                join flows f on f.case_id=l.case_id and f.id=l.flow_id
                left join fact_fold_members fold on fold.case_id=l.case_id and fold.flow_id=l.flow_id
                where l.case_id=? and f.self_account in (?,?)""", [case, fixture.ACCOUNT, fixture.THIRD])
            require(len({v["source_id"] for v in links}) == 1 and sorted(v["source_row"] for v in links) == list(range(2,90)),
                    "Missing physical posting")
            owners = {v["id"] for v in links}
            require(len(owners)==88 and all(v["kept"] in owners for v in links),
                    "Missing observation or unrelated representative")
            reps = {}
            for v in links:
                require((v["source_id"],v["batch_id"],v["registered_"],v["ordinal_"],v["disposition"],v["recorded_"]) ==
                        (active[0]["source_id"],active[0]["batch_id"],active[0]["batch_id"],v["source_row"]-1,
                         "imported","imported"), "Incorrect original or ordinal")
                at, i = divmod(v["source_row"]-2, 44)
                owner = (fixture.ACCOUNT, fixture.THIRD)[at]
                moment, peer, direction, amount, balance, number = rows[i]
                src, dst = (owner, peer) if direction=="借" else (peer, owner)
                require((v["self_account"],v["trade_time"],v["amount"],v["balance"],v["serial"],v["currency"],
                         v["payer_account"],v["payee_account"]) == (owner,moment,amount,balance,number,"CNY",src,dst),
                        "An observation differs from its source")
                require(reps.setdefault(v["kept"], (i, amount)) == (i,amount), "Two payments folded as one")
            require(len(reps)==extras, "Effective count differs from representative set")
            _ownership(links, reps)
            expected["CNY"] = expected.get("CNY", Decimal(0))+sum(n for _,n in reps.values())
        require(totals == expected, "Per-currency error")
        questions = same_side_pairs.undecided_count(case)
        log.write("truth", observations=stats["funds"]["observation_count"], flows=stats["flows"],
                  payments=extras, questions=questions, totals={key:str(value) for key,value in totals.items()},
                  confirmed=stats["funds"]["confirmed_event_count"],
                  exposure=stats["funds"]["count"], exact=extras==(0 if spec["variant"]=="range" else 44))
        require(stats["funds"]["observation_count"]==count+(0 if spec["variant"]=="range" else 88),
                "Mismatched number of observations")
        if count:
            _background(case, spec, log)
            with log.stage("effective_check"):
                _range_postings(case, spec["batch"], count, log, indexed=bool(spec.get("indexed")))
            if spec.get("indexed"):
                with log.stage("supported_truth"):
                    upgrade_cards.verify(case, spec, log)
        require(not stats["funds"]["confirmed_event_count"]
                and stats["funds"]["count"]=={"lower":0, "upper":stats["flows"]},
                "Unexpected confirmation or exposure")
        if extras==(0 if spec["variant"]=="range" else 44):
            require(not questions, "Outstanding question in a supported book")
    return extras


def _background(case, spec, log, *, with_journal=False):
    # Independently reconstruct all untouched fields by record ordinal. No
    # hash or aggregate is accepted in lieu of per-position comparisons.
    from app import db
    tied = spec["tied"]
    clock = ("timestamp '2041-01-01 00:00:01.125' + to_seconds(i - if(i%96<52 and i%4<3,i%4,0))"
             if tied else "timestamp '2041-01-01 00:00:01' + to_seconds(i)")
    running = ("9000000000.00-sum(price) over(partition by sender,denom order by i rows unbounded preceding)"
               if tied else "null")
    [check] = db.q_raw(f"""
      with numbered as (
        select *,row_number() over(order by id)-1 i from flows where case_id=? and batch_id=?),
      truth as (
        select *, 'SYN-'||cast((i%8192)//4 as varchar)||'-' prefix_,
          if(i%28>=24,'USD','CNY') denom, [1000.11,999.99,999.01,8.02][i%4+1] price
        from numbered),
      owners as (
        select *,prefix_||['A','B','C','B'][i%4+1] sender,prefix_||['B','C','A','D'][i%4+1] receiver
        from truth),
      expected as (select *,{running} after_ from owners)
        select count(*) n,count(*) filter(where
            trade_time_utc is not null or trade_time_original is not null or trade_time_offset is not null or
            (trade_time,trade_no,payer_account,payee_account,self_account,amount,balance,currency,
             payer_name,payee_name,self_name,summary,channel) is distinct from
            ({clock},'SYN-NO-'||i,sender,receiver,sender,price,after_,denom,
             'SYN payer '||sender,'SYN recipient '||receiver,'SYN payer '||sender,'SYN sale','SYN transfer')) bad
        from expected""", [case,spec["batch"]])
    log.write("background", **check)
    require(check["n"]==spec["background"] and not check["bad"], "Unrelated ledger rows changed")
    if tied or with_journal:
        _journal(case, spec, log)


def _journal(case, spec, log):
    """Sheets in the tied case restart at row 2. The P5 chat fixture
    has a single sheet. Reconstruct both from the independent ordinal.
    """
    from app import db
    count = spec["background"]
    width = 100_000 if spec["tied"] else count
    source = f"SYN-range-{case}-{spec['batch']}"
    [check] = db.q_raw("""with numbers as (
         select id,row_number() over(order by id) n from flows where case_id=? and batch_id=?)
         select count(*) n,count(distinct numbers.id) ids,count(*) filter(where
              (l.source_id,l.source_row,r.source_row,r.member_path,r.record_key,l.disposition,r.disposition,
               o.active,o.batch_id) is distinct from
              (?,n,(n-1)%?+2,'SYN range '||((n-1)//?),'SYN-row-'||n,'imported','imported',true,?)) bad
           from numbers left join flow_sources l on l.case_id=? and l.flow_id=numbers.id
           left join import_records r on r.case_id=l.case_id and r.source_id=l.source_id and r.record_no=l.source_row
           left join import_source_operations o on o.case_id=l.case_id and o.source_id=l.source_id""",
        [case, spec["batch"], source, width, width, spec["batch"], case])
    log.write("background_links", **check)
    require(check["n"] == check["ids"] == count and not check["bad"], "Unrelated source links changed")
    [sizes] = db.q_raw("""select
        (select count(*) from import_records where case_id=? and source_id=?) records,
        (select count(*) from flow_sources where case_id=? and source_id=?) links""", [case, source, case, source])
    require(sizes["records"] == sizes["links"] == count, "Unexpected extra source records")
    members = db.q_raw("""select member_path,row_count from import_members
        where case_id=? and source_id=?""", [case, source])
    expected = [(f"SYN range {i//width}", min(count-i, width)) for i in range(0, count, width)]
    require(sorted(tuple(r.values()) for r in members) == sorted(expected), "Source sheet boundaries changed")


def _statement(case, variant):
    """The exact original, identified by its synthetic bytes, never by a filename."""
    from hashlib import sha256
    from app import db
    [(_, payload)] = _fixtures(variant)
    return db.q_raw("""select s.source_id,o.batch_id from import_sources s
            join import_source_operations o using(case_id,source_id)
            where s.case_id=? and s.sha256=? and o.active""", [case, sha256(payload).hexdigest()])


def _recovered(case, spec, log):
    """On a crash the old or new statement must be present in its entirety.
    Select the independently specified expected rows after P6 has drained.
    """
    operation, variant = spec["intent"]
    active = _statement(case, variant)
    require(len(active) <= 1, "An interrupted operation repeated")
    spec["variant"] = variant if active else "range"
    committed = bool(active) == (operation == "append")
    log.write("recovery", operation=operation, committed=committed)
    del spec["intent"]


def _first_totals(spec, summary):
    """The first usable total can precede identity publication. An
    interrupted edit may be on either side of its atomic commit.
    """
    if spec["variant"] in upgrade_dense.MODES:
        return {}
    from .large_ledger import controls
    base = spec["background"]
    funds = summary["funds"]
    observed = funds["observation_count"]-base
    listed = summary["flows"]-base
    allowed = (0, 88) if spec.get("intent") else ((0,) if spec["variant"]=="range" else (88,))
    require(observed in allowed and listed in ((44, 88) if observed else (0,)),
            "Incomplete first ledger publication")
    if listed==88 and "ledgers_unread" in summary and not summary["ledgers_unread"]:
        require(summary.get("undecided_groups")==[{"currency": "CNY", "count":44}],
                "Unexplained duplicate exposure")
    totals = {unit: Decimal(value) for unit, value in controls(base).items()}
    if listed:
        totals["CNY"] = totals.get("CNY", Decimal(0)) + Decimal("12813.00")*(listed//44)
    actual = summary["amount_totals"]
    require(len(totals)==len(actual) and all(totals.get(r["currency"])==Decimal(r["amount"]) for r in actual)
            and len({r["currency"] for r in actual})==len(actual), "Incorrect first total")
    require(funds["confirmed_event_count"]==0 and funds["count"]=={"lower":0, "upper":base+listed},
            "Incorrect first exposure")
    return {"observations": base+observed, "totals": {unit:str(total) for unit, total in totals.items()},
            "confirmed":0, "exposure": funds["count"],
            "questions":sum(group["count"] for group in summary.get("undecided_groups", []))}


def _open(client, spec, log, *, edit=None, mark=None):
    from app import db, account_identity
    from app.services import imports
    case = spec["case"]
    imports.expect_first_screen()
    with log.stage("lifespan"):
        client.__enter__()
    try:
        with log.stage("first_list"):
            client.get("/").raise_for_status()
            opening = {"X-FundsTrace-Opening": "table-v1"}
            cases = client.get("/api/cases", headers=opening).raise_for_status().json()
            require(any(int(c["id"]) == case for c in cases), "Missing case")
        with log.stage("first_totals"):
            answer = client.get("/api/stats", params={"case_id": case})
            if answer.status_code == 200:
                summary = answer.json()
                log.write("initial", state_supplied="ledgers_unread" in summary,
                          unread=summary.get("ledgers_unread"), count=summary.get("flows"),
                          **_first_totals(spec, summary))
            else:
                log.write("deferred", status=answer.status_code)
                require(answer.status_code==409, "Error reading case totals")
        with log.stage("first_page"):
            page = client.get(f"/api/v1/cases/{case}/flows", headers=opening,
                              params={"granularity": "observations", "page_size": 20})
            if page.status_code == 200:
                payload = page.json()
                require(len(payload["items"])==min(20,payload["total"]), "Incomplete first page")
                log.write("page", records=payload["total"])
            else:
                log.write("deferred", status=page.status_code)
                require(page.status_code==409, "Error reading ledger page")
        with log.stage("first_status"):
            status = client.get("/api/graph/ledgers-unread", params={"case_id": case})
            if status.status_code == 200:
                log.write("indication", unread=status.json().get("ledgers_unread") is not None)
            else:
                log.write("status_code", status=status.status_code)
        _finish(case, log)
        with db.read_lock():
            params = db.q_raw("""select current_setting('memory_limit') budget,
                       current_setting('threads') threads, current_setting('temp_directory')='' no_spill""")[0]
            log.write("settled", steps=log.steps, locks=log.waits, retries=log.retries, after_first=log.after_first,
                      queue=log.queue_counts(), **params)
        if edit is None and spec.get("intent"):
            _recovered(case, spec, log)
        payments = _verify(case, client, spec, log)
        if edit is not None:
            operation, variant = edit
            require(not spec.get("intent"), "Reopen the interrupted copy first")
            require(spec["background"] > 0 and variant in ("short", "long"), "Expected a mixed range")
            before = _statement(case, variant)
            if operation == "append":
                require(not before and payments == 0 and spec["variant"] == "range", "Expected the old range alone")
            else:
                require(len(before) == 1 and spec["variant"] == variant and payments == 44,
                        "Refuse withdrawal of an unverified statement")
            # The copied seed keeps its own failure and this run reports
            # late_seed. A fresh operation has a separate registration clock.
            spec.pop("late", None)
            spec["intent"] = edit
            mark(spec)
            with log.lock:
                log.comparisons.clear()
                log.write("new_write", operation=operation)
            with log.stage(operation+"_statement"):
                if operation == "append":
                    if _register(client, case, _fixtures(variant)[0], log) == "late":
                        spec["late"] = True
                        log.write("missed", seconds=30)
                    spec["variant"] = variant
                else:
                    client.delete(f"/api/batches/{before[0]['batch_id']}", params={"case_id":case}).raise_for_status()
                    spec["variant"] = "range"
            _finish(case, log)
            with db.read_lock():
                require(len(_statement(case, variant)) == int(operation=="append"), "Unexpected support count")
            payments = _verify(case, client, spec, log)
            del spec["intent"]
        return payments
    finally:
        client.__exit__(None,None,None)


def _args():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--store", type=Path, required=True)
    p.add_argument("--report", type=Path, required=True)
    mode = p.add_mutually_exclusive_group(required=True)
    mode.add_argument("--make", action="store_true")
    mode.add_argument("--from-seed", type=Path)
    mode.add_argument("--resume", action="store_true")
    p.add_argument("--variant", choices=["short", "long", "range", *upgrade_dense.MODES], default="short")
    p.add_argument("--width", type=int, default=0)
    p.add_argument("--background", type=int, default=0)
    p.add_argument("--tied", action="store_true")
    p.add_argument("--indexed", action="store_true",
                   help="Add sparse cards to a new tied synthetic journal with a supported legacy profile")
    edit = p.add_mutually_exclusive_group()
    edit.add_argument("--append", choices=["short", "long"])
    edit.add_argument("--withdraw", action="store_true")
    p.add_argument("--reference", action="store_true")
    p.add_argument("--interrupt")
    return p.parse_args()


def _store(opts):
    path = opts.store.resolve()
    marker = "upgrade-021.json"
    indexed = getattr(opts, "indexed", False)
    require(not indexed or (opts.make and opts.tied and opts.variant == "range"),
            "Indexed generation requires a new tied range")
    if opts.make:
        require(0<=opts.background<=1_600_000 and (opts.variant=="range") == bool(opts.background),
                "Choose one statement or a nonempty range")
        require((opts.variant in upgrade_dense.MODES) == bool(opts.width) and 0 <= opts.width <= 390000,
                "Dense cases require a width")
        path.mkdir(mode=0o700)
        spec = dict(kind=KIND, background=opts.background, variant=opts.variant, tied=opts.tied, width=opts.width)
        if indexed:
            spec["indexed"] = upgrade_cards.KIND
        return path, spec
    src = path if opts.resume else opts.from_seed.resolve()
    spec = json.loads((src/marker).read_text(encoding="utf-8"))
    require("indexed" not in spec or (spec["indexed"] == upgrade_cards.KIND and spec["tied"] and spec["background"]),
            "Unknown synthetic card fixture")
    require(spec.get("kind")==KIND and (src/"data").is_dir() and not any(p.is_symlink() for p in src.rglob("*")),
            "Expected an isolated synthetic store")
    if not opts.resume:
        require(src not in path.parents, "Copies must be outside the original")
        path.mkdir(mode=0o700)
        shutil.copytree(src/"data", path/"data")
        (path/marker).write_text(json.dumps(spec),encoding="utf-8")
    return path,spec


def main():
    opts = _args()
    require(not (opts.append or opts.withdraw) or opts.from_seed, "Writes require a new, disposable copy")
    root,spec = _store(opts)
    edit = (("append",opts.append) if opts.append else ("withdraw",spec["variant"]) if opts.withdraw else None)
    recovering = bool(spec.get("intent"))

    def mark(current):
        temp = root/"next.json"
        with temp.open("x",encoding="utf-8") as fp:
            json.dump(current,fp)
        temp.replace(root/"upgrade-021.json")

    for key in tuple(os.environ):
        if key.startswith(("FUNDS_TRACE_", "FUND_")):
            del os.environ[key]
    os.environ.update(FUND_DATA_DIR=str(root/"data"), MPLCONFIGDIR=str(root/"mpl"),
                      FUNDS_TRACE_NATIVE="0" if opts.reference else "1", FUND_DB_LOCK_CHECKS="raise",
                      FUNDS_TRACE_LICENSE_SECRET="synthetic-benchmark-key-not-for-use")
    for var in ("OPENBLAS_NUM_THREADS","OMP_NUM_THREADS","POLARS_MAX_THREADS","RAYON_NUM_THREADS"):
        os.environ[var] = "1"
    from fastapi.testclient import TestClient
    from app import main as application, db, native, account_identity, same_side_pairs, code_identity
    from app.services import upgrade_reread
    require(db.DB_PATH.resolve().is_relative_to(root), "Expected isolated database")
    require(db.DB_PATH.exists()!=opts.make, "Unexpected database state")
    program = _program(code_identity)
    client = TestClient(application.app)
    log = Recorder(opts.report, opts.interrupt)
    core = getattr(native, "core", native.module)
    require((core is None) == opts.reference, "Mismatched native configuration")
    require(core is None or core.SOURCES==code_identity.native_sources(), "Mismatched native program")
    log.write("revision", program=program, identity=account_identity.POLICY, side=same_side_pairs.POLICY,
              generation=upgrade_reread.REREAD_GENERATION, native=core is not None,
              digest=core.SOURCES if core else None,
              size=spec["background"], tied=spec["tied"], variant=spec["variant"], width=spec.get("width",0),
              late_seed=spec.get("late", False), indexed=bool(spec.get("indexed")))
    log.watch_pages(core)
    log.attach()
    monitor = threading.Thread(target=log.follow,daemon=True)
    monitor.start()
    try:
        if opts.make:
            if spec["variant"] != "range":
                with client:
                    upgrade_reread.wait_idle(30)
                    require(upgrade_reread._running is None, "Initial reread did not end")
                    _make(client, spec, log)
            else:
                _make(client, spec, log)
        else:
            excess = _open(client, spec, log, edit=edit, mark=mark)
        client.close()
        db.close()
        if opts.make or edit or recovering:
            mark(spec)
        require(not opts.interrupt, "Requested interruption point was never reached")
        log.write("closed", calls=log.visits, locks=log.waits, polls=log.polls, retries=log.retries,
                  after_first=log.after_first, queue=log.queue_counts(), native_pages=log.pages, native_rows=log.rows)
        if opts.make or edit:
            require(not spec.get("late"), "Synthetic registration still pending after 30s")
        if not opts.make and spec["variant"] not in upgrade_dense.MODES:
            require(excess==(0 if spec["variant"]=="range" else 44), "Disputed effective count")
    except BaseException as exc:
        log.write("failure", error=type(exc).__name__)
        raise
    finally:
        log.stop.set()
        monitor.join()
        log.file.close()


if __name__ == "__main__":
    main()
