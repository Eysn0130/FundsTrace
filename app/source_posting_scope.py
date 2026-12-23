"""Exclude source-reported applications and non-postings from bank cash."""
from collections import Counter, defaultdict
from bisect import bisect_right
from datetime import datetime, timedelta
import json
import re
import unicodedata

from . import posting_proposal, retained_directions as original
from . import table_import as table


_SUBJECT = re.compile(
    r"(?P<scope>本表区|当前表区|本表|全表|整表|本笔|本行|该笔|此笔|本次|当前|"
    r"上一笔|上笔|前一笔|前笔|另一笔|另笔|他笔|上一行|下一行|"
    r"(?:原)?第[1-9][0-9]{0,5}行|(?<![A-Za-z0-9_])[Rr][1-9][0-9]{0,5}(?:[Cc][1-9][0-9]{0,3})?(?![A-Za-z0-9_]))"
    r"(?:的)?(?:交易|流水|各笔|各行|转账|付款|收款|申请)?\s*[:：]?\s*"
)
_PRIOR = {"上一笔", "上笔", "前一笔", "前笔"}
_OTHER = {"另一笔", "另笔", "他笔"}
_CURRENT = {"本笔", "本行", "该笔", "此笔", "本次", "当前"}
_SECTIONS = {"本表区", "当前表区", "本表"}
_ENTIRE = {"全表", "整表"}
_NEGATIVE = re.compile(
    r"(?:(?:已|已经|被|已被|已经被)?(?:拒绝|拒付)|"
    r"(?:未|没有|并未|尚未)(?:发生(?:实际)?资金收付|形成(?:实际)?资金收付|"
    r"发生实际收付|实际发生|发生|执行|实际入账|实际扣款|入账|扣款|支付成功)|"
    r"(?:交易|申请|本笔)?金额(?:仅为|只是|仅是|只为)申请金额)"
)
_POSITIVE = re.compile(r"(?:已|已经)?(?:成功入账|成功记账|成功扣款|入账成功|扣款成功|实际发生资金收付)")
_UNCERTAIN = re.compile(
    r"(?:(?:资金收付|实际入账|实际扣款|入账状态)(?:尚未确认|未能核实|待核|待确认)|"
    r"(?:仅为|只是|仅是)(?:交易)?申请|(?:所列)?(?:交易)?金额为申请金额)"
)
_ADDITIONAL_NOTES = {"附注", "资金说明", "金额说明", "交易效力说明"}
# A whole note cell that is only a failure literal is the row's outcome, as in
# a status column (交易失败, 支付失败, 不成功). A longer description such as
# 代付失败退回 names the reason of a real movement and is not read this way.
_FAILURE_LITERAL = re.compile(
    r"(?:交易|支付|扣款|转账|入账|付款|收款|代付|代发|划款|汇款)?(?:失败|未成功|不成功)", re.I)
_UNSUCCESSFUL = re.compile(r"未成功|不成功")
# Said of a named row or table, these outcomes withhold its posting
# (本笔交易不成功, 本笔已撤销, 本表所列均为申请).
_SUBJECT_OUTCOME = re.compile(
    r"未成功|不成功|未到账|未完成|(?:已|被)?(?:撤销|取消|作废)|无效|"
    r"(?:均|全|都|仅|只)?(?:为|是|系)(?:[^,，。;；]{0,8})申请(?!书|表|人|日|时间|编号|号)")
_CONTINUATIONS = (",", "，", "、")
_CLAUSE_BOUNDARIES = original._STOPS | set(_CONTINUATIONS)
_STRONG_STATUS = {"成功", "交易成功", "success", "succeeded"}


def _subject(token, current_row):
    if token in _CURRENT:
        return "row", current_row
    if token in _SECTIONS:
        return "section", None
    if token in _ENTIRE:
        return "sheet", None
    if token in _PRIOR:
        return "prior", None
    if token in _OTHER:
        return "other", None
    if token in {"上一行", "下一行"}:
        return "row", current_row + (-1 if token == "上一行" else 1)
    return "row", int(re.search(r"[0-9]+", token)[0])


# The event's grammatical position is not its business role. Only close a
# denial or an exemption for another event when the whole proposition binds.
_ACTOR = r"(?:(?:付款|收款|开户|发卡|受理|清算)?银行(?:系统)?|付款行|收款行|开户行|受理机构|支付机构|本行)"
_REFUSAL = r"(?:拒绝|拒付)"
_DECLINED = re.compile(rf"(?:(?:已|已经)?(?:被|由){_ACTOR}(?:明确|正式|予以)?{_REFUSAL}|"
                       rf"{_ACTOR}(?:已|已经)?(?:明确|正式|予以)?{_REFUSAL})(?:了)?")
_ACTIVE = re.compile(rf"{_ACTOR}(?:已经|已)?(?:明确|正式|予以)?{_REFUSAL}(?:了)?")
_NO_REFUSAL = re.compile(rf"(?:(?:未|没有|并未)(?:被{_ACTOR})?|{_ACTOR}(?:未|没有|并未)){_REFUSAL}")
_ROLE_FRAME = re.compile(rf"{_ACTOR}(?:已经|已)?(?:对|将|把)")
_REFUSAL_RESULT = re.compile(rf"(?:已|已经)?(?:明确|正式|予以)?{_REFUSAL}(?:了)?")
_EFFECT_MARKER = re.compile(r"拒[付绝]|申请金额|未.{0,6}(?:入账|划付|扣款|收付|支付|发生|执行)|"
                            r"(?:入账|收付|付款|划款)(?:待核|未定)|没有.{0,6}(?:发生|收付|扣款)")

# The object is a distinct request concerning an original transaction.
# Even a closed follow-up refusal does not prove the original posted.
_AFTER_SERVICE = re.compile(r"的(?:退款|撤销|冲正|(?:补开|开具)(?:电子)?发票|补打回单)(?:申请|请求)")
_AGENT = re.compile(_ACTOR)
# A complete conventional instrument plus remittance method is a noun
# phrase. A qualifying assertion after it remains evidence in its own right.
_INSTRUMENT = re.compile(r"(?:银行)?(?:账[号户]|帐[号户]|银行卡)")
_ID = re.compile(r"[A-Za-z0-9_]+")
_ROW_LIKE = re.compile(r"[Rr][1-9][0-9]{0,5}")



def _method_label(text):
    """A bank role followed by a complete nominal transfer method.
    This describes how a payment is made, not whether it was posted."""
    from .services.import_source_direction_review import _UNSIDED_OPERATIONS
    actor = _AGENT.match(text)
    if not actor:
        return False
    rest = text[actor.end():]
    instrument = _INSTRUMENT.match(rest)
    return rest in _UNSIDED_OPERATIONS or bool(instrument and rest[instrument.end():] in _UNSIDED_OPERATIONS)


def _typed_note(headers,row,text):
    """A complete current-event field report can be checked against distinct original columns."""
    from .services.import_source_direction_review import _UNSIDED_OPERATIONS
    if not text.startswith(("本笔","本行","本次")):
        return False
    parts = re.split("[，,；;]", text.rstrip("。").strip())
    names = [table._norm(h) for h in headers]
    proved = set()
    for part in parts:
        clause = re.fullmatch(r"(?:(本笔|本行|本次)(?:交易)?(?:的)?)?(银行办理方式|办理方式|银行业务编号)(?:为|是|[:：=])(.+)", part.strip())
        if not clause or (not proved and not clause[1]):
            return False
        name = "办理方式" if clause[2]=="银行办理方式" and clause[2] not in names else clause[2]
        if names.count(name)!=1 or name in proved:
            return False
        index = names.index(name)
        if index>=len(row) or not isinstance(row[index],str) or clause[3] != row[index].strip():
            return False
        if name.endswith("办理方式"):
            method = re.fullmatch(r"(?:柜面|柜台|网上|手机|银行)?(.+?)",clause[3])
            if not method or method[1] not in _UNSIDED_OPERATIONS:
                return False
        elif not re.fullmatch(r"(?=[A-Za-z0-9_-]*[0-9])[A-Za-z0-9][A-Za-z0-9_-]{1,95}",clause[3]):
            return False
        proved.add(name)
    return bool(proved)


def _predicate(text):
    if _NO_REFUSAL.fullmatch(text):
        return "neutral"
    if _NEGATIVE.fullmatch(text) or _DECLINED.fullmatch(text):
        return "negative"
    if _POSITIVE.fullmatch(text):
        return "positive"
    if _UNCERTAIN.fullmatch(text):
        return "pending"
    return None


def _assertion(text, event):
    before, after = text[:event.start()].strip(), text[event.end():].strip()
    dependent = _AFTER_SERVICE.match(after)
    if dependent:
        remainder = after[dependent.end():].strip()
        if ((not remainder and _ACTIVE.fullmatch(before))
                or (not before and (_DECLINED.fullmatch(remainder) or _NEGATIVE.fullmatch(remainder)))
                or (_ROLE_FRAME.fullmatch(before) and _REFUSAL_RESULT.fullmatch(remainder))):
            return "follow_up"
    if not before:
        return _predicate(after)
    if not after:
        if _ACTIVE.fullmatch(before):
            return "negative"
        if _NO_REFUSAL.fullmatch(before):
            return "neutral"
    if _ROLE_FRAME.fullmatch(before) and _REFUSAL_RESULT.fullmatch(after):
        return "negative"
    return None


def complete_event_statement(value):
    """Discriminate a closed event proposition from a possible scale note."""
    text = unicodedata.normalize("NFKC", value).strip().rstrip("。.")
    events = list(_SUBJECT.finditer(text))
    if not events:
        return _predicate(text) is not None
    return len(events) == 1 and _assertion(text, events[0]) is not None


# Words that may speak of whether a posting stands, or point at another one. Deliberately wide.
_STATUS_HINT = re.compile(
    r"拒|未|失败|撤|冲|退|申请|授权|取消|作废|无效|关闭|待|异常|止付|挂[账帐]|冻结|不|没|非|无|差错|调[账帐]|抹|更正|补|错|重|"
    r"中止|终止|暂|驳回|否|见|参|对应|同|上述|第|此|该|原|前|另|受理|处理|审核|核实|确认|状态|成功|完成|预|虚|假|测试|模拟|样|例|"
    r"拦截|超时|限额|风控|已|关单|废|销账|注销|删除|停|中断|延迟|在途|排队|草稿|拟|意向|锁定|圈存|占用|返|红字|落空|回滚|止|试算|败|敗|退|撤|"
    r"沖|無|異|凍|關|處|審|確|終|掛|rev|rvs|rtn|cxl|nsf|rollback|time-?out|expire|block|suspend|abort|stop|denied|chargeback|dispute|"
    r"frozen|process|duplicate|draft|auth|unposted|closed|bounce|"
    r"fail|reject|refus|cancel|revers|refund|return|pending|void|declin|error|null|invalid|hold|unpaid|not|test|status|see|row|line", re.I)
# A running or gateway text: identifiers and separators beside the plain name of a business, a bank or a product.
_RUNNING_TEXT = re.compile(r"[A-Za-z0-9_一-鿿()\[\]<>:;,.·、\-—=/\\|@#&*+%$!。\"“”{}【】\s]+")


def _plain_identifier(text):
    """Whether each R123 in ``text`` is only part of a long number: a running text with no word on a posting's
    effect, every such identifier long enough to be one (R12 with a letter before it may be a place)."""
    numbers = [m[0] for m in _ID.finditer(text) if _ROW_LIKE.search(m[0])]
    return bool(all(len(number) >= 8 and sum(char.isdigit() for char in number) >= 4 for number in numbers)
                and _RUNNING_TEXT.fullmatch(text) and not _STATUS_HINT.search(re.sub(r"\s+", "", text)))


def _claims(value, row, *, statement_field=True, mention=True, failure_word=True, identifiers=False):
    text = unicodedata.normalize("NFKC", value).replace("\r\n", "\n")
    inherited = None
    previous_end = 0
    for start, end, sentence in original._clauses(text, stops=_CLAUSE_BOUNDARIES):
        if not text[previous_end:start].rstrip().endswith(_CONTINUATIONS):
            inherited = None
        previous_end = end
        if (original._EXAMPLE.fullmatch(sentence) or original._OTHER_QUOTATION.fullmatch(sentence)
                or original._RECORD_NOTE.fullmatch(sentence) or _method_label(sentence)):
            inherited = None
            continue
        events = list(_SUBJECT.finditer(sentence))
        compound = next((m for m in _ID.finditer(sentence) if _ROW_LIKE.search(m[0])
                         and not _ROW_LIKE.fullmatch(m[0]) and not _SUBJECT.fullmatch(m[0])), None)
        if statement_field and compound and sentence != compound[0] and not events:
            # An identifier doesn't designate a source row. Its remaining
            # free text still needs independent evidence for its own use: a
            # plain running text leaves that to the row's balance.
            yield "row", row, "identifier" if identifiers and _plain_identifier(text) else "pending"
            inherited = None
            continue
        # Test each possible event argument against BOTH sides of its span.
        # This also distinguishes the bank as actor (本行) from a row locator.
        closed = [(event, effect) for event in events if (effect := _assertion(sentence, event))]
        if len(closed)==1:
            event, kind = closed[0]
            inherited = _subject(event["scope"], row)
            if inherited[0] != "other" and kind != "neutral":
                yield *inherited, kind
            continue
        if (len(events)==1 and events[0].start()==0 and events[0]["scope"] in _OTHER | _PRIOR
                and sentence[events[0].end():] in {"成功","已成功","交易成功"}):
            inherited = ("other",None)
            continue
        kind = _predicate(sentence) if not events else None
        if kind is not None:
            scope = inherited or ("row", row)
            if scope[0] != "other" and kind != "neutral":
                yield *scope, ("pending" if not inherited and kind=="negative" else kind)
            continue
        # An unbound adverse predicate cannot disappear just because a
        # different transaction was mentioned first or quoted in the cell.
        adverse = (_EFFECT_MARKER.search(sentence) or _NEGATIVE.search(sentence) or _UNCERTAIN.search(sentence)
                   or events and any(e["scope"] not in _OTHER | _PRIOR for e in events)
                   and _SUBJECT_OUTCOME.search(sentence))
        # The word 失败 alone is a status literal. Inside a summary or remark it
        # needs a named row or table to be a statement about a posting.
        failed = table.source_transaction_status.explicitly_failed(sentence) or _UNSUCCESSFUL.search(sentence)
        # Naming a row, a table or a bank says nothing about a posting's effect.
        if (events and (adverse or failed)) or (statement_field and (
                adverse or failure_word and failed or mention and (events or _AGENT.match(sentence)))):
            scopes = {_subject(e["scope"],row) for e in events}
            scopes.add(("row",row))
            for scope in sorted(scopes, key=str):
                if scope[0]!="other":
                    yield *scope, "pending"
        inherited = None


def _reported_interval(record):
    """Only use the existing original transaction-clock evidence to EXCLUDE
    strictly later rows. A date is not an exact midnight transaction, and nor
    is a written 00:00:00 without an offset: like time_precision.of, it may be a
    dropped time of day, so it bounds the row only to its whole day."""
    details = record["details"]
    if details.get("source_time_evidence_limited"):
        return None
    proof = json.loads(details.get("source_time_evidence", "{}"))
    values = [v for v in proof.get("values", ()) if v.get("role") == "transaction"]
    if proof.get("ordinary_time_role") != "transaction" or len(values) != 1:
        return None
    value = values[0]
    raw = value.get("raw")
    if (value.get("basis") != "source_wall_clock" or value.get("offset") is not None
            or not isinstance(raw, str)):
        return None
    stamp = re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}(?:[ T][0-9]{2}:[0-9]{2}(:[0-9]{2})?)?", raw.strip())
    if not stamp:
        return None
    try:
        lower = datetime.fromisoformat(stamp[0])
        width = (timedelta(days=1) if len(stamp[0]) == 10 or lower.time() == datetime.min.time() else
                 timedelta(seconds=1) if stamp[1] else timedelta(minutes=1))
        return lower, lower + width, (value.get("column_index"), value.get("column"))
    except (ValueError, OverflowError):
        return None


def _prior_witnesses(ledger, claims, records):
    # Two greatest upper bounds suffice: a note cannot refer to itself.
    # Unknown precision cannot rule out a candidate. Never sum these as cash.
    best = []
    domains = set()
    for n, col in claims:
        source = records.get((ledger, n))
        bounds = _reported_interval(source) if source is not None else None
        upper = bounds[1] if bounds else None
        if bounds is not None:
            domains.add(bounds[2])
        if any(existing[1] == n for existing in best):
            continue
        best.append((upper, n, col))
        best.sort(key=lambda v: (v[0] is None, v[0], v[1]), reverse=True)
        del best[2:]
    domain = next(iter(domains)) if len(domains) == 1 else None
    return best, domain


_CHAIN_STEPS = 5


def _off_chain(entries, rows, gaps):
    """Those of ``rows`` whose balance does not follow from another row's by their amounts.

    ``entries`` are one table's booked rows in the order printed, ``gaps`` its
    rows that wait. A posting that never happened leaves the balance where it
    was, so it repeats an earlier row's. Two proofs count, in one account and
    currency. Either both printed neighbours close with it; or its balance is
    its own alone, and the one it opens with is that of exactly one row, not
    later than it, from which no other row goes on. Where the table lacks a
    row, that shows agreement with the balances printed, no more. A row without a balance, beside a waiting row or first in
    its ledger has neither. The order of printing, and the sign of a debt's
    balance, are told by the other rows: every reading that closes half as
    many steps as the best has to agree.
    """
    ledgers, stamps = defaultdict(list), {}
    for entry in entries:
        own = entry["self_account"]
        side = (entry["payee_account"] == own) - (entry["payer_account"] == own) if own else 0
        ledgers[own, entry["currency"]].append((entry["_source_row"], side * entry["amount"], entry.get("balance")))
        stamps[entry["_source_row"]] = entry["trade_time"]
    gaps = sorted(gaps)
    off = set(rows)
    for ledger in ledgers.values():
        def closes(earlier, later, turn):
            (first, _, before), (second, moved, after) = ledger[earlier], ledger[later]
            return bool(moved and before is not None and after is not None and after - before == turn * moved
                        and beside(first, second))

        def beside(one, other):
            return bisect_right(gaps, max(one, other)) == bisect_right(gaps, min(one, other))
        readings = {}
        for step, turn in ((step, turn) for step in (1, -1) for turn in (1, -1)):
            # steps[n]: whether the printed pair (n, n + 1) closes under this reading.
            readings[step, turn] = [closes(*((n, n + 1) if step == 1 else (n + 1, n)), turn) for n in range(len(ledger) - 1)]
        totals = {reading: sum(steps) for reading, steps in readings.items()}
        holders, moments, opened = defaultdict(list), Counter(), Counter()
        for row, moved, balance in ledger:
            if balance is not None:
                holders[balance].append(row)
                moments[balance, stamps[row]] += 1
                opened.update((turn, balance - turn * moved) for turn in (1, -1))
        for number, (row, moved, balance) in enumerate(ledger):
            if row not in rows or not moved or balance is None:
                continue
            around = [n for n in (number - 1, number) if 0 <= n < len(ledger) - 1]
            others = {reading: totals[reading] - sum(steps[n] for n in around) for reading, steps in readings.items()}
            best = max(others.values())
            likely = [reading for reading, count in others.items() if count * 2 >= best]
            if best < _CHAIN_STEPS or not all(beside(row, ledger[n][0]) for n in (number - 1, number + 1) if 0 <= n < len(ledger)):
                continue
            if not all(0 <= number - step < len(ledger) for step, _ in likely):
                continue  # the first of its ledger
            if moments[balance, stamps[row]] == 1 and all(readings[reading][n] for reading in likely for n in around):
                off.discard(row)
            elif len(holders[balance]) == 1:
                # No other row may start from the same balance: one that does shows this posting left it there.
                before = [(turn, balance - turn * moved) for turn in {turn for _, turn in likely}]
                if all(opened[turn, start] == 1 and len(found := holders.get(start, ())) == 1
                       and stamps[found[0]] <= stamps[row] for turn, start in before):
                    off.discard(row)
    return off


class PostingEvidence:
    """Read original cells as the member reader consumes them, before staging."""
    def __init__(self, selection=None):
        self.selection=selection
        self.sections = {}
        self.claims = defaultdict(list)
        self.identifiers = defaultdict(list)
        self.success = set()

    def observe(self, path, header_row, headings, row, number, *, is_header=False, bound_columns=()):
        key = (path, header_row)
        fields = self.sections.get(key)
        if fields is None:
            names = [table._norm(table._text(h)) for h in headings]
            fields = (frozenset(i for i,n in enumerate(names) if n in original._NOTE_HEADINGS | _ADDITIONAL_NOTES),
                      tuple(i for i,n in enumerate(names) if n in table._ALIASES["status"])) if header_row else (frozenset(), ())
            self.sections[key] = fields
        notes,statuses = fields
        aligned = len(row)==len(headings)
        choice = posting_proposal.selected_choice(self.selection, number) if self.selection else ""
        if aligned and not is_header and any(table._enum(row[c]) in _STRONG_STATUS for c in statuses):
            self.success.add((path,number))
        for i,cell in enumerate(row):
            if i + 1 in bound_columns:
                # A complete scale or endpoint declaration already has an
                # independent consumer and does not state a posting outcome.
                continue
            raw=table._raw(cell)
            if not isinstance(raw,str) or not raw.strip():
                continue
            nominated = i in notes or i in statuses
            # Nomination governs uncertain prose. A complete original
            # proposition is parsed by the same event-argument reader in
            # every physical text cell, including an unmapped ancillary column.
            if raw.isdecimal():
                continue
            formula = isinstance(cell,table._WorkbookValue) and (cell.formula or cell.invalid_type)
            if aligned and not is_header and not formula and i in notes and _typed_note(headings,row,raw.strip()):
                continue
            if (i in notes and not is_header
                    and _FAILURE_LITERAL.fullmatch(unicodedata.normalize("NFKC", raw).strip().rstrip("。."))):
                self.claims[path].append((header_row,number,i+1,"row",number,"pending"))
                continue
            # A summary or remark is read for a stated effect such as 拒付 or
            # 未入账. It is not the row's status field, and a cell that only
            # names a bank, this row or this table withholds nothing.
            for scope,target,kind in _claims(raw,number,statement_field=nominated or header_row is None,
                                             mention=False,failure_word=i not in notes or i in statuses,
                                             identifiers=i in notes):
                if (choice.startswith("BOOK_C") and kind=="pending" and scope=="row" and target==number
                        and aligned and not is_header and i in notes):
                    col=int(choice.removeprefix("BOOK_C"))
                    if (col<=len(row) and raw==row[col-1] and not formula
                            and posting_proposal.corroborated(headings,row,col)):
                        continue
                if is_header and scope == "row" and target == number:
                    # A column title such as “是否拒付” is not a decision. An
                    # operative sentence here cannot refer to a data row at
                    # this physical position; do not authorize that section.
                    if kind == "positive":
                        continue
                    scope, target, kind = "section", None, "pending"
                if formula or (header_row is not None and not aligned):
                    # The raw physical statement can veto a posting, even
                    # when a header binding or formula result isn't proved.
                    kind="pending"
                if kind == "identifier":
                    if is_header:
                        kind = "pending"
                    else:
                        self.identifiers[path].append((header_row,number,i+1))
                        continue
                self.claims[path].append((header_row,number,i+1,scope,target,kind))

    def constrain(self, plan):
        if self.selection:
            targets = self.selection["rows"]
            origins = {str(n):set() for n in targets}
            for section,r,c,scope,target,kind in self.claims.get("table.csv", ()):
                for n in targets:
                    if scope in {"section","sheet","prior"} or scope=="row" and target==n:
                        origins[str(n)].add((r,c))
            plan["_posting_claim_origins"] = {n:sorted([list(pair) for pair in coords]) for n, coords in origins.items()}
        for path, cells in self.identifiers.items():
            places = {record["record_no"]: record["source_row"] for record in plan["records"] if record["member_path"] == path}
            entries = [{**entry, "_source_row": places[entry["_source_row"]]} for entry in plan["rows"]
                       if entry["_source_row"] in places]
            waiting = {record["source_row"] for record in plan["records"]
                       if record["member_path"] == path and record["disposition"] in {"unresolved", "review"}}
            off = _off_chain(entries, {number for _, number, _ in cells}, waiting)
            self.claims[path].extend((section, number, column, "row", number, "pending")
                                     for section, number, column in cells if number in off)
        if not plan["rows"] or not self.claims:
            return
        needed = {(path, n) for path, claims in self.claims.items()
                  for _,n,_,scope,_,kind in claims if scope=="prior" and kind in {"negative","pending"}}
        records = {}
        accepted=defaultdict(dict)
        for record in plan["records"]:
            key = (record["member_path"], record["source_row"])
            if key in needed:
                records[key] = record
            if record["disposition"]=="accepted":
                accepted[record["member_path"]][record["source_row"]]=record
        held=[]
        for doc in plan["documents"]:
            path=doc["member_path"]
            if not self.claims.get(path) or not accepted.get(path):
                continue
            targets=accepted[path]
            headers=doc["header_rows"]
            buckets=defaultdict(dict)
            prior = defaultdict(list)
            for section,n,c,scope,target,kind in self.claims[path]:
                if scope=="prior":
                    # The source has not begun a transaction under this header
                    # yet. A closed reference to an earlier event in its cover
                    # does not nominate a later data record.
                    if section is not None and n > section and kind in {"negative","pending"}:
                        prior[section].append((n,c))
                    continue
                if section is None:
                    # A preamble is not a posting. A source-wide statement
                    # survives even if the original header is on a later row.
                    # With no proved posting/section, a local adverse statement
                    # stays uncertain rather than acquiring a fictitious row.
                    if scope == "row" and target == n:
                        if kind == "positive":
                            continue
                        scope, target, kind = "sheet", None, "pending"
                    elif scope == "section":
                        section = headers[0]
                if scope=="row":
                    if target not in targets:
                        if kind=="positive" or n not in targets:
                            continue
                        # A reference to another extant row in the same table
                        # never applies to the reporting row by default.
                        if section is None:
                            continue
                        pos=bisect_right(headers,section)
                        stop=headers[pos] if pos<len(headers) else doc["source_rows"]+1
                        if section<target<stop:
                            continue
                        target,kind=n,"pending"
                    elif headers[bisect_right(headers,target)-1]!=section:
                        if kind=="positive":
                            continue
                        kind="pending"
                    key=("row",target)
                else:
                    key=(scope,section if scope=="section" else None)
                refs=buckets[key].setdefault(kind,[])
                if len(refs)<8 and (n,c) not in refs:
                    refs.append((n,c))
            prior = {region: _prior_witnesses(path, notes, records) for region,notes in prior.items()}
            for n,record in targets.items():
                region = headers[bisect_right(headers,n)-1]
                keys=[("sheet",None),("row",n),("section",region)]
                claims=[buckets[k] for k in keys if k in buckets]
                kinds={kind for group in claims for kind in group}
                relative = None
                if region in prior and not kinds.intersection({"negative","pending"}):
                    bounds = _reported_interval(record)
                    witnesses, clock_domain = prior[region]
                    relative = next(((source, col) for upper, source, col in witnesses if source != n and
                                     not (bounds and bounds[2] == clock_domain and upper is not None
                                          and bounds[0] >= upper)), None)
                    if relative:
                        claims.append({"pending":[relative]})
                        kinds.add("pending")
                positive = "positive" in kinds or (path,n) in self.success
                if not kinds & {"negative","pending"} and ("follow_up" not in kinds or positive):
                    continue
                pending = "pending" in kinds or positive or "negative" not in kinds
                reason="unknown_status" if pending else "failed_transaction"
                coords=sorted({coord for group in claims for kind,refs in group.items() if kind!="positive" for coord in refs})
                hints="、".join(f"R{r}C{c}" for r,c in coords[:8])
                report="原说明对本笔资金成立的作用待核。" if pending else "原说明明确本笔未形成实际资金收付。"
                if relative:
                    report="本行不能排除属于原说明中被拒的前笔，所指记录待核。"
                keep={"sheet","source_row",*table.FIELD_EVIDENCE_DETAILS,*table.TIME_EVIDENCE_DETAILS,*table.table_contracts.DETAILS_FIELDS}
                details={k:v for k,v in record["details"].items() if k in keep}
                details.update(reason=f"{hints}。{report}已保留来源原格。",financial_effect="undetermined" if pending else "not_a_flow")
                if pending:details["validation_issues"]=reason
                else:details["reported_status"]="explicit_failure"
                record.update(disposition="unresolved" if pending else "non_transaction",reason_code=reason,details=details)
                held.append([record["record_no"],reason])
        if held:
            removed={n for n,_ in held}
            plan["rows"][:]=[r for r in plan["rows"] if r["_source_row"] not in removed]
            # Policy 3 bounds a note row written at 00:00:00 to its whole day; a preview held under 2 is read again.
            plan[table.SOURCE_POSTING_HOLDS_KEY]={"policy":3,"held":held}
