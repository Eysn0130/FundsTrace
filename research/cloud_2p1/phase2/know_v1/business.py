"""Single-client opt-in root for verified interchange writes in controlled cases.

Product APIs persist and reconstruct the results. The case table retains ONLY source
material and preview references. No reader obtains a financial conclusion from it.
"""
from dataclasses import asdict, replace
import json

from app import analysis_snapshot, db

from .. import candidate, columns, columns_audit, intake, issuer, issuer_audit, ordinary, postings
from .. import readback, routes, routes_audit, scopes
from ..engine import require
from ..fresh import binary, digest
from . import interchange, validation


def sources(prior):
    items = [prior["source"]] if "source" in prior else prior["sources"]
    return tuple(intake.Source(**v) for v in items)


def denied(operation, expected):
    try:
        operation()
    except ValueError as e:
        if str(e) in expected:
            return
        raise
    raise ValueError("invalid grant accepted")


def challenge(case, live, issued):
    for field, invalid in (("material", ""), ("activation", ""), ("proof", ""), ("case", case.number+1)):
        denied(lambda: case.confirm(live, replace(issued, **{field:invalid})), {"obsolete application authority"})
    with db.transaction():
        analysis_snapshot.invalidate(case.number, refresh_source_index=False)
    denied(lambda: case.confirm(live, issued), {"obsolete application authority"})
    next_one, _ = case.issue(live)
    require(replace(next_one, revision=issued.revision) == issued, "more than revision changed")
    return next_one


def repeat(app, case, sample, existing):
    number = case.number
    if sample.kind == "direction":
        result = app.map_direction(number, sample.bodies[0])
    elif sample.kind == "issuer":
        accepted = tuple(app.register(number, raw, f"book{i}.csv") for i,raw in enumerate(sample.bodies))
        require(accepted == existing and not app.same_payment(number, accepted[:1]), "missing rival")
        result = app.same_payment(number, accepted)
    else:
        record = app.register_window(number, sample.bodies[0], "matching.csv")
        require((record,) == existing and not app.trace_window(number, record, sample.ids, sample.manifest[:-1]),
                "missing debit")
        result = app.trace_window(number, record, sample.ids, sample.manifest)
    require(result and result.sources == existing and result == app.read(number, sample.kind), "non-idempotent")


def read(app, case, prior, projection):
    sample = projection.sample
    require(case.inspect() == projection, "physical evidence changed")
    inputs = sources(prior)
    case.intake(projection, inputs)
    reconstructed = app.read(case.number, sample.kind)
    require(reconstructed and reconstructed.sources == inputs and prior["case"] == case.number, "unbound result")
    independent = readback.normalize(app.client, prior, sample)
    require(independent == validation.proposal(projection), "readback diverges from raw proof")
    return independent


class Business:
    def __init__(self, app, case, live):
        require(type(app) is candidate.Candidate and app.open, "closed or wrong application")
        self.app, self.case, self.live = app, case, live
        self.n = case.number
        self.c = app.client
        self.inputs = ()

    def bind(self, permit, staged=None):
        projection = self.case.confirm(self.live, permit, self.inputs, staged)
        require(self.projection == projection, "changed projection")

    def register(self, permit, name, *, window=False):
        self.bind(permit)
        raw = self.projection.sample.bodies[len(self.inputs)]
        view = intake.preview(self.c, self.n, raw, name)
        require(view.get("automatic") is True, "unapproved projected import")
        self.bind(permit, view["import_id"])
        source = intake.commit(self.c, self.n, view, raw, window=window)
        self.inputs += (source,)
        renewed, unchanged = self.case.issue(self.live, self.inputs)
        require(replace(renewed, revision=permit.revision) == permit and unchanged == self.projection,
                "changed renewal")
        return renewed

    def direction(self, permit):
        proof, raw = self.projection, self.projection.sample.bodies[0]
        self.bind(permit)
        view = intake.preview(self.c, self.n, raw, "deposit.csv")
        require(view.get("automatic") is True, "manual projected import")
        self.bind(permit, view["import_id"])
        grant = columns.offer(self.n, view)
        require(grant is not None and grant.source == digest(raw), "no full direction proof")
        columns_audit.refuse(lambda: columns.adopt(self.n+1, view, grant))
        columns_audit.refuse(lambda: columns.adopt(self.n, view, replace(grant, source="0"*64)))
        columns_audit.refuse(lambda: columns.adopt(self.n, view, replace(grant, last=grant.last-1)))
        try:
            with db.transaction():
                self.bind(permit, grant.upload)
                columns.adopt(self.n, view, grant)
                columns.read(self.n, grant.upload)
                raise columns_audit.Abort
        except columns_audit.Abort:
            pass
        require(columns.offer(self.n, view) == grant and not db.q_raw(
            "select 1 from import_column_decisions where import_id=? and position like '%:direction'",
            [grant.upload]), "rollback damaged decision state")
        with db.transaction():
            self.bind(permit, grant.upload)
            after = columns.adopt(self.n, view, grant)
            require(after.get("automatic") is True and after["mapping"]["direction"] == "本账借贷标记",
                    "manual projected mapping")
        columns_audit.refuse(lambda: columns.adopt(self.n, view, grant))
        self.bind(permit, grant.upload)
        source = intake.commit(self.c, self.n, after, raw)
        self.inputs = (source,)
        repeated = intake.checked(self.c.post(source.url + "/commit", json=intake.request(after)))
        require(repeated["started"] is False and self.case.inspect() == proof, "duplicate or drift")
        receipt = columns_audit.examine(self.c, source, raw)
        return dict(status="supported", source=asdict(source), proof=receipt, body=intake.request(after), case=self.n)

    def payment(self, permit):
        for i in range(len(self.projection.sample.bodies)):
            permit = self.register(permit, f"book{i}.csv")
        grant = issuer.offer(self.n, self.inputs)
        require(grant and not issuer.offer(self.n, self.inputs[:1]), "missing or partial competition proof")
        issuer_audit.refuse(self.n, replace(grant, revision=""))
        issuer_audit.refuse(self.n, replace(grant, scope=replace(grant.scope, seal="")))
        try:
            with db.transaction():
                self.bind(permit)
                issuer.adopt(self.n, grant)
                require(len(db.q_raw("select 1 from mirror_pairs where case_id=?", [self.n])) == 2,
                        "no provisional fold")
                raise issuer_audit.Abort
        except issuer_audit.Abort:
            pass
        require(scopes.get(self.n, issuer.POLICY) is None and not db.q_raw(
            "select 1 from mirror_pairs where case_id=?", [self.n]), "residual fold")
        with db._lock:
            self.bind(permit)
            issuer.adopt(self.n, grant)
        issuer_audit.refuse(self.n, grant)
        require(not issuer.offer(self.n, self.inputs), "duplicate issuer grant")
        observed, summary = issuer_audit.examine(self.c, self.projection.sample, self.inputs)
        require(len(summary["folds"]) == 1, "no product fold")
        return dict(status="supported", case=self.n, observed=observed, summary=summary,
                    sources=[asdict(s) for s in self.inputs], extended=True)

    def window(self, permit):
        permit = self.register(permit, "matching.csv", window=True)
        source, = self.inputs
        sample = self.projection.sample
        proof = json.loads(self.projection.witness)
        extension = routes.offer(self.n, source, sample.ids, sample.manifest)
        native = ordinary.offer(self.n, source, sample.ids, sample.manifest)
        require(bool(extension) != bool(native), "need one complete route")
        grant, domain = (extension, routes) if extension else (native, ordinary)
        routes_audit.refuse(self.n, replace(grant, revision=""))
        routes_audit.refuse(self.n, replace(grant, scope=replace(grant.scope, manifest=sample.manifest[:-1])))
        try:
            with db.transaction():
                self.bind(permit)
                domain.adopt(self.n, grant)
                raise routes_audit.Abort
        except routes_audit.Abort:
            pass
        require(all(scopes.get(self.n, rule.POLICY) is None for rule in (routes, ordinary)) and
                all(not db.q_raw(f"select 1 from {table} where case_id=?", [self.n]) for table in
                    ("trace_requests", "tracked_flows", "trace_pending")), "residual route")
        with db.transaction():
            self.bind(permit)
            domain.adopt(self.n, grant)
        routes_audit.refuse(self.n, grant)
        if native:
            _, links = routes_audit.movements(sample, source)
            routes_audit.track(self.c, self.n, next(iter(links)), len(links)-1)
        observed, bound = routes_audit.inspect(self.c, source, sample, proof)
        booked = postings.reconcile(self.c, sample.bodies[0], source)
        return dict(status="supported", extended=bool(extension), answer=observed, bound=bound, postings=booked,
                    **routes_audit.sidecar(sample), **routes_audit.scope(sample, source))

    def exercise(self):
        permit, self.projection = self.case.issue(self.live)
        sample = self.projection.sample
        permit = challenge(self.case, self.live, permit)
        action = {"direction":self.direction, "issuer":self.payment, "window":self.window}[sample.kind]
        result = action(permit)
        require(self.live() == permit.activation and self.inputs == sources(result), "expired during adoption")
        answer = read(self.app, self.case, result, self.projection)
        repeat(self.app, self.case, sample, self.inputs)
        require(answer == read(self.app, self.case, result, self.projection), "repeat changed money")
        return result, answer


def untouched(case):
    from ..last_reopen import CLEARED
    for table in (*CLEARED, "batches", "import_source_operations"):
        require(not db.q_raw(f"select 1 from {table} where case_id=?", [case.number]), "unexpected posting")


def application(app, case, registry=None):
    """The public exercise accepts only an enrolled case, never a provider, vote, entry or label."""
    packet = case.original()
    base = dict(case=asdict(case), kind=packet["kind"], packet=digest(binary(packet)))
    with case.authority(registry) as live:
        try:
            proof = case.inspect()
        except interchange.Withhold as failure:
            untouched(case)
            return dict(**base, authority=live(), reason=str(failure), answer={"status":"withheld"})
        coverage = json.loads(proof.ledger)
        cells = validation.physical(packet, proof.sample, coverage)
        result, answer = Business(app, case, live).exercise()
        return dict(**base, authority=live(), binding=proof.binding, coverage=coverage, cells=cells,
                    answer=answer, audit=result)


def restart(app, prior, stage, registry=None):
    from .origin import Case
    case = Case(**prior["case"])
    packet = case.original()
    require(stage in ("cold","revoked") and prior["packet"] == digest(binary(packet)), "source changed")
    with case.authority(registry) as live:
        require(live() == prior["authority"], "different catalog")
        if "reason" in prior:
            untouched(case)
            try:
                case.inspect()
            except interchange.Withhold as failure:
                require(str(failure) == prior["reason"], "withhold reason changed")
                return dict(status="withheld")
            raise ValueError("incompatible case changed result")
        projection = case.inspect()
        require(prior["binding"] == projection.binding, "cold authority changed")
        value = prior["audit"]
        sample = projection.sample
        domain = {"direction": columns_audit, "issuer":issuer_audit, "window":routes_audit}[sample.kind]
        if stage == "cold":
            require(read(app, case, value, projection) == prior["answer"], "cold result changed")
            repeat(app, case, sample, sources(value))
            require(read(app, case, value, projection) == prior["answer"], "cold repeat drift")
            return domain.cold(app.client, sample, value)
        terminal = domain.revoked(app.client, sample, value)
        require(app.read(case.number, sample.kind) is None, "still active")
        require(not db.q_raw("select 1 from import_source_operations where case_id=? and active", [case.number]),
                "withdrawal incomplete")
        return terminal
