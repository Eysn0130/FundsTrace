"""Interpret the contents of the residential cell separately from its caption."""
import re
from . import table_archive

FIELD = "personnel_residence_source"
MASK = r"[*＊]{1,24}"
DIGITS = r"[0-9０-９一二三四五六七八九十百千]{1,8}"
# Only a mask or a number may occupy a free component. Suffixes have actual
# location roles independent of the name hidden behind the mask.
_LEVELS = (
    (MASK, r"(?:特别行政区|自治区|省)"),
    (MASK, r"(?:自治州|地区|市)"),
    (MASK, r"(?:自治县|县|区|旗)"),
    (MASK, r"(?:街道|乡|镇)"),
    (MASK, r"(?:社区|居委会|行政村|自然村|小区|村|组|里)"),
    (MASK, r"(?:大道|大街|胡同|巷|路|街|弄)"),
    (rf"(?:{MASK}|{DIGITS})", r"号"),
    (rf"(?:{MASK}|{DIGITS})", r"(?:号楼|栋|幢|楼|座)"),
    (rf"(?:{MASK}|{DIGITS})", r"单元"),
    (rf"(?:{MASK}|{DIGITS})", r"层"),
    (rf"(?:{MASK}|{DIGITS})", r"室"),
)
_TOKENS=tuple(re.compile(value+suffix) for value,suffix in _LEVELS)
_NUMBER_BODY = re.compile(r"(?:[+＋]?[0-9０-９*＊]{2,20})(?:[-－ ][0-9０-９*＊]{1,12})*(?:号)?")
_ADDRESS_NOUN=r"(?:家庭住址|居住地址|家庭地址|住址)"
_NOT_GIVEN=r"(?:空|为空|未填(?:写)?|未(?:予)?(?:报告|提供|登记)|不详|未知)"
_NEGATIVE=re.compile(rf"(?:{_ADDRESS_NOUN}{_NOT_GIVEN}|(?:未(?:予)?(?:填写|报告|提供|登记)){_ADDRESS_NOUN})")
_PHONE_NOTE=re.compile(r"(?:原报|实际|所填|所列|此处)?(?:内容)?(?:为|是)?(?:联络电话|联系电话|住宅电话|手机号码|电话)(?:为|是|号码为)?[：:]?\s*(.+)")
_SOURCE_ADDRESS=re.compile(rf"(?:(本行所列人员|本行人员|本人|代办人|代理人|他人)(?:的|所报|原报|自报|转述)?|(?:所报|原报))?{_ADDRESS_NOUN}(?:为|是|[：:])(.+)")
_QUERY_OPERAND = re.compile(r"(.+?)(?:仅为|只作|仅供|仅用作)(?:本次)?(?:查询|检索)(?:条件|用途)?")
_SEP = re.compile(r"[，,。；;]|[-－—](?=(?:原报|实际|所列|所填|未提供|家庭|联系|电话))")
_MESSAGES={
    "empty":"原格实空，来源没有填入家庭住址。",
    "reported_location":"原串的地点、门牌或住宅分项可以按原位核回。只在原栏记录该地址表述，不确认实际居住人。",
    "source_address_statement":"正文以完整语句明报地址并给出了可核的位置内容。只保留来源所述的角色及地址。",
    "address_not_given":"正文明确说明家庭地址未报；本条没有可采的肯定家庭住址。",
    "telephone_instead":"正文明确报告电话，并说明住址空缺或未提供。电话字面留在C10，不填入缺位的联系电话栏。",
    "labelled_phone":"正文标明所报内容为电话，未据这段话采为家庭住址或认证实际号码。",
    "number_form":"原文仅呈号码形式，是否错列及其值义待核。",
    "partially_readable":"原串仅有部分位置成分可核，完整地址和正文所指待核。",
    "query_only":"来源明示本格地点仅作检索或查询条件，未据此登记人员家庭住址。",
    "conflict":"本格存在不同或相反的用途陈述，分段保留，家庭住址未获排他核定。",
    "unresolved":"原栏有字面，正文所报用途与所指尚未核定。"
}
_TRUE={"reported_location","source_address_statement"}


def _locator(text):
    # Full-width digits can be compared without altering the stored string
    # or the original offsets. Do not NFKC-normalize general prose.
    digits=text.translate(str.maketrans("０１２３４５６７８９","0123456789"))
    if table_archive._NUMBERED_LOCATION.fullmatch(digits):
        return "location",[[0,len(text),"numbered_location"]]
    pos=0; parts=[]
    for rank,pattern in enumerate(_TOKENS):
        m=pattern.match(text,pos)
        if m:
            parts.append([pos,m.end(),"location_level_"+str(rank)])
            pos=m.end()
    if pos==len(text) and len(parts)>=2:
        return "location",parts
    if len(parts)>=2:
        return "partial",parts
    tail=re.search(rf"(?:路|街|巷|弄)(?:{MASK})?{DIGITS}号(?:{MASK})?$",text)
    if tail and tail.start()>0:
        return "partial",[[tail.start(),tail.end(),"street_and_house_number_fragment"]]
    return None,[]


def _segments(text):
    start=0
    for sep in _SEP.finditer(text):
        if sep.start()>start:yield start,sep.start()
        start=sep.end()
    if start<len(text):yield start,len(text)


def read(text, row=2):
    assertions=[]
    for a,b in _segments(text):
        while a<b and text[a].isspace():a+=1
        while b>a and text[b-1].isspace():b-=1
        if a==b:continue
        body=text[a:b];subject="unspecified";pieces=[];kind="unknown"
        if _NEGATIVE.fullmatch(body):kind="no_address"
        elif (match:=_PHONE_NOTE.fullmatch(body)) and _NUMBER_BODY.fullmatch(match[1]) and any(c.isdecimal() for c in match[1]):
            kind="labelled_phone";pieces=[[match.start(1),match.end(1),"original_phone_text"]]
        elif (query:=_QUERY_OPERAND.fullmatch(body)) and _locator(query[1])[0]=="location":
            kind="query_condition"; pieces=[[0,query.end(1),"query_operand"]]
        elif match:=_SOURCE_ADDRESS.fullmatch(body):
            loc,pieces=_locator(match[2]);shift=match.start(2)
            if loc=="location":
                kind="address_statement";subject=match[1] or "source_only"
            elif loc=="partial":kind="partial"
            pieces=[[i+shift,j+shift,t] for i,j,t in pieces]
        else:
            loc,pieces=_locator(body)
            if loc:kind=loc
            elif _NUMBER_BODY.fullmatch(body) and any(c.isdecimal() for c in body):kind="number"
        assertions.append({"span":[a,b],"meaning":kind,"stated_role":subject,"parts":[[i+a,j+a,t] for i,j,t in pieces]})
    kinds={a["meaning"] for a in assertions}
    if text=="":state="empty"
    elif kinds=={"no_address"}:state="address_not_given"
    elif kinds=={"labelled_phone","no_address"}:state="telephone_instead"
    elif kinds=={"labelled_phone"}:state="labelled_phone"
    elif kinds=={"query_condition"}:state="query_only"
    elif kinds=={"number"}:state="number_form"
    elif len(assertions)==1 and kinds=={"location"}:state="reported_location"
    elif len(assertions)==1 and kinds=={"address_statement"}:state="source_address_statement"
    elif kinds=={"partial"}:state="partially_readable"
    elif len(kinds)>1 and kinds.intersection({"address_statement","location","no_address","labelled_phone"}):state="conflict"
    else:state="unresolved"
    # Field-local statements describe C10 only. Do not infer a number for C19
    # or an association to the name merely from their respective positions.
    return {"column":10,"header_row":1,"source_row":row,"raw":text,"state":state,"assertions":assertions,
            "real_world_residence":"not_established","telephone_relocated":False}


def explanation(evidence):
    row=evidence["source_row"]
    result=f"R{row}C10 是原报家庭住址栏。"+_MESSAGES[evidence["state"]]
    if evidence["assertions"]:
        cites=[]
        for item in evidence["assertions"]:
            i,j=item["span"]
            cites.append(f"R{row}C10[{i+1}–{j}]")
            if item["meaning"]=="address_statement" and item["stated_role"] not in ("source_only","unspecified"):
                cites[-1]+=f"（来源所述：{item['stated_role']}）"
        result+=" 原文位置："+ "、".join(cites)+"。"
    if evidence["state"]=="source_address_statement" and evidence["assertions"][0]["stated_role"] in ("本行人员","本行所列人员","本人"):
        result+=f"原句所称本行人员可对照R{row}C2及R{row}C10；姓名只按原报遮盖。 " 
    return result+"完整身份、指向与实际居住情况待核。"


def field(evidence):
    if evidence["state"]=="source_address_statement" and evidence['assertions'][0]['stated_role'] in ("代办人","代理人","他人"):
        return "原文转述他人住址"
    return "原报家庭住址" if evidence["state"] in _TRUE else "家庭住址栏原答"


def valid(evidence,row):
    return (isinstance(evidence,dict) and isinstance(evidence.get("raw"),str) and len(evidence["raw"])<=256
            and type(evidence.get("source_row")) is int and evidence==read(evidence["raw"],row))
