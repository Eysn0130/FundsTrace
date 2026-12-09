"""Cited source-note decisions in an explicitly scoped ordinary intake."""
import csv
import hashlib
import io
import json
import os
import re
from pathlib import Path

from app import posting_balance_witness as balances
from app import db, posting_proposal as proofs, source_posting_scope as effect, table_import as table
from . import desktop_model_trial as models, import_ready_evidence as evidence, imports
from .cases import ServiceError
from .desktop_official_balance import official_provider
from .import_verbatim_balance import _checked_reply
from app.api.models import RepreviewRequest

OWNER_FILE = "posting-note-owner.json"
KEY = "_owner_selected_posting_rows_v1"
FIELD = "effect"
DAILY = "two_plus_one"
QUESTION = "在普通银行导入当前原表时，这一原行的原报说明，对该行是否应按已有资金条件登记账面交易有何作用？同一原行可办、明确不应入账、现有原证仍待核分别计；现实结算另证。"
active = None

def _digest(data):
    return hashlib.sha256(data).hexdigest()

def bind_ready(request, ctx, plan, session):
    if ctx["sha"]!=session["sha256"] or ctx["case"]!=int(session["case_id"]) or "_posting_selected_results" not in plan:
        raise ServiceError(409,"posting_source_changed","所选原行与活动来源不符")
    request[KEY]={**ctx,"sid":session["import_id"],"outcomes":plan["_posting_selected_results"],
                  "claims":plan.get("_posting_claim_origins",{})}

def require_current(session, ctx, revision, *, ready=True):
    grant=active.grant() if active else None
    if (not grant or _digest(models._json(grant).encode())!=ctx["owner"]
            or ctx["case"]!=int(session["case_id"]) or ctx["sid"]!=session["import_id"]
            or ctx["sha"]!=session["sha256"] or session["source_state"]!="retained"):
        raise ServiceError(409,"posting_scope_revoked","所选原件或本次资金判定授权已失效")
    if not ready and (not revision or ctx.get("write_revision")!=revision):
        raise ServiceError(409,"posting_review_changed","确认修订不一致")
    if ready:
        if not revision:
            raise ServiceError(409,"posting_revision_required","请确认当前来源核对修订")
        evidence.require_revision(session,revision)
    if not ctx.get("done"):
        raise ServiceError(409,"posting_review_busy","所选原行仍在核对")
    return grant

def for_repreview(session,request,body,revision,ballot):
    ctx=request.get(KEY)
    if ctx is None:
        if ballot:raise ServiceError(409,"posting_grant_missing","缺少所选来源授权")
        return None
    require_current(session,{**ctx,"done":True} if ballot else ctx,revision)
    if (body.mode!=session["mode"] or body.mapping!=json.loads(session["mapping_json"])
            or getattr(body,"column_edits",None) is not None
            or getattr(body,"reference_policy",None) is not None):
        raise ServiceError(409,"posting_mapping_changed","限定核对不得改变原件字段职责")
    if ballot is None:
        return {k:v for k,v in {**ctx,"choice":"","target":None}.items()
                if k not in {"single","heads","review","origin_revision","first_transport","packet_sha256","write_revision",
                             "choices","decisions"}}
    return {**ctx,**ballot}

def packet(rows,n,refs,*,daily=False):
    columns=[f"C{i}" for i in range(1,len(rows[0])+1)]
    records={f"R{n}":list(rows[n-1])}
    other={f"R{r}C{c}":rows[r-1][c-1] for r,c in refs if r!=n}
    doc={"原表头":rows[0],"物理列":columns,"所选行":n,"原行":records,"其它适用声明原格":other}
    names=[table._norm(h) for h in rows[0]]
    choices={}
    status_scope = ""
    if daily:
        doc["状态原位"] = {
            f"R{n}C{i}": value for i, (name, value) in enumerate(zip(names, rows[n-1]), 1)
            if name in table._ALIASES["status"]
        }
        status_scope = "判断原说明是否否决本笔。状态栏按原文读，未提供码义的数码不得推定成功或失败。\n"
    for i,name in enumerate(names,1):
        if daily and i>len(rows[n-1]):
            continue
        if name in effect.original._NOTE_HEADINGS | effect._ADDITIONAL_NOTES | table._ALIASES["status"] or (n,i) in refs:
            choices["BOOK_C"+str(i)]=f"C{i}所述用途不否决本笔，按独立资金条件办理"
            choices["VETO_C"+str(i)]=f"C{i}明确否决本笔实际收付，保留来源"
    choices["DEFER"]="现有原证不能排除不同解释，保留待核"
    return (QUESTION+"\n"+status_scope+"只选一个结果，选项中的列号引用该原位置。实空保留空串，行末以外为物缺。\n原据="+models._json(doc),
            {FIELD:{"type":"choice","instructions":QUESTION,"criteria":choices}})

def evaluate(rows,n,refs,code):
    """Check the proposed location, event and all of the material claims.
    A repeated memo is never its own independent source definition."""
    if code is None:return False,False,[]
    head=rows[0];line=rows[n-1]
    adverse=False
    positive=False
    direct_no=set()
    row_pending=[]
    for r,c in refs:
        raw=rows[r-1][c-1]
        nominated=table._norm(head[c-1]) in effect.original._NOTE_HEADINGS | effect._ADDITIONAL_NOTES | table._ALIASES["status"]
        # The review keeps the stricter default reading (a mention of this row,
        # table or bank counts): it only explains or confirms a held row and
        # must never discharge one the parser could still withhold.
        for scope,targ,kind in effect._claims(raw,r,statement_field=nominated):
            if scope=="row" and targ!=n:continue
            if kind=="positive":positive=True
            if kind=="negative":
                if scope=="row" and targ==n:direct_no.add((r,c))
                adverse=True
            elif kind=="pending" or kind=="follow_up":
                row_pending.append((r,c))
    if code=="DEFER":
        return bool(row_pending or adverse),True,[]
    col=int(code.split("_C")[1])
    if col>len(line):return False,False,[]
    literal=line[col-1].strip()
    if code.startswith("VETO_"):
        # Competing evidence still gets the full original parser's last word.
        strong_status=any(table._norm(h) in table._ALIASES["status"] and
                          i<len(line) and table._enum(line[i]) in effect._STRONG_STATUS for i,h in enumerate(head))
        return ((n,col) in direct_no and not positive and not strong_status and not row_pending,
                (n,col) in direct_no or bool(effect._EFFECT_MARKER.search(literal)),[[n,col]])
    bound=proofs.corroborated(head,line,col)
    verified=bool(bound and not adverse and row_pending and all(
        r==n and c<=len(head) and table._norm(head[c-1]) in effect.original._NOTE_HEADINGS | effect._ADDITIONAL_NOTES
        and line[c-1]==line[col-1] for r,c in row_pending))
    # There can be source support for discussing an identifier without enough
    # evidence to release the narrative attached to it.
    possible=bool(literal and (bound or proofs._PREFIX.match(literal) or effect._method_label(literal)))
    return verified,possible,[[n,c] for c in bound] if bound else []

class PostingReview:
    def __init__(self,directory,reader):
        self.directory=directory
        self.file=directory/OWNER_FILE
        self.reader=reader

    def grant(self):
        if not self.file.exists():return None
        value=self.reader(self.file,32768)
        if type(value)!=dict:
            raise ValueError("Invalid private source-note scope")
        keys={"action","data_dir","case_id","member_path","source_sha256","extent","rows","nonce","mode","contract_sha256"}
        mode=value.get("mode")
        if mode in ("compare", DAILY):
            keys|={"endpoints","install","protocol"}
        if mode==DAILY:
            keys.add("model_rows")
        witness = value.get("balance_witness_targets")
        if "balance_witness_targets" in value:
            keys.add("balance_witness_targets")
            if (mode not in (DAILY,"rules") or not isinstance(witness,list) or not 1<=len(witness)<=2
                    or any(type(n)!=int for n in witness) or witness!=sorted(set(witness))):
                raise ValueError("Invalid account-clock witness grant")
        if (value.keys()!=keys or
                self.directory.stat().st_uid!=os.getuid() or self.directory.stat().st_mode&0o077 or
                value["action"]!="ordinary-posting-source-choice" or value["data_dir"]!=str(self.directory) or
                type(value["case_id"]) is not int or value["case_id"]<=0 or value["member_path"]!="table.csv" or
                not all(isinstance(value[k],str) and re.fullmatch(r"[a-f0-9]{64}",value[k]) for k in ("source_sha256","contract_sha256")) or
                not isinstance(value["nonce"],str) or not re.fullmatch(r"[a-f0-9]{32}",value["nonce"])
                or mode not in ("rules","compare",DAILY) or
                type(value["extent"]) is not list or len(value["extent"])!=2 or any(type(x)!=int for x in value["extent"]) or
                not 2<=value["extent"][0]<=30000 or not 1<=value["extent"][1]<=64 or
                type(value["rows"]) is not list or not 1<=len(value["rows"])<=10 or
                any(type(x)!=int or not 2<=x<=value["extent"][0] for x in value["rows"]) or
                value["rows"]!=sorted(set(value["rows"]))):
            raise ValueError("Invalid private source-note scope")
        if witness and any(n not in value["rows"] for n in witness):
            raise ValueError("Witness target is not a selected source row")
        if mode==DAILY:
            read_rows=value["model_rows"]
            if (type(read_rows)!=list or not 1<=len(read_rows)<=len(value["rows"])
                    or any(type(n)!=int or n not in value["rows"] for n in read_rows)
                    or read_rows!=sorted(set(read_rows))):
                raise ValueError("Invalid model read scope for selected original rows")
        return value

    def open_upload(self,cid,source,suffix,size):
        g=self.grant()
        if not g:return None
        if cid!=g["case_id"] or suffix!=".csv" or size>16*1024*1024:
            raise ServiceError(403,"posting_scope_mismatch","来源或案件不属于本次核对")
        source.seek(0)
        actual=hashlib.file_digest(source,"sha256").hexdigest()
        source.seek(0)
        if actual!=g["source_sha256"]:
            raise ServiceError(403,"posting_source_mismatch","原件摘要不在本次授权内")
        h=_digest(models._json(g).encode())
        try:
            fd=os.open(self.directory/("posting-note-"+h+".used"),os.O_CREAT|os.O_EXCL|os.O_WRONLY,0o600)
        except FileExistsError:
            raise ServiceError(409,"posting_scope_spent","本次核对授权已使用") from None
        os.close(fd)
        return {"owner":h,"sha":actual,"case":cid,"rows":g["rows"],"extent":g["extent"],
                "choice":"","target":None,"done":False,
                **({"balance_witness_targets":g["balance_witness_targets"]} if g.get("balance_witness_targets") else {})}

    def observe(self,case,p):
        sid=p["import_id"]
        rv=(p.get("layout_review") or {}).get("revision")
        with db._lock:
            sess=imports._session(case,sid,"v1")
            ctx=json.loads(sess["request_json"]).get(KEY)
            if not ctx:return p
            g=require_current(sess,{**ctx,"done":True},rv)
            with imports._source(sess,snapshot=True) as stream:raw=stream.read()
        doc=p["table_summary"]["documents"][0]
        # Use the same registered decode and delimiter as the product.
        # Decoded by the reading the session's preview used (F74).
        sheet=_session_sheet(sess,raw)
        rows=sheet["rows"]
        if (sheet["sha256"]!=ctx["sha"] or [len(rows),len(rows[0])]!=ctx["extent"]
                or doc["member_path"]!="table.csv" or doc["header_rows"]!=[1]):
            raise ServiceError(409,"posting_scope_changed","活动原件表区不符")
        def fresh():
            with db._lock:
                session,_,_=evidence._ready(case,sid,rv,for_layout=True)
                require_current(session,{**ctx,"done":True},rv)
                # The retained source is re-hashed, including all other rows.
                imports._source(session)
        def complete(ballot):
            fresh()
            if ballot.get("choice") or ballot.get("choices"):
                body=RepreviewRequest(mode=p["mode"],mapping=p["mapping"],ready_revision=rv)
                return imports._repreview(case,sid,body,"v1",posting_ballot=ballot)
            with db.transaction():
                fresh()
                req=json.loads(imports._session(case,sid,"v1")["request_json"])
                req[KEY]={**ctx,**ballot}
                db.x("update import_sessions set request_json=? where import_id=?",[imports._json(req),sid])
            return p
        pending = [n for n in ctx["rows"] if ctx["outcomes"][str(n)]["reason"] == "unknown_status"]
        ballot = {"done": True, "origin_revision": rv}
        if not pending or g["mode"] == "rules":
            return complete(ballot)
        daily = g["mode"] == DAILY
        model_rows = set(g["model_rows"] if daily else ctx["rows"])
        decisions, packets = {}, {}
        for n in (pending if daily else pending[:1]):
            refs = [tuple(ref) for ref in ctx["claims"].get(str(n), [])]
            if n not in model_rows or any(row not in model_rows for row, _ in refs):
                decisions[str(n)] = {"stage": "source_witness_outside_grant"}
                continue
            if daily and not refs:
                decisions[str(n)] = {"stage": "source_posting_claim_missing"}
                continue
            state, questions = packet(rows, n, refs, daily=daily)
            window = None
            if daily and n in ctx.get("balance_witness_targets",()):
                window = balances.inspect(rows,n)
                if window.get("reviewable"):
                    state = balances.POINTER + "\n" + state
            wire = models._json({"state": state, "questions": questions}).encode()
            if len(wire) > 32000:
                decisions[str(n)] = {"stage": "source_packet_too_large"}
                continue
            packets[n] = (refs, state, questions, wire, window)

        if packets:
            try:
                endpoints = models.parse_model_endpoints(g["endpoints"])
                if (not endpoints or set(endpoints) != {*models._FIRST, models._RECHECK}
                        or any(host != "127.0.0.1" for host, _ in endpoints.values())):
                    raise ValueError("Fixed loopback decision roles required")
                maker = official_provider(g, self.directory, endpoints)
            except (ValueError, models.ProviderError):
                if not daily:
                    raise
                for n in packets:
                    decisions[str(n)] = {"stage": "model_setup_unavailable"}
            else:
                for n, (refs, state, questions, wire, window) in packets.items():
                    binding = {"case_id": int(case), "import_id": sid, "revision": rv, "member_path": "table.csv",
                               "source_row": n, "sha256": ctx["sha"]}
                    def read_window(page):
                        fresh()
                        if page!=balances.PAGE or n not in g.get("balance_witness_targets",()):
                            raise ValueError("Page outside registered scope")
                        with db._lock:
                            live,_,_=evidence._ready(case,sid,rv,for_layout=True)
                            require_current(live,{**ctx,"done":True},rv)
                            with imports._source(live,snapshot=True) as src:
                                active_sheet=_session_sheet(live,src.read())
                        if active_sheet["sha256"]!=binding["sha256"] or active_sheet["path"]!=binding["member_path"]:
                            raise ValueError("Witness member changed")
                        current=balances.inspect(active_sheet["rows"],n)
                        if not current.get("reviewable") or current!=window:
                            raise ValueError("Witness scope changed")
                        fresh()
                        return {"范围":binding,"列页":page,**current["page"]}

                    decision = _decide_row(maker, rows, refs, state, questions, binding, fresh, daily=daily,
                                           window=window,read_window=read_window)
                    decision["packet_sha256"] = _digest(wire)
                    if daily:
                        decision.update(source_cells=refs, packet_bytes=len(wire))
                    decisions[str(n)] = decision

        if not daily:
            n = pending[0]
            return complete({**ballot, "target": n, **decisions[str(n)]})
        # Only source-verified positive or negative effects are sent back
        # through the ready parser. An abstention preserves the rule result.
        choices = {n: decision["choice"] for n, decision in decisions.items()
                   if decision.get("choice") not in (None, "", "DEFER")}
        return complete({**ballot, "decisions": decisions, "choices": choices})


def _decide_row(maker, rows, refs, state, questions, binding, fresh, *, daily, window=None, read_window=None):
    n = binding["source_row"]

    def decode(value):
        answer, issue = _checked_reply(value, questions)
        code = answer[FIELD] if answer else None
        fresh()
        supported, plausible, citations = evaluate(rows, n, refs, code)
        return {"choice": code, "stage": issue or "valid", "supported": supported, "plausible": plausible,
                "citations": citations}

    def official(provider, prompt, *, offer=False):
        fresh()
        read_log = {}
        def read(page):
            value = read_window(page)
            read_log["page"]=page
            read_log["source_cells"]=sum(len(row) for row in value["原行"].values())
            read_log["page_sha256"]=_digest(models._json({k:value[k] for k in ("表头","原行")}).encode())
            return value
        offers = {balances.PAGE:window["columns"]} if offer else {}
        try:
            value = provider.review_counterparty(prompt, offers, read if offer else None, fresh, binding)
        except models.ProviderError:
            value = None
        return {**decode(value), "official": provider.official_review_receipt,
                "official_stage": provider.last_review_stage, "witness_offers":list(offers),
                "original_page_read":read_log}

    prompt = state + "\n只返回一个JSON对象，原字段及其选项=" + models._json(questions)
    result = {}
    if not daily:
        result["single"] = official(maker(), prompt)
    provider = maker()
    heads = []
    for tag in models._FIRST:
        fresh()
        try:
            first = decode(provider._native(tag, state, questions))
        except models.ProviderError:
            first = decode(None)
            if daily:
                first["stage"] = "provider_unavailable"
        heads.append(first)
    a, b = heads
    left, right = a["choice"], b["choice"]
    supported = a["supported"] and b["supported"]
    agree = left == right
    if daily:
        same_effect = bool(left and right and left.split("_C")[0] == right.split("_C")[0])
        agree = agree or (same_effect and supported)
        usable = any(head["supported"] and head["choice"] not in (None, "DEFER") for head in heads)
        disputed = not same_effect and usable
    else:
        if not agree and left and right and "_C" in left and "_C" in right:
            action, c1 = left.split("_C")
            other, c2 = right.split("_C")
            line = rows[n-1]
            agree = action == other and max(int(c1), int(c2)) <= len(line) and line[int(c1)-1] == line[int(c2)-1]
        disputed = not agree
    review = None
    # A specific typed gap can warrant a read before either proposal is
    # safe to post. An arbitrary unverified word or two abstentions cannot.
    available = bool(daily and window and window.get("reviewable") and read_window)
    def refers_to_gap(answer):
        code = answer["choice"]
        if not code or not code.startswith("BOOK_C") or answer["supported"]:
            return False
        c = int(code[6:])
        literal = rows[n-1][c-1].strip()
        if (n,c) in refs and answer["plausible"] and literal:
            return True
        return table._norm(rows[0][c-1]) in table._ALIASES["status"] and literal.isascii() and literal.isdigit()

    specific = available and left and right and any(refers_to_gap(h) for h in heads)
    # An already explicit adverse declaration cannot be discharged by a
    # running-balance comparison or a more confident model conclusion.
    if specific:
        for r,c in refs:
            raw=rows[r-1][c-1]
            if r!=n or effect._EFFECT_MARKER.search(raw) or any(
                    kind=="negative" or scope!="row" or target!=n
                    for scope,target,kind in effect._claims(raw,r)):
                specific=False
                break
    ordinary_dispute = bool(left and right and disputed and a["plausible"] and b["plausible"])
    if ordinary_dispute or (specific and a["plausible"] and b["plausible"] and not (agree and supported)):
        review = official(provider, prompt + "\n两个原答=" + models._json([left, right]),offer=bool(specific))
    choice = left if supported and agree else ""
    if not choice and review and review["supported"]:
        choice = review["choice"]
    return {**result, "choice": choice, "heads": heads, "review": review, "first_transport": provider.first_transport}


def _session_sheet(session, raw):
    """The session's original decoded as its import decoded it (F74).

    By the readings its source recorded once committed, else its preview's
    session reading: the structure reading, or only its decoding under the
    ordinary profile of a table selected into a family (table_decoding).
    """
    from . import import_posting_overlap
    readings = import_posting_overlap._registered_readings(session)
    # Cells too are read as the import read them (the cell reading, or none).
    with table.historical_cell_reading(not table.cell_read(readings)):
        return import_posting_overlap._decode_table(raw, ".csv", imports._table_profile(session), readings)[0]
