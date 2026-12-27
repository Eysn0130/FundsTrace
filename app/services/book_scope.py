"""Private desktop book scope for one registered flat bank CSV in its native ZIP."""
from __future__ import annotations

import csv
import hashlib
import hmac
import io
import json
import re
import zipfile
from pathlib import Path

from fastapi import HTTPException

# The sidecar serves one private data directory. Ordinary processes do not install a scope.
active = None


def digest(data):
    return hashlib.sha256(data).hexdigest()


def fail():
    raise ValueError("Registered ledger scope does not match")


class BookScope:
    def __init__(self, binding, directory, case_id, canvas_id):
        self.binding = binding
        self.directory = directory
        self.case_id = case_id
        self.canvas_id = canvas_id
        m = re.fullmatch(r"M([1-9]\d*)/R([1-9]\d*)", binding["anchor"])
        if (not m or int(m[1]) != binding["member_ordinal"] or binding["account_count"] != 2
                or binding["schema"] != "p229-two-books-v1" or int(m[2]) < 2):
            fail()
        self.anchor = int(m[2])
        self.rows = {}
        self.part = None
        self.last = self.unassigned = 0
        self.encoding = None

    def bind(self, stream):
        from app import feedback_import, table_archive, table_import, table_quotes
        stream.seek(0)
        if hashlib.file_digest(stream, "sha256").hexdigest() != self.binding["archive_sha256"]:
            fail()
        stream.seek(0)
        with zipfile.ZipFile(stream) as archive:
            leaves = [e for e in archive.infolist() if not e.is_dir()]
            if len(leaves) > table_archive.EVIDENCE_MAX_MEMBERS:
                fail()
            e = leaves[self.binding["member_ordinal"] - 1]
            name = table_archive._path(e.orig_filename)
            if (sum(i.filename == name for i in leaves) != 1 or e.flag_bits & 1
                    or not name.lower().endswith(".csv") or e.file_size > table_archive.MAX_MEMBER_BYTES):
                fail()
            payload = archive.read(e)
        if digest(payload) != self.binding["member_sha256"]:
            fail()
        header, encoding = table_archive._header(payload.split(b'\n',1)[0])
        if tuple(header) != feedback_import.COLUMNS:
            fail()
        account, card, other = (header.index(s) for s in ("交易账号","交易卡号","交易对手账卡号"))
        def records():
            with io.TextIOWrapper(io.BytesIO(payload), encoding=encoding, newline="") as text:
                yield from enumerate(csv.reader(table_quotes.original(text, ","), strict=True), 1)
        # Outside the two books only the two ownership columns take part in resolution.
        ownership = {}
        anchor_account = anchor_other = ""
        for n, cells in records():
            if n == 1:
                continue
            if n > table_import.MAX_RECORDS or len(cells) > table_import.MAX_COLUMNS:
                fail()
            acc = cells[account].strip() if len(cells)>account else ""
            own_card = cells[card].strip() if len(cells)>card else ""
            if acc:
                for k in (acc, own_card):
                    if k:
                        ownership.setdefault(k,set()).add(acc)
            if n == self.anchor and len(cells)>other:
                anchor_account, anchor_other = acc, cells[other].strip()
        peers = ownership.get(anchor_other,set())
        if not anchor_account or len(peers)!=1 or anchor_account in peers:
            fail()
        books = {anchor_account,*peers}
        preimage = [self.binding[k] for k in ("schema","nonce_hex","archive_sha256","member_sha256")]
        preimage.append(sorted(books))
        commitment = digest(json.dumps(preimage,ensure_ascii=False,separators=(",",":")).encode())
        if not hmac.compare_digest(commitment,self.binding["account_set_commitment_sha256"]):
            fail()
        rows = {}
        gaps = 0
        for n, cells in records():
            if n == 1:
                rows[n] = cells
                continue
            acc = cells[account].strip() if len(cells)>account else ""
            own_card = cells[card].strip() if len(cells)>card else ""
            owners = {acc} if acc else ownership.get(own_card,set())
            if len(owners)!=1:
                gaps += 1
            elif owners <= books:
                table_import._check_row(cells,n)
                rows[n] = cells
        if self.anchor not in rows:
            fail()
        # Only retain collision flags for card identifiers actually present in the granted rows.
        self.unsuitable_cards = {r[card].strip() for pos,r in rows.items() if pos>1 and len(r)>max(account,card)
                                 and (not r[account].strip() or ownership.get(r[card].strip()) != {r[account].strip()}
                                      or r[card].strip() in ownership.get(r[card].strip(),set()))}
        self.rows, self.part, self.last, self.unassigned, self.encoding = rows, name, n, gaps, encoding
        stream.seek(0)

    def decoded_sheet(self, raw):
        if not self.rows or digest(raw) != self.binding["member_sha256"]:
            fail()
        # Indices remain native record numbers. Unselected indices are never emitted as source records.
        return {"path":"table.csv","name":"","rows":[self.rows.get(n,[]) for n in range(1,self.last+1)],
                "included_positions":self.rows.keys(),"sha256":self.binding["member_sha256"],
                "size":len(raw),"encoding":self.encoding,"delimiter":","}

    def read_positions(self, stream, wanted):
        stream.seek(0)
        if not self.rows or hashlib.file_digest(stream,"sha256").hexdigest()!=self.binding["member_sha256"]:
            fail()
        stream.seek(0)
        return {n:self.rows[n] for n in wanted if n in self.rows}

    def verify_ready_case(self, cid):
        from app import db
        if cid != self.case_id or db.q_raw("select 1 from import_sessions where case_id=?",[cid]):
            raise HTTPException(409,"该案来源已登记或授权不匹配")

    def bind_live(self, cid, canvas_id, flow_id=None):
        from app import analysis_snapshot, db
        from . import imports
        state=self.directory/"pair-live.json"
        if cid!=self.case_id or canvas_id!=self.canvas_id or not state.is_file():
            raise HTTPException(409,"账簿范围尚未绑定当前修订")
        info=json.loads(state.read_bytes())
        revision=analysis_snapshot.revision(cid,info["revision"])
        original=imports._registered_original(cid,info["source_id"])
        member=db.q_raw("select member_path,sha256 from import_members where case_id=? and source_id=?",
                        [cid,info["source_id"]])
        if (not original["active"] or original["active_batch_id"] is None or original["sha256"]!=self.binding["archive_sha256"]
                or len(member)!=1 or member[0]["sha256"]!=self.binding["member_sha256"]
                or member[0]["member_path"]!=self.part or info["revision"]!=revision
                or flow_id is not None and int(info["anchor_id"])!=flow_id):
            raise HTTPException(409,"当前案件账簿或所选原行已变化")
        return info["source_id"]

    def require_projection(self, case_id, canvas_id=None):
        """Authorize a full-case view inside its actual snapshot, including a new read after memory relief."""
        from app import db
        from .cases import ServiceError

        try:
            source = self.bind_live(case_id, self.canvas_id if canvas_id is None else canvas_id)
        except (HTTPException, ServiceError, RuntimeError, OSError, ValueError, KeyError, TypeError):
            raise HTTPException(403, "账簿范围已失效") from None
        # A borrowed case or a package with other sources must not obtain this view.
        if self.canvas_id and not db.q_raw("select 1 from canvases where case_id=? and id=?",
                                            [case_id, self.canvas_id]):
            raise HTTPException(403, "账簿画布已失效")
        if db.q_raw("""select 1 from import_sources where case_id=? and source_id<>?
                union all
                select 1 from flows f where f.case_id=? and not exists (
                    select 1 from flow_sources s where s.case_id=f.case_id
                    and s.flow_id=f.id and s.source_id=?)
                limit 1""", [case_id, source, case_id, source]):
            raise HTTPException(403, "账簿范围已失效")

    def permits_http(self, scope):
        """The owner profile exposes only the ordinary actions needed by this case."""
        from urllib.parse import parse_qs
        from app import db
        path, method = scope["path"], scope["method"]
        if path == "/api/v1/model-trial/status":
            return method == "GET"
        if method == "GET" and (path in {"/", "/api/cases"} or path.startswith("/static/")):
            return True
        if method == "GET" and path in {
            "/api/stats", "/api/flows", "/api/canvases", f"/api/canvases/{self.canvas_id}"
        }:
            query = parse_qs(scope["query_string"].decode("ascii"), keep_blank_values=True)
            if (query.get("case_id") != [str(self.case_id)]
                    or "canvas_id" in query and query["canvas_id"] != [str(self.canvas_id)]):
                return False
            # Only the route, exact owner and existence of a binding are
            # known here. The handler checks the live ledger before it reads.
            return (self.directory / "pair-live.json").is_file()
        if method == "DELETE" and path == "/api/context/review":
            query = parse_qs(scope["query_string"].decode("ascii"), keep_blank_values=True)
            return query.get("case_id") == [str(self.case_id)] and query.get("canvas_id") == [str(self.canvas_id)]
        prefix = f"/api/v1/cases/{self.case_id}/"
        if path == prefix+"imports/preview":
            return method=="POST" and not (self.directory/"pair-live.json").exists()
        if path.startswith(prefix):
            suffix=path[len(prefix):]
            m=re.fullmatch(r"(imports|sources)/([0-9a-f]{12,32})(/(?:records|intake|commit|operation))?",suffix)
            if not m:
                return False
            sessions=db.q_raw("select import_id from import_sessions where case_id=? and sha256=?",
                              [self.case_id,self.binding["archive_sha256"]])
            if len(sessions)!=1 or sessions[0]["import_id"]!=m[2]:
                return False
            if (self.directory/"pair-live.json").exists():
                try:
                    self.bind_live(self.case_id,self.canvas_id)
                except (HTTPException, RuntimeError):
                    return False
            if m[1]=="sources":
                return method=="DELETE" and m[3]=="/operation"
            if m[3]=="/commit":
                return method=="POST" and not (self.directory/"pair-live.json").exists()
            if m[3]=="/records":
                q=parse_qs(scope["query_string"].decode("ascii"))
                if q.get("source_row")!=[str(self.anchor)] or q.get("member_path")!=[self.part]:
                    return False
            return method=="GET" and m[3] in (None,"/records","/intake")
        if (method,path) in {("POST","/api/track"),("PUT","/api/track/state")}:
            return True  # The typed body and revision are validated inside the case transaction.
        return method=="GET" and (path=="/api/graph" or re.fullmatch(r"/api/context/[0-9]+(?:/record/[0-9]+)?",path))

    def seal_revision(self, source_id, anchor_id):
        from app import analysis_snapshot, db
        source=db.q_raw("""select s.sha256,m.sha256 member_sha,s.stage,r.source_row,fs.flow_id
            from import_sessions s join import_members m on m.case_id=s.case_id and m.source_id=s.import_id
            join import_records r on r.case_id=m.case_id and r.source_id=m.source_id and r.member_path=m.member_path
            join flow_sources fs on fs.case_id=r.case_id and fs.source_id=r.source_id and fs.source_row=r.record_no
            where s.case_id=? and s.import_id=? and m.member_path=? and r.source_row=?""",
            [self.case_id,source_id,self.part,self.anchor])
        if (len(source)!=1 or source[0]["sha256"]!=self.binding["archive_sha256"] or source[0]["member_sha"]!=self.binding["member_sha256"]
                or source[0]["stage"]!="done" or int(source[0]["flow_id"])!=int(anchor_id)):
            fail()
        positions = db.q_raw("select source_row from import_records where case_id=? and source_id=? and member_path=?",
                             [self.case_id,source_id,self.part])
        registered = [r["source_row"] for r in positions]
        if len(registered) != len(self.rows)-1 or set(registered) != self.rows.keys()-{1}:
            fail()
        if db.q_raw("select 1 from import_sessions where case_id=? and import_id<>? limit 1",
                    [self.case_id,source_id]):
            fail()
        j={"revision":analysis_snapshot.revision(self.case_id),"source_id":source_id,"anchor_id":str(anchor_id)}
        state=self.directory/"pair-live.json"
        if state.exists():
            if json.loads(state.read_bytes())!=j:
                fail()
        else:
            with state.open("x") as f:
                json.dump(j,f)
