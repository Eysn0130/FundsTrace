"""Evidence for two reported document fields in a rectangular residential reply."""
from hashlib import sha256
import re

# The original type holder is the institution's response. None of these
# categories verifies a document or resolves the holder of a number.
_UNSPECIFIED = re.compile(r"(?:其[他它](?:类|类别)?(?:证件|证照|证明文件)|(?:证件|证照)(?:类型|类别)(?:未注明|不详|未知))")
_NO_TYPE = re.compile(r"(?:未(?:给出|提供|填写)(?:证件|证照)(?:类型|类别)|未报(?:证件|证照)(?:类型|类别))")
_NO_NUMBER = re.compile(r"(?:未(?:给出|提供|填写)(?:证件|证照)(?:号|号码)|(?:证件|证照)(?:号|号码)(?:不详|未知))")
_QUERY_ONLY = re.compile(r"(?:只|仅)(?:供|作|用于)?(?:查询|检索)(?:条件)?")
_IDENTIFIER = re.compile(r"[A-Za-z0-9]+(?:[-/][A-Za-z0-9]+)*")
_ROLES={"personal_type_reported","unspecified_type_reported","no_type_reported","type_blank","query_type_response"}
_FORMS={"identifier_literal","number_form_unresolved","number_blank","no_number_reported","query_number_response"}


def read_type(text):
    if text=="":return "type_blank"
    if text in ("身份证","居民身份证"):return "personal_type_reported"
    if _UNSPECIFIED.fullmatch(text):return "unspecified_type_reported"
    if _NO_TYPE.fullmatch(text):return "no_type_reported"
    if _QUERY_ONLY.fullmatch(text):return "query_type_response"
    return None


def number_form(text):
    if text=="":return "number_blank"
    if _NO_NUMBER.fullmatch(text):return "no_number_reported"
    if _QUERY_ONLY.fullmatch(text):return "query_number_response"
    if not 1<=len(text)<=64 or not _IDENTIFIER.fullmatch(text) or not any(c.isdigit() for c in text):
        return None
    # Digits and phone-like sequences may coincide with identifiers. These
    # categories describe only the received token under the source caption.
    if text.isdigit() or not any(c.isalpha() for c in text):
        return "number_form_unresolved"
    return "identifier_literal"


def _number_representation(text, form):
    if form not in ("identifier_literal","number_form_unresolved"):
        return text
    return "".join("A" if c.isascii() and c.isalpha() else "0" if c.isdecimal() else c for c in text)


def _source_operand(clause):
    m=re.fullmatch(r"(?:的)?(?:所报|原报|填写的|所填|记载的)[「“]?([^「」“”，,；;。]{1,64}?)[」”]?(?:有误|不符|需核对|待核|应撤回)",clause)
    return m[1] if m else None


def cited_document(clause, column, source, row):
    """Return only what the clause establishes about its actual physical operand."""
    literal=_source_operand(clause)
    if literal is not None:
        exact=(literal==source["original_type_response"] if column==2 else
               sha256(literal.encode()).hexdigest()==source["identifier_sha256"])
        # A shared string or a code shape does not identify a different holder.
        return [row],[column],"document_source_value" if exact else "document_value_unverified"
    query=re.fullmatch(r"(?:仅|只)(?:为|是|作(?:为)?|供|用于|用作)?(?:查询|检索)(条件|用途|类型|类别|类型码|类别码|编号|号码|标识符|参考号)?",clause)
    if query:
        term=query[1]
        operand=2 if term in ("类型","类别","类型码","类别码") else 3 if term in ("编号","号码","标识符","参考号") else column
        return [row],sorted({column,operand}),"document_query_use" if operand==column else "inconsistent_column"
    return None


def response(cells):
    type_text,number=cells[1:3]
    type_use=read_type(type_text)
    form=number_form(number)
    if type_use is None or form is None:
        return None
    # Require a complete type response and a physical identifier position.
    # Where both are empty, neither is a witness for this material family.
    if type_use=="type_blank" and form in ("number_blank","number_form_unresolved"):
        return None
    return {"type_column":2,"number_column":3,"original_type_response":type_text,"type_use":type_use,
            "identifier_form":form,"identifier_length":len(number),"identifier_evidence":_number_representation(number,form),
            "identifier_sha256":sha256(number.encode()).hexdigest(),
            "document_subtype_verified":False,"owner_verified":False}


def valid(value,states):
    if not isinstance(value,dict) or set(value)!={"type_column","number_column","original_type_response","type_use",
            "identifier_form","identifier_length","identifier_evidence","identifier_sha256","document_subtype_verified","owner_verified"}:
        return False
    text=value["original_type_response"];form=value["identifier_form"];length=value["identifier_length"];digest=value["identifier_sha256"]
    sample=value["identifier_evidence"]
    if (not isinstance(sample,str) or len(sample)!=length or number_form(sample)!=form
            or _number_representation(sample,form)!=sample):
        return False
    if form not in ("identifier_literal","number_form_unresolved") and sha256(sample.encode()).hexdigest()!=digest:
        return False
    return (type(value["type_column"]) is int and value["type_column"]==2 and type(value["number_column"]) is int and value["number_column"]==3
            and isinstance(text,str) and len(text)<=64 and isinstance(value["type_use"],str) and value["type_use"] in _ROLES and read_type(text)==value["type_use"]
            and isinstance(form,str) and form in _FORMS and type(length) is int and 0<=length<=64
            and isinstance(digest,str) and re.fullmatch(r"[0-9a-f]{64}",digest) is not None
            and (text=="")==(states[1]=="blank") and (form=="number_blank")==(states[2]=="blank")
            and (form=="number_blank")==(length==0)==(digest==sha256(b"").hexdigest())
            and not (text=="" and form in ("number_blank","number_form_unresolved"))
            and value["document_subtype_verified"] is False and value["owner_verified"] is False)


def qualification_inputs(cells, evidence):
    # Exact negative/empty type or number responses only qualify that field.
    # An unscoped query-only reply can qualify the source's proposed subject
    # and address as well. Pass its actual origin through the existing full
    # table note binder. No unrecognized prose is allowed as an identifier.
    return [[col,cells[col-1]] for col,key,flag in (
        (2,"type_use","query_type_response"),(3,"identifier_form","query_number_response"))
        if evidence[key]==flag]


def certified_scope(evidence, basis, references):
    by_col=dict(basis["notes"])
    if (2 in by_col)!=(evidence["type_use"]=="query_type_response"):
        return False
    if 2 in by_col and by_col[2]!=evidence["original_type_response"]:
        return False
    if (3 in by_col)!=(evidence["identifier_form"]=="query_number_response"):
        return False
    if 3 in by_col:
        cell=by_col[3]
        if number_form(cell)!="query_number_response" or sha256(cell.encode()).hexdigest()!=evidence["identifier_sha256"]:
            return False
    return True


def affected_fields(references):
    return sorted({col for ref in references for col in ref[4] if col in (2,3)})


def reason(scope):
    doc=scope["reported_document"];r=scope["source_row"]
    kind={"unspecified_type_reported":"原答是未细分的证照类别","personal_type_reported":"原表填列个人证件类型文字，证件本身未经核验",
          "no_type_reported":"原答未提供具体类型","type_blank":"原格为空，未给类型","query_type_response":"原答仅为查询限定"}[doc["type_use"]]
    identifier={"identifier_literal":"有原报标识字串，原样保留","number_form_unresolved":"有号码形式的原答，不能据字形决定证件类别",
                "number_blank":"原格为空，未给号码","no_number_reported":"原答称未提供号码","query_number_response":"原答仅作查询条件"}[doc["identifier_form"]]
    qualified=scope["document_columns_qualified"]
    restriction="" if not qualified else ("本表另有涉及"+ "、".join(f"R{r}C{c}" for c in qualified)
                  +"的原位说明。该项只保留原报，所指的实际类型或号码不能采用。")
    return restriction+f"本条住宅联系资料以R{r}C1的反馈名称栏原答列示。R{r}C2{kind}。R{r}C3{identifier}。该行只能关联所报字段，号码的证照细类、真实性和持有人另待依据。"
