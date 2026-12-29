"""Private case opt-in. Stores authorization scope, never transactions, balances or answers."""
from dataclasses import asdict, dataclass
import json

from app import db

from .composition import controlled
from .intake import Source
from .inventory import ensure


@dataclass(frozen=True)
class Scope:
    case: int
    policy: str
    sources: tuple
    seal: str
    proof_digest: str
    ids: tuple = ()
    manifest: tuple = ()


@dataclass(frozen=True)
class Grant:
    revision: str
    scope: Scope


def initialize():
    controlled()
    with db.transaction():
        db.x("""create table if not exists cloud_2p1_scope (
            case_id integer primary key, policy varchar not null, original_scope varchar not null)""")


def _active(scope):
    """Membership is necessary. The domain must still re-read and prove the full inventory."""
    desired = {(s.upload, s.batch) for s in scope.sources}
    ensure(desired and len(desired) == len(scope.sources)
           and all(s.case == scope.case for s in scope.sources), "invalid authorization sources")
    active = db.q_raw("""select o.source_id, o.batch_id from import_source_operations o
                         join evidence_sources e using(case_id, source_id, batch_id)
                         where o.case_id=? and o.active and e.active""", [scope.case])
    return desired <= {(r["source_id"], str(r["batch_id"])) for r in active}


def get(case, policy):
    controlled()
    if not db.q_raw("""select 1 from information_schema.tables where table_schema='main'
                       and table_name='cloud_2p1_scope'"""):
        return
    entries = db.q_raw("select original_scope from cloud_2p1_scope where case_id=? and policy=?", [case, policy])
    if not entries:
        return
    data = json.loads(entries[0]["original_scope"])
    ensure(data["case"] == int(case) and data["policy"] == policy, "invalid scope")
    stored = Scope(**{**data, "sources": tuple(Source(**s) for s in data["sources"]),
                      "ids": tuple(data["ids"]), "manifest": tuple(data["manifest"])})
    return stored if _active(stored) else None


def bind(scope):
    controlled()
    ensure(_active(scope), "inactive grant")
    encoded = json.dumps(asdict(scope), separators=(",", ":"))
    prior = db.q_raw("select policy from cloud_2p1_scope where case_id=?", [scope.case])
    if not prior:
        db.x("insert into cloud_2p1_scope values (?,?,?)", [scope.case, scope.policy, encoded])
        return
    ensure(prior[0]["policy"] == scope.policy and get(scope.case, scope.policy) is None, "scope already used")
    # Preserve the former scope in the same native transaction as the replacement.
    db.x("""create table if not exists cloud_2p1_retired as
            select * from cloud_2p1_scope where false""")
    db.x("insert into cloud_2p1_retired select * from cloud_2p1_scope where case_id=?", [scope.case])
    db.x("update cloud_2p1_scope set original_scope=? where case_id=? and policy=?",
         [encoded, scope.case, scope.policy])
