"""Isolated, read-only counterparty field review of one active local table."""
from collections.abc import Callable
from dataclasses import dataclass
from hashlib import sha256
from itertools import combinations

from .. import db
from . import assistance, desktop_model_trial as models, import_ready_evidence as evidence
from .cases import ServiceError
from .import_verbatim_balance import _host_allowed, _checked_reply, _schema, record_single_review_stage


_QUESTION = (
    "请从这一活动原始表区分别核对来源所记的对手账号和另记的卡号，"
    "各从哪一列及哪些有值原行取得；如范围、角色或原格不足，请指出缺项。"
)
_FIELDS = {"account": ("counter_account", "对手账号"), "card": ("counter_card", "对手卡号")}
_PAGE_WIDTH = 16
_MAX_COLUMNS = 3 * _PAGE_WIDTH


@dataclass(frozen=True)
class LocalCounterpartyReview:
    """Only a trusted local trial host can create a grant for this ready source."""

    case_id: int
    import_id: str
    revision: str
    source_sha256: str
    member_path: str
    column_start: int
    mode: str
    provider_factory: Callable[[], models._LoopbackProvider]
    reviewer: Callable | None = None
    review_unverified_rows: bool = False
    allowed_witness_pages: tuple[int, ...] | None = None
    single_column_field: str | None = None
    begin_once: Callable[[], bool] | None = None


def _changed():
    return ServiceError(409, "original_counterparty_scope_changed", "原件或核对范围已更新，请重新读取")


def _require_active(active):
    if not active():
        raise ServiceError(409, "original_counterparty_review_revoked", "本机原件核对授权已失效")


def _snapshot(case_id, import_id, body, grant, active):
    with db._lock:
        _require_active(active)
        session, manifest, profile = evidence._ready(case_id, import_id, body.revision, for_layout=True)
        if session["sha256"] != grant.source_sha256:
            raise _changed()
        members = manifest["layout_members"]
        if len(members) != 1 or session["size_bytes"] > evidence.import_layout_trial._MAX_FILE_BYTES:
            raise ServiceError(422, "original_counterparty_scope_unavailable", "本次原件核对仅限短交易表区")
        [entry] = members
        scope = entry["scope"]
        if scope["member_path"] != grant.member_path or scope["header_rows"] not in ([], [1]):
            raise _changed()
        if not 2 <= scope["source_rows"] <= 5:
            raise ServiceError(422, "original_counterparty_scope_unavailable", "本次原件核对仅限短交易表区")
        source = evidence.counterparty_source_rows(session, entry, profile)
        if source is None or len(source[0]) > _MAX_COLUMNS:
            raise ServiceError(422, "original_counterparty_scope_unavailable", "没有完整可核的短交易表区")
        binding = {**evidence._binding(session, manifest, profile), "member_path": grant.member_path, "header_row": 1}
        _require_active(active)
        return binding, *source


def _heading(cell):
    return f"C{cell['column']}｜{cell['value']}"


def _page(header, rows, start):
    selected = header[start - 1:start - 1 + _PAGE_WIDTH]
    cols = [h["column"] for h in selected]
    return {"表头": [_heading(h) for h in selected], "原行": {
        f"R{n}": {f"C{col}": [cell["kind"], cell["value"]] if (cell := row.get(col)) is not None else None
                  for col in cols}
        for n, row in rows.items()}}


def _questions(header, rows, single_column_field=None):
    columns = {f"C{h['column']}": _heading(h) for h in header}
    row_sets = {"UNREAD": "所选列的原格未见或不足以核对", "EMPTY": "已核整段，所选列没有有值原格"}
    for count in range(1, len(rows) + 1):
        row_sets.update({"_".join(f"R{n}" for n in group): "、".join(f"R{n}" for n in group)
                         for group in combinations(rows, count)})
    questions = {}
    for key, (field, label) in _FIELDS.items():
        if single_column_field is not None and field != single_column_field:
            continue
        questions[f"{key}_column"] = {"type": "choice", "instructions": f"原表哪一列明确记{label}？",
                                      "criteria": {**columns, "NONE": "列角色证据不足"}}
        if single_column_field is not None:
            continue
        questions[f"{key}_rows"] = {"type": "choice", "instructions": (
            f"在明确记{label}的列中，选择全部实际有原值的原行。所选列原格未见时选UNREAD。"),
            "criteria": row_sets}
    return questions


def _verified(answer, header, rows, visible_columns):
    found = {}
    if not answer:
        return found
    for key, (field, _) in _FIELDS.items():
        if f"{key}_column" not in answer:
            continue
        matches = evidence.counter_header_matches(header, field)
        if len(matches) != 1 or answer[f"{key}_column"] != f"C{matches[0]['column']}":
            continue
        col = matches[0]["column"]
        found[f"{key}_column"] = col
        if f"{key}_rows" not in answer or col not in visible_columns:
            continue
        presence = evidence.counterparty_value_presence(rows, col)
        present = presence["provided_rows"]
        if not presence["unverified_rows"] and answer[f"{key}_rows"] == ("_".join(f"R{n}" for n in present) or "EMPTY"):
            found[f"{key}_rows"] = present
    return found


def _unverified_row_axes(header, rows, offers, verified):
    axes = []
    for key, (field, _) in _FIELDS.items():
        axis = f"{key}_rows"
        if axis in verified or len(matches := evidence.counter_header_matches(header, field)) != 1:
            continue
        column = matches[0]["column"]
        if not any(first <= column <= last for first, last in offers.values()):
            continue
        if not evidence.counterparty_value_presence(rows, column)["unverified_rows"]:
            axes.append(axis)
    return axes


def run(case_id, import_id, body, endpoints, grant, ordinary, active):
    if (type(grant) is not LocalCounterpartyReview or grant.mode not in {"two_plus_one", "single_qwen"}
            or not _host_allowed(endpoints)):
        raise ServiceError(409, "original_counterparty_host_unavailable", "没有可核准的本机原件模型执行环境")
    if ((int(case_id), import_id, body.revision, body.member_path, body.column_start)
            != (grant.case_id, grant.import_id, grant.revision, grant.member_path, grant.column_start)
            or body.header_row != 1 or body.support_member_path is not None or body.prepare_layout):
        raise _changed()
    if grant.single_column_field is not None and (
            grant.single_column_field != "counter_account" or body.field != grant.single_column_field):
        raise _changed()
    if ordinary["first_calls"] or ordinary["recheck_calls"]:
        raise ServiceError(409, "original_counterparty_scope_unavailable", "普通规则核对范围尚未确定")

    initial = _snapshot(case_id, import_id, body, grant, active)
    binding, header, rows = initial

    def fresh():
        if _snapshot(case_id, import_id, body, grant, active) != initial:
            raise _changed()

    starts = range(1, len(header) + 1, _PAGE_WIDTH)
    if grant.column_start not in starts:
        raise _changed()
    first_columns = set(range(grant.column_start, min(grant.column_start + _PAGE_WIDTH, len(header) + 1)))
    pages = tuple(n for n in starts if n != grant.column_start)
    if grant.allowed_witness_pages is not None:
        if not set(grant.allowed_witness_pages) <= set(pages):
            raise _changed()
        pages = grant.allowed_witness_pages
    offers = {f"P{n}": [n, min(n + _PAGE_WIDTH - 1, len(header))] for n in pages}
    visited = []

    def read(page):
        if visited or page not in offers:
            raise ServiceError(409, "original_counterparty_read_unavailable", "补查已用完或超出同一表区")
        fresh()
        visited.append(page)
        return {"范围": binding, "列页": page, **_page(header, rows, offers[page][0])}

    selected_field = grant.single_column_field
    if grant.begin_once and not grant.begin_once():
        return ordinary
    questions = _questions(header, rows, selected_field)
    question = _QUESTION
    if selected_field:
        label = next(label for field, label in _FIELDS.values() if field == selected_field)
        question = f'这份原表中，哪一列明确记载交易{label}？证据不足可待核。'
    original = {"范围": binding, "完整表头": [_heading(cell) for cell in header],
                "首屏": _page(header, rows, grant.column_start)}
    material = (question + "\n仅核服务登记的原表区。空字符串为原格空，null为实缺。"
                "\n原据=" + models._json(original))
    provider = grant.provider_factory()
    if not isinstance(provider, models._LoopbackProvider) or provider.endpoints != endpoints:
        raise ServiceError(409, "original_counterparty_host_unavailable", "没有可核准的本机原件模型执行环境")
    audit = []

    def ask(tag, prior=None, disputed=None):
        try:
            fresh()
            if tag != models._RECHECK:
                value = provider._native(tag, material, questions)
            else:
                prompt = material + "\n只返回这些字段的一个JSON对象，照用代号。\n输出=" + models._json(questions)
                if prior is not None:
                    prompt += "\n首判原答及待复核字段=" + models._json({"原答": prior, "字段": disputed})
                if grant.reviewer is not None:
                    value = grant.reviewer(prompt, offers, read, fresh)
                elif official := getattr(provider, "review_counterparty", None):
                    value = official(prompt, offers, read, fresh, binding)
                else:
                    value = provider._completion(prompt, _schema(questions), before_request=fresh)
        except models.ProviderError:
            value = None
        fresh()
        answer, issue = _checked_reply(value, questions)
        visible = first_columns.copy()
        if tag == models._RECHECK and visited:
            first, last = offers[visited[0]]
            visible.update(range(first, last + 1))
        checked = _verified(answer, header, rows, visible)
        item = {"model": tag, "proposal": answer, "verified": checked}
        if grant.reviewer is None:
            record_single_review_stage(item, provider, issue, len(questions), bool(checked))
        audit.append(item)
        return answer, checked

    tags = models.first_reviewers(endpoints) if grant.mode == "two_plus_one" else (models._RECHECK,)
    firsts = [ask(tag) for tag in tags]
    rechecks = 0
    final = firsts[0][1]
    if len(firsts) == 2:
        (left, left_proof), (right, right_proof) = firsts
        final = {key: value for key, value in left_proof.items() if right_proof.get(key) == value}
        if left and right:
            disputed = [key for key in questions if left[key] != right[key] and (key in left_proof or key in right_proof)]
            if disputed:
                if grant.review_unverified_rows and selected_field is None:
                    disputed.extend(_unverified_row_axes(header, rows, offers, left_proof.keys() | right_proof.keys()))
                _, reviewed = ask(models._RECHECK, [left, right], disputed)
                final = {**reviewed, **final}
                rechecks = 1
        # Each verified column is the sole literal match on this same active
        # header. Retain that fact without carrying over unverified row claims.
        for proof in (left_proof, right_proof):
            for key in _FIELDS:
                field = f"{key}_column"
                if field in proof:
                    final.setdefault(field, proof[field])

    locations = [{"id": f"C{col}", "raw": {"heading": header[col - 1]["value"]}, "structured": {"role_check": "supported"},
                  "locator": {"member_path": grant.member_path, "source_row": 1, "column": col}}
                 for key in _FIELDS if (col := final.get(f"{key}_column")) is not None]
    facts = {**binding, "local_original_counterparty_read_only": True, "financial_admission": False,
             "ordinary_state": ordinary["state"], "ordinary_reason": ordinary["reason"],
             "local_model_mode": grant.mode, "local_model_material_sha256": sha256(material.encode()).hexdigest(),
             "local_model_header_columns": len(header), "local_model_first_columns": sorted(first_columns),
             "local_model_source_rows": list(rows), "local_model_review_pages": offers,
             "local_model_added_pages": visited, "local_model_replies": audit, "local_model_counterparty_finding": final}
    if selected_field:
        facts["local_model_questions"] = list(questions)
        presence = ordinary["packet"]["facts"].get("counterparty_source_value_presence")
        if presence is not None:
            facts["counterparty_source_value_presence"] = presence
    if receipt := getattr(provider, "official_review_receipt", None):
        facts["official_review_receipt"] = receipt
    elif first_transport := getattr(provider, "first_transport", None):
        facts["official_first_transport"] = first_transport
    complete = set(final) == questions.keys()
    reason = ("verbatim_counterparty_verified" if complete else
              "provider_error" if any(row["proposal"] is None for row in audit) else "verbatim_counterparty_incomplete")
    state = "rule" if complete else "unavailable" if reason == "provider_error" else "pending"
    if selected_field and ordinary["state"] == "rule":
        # The independent source-role decision remains usable even when a model abstains or misidentifies the column.
        facts["local_model_reason"] = reason
        state, reason = ordinary["state"], ordinary["reason"]
        original_packet = ordinary["packet"]
        facts = {**original_packet["facts"], **facts}
        candidates, records = original_packet["candidates"], original_packet["records"]
    else:
        candidates, records = [], locations
    return {"state": state, "reason": reason, "packet": assistance._packet("import", question, facts, candidates, records,
                                                                         () if state == "rule" else ("source_role", "coverage")),
            "header_role": ordinary.get("header_role"), "first_calls": len(tags), "recheck_calls": rechecks}
