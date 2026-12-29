"""Synthetic proof ledger. Every operation opens a fresh connection.

A key identifies an entire closed inventory, never a selection of records.
The caller's active case and the immutable ticket must both match. No model
vote, calibration override, or caller-supplied answer can create a proof.
"""
from contextlib import contextmanager
from dataclasses import asdict, dataclass
from hashlib import sha256
import json
import sqlite3

from . import books, examples, joint, mapping, pairing, tracing, windows


@dataclass(frozen=True)
class Ticket:
    case: str
    source: str
    domain: str
    revision: int
    digest: str


class Stale(Exception):
    pass


def encode(obj):
    return json.dumps(obj, sort_keys=True, ensure_ascii=False, separators=(",", ":"), allow_nan=False)


def source_text(domain, source):
    if domain == "pair":
        return encode([[asdict(row) for row in book] for book in source])
    if domain not in ("import", "trace"):
        raise ValueError("unregistered domain")
    return encode(asdict(source))


def resolve(domain, body):
    data = json.loads(body)
    if domain == "import":
        statement = examples.Statement(tuple(data["header"]), tuple(map(tuple, data["rows"])))
        proof = mapping.verify(statement)
        return ("verified" if proof["choice"] else "withheld"), proof
    if domain == "pair":
        files = tuple(tuple(books.Posting(**row) for row in book) for book in data)
        proof = pairing.check(files)
        if proof["pairs"]:
            proof["totals"] = pairing.project(files, proof["pairs"])
        return ("verified" if proof["pairs"] else "withheld"), proof
    if domain == "trace":
        window = windows.Window(data["opening"], tuple(windows.Line(**r) for r in data["rows"]),
                                tuple(data["manifest"]), data["currency"])
        proof = tracing.trace(window)
        proof["joint"] = joint.bound(window, proof)
        return ("verified" if proof["status"] in ("range", "destination") else "withheld"), proof
    raise ValueError("unregistered domain")


def key_text(value):
    return type(value) is str and bool(value) and value.strip() == value


class Ledger:
    def __init__(self, path):
        self.path = path
        with self.transaction() as db:
            db.executescript("""
              CREATE TABLE IF NOT EXISTS inventory(
                case_id TEXT, source TEXT, domain TEXT, revision INTEGER, digest TEXT, body TEXT, live INTEGER,
                PRIMARY KEY(case_id, source, domain));
              CREATE TABLE IF NOT EXISTS audit(
                case_id TEXT, source TEXT, domain TEXT, revision INTEGER, digest TEXT, status TEXT, proof TEXT,
                PRIMARY KEY(case_id, source, domain, revision, status));
            """)

    @contextmanager
    def transaction(self):
        db = sqlite3.connect(self.path)
        try:
            with db:
                db.execute("BEGIN IMMEDIATE")
                yield db
        finally:
            db.close()

    def register(self, case, source, domain, original):
        if not all(map(key_text, (case, source, domain))):
            raise ValueError("typed case, source and domain required")
        body = source_text(domain, original)
        digest = sha256(body.encode()).hexdigest()
        with self.transaction() as db:
            revision, = db.execute("""INSERT INTO inventory VALUES(?,?,?,1,?,?,1)
                ON CONFLICT(case_id, source, domain) DO UPDATE SET revision=revision+1,
                digest=excluded.digest,body=excluded.body,live=1 RETURNING revision""",
                                   (case, source, domain, digest, body)).fetchone()
            return Ticket(case, source, domain, revision, digest)

    @staticmethod
    def _read(db, active, ticket):
        # SQLite's affinity rules would accept 1.0, True and "1" as
        # integer revision 1, or text source "7" for a numeric parameter.
        if (type(ticket) is not Ticket or not key_text(active) or type(ticket.revision) is not int
                or not 1 <= ticket.revision < 2**63
                or not all(map(key_text, (ticket.case, ticket.source, ticket.domain, ticket.digest)))):
            raise Stale("invalid_ticket")
        if active != ticket.case:
            raise Stale("foreign_case")
        found = db.execute("""SELECT body FROM inventory WHERE case_id=? AND source=? AND domain=?
                              AND revision=? AND digest=? AND live=1""", tuple(asdict(ticket).values())).fetchone()
        if not found or sha256(found[0].encode()).hexdigest() != ticket.digest:
            raise Stale("source_changed")
        return found[0]

    def _checked_record(self, db, active, ticket, *, write):
        body = self._read(db, active, ticket)
        saved = db.execute("""SELECT digest, status, proof FROM audit WHERE case_id=? AND source=?
                              AND domain=? AND revision=?""",
                           (ticket.case, ticket.source, ticket.domain, ticket.revision)).fetchall()
        if not saved and not write:
            return None
        status, proof = resolve(ticket.domain, body)
        encoded = encode(proof)
        # Reject duplicate decisions and byte changes before parsing any
        # stored proof. The only decoded bytes are from a fresh calculation.
        if saved and saved != [(ticket.digest, status, encoded)]:
            raise Stale("proof_changed")
        if not saved:
            db.execute("INSERT INTO audit VALUES(?,?,?,?,?,?,?)",
                       (*asdict(ticket).values(), status, encoded))
        return {"status": status, "proof": json.loads(encoded)}

    def apply(self, active, ticket):
        with self.transaction() as db:
            return self._checked_record(db, active, ticket, write=True)

    def get(self, active, ticket):
        with self.transaction() as db:
            return self._checked_record(db, active, ticket, write=False)

    def withdraw(self, active, ticket):
        with self.transaction() as db:
            self._read(db, active, ticket)
            db.execute("UPDATE inventory SET live=0 WHERE case_id=? AND source=? AND domain=?",
                       (ticket.case, ticket.source, ticket.domain))
            db.execute("INSERT INTO audit VALUES(?,?,?,?,?,'withdrawn',NULL)", tuple(asdict(ticket).values()))
