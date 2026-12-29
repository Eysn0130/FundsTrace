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


def get(case, policy):
    if not db.q_raw("""select 1 from information_schema.tables where table_schema='main'
                       and table_name='cloud_2p1_scope'"""):
        return
    entries = db.q_raw("select original_scope from cloud_2p1_scope where case_id=? and policy=?", [case, policy])
    if not entries:
        return
    data = json.loads(entries[0]["original_scope"])
    ensure(data["case"] == int(case) and data["policy"] == policy, "invalid scope")
    return Scope(**{**data, "sources": tuple(Source(**s) for s in data["sources"]),
                    "ids": tuple(data["ids"]), "manifest": tuple(data["manifest"])})


def bind(scope):
    controlled()
    ensure(not db.q_raw("select 1 from cloud_2p1_scope where case_id=?", [scope.case]), "scope already used")
    db.x("insert into cloud_2p1_scope values (?,?,?)",
         [scope.case, scope.policy, json.dumps(asdict(scope), separators=(",", ":"))])
