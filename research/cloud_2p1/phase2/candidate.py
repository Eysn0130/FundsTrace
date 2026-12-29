"""Opt-in entry point for a controlled synthetic FundsTrace application.

The public input is an original upload, a complete list of already registered
books, or the whole bank window. The caller cannot provide a proposed field,
a payment to fold, a preferred rival, amounts to allocate, votes or a SQL
statement. All authority remains in the application's current case.
"""
from contextlib import contextmanager
from dataclasses import dataclass
from functools import wraps
from hashlib import sha256
from threading import RLock

from . import composition, intake
from .engine import require


@dataclass(frozen=True)
class Result:
    case: int
    domain: str
    sources: tuple
    receipt: object


def _serial(fn):
    """Serialize one application client. Never hold DuckDB's lock over an HTTP call."""
    @wraps(fn)
    def call(self, *args, **kwargs):
        with self._lock:
            require(self.open, "application closed")
            composition.controlled()
            return fn(self, *args, **kwargs)
    return call


def _existing(case, raw, name, *, exclusive=False):
    """Repeat only an exact registration, never silently consume a second book as the first."""
    from app import db
    from app.services import imports
    intake.validate_upload(case, raw, name)
    digest = sha256(raw).hexdigest()
    with db._lock:
        require(not db.q_raw("""select 1 from import_sessions where case_id=?
                                and stage in ('parsing','importing')""", [case]), "import in progress")
        rows = db.q_raw("""select o.source_id, o.batch_id, s.sha256, s.filename
                           from import_source_operations o
                           join evidence_sources e using(case_id, source_id, batch_id)
                           join import_sessions s on s.case_id=o.case_id and s.import_id=o.source_id
                           where o.case_id=? and o.active and e.active""", [case])
        active = db.q_raw("select 1 from import_source_operations where case_id=? and active", [case])
        require(len(active) == len(rows), "incomplete registration")
        prior = [r for r in rows if r["sha256"] == digest]
        require(len(prior) <= 1, "duplicate registration")
        if exclusive:
            require(len(prior) == len(rows), "another original already active")
        if prior:
            row, = prior
            require(row["filename"] == name, "same original under another name")
            src = intake.Source(case, row["source_id"], str(row["batch_id"]), digest)
            state = imports._source_session(case, src.upload)
            require(state["stage"] == "done" and state["sha256"] == digest, "registration changed")
            with imports._source(state, snapshot=True) as stream:
                require(stream.read() == raw, "original mismatch")
            return src


class Candidate:
    def __init__(self, client):
        composition.controlled()
        self.client = client
        self._lock = RLock()
        self.open = True

    @_serial
    def create_case(self):
        return intake.new_case(self.client)

    @_serial
    def register(self, case, raw, name):
        """Register an ordinary original only when the native preview authorizes automatic intake."""
        existing = _existing(case, raw, name)
        if existing:
            return existing
        view = intake.preview(self.client, case, raw, name)
        if view.get("automatic") is not True:
            return
        return intake.commit(self.client, case, view, raw)

    @_serial
    def register_window(self, case, raw, name):
        """Ask FundsTrace to determine the account during import of this single original."""
        existing = _existing(case, raw, name, exclusive=True)
        owner = intake.window_owner(raw)
        if existing:
            require(intake.automatic_owner(case, owner), "missing native automatic owner")
            return existing
        view = intake.preview(self.client, case, raw, name)
        if view.get("automatic") is not True:
            return
        return intake.commit(self.client, case, view, raw, window=True)

    @_serial
    def map_direction(self, case, raw):
        """Apply a complete explicit-before rule. A refusal leaves the preview for normal review."""
        from app import db
        from . import columns
        existing = _existing(case, raw, "deposit.csv", exclusive=True)
        if existing:
            prior = self.read(case, "direction")
            require(prior and prior.sources == (existing,), "not a direction decision")
            return prior
        view = intake.preview(self.client, case, raw, "deposit.csv")
        if view.get("automatic") is not True:
            return
        grant = columns.offer(case, view)
        if not grant:
            return
        require(grant.source == sha256(raw).hexdigest(), "different upload")
        with db.transaction():
            after = columns.adopt(case, view, grant)
            require(after.get("automatic") is True, "repreview requires confirmation")
        source = intake.commit(self.client, case, after, raw)
        return Result(case, "direction", (source,), columns.read(case, source.upload))

    @_serial
    def same_payment(self, case, originals):
        """Read an existing native pair or settle an unresolved group with every competing credit."""
        from . import issuer, ordinary, scopes
        intake.case_id(case)
        require(isinstance(originals, (tuple, list)), "book list")
        sources = tuple(originals)
        scope = scopes.get(case, issuer.POLICY)
        if scope:
            if sources == scope.sources:
                return self.read(case, "issuer")
            return
        prior = ordinary.pair(case, sources)
        if prior:
            return Result(case, "issuer", sources, prior)
        grant = issuer.offer(case, sources)
        if not grant:
            return
        issuer.adopt(case, grant)
        return Result(case, "issuer", sources, issuer.read(case))

    @_serial
    def mixed_allocation(self, case, original, ids, manifest):
        """Require the automatically recognized main account of this synthetic case."""
        from . import routes, scopes
        intake.case_id(case)
        for values in (ids, manifest):
            require(isinstance(values, (list, tuple)) and len(values) <= 24
                    and all(type(v) is str and len(v) <= 128 for v in values), "window identifiers")
        scope = scopes.get(case, routes.POLICY)
        if scope:
            if (original,) == scope.sources and tuple(ids) == scope.ids and tuple(manifest) == scope.manifest:
                return self.read(case, "window")
            return
        grant = routes.offer(case, original, tuple(ids), tuple(manifest))
        if not grant:
            return
        routes.adopt(case, grant)
        return Result(case, "window", (original,), routes.read(case))

    @_serial
    def trace_window(self, case, original, ids, manifest):
        """Request the full ledger. Use ordinary rules or the strictly scoped mixed allocation."""
        from . import ordinary, scopes
        extended = self.mixed_allocation(case, original, ids, manifest)
        if extended:
            return extended
        scope = scopes.get(case, ordinary.POLICY)
        if scope:
            if scope.sources == (original,) and scope.ids == tuple(ids) and scope.manifest == tuple(manifest):
                return self.read(case, "window")
            return
        grant = ordinary.offer(case, original, ids, manifest)
        if grant:
            return Result(case, "window", (original,), ordinary.adopt(case, grant))

    @_serial
    def read(self, case, domain):
        """Reconstruct the supported extension from the application, without a campaign journal."""
        from app import db
        from . import columns, issuer, ordinary, routes, scopes
        intake.case_id(case)
        if domain == "direction":
            entries = db.q_raw("""select o.source_id,o.batch_id
                                  from import_source_operations o join evidence_sources e
                                  using(case_id,source_id,batch_id)
                                  where o.case_id=? and o.active and e.active""", [case])
            if not entries:
                return
            require(len(entries) == 1, "choose a single original")
            row, = entries
            upload = row["source_id"]
            from app.services import imports
            registered = imports._source_session(case, upload)
            source = intake.Source(case, upload, str(row["batch_id"]), registered["sha256"])
            return Result(case, domain, (source,), columns.read(case, upload))
        require(domain in ("issuer", "window"), "unknown domain")
        policy = issuer if domain == "issuer" else routes
        scope = scopes.get(case, policy.POLICY)
        if scope:
            return Result(case, domain, scope.sources, policy.read(case))
        if domain == "window":
            native = scopes.get(case, ordinary.POLICY)
            if native:
                return Result(case, domain, native.sources, ordinary.read(case))
        else:
            sources = ordinary.active_sources(case)
            pair = ordinary.pair(case, sources)
            if pair:
                return Result(case, domain, sources, pair)

    @_serial
    def withdraw(self, case, source):
        intake.case_id(case)
        require(isinstance(source, intake.Source) and source.case == case, "case changed")
        from app.services import imports
        require(imports._source_session(case, source.upload)["sha256"] == source.digest, "source changed")
        return intake.checked(source.withdraw(self.client))


@contextmanager
def session(folder):
    """Start with composition.create() or reopen its private directory in a new interpreter."""
    with composition.application(folder, policy="combined") as client:
        candidate = Candidate(client)
        try:
            yield candidate
        finally:
            with candidate._lock:
                candidate.open = False
