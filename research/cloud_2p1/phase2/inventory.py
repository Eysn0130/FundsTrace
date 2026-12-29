"""Bounded original-backed inventory for closed, single-purpose disposable cases.

The caller cannot supply the observations or a shortlist. Any extra active upload,
unexplained disposition, duplicate support or unbound physical row blocks the proof.
"""
from dataclasses import dataclass
from hashlib import sha256
import json

from app import counterparty, db, time_precision
from app.services import imports

from .engine import Original
from .composition import controlled
from .intake import Source


class Incomplete(ValueError):
    pass


def ensure(ok, reason):
    if not ok:
        raise Incomplete(reason)


def digest(value):
    return sha256(json.dumps(value, sort_keys=True, ensure_ascii=False, allow_nan=False,
                             separators=(",", ":")).encode()).hexdigest()


@dataclass(frozen=True)
class Inventory:
    originals: tuple
    cells: dict
    by_position: dict
    by_id: dict
    seal: str

    def id(self, point):
        return self.by_position[tuple(point)]


def inventory(case, sources):
    controlled()
    ensure(1 <= len(sources) <= 2 and all(isinstance(s, Source) and s.case == case for s in sources),
           "case binding")
    by_source = {s.upload: i for i, s in enumerate(sources)}
    ensure(len(by_source) == len(sources), "repeated source")
    active = db.q_raw("""select source_id,batch_id from import_source_operations
                         where case_id=? and active""", [case])
    ensure({(r["source_id"], str(r["batch_id"])) for r in active} ==
           {(s.upload, s.batch) for s in sources}, "incomplete active inventory")
    evidence = db.q_raw("select source_id,batch_id from evidence_sources where case_id=? and active", [case])
    ensure(sorted(active, key=lambda r: r["source_id"]) == sorted(evidence, key=lambda r: r["source_id"]),
           "unbound evidence")
    ensure(not db.q_raw("select 1 from import_sessions where case_id=? and stage in ('parsing','importing')",
                        [case]), "writing")
    originals, cells = [], {}
    for n, src in enumerate(sources):
        session = imports._source_session(case, src.upload)
        ensure(session["sha256"] == src.digest and session["size_bytes"] <= 2**21
               and session["suffix"] == ".csv" and session["stage"] == "done", "wrong carrier")
        with imports._source(session, snapshot=True) as stream:
            raw = stream.read()
        originals.append(Original(raw, src.digest))
        lines = raw.decode().splitlines()
        ensure(2 <= len(lines) <= 101, "scope budget")
        for row, line in enumerate(lines[1:], 2):
            cells[n, row] = line.split(",")
    rows = db.q_raw("""select r.source_id,r.member_path,r.record_no,r.source_row,r.disposition,r.reason_code,
                               s.flow_id,s.disposition as actual,f.batch_id
                        from import_records r left join flow_sources s on s.case_id=r.case_id
                            and s.source_id=r.source_id and s.source_row=r.record_no
                        left join flows f on f.case_id=r.case_id and f.id=s.flow_id
                        where r.case_id=? and r.source_id in (select unnest(?::varchar[]))""",
                    [case, sorted(by_source)])
    positions = {}
    for item in rows:
        member = by_source[item["source_id"]]
        key = member, item["source_row"]
        ensure(key in cells and key not in positions and item["member_path"] == "table.csv"
               and item["record_no"] == key[1] - 1 and str(item["batch_id"]) == sources[member].batch
               and item["actual"] == item["disposition"] == "imported"
               and item["reason_code"] == "transaction_valid" and item["flow_id"], "unresolved observation")
        positions[key] = int(item["flow_id"])
    ids = {number: pos for pos, number in positions.items()}
    ensure(len(ids) == len(positions) and positions.keys() == cells.keys(), "missing or duplicate observation")
    for table, field in (("flows", "id"), ("flow_sources", "flow_id")):
        found = db.q_raw(f"select {field} from {table} where case_id=? limit 202", [case])
        ensure(sorted(r[field] for r in found) == sorted(ids), "other rival")
    locators = time_precision.evidence(case, sorted(ids))
    ensure(set(locators) == set(ids) and all(time_precision.writes_seconds(x) for x in locators.values()),
           "imprecise clock")
    seal = digest([case, [[s.upload, s.batch, s.digest] for s in sources], sorted(positions.items())])
    return Inventory(tuple(originals), cells, positions, ids, seal)


def check_flows(case, current, domain):
    """Compare written and effective identities, amounts, clocks and currencies with the original."""
    from datetime import datetime
    from decimal import Decimal
    items = db.q_raw("select * from effective_flows where case_id=? limit 202", [case])
    ensure(len(items) == len(current.by_id) and {int(row["id"]) for row in items} == current.by_id.keys(),
           "visibility changed")
    for row in items:
        data = current.cells[current.by_id[int(row["id"])]]
        if domain == "issuer":
            stamp, owner, peer, flag, amount, balance, currency, serial = data[:8]
            outgoing = flag == "借"
            ensure(row["trade_no"] == serial, "issuer serial")
            names = data[12:14]
        elif domain == "window":
            stamp, owner, title, peer, peer_title, flag, amount, currency, balance, _ = data
            outgoing = flag == "出"
            names = [title, peer_title]
        else:
            raise ValueError("invalid domain")
        ends = (owner, peer) if outgoing else (peer, owner)
        ensure(all(counterparty.given(value) for value in ends)
               and all(counterparty.given(value, name=True) for value in names), "unknown counterparty")
        ensure(row["raw_self_account"] == row["self_account"] == owner and
               (row["raw_payer_account"], row["raw_payee_account"]) ==
               (row["payer_account"], row["payee_account"]) == ends, "unapproved alias")
        labels = tuple(names if outgoing else names[::-1])
        ensure(row["self_name"] == names[0] and (row["payer_name"], row["payee_name"]) == labels,
               "party names changed")
        ensure(row["currency"] == currency and row["amount"] == Decimal(amount)
               and format(row["amount"], ".2f") == amount
               and row["balance"] == (Decimal(balance) if balance else None)
               and (format(row["balance"], ".2f") if row["balance"] is not None else "") == balance
               and row["trade_time"] == datetime.fromisoformat(stamp) and row["trade_time_utc"] is None,
               "posting differs")
    return {row["id"]: row for row in items}
