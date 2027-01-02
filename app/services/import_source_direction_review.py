"""Verify one posting's original direction, with an optional owner-scoped observation."""
from hashlib import sha256
import json
import re
from threading import Lock

from app import db, reversal_spelling, table_direction_recheck, table_import
from app.table_mapping import identity_field

from . import assistance, desktop_model_trial as models, import_ready_evidence as evidence, imports
from .cases import ServiceError
from .desktop_official_balance import official_provider
from .import_row_direction import _NOTE_HEADING, _QUESTION, _status_conflicts
from .import_verbatim_balance import _checked_reply, record_single_review_stage
from .import_verbatim_counterparty import _page


_OTHER_DIRECTION_HEADING = re.compile(
    r"方向|正负|收款方|付款方|资金归属|(?:收付|收支|进出|出入|借贷)(?:标志|标识|标记|类别|类型|性质|代码|方|主体|口径)"
)
_SCOPED_CLAIM = re.compile(reversal_spelling.pattern(
    r"本表|同表|整表|全表|本列|该列|此列|以下|上述|所有明细|全部|各笔|以.{0,12}为准|"
    r"方向|视角|口径|反记|反向|逆向|相反|冲正|冲销|撤销|抹账|红冲|退回|退汇"
))
_SOURCE_CARD = re.compile(r"(?:本方|本户|交易|银行|借记|银行卡|本人)?卡号")
_ROW_LABEL = re.compile(r"[\u3400-\u9fff]{1,4}")
_SCOPE_LABEL = re.compile(r"对方|对手|对端|本方|本账|本表|他账|他户|各笔|全表|均按|正负|入为|出为|[反倒逆冲撤错]")
_UNSIDED_OPERATIONS = {"转账", "转帐", "汇款", "汇划"}
_LEDGER_WORDS = {"借", "借方", "借记", "贷", "贷方", "贷记"}
_QUESTION_SCHEMA = {"direction": {"type": "choice", "instructions": _QUESTION,
                                  "criteria": {"in": "本账原报收入", "out": "本账原报支出", "DEFER": "证据不足而保留待核"}}}


def _read(case_id, import_id, body):
    with db._lock:
        session, manifest, profile = evidence._ready(case_id, import_id, body.revision, for_layout=True)
        members = manifest["layout_members"]
        request = json.loads(session["request_json"] or "{}")
        if (session["suffix"] != ".csv" or profile != table_import.VOUCHER_REFERENCE_PROFILE
                or session["mode"] != "B" or len(members) != 1 or body.header_row != 1
                or session["size_bytes"] > evidence.import_layout_trial._MAX_FILE_BYTES
                or request.get(imports._INTAKE_KEY) != imports._INTAKE_POLICY
                or request.get(imports._CONFIRMED_LAYOUT) or request.get("_table_overrides")):
            return None
        [entry] = members
        scope = entry["scope"]
        if (scope["member_path"] != body.member_path or scope["header_rows"] != [1]
                or entry["document"].get("tier_parent_rows") or not 2 <= body.source_row <= scope["source_rows"] <= 5
                or not any(item.get("member_path") == body.member_path and item.get("member_sha256") == session["sha256"]
                           and item.get("header_row") == 1 and item.get("last_row") == scope["source_rows"]
                           and item.get("status") != "withdrawn" and item.get("accepted") == 0
                           for item in request.get(imports._INTAKE_ITEMS, ()))):
            return None
        source = evidence.counterparty_source_rows(session, entry, profile)
        if source is None or not 1 <= len(source[0]) <= 16:
            return None
        binding = {**evidence._binding(session, manifest, profile), "member_path": body.member_path,
                   "header_row": 1, "source_row": body.source_row, "field": body.field}
        return binding, *source


def _literal_proof(binding, header, rows):
    """Prove the reported side of a single card ledger without treating its card as an account ID."""
    columns = set(range(1, len(header) + 1))
    if (any(cell["kind"] != "text" for cell in header)
            or any(values.keys() != columns or any(cell["kind"] != "text" for cell in values.values())
                   for values in rows.values())):
        return None
    headings = [cell["value"] for cell in header]
    names = [table_import._norm(value) for value in headings]
    candidates = table_import._candidates(headings, binding["parser_version"])
    positions = [c for c, name in enumerate(names, 1) if name in table_import._BANK_TEMPLATE_DIRECTION_HEADERS]
    if len(positions) != 1:
        return None
    [direction_col] = positions
    needed = ("self_account", "counter_account", "amount")
    if (any(len(candidates.get(field, ())) != 1 for field in needed)
            or any(candidates.get(field) for field in ("self_card", "payer_account", "payee_account", "balance_before",
                                                       "income_amt", "expense_amt"))
            or any(item["index"] + 1 != direction_col for item in candidates.get("direction", ()))):
        return None
    own_col, peer_col, amount_col = (candidates[field][0]["index"] + 1 for field in needed)
    if (len({own_col, peer_col, amount_col, direction_col}) != 4
            or not _SOURCE_CARD.fullmatch(names[own_col - 1])
            or identity_field(names[peer_col - 1]) != "counter_account"
            or candidates["amount"][0]["signed"]
            or any(c != direction_col and (_OTHER_DIRECTION_HEADING.search(name)
                                            or table_direction_recheck.is_heading(headings[c - 1]))
                   for c, name in enumerate(names, 1))):
        return None
    source_rows = {r: [cells[c]["value"] for c in sorted(columns)] for r, cells in rows.items()}
    table = {"path": binding["member_path"], "rows": [headings, *source_rows.values()]}
    if table_import._source_sign_contracts([table], binding["parser_version"]).get(binding["member_path"]):
        return None
    selected = binding["source_row"]
    values = source_rows[selected]
    own, peer = (values[c - 1].strip() for c in (own_col, peer_col))
    amount, issue = table_import._money(values[amount_col - 1], candidates["amount"][0])
    literal = table_import._enum(values[direction_col - 1])
    # The peer header establishes a separate reported role. An empty or
    # placeholder peer cell does not identify a second account.
    if (not own.isascii() or not own.isdecimal() or not own.strip("0") or peer == own
            or any(line[own_col - 1].strip() != own for line in source_rows.values())
            or issue or amount is None or amount <= 0 or not literal or literal.isascii() or literal in _LEDGER_WORDS
            or literal not in table_import._IN | table_import._OUT):
        return None
    contextual = [c for c, heading in enumerate(headings, 1) if _NOTE_HEADING.search(heading)]
    relevant = {own_col, peer_col, amount_col, direction_col, *contextual}
    for r, line in source_rows.items():
        if _status_conflicts(headings, line) or any(_SCOPED_CLAIM.search(text) for text in line):
            return None
        for c in contextual:
            text = table_import._enum(line[c - 1])
            if not text or text in _UNSIDED_OPERATIONS:
                continue
            # A different row may have an isolated local label, but not an
            # unverified directive, direction, or cross-row scope statement.
            if r == selected or not _ROW_LABEL.fullmatch(text) or _SCOPE_LABEL.search(text):
                return None
    return ("in" if literal in table_import._IN else "out"), direction_col, amount_col, sorted(relevant)


class DesktopOfficialDirectionScope:
    """A single owner-approved observation of an existing ready row."""

    def __init__(self, value, directory, endpoints, *, permitted_columns=range(1,17)):
        required = {"case_id", "source_sha256", "member_path", "ready_once", "source_row", "original_extent", "install"}
        if (type(value) is not dict or not required <= value.keys() <= required | {"protocol", "mode"}
                or type(value["case_id"]) is not int or not 0 < value["case_id"] < 2**63
                or not isinstance(value["source_sha256"], str) or not re.fullmatch("[0-9a-f]{64}", value["source_sha256"])
                or value["member_path"] != "table.csv"):
            raise ValueError("Invalid owner direction review scope")
        ready, row, extent = value["ready_once"], value["source_row"], value["original_extent"]
        mode = value.get("mode", "two_plus_one")
        if (type(ready) is not dict or ready.keys() != {"import_id", "revision"}
                or any(not isinstance(ref, str) or not re.fullmatch("[0-9a-f]{32}", ref) for ref in ready.values())
                or type(row) is not int or not 2 <= row <= 5 or models.first_reviewers(endpoints) != models._FIRST
                or type(extent) is not dict or extent.keys() != {"first_row", "last_row", "first_column", "last_column"}
                or any(type(pos) is not int for pos in extent.values())
                or extent["first_row"] != 1 or extent["first_column"] != 1
                or not row <= extent["last_row"] <= 5 or extent["last_column"] not in permitted_columns
                or mode not in ("single_qwen", "two_plus_one")):
            raise ValueError("Invalid owner direction review scope")
        self._identity = value["case_id"], value["source_sha256"], value["member_path"], row
        self._ready = ready["import_id"], ready["revision"]
        self._extent = extent["last_row"], extent["last_column"]
        self._mode = mode
        self._provider = official_provider(value, directory, endpoints)
        self._lock = Lock()
        self._used = False

    def applies(self, original):
        binding, header, rows = original
        return ((binding["import_id"], binding["revision"]) == self._ready
                and (int(binding["case_id"]), binding["sha256"], binding["member_path"], binding["source_row"])
                == self._identity and (max(rows), len(header)) == self._extent)

    def begin(self):
        with self._lock:
            if self._used:
                return False
            self._used = True
            return True

    def observe(self, original, fresh):
        binding, header, rows = original
        page = _page(header, rows, 1)
        material = (_QUESTION + "\n只核所选物理原行，表头和原格为原文证据。"
                    "空字符串为原格空，null为物理缺格，不能补写。\n原据="
                    + models._json({"范围": binding, **page}))
        provider = self._provider()
        seen, audit = [], []
        questions = _QUESTION_SCHEMA

        def read(choice):
            fresh()
            seen.append(choice)
            return {"范围": binding, "列页": choice, **_page(header, {binding["source_row"]: rows[binding["source_row"]]}, 1)}

        def ask(tag, prior=None):
            fresh()
            try:
                if tag != models._RECHECK:
                    value = provider._native(tag, material, questions)
                else:
                    prompt = material + "\n只返回这些字段的一个JSON对象，照用代号。\n输出=" + models._json(questions)
                    if prior:
                        prompt += "\n待复核的两个原答=" + models._json(prior)
                    value = provider.review_counterparty(
                        prompt, {"P1": [1, len(header)]} if prior else {}, read if prior else None, fresh, binding)
            except models.ProviderError:
                value = None
            current = fresh()
            answer, issue = _checked_reply(value, questions)
            verified = current is not None and answer is not None and answer["direction"] == current[0]
            item = {"model": tag, "proposal": answer, "verified_original": verified}
            record_single_review_stage(item, provider, issue, len(questions), verified)
            audit.append(item)
            return answer if verified else None

        tags = models._FIRST if self._mode == "two_plus_one" else (models._RECHECK,)
        verified = [ask(tag) for tag in tags]
        first_answers = [item["proposal"] for item in audit]
        rechecks = 0
        accepted = verified[0] if len(tags) == 1 or verified[0] == verified[-1] else None
        if len(tags) == 2 and all(first_answers) and first_answers[0] != first_answers[1] and any(verified):
            accepted = ask(models._RECHECK, first_answers)
            rechecks = 1
        checked = {
            "scope": "source_only", "mode": self._mode, "model_input_sha256": sha256(material.encode()).hexdigest(),
            "header_columns": len(header), "physical_rows": list(rows), "output_fields": list(questions),
            "proposals": audit, "verified_proposal": accepted, "ordinary_rule_already_supplied": True,
            "financial_admission": False, "added_original_reads": seen,
        }
        if receipt := provider.official_review_receipt:
            checked["official_review_receipt"] = receipt
        if provider.first_transport:
            checked["first_transport"] = provider.first_transport
        return checked, len(tags), rechecks


def run(case_id, import_id, body, ordinary, scope, active):
    if ordinary["state"] != "pending" or ordinary["reason"] != "source_posting_roles_unproved":
        return ordinary
    original = _read(case_id, import_id, body)
    if original is None or (proof := _literal_proof(*original)) is None:
        return ordinary
    binding, header, rows = original
    direction, direction_col, amount_col, references = proof
    selected = binding["source_row"]

    def fresh():
        current = _read(case_id, import_id, body)
        if current != original or (scope is not None and not active()):
            raise ServiceError(409, "original_direction_scope_changed", "原件或核对范围已更新，请重新读取")
        return _literal_proof(*current)

    facts = {**binding, "financial_admission": False, "source_posting_roles": {
        "scope": "source_only", "direction_basis": "literal_original_card_ledger_direction", "direction_column": direction_col,
        "amount_column": amount_col, "financial_admission": False,
        "rows": [{"source_row": selected, "direction": direction, "amount_column": amount_col}],
    }}
    records = [
        {"id": f"R{r}C{c}", "raw": {"heading": header[c - 1]["value"], "value": cell["value"]},
         "structured": {}, "locator": {"member_path": body.member_path, "source_row": r, "column": c}}
        for r, cells in ((1, {c["column"]: c for c in header}), (selected, rows[selected]))
        for c in references for cell in (cells[c],)
    ]
    firsts = rechecks = 0
    if isinstance(scope, DesktopOfficialDirectionScope) and scope.applies(original) and active() and scope.begin():
        facts["local_direction_observation"], firsts, rechecks = scope.observe(original, fresh)
    fresh()
    return {"state": "rule", "reason": "source_posting_roles_rule",
            "packet": assistance._packet("import", _QUESTION, facts, [], records, ()),
            "first_calls": firsts, "recheck_calls": rechecks}
