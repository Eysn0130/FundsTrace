"""Owner-scoped, read-only review of the next original outflow on a trace card."""
from hashlib import sha256
import re
from threading import Lock

from fastapi import HTTPException

from .. import db
from . import desktop_model_trial as models, imports, trace_review
from .cases import ServiceError
from .desktop_official_balance import official_provider
from .import_verbatim_balance import _checked_reply, _schema, record_single_review_stage


_QUESTION = ("从选中的这笔入账看，只在已给的同一原表范围内，找本账同币种按原报交易时钟严格在后"
             "最早的一笔已记录出账。选择它的物理原行。若范围内无后续出账，选 NOT_SEEN；"
             "同刻或证据不足以唯一确定，选 DEFER。")
_MAX_ROWS = 12


class DesktopOfficialTraceScope:
    def __init__(self, value, directory, endpoints):
        required = {"case_id", "source_id", "source_sha256", "member_path", "anchor_row", "columns", "install"}
        if (type(value) is not dict or not required <= value.keys() <= required | {"protocol", "mode", "compound"}
                or type(value["case_id"]) is not int or not 0 < value["case_id"] < 2**63
                or any(not isinstance(value[key], str) or not re.fullmatch(pattern, value[key])
                       for key, pattern in (("source_id", r"[a-f0-9]{32}"), ("source_sha256", r"[a-f0-9]{64}"),
                                            ("member_path", r"worksheets/[0-9]{4}")))
                or type(value["anchor_row"]) is not int or not 2 <= value["anchor_row"] <= _MAX_ROWS):
            raise ValueError("Invalid official trace scope")
        columns = value["columns"]
        mode, compound = value.get("mode", "two_plus_one"), value.get("compound", False)
        if (type(columns) is not list or not 1 <= len(columns) <= 16
                or any(type(col) is not int or col < 1 for col in columns) or columns != sorted(set(columns))
                or mode not in ("two_plus_one", "single_qwen") or type(compound) is not bool):
            raise ValueError("Invalid official trace columns or decision contract")
        self._case = value["case_id"]
        self._source = value["source_id"], value["source_sha256"], value["member_path"], value["anchor_row"]
        self._columns, self._mode, self._compound = columns, mode, compound
        self._provider = official_provider(value, directory, endpoints)
        self._endpoints = endpoints
        self._used, self._lock = False, Lock()

    def _book(self, case_id, canvas_id, flow_id, view):
        anchor = {**view["anchor"], "id": flow_id}
        suggestions = view["suggestions"]["targets"]
        if (anchor.get("source_ledger") or not anchor["self_account"] or anchor["self_account"] != view["account"]
                or len(suggestions) != 1 or len(suggestions[0]["ids"]) != 1):
            return None
        [target] = suggestions[0]["ids"]
        locations = trace_review._locators(case_id, [flow_id], include_ledger=True)
        if len(locations) != 1:
            return None
        [origin] = locations
        if tuple(origin[k] for k in ("source_id", "sha256", "member_path", "source_row")) != self._source:
            return None
        proof = trace_review._recorded_destination_in_source(case_id, anchor, {}, allow_absence=False,
            source_navigation=True).get("source_recorded_destination")
        if proof is None or proof["debit"]["id"] != target or not 2 <= proof["last_row"] <= _MAX_ROWS:
            return None
        actual = imports._registered_original(case_id, origin["source_id"])
        document, _ = trace_review._original_layout(case_id, origin)
        positions = set(range(1, proof["last_row"] + 1))
        physical = trace_review._original_cells(imports._source(actual, snapshot=True), origin, document, (), positions,
                                                for_layout=True, physical_presence=True)
        if (physical.keys() != positions or not set(proof["source_columns"]) <= set(self._columns)
                or max(self._columns) > len(physical[1])):
            return None
        original = {
            "范围": {"sha256": origin["sha256"], "member_path": origin["member_path"], "header_row": 1},
            "选中入账位置": f"R{origin['source_row']}",
            "原表头": [f"C{n}｜{physical[1][n - 1]['value']}" for n in self._columns],
            "原格": {f"R{number}": {f"C{n}": [cells[n - 1]["kind"], cells[n - 1]["value"]]
                                             if n <= len(cells) and cells[n - 1]["present"] else None
                                     for n in self._columns}
                     for number, cells in sorted(physical.items()) if number != 1},
        }
        return original, proof["debit"]

    def run(self, case_id, canvas_id, flow_id, view):
        if case_id != self._case or self._used or view["side"] != "payee":
            return None
        token = view["review"]["token"]

        def fresh():
            with db._lock:
                try:
                    trace_review._require(token, case_id, canvas_id, anchor_id=flow_id)
                except HTTPException as error:
                    raise ServiceError(error.status_code, "original_trace_scope_changed", error.detail) from None
                return self._book(case_id, canvas_id, flow_id, view)

        with self._lock:
            if self._used or (snapshot := fresh()) is None:
                return None
            self._used = True
        original, proved = snapshot

        def same_source():
            if fresh() != snapshot:
                raise ServiceError(409, "original_trace_scope_changed", "原件或核对范围已更新，请重新读取")

        choices = {key: f"引用原表第 {key[1:]} 行" for key in original["原格"] if key != original["选中入账位置"]}
        questions = {"departure": {"type": "choice", "instructions": _QUESTION,
                     "criteria": {**choices, "NOT_SEEN": "本范围内未见后续出账", "DEFER": "证据不足，暂不选行"}}}
        if self._compound:
            checks = {text.split("｜", 1)[0]: text for text in original["原表头"]}
            questions["counterparty_column"] = {"type": "choice", "instructions": "另选原报对端账号的物理列。",
                                                "criteria": {**checks, "NONE": "未找到可证原列"}}
        material = _QUESTION + "\n空字符串为原格空；null 为实缺。原据=" + models._json(original)
        provider = self._provider()
        heads = models.first_reviewers(self._endpoints) if self._mode == "two_plus_one" else (models._RECHECK,)
        drafts, rechecks = [], 0
        expected = f"R{proved['source_row']}"

        def ask(tag, prior=None):
            same_source()
            try:
                if tag == models._RECHECK:
                    prompt = material + "\n输出字段及代号=" + models._json(questions)
                    if prior:
                        prompt += "\n两份同证据首判有可核分歧，请复核所引原行。原答=" + models._json(prior)
                    answer = provider._completion(prompt, _schema(questions), before_request=same_source)
                else:
                    answer = provider._native(tag, material, questions)
            except models.ProviderError:
                answer = None
            same_source()
            proposal, issue = _checked_reply(answer, questions)
            item = {"model": tag, "proposal": proposal, "verified_original": bool(proposal and proposal["departure"] == expected)}
            record_single_review_stage(item, provider, issue, len(questions), item["verified_original"])
            drafts.append(item)
            return item

        firsts = [ask(tag) for tag in heads]
        final = all(item["verified_original"] for item in firsts)
        if (len(firsts) == 2 and all(item["proposal"] for item in firsts)
                and firsts[0]["proposal"]["departure"] != firsts[1]["proposal"]["departure"]
                and any(item["verified_original"] for item in firsts)):
            final = ask(models._RECHECK, [item["proposal"] for item in firsts])["verified_original"]
            rechecks = 1
        return {"read_only": True, "financial_admission": False, "first_calls": len(firsts), "recheck_calls": rechecks,
                "questions": list(questions), "evidence_sha256": sha256(material.encode()).hexdigest(),
                "first_transport": provider.first_transport, "official_receipt": provider.official_review_receipt,
                "replies": drafts, "debit": proved if final else None}
