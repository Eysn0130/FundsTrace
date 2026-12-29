"""Case-scoped native controls, with original narratives left verbatim in both books.

Never installed for the comparison, DSH, frozen replay, or any user case. Only the disposable
application root below can add an attested original to the standard rules' pending inventory.
"""
from contextlib import contextmanager
import re

from app import analysis_snapshot, db, event_resolution, ledger_navigation as ledger, mirror_pairs
from app.services import tracing
from app.services.decisions import evidence_pair, trace_route

from .. import composition, fresh, intake, issuer, material, routes, scopes
from ..inventory import Incomplete, check_flows, digest, ensure, inventory
from . import challenge

PAIR = "registered_event_and_narrative_v1"
WINDOW = "registered_window_and_narrative_v1"
PENDING = routes.REASON
GONE = routes.STALE


def covered(report, current, sample):
    ensure(report["source"]==sample.identity() and report["physical_rows"]==len(current.cells)
           and current.originals==sample.originals(), "not bound to physical records")
    # Positive vocabulary for this artificial interchange. An unknown suffix cannot
    # neutralize a reversal or authorize a new transaction type.
    for cells in current.cells.values():
        ensure(re.fullmatch(r"(?:(?:个人|企业|网上|手机|网银|银行|柜面|本行|跨行|普通|电子|实时|代发|"
                            r"汇款|汇入|汇出|转账|转入|转出|划款|来账|入账|付款|收款|支付|结算|合同|货款|"
                            r"工资|尾款|账款|款项|薪资|服务款|采购款|首款|定金|预付|结清| )+)", cells[-1]),
               "unverified narrative")


def event(case,sources):
    current = inventory(case,sources)
    sample = fresh.Sample("issuer",tuple(o.data for o in current.originals))
    assessment = challenge.inspect(sample)
    claim = assessment["conclusion"]
    ensure(claim["claim"]=="event" and 3<=len(current.cells)<=evidence_pair.MAX_ITEMS,"unresolved event")
    covered(assessment,current,sample)
    observations = check_flows(case,current,"issuer")
    ids = frozenset(observations)
    payer,receiver = (current.id(claim[key]) for key in ("payer","receiver"))
    excluded = {current.id(position) for position in assessment["evidence"]["exclude"]}
    ensure(excluded==ids-{payer,receiver} and len(excluded)==len(ids)-2, "unaccounted rival")
    rows = evidence_pair.load(case,sorted(ids))
    source = evidence_pair.originals(case,rows.records)
    refs = event_resolution.declared_references(case,sorted(ids))
    ensure(source and set(source)==set(refs)==ids,"missing source or event declaration")
    for key, position in current.by_id.items():
        locator,_,cells = source[key]
        actual = current.cells[position]
        ensure(locator["source_id"]==sources[position[0]].upload and locator["source_row"]==position[1]
               and cells==material._cells(current,position) and
               refs[key]=={challenge.REGISTER:{actual[11]}} and mirror_pairs._evident_serial(actual[7]),
               "wrong original or declared scope")
    candidates = {r["id"]:r for r in mirror_pairs._rule_candidates(case)}
    ensure(set(candidates)==ids and not mirror_pairs._precision(case,list(candidates.values()))
           and not db.q_raw("select 1 from mirror_decisions where case_id=?",[case]),"incomplete native group")
    for other in ids-{payer}:
        ensure(mirror_pairs._meets("120s",candidates[payer],candidates[other])
               and mirror_pairs._rule_key(candidates[payer])==mirror_pairs._rule_key(candidates[other])
               and candidates[payer]["trade_time"]<=candidates[other]["trade_time"],"not an eligible competitor")
    scope = scopes.Scope(case,PAIR,tuple(sources),current.seal,digest(assessment))
    return issuer.Witness(scope,payer,receiver,ids)


def plan(case, sources, ids, manifest):
    raw, = sources
    current = inventory(case,sources)
    sample = fresh.Sample("window",(current.originals[0].data,),tuple(ids),tuple(manifest))
    report = challenge.inspect(sample)
    conclusion = report["conclusion"]
    ensure(conclusion["claim"]=="range","no complete range")
    covered(report,current,sample)
    table = check_flows(case,current,"window")
    ordered = [table[current.id((0,n))] for n in range(3,len(table)+2)]
    anchor = ordered[0]
    ensure(anchor["self_account"]==anchor["payee_account"] and
           anchor["self_account"] in tracing.main_accounts(case) and
           intake.automatic_owner(case,anchor["self_account"]) and len(ids)==len(ordered)
           and not any(db.q_raw(f"select 1 from {name} where case_id=?",[case]) for name in
                       ("mirror_pairs","trace_judgments")), "not an isolated owned ledger")
    proof = dict(opening=conclusion["opening"],kind="range",currency=conclusion["currency"],
                 joint=conclusion["joint"],targets=[
                     dict(row=n,id=ids[n-3],amount=a,bounds=b)
                     for n,(a,b) in enumerate(zip(report["evidence"]["debits"],conclusion["bounds"],strict=True),4)])
    scope = scopes.Scope(case,WINDOW,(raw,),current.seal,digest(report),tuple(ids),tuple(manifest))
    return scope,proof,ordered


def compete(result, ordered):
    expected = [entry["id"] for entry in ordered[1:]]
    ensure(not result.get("_currency_break") and (result["status"]=="pending" or routes._correspondence(result))
           and [int(r["id"]) for r in result["candidates"]]==expected,"incomplete candidate set")


@contextmanager
def install():
    composition.controlled()
    standard = mirror_pairs.proved
    previous, pending = ledger.proven,trace_route._PENDING

    def fold(case_id,held=frozenset(),apart=frozenset(),classes=None,reasons=None,census=None,
             withheld=None,*,proof_order=None,balance_conflicts=None,waiting=None):
        conflicts = set() if balance_conflicts is None else balance_conflicts
        unresolved = set() if withheld is None else withheld
        native = standard(case_id,held,apart,classes,reasons,census,unresolved,
                          proof_order=proof_order,balance_conflicts=conflicts,waiting=waiting)
        if native or held or apart or conflicts or not unresolved:
            return native
        bound = scopes.get(case_id,PAIR)
        if not bound:
            return native
        try:
            witness = event(case_id,bound.sources)
            group = classes or mirror_pairs._Classes(case_id)
            ensure(bound==witness.scope and witness.ids==unresolved and not group.retired
                   and not group.members and not any(group.reversals), "changed group")
            live = {r["id"]:r for r in mirror_pairs._rule_candidates(case_id,group.books)}
            ensure(live.keys()==witness.ids and not (mirror_pairs.reused_numbers(case_id,flow_ids=sorted(live))
                                                     & witness.ids), "overlapping reference")
        except Incomplete:
            return native
        ends = [(group.rep(k),(False,live[k]["trade_time"])) for k in (witness.payer,witness.receiver)]
        return mirror_pairs._keeping([("120s",*ends)],group)

    def allocate(case_id,account,anchor,direction):
        native = previous(case_id,account,anchor,direction)
        bound = scopes.get(case_id,WINDOW) if direction=="target" else None
        if not bound:
            return native
        if not db.q_raw("select 1 from flow_sources where case_id=? and source_id=? and source_row=2 and flow_id=?",
                        [case_id,bound.sources[0].upload,int(anchor["id"])]):
            return native
        try:
            issued,_,ordered = plan(case_id,bound.sources,bound.ids,bound.manifest)
            ensure(bound==issued and int(anchor["id"])==ordered[0]["id"] and account==ordered[0]["self_account"],
                   "not bound to principal")
            compete(native,ordered)
        except Incomplete:
            return {**native,"status":"pending","rule":GONE,"rows":[]}
        # Proximity and an amount subset never justify ownership. Keep the real
        # direct_result path in charge of the complete, original-backed proof.
        return {**native,"status":"pending","rule":PENDING,"rows":[]}

    mirror_pairs.proved = fold
    ledger.proven = allocate
    trace_route._PENDING = pending|{PENDING}
    try:
        yield
    finally:
        mirror_pairs.proved = standard
        ledger.proven,trace_route._PENDING = previous,pending


def offer(case,sources,sample):
    composition.controlled()
    with db._lock,ledger.one_reading():
        try:
            ensure(sample.kind in ("issuer","window") and len(sources)==len(sample.bodies)
                   and tuple(s.digest for s in sources)==tuple(sample.identity()["digests"]),
                   "foreign source")
            revision = analysis_snapshot.revision(case)
            if sample.kind=="issuer":
                ensure(not scopes.get(case,PAIR),"already adopted")
                witness = event(case,sources)
                issuer._pending(case,witness)
                issued = witness.scope
            else:
                ensure(not scopes.get(case,WINDOW) and not db.q_raw(
                    "select 1 from trace_requests where case_id=?",[case]),"trace exists")
                issued,proof,ordered = plan(case,sources,sample.ids,sample.manifest)
                anchor = ordered[0]
                compete(ledger.proven(case,anchor["self_account"],anchor,"target"),ordered)
                live = trace_route._originals(case,revision,ordered)
                ensure(live and live.material,"no original window")
                routes._match(trace_route.rule_result(case, live),proof,ordered)
            ensure(revision==analysis_snapshot.revision(case),"stale registration")
            return scopes.Grant(revision,issued)
        except Incomplete:
            return None


def read(case,sample):
    composition.controlled()
    bound = scopes.get(case, PAIR if sample.kind=="issuer" else WINDOW)
    ensure(bound and list(s.digest for s in bound.sources)==sample.identity()["digests"],"changed source")
    if sample.kind=="issuer":
        verified = event(case,bound.sources)
        links = {verified.payer,verified.receiver}
        pairs = db.q_raw("select * from mirror_pairs where case_id=?",[case])
        ensure(verified.scope==bound and len(pairs)==2 and {r["flow_id"] for r in pairs}==links and
               all({r["flow_id"],r["peer_id"]}==links and r["kept_id"] in links and r["rule"]=="120s"
                   for r in pairs) and len({r["kept_id"] for r in pairs})==1,"unverified fold")
        visible = mirror_pairs.rule_pairs(case,sorted(verified.ids))
        ensure(set(visible)==links and all(r["same_serial"] and "参考号相同" in r["statement"]
                                            for r in visible.values()),"unexplained fold")
        return sorted(links)
    scope,proof,rows = plan(case,bound.sources,sample.ids,sample.manifest)
    ensure(scope==bound,"wrong census")
    anchor = rows[0]["id"]
    receipt = tracing.route_receipt(case,0,anchor,reread=True)
    ensure(receipt and receipt["actor"]=="rule" and receipt["pending_reason"]==PENDING and
           db.q_raw("select flow_id from tracked_flows where case_id=?",[case])==[dict(flow_id=anchor)]
           and not db.q_raw("select 1 from trace_pending where case_id=?",[case]),"unsettled or drawn interval")
    routes._match(receipt,proof,rows)
    return proof


def adopt(case,sample,permit):
    from app.main import BulkTrackIn,track_bulk
    from contextlib import ExitStack
    composition.controlled()
    with ExitStack() as stack:
        if sample.kind=="issuer":
            stack.enter_context(db.case_headroom("pair_decision",case))
            stack.enter_context(tracing.following(case))
            stack.enter_context(db._lock)
        stack.enter_context(db.transaction())
        ensure(isinstance(permit,scopes.Grant) and permit.scope.case==case and
               permit.revision==analysis_snapshot.revision(case)
               and offer(case,permit.scope.sources,sample)==permit,"stale ledger grant")
        scopes.bind(permit.scope)
        if sample.kind=="issuer":
            ensure(mirror_pairs.rebuild(case),"no fold")
            analysis_snapshot.invalidate(case,refresh_source_index=False)
        else:
            anchor = inventory(case,permit.scope.sources).id((0,3))
            reply = track_bulk(BulkTrackIn(case_id=case,flow_ids=[anchor],direction="target",
                                          x=len(sample.ids)-1,expected_ids=[]))
            ensure(reply["ok"] and len(reply["detail"])==1 and reply["detail"][0]["reason"]=="range",
                   "no confirmed interval")
        return read(case,sample)
