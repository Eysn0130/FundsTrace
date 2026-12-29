"""Only in an isolated composition root. Provenance lives with the case. No answer table."""
from contextlib import contextmanager
from dataclasses import dataclass
import json
from pathlib import Path

from app import analysis_snapshot, db

from .. import composition, intake
from ..engine import require
from ..fresh import binary, digest
from . import data, interchange, raw_preview


@dataclass(frozen=True)
class Grant:
    case: int
    revision: str
    material: str
    activation: str
    proof: str


@dataclass(frozen=True)
class Case:
    number: int
    split: str
    handle: str
    identity: str

    @classmethod
    def stage(cls, app, split, handle):
        composition.controlled()
        packet = data.packets(split)[handle]
        case = app.create_case()
        links = raw_preview.preview(app.client, case, packet)
        baseline = interchange.baseline(packet)
        require(baseline == {"status":"withheld", "reason":"template"}, "native eligibility changed")
        fact = dict(documents=packet, previews=links, initial=baseline)
        body = binary(fact).decode()
        instance = cls(case, split, handle, _seal(case, split, handle, body))
        with db.transaction():
            db.x("insert into cloud2_v1_origin values(?,?,?,?,?)",
                 [case, split, handle, instance.identity, body])
        require(instance.original() == packet, "bad source link")
        return instance

    def original(self):
        composition.controlled()
        intake.case_id(self.number)
        source, = db.q_raw("select * from cloud2_v1_origin where case_id=?", [self.number])
        require(source["cohort"] == self.split and source["subject"] == self.handle and
                self.identity == source["identity"] == _seal(self.number, self.split, self.handle, source["content"]),
                "foreign or changed case")
        value = json.loads(source["content"])
        packet = value["documents"]
        require(binary(packet) == binary(data.packets(self.split)[self.handle]), "different attested export")
        raw_preview.verify(self.number, packet, value["previews"])
        return packet

    def inspect(self):
        return interchange.investigate(self.original())

    def intake(self, projected, expected, staged=None):
        """Include every raw and derived session. Extra uploads cannot disappear in a filter."""
        entry, = db.q_raw("select content from cloud2_v1_origin where case_id=?", [self.number])
        raw = json.loads(entry["content"])["previews"]
        originals = {item["upload"]: item["sha256"] for item in raw}
        if staged is not None:
            require(staged not in originals and len(expected) < len(projected.sample.bodies), "extra preview")
            originals[staged] = digest(projected.sample.bodies[len(expected)])
        ids = dict(originals)
        for i, source in enumerate(expected):
            require(source.case == self.number and source.upload not in ids and
                    source.digest == digest(projected.sample.bodies[i]), "unexpected projection")
            ids[source.upload] = source.digest
        items = db.q_raw("select import_id, sha256, stage from import_sessions where case_id=?", [self.number])
        require(len(items) == len(ids) and all(ids.get(s["import_id"]) == s["sha256"] and
                s["stage"] == ("ready" if s["import_id"] in originals else "done") for s in items),
                "changed import inventory")
        registered = db.q_raw("select source_id, batch_id from import_source_operations where case_id=?",
                              [self.number])
        require(sorted((r["source_id"], str(r["batch_id"])) for r in registered) ==
                sorted((s.upload, s.batch) for s in expected), "stale operation history")

    def issue(self, active, expected=(), staged=None):
        with db._lock:
            revision = analysis_snapshot.revision(self.number)
            projection = self.inspect()
            self.intake(projection, expected, staged)
            require(revision == analysis_snapshot.revision(self.number), "changed during investigation")
            epoch = active()
            return Grant(self.number, revision, self.identity, epoch, projection.binding), projection

    def confirm(self, active, permit, expected=(), staged=None):
        current, proof = self.issue(active, expected, staged)
        require(permit == current, "obsolete application authority")
        return proof

    @contextmanager
    def authority(self, registry=None):
        composition.controlled()
        # Draft mode has an exact discovery/validation allow-list. No unseen or
        # arbitrary uploads can benefit from it. There is no production mode.
        if self.split in ("discovery", "validation"):
            require(registry is None, "no catalog for draft")
            self.original()
            yield lambda: "development-only/"+self.split
        else:
            require(self.split == "unseen" and registry is not None, "missing knowledge review")
            from .registry import Catalog
            require(type(registry) is Catalog, "unregistered authority")
            with registry.case(self.number,self.original()["kind"]) as verified:
                yield verified


def _seal(case, split, handle, document):
    home = Path(db.DATA_DIR).parent
    composition.check(home)
    return digest(binary([home.name, case, split, handle, digest(document.encode())]))


def initialize():
    composition.controlled()
    with db.transaction():
        db.x("""create table if not exists cloud2_v1_origin (
            case_id integer primary key, cohort varchar not null, subject varchar unique not null,
            identity varchar not null, content varchar not null)""")
