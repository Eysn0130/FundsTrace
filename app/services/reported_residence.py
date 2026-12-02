"""One source-level attribution in a registered grouped feedback record."""
from hashlib import sha256
import io

from app import db, table_archive, table_import
from . import imports, import_ready_evidence, subaccount_choice
from .cases import ServiceError

QUESTION = "这行住址栏的原文按来源是在报告客户的住址、明确转述本行其他人员的住址，还是只能确定填在该栏而所述人物待核？"
OPTIONS = {
    "REPORTED_CUSTOMER": "来源报告客户住址",
    "OTHER_PERSON": "原文明确转述本行其他人员的住址",
    "DEFER": "只能确认填在该栏，所述角色待核",
}


def packet(rows, number):
    original, _ = subaccount_choice.packet(rows, number)
    state = QUESTION + "\n按整行、表头、其它人物与适用说明判断；空字符串为原空，null为物理缺位。\n原据=" + original.split("\n原据=", 1)[1]
    return state, {"residence_use": {"type": "choice", "instructions": QUESTION, "criteria": dict(OPTIONS)}}


def read(case_id, import_id, body):
    return read_report(case_id,import_id,body,table_import.STANDALONE_REPORTED_GROUPS_PROFILE,
                       "reported_party_last_row",table_archive.direct_reported_subject_groups)


def read_report(case_id, import_id, body, expected_profile, extent_key, source_plan, *, with_document=False):
    with db._lock:
        session, manifest, profile = import_ready_evidence._ready(case_id, import_id, body.revision, for_layout=True)
        if (profile != expected_profile or session["suffix"] != ".csv"
                or not 2 <= body.source_row <= manifest.get(extent_key,0) or body.member_path != "table.csv"
                or session["size_bytes"] > 65536):
            raise ServiceError(422, "residence_scope_unavailable", "当前修订没有此行的原报资料核对")
        with imports._source(session, snapshot=True) as snapshot:
            raw = table_import._bytes(snapshot)
        if sha256(raw).hexdigest() != session["sha256"]:
            raise ServiceError(409, "residence_source_changed", "来源已变更")
        plan = source_plan(io.BytesIO(raw), ".csv")
        if not plan:
            raise ServiceError(409, "residence_source_changed", "原件与准备范围不能核合")
        rows = subaccount_choice.grid_from_bytes(raw)
        binding = {"case_id": int(case_id), "import_id": import_id, "revision": body.revision, "member_path": body.member_path,
                   "source_row": body.source_row, "sha256": session["sha256"]}
        if with_document:
            return binding, rows, plan["documents"][0]
        return binding, rows


def supported(rows, number, code):
    use = table_archive._address_use(rows[number-1])
    if code == "REPORTED_CUSTOMER":
        return bool(use and use["use"] in
                    {"column_text_unresolved", "reported_under_subject_caption", "stated_for_subject"} and not
                    set(use["references"]).intersection({7, 16}))
    if code == "OTHER_PERSON":
        return bool(use and set(use["references"]).intersection({7, 16}))
    return False


def original_witness(binding, rows, page):
    n = binding["source_row"]
    row = rows[n - 1]
    return {"范围":binding, "列页":page, "物理行宽":len(row),
            "表头":{f"C{i}":v for i,v in enumerate(rows[0],1)},
            "原行":{f"R{n}":{f"C{i}":row[i-1] if i <= len(row) else None
                               for i in range(1,len(rows[0])+1)}}}


class DesktopResidenceScope(subaccount_choice.DesktopSubaccountScope):
    approval_key = "reported-residence"
    permitted_columns = (18,)

    def observe(self, binding, rows, fresh):
        return self.observe_choice(binding, rows, fresh, packet, "residence_use", supported, original_witness)


def run(case_id, import_id, body, grant):
    if body.observe and body.proposal is not None:
        raise ServiceError(422, "residence_preselection", "独立观察不接收预先提案")
    binding, rows = read(case_id, import_id, body)

    def fresh():
        current = read(case_id, import_id, body)
        if current != (binding, rows):
            raise ServiceError(409, "residence_source_changed", "来源或修订已变更")
        return current

    heads, review = [], None
    if body.observe:
        if grant is None:
            raise ServiceError(403, "residence_grant_required", "此修订没有原格模型观察授权")
        heads, review = grant.observe(binding, rows, fresh)
    _, current = fresh()
    evidence = table_archive._address_use(current[body.source_row-1])
    rule = {"reported_under_subject_caption":"REPORTED_CUSTOMER", "stated_for_subject":"REPORTED_CUSTOMER",
            "stated_for_agent":"OTHER_PERSON", "stated_for_representative":"OTHER_PERSON"}.get(evidence["use"], "DEFER")
    chosen = body.proposal
    if review:
        chosen = review["choice"]
    elif heads and len({h["choice"] for h in heads}) == 1:
        chosen = heads[0]["choice"]
    return {"source_sha256":binding["sha256"], "row":body.source_row, "revision":body.revision,
            "proposals":heads, "review":review, "first_calls":len(heads), "review_calls":int(review is not None),
            "selected":chosen, "rule":rule, "source_evidence":evidence, "verified_subject":chosen is not None and chosen==rule,
            "affirmative_source_attribution":chosen in ("OTHER_PERSON","REPORTED_CUSTOMER") and chosen==rule}
