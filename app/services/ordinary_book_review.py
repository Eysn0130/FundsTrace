"""One owner-approved source direction question on an ordinary desktop upload."""
import hashlib
import json
import os
import re

from app import db, retained_directions as rd, source_column_use, table_import as table
from . import desktop_model_trial as models, imports, import_ready_evidence
from .cases import ServiceError
from .desktop_official_balance import official_provider
from .import_verbatim_balance import _checked_reply

OWNER_FILE = "book-direction-owner.json"
KEY = "_ordinary_book_direction_receipt"
QUESTION = "根据本表实际原证，这一行能否确定为本账原报入账、本账原报出账，还是本账方向待核？只交一个有据结论，必要引用须指向本表原位。账面来源解释不推资金效力或实际结算。"
FIELD = "direction"
CHOICES = {"in": "本账原报入账", "out": "本账原报出账", "DEFER": "本账方向待核"}
active = None


def digest(b):
    return hashlib.sha256(b).hexdigest()


def packet(rows, n, relevant):
    # Ragged arrays retain physical absence; a present empty string stays empty.
    original = {"表头": rows[0], "物理列": [f"C{i}" for i in range(1, len(rows[0])+1)], "所选行": n,
                "原行": [{"R": k, "原格": rows[k-1]} for k in sorted({n, *relevant})]}
    return (QUESTION + "\n原行按物理原序；数组终点以外为物缺，空字符串为实空。\n原据=" + models._json(original),
            {FIELD: {"type": "choice", "instructions": QUESTION, "criteria": CHOICES}})


def original(session, grant):
    profile = imports._table_profile(session)
    if (session["suffix"] != ".csv" or session["size_bytes"] > 65536
            or session["sha256"] != grant["source_sha256"]
            or profile not in table.CURRENT_CSV_DIRECTION_ROWS_PROFILES):
        raise ServiceError(409, "direction_scope_changed", "原件、范围或当前解析修订不符")
    declared_codes = profile == table.CSV_DECLARED_DIRECTION_ROWS_PROFILE
    with imports._source(session, snapshot=True) as stream:
        sheet = table._physical_csv_sheet(stream.read(), declared_codes=declared_codes)
    rows = sheet["rows"]
    if ([len(rows),len(rows[0])] != grant["extent"] or any(len(row)>len(rows[0]) for row in rows)
            or sheet["sha256"] != grant["source_sha256"]):
        raise ServiceError(409, "direction_scope_changed", "原格范围不符")
    region = source_column_use.SourceColumns(sheet, None, direction_rows=True, declared_codes=declared_codes).direction_rows
    n = grant["source_row"]
    if region is None or n not in region.records:
        raise ServiceError(422, "direction_row_unbound", "所选原行未绑定到当前表区")
    return region, rows


def inspect_choice(region, rows, n, code):
    """Recheck the nominated side's literal, independently sourced parties,
    viewpoint or named legs, and every alternative under the current header."""
    r = rows[n-1]
    slots = [{i} for i in range(len(r))] if len(r)==len(rows[0]) else region._short(r)
    c = region._location(slots, region.column) if slots else None
    if c is None or n in region.cross_refs:
        return code=="DEFER", False
    mark = table._enum(r[c])
    literal = rd._movement(mark)
    # Re-read the original parties, perspective declarations and opposing
    # named legs; no prior receipt or normalized direction is an input.
    scopes, uncertain, _ = region._read_scopes(n, r, slots)
    side, owner, scope = region._own_side(r, slots, mark, scopes, uncertain)
    if code == "DEFER":
        return side is None, side is None
    complete = side is not None and owner is not None and scope and scope["account"]=="own"
    has_parties = all(any(region._location(slots,i) is not None and rd._book_value(r[region._location(slots,i)])
                          for i in group) for group in (region.owners,region.peers))
    return bool(code==literal and complete and side==code), bool(code==literal and has_parties and
            scope and scope["basis"] not in {"scope_conflict","leg_conflict","unresolved_scope"})


class BookReview:
    def __init__(self, directory, read_private):
        self.directory = directory
        self.file = directory / OWNER_FILE
        self.read_private = read_private

    def grant(self):
        if not self.file.exists():
            return None
        obj=self.read_private(self.file,32768)
        if (self.directory.stat().st_mode & 0o077 or self.directory.stat().st_uid != os.geteuid()
                or set(obj)!={"action","data_dir","case_id","member_path","source_sha256","source_row","extent","endpoints","install","protocol"}
                or obj["action"]!="retained-book-direction-v1" or obj["data_dir"]!=str(self.directory)
                or obj["member_path"]!="table.csv" or type(obj["case_id"]) is not int or obj["case_id"]<=0
                or not re.fullmatch(r"[0-9a-f]{64}",obj["source_sha256"])
                or type(obj["extent"]) is not list or len(obj["extent"])!=2
                or not all(type(x) is int for x in obj["extent"]) or not 2<=obj["extent"][0]<=5
                or not 1<=obj["extent"][1]<=64 or type(obj["source_row"]) is not int
                or not 2<=obj["source_row"]<=obj["extent"][0]):
            raise ValueError("Invalid private source direction scope")
        return obj

    def observe(self, case, preview):
        g=self.grant()
        if g is None or g["case_id"]!=int(case) or not preview.get("layout_review"):
            return preview
        sid=preview["import_id"]
        rv=preview["layout_review"]["revision"]
        with db._lock:
            session=imports._session(case,sid,"v1")
            if session["sha256"]!=g["source_sha256"]:
                return preview
        n=g["source_row"]
        def fresh():
            with db._lock:
                if self.grant()!=g:
                    raise ServiceError(409,"direction_scope_revoked","授权已撤回")
                s,_,_=import_ready_evidence._ready(case,sid,rv,for_layout=True)
                return original(s,g)
        region,rows=fresh()
        if region.records[n]["own_direction"] is not None:
            return preview
        endpoints=models.parse_model_endpoints(g["endpoints"])
        if not endpoints or set(endpoints)!={*models._FIRST,models._RECHECK} or any(h!="127.0.0.1" for h,_ in endpoints.values()):
            raise ValueError("Only three fixed loopback roles may receive this original")
        owner=digest(models._json(g).encode())
        marker=self.directory/("book-direction-"+owner+".used")
        try:
            fd=os.open(marker,os.O_CREAT|os.O_EXCL|os.O_WRONLY,0o600)
        except FileExistsError:
            return preview
        os.close(fd)
        provider=official_provider(g,self.directory,endpoints)()
        cross={r for r,_,_,_ in region.cross_refs.get(n,())}
        state,qs=packet(rows,n,cross)
        binding={"case_id":int(case),"import_id":sid,"revision":rv,"member_path":"table.csv","source_row":n,"sha256":session["sha256"]}
        def assess(value):
            ans,issue=_checked_reply(value,qs)
            code=ans[FIELD] if ans else None
            checked,record=fresh()
            supports,plausible=inspect_choice(checked,record,n,code) if code else (False,False)
            return {"choice":code,"stage":issue or "valid","supported":supports,"source_supported_reading":plausible}
        heads=[]
        for tag in models._FIRST:
            fresh()
            try: value=provider._native(tag,state,qs)
            except models.ProviderError: value=None
            heads.append(assess(value))
        a,b=heads
        review=None
        if a["choice"] and b["choice"] and a["choice"]!=b["choice"] and any(x["source_supported_reading"] for x in heads):
            # Existing contrary declarations are already in the first packet.
            # A different row is offered only when it anchors a genuinely
            # applicable registered layout not already in that packet.
            unseen=[k for k,f in region.records.items() if k not in cross|{n} and
                    region.ledger_projection and (f.get("book_scope") or {}).get("basis")=="registered_layout"]
            offers={"P1":[1,len(rows[0])]} if unseen else {}
            def read(page):
                if page!="P1" or not unseen:
                    raise ValueError("not an authorized source witness")
                _,raw=fresh()
                k=unseen[0]
                return {"范围":binding,"列页":page,"表头":[f"C{i}｜{v}" for i,v in enumerate(raw[0],1)],
                        "原行":{f"R{k}":{f"C{i}":["text",v] for i,v in enumerate(raw[k-1],1)}}}
            prompt=state+"\n两份原答="+models._json([a["choice"],b["choice"]])+"\n只返回一个JSON对象，输出="+models._json(qs)
            try:value=provider.review_counterparty(prompt,offers,read if offers else None,fresh,binding)
            except models.ProviderError:value=None
            review=assess(value)
        choice=a["choice"] if a["supported"] and b["supported"] and a["choice"]==b["choice"] else (
            review["choice"] if review and review["supported"] else None)
        with db.transaction():
            fresh()
            req=json.loads(imports._session(case,sid,"v1")["request_json"])
            req[KEY]={**binding,"owner":owner,"heads":heads,"review":review,"choice":choice,
                      "first_transport":provider.first_transport,"official":provider.official_review_receipt,
                      "review_stage":provider.last_review_stage if review else None}
            db.x("update import_sessions set request_json=? where import_id=?",[imports._json(req),sid])
        return preview


def check_owner(session, record, revision):
    g=active.grant() if active else None
    if (not g or digest(models._json(g).encode())!=record["owner"] or revision!=record["revision"]
            or session["sha256"]!=record["sha256"] or session["case_id"]!=record["case_id"]
            or session["import_id"]!=record["import_id"]):
        raise ServiceError(409,"direction_scope_revoked","本次原行核对修订或授权已失效")
    return g


def apply(session, receipt, plan):
    if not receipt or not receipt["choice"]:
        return
    g=check_owner(session,receipt,receipt["revision"])
    region,rows=original(session,g)
    n=receipt["source_row"]
    ok,_=inspect_choice(region,rows,n,receipt["choice"])
    if not ok or not plan or plan["rows"]:
        raise ServiceError(409,"book_direction_source_changed","来源不能支持所提账方")
    for item in plan["records"]:
        if item["member_path"]=="table.csv" and item["source_row"]==n:
            # The same registered source is the authority at this consumer.
            # A verified abstention preserves the complete pending proof.
            fact=region.records[n]
            if (fact["own_direction"] or "DEFER")!=receipt["choice"]:
                raise ServiceError(409,"book_direction_conflict","原账方证明有冲突")
            item["details"][rd.DETAIL]=models._json(fact)
            item["details"]["reason"]+=" 本次单行核对已按原位复验。"
            return
    raise ServiceError(409,"book_direction_row_missing","正式来源缺少所选原行")
