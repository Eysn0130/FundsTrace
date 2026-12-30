"""One-use deterministic proof in a disposable synthetic application, never a shared installation."""
from contextlib import contextmanager
from contextvars import ContextVar
import json
from threading import RLock

from app import analysis_snapshot, db
from app.services import imports, import_column_decision as decisions
from app.services.decisions import import_agreement, import_queue as queue

from .. import columns,composition,intake
from ..engine import require
from ..fresh import binary,digest
from . import flag_guard as physical, opening_pair as algorithm

ACTIVE = ContextVar("ft2_opening_admission",default=None)
INSTALL = RLock()


def retained(case,upload,raw,stage):
    composition.controlled()
    row = imports._session(case,upload)
    require(row["stage"]==stage and row["mode"]=="B" and row["suffix"]==".csv" and
            int(row["case_id"])==case and row["size_bytes"]==len(raw)
            and row["sha256"]==digest(raw),"different retained source")
    with imports._source(row,snapshot=True) as original:
        require(original.read()==raw,"retained bytes changed")
    request = json.loads(row["request_json"])
    require(not decisions.frozen_readings(request) and not request.get("_table_overrides"),
            "unregistered reading")
    return row,request


def proof(raw):
    """Derive the column and grant record from scratch. Accept no externally supplied choice."""
    finding = algorithm.inspect(raw)
    require(finding.route=="opening" and finding.column in physical.FLAGS,"outside registration")
    evidence = json.loads(finding.proof)
    return dict(kind=queue.BALANCE_PROOF,version=algorithm.VERSION,source_sha256=digest(raw),
                rows=evidence["rows"],steps=evidence["steps"],amounts=evidence["amounts"],breaks=0,
                order=evidence["order"],rivals=1,fields=["direction"],evidence=evidence,
                columns=dict(amount=2,balance=4,balance_before=7,direction=finding.column))


def full_region(region,raw,record,*,mapped=False):
    template = physical.prepared(physical.read(raw))
    chosen = record["columns"]["direction"]
    expected = dict(template.decided)
    if mapped:
        require(chosen in physical.FLAGS and chosen not in expected, "different ready column")
        expected[chosen] = "direction"
    require(region and not region.outside and dict(region.decided)==expected
            and tuple(region.rows)==template.rows and dict(region.headings)==template.headings
            and {k:tuple(v) for k,v in region.cells.items()}==template.cells
            and record["rows"]==len(region.rows) and record["source_sha256"]==digest(raw)
            and region.timed==record["steps"] and region.doubted==0
            and not queue._direction_refusal(region,chosen,require_pair=True)
            and not import_agreement.withdrawn(queue._header_digest(region.headings),"direction",chosen),
            "different physical evidence or veto")


def live(permit,raw,region=None):
    case,upload = permit.case,permit.upload
    row,request = retained(case,upload,raw,"ready")
    require(not decisions.frozen(request) and permit.source==digest(raw) and
            analysis_snapshot.revision(case)==permit.analysis and
            queue._live(case,upload,permit.revision,permit.source),"stale scope")
    current = queue._whole_region(case,upload,permit.scope())
    candidate = proof(raw)
    full_region(current,raw,candidate)
    require((region is None or region==current) and permit.proof==columns._canonical(candidate)
            and queue._live(case,upload,permit.revision,permit.source)
            and analysis_snapshot.revision(case)==permit.analysis, "different live proof")
    return current,candidate,imports._table_profile(row)


def offer(case,view,raw):
    require(int(view["case_id"])==case and view.get("automatic") is True and view.get("ready_evidence")
            and not view["mapping"].get("direction"),"not a fresh automatic preview")
    upload = view["import_id"]
    layout = queue._layout(case,upload,view)
    require(layout and len(layout[3])==len(layout[4])==len(layout[6])==1,"unbound table")
    row,manifest,revision,members,_,_,regions = layout
    (member,heading),fields,*_ = regions[0]
    last = queue._region_ends(manifest,view["table_summary"]).get((member,heading))
    require(member==members[0]=="table.csv" and heading==1 and last==len(physical.read(raw))+1
            and set(fields).intersection(queue.RULE_FIELDS)=={"direction"},"unsupported scope")
    pin = columns.Offer(case,upload,analysis_snapshot.revision(case),revision,row["sha256"],
                        digest(binary(view)),member,last,tuple(sorted(fields)),columns._canonical(proof(raw)))
    region,_,profile = live(pin,raw)
    require(queue.balance_rule(region,fields,profile)==({},None),"existing native decision")
    return pin


@contextmanager
def scoped(permit,raw):
    """Synchronous only. Unmodified rule always has priority and other contexts see only that rule."""
    composition.controlled()
    with INSTALL:
        require(ACTIVE.get() is None,"nested installation")
        token = ACTIVE.set(permit)
        base = queue.balance_rule

        def decide(region,fields,profile):
            standard = base(region,fields,profile)
            if standard[0] or ACTIVE.get() is not permit or "direction" not in fields:
                return standard
            require(set(fields).intersection(queue.RULE_FIELDS)=={"direction"},"different field scope")
            # Nested checks of the previous guard must see the unchanged stock function.
            inactive = ACTIVE.set(None)
            try:
                _,candidate,current = live(permit,raw,region)
            finally:
                ACTIVE.reset(inactive)
            require(current==profile,"different import profile")
            return {"direction":candidate["columns"]["direction"]},candidate

        queue.balance_rule = decide
        try:
            yield
        finally:
            queue.balance_rule = base
            ACTIVE.reset(token)


def frozen(case,upload,raw,stage,pin):
    row,request = retained(case,upload,raw,stage)
    items = decisions.frozen(request)
    require(len(items)==1,"missing or extra column decision")
    item, = items
    record = item["decision"]
    candidate = proof(raw)
    chosen = candidate["columns"]["direction"]
    target = {k:v for k,v in pin.scope().items() if k!="region_fields"}
    headings = dict(enumerate(physical.HEADER,1))
    require(pin.case==case and pin.upload==upload and pin.proof==columns._canonical(candidate)
            and item["column"]==record["column"]==chosen and item["field"]==record["field"]=="direction"
            and item["decided_by"]=="rule" and item["basis"]==decisions.RULE and not item["model_suggested"]
            and record["admission"]=="auto" and record["first"]==[] and record["review"] is None
            and record["basis"]==queue.BALANCE_RULE and binary(record["scope"])==binary(target)
            and binary(record["proof"])==binary(candidate) and row["sha256"]==pin.source
            and record["header_sha256"]==queue._header_digest(headings)
            and record["heading_sha256"]==queue._heading_digest(headings[chosen])
            and not import_agreement.withdrawn(record["header_sha256"],"direction",chosen),
            "unverified automatic decision")
    return digest(binary(item))


def ready(case,view,raw,pin):
    """Use the normal staged rule and repreview, in one transaction with a live witness."""
    with db.transaction():
        require(isinstance(pin,columns.Offer) and pin.case==case and pin.upload==view["import_id"] and
                pin.view==digest(binary(view)) and pin.source==digest(raw)
                and pin.analysis==analysis_snapshot.revision(case) and
                queue._live(case,pin.upload,pin.revision,pin.source) and offer(case,view,raw)==pin,
                "stale application grant")
        current,candidate,profile = live(pin,raw)
        chosen = candidate["columns"]["direction"]
        prefix = pin.revision[:12]+":0:1"
        with scoped(pin,raw):
            actual = queue._balance_ruled(case,pin.upload,pin.revision,prefix,pin.scope(),
                                           current.headings,profile,region=current)
            require(actual=={"direction":chosen},"stage refused")
            refresh = queue._admit_rules(case,pin.upload,view,pin.revision,[prefix+":direction"])
        frozen(case,pin.upload,raw,"ready",pin)
        row,request = retained(case,pin.upload,raw,"ready")
        refresh["automatic"] = view.get("automatic") is True and not queue._waits(view,refresh,request)
        require(refresh.get("automatic") is True and refresh["import_id"]==pin.upload
                and refresh["mapping"]==json.loads(row["mapping_json"])
                and refresh["mapping"]["direction"]==physical.HEADER[chosen-1]
                and refresh["table_summary"]["accepted"]==candidate["rows"]
                and refresh["table_summary"].get("unresolved")==0,"partial or manual result")
        revision = refresh["ready_evidence"]["revision"]
        scope = dict(pin.scope(),preview_revision=revision)
        require(revision!=pin.revision and queue._live(case,pin.upload,revision,pin.source)
                and not queue._live(case,pin.upload,pin.revision,pin.source)
                and analysis_snapshot.revision(case)==pin.analysis, "unconfirmed preview transition")
        full_region(queue._whole_region(case,pin.upload,scope),raw,candidate,mapped=True)
        return refresh


class Session:
    """One isolated case, one original, one candidate and an invalidatable posting capability."""
    def __init__(self,client):
        self.client = client
        self.case = intake.new_case(client)
        self.pending = None
        self.closed = False
        self.lock = RLock()

    def preview(self,raw):
        with self.lock:
            require(not self.closed and self.pending is None,"inactive")
            self.closed = True
            require(algorithm.inspect(raw).route=="opening","outside opening policy")
            view = intake.preview(self.client,self.case,raw,"deposit.csv")
            self.pending = offer(self.case,view,raw)
            self.closed = False
            return view,self.pending

    def revoke(self):
        with self.lock:
            self.pending = None
            self.closed = True

    def post(self,view,raw,pin):
        with self.lock:
            require(not self.closed and pin is not None and self.pending is pin,"inactive")
            require(pin.view==digest(binary(view)) and pin.source==digest(raw),"different request")
            self.revoke()
            before = queue.balance_rule
            refreshed = ready(self.case,view,raw,pin)
            require(queue.balance_rule is before and ACTIVE.get() is None,"installation leaked")
            actual = refreshed["ready_evidence"]["revision"]
            scope = dict(pin.scope(),preview_revision=actual)
            full_region(queue._whole_region(self.case,pin.upload,scope),raw,proof(raw),mapped=True)
            stamp = frozen(self.case,pin.upload,raw,"ready",pin)
            require(analysis_snapshot.revision(self.case)==pin.analysis and
                    queue._live(self.case,pin.upload,actual,pin.source), "stale repreview")
            receipt = intake.commit(self.client,self.case,refreshed,raw)
            require(frozen(self.case,pin.upload,raw,"done",pin)==stamp, "different persisted decision")
            return refreshed,receipt,stamp
