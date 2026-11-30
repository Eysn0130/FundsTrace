"""Interpret source declarations in one closed bank measure feedback table."""
from datetime import date
from decimal import Decimal
import json
import re


COLUMNS = (
    ("反馈单位", "feedback_unit"),
    ("审批表", "reported_approval_text"),
    ("查询对象名称", "query_object_name"),
    ("证件类型", "query_document_type"),
    ("证件号码", "query_document_number"),
    ("账号", "query_account_reference"),
    ("措施序号", "reported_measure_reference"),
    ("冻结开始日", "reported_measure_start_day"),
    ("冻结截止日", "reported_measure_end_day"),
    ("冻结机关名称", "reported_measure_authority"),
    ("冻结金额", "reported_measure_amount_literal"),
    ("备注", "reported_measure_remark"),
    ("冻结措施类型", "reported_measure_type_literal"),
)
HEADINGS = tuple(heading for heading, _ in COLUMNS)
DETAIL_FIELD = "reported_measure_feedback"
_UNKNOWN = {"未知", "不明", "不详", "未核实", "待核", "未查明", "无法确认", "不确定", "未提供"}
_REFERENCE = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]{0,79}")
_DECIMAL = re.compile(r"[+-]?[0-9]{1,60}(?:\.[0-9]{1,60})?")
_DAY_FORMAT = re.compile(r"[0-9]{8}|[0-9]{4}-[0-9]{2}-[0-9]{2}")
_TABLE_MARKER = r"(?:本|全|该|整|此)(?:张|份)?表"
_TABLE_SCOPE = re.compile(rf"^{_TABLE_MARKER}(?:各行|全部记录|所有记录)?")
_ROW_SCOPE = re.compile(r"^(?:本条反馈|本条记录|本记录|该记录|此记录|本条|该条|此条)")
_RANGE_REFERENCE = re.compile(rf"{_TABLE_MARKER}|以上|以下|上述|下列|其他行|另一行|前一条|后一条")
_OTHER_RECORD = r"(?:另案|其他案件|他人|其他账户)"
_OTHER_RECORD_REFERENCE = re.compile(_OTHER_RECORD)
_OUTSIDE_SCOPE = re.compile(rf"{_OTHER_RECORD}(?:备注|记录|资料|说明)?"
                            rf"(?:与{_TABLE_MARKER}无关|不适用于{_TABLE_MARKER})[。.]?")
_DOCUMENT_REFERENCE = r"(?:审批(?:单|表|文书)号|查控申请(?:单|文书)号|申请(?:单)?号|文书号)[ ：:]*[A-Za-z0-9][A-Za-z0-9_-]{0,79}"
_REFERENCE_SUFFIX = re.compile(rf"(?:（{_DOCUMENT_REFERENCE}）|\({_DOCUMENT_REFERENCE}\))$")
_STATES = {
    "已冻结": "execution_reported", "已执行冻结": "execution_reported", "已采取冻结措施": "execution_reported",
    "已解冻": "release_reported", "已解除冻结": "release_reported", "已解除": "release_reported",
    "未执行": "nonexecution_reported", "未冻结": "nonexecution_reported", "尚未执行": "nonexecution_reported",
    "无措施": "no_measure_reported", "无冻结措施": "no_measure_reported", "未采取措施": "no_measure_reported",
    "仅查询": "query_only", "仅供查询": "query_only", "仅为查询": "query_only", "仅作查询": "query_only",
    "仅申请": "application_only", "仅为查控申请": "application_only", "仅提交查控申请": "application_only",
    "待审批": "application_only", "申请待审批": "application_only", "查控申请待审批": "application_only",
    "未知": "insufficient", "状态不明": "insufficient", "执行状态不明": "insufficient",
    "是否执行未知": "insufficient", "是否冻结未知": "insufficient", "执行情况未提供": "insufficient", "待核": "insufficient",
}
_LIMITING = {"nonexecution_reported", "no_measure_reported", "query_only", "application_only"}
_REMARKS = {"absent", "statement_incomplete", "row_statement", "table_statement",
            "uninterpreted", "scope_unverified", "range_unverified", "outside_scope"}
_OUTCOMES = {
    "execution_reported": "原报陈述已实施冻结，实际法律效力未核",
    "release_reported": "原报陈述已解除，实际现状未核",
    "nonexecution_reported": "原报陈述未执行，所填措施字段仅按原页保留",
    "no_measure_reported": "原报陈述无措施，所填字段按原位保留",
    "query_only": "原报限定为查询",
    "application_only": "原报限定为申请或待审批",
    "insufficient": "现有反馈不能确认措施状态",
    "conflict": "原报语句存在相反限定，措施状态待核",
    "measure_fields_reported": "来源填列措施资料，措施实际实施与当前法律效力未核",
}


def _day(text):
    if not _DAY_FORMAT.fullmatch(text):
        return None
    compact = text.replace("-", "")
    try:
        return date(int(compact[:4]), int(compact[4:6]), int(compact[6:8]))
    except ValueError:
        return None


# Offsets below count Unicode code points in the unmodified original cell.
# Uninterpreted clauses are carried through the same ledger as recognized ones.
_FIELDS = (2, 12, 13)
_QUOTES = {"“":"”", "「":"」", "『":"』", "（":"）", "(":")", "【":"】", "[":"]", "《":"》", '"':'"'}
_BREAK = re.compile(r"[；;。！？!?，,、]|或者|或是|或|以及|并且|且|并(?!非|未|不)|及|和|与|同时|随后|继而|之后|然后|后(?=已|未|无)")
_OTHER = re.compile(r"^(?:另案|他案|他人|其他(?:账户|案件|记录|措施)|(?:前|上|下|后|另|别)一?(?:笔|条)(?:记录|措施)?|另一账户)")
_TIME = re.compile(r"^((?:上|前|下|后)一?(?:时点|时刻|阶段|期间)|此前|先前|原先|当时|曾经|先|曾|随后|继而|之后|然后|后来|现已|目前|当前|现|后)")
_NEGATED = re.compile(r"(?:尚未|并未|未曾|未|没有)(执行冻结|采取冻结措施|冻结|解除冻结|解冻|解除)")
_UNCERTAIN_PREFIX = re.compile(r"^(?:若|如果|假如|如(?=已|未|无)|可能|拟|假设|待确认|例如|是否|示例|据称)")
_NAMED_TARGET = re.compile(r"^(?:账号|账户|查询对象|措施序号|措施编号)\s*[:：=]?\s*[^，,；;。]+")
_FIELD_REFERENCE = re.compile(r"(?:[A-Za-z0-9][A-Za-z0-9_.-]{0,79})")
# Keep a proof small enough to be written and restored by the existing journal
# contract. Refuse the whole interpretation when it cannot be represented.
_MAX_CELL = 1024
_MAX_CLAUSES = 40
_MAX_FOREIGN_CELLS = 24
_OUTCOMES["time_qualified"] = "原报陈述涉及时序，逐项回查所述时点。当前措施状态待核"


def _atomic(body):
    fact=_STATES.get(body)
    if fact is None and (negative:=_NEGATED.fullmatch(body)):
        affirmed=_STATES.get("已"+negative[1])
        if affirmed=="execution_reported":
            fact="nonexecution_reported"
        elif affirmed=="release_reported":
            fact="release_denied"
    if fact is None:
        denied=re.fullmatch(r"(?:并非|并不是|不是|不能认定为)(.+)",body)
        if denied and _STATES.get(denied[1])=="execution_reported":
            fact="nonexecution_reported" if not body.startswith("不能认定") else "insufficient"
        elif denied and _STATES.get(denied[1])=="release_reported":
            fact="insufficient" if body.startswith("不能认定") else "release_denied"
    return fact


def _ends_in_statement(text):
    # Only a separator decision is made here. The full span must still parse
    # with its subject, time and polarity before it can support a judgment.
    bare=_REFERENCE_SUFFIX.sub("",text.rstrip()).rstrip()
    limit=max(map(len,_STATES))+len("不能认定为")
    return any(_atomic(bare[i:]) is not None for i in range(max(0,len(bare)-limit),len(bare)))


def _slices(text):
    """Return original spans plus the connective to their left. Ignore quoted boundaries."""
    start = i = 0
    preceding = ""
    closing = []
    while i < len(text):
        ch = text[i]
        if closing and ch == closing[-1]:
            closing.pop()
            i += 1
            continue
        if ch in _QUOTES:
            closing.append(_QUOTES[ch])
            i += 1
            continue
        split = None if closing else _BREAK.match(text,i)
        if split:
            connector = split[0]
            # A conjunction embedded in an unrecognized term or a negative
            # predicate is not a boundary that licenses the following suffix.
            if (len(connector)==1 and connector in "并且及或后和与") or connector in ("以及","并且","或者","或是","同时","之后","继而","随后","然后"):
                if not _ends_in_statement(text[start:i]):
                    i += 1
                    continue
            if text[start:i].strip():
                yield start,i,preceding
            start=split.end();i=start;preceding=connector
        else:
            i+=1
    if text[start:].strip():
        yield start,len(text),preceding


def _analyse_cell(row, column, text):
    if not text:
        return []
    if not text.strip():
        return [[row, column, 0, len(text), "unbound", "unspecified", "direct", "uninterpreted"]]

    parts = list(_slices(text))
    alternatives = set()
    start = 0
    for index in range(1, len(parts) + 1):
        if index == len(parts) or parts[index][2] in ("；", ";", "。", "?", "？", "!", "！"):
            if any(join.startswith("或") for _, _, join in parts[start:index]):
                alternatives.update(range(start, index))
            start = index

    result = []
    question = any(mark in text for mark in "？?")
    for index, (left, right, join) in enumerate(parts):
        while text[left].isspace():
            left += 1
        while text[right - 1].isspace():
            right -= 1
        original = text[left:right]
        body = original
        area = "row" if len(parts) == 1 else "unbound"
        when = "unspecified"
        if _OUTSIDE_SCOPE.fullmatch(original):
            result.append([row, column, left, right, "other", when, "direct", "scope_exclusion"])
            continue

        table = _TABLE_SCOPE.match(body)
        local = _ROW_SCOPE.match(body)
        explicit = table or local
        if explicit:
            area = "table" if table else "row"
            body = body[explicit.end():].lstrip(" \t：:")
            if table:
                body = re.sub(r"^(?:均为|均|皆)", "", body, count=1)

        other = _OTHER.match(body)
        if other:
            # This candidate can only be disjoint when its own complete
            # proposition names the other target. No previous atom supplies it.
            area = "unbound"
            body = body[other.end():].lstrip(" \t：:")
        elif _OTHER_RECORD_REFERENCE.search(body) or _RANGE_REFERENCE.search(body) or _NAMED_TARGET.match(body):
            area = "table_uncertain" if table or _TABLE_MARKER_PRESENT.search(body) else "unbound"

        if marker := _TIME.match(body):
            word = marker[0]
            when = ("later" if word.startswith(("下", "后")) or word in ("随后", "继而", "之后", "然后")
                    else "current" if word in ("现已", "目前", "当前", "现") else "prior")
            body = ("已" if word == "现已" else "") + body[marker.end():].lstrip(" \t：:")
        elif join in ("随后", "然后", "继而", "之后", "后"):
            # The link itself is outside the atom and cannot bind its subject
            # or the time that the new statement applies to.
            when = "unbound"

        conditional = _UNCERTAIN_PREFIX.match(body)
        if conditional:
            body = body[conditional.end():].lstrip(" ：:")
        mode = "qualified" if conditional or index in alternatives or question else "direct"
        body = _REFERENCE_SUFFIX.sub("", body.strip()).rstrip()
        fact = _atomic(body)
        if other and not explicit and mode == "direct" and when != "unbound" and fact is not None:
            area = "other"
        if fact is None:
            if original.endswith(("：", ":")):
                fact = "incomplete"
            elif len(parts) == 1 and column in (2, 13) and not explicit and area == "row" and when == "unspecified" and (
                    _FIELD_REFERENCE.fullmatch(body)
                    or column == 2 and mode == "direct" and not any(term in body for term in _STATES)):
                fact = "field_literal"
            else:
                fact = "uninterpreted"
        if column == 2 and fact in ("execution_reported", "release_reported"):
            fact = "not_status_witness"
        result.append([row, column, left, right, area, when, mode, fact])

    if not result:
        return [[row, column, 0, len(text), "unbound", "unspecified", "qualified", "uninterpreted"]]
    # For a cell that independently addresses the table, a subsequent unbound
    # atom may qualify the table statement. Keep it as competition, not as a
    # proven table-wide fact. Independently stated local or other targets stay local.
    if _is_shared(result):
        for atom in result:
            if atom[4] == "unbound":
                atom[4] = "table_uncertain"
    return result


_TABLE_MARKER_PRESENT = re.compile(_TABLE_MARKER+"|以上|以下|上述|下列")


def _is_shared(clauses):
    return any(cl[4] in ("table","table_uncertain") for cl in clauses)


def _decision(clauses, complete):
    relevant=[cl for cl in clauses if cl[7]!="field_literal"]
    qualified=False;timed=False;by_time={}
    for _,_,_,_,area,when,mode,fact in relevant:
        if area=="other":
            # _analyse_cell admits other only from this atom's verified target.
            continue
        timed |= when in ("prior", "later", "current")
        if area not in ("row","table") or when=="unbound" or mode!="direct":
            qualified=True;continue
        if fact in ("insufficient","incomplete","uninterpreted","not_status_witness","release_not_established"):
            qualified=True
        else:
            by_time.setdefault(when,set()).add(fact)
    # A possible condition, different target or unparsed qualifier can
    # change whether otherwise direct-looking pieces contradict each other.
    # Keep the atoms, and withhold the entire combined decision until their
    # applicability is established.
    if qualified:
        return "time_qualified" if timed else "insufficient"

    for values in by_time.values():
        positive=values & {"execution_reported","release_reported"}
        if ("release_reported" in values and "release_denied" in values
                or positive and (values & _LIMITING or len(positive)>1)):
            return "conflict"
    if timed:
        return "time_qualified"
    if any("release_denied" in values for values in by_time.values()):
        return "insufficient"
    facts=by_time.get("unspecified",set())
    if facts:
        return next(state for state in ("no_measure_reported","nonexecution_reported","query_only",
                    "application_only","release_reported","execution_reported") if state in facts)
    return "measure_fields_reported" if complete and not relevant else "insufficient"


def _evidence(cells, position, complete):
    clauses=[]
    for r,c,text in cells:
        tokens=_analyse_cell(r,c,text)
        clauses.extend(cl for cl in tokens if r==position or cl[4] in ("table","table_uncertain"))
    local_remark=[cl for cl in clauses if cl[:2]==[position,12]]
    if not local_remark:
        remark="absent"
    elif any(cl[4]=="table_uncertain" for cl in local_remark):remark="range_unverified"
    elif any(cl[7]=="incomplete" for cl in local_remark):remark="statement_incomplete"
    elif any(cl[4]=="table" for cl in local_remark):remark="table_statement"
    elif all(cl[4]=="other" for cl in local_remark):remark="outside_scope"
    elif any(cl[4]=="unbound" for cl in local_remark):remark="scope_unverified"
    elif any(cl[7]=="uninterpreted" for cl in local_remark):remark="uninterpreted"
    else:remark="row_statement"
    references=sorted({(r,c) for r,c,_,_,_,_,_,fact in clauses if fact!="field_literal"})
    return {"evidence_cells":cells,"clauses":clauses,"note_references":[list(item) for item in references],
            "remark":remark,"measure_fields_complete":bool(complete),"outcome":_decision(clauses,complete)}



def _measure_type(value):
    if not (text := value.strip()):
        return "absent"
    return "code" if re.fullmatch(r"[0-9]+", text) else "literal"


def source_scopes(rows):
    """Return original-only records, or leave unsupported or mixed regions to ordinary parsing."""
    evidence_rows=[]
    shared=[]
    for r,row in enumerate(rows,2):
        cells=[[r,c,row[c-1]] for c in _FIELDS]
        if any(len(cell[2])>_MAX_CELL for cell in cells):
            return None
        for cell in cells:
            tokens=_analyse_cell(*cell)
            if len(tokens)>_MAX_CLAUSES:
                return None
            if _is_shared(tokens):shared.append(cell)
        if len(shared)>_MAX_FOREIGN_CELLS:
            return None
        evidence_rows.append(cells)
    scopes = []
    for position, (raw,local_cells) in enumerate(zip(rows,evidence_rows,strict=True),2):
        cells=sorted(local_cells+[cell for cell in shared if cell[0]!=position])
        evidence=_evidence(cells,position,False)
        remark=evidence["remark"]
        unit, approval, name, document_type, document, account, number, before, after, authority, amount, _, measure = (
            cell.strip() for cell in raw
        )
        ids = any(_REFERENCE.fullmatch(value) and any(c.isdigit() for c in value) for value in (document, account))
        number_known = bool(_REFERENCE.fullmatch(number) and any(c.isdigit() for c in number))
        field_statements=[cl for cl in evidence["clauses"] if cl[0]==position and cl[1] in (2,13)
                          and cl[4] in ("row","table") and cl[6]=="direct" and cl[7] in _OUTCOMES and cl[7]!="insufficient"]
        # Digits in a query reference are format evidence only. They cannot
        # establish that the query object owns an account or a measure exists.
        if not unit or not (ids or name and (remark == "row_statement" or field_statements)):
            return None
        first_day, last_day = _day(before), _day(after)
        decimal_scale = -Decimal(amount).as_tuple().exponent if _DECIMAL.fullmatch(amount) else None
        if not (number_known and (first_day or last_day or decimal_scale is not None)
                or (remark in ("row_statement", "table_statement", "scope_unverified", "range_unverified", "outside_scope") or field_statements)
                and (name or ids)):
            return None
        chronology = "unavailable" if not (first_day and last_day) else "stated_order" if first_day <= last_day else "reversed"
        document_state = "absent" if not document_type else "unknown" if document_type in _UNKNOWN else "literal"
        measure_state = _measure_type(measure)
        complete = bool(number_known and authority and chronology == "stated_order"
                        and decimal_scale is not None and measure_state != "absent")
        evidence.update(measure_fields_complete=complete,outcome=_decision(evidence["clauses"],complete))
        scopes.append({
            "source_row": position,
            "blank_columns": [index for index, value in enumerate(raw, 1) if value == ""],
            "period_states": ["day" if day else "raw" if text else "absent"
                              for day, text in ((first_day, before), (last_day, after))],
            "period_order": chronology,
            "amount_scale": decimal_scale,
            "amount_currency_unit": "unverified",
            "document_type": document_state,
            "measure_type": measure_state,
            **evidence,
        })
    return scopes


def reason(scope):
    row = scope["source_row"]
    position = f"R{row}"
    references = "、".join(f"R{r}C{c}" for r, c in scope["note_references"])
    remark = {
        "absent": "备注无原文",
        "statement_incomplete": "备注止于冒号，栏目作用和适用性待核",
        "row_statement": "备注限定本条报告",
        "table_statement": "原件写有全表适用的声明",
        "uninterpreted": "备注原文的限制待核",
        "scope_unverified": "备注所涉主体或措施范围待核",
        "outside_scope": "备注另指其他记录，不作为本行实施依据",
        "range_unverified": "备注涉及表内范围，适用行待核",
    }[scope["remark"]]
    if references:
        remark += f"，核对{references}"
    document_type = {"unknown": "，证件类型原报未知", "literal": "", "absent": "，证件类型未给出"}[scope["document_type"]]
    amount = ("金额尺度待核" if scope["amount_scale"] is None
              else f"原报小数{scope['amount_scale']}位，原串保留")
    period = {"stated_order": "起止日按原报原位", "reversed": "起止日原报倒序，期限待核",
              "unavailable": "起止日有未核原格"}[scope["period_order"]]
    measure = {"absent": "措施类型未给出", "code": "措施类型码原样保留，码义未独立核定",
               "literal": "措施类型按原报文字留存"}[scope["measure_type"]]
    spans=[]
    texts={(r,c):text for r,c,text in scope["evidence_cells"]}
    for r,c,lo,hi,area,when,mode,fact in scope["clauses"]:
        if fact=="field_literal":continue
        location=f"R{r}C{c}[{lo+1}–{hi}]"
        status={"other":"另指记录","unbound":"所指未核","table_uncertain":"表内范围未核","table":"全表","row":"本行"}[area]
        if when!="unspecified":status+={"prior":"·先前","later":"·后续","current":"·当时所报现状","unbound":"·时点未核"}[when]
        if mode!="direct":status+="·非确定陈述"
        if fact in ("uninterpreted","not_status_witness","release_not_established","incomplete"):
            status+="·含义待核"
        spans.append(f"{location}「{texts[r,c][lo:hi]}」({status})")
    quotes=(" 逐项原证："+"，".join(spans)+"。") if spans else ""
    return (f"{position}C1反馈单位，C2审批表栏原文（编号职责待核），C3–C6查询对象{document_type}。"
            f"{position}C7措施序号，C8–C9{period}，C10原报机关，C11原报金额（{amount}，表内未设币种、单位列，均待原据核定），"
            f"C12{remark}，C13{measure}。{_OUTCOMES[scope['outcome']]}。"+quotes)


def valid_scope(raw, reported_reason, position, last_row):
    """Validate portable source-only scope at the case package boundary."""
    try:
        value = json.loads(raw)
        if (set(value) != {"source_row", "blank_columns", "period_states", "period_order", "amount_scale",
                          "amount_currency_unit", "document_type", "measure_type", "remark", "note_references", "outcome",
                          "clauses","evidence_cells","measure_fields_complete"}
                or type(value["source_row"]) is not int or value["source_row"] != position
                or value["amount_currency_unit"] != "unverified"
                or value["remark"] not in _REMARKS or value["outcome"] not in _OUTCOMES):
            return False
        cells=value["evidence_cells"]
        if (type(cells) is not list or not 3<=len(cells)<=3+_MAX_FOREIGN_CELLS
                or type(value["measure_fields_complete"]) is not bool
                or any(type(cell) is not list or len(cell)!=3 or type(cell[0]) is not int or not 2<=cell[0]<=last_row
                       or type(cell[1]) is not int or cell[1] not in _FIELDS or type(cell[2]) is not str or len(cell[2])>_MAX_CELL
                       for cell in cells)):
            return False
        ids=[(r,c) for r,c,_ in cells]
        if (ids!=sorted(set(ids)) or [c for r,c in ids if r==position]!=list(_FIELDS)
                or any(not _is_shared(_analyse_cell(*cell)) for cell in cells if cell[0]!=position)):
            return False
        rebuilt=_evidence(cells,position,value["measure_fields_complete"])
        if any(json.dumps(rebuilt[k],sort_keys=True)!=json.dumps(value[k],sort_keys=True) for k in rebuilt):
            return False
        blanks = value["blank_columns"]
        states = value["period_states"]
        order = value["period_order"]
        scale = value["amount_scale"]
        refs = value["note_references"]
        if (type(blanks) is not list or any(type(c) is not int or not 1 <= c <= len(COLUMNS) for c in blanks)
                or blanks != sorted(set(blanks)) or type(states) is not list or len(states) != 2
                or any(x not in ("day", "raw", "absent") for x in states)
                or order not in ("stated_order", "reversed", "unavailable")
                or (states == ["day", "day"]) != (order != "unavailable")
                or scale is not None and (type(scale) is not int or not 0 <= scale <= 60)
                or type(refs) is not list
                or any(type(pair) is not list or len(pair) != 2 or any(type(p) is not int for p in pair)
                       or not 2 <= pair[0] <= last_row or pair[1] not in (2, 12, 13)
                       for pair in refs)
                or refs != [list(pair) for pair in sorted({tuple(pair) for pair in refs})]
                or 1 in blanks or {3, 5, 6}.issubset(blanks)
                or 11 in blanks and scale is not None
                or 8 in blanks and states[0] != "absent" or 9 in blanks and states[1] != "absent"
                or (value["remark"] != "absent") != ([position, 12] in refs)
                or value["remark"] != "absent" and 12 in blanks
                or any([position, col] in refs and col in blanks for col in (2, 13))
                or value["measure_fields_complete"]
                    and (scale is None or order != "stated_order" or {7, 10, 13}.intersection(blanks))):
            return False
        own = {column: text for row, column, text in cells if row == position}
        if (any((column in blanks) != (text == "") for column, text in own.items())
                or value["measure_type"] != _measure_type(own[13])):
            return False
        return reason(value) == reported_reason
    except (ValueError, TypeError, KeyError, AttributeError):
        return False
