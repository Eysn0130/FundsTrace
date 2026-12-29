"""Experimental, allow-listed operator catalog. No arbitrary rules, examples or case payloads."""
from contextlib import contextmanager, closing
import json
import os
from pathlib import Path
import re
import sqlite3
import tempfile
import time

from ..engine import require
from ..fresh import binary, digest
from . import data, proposal

ACTION = "activate-reviewed-synthetic-edition"
START = "0"*64


def review(*, full=False):
    # Absent, stale or unapproved artifacts cannot open an experimental entry.
    if not (data.HERE/"review_pin.py").is_file():
        raise Denied("no review on file")
    from .review_pin import APPROVED, REVIEW
    doc = (data.HERE/"review.json").read_bytes()
    require(digest(doc) == REVIEW, "unreviewed proposal")
    verdict = json.loads(doc)
    require(set(verdict) == {"purpose","decision","scope","basis","limitations","reviewer","proposed",
                             "counterexamples","production","independent_maintainer_signature"}
            and verdict["purpose"] == "synthetic operator qualification"
            and verdict["decision"] == "permit isolated experiment" and not verdict["production"]
            and not verdict["independent_maintainer_signature"] and verdict["scope"] == list(proposal.VERSIONS)
            and verdict["proposed"] == APPROVED == proposal.proposed(recheck=full)
            and verdict["basis"] and verdict["limitations"] and verdict["counterexamples"],
            "not reviewed for this use")
    return digest(binary([APPROVED, REVIEW]))


class Denied(ValueError):
    pass


def allow(ok, why):
    if not ok:
        raise Denied(why)


def _ledger(connection):
    """Replay review transitions. An old grant cannot replay across a same-content rollback."""
    chain, retired, issued, versions = START, set(), 0, {}
    head = None
    entries = connection.execute("select seq,event,seal from history order by seq")
    for ordinal, (seq, body, token) in enumerate(entries, 1):
        allow(type(seq) is int and seq == ordinal and type(body) is str and len(body) <= 512, "invalid sequence")
        item = json.loads(body)
        allow(binary(item).decode() == body and digest(binary([chain, seq, item])) == token and
              type(item) is dict and set(item) == {"policy","at","op","version","until"} and
              type(item["at"]) is int and item["at"] >= issued and type(item["version"]) is str
              and item["version"] in proposal.VERSIONS and type(item["policy"]) is str
              and type(item["until"]) is int and re.fullmatch("[a-f0-9]{64}",item["policy"]), "corrupt history")
        issued, version, chain = item["at"], item["version"], token
        if item["op"] == "activate":
            allow(version not in retired and version not in versions and
                  0 < item["until"] - issued <= proposal.LIFETIME, "invalid lifetime")
            versions[version] = item
            head = version
        elif item["op"] == "revoke":
            allow(version in versions and version not in retired and item["until"] == 0
                  and item["policy"] == versions[version]["policy"], "invalid revocation")
            retired.add(version)
            if head == version:
                head = None
        else:
            allow(item["op"] == "rollback" and version not in retired and version in versions and
                  head != version and issued < versions[version]["until"] == item["until"]
                  and versions[version]["policy"] == item["policy"], "invalid rollback")
            head = version
    return chain, issued, head, versions, retired


class Catalog:
    def __init__(self, folder):
        self.folder = folder
        self.path = folder/"review.sqlite"

    @classmethod
    def create(cls):
        base = data.ROOT/"registries"
        base.mkdir(mode=0o700, exist_ok=True)
        require(base.resolve() == base and base.stat().st_uid == os.getuid()
                and not base.stat().st_mode & 0o077, "catalog root")
        result = cls(Path(tempfile.mkdtemp(dir=base, prefix="catalog-")))
        with result.path.open("xb"):
            result.path.chmod(0o600)
        with result.transaction() as con:
            con.execute("create table history(seq integer primary key, event text not null, seal text unique not null)")
            for op in ("delete","update"):
                con.execute(f"create trigger block_{op} before {op} on history begin "
                            "select raise(abort,'immutable history'); end")
        return result

    @classmethod
    def open(cls, name):
        allow(type(name) is str and re.fullmatch(r"catalog-[a-z0-9_]{8}", name), "invalid catalog")
        result = cls(data.ROOT/"registries"/name)
        result.check()
        return result

    def check(self):
        allow(self.folder.parent == data.ROOT/"registries" and self.path == self.folder/"review.sqlite"
              and self.path.resolve(strict=True) == self.path and self.path.is_file()
              and self.folder.stat().st_uid == self.path.stat().st_uid == os.getuid()
              and not self.folder.stat().st_mode & 0o077 and self.path.stat().st_nlink == 1
              and not self.path.stat().st_mode & 0o077,
              "untrusted catalog")

    @contextmanager
    def transaction(self):
        self.check()
        with closing(sqlite3.connect(self.path.as_uri()+"?mode=rw",uri=True,isolation_level=None,timeout=1)) as c:
            c.execute("pragma trusted_schema=off")
            c.execute("begin immediate")
            try:
                yield c
                c.commit()
            except BaseException:
                c.rollback()
                raise

    def update(self, op, version, *, action=None, lifetime=None):
        allow(type(version) is str and version in proposal.VERSIONS and op in ("activate","revoke","rollback"),
              "unregistered rule")
        if op == "activate":
            allow(action == ACTION and type(lifetime) is int and 0 < lifetime <= proposal.LIFETIME, "review required")
        else:
            allow(action is None and lifetime is None, "no authority extension")
        with self.transaction() as con:
            chain, issued, head, versions, retired = _ledger(con)
            if op == "revoke":
                allow(version in versions and version not in retired, "revocation unavailable")
                policy = versions[version]["policy"]
            else:
                policy = review(full=True)
            now = int(time.time())
            allow(issued <= now, "clock moved backwards")
            if op == "activate":
                allow(version not in versions and version not in retired, "already enrolled")
                end = now+lifetime
            elif op == "rollback":
                allow(version in versions and version not in retired and version != head and
                      now < versions[version]["until"] and versions[version]["policy"] == policy, "rollback denied")
                end = versions[version]["until"]
            else:
                end = 0
            event = dict(op=op, version=version, at=now, until=end, policy=policy)
            seq = con.execute("select count(*) from history").fetchone()[0]+1
            token = digest(binary([chain, seq, event]))
            con.execute("insert into history values(?,?,?)", (seq,binary(event).decode(),token))
            allow(_ledger(con)[0] == token, "invalid event")
        return token

    @contextmanager
    def hold(self, kind):
        """Read authority covers one operation under the publication lock, including version and expiry."""
        with self.transaction() as con:
            chain, issued, head, versions, retired = _ledger(con)
            allow(head in versions and head not in retired and kind in proposal.VERSIONS[head], "no eligible policy")
            version = versions[head]
            same_file = self.path.stat()
            allow(version["policy"] == review(), "unreviewed release")
            closed = False

            def current():
                allow(not closed and issued <= int(time.time()) < version["until"], "expired or closed")
                self.check()
                allow(self.path.stat().st_dev == same_file.st_dev and
                      self.path.stat().st_ino == same_file.st_ino and _ledger(con)[0] == chain,
                      "different catalog identity")
                allow(version["policy"] == review(), "different code or edition")
                return digest(binary([self.folder.name, chain, kind, head, version]))

            try:
                current()
                yield current
                current()
            finally:
                closed = True

    @contextmanager
    def case(self, number, kind):
        """Require the matching product publication as well as the general operator."""
        from app import analysis_snapshot, db
        from app.services.decisions import knowledge_review
        from app.services.knowledge import lookup
        from . import local_library
        with self.hold(kind) as general, local_library.session(Path(db.DATA_DIR).parent) as select:
            edition = select(number)
            allow(edition is not None, "missing library")
            if edition.head is None:
                # No silent restoration of a withdrawn library.
                allow(edition.sequence == 0, "withdrawn edition")
                edition = local_library.publish(number, kind)
            material = local_library.verify(number, kind, edition)
            title, note = local_library.TEXTS[kind]
            with edition.publication_lock:
                allow(digest(note.encode()) == material, "stale reference")

                def active():
                    token = general()
                    allow(edition == lookup.bind(number), "changed edition")
                    return token

                def consult():
                    revision = analysis_snapshot.revision(number)
                    binding = dict(case_id=number, analysis_revision=revision)
                    reader = knowledge_review.ReviewLibrary()
                    tools, _ = reader.offer(binding, lambda: edition == lookup.bind(number) and
                                            analysis_snapshot.revision(number) == revision, {}, {})
                    allow(reader.valid_for(number) and set(tools) == knowledge_review.NAMES, "missing review grant")
                    hits = tools["knowledge_search"].run(binding, {"query":title})
                    page = tools["wiki_page"].run(binding, {"ref":title})
                    allow(all(note in f.text and f.numbers["hits"] == 1 and not f.cited and not f.truncated
                              for f in (hits, page)), "unbound rule hint")
                    allow(reader.valid_for(number) and analysis_snapshot.revision(number) == revision, "stale")
                    reader.active = None
                    return revision

                consulted = consult()
                scoped = [number, edition.created_at, edition.head, edition.sequence, material]

                def same():
                    nonlocal consulted
                    token = active()
                    allow(local_library.verify(number, kind, edition) == material, "replaced material")
                    if analysis_snapshot.revision(number) != consulted:
                        consulted = consult()
                    allow(token == active(), "replaced authorization")
                    return digest(binary([token, scoped]))

                try:
                    yield same
                finally:
                    same()
