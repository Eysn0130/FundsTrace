"""Check one proposed column against its entire original region.

A balance chain cannot establish its first movement. For a direction flag
we additionally require an explicit pre-book balance on *every* posting.
Even a proved column stays a suggestion until independently measured.
"""
from hashlib import sha256
import json
import re
from decimal import localcontext
from typing import NamedTuple
import unicodedata

from ... import (balance_chain, db, import_validation, source_column_use, table_amount_sign,
                 table_contracts, table_import, table_status)
from ..cases import ServiceError
from . import evidence_import, import_agreement, import_columns


# Recorded with each proof; a change of what counts as proof changes it.
PROOF_VERSION = "import-proofs-v3"
DIRECTION_CONFLICT = "direction_balance_conflict"
AUTO, CONFIRM = "auto", "confirm_required"
NONE = "none"
KINDS = frozenset({"balance_sign_agreement", "balance_group_chain", NONE})
# Whole-column proofs that admit a model column use without the user
# (`model_verified`). An allow-list: a proof kind not named here, including the
# direction kinds above, leaves the choice a suggestion. Empty until a field's
# whole-column proof and its held-out measurement are in.
WHOLE_COLUMN_KINDS: frozenset = frozenset()
REASONS = frozenset({"not_provable_field", "proof_not_available", DIRECTION_CONFLICT})
_PROVABLE = frozenset({"direction", "self_account"})
_BINDING = frozenset({"import_id", "revision", "member_path", "header_row", "readings"})


class Stale(Exception):
    """The binding no longer names the current preview of its import."""


class Unreadable(Exception):
    """The original the binding names cannot be read."""


class Proof(NamedTuple):
    """`kind` is one of KINDS; `admission` is AUTO only with a kind other than `none`.

    `reason` is a code of REASONS for `none`, else None. `counts` holds named
    non-negative row and group counts, never a cell's content.
    """
    kind: str
    admission: str
    reason: str | None
    counts: dict
    version: str


# Exclude other-party and generic transaction flags, numeric codes, signed
# or split amounts, credit-card layouts, extra units and competing columns.
_OWN_FLAG = re.compile(r"(?:本账|本方|本账户)(借贷|收支|收付)(?:方向|标记|标志|标识)")
_WORDS = {"借贷": {"借", "贷", "借方", "贷方", "借记", "贷记"},
          "收支": {"收", "支", "收入", "支出", "入账", "出账"},
          "收付": {"收", "付", "收款", "付款"}}
_REQUIRED = {"trade_time", "self_account", "currency", "amount", "balance_before", "balance"}


def direction_heading(heading):
    return _OWN_FLAG.fullmatch(heading.strip()) is not None


# Exclude other scopes, party labels, aggregate or status text and amounts,
# including those written without digits. An unqualified short name or a
# channel is not enough evidence of a payment purpose.
_OTHER_ROLE = re.compile(
    r"[上前下后另每各]一?[笔次]|原交易|原转账|历史|累计|汇总|合计|小计|预计|计划|查询|账户|帐户|户名|"
    r"姓名|名称|公司|集团|企业|银行$|支行|收款人|付款人|对方|账号|帐号|卡号|编号|编码|代码|身份证|"
    r"币种|币别|金额|余额|方向|借贷|标志|状态|成功|失败|冻结|止付|预授权|"
    r"未|否|待|不|拒|撤|作废|取消|异常|失效|超时|退回|处理中|审核|受理|挂起|中止|中断|完成|进行中|支付中|已支付|"
    r"[零〇一二三四五六七八九十百千万亿壹贰叁肆伍陆柒捌玖拾佰仟][元圆角分]")
_DESCRIPTION = re.compile(r"支付|交纳|缴|代[发扣收付]|报销|转[账帐存贷]|汇款|划[转拨]|结[算息]|工资|薪资|"
                          r"购|租|补贴|股息|分红|[费款]$|保证金$|公积金$|押金$|还[本贷息]|[存贷]息|放贷|清算|"
                          r"转(?:个人|客户|单位|对公|对私|本行|他行|同城|跨行|内部)[账帐]|"
                          r"现金(?:存入|支取|提取)|(?:柜面|跨行|自助|本行|他行|定期|活期)(?:存取|支取|存入|取现|存现)")
_NUMBERED_ROLE = re.compile(
    r"(?:交易|办理|受理|操作|登记|发起|记账|经办|营业|所属|开户|支付|业务|分支)*"
    r"(?:机构|柜员|网点|行员|终端|交易|业务)(?:编号|号码|号|编码|代码|代号|码|标识)")
def _metadata(heading, cells):
    """An unassigned typed identifier/date is not a competing text column."""
    name = table_import._norm(heading)
    # A qualified transaction code can accompany a narrative. It must
    # be a fixed-width numeric code throughout, with no free-text slot.
    if (re.fullmatch(r"[一-鿿]{1,4}交易码", name)
            and not re.search(r"唯一|流水|凭证|发号|参考|订单", name)
            and not re.search(r"摘要|备注|说明|附言|用途|事由|描述", name)):
        return (all(isinstance(value, str) and re.fullmatch(r"[0-9]{1,12}", value) for value in cells)
                and len({len(value) for value in cells}) == 1)
    if _NUMBERED_ROLE.fullmatch(name):
        return all(isinstance(value, str) and re.fullmatch(
            r"[0-9]+", unicodedata.normalize("NFKC", value).strip()) for value in cells)
    return False


def _purpose(text):
    from ... import mirror_pairs
    from . import import_queue
    if not isinstance(text, str):
        return False
    value = unicodedata.normalize("NFKC", text).strip()
    action = table_status.action(value)
    return not value or bool(re.fullmatch(r"[一-鿿]{2,}", value)
                             and not mirror_pairs._coded(value) and not _OTHER_ROLE.search(value)
                             and not table_amount_sign.flag_word(value)
                             and not any(value in pair for pair in import_queue._DIRECTION_MARKERS)
                             and not table_amount_sign.reversal(value) and not table_amount_sign.refund(value)
                             and action not in {"hold", "unclear"}
                             and (action == "payment" or table_amount_sign.action(value) or _DESCRIPTION.search(value)))


def _independent_serials(region, pair):
    """Both own serials must be exclusive across the entire original, held rows included."""
    from .. import import_posting_overlap as overlap
    headers = tuple(table_import._norm(name) for name in region.headings.values())
    if tuple(region.headings) != tuple(range(1, len(headers) + 1)):
        return False
    issued = [i for i, heading in enumerate(headers) if overlap._issued(heading)]
    if len(issued) != 1:
        return False
    [ref] = issued
    if (headers[ref] not in {"交易流水号", "银行交易流水号"} or region.decided.get(ref + 1) != "trade_no"
            or any(i != ref and re.search(r"唯一|凭证|流水|订单|指令|参考号|父号", h) for i, h in enumerate(headers))
            or list(region.decided.values()).count("trade_no") != 1):
        return False
    original = [headers, *zip(*region.cells.values())]
    citations = overlap._RegionCitations(original, 2, len(original), {ref})
    for row in pair:
        # This admission is restricted to row 1 headings and contiguous
        # physical records. summary_facts checks both indexes on every row.
        physical = region.rows[row["_source_row"] - 1]
        values, serial = original[physical - 1], row["trade_no"]
        if (values[ref].strip() != serial or overlap.trade_role(serial, {}, headers[ref]) != overlap.OWN
                or citations.cells[serial] != 1
                or citations.status(physical, values, ref, [(ref, serial)]) != "exclusive"):
            return False
        # A reformatted spelling on a different row or in a second field
        # also prevents using the serial as an exclusive identifier.
        for n in region.rows:
            for index, value in enumerate(original[n - 1]):
                if n == physical and index == ref:
                    continue
                if (serial.casefold() in unicodedata.normalize("NFKC", value).casefold()
                        or overlap._usable_reference(value) and overlap.number_relation(serial, value) != "distinct"):
                    return False
    return True


def summary_separation(case_id, rows, *, region=None, column=None):
    """None for competition, an empty digest for no tie, or one independently proved pair.

    The first two checks read the original and the last one reproduces the
    authorized fingerprint in the write transaction. A mirror comparison
    can meet across dates, clock bases and account aliases. Exclude the
    whole same-amount, same-currency window without inferring an alias.
    """
    from ... import counterparty, mirror_pairs
    from .. import import_posting_overlap as overlap
    if not rows:
        return None
    windows, keys, owners = set(), set(), {}
    tied = None
    for row in rows:
        money = row["amount"], row["currency"]
        windows.add((row["trade_time"].date(), *money))
        owner = row.get("self_account")
        if owners.setdefault(money, owner) != owner:
            return None
        key = overlap._key(row)
        if key in keys:
            if tied is not None:
                return None
            tied = key
        keys.add(key)
    if db.q_raw("""select 1 from flows v semi join (
            select unnest(?::date[]) stamp, unnest(?::decimal(38,2)[]) amt, unnest(?::varchar[]) cur
        ) w on v.amount=w.amt and v.currency=w.cur and abs(date_diff('day',v.trade_time,w.stamp))<=?
        where v.case_id=? limit 1""", [*map(list, zip(*windows)), mirror_pairs.PENDING_DAYS.days, int(case_id)]):
        return None
    if tied is None:
        return ""
    pair = [r for r in rows if overlap._key(r) == tied]
    left, right = pair
    payer, payee = left["payer_account"], left["payee_account"]
    # The two independently issued serials belong to the known owner.
    # A missing other end stays absent, including after the second parse.
    owner = left.get("self_account")
    if (not counterparty.given(owner) or owner not in (payer, payee) or payer == payee
            or any(not mirror_pairs._plain_serial(r) or not overlap._usable_reference(r["trade_no"]) for r in pair)
            or overlap.number_relation(left["trade_no"], right["trade_no"]) != "distinct"
            or region is not None and not _independent_serials(region, pair)):
        return None
    texts = [region.cells[column][r["_source_row"] - 1] if region is not None else r["summary"] for r in pair]
    if not texts[0].strip() or texts[0] != texts[1]:
        return None
    digest = sha256()
    for row in pair:
        digest.update(import_validation._hash([row["_source_row"], row["_record_key"]]))
        for part in import_validation._facts({**row, "summary": texts[0].strip()}):
            digest.update(part)
    return digest.hexdigest()


def _precision_cell(plan, region, index, amounts):
    """Only the original posting amount may explain the precision issue.

    Do not infer a unit from another row or round any value. Competing
    amounts, ambiguous scales and per-row unit declarations stay manual.
    """
    if any(role in {"amount_unit", "income_amt_unit", "expense_amt_unit"} for role in region.decided.values()):
        return False
    written = [item for item in amounts if region.cells[item["column_index"]][index].strip()]
    if len(written) != 1:
        return False
    item = written[0]
    number = item["column_index"]
    _, factor, unit = table_import._header_parts(region.headings[number], plan["profile"])
    return (factor is not None and unit == item["unit"] and str(factor) == item["unit_factor"]
            and table_import._money(region.cells[number][index], {"factor": factor}) == (None, "amount_precision"))


def summary_facts(plan, region=None, column=None):
    """Bind every physical row and its exact financial and identity facts.

    Before adoption only the original summary cell is substituted. Repreview
    and commit must reproduce precisely that result through the real parser.
    """
    rows, records = plan["rows"], plan["records"]
    if not rows or not records or (region is not None and len(records) != len(region.rows)):
        return None
    contract = records[0]["details"].get("contract_sha256")
    if plan["profile"] in table_import.CONTRACT_PROFILES and not re.fullmatch(r"[0-9a-f]{64}", contract or ""):
        return None
    evidence = [item for item in plan["mapping_evidence"] if item["field"] != "summary"]
    amounts = [item for item in evidence if item["field"] in {"amount", "income_amt", "expense_amt"}]
    mapping = {key: value for key, value in plan["mapping"].items() if key != "summary"}
    digest = sha256(json.dumps([plan["profile"], plan["mode"], mapping, evidence],
                               sort_keys=True, separators=(",", ":")).encode())
    # Ledger records include held rows. Financial rows reference record_no,
    # not the physical row and not their index in the accepted subset.
    accepted = iter(rows)
    for i, record in enumerate(records):
        if (record["record_no"] != i + 1 or record["source_row"] != i + 2
                or record["details"].get("contract_sha256") != contract):
            return None
        if record["disposition"] == "unresolved":
            details = dict(record["details"])
            # With only a signed amount, refusing its precision also
            # leaves its sign undecided. Never infer either from a summary.
            issues = details.get("validation_issues")
            sign_unread = (issues == "amount_precision,missing_amount,missing_direction"
                           and "direction" not in mapping and [a["field"] for a in amounts] == ["amount"])
            if (record["reason_code"] != "amount_precision" or details.get("financial_effect") != "undetermined"
                    or (not sign_unread and issues not in ("amount_precision", "amount_precision,missing_amount"))
                    or region is not None and (record["source_row"] in region.accepted_rows
                                               or not _precision_cell(plan, region, i, amounts))):
                return None
            # The table contract includes every assigned column. Adding a
            # summary changes its digest, never a held row's own evidence.
            details.pop("contract_sha256", None)
            digest.update(import_validation._hash([{**record, "details": dict(sorted(details.items()))}]))
            continue
        row = next(accepted, None)
        if (record["disposition"] != "accepted" or row is None or row["_source_row"] != record["record_no"]
                or row["_record_key"] != record["record_key"]):
            return None
        if region is not None:
            if row.get("summary") or record["source_row"] not in region.accepted_rows:
                return None
            row = {**row, "summary": region.cells[column][i].strip()}
        digest.update(import_validation._hash([record["record_key"], record["member_path"], record["source_row"],
                                               record["record_no"], record["disposition"], record["reason_code"]]))
        for part in import_validation._facts(row):
            digest.update(part)
    return digest.hexdigest() if next(accepted, None) is None else None


def summary(case_id, import_id, scope, column, material):
    """Check the current column question against one complete, unedited text ledger."""
    from ... import mirror_pairs
    from .. import import_column_decision, import_column_values, imports
    from . import import_queue

    current = import_queue._current(case_id, import_id, scope["preview_revision"])
    if not current or type(column) is not int or type(scope.get("region_last_row")) is not int:
        return None
    session, manifest = current
    request = json.loads(session["request_json"] or "{}")
    members = manifest.get("layout_members", ())
    if (session["sha256"] != scope.get("source_sha256") or session["mode"] != "B"
            or session["suffix"] not in {".csv", ".tsv", ".txt"} or not imports.plain_upload_shape(session, request)
            or request.get("_table_overrides") or request.get(import_column_decision.KEY)
            or request.get(imports.REREAD_REPLACES_KEY) or request.get(imports._CONFIRMED_LAYOUT)
            or request.get("reference_policy") or source_column_use.CHOICES in request
            or request.get(imports.READINGS_KEY) != imports._current_readings()
            or not manifest.get("all_regions_sampled") or len(members) != 1
            or members[0]["scope"]["header_rows"] != [1] or members[0]["document"].get("tier_parent_rows")
            or type(scope.get("header_row")) is not int or scope["header_row"] != 1
            or members[0]["scope"]["member_path"] != scope.get("member_path")
            or members[0]["scope"]["source_rows"] != scope["region_last_row"]):
        return None
    region = import_queue._whole_region(case_id, import_id, scope)
    if (not region or region.outside or not region.rows or region.rows != tuple(range(2, scope["region_last_row"] + 1))
            or not region.accepted_rows or column in region.decided
            or any(not _metadata(region.headings[n], region.cells[n])
                   for n in region.headings.keys() - {*region.decided, column})
            or table_import._MODEL_COVERS["summary"].intersection(region.decided.values())
            or not table_import.summary_heading(region.headings.get(column, ""))):
        return None
    profile = imports._table_profile(session)
    if [n for n, h in region.headings.items() if "summary" in table_import._model_confirm_headings(h, profile)] != [column]:
        return None
    texts = region.cells[column]
    if (not all(_purpose(text) for text in texts) or not any(text.strip() for text in texts[:3])
            or any(mirror_pairs._coded(text) or re.search(r"订单|指令|流水号|凭证|期次|分期|序号|编号|批次", text)
                   for text in texts)
            or not any(text.strip() and row in region.accepted_rows for row, text in zip(region.rows, texts))
            or any(value is None for cells in region.cells.values() for value in cells)
            or any(text.strip() and any(table_import._norm(text) == table_import._norm(cells[i])
                                        for n, cells in region.cells.items() if n != column)
                   for i, text in enumerate(texts))):
        return None
    sample = list(region.rows[:3])
    columns = [import_columns.Column(n, label, region.cells[n][:3], region.decided.get(n))
               for n, label in region.headings.items()]
    asked = import_queue._question(column, columns, ("summary",), 1, sample)
    if (isinstance(asked, str) or asked.counts["columns_omitted"]
            or asked.sha256 != material.get("material_sha256")
            or material.get("material_counts") != {**asked.counts, "sampled_rows": sample}
            or material.get("heading_sha256") != import_queue._heading_digest(region.headings[column])
            or material.get("header_sha256") != import_queue._header_digest(region.headings)):
        return None
    # This also verifies the retained bytes on a region cache hit.
    parsed = import_column_values._plan(session, request, profile)
    try:
        plan = parsed[0].attrs["table_plan"]
        if any(item["candidate_count"] != 1 for item in plan["mapping_evidence"]):
            return None
        facts = summary_facts(plan, region, column)
        separation = summary_separation(case_id, plan["rows"], region=region, column=column) if facts else None
    finally:
        imports._close_staging(parsed)
    if separation is None or not import_queue._current(case_id, import_id, scope["preview_revision"]):
        return None
    return {"kind": import_agreement.SUMMARY_KIND, "version": import_agreement.SUMMARY_VERSION,
            "counts": {"rows": len(texts), "written": sum(bool(text.strip()) for text in texts),
                       "accepted": len(region.accepted_rows), "amount_precision": len(texts) - len(region.accepted_rows)},
            "facts_sha256": facts, **({"separation_sha256": separation} if separation else {})}


def _movement(region, roles, column, flag, index):
    money = []
    for role in ("amount", "balance_before", "balance"):
        text = region.cells[roles[role]][index]
        if not re.fullmatch(r"[0-9]+(?:\.[0-9]{1,2})?", text or ""):
            return None
        value, error = table_import._money(text, {"factor": 1})
        if error or value is None:
            return None
        money.append(value)
    amount, before, after = money
    marker = table_import._enum(region.cells[column][index])
    if not amount or marker not in _WORDS[flag[1]]:
        return None
    step = "up" if marker in table_import._IN else "down" if marker in table_import._OUT else None
    if not step:
        return None
    with localcontext() as context:
        context.prec = 50
        movement = after - before
    if movement == (amount.copy_negate() if step == "up" else amount):
        return DIRECTION_CONFLICT
    if movement != (amount if step == "up" else amount.copy_negate()):
        return None
    return before, after, step


def _direction(region, column, last):
    flag = _OWN_FLAG.fullmatch(region.headings.get(column, "").strip())
    roles = {field: index for index, field in region.decided.items()}
    if (not flag or column in region.decided or region.outside
            or set(region.headings) != {*region.decided, column} or len(roles) != len(region.decided)
            or not _REQUIRED <= roles.keys() <= _REQUIRED | {"counter_account"}
            or region.headings[roles["balance_before"]] not in table_contracts.BEFORE_HEADERS
            or not balance_chain.eligible_heading(region.headings[roles["balance"]])
            or not region.headings[roles["balance"]].isalpha()
            or region.headings[roles["amount"]] not in {"金额", "交易金额"}
            or region.headings[roles["trade_time"]] != "交易时间"
            or region.headings[roles["self_account"]] not in {"本方账号", "交易账号", "账号"}):
        return None
    rows = region.rows
    # A single signed contradiction is decisive even on a one-way
    # statement or when a different row makes a positive proof impossible.
    movements = [_movement(region, roles, column, flag, i) for i in range(len(rows))]
    if DIRECTION_CONFLICT in movements:
        return DIRECTION_CONFLICT
    if (None in movements or len(rows) < 3 or len(rows) != last - region.header_row
            or any(row != i for i, row in enumerate(rows, region.header_row + 1))
            or region.chain or region.segments != 1 or region.doubted or region.timed != len(rows) - 1
            or not region.steps or set(region.steps.values()) != {"up", "down"}):
        return None
    owner = set(region.cells[roles["self_account"]])
    currency = set(region.cells[roles["currency"]])
    if (len(owner) != 1 or not (account := next(iter(owner))) or not account.isascii()
            or not account.isdecimal() or not account.strip("0") or len(currency) != 1
            or not currency <= table_import._ISO_CURRENCIES):
        return None
    # Use exact whole-second wall clocks only. Midnight may be a date
    # without a time. Ties and mixed clock bases give no order evidence.
    clocks = region.cells[roles["trade_time"]]
    if any(not re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2} [0-9]{2}:[0-9]{2}:[0-9]{2}", stamp or "")
           or stamp.endswith("00:00:00") or table_import._time(stamp) is None for stamp in clocks):
        return None
    order = range(len(rows)) if clocks[0] < clocks[-1] else reversed(range(len(rows)))
    previous = prior_time = None
    credits = 0
    for i in order:
        if prior_time is not None and clocks[i] <= prior_time:
            return None
        before, after, step = movements[i]
        if (previous is not None and (before != previous or region.steps.get(rows[i]) != step)
                or previous is None and rows[i] in region.steps):
            return None
        credits += step == "up"
        previous, prior_time = after, clocks[i]
    return {"rows": len(rows), "segments": 1, "linked_rows": len(rows) - 1,
            "credits": credits, "debits": len(rows) - credits}


def prove(case_id, binding, field, column):
    """Check the active preview, original bytes, parser readings and physical region."""
    from .. import import_column_decision, import_ready_evidence, imports

    if field not in import_columns.FIELDS:
        raise ValueError("no column proof for this field")
    if type(case_id) is not int or type(column) is not int or column < 1 or not isinstance(binding, dict) \
            or not _BINDING <= binding.keys():
        raise ValueError("a column proof needs a case, a bound table region and a physical column")
    reason = "proof_not_available" if field in _PROVABLE else "not_provable_field"
    pending = Proof(NONE, CONFIRM, reason, {}, PROOF_VERSION)
    if (field != "direction" or type(binding.get("region_last_row")) is not int
            or type(binding["header_row"]) is not int or not binding.get("source_sha256")):
        return pending
    try:
        session = imports._session(case_id, binding["import_id"])
        manifest = import_ready_evidence.require_revision(session, binding["revision"])
        request = json.loads(session["request_json"])
        if (session["sha256"] != binding["source_sha256"]
                or binding["readings"] != (request.get(imports.READINGS_KEY) or {})):
            raise Stale()
        members = manifest.get("layout_members", ())
        if (session["mode"] != "B" or session["suffix"] not in {".csv", ".tsv", ".txt"}
                or request.get("_table_overrides") or request.get(import_column_decision.KEY)
                or len(members) != 1 or members[0]["scope"]["header_rows"] != [binding["header_row"]]
                or members[0]["scope"]["member_path"] != binding["member_path"]
                or members[0]["scope"]["source_rows"] != binding["region_last_row"]):
            return pending
        region = evidence_import._read({**binding, "case_id": case_id, "preview_revision": binding["revision"]})
        counts = _direction(region, column, binding["region_last_row"])
        if counts is None:
            return pending
        # Cached evidence is keyed by the registered digest. Check that the
        # original still has those bytes even when the read hit the cache.
        imports._source(session)
        import_ready_evidence.require_revision(imports._session(case_id, binding["import_id"]), binding["revision"])
    except ServiceError:
        raise Stale() from None
    except evidence_import.Unavailable as exc:
        if exc.args == ("stale",):
            raise Stale() from None
        raise Unreadable() from None
    if counts == DIRECTION_CONFLICT:
        return pending._replace(reason=DIRECTION_CONFLICT)
    return Proof("balance_sign_agreement", CONFIRM, None, counts, PROOF_VERSION)
