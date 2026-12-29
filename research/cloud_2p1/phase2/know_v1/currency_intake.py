"""Explicit-unit intake for isolated synthetic payment books.

A unit check permits only a bounded import. It is never a payment match.
Use one session on a fresh controlled case. The caller retains the originals.
"""
from dataclasses import dataclass, field
import re
from threading import RLock

from ... import books
from .. import composition, intake
from ..engine import require
from ..fresh import digest

PROFILE = "ft2-explicit-payment-units/1"
SUPPORTED = frozenset({"CNY","USD"})
MONEY = re.compile(r"(0|[1-9][0-9]{0,14})\.[0-9]{2}")
DATE = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2} [0-9]{2}:[0-9]{2}:[0-9]{2}")


@dataclass(frozen=True)
class Finding:
    member: int
    row: int
    column: int
    reason: str


@dataclass(frozen=True)
class Check:
    sources: tuple
    positions: int
    issues: tuple
    version: str = PROFILE

    @property
    def status(self):
        return "withheld" if self.issues else "eligible_for_intake"


def inspect(bodies):
    """Read every row. Members are zero based, physical column and row numbers start at one."""
    from datetime import datetime
    require(type(bodies) is tuple and 1<=len(bodies)<=2 and all(
        type(b) is bytes and 0<len(b)<=2**21 for b in bodies),"unsupported source set")
    issues = []
    count = 0
    hashes = tuple(map(digest,bodies))
    if len(bodies)!=2:
        issues.append(Finding(1,0,0,"missing_source"))
    if len(set(hashes))!=len(hashes):
        issues.append(Finding(1,0,0,"repeated_source"))
    for member,body in enumerate(bodies):
        try:
            rows = body.decode("utf-8").split("\n")
        except UnicodeDecodeError:
            issues.append(Finding(member,0,0,"unsupported_encoding"))
            continue
        if rows[-1]=="":
            rows.pop()
        if not 2<=len(rows)<=101 or rows[0]!=",".join(books.HEADER):
            issues.append(Finding(member,1,0,"unbound_layout"))
            continue
        for number,line in enumerate(rows[1:],2):
            count += 1
            cells = line.split(",")
            if (len(cells)!=len(books.HEADER) or not line.isprintable() or '"' in line
                    or len(line.encode("utf-8"))>8192):
                issues.append(Finding(member,number,0,"malformed_row"))
                continue
            stamp,owner,peer,direction,amount,balance,unit = cells[:7]
            if unit not in SUPPORTED:
                issues.append(Finding(member,number,7,"missing_unit" if not unit else "unsupported_unit"))
            if not MONEY.fullmatch(amount) or amount=="0.00":
                issues.append(Finding(member,number,5,"invalid_amount"))
            if balance and not MONEY.fullmatch(balance):
                issues.append(Finding(member,number,6,"invalid_balance"))
            if direction not in ("借","贷"):
                issues.append(Finding(member,number,4,"invalid_direction"))
            if not (owner.startswith("SYN-") and peer.startswith("SYN-") and owner!=peer):
                issues.append(Finding(member,number,0,"incomplete_identity"))
            try:
                if not DATE.fullmatch(stamp):
                    raise ValueError
                datetime.fromisoformat(stamp)
            except ValueError:
                issues.append(Finding(member,number,1,"incomplete_clock"))
    return Check(hashes,count,tuple(issues))


@dataclass(frozen=True)
class Proposal:
    case: int
    revision: str
    check: Check
    originals: tuple = field(repr=False)


def mapping_evidence(evidence):
    terms = {"amount":5,"balance":6,"currency":7}
    for name,column in terms.items():
        matches = [entry for entry in evidence if entry.get("field")==name]
        require(len(matches)==1,"missing or competing column")
        item = matches[0]
        require(item["member_path"]=="table.csv" and str(item["header_row"])=="1"
                and str(item["column_index"])==str(column) and item["column"]==books.HEADER[column-1]
                and str(item["unit_factor"])=="1" and str(item["candidate_count"])=="1",
                "wrong monetary binding")


def reconcile(body,plan):
    from decimal import Decimal
    require(plan["mode"]=="B","unexpected mapping mode")
    mapping_evidence(plan["mapping_evidence"])
    lines = body.decode().splitlines()
    for n,(line,item,raw) in enumerate(zip(lines[1:],plan["records"],plan["rows"],strict=True),2):
        cells = line.split(",")
        require(item["member_path"]=="table.csv" and item["source_row"]==n
                and raw["_source_row"]==n-1 and item["reason_code"]=="transaction_valid"
                and item["disposition"]=="accepted" and not item["details"].get("currency_basis"),
                "unproved source row")
        require(raw["currency"]==cells[6] and type(raw["amount"]) is Decimal
                and raw["amount"]==Decimal(cells[4])
                and ((not cells[5] and raw["balance"] is None) or
                     (cells[5] and type(raw["balance"]) is Decimal and raw["balance"]==Decimal(cells[5]))),
                "altered monetary value")
    return len(lines)-1


def proof(bodies):
    from io import BytesIO
    from app import table_import
    check = inspect(bodies)
    require(not check.issues,"incomplete monetary evidence")
    count = sum(reconcile(b,table_import.parse(BytesIO(b),suffix=".csv")) for b in bodies)
    require(count==check.positions,"unverified row")
    return count


def current(case):
    from app import analysis_snapshot,db
    composition.controlled()
    with db._lock:
        return analysis_snapshot.revision(intake.case_id(case))


def empty(case):
    from app import db
    from .. import last_reopen
    composition.controlled()
    with db._lock:
        for table in last_reopen.CLEARED:
            require(not db.q_raw(f"select 1 from {table} where case_id=? limit 1",[case]),"nonempty case")
        for table in ("import_source_operations","evidence_sources"):
            require(not db.q_raw(f"select 1 from {table} where case_id=? and active limit 1",[case]),
                    "active source")


def verify(case,sources,bodies):
    from app import db
    from ..inventory import check_flows, inventory
    require(len(sources)==len(bodies)>0 and all(x.reason=="missing_source" for x in inspect(bodies).issues),
            "changed units")
    with db._lock:
        actual = inventory(case,tuple(sources))
        require(tuple(r.data for r in actual.originals)==bodies,"source order or content changed")
        return len(check_flows(case,actual,"issuer"))


class Intake:
    """A single-use capability tied to one fresh case and immutable originals.

    No persisted authorisation. Restart, replacement and revocation invalidate it.
    Only this controlled session writes to its case. Recheck after each native write.
    """
    def __init__(self,client):
        self._client = client
        self._case = intake.new_case(client)
        self._lock = RLock()
        self._live = None
        self._finished = False
        self._writing = False
        self._withdrawn = False

    @property
    def case(self):
        return self._case

    def offer(self,bodies):
        with self._lock:
            require(not (self._writing or self._finished or self._withdrawn),"closed intake")
            self._live = None
            result = inspect(bodies)
            empty(self.case)
            if result.issues:
                return result,None
            self._live = Proposal(self.case,current(self.case),result,bodies)
            return result,self._live

    def revoke(self):
        with self._lock:
            self._live = None
            self._withdrawn = True

    def _check(self,proposal,bodies,revision):
        require(proposal is not None and proposal is self._live and not self._withdrawn
                and not self._finished and self.case==proposal.case
                and proposal.originals==bodies and inspect(bodies)==proposal.check
                and not proposal.check.issues and current(self.case)==revision,"stale intake")

    def submit(self,proposal,bodies,*,progress=None):
        # A preview or a decision to admit one carrier is never permission for a different bundle.
        with self._lock:
            require(not self._writing and type(proposal) is Proposal,"no current intake")
            require(progress is None or callable(progress),"invalid progress observer")
            revision = proposal.revision
            try:
                self._check(proposal,bodies,revision)
                empty(self.case)
            except ValueError:
                if proposal is self._live:
                    self._live = None
                raise
            self._writing = True
        committed = []
        try:
            proof(bodies)
            for m,body in enumerate(bodies):
                with self._lock:
                    self._check(proposal,bodies,revision)
                view = intake.preview(self._client,self.case,body,f"book{m}.csv")
                with self._lock:
                    self._check(proposal,bodies,revision)
                    if committed:
                        verify(self.case,committed,bodies[:m])
                    else:
                        empty(self.case)
                    require(view.get("automatic") is True and view["mode"]=="B","manual intake unavailable")
                    mapping_evidence(view["table_summary"]["mapping_evidence"])
                source = intake.commit(self._client,self.case,view,body)
                committed.append(source)
                with self._lock:
                    revision = current(self.case)
                    self._check(proposal,bodies,revision)
                    verify(self.case,committed,bodies[:m+1])
                if progress is not None:
                    progress(len(committed))
            with self._lock:
                self._check(proposal,bodies,revision)
                require(verify(self.case,committed,bodies)==proposal.check.positions,"missing position")
                self._finished = True
                return tuple(committed)
        except BaseException:
            # Preserve failed attempts. Withdraw only fully acknowledged writes in this fresh case.
            # A native timeout has no acknowledgement. Never retry or count it as an empty read.
            for source in reversed(committed):
                intake.checked(source.withdraw(self._client))
            raise
        finally:
            with self._lock:
                self._writing = False
                self._finished = True
                self._live = None
