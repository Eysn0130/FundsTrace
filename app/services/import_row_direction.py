"""Read a single registered posting's explicitly reported remittance direction."""
import json
import re
from types import SimpleNamespace

from app import (db, direction_legend, reversal_spelling, source_transaction_status, table_amount_sign, table_import,
                 table_direction_recheck, table_sign_declarations, table_structure_reading)
from app.table_mapping import identity_field
from . import assistance, import_direction_role_decision, import_posting_role_trial, import_ready_evidence, imports
from .cases import ServiceError


_QUESTION = "按已登记原表核对所选行的本账来源收付方向。原据不足便保留待核。"
_SUMMARY_HEADERS = frozenset(("摘要", "交易摘要", "摘要说明", "摘要描述"))
_DIRECTION_HEADERS = frozenset(("收款付款标志", "资金方向", "收支标志", "借贷标记"))
_LITERAL_MARKERS = table_import._BANK_TEMPLATE_DIRECTION_HEADERS | _DIRECTION_HEADERS
_PEER_DIRECTION_HEADERS = frozenset(
    prefix + heading for prefix in ("对方", "对端", "对手", "对手方", "交易对方", "交易对手")
    for heading in (_LITERAL_MARKERS | table_import._ALIASES["direction"] | table_import._DIRECTION_HEADERS
                    | table_import._FINANCIAL_ALIASES["direction"] | {"方向"})
)
_REMITTANCE = re.compile(
    r"(?:汇款|跨行|同行|行内|境内|国际|国内|境外|网银|电子|转账|本行|本方)?"
    r"(汇入|汇出|来账|往账)"
)
_NOTE_HEADING = re.compile(r"摘要|备注|備註|附言|说明|說明|附註|附注|用途|交易类型|交易類型")
_REGION_NOTE = re.compile(r"本表|本段|本列|同表|全表|本文件|该表|整表|以下|上述")
_DIRECTION_HEADING = re.compile(r"方向|(?:收付|收支|进出|出入|入出|借贷)(?:标志|标识|类型|性质|代码)")
_ALL_ENTRIES = re.compile(r"(?:所有|全部|全体|各|每一?)(?:条|笔|行)?(?:明细|流水|交易|记录)|(?:所有|全部|各|每一?)(?:条|笔|行)")
_NOTE_SUBJECT = re.compile(r"方向|收付|收支|进出|借贷|标志|标识|收入|支出|收款|付款|入账|出账")
_PERSPECTIVE = re.compile(r"视角|口径|相反|本方|本账|对方|对手|对端")
# A standalone branch label identifies a place. Free-form or compound notes still need review.
_BRANCH_LABEL = re.compile(r"(?:办理|交易|经办|开户)?网点(?:名称)?[:：](?:[A-Za-z0-9]{1,20}|[\u3400-\u9fff]{1,24}(?:支行|分行|营业部))")
_STATUS_HEADING = re.compile(r"交易状态|交易狀態|交易是否成功")
_EFFECT_HEADING = re.compile(reversal_spelling.pattern(r"交易效力|冲正标志|冲正標誌"))
_REVERSED_STATUS = re.compile(reversal_spelling.pattern(r"(?:本笔|该笔)?(?:交易)?(?:已)?(?:冲正|冲销|抹账|红冲|撤销|撤回)"))
# Standalone operation titles carry no claim about whose side a marker uses.
_OPERATION_TITLES = frozenset(("转账", "转帐", "汇款", "汇划", "消费", "存款", "取款", "结息", "现金", "转存"))
_PREPARED_FIELDS = {
    "explicit_direction": ("direction",),
    "explicit_signed_amount": ("amount",),
    "split_amount": ("income_amt", "expense_amt"),
    "same_entry_book_balances": ("amount", "balance_before", "balance"),
}


def _prepared_direction(original, session, request, member, header, row, profile):
    """Read back the same automatic parser's accepted posting, including after a cold start."""
    if (profile not in table_import.VOUCHER_REFERENCE_PROFILES
            or request.get(imports._INTAKE_KEY) != imports._INTAKE_POLICY
            or request.get("_table_overrides") or request.get(imports._CONFIRMED_LAYOUT)
            or request.get(imports._REFERENCE_COLUMNS_TRIAL)
            or not any(item["member_path"] == member and item["header_row"] == header and item["accepted"]
                       and item["member_sha256"] == session["sha256"] for item in request.get(imports._INTAKE_ITEMS, ()))):
        return None
    try:
        plan = table_import.parse(
            original, suffix=session["suffix"], profile=profile,
            voucher_reference=request.get("reference_policy") is not None,
            transaction_status_policy=request.get(imports._TRANSACTION_STATUS_POLICY),
            _unit_statement=imports._unit_version(request), _amount_sign=table_amount_sign.session_read(request),
            _explicit_statement=imports._explicit_statement(request), _return_interval=imports._retry_enabled(request),
            # The formal entry's own version of the reading: an earlier one maps other columns and proves nothing.
            _structure_reading=table_structure_reading.session_reading(
                imports._session_reading(request, table_structure_reading.RECEIPT_KEY)),
            _source_name=session["filename"],
        )
    except table_import.TableImportError:
        return None
    if (plan["mode"] != session["mode"] or plan["mode"] != "B"
            or plan["mapping"] != json.loads(session["mapping_json"])):
        return None
    # Keep the normal case-history checks without acquiring or invalidating
    # the process-owned preview cache. Only the in-memory plan is changed.
    parsed = (SimpleNamespace(attrs={"table_plan": plan}), plan["sheet"], plan["mode"],
              plan["mapping"], plan["rows"], plan["stats"])
    with db._lock:
        imports._bind_table_plan(session["case_id"], parsed, source=session)
    question = next((r for r in plan["records"] if r["member_path"] == member and r["source_row"] == row
                     and r["disposition"] == "unresolved"
                     and table_amount_sign.valid_question(r["details"].get(table_amount_sign.QUESTION))), None)
    if question is not None and json.loads(question["details"][table_amount_sign.QUESTION])["field"] != "account":
        # D4 steps 4-5: the row the rules left undecided, registered for 2+1.
        return {"question": json.loads(question["details"][table_amount_sign.QUESTION])}
    record = next((r for r in plan["records"] if r["member_path"] == member and r["source_row"] == row
                   and r["disposition"] == "accepted"), None)
    if record is None:
        return None
    basis = record["details"].get("direction_basis")
    if basis not in _PREPARED_FIELDS:
        return None
    flow = next((r for r in plan["rows"] if r["_source_row"] == record["record_no"]), None)
    if flow is None or not flow["self_account"]:
        return None
    own = flow["self_account"]
    payer, payee = flow["payer_account"], flow["payee_account"]
    if (own == payer) == (own == payee):
        return None
    fields = {*_PREPARED_FIELDS[basis], "amount"}
    columns = {}
    mapped_directions = []
    owner_columns = []
    owner_source = record["details"].get("source_account_column") or "mapped_self_account"
    for entry in plan["mapping_evidence"]:
        field = entry["field"]
        if entry["member_path"] != member or str(entry["header_row"]) != str(header):
            continue
        if field in {"self_account", "self_card"} and (entry["column"] == owner_source
                or field == "self_account" and owner_source == "mapped_self_account"):
            owner_columns.append(int(entry["column_index"]))
        if field == "direction":
            mapped_directions.append(int(entry["column_index"]))
        if field in fields:
            columns.setdefault(field, []).append(int(entry["column_index"]))
    if not set(_PREPARED_FIELDS[basis]) <= columns.keys() or not owner_columns:
        return None
    refs = sorted({col for nums in columns.values() for col in nums})
    direction_columns = columns[_PREPARED_FIELDS[basis][0]] if len(_PREPARED_FIELDS[basis]) == 1 else []
    amounts = columns.get("amount", ())
    claims = []
    if declaration := record["details"].get(table_sign_declarations.DETAIL_FIELD):
        if not table_sign_declarations.validate_proof(declaration):
            return None
        claims = json.loads(declaration)["claims"]
        if any(claim["member"] != member for claim in claims):
            return None
    return {"direction": "in" if own == payee else "out", "basis": basis, "columns": refs, "claims": claims,
            "owner_value": own, "owner_columns": owner_columns, "mapped_directions": mapped_directions,
            "structure_reading": plan.get(table_structure_reading.PLAN_FLAG, False),
            "balance_basis": record["details"].get("balance_basis"),
            "direction_column": direction_columns[0] if len(direction_columns) == 1 else None,
            "amount_column": amounts[0] if len(amounts) == 1 else None}


def _role_columns(session, request, headers, profile):
    headings = [table_import._norm(value) for value in headers]
    registered = import_direction_role_decision._registered_columns(session, request)
    roles = import_direction_role_decision._roles(headers, profile)
    if not registered or roles != registered:
        return None
    candidates = table_import._candidates(headers, profile)
    peers = candidates.get("counter_account", ())
    summaries = [i + 1 for i, value in enumerate(headings) if value in _SUMMARY_HEADERS]
    if (len(peers) != 1 or len(summaries) != 1
            or any(entry["index"] + 1 != summaries[0] for entry in candidates.get("summary", ()))
            or candidates.get("balance_before")
            or any(value in _DIRECTION_HEADERS for value in headings)
            or any(table_direction_recheck.is_heading(value) for value in headers)):
        return None
    [peer] = peers
    counter = peer["index"] + 1
    if identity_field(headings[counter - 1]) != "counter_account":
        return None
    return {**roles, "operation": summaries[0], "counter_account": counter}


def _direction_witnesses(headers, cells, row, profile, prepared):
    """Collect the original marker columns even when they cannot prove a direction on their own."""
    names = [table_import._norm(name) for name in headers]
    candidates = table_import._candidates(headers, profile)
    # Financial mapping is profile-dependent. A source literal can still
    # contradict a prepared posting even if that profile didn't use its column.
    markers = {i for i, name in enumerate(names, 1) if name in _LITERAL_MARKERS}
    markers.update(item["index"] + 1 for item in candidates.get("direction", ()))
    if prepared:
        markers.update(prepared["mapped_directions"])
    extra = {i for i, name in enumerate(names, 1) if name not in _PEER_DIRECTION_HEADERS
             and (_DIRECTION_HEADING.search(name) or table_direction_recheck.is_heading(headers[i - 1]))}
    for field in ("income_amt", "expense_amt"):
        extra.update(item["index"] + 1 for item in candidates.get(field, ()))
    extra.difference_update(markers)
    if not markers and not (prepared and extra):
        return None
    markers = sorted(markers)
    owner_roles = candidates.get("self_account", ())
    peer_roles = candidates.get("counter_account", ())
    identities = [item["index"] + 1 for item in (*owner_roles, *peer_roles)]
    own_book = False
    other_owner = []
    if len(owner_roles) == len(peer_roles) == 1 and not any(candidates.get(f) for f in ("payer_account", "payee_account")):
        owner, peer = owner_roles[0]["index"] + 1, peer_roles[0]["index"] + 1
        own, other = cells[row][owner - 1].strip(), cells[row][peer - 1].strip()
        other_owner = [(n, owner) for n, values in cells.items() if values[owner - 1].strip() != own][:1]
        own_book = (
            names[owner - 1] in {"账号", "帐号", "本方账号", "本方帐号", "交易账号", "交易帐号"}
            and identity_field(names[peer - 1]) == "counter_account"
            and own.isascii() and own.isdecimal() and bool(own.strip("0")) and bool(other) and own != other
            and not other_owner
        )
    sides = set()
    for column in markers:
        value = table_import._enum(cells[row][column - 1])
        if names[column - 1] == table_import._PAYMENT_DIRECTION_HEADING and value not in table_import._PAYMENT_DIRECTION_VALUES:
            if value:
                extra.add(column)  # The payment role does not define general debit/credit codes.
            continue
        book = (direction_legend.for_reading(headers[column - 1], prepared["structure_reading"])
                if prepared and column in prepared["mapped_directions"] else None)
        if book is not None and (claim := direction_legend.printed_letter(book, value)) is not None:
            if claim.direction:
                sides.add(claim.direction)
            else:
                extra.add(column)
        elif value in table_import._IN:
            sides.add("in")
        elif value in table_import._OUT:
            sides.add("out")
    # An unprepared row has no verified balance proof. Never sign a marker alone
    # while an explicit before/after pair on that very row remains unchecked.
    balances = []
    for field, tag in (("balance_before", "same_entry_before"), ("balance", "same_entry_after")):
        # Use the parser's own missing-value semantics (e.g. "--"). A parse
        # issue is not absence; an unchecked nonempty pair stays unresolved.
        present = [item["index"] + 1 for item in candidates.get(field, ())
                   if item.get(tag) and table_import._money(cells[row][item["index"]], item) != (None, None)]
        if not present:
            balances = []
            break
        balances.extend(present)
    return {"markers": markers, "names": [names[c - 1] for c in markers], "sides": sides,
            "extra": sorted(extra), "own_book": own_book, "other_owner": other_owner,
            "columns": sorted({*markers, *identities, *extra, *balances}), "balances": balances}


def _status_conflicts(headers, values):
    return [
        column for column, (name, value) in enumerate(zip(headers, values, strict=True), 1)
        if (_EFFECT_HEADING.search(name) and value.strip())
        or (_STATUS_HEADING.search(name)
            and (source_transaction_status.explicitly_failed(value) or _REVERSED_STATUS.fullmatch(table_import._enum(value))))
    ]


def _competing_annotation(headers, cells, row, operation):
    note_columns = [i for i, heading in enumerate(headers, 1) if _NOTE_HEADING.search(heading)]
    return (any(cells[row][column - 1].strip() for column in note_columns if column != operation)
            or bool(_status_conflicts(headers, cells[row]))
            or any(_REGION_NOTE.search(values[column - 1])
                   for position, values in cells.items() if position != row for column in note_columns))


def _unproved_prepared_annotations(headers, cells, row, cited, marker_names=()):
    conflicts = [(row, column) for column in _status_conflicts(headers, cells[row])]
    notes = [i for i, heading in enumerate(headers, 1) if _NOTE_HEADING.search(heading)]
    for number, values in cells.items():
        for column in notes:
            value = values[column - 1].strip()
            if not value or (number, column) in cited:
                continue
            if (marker_names and _BRANCH_LABEL.fullmatch(value)
                    and not (_NOTE_SUBJECT.search(value) or _PERSPECTIVE.search(value))):
                continue
            if number != row and not _REGION_NOTE.search(value):
                note = table_import._norm(value)
                mentions_marker = any(name in note for name in marker_names)
                subject, viewpoint = _NOTE_SUBJECT.search(note), _PERSPECTIVE.search(note)
                defines_scope = _ALL_ENTRIES.search(note) and (subject or viewpoint)
                if not marker_names or not (mentions_marker or defines_scope or subject and viewpoint):
                    continue
            if table_import._norm(headers[column - 1]) in _SUMMARY_HEADERS and value in _OPERATION_TITLES:
                continue
            conflicts.append((number, column))
    return conflicts


def run(case_id, import_id, body):
    session, manifest, profile = import_ready_evidence._ready(case_id, import_id, body.revision, for_layout=True)
    member, header, row = body.member_path, body.header_row, body.source_row
    facts = {**import_ready_evidence._binding(session, manifest, profile), "member_path": member,
             "header_row": header, "source_row": row, "field": body.field, "financial_admission": False}

    def answer(reason, *, records=(), ruled=False):
        import_ready_evidence._ready(case_id, import_id, body.revision, for_layout=True)
        packet = assistance._packet("import", _QUESTION, facts, [], list(records), ("source_role", "coverage"))
        return {"state": "rule" if ruled else "pending", "reason": reason, "packet": packet,
                "first_calls": 0, "recheck_calls": 0}

    members = manifest.get("layout_members", ())
    entry = next((item for item in members if item["scope"]["member_path"] == member), None)
    if entry is None or not header < row <= entry["scope"]["source_rows"]:
        raise ServiceError(422, "outside_layout_review", "请选择本次登记表区内的原数据行")
    scope = entry["scope"]
    last = scope["source_rows"]
    registered = scope["header_rows"] == [header]
    request = json.loads(session["request_json"] or "{}")
    if (session["suffix"] != ".csv" or len(members) != 1 or header != 1
            or not registered and scope["header_rows"]
            or entry["document"].get("tier_parent_rows")
            or last > import_posting_role_trial._MAX_DATA_ROWS + 1
            or session["size_bytes"] > import_ready_evidence.import_layout_trial._MAX_FILE_BYTES):
        return answer("source_posting_scope_incomplete")
    with imports._source(session, snapshot=True) as original:
        physical = import_ready_evidence._cells(
            original, session, entry, set(range(header, last + 1)), profile, for_layout=True, physical_presence=True,
        )
        prepared = _prepared_direction(original, session, request, member, header, row, profile) if registered else None
    if physical.keys() != set(range(header, last + 1)):
        return answer("source_posting_scope_incomplete")
    width = len(physical[header])
    if (width > import_posting_role_trial._MAX_COLUMNS or any(len(values) != width
            or any(cell["kind"] != "text" for cell in values) for values in physical.values())):
        return answer("source_posting_scope_incomplete")
    cells = {n: [cell["value"] for cell in values] for n, values in physical.items()}
    headers = cells.pop(header)
    witnesses = None
    if (registered and profile in table_import.VOUCHER_REFERENCE_PROFILES and session["mode"] == "B"
            and request.get(imports._INTAKE_KEY) == imports._INTAKE_POLICY
            and not request.get(imports._CONFIRMED_LAYOUT) and not request.get("_table_overrides")
            and any(item.get("member_path") == member and item.get("member_sha256") == session["sha256"]
                    and item.get("header_row") == header and item.get("last_row") == last
                    and item.get("status") != "withdrawn" for item in request.get(imports._INTAKE_ITEMS, ()))):
        witnesses = _direction_witnesses(headers, cells, row, profile,
                                         None if prepared is not None and "question" in prepared else prepared)

    def records_for(header_columns, value_columns, additional=()):
        positions = dict.fromkeys([
            *((header, column) for column in sorted(set(header_columns) | {c for _, c in additional})),
            *((row, column) for column in value_columns), *additional,
        ])
        return [
            {"id": f"R{number}C{column}",
             "raw": {"heading": headers[column - 1], "value": physical[number][column - 1]["value"]},
             "structured": {}, "locator": {"member_path": member, "source_row": number, "column": column}}
            for number, column in positions
        ]

    if prepared is not None and "question" in prepared:
        # The decision channel's question: its cells and candidate
        # directions. 2+1 may only confirm a rule's answer today, so the row
        # stays undecided until a wider admission policy decides it.
        question = prepared["question"]
        facts["direction_question"] = question
        columns = sorted({cell["column"] for cell in question["cells"] if cell["column"] <= len(headers)})
        return answer("source_direction_question", records=records_for(columns, columns))

    def decide(direction, basis, direction_column, amount_column, headers_used, values_used, *, cited=(), additional=()):
        columns = witnesses["columns"] if witnesses else ()
        other_owner = witnesses["other_owner"] if witnesses else ()
        notes = (_unproved_prepared_annotations(headers, cells, row, cited, witnesses["names"] if witnesses else ())
                 if witnesses or prepared else [])
        records = records_for([*headers_used, *columns], [*values_used, *columns], [*cited, *additional, *notes, *other_owner])
        # A verified sign declaration proves its own amount convention. Neither
        # it nor an unresolved note invalidates a conflicting physical marker.
        if witnesses and direction and witnesses["sides"] - {direction}:
            return answer("source_posting_roles_conflict", records=records)
        if notes:
            return answer("source_posting_annotations_unproved", records=records)
        if witnesses:
            verified = prepared["columns"] if prepared else ()
            competing = [col for col in witnesses["extra"]
                         if cells[row][col - 1].strip() and col not in verified]
            balances = witnesses["balances"] if not prepared or prepared["balance_basis"] != "same_entry_exact" else ()
            if competing or balances:
                facts["source_posting_unresolved_competing_columns"] = sorted({*competing, *balances})
                return answer("source_posting_roles_unproved", records=records)
        if direction is None:
            return answer("source_posting_roles_unproved", records=records)
        facts["source_posting_roles"] = {
            "scope": "source_only", "direction_basis": basis, "direction_column": direction_column,
            "amount_column": amount_column, "financial_admission": False,
            "rows": [{"source_row": row, "direction": direction, "amount_column": amount_column}],
        }
        return answer("source_posting_roles_rule", records=records, ruled=True)

    if prepared is not None:
        cited = []
        for claim in prepared["claims"]:
            number, column = claim["row"], claim["column"]
            if number not in cells or column > width or cells[number][column - 1] != claim["text"]:
                return answer("source_posting_roles_unproved")
            cited.append((number, column))
        owners = [column for column in prepared["owner_columns"]
                  if column <= width and cells[row][column - 1].strip() == prepared["owner_value"]]
        if not owners:
            return answer("source_posting_roles_unproved")
        refs = sorted(set(prepared["columns"] + owners))
        return decide(prepared["direction"], prepared["basis"], prepared["direction_column"],
                      prepared["amount_column"], refs, refs, cited=cited)
    if witnesses and witnesses["balances"]:
        # A rejected or unvalidated pair never authorizes a marker-only answer.
        return decide(None, None, None, None, (), ())
    if profile != table_import.VOUCHER_REFERENCE_PROFILE:
        return answer("source_posting_scope_incomplete")
    old_proof = (import_direction_role_decision.intake_proof if registered else import_posting_role_trial._posting_roles)
    legacy = old_proof(session, request, request.get(imports._INTAKE_ITEMS, ()),
                       (member, headers, sorted(cells.items()), registered, profile))
    if legacy is not None:
        legacy_columns, proof = legacy
        selected = next((item for item in proof["rows"] if item["source_row"] == row), None)
        if selected is not None:
            refs = sorted(set(legacy_columns.values()))
            basis = "registered_direction_values" if registered else "literal_posting_columns"
            return decide(selected["direction"], basis, proof["direction_column"],
                          selected["amount_column"], refs, refs)
    if not registered:
        return answer("source_posting_scope_incomplete")

    columns = _role_columns(session, request, headers, profile)
    if table_import._source_sign_contracts([{"path": member, "rows": [headers, *cells.values()]}], profile).get(member):
        if witnesses:
            # Even an unproved sign contract can locate a competing original assertion.
            sign_cells = [(n, c) for n, values in cells.items() for c, text in enumerate(values, 1)
                          if table_sign_declarations.looks_like(text)]
            return decide(None, None, None, None, (), (), additional=sign_cells)
        return answer("source_posting_roles_unproved")
    if witnesses and columns is None:
        value = None
        if (witnesses["own_book"] and len(witnesses["markers"]) == len(witnesses["sides"]) == 1
                and witnesses["names"][0] in table_import._BANK_TEMPLATE_DIRECTION_HEADERS):
            (value,) = witnesses["sides"]
        return decide(value, "explicit_bank_template_direction", witnesses["markers"][0], None, (), ())
    if columns is None:
        return answer("source_posting_roles_unproved")
    header_refs = sorted(set(columns.values()))
    value_refs = (columns["direction"], columns["operation"])
    role_cells = {field: cells[row][column - 1].strip() for field, column in columns.items()}
    own, peer = role_cells["self_account"], role_cells["counter_account"]
    marker = table_import._enum(role_cells["direction"])
    amount, issue = table_import._money(role_cells["amount"], {"factor": 1})
    facts["source_direction_witness"] = {"row": row, "operation_column": columns["operation"],
                                         "unproved_marker_column": columns["direction"], "last_row": last}
    if (not own.isascii() or not own.isdecimal() or not own.strip("0") or own == peer
            or not marker or marker in table_import._IN | table_import._OUT
            or issue or amount is None or amount <= 0
            or _competing_annotation(headers, cells, row, columns["operation"])):
        return answer("source_posting_roles_unproved", records=records_for(header_refs, value_refs))
    match = _REMITTANCE.fullmatch(table_import._enum(role_cells["operation"]))
    if match is None:
        facts["source_direction_witness"]["required_evidence"] = "same_source_marker_definition_or_original_posting"
        return answer("source_direction_marker_unproved", records=records_for(header_refs, value_refs))
    direction = "in" if match[1] in {"汇入", "来账"} else "out"
    return decide(direction, "explicit_remittance_operation", columns["operation"], columns["amount"], header_refs, value_refs)
