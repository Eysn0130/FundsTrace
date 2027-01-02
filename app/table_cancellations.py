"""Closed 32-column cancellation evidence for effective-funds analysis.

No source text, accounts, or transaction references are persisted here. This is
an analytical exclusion policy and does not assert bank settlement finality.
"""
from __future__ import annotations

from collections import defaultdict, deque
from contextlib import contextmanager
from decimal import Decimal, InvalidOperation, localcontext
import copy
import csv
import hashlib
import io
import json
import re

from . import direction_totals, table_import, table_quotes
from .money import cny_spelling
from .table_amount_sign import subaccount
from .feedback_cancellations import cancellation_text

POLICY = "table-paired-cancellation-v1"
# The reading of a reference cell. v2: a placeholder transaction number ("-",
# "N/A", 无 ...) states no reference (import_posting_overlap.is_placeholder, the
# number reading's own test, also table_import._reference_field's), so it never
# pairs a cancellation. Observations a
# source without its original froze under v1 keep the digest of the cell as written.
REFERENCE_READING = "cancellation-reference-v2"
# Directions the shared balance chain proved (table_amount_sign.RUNNING_BASIS,
# table_contracts.CHAIN_DIRECTION_BASIS), alone or for the row's like (PEER_BASIS).
# A ledger read by its balances as a whole (BOOK_BASIS) is no such row: every
# row of it is written, only the other way round, and pairs as written ones do.
_CHAIN_BASES = frozenset(("source_running_balance", "balance_chain", "source_flagged_negative_balance_chain"))
MOVEMENTS = frozenset({"positive", "negative", "zero", "unknown", "non_transaction", "header"})
STATUSES = frozenset({"code_success", "text_success", "other"})
ACTIONS = frozenset({"affirmative", "none", "conflict"})
QUALITIES = frozenset({"accepted", "negative_only", "valid_zero", "other"})
DIRECTIONS = frozenset({"in", "out", ""})
ACCOUNT_COLUMNS = frozenset({"交易账号", "交易卡号"})
ROLES = frozenset({"original", "cancellation"})
OBSERVATION_FIELDS = frozenset({"cancellation_policy", "cancellation_scope_sha256", "cancellation_time",
                                "cancellation_reference_sha256", "cancellation_movement"})
HASH_FIELDS = frozenset({"cancellation_own_account_sha256", "cancellation_own_name_sha256",
                        "cancellation_own_identity_sha256", "cancellation_counter_account_sha256",
                        "cancellation_counter_identity_sha256", "cancellation_merchant_sha256"})
CRITICAL_FIELDS = HASH_FIELDS | frozenset({"cancellation_amount", "cancellation_balance", "cancellation_direction",
    "cancellation_currency", "cancellation_account_column", "cancellation_status", "cancellation_action", "cancellation_quality"})
PAIR_FIELDS = frozenset({"cancellation_role", "paired_record_no", "cancellation_witness_record_no"})
DETAILS_FIELDS = OBSERVATION_FIELDS | CRITICAL_FIELDS | PAIR_FIELDS
REASONS = {
    "matched_cancellation": "来源成对冲正或撤销通过闭合验证，两条来源记录的资金效果不计入分析",
    "cancellation_structure": "来源成员结构不满足成对冲正验证条件，负数保留待核",
    "cancellation_missing_reference": "缺少实际交易流水号，不能以凭证号证明成对冲正",
    "cancellation_reference_not_unique": "实际交易流水号在同一本方币种范围内不恰好出现两次",
    "cancellation_action_unproven": "冲正或撤销动作未明确完成，或存在退款及失败状态冲突",
    "cancellation_status_unproven": "负数记录未使用已适配的成功状态代码",
    "cancellation_missing_scope": "缺少明确本方标识或来源币种，不能确定冲正范围",
    "cancellation_original_invalid": "对应正数记录未通过原有完整资金校验",
    "cancellation_time_ambiguous": "成对记录与余额见证的来源时间不唯一相邻",
    "cancellation_unlocated_record": "同一范围存在无法定位时间的资金记录",
    "cancellation_missing_balance": "成对记录或前序见证缺少可精确解释的余额",
    "cancellation_amount_mismatch": "成对有符号金额不能精确抵消",
    "cancellation_direction_mismatch": "成对来源收付方向不一致",
    "cancellation_identity_conflict": "成对记录的非空身份或对手商户标识存在冲突",
    "cancellation_witness_untrusted": "前序余额见证不是已验证资金记录、有效零金额或已证实冲回",
    "cancellation_balance_mismatch": "两步余额变化与成对金额不能精确闭合",
    "cancellation_validation_failed": "负数记录除金额符号外仍有其他资金校验问题",
    "cancellation_historical_conflict": "历史同来源资金事实与当前成对证据不一致，保留待核",
}
REASON_CODES = frozenset(REASONS)
_HEX = re.compile(r"[0-9a-f]{64}\Z")
_CONFLICT = re.compile(r"退款|退货|退税|失败|待定|待确认|处理中|未完成|不成功|无法办理|未知状态|状态未知")
_MONEY = re.compile(r"-?(?:0|[1-9]\d*)\.\d{2}\Z")


def hash_value(value):
    return hashlib.sha256(value.encode("utf-8")).hexdigest() if value else ""


def reference_digest(value):
    """The digest of a stated transaction number; none for a blank or a placeholder."""
    from .services.import_posting_overlap import is_placeholder
    return "" if is_placeholder(value) else hash_value(value)


def scope_digest(account_column, account_hash, currency):
    return hashlib.sha256(json.dumps([POLICY, account_column, account_hash, currency],
                                    ensure_ascii=False, separators=(",", ":")).encode()).hexdigest()


def _action(source):
    if any(_CONFLICT.search(source[column]) for column in ("摘要说明", "备注", "交易类型")):
        return "conflict"
    return "affirmative" if cancellation_text(source) else "none"


def _status(value):
    value = table_import._enum(value)
    return "code_success" if value in {"1", "01"} else (
        "text_success" if value in {"成功", "交易成功", "success", "succeeded"} else "other")


def _observation(record, source, *, fractional_feedback=False):
    money = {"factor": Decimal(1)}
    amount, _ = table_import._money(source["交易金额"], money)
    balance, _ = table_import._money(source["交易余额"], money)
    if fractional_feedback:
        from . import feedback_import
        time = feedback_import._time(source["交易时间"], fractional=True)
    else:
        time = table_import._time(source["交易时间"])
    direction = table_import._enum(source["收付标志"])
    direction = "in" if direction in table_import._IN else "out" if direction in table_import._OUT else ""
    currency_raw = source["交易币种"]
    currency = table_import._CURRENCY.get(currency_raw, currency_raw.upper()) if currency_raw else ""
    column = "交易账号" if source["交易账号"] else "交易卡号"
    account = source[column]
    # CNH, 156, 本币 ... and a blank cell are CNY for the import, so for its
    # reversal pairing too (F9; review of 6a27b30, medium 3). A blank cell
    # changes the pairing only on a row naming its account.
    if (currency not in table_import._ISO_CURRENCIES and (cny_spelling(currency_raw) if currency_raw else account)
            and table_import._read_spelling(2)):
        currency = "CNY"
    if currency not in table_import._ISO_CURRENCIES:
        currency = ""
    account_hash = hash_value(account)
    scope = scope_digest(column, account_hash, currency) if account and currency else ""
    # A row the balance chain settled (its source wrote no direction, or more
    # than cents; at import or in the amount-sign reading) is no verified fund
    # record here: never an original or witness.
    # A negative the amount-sign reading booked is no strict-pairing original.
    quality = ("other" if record["details"].get("balance_chain_basis") or record["details"].get(
                   "direction_basis") in _CHAIN_BASES else
               "accepted" if record["disposition"] == "accepted" and amount is not None and amount > 0 else
               "other" if record["disposition"] == "accepted" else
               "valid_zero" if record["disposition"] == "non_monetary" and record["reason_code"] == "zero_amount"
               and not record["details"].get("zero_basis") else
               "negative_only" if record["disposition"] == "unresolved" and record["details"].get("validation_issues") == "negative_amount" else "other")
    if record["reason_code"] == "repeated_header":
        movement = "header"
    elif record["reason_code"] in {"blank_record", "feedback_only"}:
        movement = "non_transaction"
    else:
        movement = "unknown" if amount is None else "positive" if amount > 0 else "negative" if amount < 0 else "zero"
    notes = {"cancellation_policy": POLICY, "cancellation_scope_sha256": scope,
             "cancellation_time": time.isoformat(sep=" ", timespec="microseconds") if time else "",
             "cancellation_reference_sha256": reference_digest(source["交易流水号"]), "cancellation_movement": movement}
    critical = {"cancellation_amount": format(amount, ".2f") if amount is not None else "",
                "cancellation_balance": format(balance, ".2f") if balance is not None else "",
                "cancellation_direction": direction, "cancellation_currency": currency,
                "cancellation_account_column": column, "cancellation_status": _status(source["交易是否成功"]),
                "cancellation_action": _action(source), "cancellation_quality": quality,
                "cancellation_own_account_sha256": account_hash,
                "cancellation_own_name_sha256": hash_value(source.get("交易户名", "")),
                "cancellation_own_identity_sha256": hash_value(source.get("交易证件号码", "")),
                "cancellation_counter_account_sha256": hash_value(source["交易对手账卡号"]),
                "cancellation_counter_identity_sha256": hash_value(source["对手身份证号"]),
                "cancellation_merchant_sha256": hash_value(source.get("商户代码", ""))}
    return {"number": record["record_no"], "record": record, "notes": notes, "critical": critical,
            "amount": amount, "balance": balance, "scope": scope, "time": time,
            "reference": notes["cancellation_reference_sha256"], "movement": movement,
            "quality": quality, "direction": direction, "status": critical["cancellation_status"],
            "action": critical["cancellation_action"], "sub": subaccount(source["交易卡号"])}


def _indexes(observations):
    times, references, unlocated = defaultdict(lambda: defaultdict(list)), defaultdict(list), set()
    for observation in observations:
        scope = observation["scope"]
        if not scope:
            continue
        if observation["time"] is not None:
            times[scope][observation["time"]].append(observation)
        elif observation["movement"] in {"positive", "negative", "unknown"}:
            unlocated.add(scope)
        if observation["reference"]:
            references[scope, observation["reference"]].append(observation)
    prior = {}
    for scope, slots in times.items():
        previous = None
        for time in sorted(slots):
            current = slots[time]
            if len(current) == 1 and previous is not None and len(previous) == 1:
                prior[current[0]["number"]] = previous[0]
            previous = current
    return references, prior, unlocated


def _pair_failure(cancellation, references, prior, unlocated, proved):
    if not cancellation["scope"]:
        return "cancellation_missing_scope", None, None
    if cancellation["scope"] in unlocated:
        return "cancellation_unlocated_record", None, None
    if cancellation["quality"] != "negative_only":
        return "cancellation_validation_failed", None, None
    if cancellation["status"] != "code_success":
        return "cancellation_status_unproven", None, None
    if cancellation["action"] != "affirmative":
        return "cancellation_action_unproven", None, None
    if not cancellation["reference"]:
        return "cancellation_missing_reference", None, None
    matches = references[cancellation["scope"], cancellation["reference"]]
    if len(matches) != 2:
        return "cancellation_reference_not_unique", None, None
    original = next(item for item in matches if item is not cancellation)
    if (original["quality"] != "accepted" or original["amount"] is None or original["amount"] <= 0
            or original["status"] not in {"code_success", "text_success"}):
        # validate_evidence requires an accepted original's explicit success
        # status; a row counted from a blank status cell is not one.
        return "cancellation_original_invalid", None, None
    if original["action"] == "conflict":
        return "cancellation_action_unproven", None, None
    if original["amount"] != cancellation["amount"].copy_negate():
        return "cancellation_amount_mismatch", None, None
    if not original["direction"] or original["direction"] != cancellation["direction"]:
        return "cancellation_direction_mismatch", None, None
    for field in HASH_FIELDS - {"cancellation_own_account_sha256"}:
        left, right = original["critical"][field], cancellation["critical"][field]
        if left and right and left != right:
            return "cancellation_identity_conflict", None, None
    # Two subaccounts keep two balances. Only the source row tells them: stored facts were asked at the import.
    if original.get("sub") and cancellation.get("sub") and original["sub"] != cancellation["sub"]:
        return "cancellation_identity_conflict", None, None
    if prior.get(cancellation["number"]) is not original:
        return "cancellation_time_ambiguous", None, None
    witness = prior.get(original["number"])
    if witness is None:
        return "cancellation_time_ambiguous", None, None
    if any(item["balance"] is None for item in (original, cancellation, witness)):
        return "cancellation_missing_balance", None, None
    # The same facts the commit check (validate_evidence) requires of a witness.
    trusted = (witness["quality"] == "accepted" and witness["direction"] in {"in", "out"}
               and witness["amount"] is not None and witness["amount"] > 0
               or witness["quality"] == "valid_zero" and witness["amount"] == 0)
    if (not trusted or witness["status"] not in {"code_success", "text_success"}) and witness["number"] not in proved:
        return "cancellation_witness_untrusted", None, None
    with localcontext() as context:
        context.prec = 50
        effect = original["amount"] if original["direction"] == "in" else original["amount"].copy_negate()
        if (original["balance"] - witness["balance"] != effect
                or cancellation["balance"] - original["balance"] != effect.copy_negate()
                or cancellation["balance"] != witness["balance"]):
            return "cancellation_balance_mismatch", None, None
    return None, original, witness


class Statistics:
    """Accumulate finalized members before their complete payloads are staged."""
    def __init__(self):
        self.counts = dict.fromkeys(("accepted", "unresolved", "non_monetary", "non_transaction", "auxiliary", "cancelled"), 0)
        self.reasons, self.totals, self.examples = {}, {}, []
        self.directions = direction_totals.DirectionTotals()
        self.total = self.ok = 0

    def add(self, plan):
        for record in plan["records"]:
            self.counts[record["disposition"]] += 1
            self.reasons[record["reason_code"]] = self.reasons.get(record["reason_code"], 0) + 1
            if record["disposition"] == "unresolved" and len(self.examples) < 3:
                self.examples.append({"row": "来源记录", "source_row": record["record_no"], "reason": record["details"]["reason"]})
        with localcontext() as context:
            context.prec = 50
            for row in plan["rows"]:
                self.totals[row["currency"]] = self.totals.get(row["currency"], Decimal(0)) + row["amount"]
                self.directions.add(row, plan["records"])
        self.total += len(plan["records"])
        self.ok += len(plan["rows"])

    def result(self):
        return {"total": self.total, "ok": self.ok, "skipped": self.total - self.ok,
                "bad_examples": self.examples, **self.counts, "reason_counts": self.reasons,
                "currency_totals": {currency: format(amount, ".2f") for currency, amount in sorted(self.totals.items())},
                "currency_direction_totals": self.directions.result()}


def refresh_stats(plan):
    statistics = Statistics()
    statistics.add(plan)
    plan["stats"] = statistics.result()


def _validated_format(value):
    return (isinstance(value, dict) and set(value) == {"encoding", "delimiter"}
            and isinstance(value["encoding"], str) and value["encoding"] in {"utf-8-sig", "utf-16", "gb18030"}
            and isinstance(value["delimiter"], str) and value["delimiter"] in {",", "\t", ";", "|"})


@contextmanager
def _source_records(payload, csv_format, *, release_consumed):
    from .services import book_scope
    if books := book_scope.active:
        if hashlib.sha256(payload).hexdigest() != books.binding["member_sha256"]:
            raise table_import.TableImportError("冲正查证与当前来源范围不符")
        yield (books.rows.get(n) for n in range(1, books.last + 1))
        return
    if csv_format is None:
        # Old/direct callers without the parser's selected format keep the
        # existing full detection and validation path.
        raw = table_import._csv(payload, ".csv")[0]["rows"]
        def records():
            for index, cells in enumerate(raw):
                if release_consumed:
                    raw[index] = None
                yield cells
        try:
            yield records()
        finally:
            if release_consumed:
                raw.clear()
        return
    try:
        with io.TextIOWrapper(io.BytesIO(payload), encoding=csv_format["encoding"],
                              errors="strict", newline="") as stream:
            csv.field_size_limit(max(csv.field_size_limit(), table_import.MAX_FIELD))
            reader = csv.reader(table_quotes.original(stream, csv_format["delimiter"]), delimiter=csv_format["delimiter"], strict=True)
            def records():
                for number, cells in enumerate(reader, start=1):
                    table_import._check_row(cells, number)
                    yield cells
            yield records()
    except UnicodeError:
        raise table_import.TableImportError("CSV编码无法安全识别") from None
    except csv.Error:
        raise table_import.TableImportError("CSV引号或记录结构损坏，文件未接纳") from None


def apply(plan, payload, *, allow_feedback28=False, csv_format=None, reading=False):
    """Apply only after the existing reference-aware parser validated the CSV. ``reading``: the amount-sign reading
    has read it too. A negative row that names no reversal is none (2026-12-24): it keeps that reading's finding."""
    plan.update(cancelled_rows=[], cancellations=[])
    csv_format = csv_format if _validated_format(csv_format) else None
    def exact(cells):
        columns = [table_import._text(value) for value in cells]
        from . import feedback_import
        return (len(columns) == 32 and len(set(columns)) == 32 and frozenset(columns) == table_import.BANK_FEEDBACK_32_COLUMNS
                or allow_feedback28 and len(columns) == 28 and len(set(columns)) == 28 and frozenset(columns) == frozenset(feedback_import.COLUMNS))
    documents = plan.get("documents", [])
    if csv_format is not None and len(documents) == 1:
        document = documents[0]
        # A complete primary parse has already checked every cell and byte.
        # A later header or incompatible first-header width cannot qualify for
        # this rule, which requires an exact 28/32-column first record.
        if (document.get("header_row") != 1
                or len(document.get("columns", [])) not in ({28, 32} if allow_feedback28 else {32})):
            refresh_stats(plan)
            return plan
    observations = []
    records = {record["source_row"]: record for record in plan["records"]}
    with _source_records(payload, csv_format, release_consumed=allow_feedback28) as source_records:
        first = next(source_records, None)
        eligible = first is not None and exact(first)
        if eligible:
            headers = [table_import._text(value) for value in first]
            # Source positions count logical CSV records, including quoted
            # newlines and repeated headers, never physical text lines.
            for index, cells in enumerate(source_records, start=2):
                if cells is None:
                    continue
                record = records[index]
                if len(cells) != len(headers) or (record["reason_code"] == "repeated_header" and not exact(cells)):
                    eligible = False
                    continue
                if record["reason_code"] == "repeated_header":
                    headers = [table_import._text(value) for value in cells]
                source = dict(zip(headers, (table_import._text(value) for value in cells)))
                observation = _observation(
                    record, source, fractional_feedback=len(headers) == 28
                    and plan["profile"] in table_import.MICROSECOND_ARCHIVE_PROFILES)
                observations.append(observation)
                if not observation["scope"] and observation["movement"] not in {"header", "non_transaction", "zero"}:
                    eligible = False
        else:
            # Keep strict whole-file validation when the document metadata did
            # not already establish that cancellation cannot apply.
            for _ in source_records:
                pass
    from .services import book_scope
    if book_scope.active and book_scope.active.unassigned:
        eligible = False
    references, prior, unlocated = _indexes(observations)
    proved, selected = set(), set()
    rows = {row["_source_row"]: row for row in plan["rows"]}
    for observation in sorted(observations, key=lambda item: (item["time"] is None, item["time"] or table_import.dt.datetime.max, item["number"])):
        if (observation["movement"] != "negative"
                or observation["record"]["disposition"] != "unresolved"):
            continue
        failure, original, witness = (_pair_failure(observation, references, prior, unlocated, proved)
                                       if eligible else ("cancellation_structure", None, None))
        if failure:
            if not (reading and observation["action"] == "none" and failure not in _KEPT_FAILURES):
                _refuse(observation["record"], failure)
            continue
        pair = {"original_record_no": original["number"], "cancellation_record_no": observation["number"], "witness_record_no": witness["number"]}
        plan["cancellations"].append(pair)
        plan["cancelled_rows"].append(rows[original["number"]])
        proved.add(observation["number"])
        selected.update((original["number"], observation["number"], witness["number"]))
        for item, role, other in ((original, "original", observation), (observation, "cancellation", original)):
            item["record"].update(disposition="cancelled", reason_code="matched_cancellation")
            item["record"]["details"].update(financial_effect="analysis_excluded", reason=REASONS["matched_cancellation"],
                cancellation_role=role, paired_record_no=str(other["number"]), cancellation_witness_record_no=str(witness["number"]))
    if plan["cancellations"]:
        for item in observations:
            item["record"]["details"].update(item["notes"])
            if item["number"] in selected:
                item["record"]["details"].update(item["critical"])
        excluded = {pair["original_record_no"] for pair in plan["cancellations"]}
        plan["rows"] = [row for row in plan["rows"] if row["_source_row"] not in excluded]
        # Preview and commit run the same proof check: a member whose pairs
        # the commit would reject keeps no pair here either (fail closed).
        try:
            validate_evidence(plan["records"])
        except (ValueError, KeyError, TypeError):
            # Revoke only the pairs whose own facts the commit would reject;
            # the member's whole proof must then hold, or no pair stays.
            by_number = {record["record_no"]: record for record in plan["records"]}
            failing = [pair["original_record_no"] for pair in plan["cancellations"]
                       if not all(_facts_hold(by_number[pair[key]], key)
                                  for key in ("original_record_no", "cancellation_record_no", "witness_record_no"))]
            revoke_pairs(plan, failing or [pair["original_record_no"] for pair in plan["cancellations"]],
                         reason="cancellation_structure")
            try:
                validate_evidence(plan["records"])
            except (ValueError, KeyError, TypeError):
                revoke_pairs(plan, [pair["original_record_no"] for pair in plan["cancellations"]],
                             reason="cancellation_structure")
    refresh_stats(plan)
    return plan


def _facts_hold(record, key):
    """Whether one participant's stored facts pass the commit's per-record check."""
    notes = record["details"]
    critical = {field: notes[field] for field in CRITICAL_FIELDS if field in notes}
    role = {"original_record_no": "original", "cancellation_record_no": "cancellation"}.get(key)
    try:
        if critical.keys() != CRITICAL_FIELDS:
            return False
        _checked_facts(record, notes, critical, notes.get("cancellation_scope_sha256", ""),
                       notes.get("cancellation_movement"), role)
    except (ValueError, KeyError, TypeError, ArithmeticError):
        return False
    return True


_KEPT_FAILURES = frozenset(("cancellation_unlocated_record", "cancellation_missing_scope"))


def resolve_strict(part, payload, reparse, *, record, allow_feedback28=False, csv_format=None):
    """Apply the strict pairing first, then the amount-sign reading's
    decisions for the rows it read and left (review B3 and H1).

    record: True applies the pairing to the part (an archive member keeps its
    cancellation evidence); False evaluates it on a copy and states its pairs
    as D6 pairs, so a standalone table reads the same money (format, not
    carrier, decides). A reversal it left without its original takes the one
    the reading found; rows it could not place (_KEPT_FAILURES) keep that
    finding.
    reparse(overrides) re-reads the member with those decisions.
    """
    from .table_amount_sign import FALLBACK
    fallback = part.pop(FALLBACK, None)
    if record:
        apply(part, payload, allow_feedback28=allow_feedback28, csv_format=csv_format, reading=bool(fallback))
    if not fallback:
        return part
    postings = {row: posting for (_, row), posting in fallback.get("postings", {}).items()}
    if record:
        _mark_pairs(part, postings)
    observed = part
    if not record:
        observed = {**part, "records": copy.deepcopy(part["records"]), "rows": list(part["rows"])}
        apply(observed, payload, allow_feedback28=allow_feedback28, csv_format=csv_format, reading=True)
    rows = {record_["record_no"]: record_["source_row"] for record_ in observed["records"]}
    by_row = {record_["source_row"]: record_ for record_ in observed["records"]}
    paired, roles = {}, {}
    for pair in observed.get("cancellations", ()):
        original, cancellation = rows[pair["original_record_no"]], rows[pair["cancellation_record_no"]]
        paired[original], paired[cancellation] = cancellation, original
        roles[original], roles[cancellation] = "reversed", "reversal"
    path = next((key[0] for key in (*fallback["extra"], *fallback["rescue"], *fallback["base"]["direction"])),
                next((record_["member_path"] for record_ in observed["records"]), ""))
    def failure(row):
        found = by_row.get(row)
        issues = [issue for issue in (found["details"].get("validation_issues", "") if found else "").split(",")
                  if issue.startswith("cancellation_")]
        return issues[0] if issues else None

    def kept_failure(row):
        found = by_row.get(row)
        return found is None or bool(_KEPT_FAILURES & set(found["details"].get("validation_issues", "").split(",")))
    # A row that says it is a reversal is one (2026-12-24): what the strict pairing could not prove, the one
    # reversal recognition pairs as in any table.
    rescued, rescue_roles = {}, {}
    for key, (partner, role) in fallback["rescue"].items():
        if key[1] not in paired and partner not in paired:
            rescued[key[1]], rescue_roles[key[1]] = partner, role
    # Another print of a row of a pair goes out with it, as in any table (2026-12-27).
    prints, halves = fallback.get("prints", {}), {}
    for (_, row), first in prints.items():
        if row in paired or row in rescued:
            halves[first] = (paired.get(row) or rescued[row], roles.get(row) or rescue_roles[row])
    for (_, row), first in prints.items():
        if first in halves and row not in paired and row not in rescued:
            rescued[row], rescue_roles[row] = halves[first]
    extra = {}
    for key, outcome in fallback["extra"].items():
        if key[1] not in paired and key[1] not in rescued and not (key[1] in by_row and kept_failure(key[1])):
            extra[key] = outcome
    pairs = {} if record else {(path, row): ("pair", partner) for row, partner in paired.items()}
    pairs.update({(path, row): ("pair", partner) for row, partner in rescued.items()})
    taken = {**paired, **rescued}
    # F69: the strict pairing's rows carry the one reversal marking too. A
    # row it left unpaired keeps the reading's mark for it (an unmatched
    # reversal and the row beside it); a reversal keeps its own where the
    # row beside it went to another.
    held, spent = {}, set()
    for key, mark in fallback.get("marks", {}).items():
        if key[1] in taken:
            continue
        if (mark.get("suspect") or (None,))[0] in taken:
            if mark["role"] is None:
                spent.add(key)
            if mark["role"] in {"possibly_reversed", None}:
                continue
            mark = {**mark, "suspect": (None, "原交易未定")}
        held[key] = mark
    # A mark without a suspect names no other row: it asks about a minus counted as paid, and a pair answers that.
    marks = {key: mark for key, mark in {**fallback["base"].get("marks", {}), **held}.items()
             if mark.get("suspect") or key[1] not in taken}
    spent |= {key for key, mark in marks.items() if mark.get("suspect") and mark["role"] is None and mark["suspect"][0] in taken}
    # A minus without a word for it does not take back what a reversal did (2026-12-24): nothing tells how it moved.
    extra.update({key: ("question", "negative_amount") for key in spent})
    marks = {key: mark for key, mark in marks.items() if key not in spent}
    if not record:
        marks.update({(path, row): {"role": role, "posting": postings.get(row)} for row, role in roles.items()})
    marks.update({(path, row): {"role": role, "posting": postings.get(row)} for row, role in rescue_roles.items()})
    # Every row the pairing refused and nothing else decided keeps the
    # pairing's own finding, as the same row of an archive does.
    kept = {} if record else {row: reason for row in by_row if (reason := failure(row)) and row not in rescued}
    if not extra and not pairs and not held:
        _keep_failures(part, kept)
        return part
    new = reparse({"direction": {**fallback["base"]["direction"], **extra, **pairs},
                   "status": fallback["base"]["status"], "marks": marks})
    new.pop(FALLBACK, None)
    # The replacement materializes earlier decisions. It cannot rediscover
    # which readings gave them, whether the carrier was an archive or CSV.
    for marker in (table_import.return_interval.PLAN_FLAG, table_import.statement_evidence.PLAN_FLAG):
        if part.get(marker):
            new[marker] = part[marker]
    if record:
        apply(new, payload, allow_feedback28=allow_feedback28, csv_format=csv_format, reading=True)
        _mark_pairs(new, postings)
    _keep_failures(new, kept)
    return new


def _refuse(record, failure):
    """The strict pairing's finding on a row it could not pair."""
    record.update(disposition="unresolved", reason_code=failure)
    # A row that says nothing of a reversal waits for its direction, and its reason says why (2026-12-24).
    asked = failure == "cancellation_action_unproven" and table_import.table_amount_sign.QUESTION in record["details"]
    record["details"].update(reason=asked and record["details"].get("reason") or REASONS[failure], financial_effect="undetermined")
    prior_issues = [issue for issue in record["details"].get("validation_issues", "").split(",")
                    if issue and issue != failure]
    record["details"]["validation_issues"] = ",".join((failure, *prior_issues))


def _keep_failures(part, kept):
    """A standalone table's row the pairing refused keeps that finding while
    it stays unresolved, as the same row of an archive does."""
    for record in part["records"]:
        if record["source_row"] in kept and record["disposition"] == "unresolved":
            _refuse(record, kept[record["source_row"]])


def _mark_pairs(part, postings):
    """F69: an archive's strict pairs carry the reversal marks (reversal_role,
    reversal_pair_row and the row's posting) beside their cancellation fields."""
    from .table_amount_sign import PAIR_ROW_FIELD, POSTING_FIELD, ROLE_FIELD
    records = {record["record_no"]: record for record in part["records"]}
    for pair in part.get("cancellations", ()):
        original, cancellation = records[pair["original_record_no"]], records[pair["cancellation_record_no"]]
        for item, role, other in ((original, "reversed", cancellation), (cancellation, "reversal", original)):
            item["details"].update({ROLE_FIELD: role, PAIR_ROW_FIELD: str(other["source_row"])})
            if posting := postings.get(item["source_row"]):
                item["details"][POSTING_FIELD] = posting


def _number(value):
    if isinstance(value, bool) or not re.fullmatch(r"[1-9]\d*", str(value)):
        raise ValueError("invalid cancellation record number")
    return int(value)


def _decimal(value, *, optional=False):
    if optional and value == "":
        return None
    if not isinstance(value, str) or not _MONEY.fullmatch(value):
        raise ValueError("invalid cancellation amount")
    try:
        amount = Decimal(value)
    except InvalidOperation:
        raise ValueError("invalid cancellation amount") from None
    if amount.copy_abs() > table_import._MAX_MONEY or format(amount, ".2f") != value:
        raise ValueError("invalid cancellation amount")
    return amount


def _checked_facts(record, notes, critical, scope, movement, role):
    """One record's stored pair facts, checked as the commit checks them."""
    if critical.keys() != CRITICAL_FIELDS:
        raise ValueError("incomplete cancellation facts")
    if (critical["cancellation_direction"] not in DIRECTIONS or critical["cancellation_quality"] not in QUALITIES
            or critical["cancellation_action"] not in ACTIONS or critical["cancellation_status"] not in STATUSES
            or critical["cancellation_account_column"] not in ACCOUNT_COLUMNS
            or critical["cancellation_currency"] not in table_import._ISO_CURRENCIES
            or not critical["cancellation_own_account_sha256"]
            or any(value and not _HEX.fullmatch(value) for field in HASH_FIELDS for value in (critical[field],))
            or scope != scope_digest(critical["cancellation_account_column"], critical["cancellation_own_account_sha256"], critical["cancellation_currency"])):
        raise ValueError("invalid cancellation facts")
    item = dict(amount=_decimal(critical["cancellation_amount"]), balance=_decimal(critical["cancellation_balance"], optional=True),
                quality=critical["cancellation_quality"], direction=critical["cancellation_direction"],
                action=critical["cancellation_action"], status=critical["cancellation_status"])
    expected = "positive" if item["amount"] > 0 else "negative" if item["amount"] < 0 else "zero"
    if movement != expected:
        raise ValueError("conflicting cancellation movement")
    if item["quality"] == "accepted":
        if (item["amount"] <= 0 or item["direction"] not in {"in", "out"}
                or item["status"] not in {"code_success", "text_success"}
                or record["disposition"] not in {"accepted", "imported", "duplicate", "removed", "cancelled"}
                or role == "cancellation" or not _HEX.fullmatch(notes.get("flow_sha256", ""))):
            raise ValueError("invalid accepted cancellation fact")
    elif item["quality"] == "valid_zero":
        if (item["amount"] != 0 or item["status"] not in {"code_success", "text_success"}
                or record["disposition"] != "non_monetary" or record["reason_code"] != "zero_amount"):
            raise ValueError("invalid zero cancellation witness")
    elif item["quality"] == "negative_only":
        if item["amount"] >= 0 or notes.get("validation_issues") != "negative_amount":
            raise ValueError("invalid negative cancellation fact")
    return item


def validate_evidence(records):
    """Rebuild full-member indexes and verify closed, rooted proofs from notes."""
    numbers, by_member = set(), defaultdict(list)
    unmarked, unmarked_with_proof = set(), set()
    for record in records:
        number = _number(record["record_no"])
        if number in numbers:
            raise ValueError("duplicate cancellation record number")
        numbers.add(number)
        member = record["member_path"]
        marked = by_member[member]
        notes = record["details"]
        if notes.get("cancellation_policy") == POLICY:
            marked.append(record)
        else:
            # Unmarked rows can invalidate the member's proof. Keep that
            # fact without retaining their decoded details or tracked rows.
            unmarked.add(member)
            if notes.keys() & DETAILS_FIELDS or record["reason_code"] == "matched_cancellation":
                unmarked_with_proof.add(member)
    result = []
    for member, marked in by_member.items():
        if not marked:
            if member in unmarked_with_proof:
                raise ValueError("missing cancellation observations")
            continue
        if member in unmarked:
            raise ValueError("incomplete cancellation observations")
        observations, has_roles = [], False
        for record in marked:
            notes = record["details"]
            if not OBSERVATION_FIELDS <= notes.keys() or notes["cancellation_movement"] not in MOVEMENTS:
                raise ValueError("invalid cancellation observations")
            movement = notes["cancellation_movement"]
            expected_movement = ("header" if record["reason_code"] == "repeated_header" else
                                 "non_transaction" if record["reason_code"] in {"blank_record", "feedback_only"} else
                                 "positive" if record["disposition"] in {"accepted", "imported", "duplicate", "removed"} else
                                 "zero" if record["disposition"] == "non_monetary" else None)
            if (expected_movement == "positive" and movement == "negative"
                    and "source_signed_amount" in record["details"]):
                expected_movement = "negative"  # A negative the amount-sign reading booked.
            if ((expected_movement is not None and movement != expected_movement)
                    or (movement in {"header", "non_transaction"} and expected_movement != movement)):
                raise ValueError("conflicting cancellation observation")
            scope, reference = notes["cancellation_scope_sha256"], notes["cancellation_reference_sha256"]
            if any(value and not _HEX.fullmatch(value) for value in (scope, reference)):
                raise ValueError("invalid cancellation indexes")
            time_text = notes["cancellation_time"]
            time = table_import._time(time_text) if time_text else None
            if time_text and (time is None or time.isoformat(sep=" ", timespec="microseconds") != time_text):
                raise ValueError("invalid cancellation time")
            critical = {field: notes[field] for field in CRITICAL_FIELDS if field in notes}
            role = notes.get("cancellation_role")
            if role is not None:
                has_roles = True
                if role not in ROLES or not PAIR_FIELDS <= notes.keys() or record["disposition"] != "cancelled" or record["reason_code"] != "matched_cancellation" or notes.get("financial_effect") != "analysis_excluded":
                    raise ValueError("invalid cancellation roles")
            elif notes.keys() & PAIR_FIELDS or record["reason_code"] == "matched_cancellation":
                raise ValueError("incomplete cancellation role")
            item = {"number": _number(record["record_no"]), "record": record, "notes": notes,
                    "scope": scope, "time": time, "reference": reference, "movement": notes["cancellation_movement"],
                    "quality": "other", "amount": None, "balance": None, "direction": "", "action": "none", "status": "other", "critical": critical}
            if critical:
                item.update(_checked_facts(record, notes, critical, scope, item["movement"], role))
            elif role:
                raise ValueError("missing cancellation facts")
            observations.append(item)
        if not has_roles:
            raise ValueError("orphan cancellation observations")
        if any(not item["scope"] and item["movement"] not in {"header", "non_transaction", "zero"} for item in observations):
            raise ValueError("unlocated member cancellation record")
        references, prior, unlocated = _indexes(observations)
        proved = set()
        originals, cancellations = set(), set()
        for item in sorted(observations, key=lambda value: (value["time"] is None, value["time"] or table_import.dt.datetime.max, value["number"])):
            if item["notes"].get("cancellation_role") != "cancellation":
                continue
            failure, original, witness = _pair_failure(item, references, prior, unlocated, proved)
            if failure:
                raise ValueError("cancellation proof does not close")
            notes = item["notes"]
            if (original["notes"].get("cancellation_role") != "original"
                    or _number(notes["paired_record_no"]) != original["number"]
                    or _number(original["notes"]["paired_record_no"]) != item["number"]
                    or _number(notes["cancellation_witness_record_no"]) != witness["number"]
                    or _number(original["notes"]["cancellation_witness_record_no"]) != witness["number"]):
                raise ValueError("cancellation roles do not agree")
            originals.add(original["number"])
            cancellations.add(item["number"])
            proved.add(item["number"])
            result.append({"original_record_no": original["number"], "cancellation_record_no": item["number"], "witness_record_no": witness["number"]})
        if originals != {item["number"] for item in observations if item["notes"].get("cancellation_role") == "original"}:
            raise ValueError("orphan cancellation original")
        needed = originals | cancellations | {pair["witness_record_no"] for pair in result}
        if any(bool(item["critical"]) != (item["number"] in needed) for item in observations):
            raise ValueError("unexpected cancellation facts")
    return result


def revoke_pairs(plan, original_record_nos, reason="cancellation_historical_conflict"):
    """Fail closed for incompatible historical facts, including dependent chains."""
    if reason not in REASONS or reason == "matched_cancellation":
        raise ValueError("invalid cancellation revocation reason")
    if plan.get("_plan_store") is not None:
        # Proof dependencies never cross a physical member. Replay the exact
        # existing rule one member at a time and persist only its removals.
        from itertools import groupby
        from .import_staging import record_map
        records = record_map(plan)
        requested = original_record_nos
        if not hasattr(requested, "__contains__"):
            index = plan["_plan_store"].mapping()
            for number in requested:
                index[number] = True
            requested = index
        for member, pairs in groupby(plan["cancellations"],
                                     key=lambda pair: records[pair["original_record_no"]]["member_path"]):
            pairs = list(pairs)
            selected = [pair["original_record_no"] for pair in pairs if pair["original_record_no"] in requested]
            if not selected:
                continue
            member_records = list(plan["records"].select(member=member))
            first, last = member_records[0]["record_no"], member_records[-1]["record_no"]
            local = dict(plan, records=member_records, rows=[], cancellations=pairs,
                         cancelled_rows=list(plan["cancelled_rows"].select(lower=first, upper=last)))
            local.pop("_plan_store")
            revoke_pairs(local, selected, reason=reason)
            retained = {pair["cancellation_record_no"] for pair in local["cancellations"]}
            revoked = [pair for pair in pairs if pair["cancellation_record_no"] not in retained]
            plan["cancellations"].remove_positions(pair._staged_identity[1] for pair in revoked)
            plan["cancelled_rows"].remove_numbers(pair["original_record_no"] for pair in revoked)
        refresh_stats(plan)
        return
    requested = set(original_record_nos)
    rejected = {pair["cancellation_record_no"] for pair in plan.get("cancellations", []) if pair["original_record_no"] in requested}
    dependents = defaultdict(list)
    for pair in plan.get("cancellations", []):
        dependents[pair["witness_record_no"]].append(pair["cancellation_record_no"])
    pending = deque(rejected)
    while pending:
        for number in dependents[pending.popleft()]:
            if number not in rejected:
                rejected.add(number)
                pending.append(number)
    revoked = [pair for pair in plan.get("cancellations", []) if pair["cancellation_record_no"] in rejected]
    numbers = {pair[key] for pair in revoked for key in ("original_record_no", "cancellation_record_no")}
    plan["cancellations"] = [pair for pair in plan.get("cancellations", []) if pair["cancellation_record_no"] not in rejected]
    plan["cancelled_rows"] = [row for row in plan.get("cancelled_rows", []) if row["_source_row"] not in numbers]
    needed = {pair[key] for pair in plan["cancellations"] for key in ("original_record_no", "cancellation_record_no", "witness_record_no")}
    active_members = {record["member_path"] for record in plan["records"] if record["record_no"] in needed}
    for record in plan["records"]:
        notes = record["details"]
        if record["record_no"] in numbers:
            record.update(disposition="unresolved", reason_code=reason)
            notes.update(financial_effect="undetermined", reason=REASONS[reason])
            prior_issues = [issue for issue in notes.get("validation_issues", "").split(",")
                            if issue and issue != reason]
            notes["validation_issues"] = ",".join((reason, *prior_issues))
            notes.pop("flow_sha256", None)
            for key in PAIR_FIELDS:
                notes.pop(key, None)
        if record["record_no"] not in needed:
            for key in CRITICAL_FIELDS:
                notes.pop(key, None)
        if record["member_path"] not in active_members:
            for key in OBSERVATION_FIELDS:
                notes.pop(key, None)
    refresh_stats(plan)
    return plan
