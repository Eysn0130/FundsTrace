"""Resolve source qualifications in one physically bounded residential report."""
from hashlib import sha256
import re

_ROW = r"[1-9][0-9]{0,6}"
_COORD = re.compile(rf"(?:R({_ROW})C({_ROW})|第({_ROW})行第({_ROW})列)",re.I)
_ROW_PREFIX = re.compile(rf"(第({_ROW})行|本条记录|该条记录|本行记录|本条|本行|此行|该行|上一行|下一行)")
_COLUMNS = {"开户名称":1,"姓名栏":1,"名称栏":1,"证照类型":2,"证照号码":3,
            "住宅地址":4,"住址栏":4,"住宅栏":4,"地址栏":4,"住宅电话":5,"电话栏":5}
_LIMITED = re.compile(r"^(?:(?:只|仅)(?:限于|限|针对|涉及|对)?|限于|针对|关于|就)\s*")
_PHONE = re.compile(r"\+?[0-9()（） -]{5,30}")
_ANAPHORA = re.compile(r"(?:所指|所述|该称谓所指)(?:的)?(?:物理)?(?:行|记录|原行)(?:号)?(?:尚|仍|有)?待(?:核|确认|核对|核实)[。.]?")
_NAMED_DISPUTE = re.compile(r"[「“]?([^「」“”，,。；;：:]{1,64}?)[」”]?的(?:所报)?(?:自然人(?:称谓|姓名)?|主体|身份|开户人|称谓|住址|住宅地址)(?:有误|不成立|待核(?:实)?)[。.]?")
_SUBJECT = r"(?:所报|所列|所指|所述|原报|记载的)?(?:自然人(?:姓名)?|开户人|人物|主体|姓名|名称|单位|称谓|住址|地址|归属|证照类型|证照号码|电话)"
_DISPUTE = re.compile(rf"(?:原文|原答|原记载|栏|的)?(?:{_SUBJECT})?(?:有误|错误|不符|不成立|待核(?:实|对)?|未获证实|不能确认|应予撤回)[。.]?")
_DESIGNATION = re.compile(r"(?:的)?[「“]?([^「」“”，,。；;：:]{1,64}?)[」”]?(?:为|系|是)(?:单位名称|机构称谓|查询对象|查询申请人|代办人|代理人|非自然人)[。.]?")
_INTRO = re.compile(r"^(?:更正|补正|说明|勘误|核对说明)\s*[：:]\s*")
_CELL_TOPIC = re.compile(r"(?:本栏|本格|此栏|该格)(?:的)?(?:电话|号码|住宅电话)?(?:待核(?:实|对)?|未提供|未知|仅供查询|只作回访)[。.]?")
_OUTSIDE = re.compile(r"(?:另案|其他案件|其他表|另一份报告)(?:的)?(?:记录|资料|备注|电话)?(?:与本(?:表|条记录)无关|不适用于本表)[。.]?")
_SCOPE_MARK = re.compile(r"R[0-9]+C[0-9]+|第[0-9]+行|上一行|下一行|本条|本行|该行|另案|本栏|本格|此栏|该格|[：:]|(?:主体|人物|自然人|姓名|称谓|电话|地址)(?:有误|待核)|(?:为|系|是)(?:单位名称|机构称谓|查询对象|代办人)")
_SEPARATORS = re.compile(r"[，,；;。]")
_MAX_TEXT = 512
_MAX_NOTES = 48
_MAX_LINKS = 32
_HASH = re.compile("[0-9a-f]{64}")
_RELATED=(1,4)


def digest(text):
    return sha256(text.encode("utf-8")).hexdigest()


def local_basis(cells, name_use, residence_use, phone_use):
    # Certified telephone forms and original empty cells have no grammatical
    # scope. Store their type, never a duplicate of the telephone number.
    notes=[]
    for col in (1,4,5):
        if col > len(cells):
            continue
        text=cells[col-1]
        if text=="" or col!=5 and not text.strip():
            continue
        if col==5:
            if phone_use not in ("query_reply","reply_unverified"):
                continue
        elif col==1:
            if name_use!="unverified_response" or not (_SCOPE_MARK.search(text) or len(text)>4):
                continue
        else:
            if name_use in ("co_referred_designation","source_named_person") or not _SCOPE_MARK.search(text):
                continue
        if len(text)>_MAX_TEXT:
            return None
        notes.append([col,text])
    return {"name_digest":digest(cells[0]),"address_digest":digest(cells[3]),
            "initial_name_use":name_use,"initial_residence_use":residence_use,"notes":notes}


def _statements(text):
    # References inside quotations are not reference operators. Keep any
    # compound quotation as one unbound item rather than detaching a suffix.
    start=i=0;closed=[]
    pairs={"“":"”","「":"」","（":"）","(":")",'"':'"'}
    while i<=len(text):
        if i==len(text) or not closed and _SEPARATORS.fullmatch(text[i]):
            first=start;last=i
            while first<last and text[first].isspace():first+=1
            while last>first and text[last-1].isspace():last-=1
            if first<last: yield first,last,text[first:last]
            start=i+1
        elif closed and text[i]==closed[-1]:closed.pop()
        elif text[i] in pairs:closed.append(pairs[text[i]])
        i+=1


def _column_prefix(text):
    for label,column in sorted(_COLUMNS.items(),key=lambda item:-len(item[0])):
        if text.startswith(label):return column,text[len(label):].lstrip("的 ：:")
    return None,text


def _role_fields(tail):
    if any(w in tail for w in ("自然人","人物","主体","开户人")):
        return [1,4]
    if any(w in tail for w in ("名称","称谓","姓名")):
        return [1]
    if any(w in tail for w in ("住址","地址")):
        return [4]
    if "证照类型" in tail:return [2]
    if "证照号码" in tail:return [3]
    if "电话" in tail:return [5]
    return []


def _clause_targets(text, origin, column, names, addresses, last, antecedent, documents=None):
    body=_INTRO.sub("",text,count=1).strip()
    if _ANAPHORA.fullmatch(body) and antecedent:
        return list(antecedent),list(_RELATED),"cited_rows_not_resolved"
    if column==5 and _PHONE.fullmatch(body) and sum(c.isdecimal() for c in body)>=5 and any(c in "123456789" for c in body):
        return [],[],"telephone_literal"
    limited=_LIMITED.match(body)
    if limited:
        tail=body[limited.end():]
        if _COORD.match(tail) or _ROW_PREFIX.match(tail):
            body=tail
    if _OUTSIDE.fullmatch(body) or _CELL_TOPIC.fullmatch(body):
        return [],[],"field_or_other_source"
    if coord:=_COORD.match(body):
        n,c=map(int,(coord[1] or coord[3],coord[2] or coord[4]))
        tail=body[coord.end():].strip(" ：:")
        if 2<=n<=last and 1<=c<=5:
            if documents is not None and c in (2,3):
                from . import reported_document_fields
                resolved=reported_document_fields.cited_document(tail,c,documents[n],n)
                if resolved is not None:
                    return resolved
            if _DISPUTE.fullmatch(tail):
                roles=_role_fields(tail)
                if roles and c not in roles:
                    return [n],sorted({c,*roles}),"inconsistent_column"
                return [n],[c],"physical_cell"
            claim=_DESIGNATION.fullmatch(tail)
            if claim:
                matched=names.get(digest(claim[1]),())
                if c==1 and n in matched:
                    return [n],[c],"physical_cell_and_designation"
                if matched:
                    return sorted({n,*matched}),sorted({c,1,4}),"inconsistent_designation_or_column"
                return range(2,last+1),list(_RELATED),"scope_unverified"
        # A malformed or inconsistent address cannot be used to rule out
        # the other rows. The original coordinate is still in the citation.
        return range(2,last+1),list(_RELATED),"scope_unverified"
    if row_mark:=_ROW_PREFIX.match(body):
        if row_mark[2]:n=int(row_mark[2])
        else:n=origin+{"上一行":-1,"下一行":1}.get(row_mark[1],0)
        tail=body[row_mark.end():].lstrip("的 ：:")
        c,rest=_column_prefix(tail)
        if 2<=n<=last and _DISPUTE.fullmatch(rest):
            return [n],([c] if c else list(_RELATED)),"stated_row"
        claim=_DESIGNATION.fullmatch(rest)
        if 2<=n<=last and claim and n in names.get(digest(claim[1]),()):
            return [n],([c] if c else list(_RELATED)),"stated_row_and_designation"
    claim=_DESIGNATION.fullmatch(body) or _NAMED_DISPUTE.fullmatch(body)
    if claim:
        owners=names.get(digest(claim[1]),())
        if owners:
            return owners,list(_RELATED),"cited_designation" if len(owners)==1 else "multiple_matching_rows"
    quote=re.fullmatch(r"[「“](.+)[」”](?:的)?(?:表述|陈述|记载)(?:有误|待核|不成立)",body)
    if quote:
        owners=addresses.get(digest(quote[1]),())
        if owners:return owners,list(_RELATED),"cited_description" if len(owners)==1 else "multiple_matching_rows"
    c,rest=_column_prefix(body)
    cols=[c] if c and _DISPUTE.fullmatch(rest) else list(_RELATED)
    return range(2,last+1),cols,"scope_unverified"


def referenced_rows(bases, *, documents=None):
    """Map qualified source statements to rows without using display order."""
    if set(bases)!=set(range(2,len(bases)+2)):
        return None
    if documents is not None and documents.keys()!=bases.keys():
        return None
    names={};addresses={};result={r:[] for r in bases}
    for r,b in bases.items():
        names.setdefault(b["name_digest"],[]).append(r)
        addresses.setdefault(b["address_digest"],[]).append(r)
    note_count=0
    for origin,base in sorted(bases.items()):
        for col,text in base["notes"]:
            antecedent=set()
            for start,end,literal in _statements(text):
                note_count+=1
                if note_count>_MAX_NOTES:return None
                targets,cols,kind=_clause_targets(literal,origin,col,names,addresses,len(bases)+1,antecedent,documents)
                # Only an explicit anaphoric subject can use this set. A bare
                # conjunction or an unrelated sentence never inherits it.
                if kind=="scope_unverified":
                    antecedent=set(range(2,len(bases)+2))
                elif targets and kind!="cited_rows_not_resolved":
                    antecedent.update(targets)
                for dest in targets:
                    result[dest].append([origin,col,start,end,cols,kind,literal])
                    if len(result[dest])>_MAX_LINKS:return None
    return result


def qualified(base, links):
    cols={c for *_,affected,kind,literal in links for c in affected}
    name,addr=base["initial_name_use"],base["initial_residence_use"]
    if cols.intersection(_RELATED) and name in ("source_named_person","co_referred_designation"):
        name="name_form_in_column"
    if 4 in cols and addr=="reported_under_caption":
        addr="column_text_unresolved"
    # The source response is a designation, not an authenticated natural
    # person, account, or ownership relation. Qualifications are separate.
    designation=("source_designation" if name in ("name_form_in_column","co_referred_designation","source_named_person")
                 and 1 not in cols else "qualified_response" if 1 in cols else "original_reply")
    return name,addr,designation


def valid_basis(base, *, number_and_type=False):
    if type(base)!=dict or set(base)!={"name_digest","address_digest","initial_name_use","initial_residence_use","notes"}:
        return False
    if not all(isinstance(base[k],str) and _HASH.fullmatch(base[k]) for k in ("name_digest","address_digest")):
        return False
    if not all(type(base[k]) is str for k in ("initial_name_use","initial_residence_use")):
        return False
    notes=base["notes"]
    return (type(notes)==list and len(notes)<=(5 if number_and_type else 3) and all(type(pair)==list and len(pair)==2 and type(pair[0]) is int
            and pair[0] in ((1,2,3,4,5) if number_and_type else (1,4,5)) and type(pair[1]) is str and 0<len(pair[1])<=_MAX_TEXT for pair in notes)
            and [pair[0] for pair in notes]==sorted({pair[0] for pair in notes})
            and all(digest(t)==base["name_digest"] for c,t in notes if c==1)
            and all(digest(t)==base["address_digest"] for c,t in notes if c==4))
