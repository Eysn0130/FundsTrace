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

from . import books, examples, mapping, pairing, tracing, windows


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
        return ("verified" if proof["status"] in ("range", "destination") else "withheld"), proof
    raise ValueError("unregistered domain")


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
        if active != ticket.case:
            raise Stale("foreign_case")
        found = db.execute("""SELECT body FROM inventory WHERE case_id=? AND source=? AND domain=?
                              AND revision=? AND digest=? AND live=1""", tuple(asdict(ticket).values())).fetchone()
        if not found or sha256(found[0].encode()).hexdigest() != ticket.digest:
            raise Stale("source_changed")
        return found[0]

    def apply(self, active, ticket):
        with self.transaction() as db:
            body = self._read(db, active, ticket)
            status, proof = resolve(ticket.domain, body)
            prior = self._lookup(db, ticket)
            record = {"status": status, "proof": json.loads(encode(proof))}
            if prior and prior != record:
                raise Stale("proof_changed")
            if not prior:
                db.execute("INSERT INTO audit VALUES(?,?,?,?,?,?,?)",
                           (*asdict(ticket).values(), status, encode(proof)))
            return record

    @staticmethod
    def _lookup(db, ticket):
        found = db.execute("""SELECT status, proof FROM audit WHERE case_id=? AND source=? AND domain=?
                              AND revision=? AND digest=? AND status!='withdrawn'""",
                           tuple(asdict(ticket).values())).fetchone()
        return None if found is None else {"status": found[0], "proof": json.loads(found[1])}

    def get(self, active, ticket):
        with self.transaction() as db:
            self._read(db, active, ticket)
            return self._lookup(db, ticket)

    def withdraw(self, active, ticket):
        with self.transaction() as db:
            self._read(db, active, ticket)
            db.execute("UPDATE inventory SET live=0 WHERE case_id=? AND source=? AND domain=?",
                       (ticket.case, ticket.source, ticket.domain))
            db.execute("INSERT INTO audit VALUES(?,?,?,?,?,'withdrawn',NULL)", tuple(asdict(ticket).values()))
