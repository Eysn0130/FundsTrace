"""Source-only proposals for one physical column of an active subaccount report."""
import csv
from hashlib import sha256
import io
import json
import os
import re

from app import db, feedback_import, table_archive, table_import
from . import desktop_model_trial as models, import_ready_evidence as evidence, imports
from .cases import ServiceError
from .desktop_official_balance import official_provider
from .import_verbatim_balance import _checked_reply

QUESTION = "这行哪一个物理列按原表明示子账户号，或有据待核？"
PARENTS = {"开户账号", "主账户账号"}
CHILD = "子账户账号"
PROFILE = table_import.CHECKED_SUBACCOUNT_PROFILE


def grid_from_bytes(raw):
    if len(raw) > 65536:
        raise ValueError("subaccount_source_limit")
    text, _ = table_import._csv_text(raw)
    feedback_import._validate_csv_quotes(text, "\t")
    rows = list(csv.reader(io.StringIO(text, newline=""), delimiter="\t", strict=True))
    if not 2 <= len(rows) <= 32 or not 1 <= len(rows[0]) <= 32 or any(len(row) > 32 for row in rows):
        raise ValueError("subaccount_source_limit")
    return rows


def read_original(case_id, import_id, body):
    with db._lock:
        session, manifest, profile = evidence._ready(case_id, import_id, body.revision, for_layout=True)
        members = manifest.get("layout_members", ())
        request = json.loads(session["request_json"] or "{}")
        if (profile != table_import.VOUCHER_REFERENCE_PROFILE or session["suffix"] != ".csv"
                or session["size_bytes"] > 65536 or request.get(imports._INTAKE_KEY) not in (None, imports._INTAKE_POLICY)
                or request.get(imports._CONFIRMED_LAYOUT) or request.get("_table_overrides")
                or len(members) != 1 or members[0]["scope"]["member_path"] != "table.csv"
                or body.member_path != "table.csv"):
            raise ServiceError(422, "subaccount_scope_unavailable", "本修订没有可核的单一登记表区")
        with imports._source(session, snapshot=True) as source:
            raw = table_import._bytes(source)
        try:
            rows = grid_from_bytes(raw)
        except (ValueError, csv.Error, table_import.TableImportError, feedback_import.FeedbackImportError):
            raise ServiceError(422, "subaccount_source_unreadable", "原表范围或物理行列无法核实") from None
        if (not 2 <= body.source_row <= len(rows) or len(rows) != members[0]["scope"]["source_rows"]
                or sha256(raw).hexdigest() != session["sha256"]):
            raise ServiceError(409, "subaccount_scope_changed", "原件或所选行已变更")
        binding = {"case_id": int(case_id), "import_id": import_id, "revision": body.revision,
                   "member_path": "table.csv", "source_row": body.source_row, "sha256": session["sha256"]}
        return binding, rows


def packet(rows, number):
    # Preserve both a physically absent cell and an explicitly empty original.
    width = max(map(len, rows))
    columns = [f"C{i}" for i in range(1, width + 1)]
    records = {f"R{n}": {c: row[i] if i < len(row) else None for i, c in enumerate(columns)}
               for n, row in enumerate(rows[1:], 2)}
    view = {"选中原行": f"R{number}", "原表头": {c: rows[0][i] if i < len(rows[0]) else None
                                               for i, c in enumerate(columns)}, "原行": records}
    state = QUESTION + "\n按原列及其声明核对。空字符串为实有空格，null为物理缺位。\n原据=" + models._json(view)
    criteria = {c: "选择物理原列" + c for c in columns}
    return state, {"child_column": {"type": "choice", "instructions": QUESTION,
                                    "criteria": {**criteria, "DEFER": "原据不足，保留待核"}}}


_id = table_archive.reported_subaccount_identifier


def verification(rows, number, choice):
    names = [cell.strip() for cell in rows[0]]
    parents = [i for i, cell in enumerate(names) if cell in PARENTS]
    children = [i for i, cell in enumerate(names) if cell == CHILD]
    allowed = (set(feedback_import.SCHEMAS["subaccount"]) | set(table_archive.AUXILIARY_SCHEMAS["subaccount"])
               | set(table_import.table_source_roles._SUBACCOUNT) | table_archive._SUBACCOUNT_DISTINCT_FIELDS)
    if (len(parents) != 1 or len(children) != 1 or "" in names or len(set(names)) != len(names)
            or not set(names) <= allowed or set(names) & table_archive._SUBACCOUNT_UNTYPED_HEADINGS
            or not (set(names) & table_archive._SUBACCOUNT_DISTINCT_FIELDS)
            or any(len(row) != len(names) or len(set(names).intersection(v.strip() for v in row)) >= 2 for row in rows[1:])):
        return None
    child, parent = children[0], parents[0]
    if choice != f"C{child + 1}" or not _id(rows[number - 1][child]):
        return None
    # Never omit identifier cells when checking for statements governing another row.
    issues = []
    for n, row in enumerate(rows[1:], 2):
        for i, (name, original) in enumerate(zip(names, row)):
            value = original.strip()
            if not value:
                continue
            if i in (parent, child):
                valid = _id(value)
            elif name in {"余额", "可用余额", "账户余额"}:
                valid = table_import._money(value, {"factor": table_import.Decimal(1)})[0] is not None
            elif name in {"子账户序号", "账户序号"}:
                valid = value.isascii() and value.isdecimal()
            elif name in {"币种", "交易币种"}:
                valid = bool(re.fullmatch(r"[A-Z]{3}|[0-9]{3}", value))
            else:
                valid = False
            if not valid:
                issues.append((n, i + 1))
    return {"parent": parent + 1, "child": child + 1, "scope_issues": issues}


def checked_plan(source, suffix, choice=None):
    if suffix != ".csv":
        return None
    source.seek(0)
    head, _ = table_archive._header(source.read(65536), delimiter="\t")
    source.seek(0)
    if CHILD not in head or not PARENTS.intersection(head):
        return None
    if source.seek(0, os.SEEK_END) > 65536:
        source.seek(0)
        return None
    raw = table_import._bytes(source)
    try:
        rows = grid_from_bytes(raw)
    except (ValueError, csv.Error, feedback_import.FeedbackImportError, table_import.TableImportError):
        return None
    header = [v.strip() for v in rows[0]]
    if CHILD not in header:
        return None
    choice = choice or f"C{header.index(CHILD) + 1}"
    selected = next((verification(rows, n, choice) for n in range(2, len(rows) + 1)
                     if _id(rows[n - 1][header.index(CHILD)])), None)
    if selected is None:
        return None
    parent, child = selected["parent"], selected["child"]
    seq = header.index("子账户序号") + 1 if "子账户序号" in header else None
    part = table_archive._auxiliary(raw, "table.csv", header, table_import._csv_text(raw)[1], "subaccount",
                                    delimiter="\t", checked_rows=rows[1:])
    part["documents"][0].update(columns=table_import._columns(header, PROFILE), header_rows=[1], source_rows=len(rows))
    occurrences = {}
    for row in rows[1:]:
        occurrences.setdefault(row[child - 1], set()).add(row[parent - 1])
    opening_numbers = {row[parent-1] for row in rows[1:] if _id(row[parent-1])}
    safe_parent_column = all(not row[parent-1].strip() or _id(row[parent-1]) for row in rows[1:])
    safe_child_column = all(not row[child-1].strip() or _id(row[child-1]) for row in rows[1:])
    for row, record in zip(rows[1:], part["records"], strict=True):
        n = record["source_row"]
        a,b = row[parent - 1],row[child - 1]
        both = _id(a) and _id(b)
        paired = both and a != b and len(occurrences[b]) == 1 and not selected["scope_issues"]
        details = record["details"]
        details[table_import.SUBACCOUNT_RELATION_DETAIL] = "reported_parent_child_pair" if paired else table_import.SUBACCOUNT_MATERIAL_ONLY
        details["subaccount_source_columns"] = f"{parent},{child}"
        position = f"R{n}C{parent} 与 R{n}C{child}"
        if paired:
            details["reason"] = position + " 的开户号与子账户号经本表全区核对，同一来源行配对；未认定现实或全局归属。"
        else:
            area = {}
            for r, c in selected["scope_issues"]:
                area.setdefault(c, []).append(r)
            qualifier = "、".join(f"C{c}（原行{','.join(map(str, ns))}）" for c,ns in area.items())
            if len(qualifier.encode("utf-8")) > 640:
                # A column spans at most 31 data rows. A lossless mask keeps
                # every witness within the signed journal's text-size limit.
                qualifier = "各列原行位图（十六进制，最低位为R2）：" + "、".join(
                    f"C{c}={sum(1 << (r-2) for r in ns):x}" for c,ns in area.items())
            # Exact string structure is a source fact. It does not resolve
            # a qualifying statement elsewhere on the same sheet.
            prefix = both and b.startswith(a) and b != a
            matches = sum(b.startswith(other) for other in opening_numbers) if prefix else 0
            support = (f"开户原串是子号前缀，全区有{matches}个开户原号匹配。"
                       if prefix else "")
            details["reason"] = position + (" 两栏在同一原行同时报告；" if both else " 原标识不全；") + support + (
                "来源层配对待核，以下原格的作用域未证：" + qualifier if qualifier else "来源层配对因缺位、同值或竞争待核")
        if not _id(b) and not (seq and _id(row[seq-1])):
            record.update(disposition="unresolved", reason_code="subaccount_child_unproved")
            details["financial_effect"] = "undetermined"
    fields = []
    if safe_parent_column:
        fields.append(("reported_opening_account_field",parent))
    if safe_child_column:
        fields.append(("reported_child_account",child))
    if seq and all(not row[seq-1].strip() or row[seq-1].isascii() and row[seq-1].isdigit() for row in rows[1:]):
        fields.append(("reported_child_sequence",seq))
    part["mapping_evidence"]=[{"member_path":"table.csv","header_row":1,"field":f,
                 "column":header[i-1],"column_index":i,"candidate_count":1,"basis":"verified_subaccount_source_column"} for f,i in fields]
    part.update(profile=PROFILE,sheet="")
    table_archive.table_cancellations.refresh_stats(part)
    return part


class DesktopSubaccountScope:
    approval_key = "subaccount"
    permitted_columns = range(1,17)
    def __init__(self, approval, directory, endpoints):
        from .import_source_direction_review import DesktopOfficialDirectionScope
        # Reuse the same bounded owner contract and official host, under a separate action key.
        self._grant = DesktopOfficialDirectionScope(approval, directory, endpoints, permitted_columns=self.permitted_columns)
        if approval.get("mode", "two_plus_one") != "two_plus_one":
            raise ValueError("Two independent decisions required")
        self._provider = official_provider(approval, directory, endpoints)
        self._marker = directory / (self.approval_key + "-" + sha256(models._json(
            [approval["case_id"], approval["ready_once"], approval["source_sha256"],approval["source_row"]]).encode()).hexdigest() + ".used")

    def check(self, binding, rows):
        if not self._grant.applies((binding,rows[0],dict(enumerate(rows[1:],2)))):
            raise ServiceError(403,"subaccount_scope_mismatch","原行不属于本次受信范围")
        if any(len(row) > len(rows[0]) for row in rows):
            raise ServiceError(403,"subaccount_scope_mismatch","原格超出本次受信列范围")

    def consume(self):
        try:
            fd=os.open(self._marker,os.O_WRONLY | os.O_CREAT | os.O_EXCL,0o600)
        except FileExistsError:
            raise ServiceError(409,"subaccount_scope_used","本修订已使用本次原值核对") from None
        os.close(fd)

    def observe(self, binding, rows, fresh):
        return self.observe_choice(binding, rows, fresh, packet, "child_column", verification)

    def observe_choice(self, binding, rows, fresh, make_packet, field, validate, witness=None):
        self.check(binding,rows)
        self.consume()
        material, questions = make_packet(rows, binding["source_row"])
        provider=self._provider()
        answers=[]
        def supported(code):
            _, current=fresh()
            return code is not None and code != "DEFER" and bool(validate(current,binding["source_row"],code))
        for tag in models._FIRST:
            fresh()
            try:
                reply=provider._native(tag,material,questions)
                parsed,issue=_checked_reply(reply,questions)
            except models.ProviderError:
                parsed,issue=None,"provider_error"
            code=parsed[field] if parsed else None
            answers.append({"model":tag,"choice":code,"stage":issue or "valid","supported":supported(code)})
        review=None
        if (all(a["choice"] for a in answers) and answers[0]["choice"]!=answers[1]["choice"]
                and any(a["supported"] for a in answers) and all(a["supported"] or a["choice"]=="DEFER" for a in answers)):
            def read(key):
                _, source=fresh()
                if witness is not None:
                    return witness(binding, source, key)
                return {"范围":binding,"列页":key,"表头":[f"C{i}｜{v}" for i,v in enumerate(source[0],1)],
                        "原行":{f'R{binding["source_row"]}':{f"C{i}":["text",v] for i,v in
                                 enumerate(source[binding["source_row"]-1],1)}}}
            prompt=material+"\n两份首答及原件核证="+models._json(answers)+"\n只返回一个JSON对象。字段与可选值="+models._json(questions)
            try:
                reply=provider.review_counterparty(prompt,{"P1":[1,len(rows[0])]},read,fresh,binding)
                parsed,issue=_checked_reply(reply,questions)
            except models.ProviderError:
                parsed,issue=None,"provider_error"
            code=parsed[field] if parsed else None
            review={"choice":code,"stage":issue or "valid","supported":supported(code),"official":provider.official_review_receipt}
        return answers,review


def run(case_id, import_id, body, scope):
    binding, rows = read_original(case_id, import_id, body)
    def fresh():
        current = read_original(case_id, import_id, body)
        if current != (binding, rows):
            raise ServiceError(409,"subaccount_scope_changed","来源修订已变更")
        return current

    answers,review=[],None
    if body.observe:
        if scope is None:
            raise ServiceError(403,"subaccount_scope_required","未授权原值比较")
        answers,review=scope.observe(binding,rows,fresh)
    code = body.proposal
    basis = "selected"
    if answers:
        code = None
        if all(a["supported"] for a in answers) and answers[0]["choice"]==answers[1]["choice"]:
            code=answers[0]["choice"];basis="verified_firsts"
        elif review and review["supported"]:
            code=review["choice"];basis="verified_review"
    _,current=fresh()
    rule=next((f"C{c}" for c in range(1,len(current[0])+1)
               if verification(current,body.source_row,f"C{c}")), None)
    if code is None:
        code=rule
        basis="rule" if rule else "pending"
    proof=verification(current,body.source_row,code)
    result={"source_sha256":binding["sha256"],"source_row":body.source_row,"revision":body.revision,
            "proposals":answers,"review":review,"first_calls":len(answers),"review_calls":int(review is not None),
            "selected":code,"source_verified":proof is not None,"ordinary_rule_choice":rule,"basis":basis,
            "scope_issues":[] if proof is None else proof["scope_issues"],"prepared":None}
    if body.prepare and proof:
        from app.api.models import RepreviewRequest
        with db.transaction():
            fresh()
            result["prepared"]=imports._repreview(case_id,import_id,RepreviewRequest(
                mode="B",mapping={},ready_revision=body.revision),"v1",subaccount_choice=code)
    return result
