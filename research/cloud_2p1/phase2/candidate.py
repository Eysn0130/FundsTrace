"""Opt-in entry point for a controlled synthetic FundsTrace application.

The public input is an original upload, a complete list of already registered
books, or the whole bank window. The caller cannot provide a proposed field,
a payment to fold, a preferred rival, amounts to allocate, votes or a SQL
statement. All authority remains in the application's current case.
"""
from contextlib import contextmanager
from dataclasses import dataclass
from hashlib import sha256

from . import composition, intake
from .engine import require


@dataclass(frozen=True)
class Result:
    case: int
    domain: str
    sources: tuple
    receipt: object


class Candidate:
    def __init__(self, client):
        composition.controlled()
        self.client = client
        self.open = True

    def _active(self):
        require(self.open, "application closed")
        composition.controlled()

    def create_case(self):
        self._active()
        return intake.new_case(self.client)

    def register(self, case, raw, name):
        """Register an ordinary original only when the native preview authorizes automatic intake."""
        self._active()
        view = intake.preview(self.client, case, raw, name)
        if view.get("automatic") is not True:
            return
        return intake.commit(self.client, case, view, raw)

    def map_direction(self, case, raw):
        """Apply a complete explicit-before rule. A refusal leaves the preview for normal review."""
        from app import db
        from . import columns
        self._active()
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

    def same_payment(self, case, originals):
        """Extend only an unresolved mirror group, retaining every competing credit."""
        from . import issuer
        self._active()
        sources = tuple(originals)
        grant = issuer.offer(case, sources)
        if not grant:
            return
        issuer.adopt(case, grant)
        return Result(case, "issuer", sources, issuer.read(case))

    def mixed_allocation(self, case, original, ids, manifest):
        """The main account must already be designated in this synthetic case."""
        from . import routes
        self._active()
        grant = routes.offer(case, original, tuple(ids), tuple(manifest))
        if not grant:
            return
        routes.adopt(case, grant)
        return Result(case, "window", (original,), routes.read(case))

    def read(self, case, domain):
        """Reconstruct the supported extension from the application, without a campaign journal."""
        from app import db
        from . import columns, issuer, routes, scopes
        self._active()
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

    def withdraw(self, case, source):
        self._active()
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
            candidate.open = False
