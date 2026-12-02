"""A single-anchor, source-bound, read-only comparison of the ordinary bank32 candidate window."""
from bisect import bisect_left, bisect_right
from datetime import timedelta
from hashlib import sha256
from threading import Lock

import re

from .. import db, event_resolution, import_originals, table_import
from . import assistance, desktop_model_trial as models, imports, trace_review, trial_pair_comparison as compare
from .cases import ServiceError
from .desktop_official_balance import official_provider
from .import_verbatim_balance import _checked_reply, record_single_review_stage

_DAY = timedelta(days=1)


def _scope_error():
    return ServiceError(409, "original_pair_scope_changed", "同笔原表或候选范围已变，请重新打开原卡")


def _candidate_ids(pair):
    ids = [int(key) for key in pair["candidate_ids"]]
    if (pair["more"] or not pair.get("candidate_total_exact", True) or
            pair.get("candidate_total", len(ids)) != len(ids) or len(ids) != len(set(ids)) or not ids):
        return None
    return set(ids)


def _reciprocal_window(journal, position):
    """Find opposite postings without seeding the index with an already proved partner."""
    row = journal.rows[position]
    currency = compare._feedback_currency(row[12])
    stamp = compare._bank32_clock(row[2])
    target_direction = {"in": "out", "out": "in"}.get(compare._feedback_direction(row[5]))
    amount = table_import._money(row[3], {"factor": 1})[0]
    if not stamp or not target_direction or amount is None or amount <= 0 or not row[0] or not row[6]:
        raise _scope_error()
    peers = set()
    for account in journal.owners.get(row[6], ()):
        if account == row[1]:
            continue
        if (account, None) in journal.incomplete_books or (account, currency) in journal.incomplete_books:
            raise _scope_error()
        clocks, groups = journal.ledger.get((account, currency), ([], {}))
        if not clocks:
            continue
        low = max(clocks[0], stamp - _DAY) if stamp - clocks[0] > _DAY else clocks[0]
        high = min(clocks[-1], stamp + _DAY) if clocks[-1] - stamp > _DAY else clocks[-1]
        gaps = journal.clock_gaps.get(account, ())
        if bisect_left(gaps, low) != bisect_right(gaps, high):
            raise _scope_error()
        for t in clocks[bisect_left(clocks, low):bisect_right(clocks, high)]:
            for other in groups[t]:
                candidate = journal.rows[other]
                if (candidate[0] == row[6] and candidate[6] == row[0]
                        and compare._feedback_direction(candidate[5]) == target_direction
                        and table_import._money(candidate[3], {"factor": 1})[0] == amount):
                    peers.add(other)
    return peers


def _neighborhood(journal, positions):
    """Apply identical predecessor, current-time and successor rules to every posting."""
    out = set(positions)
    for position in positions:
        row = journal.rows[position]
        clocks, groups = journal.ledger[(row[1], compare._feedback_currency(row[12]))]
        t = compare._bank32_clock(row[2])
        i = bisect_left(clocks, t)
        if i >= len(clocks) or position not in groups[clocks[i]]:
            raise _scope_error()
        back = 2 if i and len(groups[clocks[i-1]]) > 1 else 1
        for clock in clocks[max(0, i-back):i+2]:
            out.update(groups[clock])
    return sorted(out)


def _page(physical, positions, columns):
    return {"表头": [f"C{c}｜{physical[1][c-1]}" for c in columns],
            "原行": {f"R{r}": [physical[r][c-1] if c <= len(physical[r]) else None for c in columns] for r in sorted(positions)}}


def _input(question, binding, anchor, peers, page):
    choices = {f"R{r}": f"原表第{r}行" for r in sorted(peers)}
    choices["DEFER"] = "现有材料不能唯一对应，保留待核"
    questions = {"peer": {"type": "choice", "instructions": question, "criteria": choices}}
    material = question + "\n按表头物理列序读各原行。原时钟用于比较，空串为原格空，null为实缺。\n原据=" + models._json({
        "范围": binding, "选中转出": f"R{anchor}", **page})
    return material, questions


class DesktopOfficialPairScope:
    def __init__(self, value, directory, endpoints):
        required = {"case_id", "canvas_id", "source_id", "source_sha256", "member_path", "anchor_row", "question", "install"}
        if (type(value) is not dict or not required <= value.keys() <= required | {"protocol", "mode"}
                or type(value["case_id"]) is not int or not 0 < value["case_id"] < 2**63
                or type(value["canvas_id"]) is not int or not 0 <= value["canvas_id"] < 2**63
                or type(value["anchor_row"]) is not int or not 2 <= value["anchor_row"] <= compare._BANK32_REFERENCE_ROWS
                or value["member_path"] != "table.csv" or not isinstance(value["question"], str)
                or not 1 <= len(value["question"]) <= 600 or any(not isinstance(value[k], str) or
                    not re.fullmatch(pat,value[k]) for k,pat in (("source_id",r"[a-f0-9]{32}"),("source_sha256",r"[a-f0-9]{64}")))
                or value.get("mode","two_plus_one") not in {"inspect","single_qwen","two_plus_one"}):
            raise ValueError("Invalid single-anchor original review scope")
        self.case = value["case_id"]
        self.canvas = value["canvas_id"]
        self.source = value["source_id"]
        self.digest = value["source_sha256"]
        self.anchor = value["anchor_row"]
        self.question = value["question"]
        self.mode = value.get("mode", "two_plus_one")
        self.provider = official_provider(value, directory, endpoints)
        self.heads = models.first_reviewers(endpoints)
        self.used = False
        self.lock = Lock()

    def run(self, case_id, canvas_id, flow_id, card):
        if (case_id, canvas_id) != (self.case, self.canvas) or self.used:
            return None
        token = card["review"]["token"]
        def unavailable(reason):
            return {"read_only": True, "financial_admission": False, "first_calls": 0, "recheck_calls": 0,
                    "reason": reason, "source_verified_model_selection": None}

        def current():
            review = trace_review._require(token, case_id, canvas_id, anchor_id=flow_id)
            if review.revision != card["analysis_revision"]:
                raise _scope_error()
            return review
        with self.lock, db._lock:
            if self.used:
                return None
            review = current()
            origins = trace_review._locators(case_id, [flow_id], include_ledger=True)
            if len(origins) != 1 or (origins[0]["source_id"],origins[0]["sha256"],origins[0]["member_path"],origins[0]["source_row"]) != (self.source,self.digest,"table.csv",self.anchor):
                return None
            ids = _candidate_ids(card["review"]["pair"])
            if ids is None or not ids <= review.flow_ids or flow_id in ids:
                return unavailable("candidate_window_incomplete")
            registered = compare._registered_feedback_member(case_id,self.source)
            if not registered:
                raise _scope_error()
            original,locator,document = registered
            if locator["member_path"] != "table.csv" or original["sha256"] != self.digest or not compare._bank32_layout(locator,document):
                raise _scope_error()
            _, mapping = trace_review._original_layout(case_id,locator)
            journal = compare._bank32_journal(case_id,original,locator,document,mapping)
            if journal is None:
                return unavailable("ordinary_source_scope_unproved")
            locations = trace_review._locators(case_id, sorted(ids), include_ledger=True)
            peers = {r["source_row"]:r["flow_id"] for r in locations if (r["source_id"],r["sha256"],r["member_path"])==(self.source,self.digest,"table.csv")}
            if (len(peers)!=len(ids) or set(peers.values())!=ids or self.anchor in peers or
                    any(r not in journal.rows for r in [self.anchor,*peers])):
                raise _scope_error()
            main = {self.anchor,*peers}
            active = compare._bank32_journal_records(case_id,journal,main)
            if (set(active)!=main or active[self.anchor]["flow_id"]!=flow_id or active[self.anchor]["book"]["direction"]!="out"
                    or any(active[r]["flow_id"]!=f or active[r]["book"]["direction"]!="in"
                           or journal.rows[r][1]==journal.rows[self.anchor][1] for r,f in peers.items())):
                return unavailable("independent_posting_roles_unproved")
            independent = _reciprocal_window(journal,self.anchor)
            if independent-set(peers):
                return unavailable("unoffered_reciprocal_posting")
            rivals=set().union(*(_reciprocal_window(journal,r) for r in peers))
            positions = _neighborhood(journal,main | rivals)
            # Read unnormalized original CSV text, including physical empties. Never serialize journal projections.
            with imports._source(original,snapshot=True) as stream:
                physical = import_originals._csv_rows(stream,locator["encoding"],document,{1,*positions},locator["parser_version"])
            if set(physical)!={1,*positions}:
                raise _scope_error()
            columns=list(range(1, len(physical[1])+1))
            binding={"case_id":str(case_id),"canvas_id":str(canvas_id),"revision":review.revision,
                     "source_id":self.source,"sha256":self.digest,"member_path":"table.csv"}
            material,questions=_input(self.question,binding,self.anchor,peers,_page(physical,positions,columns))
            generic=event_resolution.review_pair(case_id,assistance._flow_rows(case_id,{flow_id})[flow_id],limit=trace_review._PAIR_REVIEW_LIMIT)
            generic_ids={int(k) for k in generic["candidate_ids"]}
            base = {"generic_before_product_union_count":len(generic_ids), "generic_before_product_union_more":generic["more"],
                    "product_ids_absent_from_generic_count":len(ids-generic_ids),"read_only": True, "financial_admission": False, "candidate_positions": sorted(peers),
                    "independent_window_positions": sorted(independent), "all_candidates_linked": True,
                    "evidence_positions": positions, "header_columns": columns, "question_fields": list(questions),
                    "material_sha256": sha256(material.encode()).hexdigest(),
                    "native_request_sha256": sha256(models._json({"state":material,"questions":questions}).encode()).hexdigest()}
            if self.mode != "inspect":
                self.used=True

        def fresh():
            with db._lock:
                current()
                source=compare._active_original(case_id,self.source)
                if source["sha256"]!=self.digest or source["active_batch_id"]!=original["active_batch_id"]:
                    raise _scope_error()
                with imports._source(source,snapshot=True):
                    pass

        def proof():
            fresh()
            with db._lock:
                current()
                # Re-evaluate the full ordinary window against the frozen registered bytes and current records.
                now=trace_review.pair_review(case_id,assistance._flow_rows(case_id,{flow_id})[flow_id],product=True,source_cache={self.source:journal})
                if _candidate_ids(now)!=ids:
                    raise _scope_error()
                confirmed=(now.get("ledger_correspondence") or {}).get("peer_id")
                return next((f"R{r}" for r,f in peers.items() if str(f)==confirmed),None)

        if self.mode == "inspect":
            confirmed = proof()
            return {**base, "first_calls": 0, "recheck_calls": 0,
                    "current_rule_has_verified_choice": confirmed is not None,
                    "rule_choice_in_independent_recall": bool(confirmed and int(confirmed[1:]) in independent)}

        provider=self.provider()
        drafts=[]
        def ask(tag):
            fresh()
            try:
                if tag!=models._RECHECK:
                    result=provider._native(tag,material,questions)
                else:
                    prompt=material+"\n输出字段及代号="+models._json(questions)
                    result=provider.review_counterparty(prompt,{},None,fresh,binding)
            except models.ProviderError:
                result=None
            draft, issue = _checked_reply(result, questions)
            expected=proof()
            item={"model":tag,"proposal":draft,"verified_original":bool(expected and draft and draft["peer"]==expected)}
            record_single_review_stage(item, provider, issue, len(questions), item["verified_original"])
            drafts.append(item)
            return item

        heads=self.heads if self.mode=="two_plus_one" else (models._RECHECK,)
        first=[ask(tag) for tag in heads]
        # For this single-field decision a unique full-source verification settles the claim.
        # Neither a wrong lead nor an abstention can change an existing card fact.
        matched={item["proposal"]["peer"] for item in first if item["verified_original"]}
        fresh()
        return {**base, "first_calls":len(first), "recheck_calls":0,
                "first_transport":provider.first_transport, "official_receipt":provider.official_review_receipt,
                "replies":drafts,"source_verified_model_selection":next(iter(matched)) if len(matched)==1 else None}
