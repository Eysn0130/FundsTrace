"""Read the original fields and scoped qualifications of a client feedback row."""
import json
import re

from . import residential_scope_notes as notes


FIELD = "reported_client_fields"
SCOPE_REASON = "client_subject_unproved"
MAX_CELL = 256
MAX_EVIDENCE_BYTES = 8192
COLUMNS = {
    "客户名称": "designation", "证件类型": "document_type", "证照类型": "document_type",
    "证件号码": "document_number", "证照号码": "document_number", "联系电话": "phone",
    "住宅地址": "residence", "工作单位": "workplace", "单位地址": "office",
}
_PURPOSE = {
    "designation": "本行在客户名称栏列示的称谓", "document_type": "来源填写的证件类型，原码随原格保留",
    "document_number": "来源填写的证件号码", "phone": "来源填写的联络号码",
    "residence": "来源在住宅地址栏填写的地址文字", "workplace": "来源在工作单位栏填写的单位文字",
    "office": "来源在单位地址栏填写的地址文字",
}
_LIMIT = {
    "designation": "真实身份、客户关系和查询角色待原证", "document_type": "证件真伪及有效性待原证",
    "document_number": "证件持有人和有效性待原证", "phone": "号码持有人和可达性待原证",
    "residence": "实际居住人及居住情况待原证", "workplace": "实际雇佣或单位归属待原证",
    "office": "实际地址与何人、何单位的归属待原证",
}
_RESTRICTIONS = {
    "query": "来源声明查询用途", "other": "原句另列称谓或转述对象，与本行称谓的关系待核",
    "denial": "来源否定或未提供肯定内容", "pending": "来源所述用途或适用范围待核",
    "outside": "来源声明属于本表以外的资料",
}
_DOCUMENT_TYPE = re.compile(r"(?:[0-9]{1,4}[-－])?(?:居民身份证|身份证)")
_NO_VALUE = frozenset({"-", "--", "无", "未知", "不详", "未提供", "未查询到", "null", "none", "n/a"})
_AREA = re.compile(r"(?:本表|全表|整表|整行|这一行|这行|同一行|本行所列人员)")
_CELL = re.compile(r"(?:本栏|此栏|该栏|本格|此格|该格)")
_QUERY_ROLE = r"(?:查询申请人|查询对象|查询人|查询条件|检索条件)"
_QUERY_LABEL = re.compile(rf"{_QUERY_ROLE}(?:资料|信息|记录)?")
_QUERY = re.compile(rf"(?:只|仅)(?:供|作|为|用于|用作|作为)(?:本次)?(?:查询|检索)|"
                    rf"(?:是|为|系|指|作为)(?:本次)?{_QUERY_ROLE}(?:资料|信息|记录)?(?=$|[ ）)])")
_OTHER_ROLE = r"(?:另(?:一个|一)人|他人|别人|第三人|代办人|代理人|法人代表|法定代表人)"
_OTHER = re.compile(rf"{_OTHER_ROLE}(?:资料|信息|记录)?")
_OTHER_USE = re.compile(rf"(?:是|为|系|指|属于|转述){_OTHER_ROLE}")
_DENIAL = re.compile(r"^(?:(?:所列(?:人员|人|资料)|人员|客户|主体|地址|号码)(?:均|尚)?\s*)?"
                     r"(?:并非|非(?:该|本|客户|人员|银行|所列)|不是|不在|未(?:曾|提供|登记|填写|报告|确认|核实)|"
                     r"不能确认|无(?:此|该|客户|记录|此人|联络|电话))")
_SCOPE_TOPIC = re.compile(r"主体|角色|用途|适用范围|仅限|查询|检索|另案|待确认|不明确")
_OPERAND = re.compile(r"([^：:]{1,18}?)(?:的|所报|转述)?(住宅地址|居住地址|住址|工作单位|单位地址|联系电话)(?:为|是|系|[：:])\s*(.+)")
_OP_COLUMNS = {"居住地址": "住宅地址", "住址": "住宅地址"}


def column_roles(headings):
    roles = [COLUMNS.get(heading) for heading in headings]
    return roles if len(roles) == len(_PURPOSE) and set(roles) == _PURPOSE.keys() else None


def _field_prefix(text, headings):
    for i, heading in enumerate(headings, 1):
        if text.startswith(heading):
            return i, text[len(heading):].lstrip("栏格的 ：:")
    return None, text


def _qualification(literal, headings, row, column, name):
    body = notes._INTRO.sub("", literal, count=1).strip()
    limit = notes._LIMITED.match(body)
    if limit and (notes._COORD.match(body, limit.end()) or notes._ROW_PREFIX.match(body, limit.end())):
        body = body[limit.end():]
    if notes._OUTSIDE.fullmatch(body):
        return [column], "outside"
    explicit = False
    target = None
    if coord := notes._COORD.match(body):
        explicit = True
        addressed_row, cell = int(coord[1] or coord[3]), int(coord[2] or coord[4])
        body = body[coord.end():].lstrip("的 ：:")
        if addressed_row != row or not 1 <= cell <= len(headings):
            return [], "pending"
        target = cell
    elif mark := (_AREA.match(body) or notes._ROW_PREFIX.match(body)):
        explicit = True
        if mark.re is notes._ROW_PREFIX and ((mark[2] and int(mark[2]) != row) or mark[1] in ("上一行", "下一行")):
            return [], "pending"
        body = body[mark.end():].lstrip("的 ：:")
    elif cell := _CELL.match(body):
        explicit, target = True, column
        body = body[cell.end():].lstrip("的 ：:")
    label, body = _field_prefix(body, headings)
    conflict = label is not None and target is not None and label != target
    target = label if label is not None else target
    if operand := _OPERAND.fullmatch(body):
        heading = _OP_COLUMNS.get(operand[2], operand[2])
        if operand[1] == name or _OTHER.fullmatch(operand[1]) or re.fullmatch(r"[㐀-鿿]{2,4}", operand[1]):
            field = headings.index(heading) + 1
            if target is None or target == field:
                return [field], "reported_link" if operand[1] == name else "other"
            conflict = True
    if _DENIAL.match(body) or body.casefold() in _NO_VALUE:
        use = "denial"
        if target is None and not explicit and not re.search(r"客户|主体|人员|姓名", body):
            target = column
    elif _QUERY.search(body) or _QUERY_LABEL.fullmatch(body):
        use = "query"
    elif _OTHER_USE.search(body) or _OTHER.fullmatch(body):
        use = "other"
    elif notes._DISPUTE.fullmatch(body) or re.search(r"待核|有误|未获证实", body):
        use = "pending"
        if target is None and not explicit and not re.search(r"客户|主体|人员|姓名", body):
            target = column
    elif notes._INTRO.match(literal) or notes._COORD.search(literal) or explicit and (target or _SCOPE_TOPIC.search(body)):
        use = "pending"
    else:
        return None
    return ([target] if target is not None and not conflict else list(range(1, len(headings) + 1)),
            "pending" if conflict else use)


def read(headings, cells, row=2):
    """Return one row's source evidence. A free note never supplies a field value."""
    from . import table_archive

    roles = column_roles(headings)
    if roles is None or not 3 <= len(cells) <= len(roles) or any(
            not isinstance(value, str) or len(value) > MAX_CELL or value and not value.isprintable() for value in cells):
        return None
    values = [*cells, *([None] * (len(roles) - len(cells)))]
    name_column = roles.index("designation") + 1
    type_column = roles.index("document_type") + 1
    number_column = roles.index("document_number") + 1
    if max(name_column, type_column, number_column) > len(cells) or any(value in COLUMNS for value in cells):
        return None
    name, document_type, document_number = (values[i - 1] for i in (name_column, type_column, number_column))
    name_form = table_archive._reported_party_scalar("name", name)
    typed = bool(_DOCUMENT_TYPE.fullmatch(document_type))
    numbered = table_archive._reported_party_scalar("document_number", document_number)
    if sum((name_form, typed, numbered)) < 2:
        return None
    statements = []
    for column, value in enumerate(cells, 1):
        for start, end, literal in notes._statements(value):
            if restriction := _qualification(literal, headings, row, column, name):
                targets, use = restriction
                statements.append({"original": [row, column, start, end], "columns": targets, "use": use})
    if len(statements) > notes._MAX_LINKS:
        return None
    supported = {"designation": name_form, "document_type": typed, "document_number": numbered,
                 "phone": table_archive._reported_feedback("phone", (values[roles.index("phone")] or "",))}
    fields = []
    for column, (role, heading, value) in enumerate(zip(roles, headings, values, strict=True), 1):
        state = "missing" if value is None else "blank" if value == "" else "present"
        local = [i for i, link in enumerate(statements) if link["original"][1] == column]
        limited = [i for i, link in enumerate(statements) if column in link["columns"] and link["use"] != "reported_link"]
        fields.append({"column": column, "heading": heading, "role": role, "raw": value, "state": state,
                       "reported": state == "present" and bool(value.strip()) and not local and supported.get(role, True),
                       "statements": local, "restrictions": limited})
    scope = "reported" if fields[name_column - 1]["reported"] and not fields[name_column - 1]["restrictions"] else "pending"
    return {"header_row": 1, "source_row": row, "subject_scope": scope, "width": len(cells),
            "fields": fields, "statements": statements}


def outcome(scope):
    if scope["subject_scope"] == "reported":
        return "client", "auxiliary", "auxiliary_table"
    return "description", "unresolved", SCOPE_REASON


def reason(scope):
    if scope["subject_scope"] == "reported":
        name = next(field["column"] for field in scope["fields"] if field["role"] == "designation")
        return (f"该反馈行在 R{scope['source_row']}C{name} 列示所报称谓。证件、联络、住址和单位资料与称谓同列一行。"
                "这些是来源表内的资料用途和并列关系。各原栏及具体限制见对应原位。")
    return "该行的称谓或所述对象存在限制，整行主体待核。其他可核的原栏内容及原说明各自保留。"


def encode(scope):
    return json.dumps(scope, ensure_ascii=False, separators=(",", ":"))


def decode_verified(value, source_row):
    try:
        if not isinstance(value, str) or len(value.encode("utf-8")) > MAX_EVIDENCE_BYTES:
            return None
        saved = json.loads(value)
        fields = saved["fields"]
        rebuilt = read([f["heading"] for f in fields], [f["raw"] for f in fields[:saved["width"]]], source_row)
        return rebuilt if rebuilt is not None and value == encode(rebuilt) else None
    except (KeyError, TypeError, ValueError, RecursionError):
        return None


def field_notes(member, scope):
    row, fields, links = (scope[key] for key in ("source_row", "fields", "statements"))

    def note(columns, text):
        return {"member_path": member, "header_row": 1, "rows": [row], "columns": columns, "text": text}

    yield note([field["column"] for field in fields if field["role"] == "designation"], reason(scope))
    for field in fields:
        column, heading, role, raw = (field[key] for key in ("column", "heading", "role", "raw"))
        base = f"R1C{column}「{heading}」对应 R{row}C{column}。"
        if field["state"] != "present":
            status = "原格为空" if field["state"] == "blank" else "本行未提供这个物理原格"
            yield note([column], base + status + "。")
            continue
        if field["reported"] and not field["restrictions"]:
            use = f"本格是{_PURPOSE[role]}。{_LIMIT[role]}。"
        elif field["statements"]:
            use = "本格含来源说明，按原句的适用位置核对。"
        else:
            use = "此原栏的内容用途或指向待核。"
        yield note([column], base + f"原格「{raw}」。" + use)
    for link in links:
        origin, column, start, end = link["original"]
        literal = fields[column - 1]["raw"][start:end]
        columns = link["columns"]
        target = "、".join(f"R{row}C{n}" for n in columns) if columns else "适用原位待核"
        label = _RESTRICTIONS.get(link["use"], "来源原句明确指向本行列示称谓")
        yield note(sorted({column, *columns}), f"R{origin}C{column}[{start + 1}–{end}]「{literal}」。{label}。涉及 {target}。")
