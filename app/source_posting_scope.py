"""Exclude source-reported applications and non-postings from bank cash."""
from collections import defaultdict
from bisect import bisect_right
from datetime import datetime, timedelta
import json
import re
import unicodedata

from . import posting_proposal, retained_directions as original, table_amount_sign
from . import table_import as table

# The reading of posting statements, pinned with the reread generation
# (services.upgrade_reread.readings_digest). 2: the parties write a
# transaction's summary and remark, so neither states whether it, another row
# or the table was posted (user ruling of 2026-12-24).
READING = "posting-statement-reading-v2"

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
_EFFECT_STATEMENT = "交易效力说明"
_ADDITIONAL_NOTES = {"附注", "资金说明", "金额说明", _EFFECT_STATEMENT}
# Headings read in this order (PostingEvidence._columns). A column the
# transaction's parties write in states nothing about its posting, whatever
# else the heading names (备注标识, 失败原因/备注).
_PARTIES_HEADING = re.compile(
    r"摘要|备注|附言|附注|附记|用途|事由|留言|附加信息|商品|(?:交易|付款|收款|支付|转账|汇款|申请)(?:原因|理由)|"
    r"memo|remark|purpose|narrative|comment", re.I)
# A column in which the source itself reports whether a transaction went through.
_OUTCOME_HEADING = re.compile(
    r"状态|结果|效力|有效|是否|成败|成功|失败|标志|标识|标记|拒|退回|退汇|退票|错误|异常|响应|应答|返回|反馈|回执|"
    r"与否|(?:交易|处理|受理|执行|入账|记账|扣款|支付|到账)(?:情况|意见)|"
    r"(?:处理|受理|执行|入账|记账|到账|扣款|退款|银行|系统)(?:说明|描述)|"
    r"status|result|error|response", re.I)
# What opens a cell of a line the source itself adds to its table: a total, a
# balance, who printed it, a footnote (合 计 人民币, 期末余额, 制表人 张三, 注：).
# A printed table may space the characters out (期 末 余 额). It must end there,
# since the cell may name a party (合计科技公司).
_SOURCE_LINE = re.compile(re.sub(
    r"(?=[一-鿿])", r"\\s*",
    r"(?:[0-9]+[年月日])*(?:"
    r"(?:借方|贷方|收入|支出|本页|本月|本日|当日|当页|本年|本期|全部|本表|账户|人民币|交易|金额|笔数|余额)*"
    r"(?:合计|总计|小计|累计|共计|发生额|总额|总金额|总收入|总支出|总笔数|交易笔数)"
    r"(?:人民币|借方|贷方|收入|支出|合计|发生额|金额|笔数|数|元|\(?大写\)?)*|"
    r"(?:期初|期末|上日|上期|上月|昨日|本期|当日|当前|日初|日终)+(?:账户|可用)?(?:余额|结余)|承前页|过次页|"
    r"(?:制表|复核|审核|经办|打印|制单|填表|导出)(?:人员?|员|日期|时间|(?:机构|网点|单位)(?=\s*:))?|柜员号?|"
    r"(?:特别|重要|温馨)?(?:说明|提示)|备注|附注|注释|注)(?=$|[\s:(\[【,.、;/]|[0-9])|"
    r"共\s*[0-9]+(?:笔|条|行|页|项)(?:交易|流水|记录|明细|数据)?(?!\s*[\u4e00-\u9fff])|以下(?:空白|无|为空)"))
# In a cell that holds a number, a time or an account but no name, a total is
# told by the word it ends with, whatever period or side it names before it
# (7月份合计, 转入合计, 一季度发生额共6笔); 余额宝 and 总金库 end otherwise.
_TOTAL_WORDS = re.compile(
    r"(?:合计|总计|小计|累计|共计|总额|总数|发生额|笔数|总(?:金额|借方|贷方|收入|支出)|(?:借方|贷方|收入|支出|转入|转出)金额)"
    r"(?:借方|贷方|收入|支出|发生额|金额|笔数|数|元|大写|共)*$|"
    r"(?:[期年月日季][初末终]|[上前本当昨今][日月年期页季天]|当前|账面)(?:账户|账面)?(?:余额|结余|结存|结转)$|"
    r"[承转过接][前上次下]页$|^[本当全][日月年页期季]计$")
# These tell a line that shows no more of a transaction than a time and a sum.
# Those ending in a balance also stand for the account a payment was made from
# (支付宝余额), so such a line must hold its sum.
_LINE_WORDS = re.compile(
    r"^(?:制表|复核|审核|经办|打印|制单|填表|导出|操作)(?:人|员|日期|时间|柜员|(?:机构|网点|单位):|(?![一-鿿]))|^柜员|"
    r"^(?:特别|重要|温馨)?(?:说明|提示|备注|附注|注释|注)(?![一-鿿])|^第[0-9]+页|"
    r"^以下(?:空白|无|为空)")
_SUM_WORDS = re.compile(r"(?:余额|结余|结存|金额|汇总|记录数)$")
_HAN = re.compile(r"[一-鿿]+")
_CURRENCY_WORDS = re.compile(r"人民币|RMB|CNY|元(?![一-鿿])", re.I)
_SERIAL_HEADING = re.compile(r"(?:序|编|行|项|笔)[号次数]|no\.?|#", re.I)
# What stands in place of a time, or writes one, without saying anything else (无, 不详, 2026年7月1日星期三).
_NO_TIME_WORDS = re.compile(r"[年月日号时分秒点整上中下午晚凌晨早星期周礼拜一二三四五六天]|无|不详|未知|未提供|暂缺|缺失|空白?")
_NAME_HEADING = re.compile(r"户名|名称|姓名|name", re.I)
# Any other description is free text (交易说明, 业务描述, 交易内容).
_DESCRIPTION_HEADING = re.compile(r"说明|描述|内容|description|detail", re.I)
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


def _own_outcome(value):
    """Whether a whole cell speaks of its own row: a closed statement, or one that opens by naming the row (本笔已撤销)."""
    text = unicodedata.normalize("NFKC", value).strip().rstrip("。.")
    events = list(_SUBJECT.finditer(text))
    return (_predicate(text) is not None if not events else
            events[0].start() == 0 and all(event["scope"] in _CURRENT for event in events))


def _prose(text):
    """How many Chinese characters of a cell say something else than a time or its absence."""
    return sum(map(len, _HAN.findall(_NO_TIME_WORDS.sub("", text))))


def _claims(value, row, *, statement_field=True, mention=True, failure_word=True, identifiers=True):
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
        if identifiers and statement_field and compound and sentence != compound[0] and not events:
            # An identifier doesn't designate a source row. Its remaining
            # free text still needs independent evidence for its own use.
            # Only a trial review of notes asks for it (``identifiers``).
            yield "row", row, "pending"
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


class PostingEvidence:
    """Read original cells as the member reader consumes them, before staging.

    A statement about postings counts where the source makes it: above the
    header, in a header, in a line of its own among the rows, or in a
    transaction's outcome column. A transaction's summary, remark and purpose
    describe the payment in its parties' words and state nothing about it.
    ``notes`` reads those cells too, for the owner's trial review of notes and
    for recognising the direct payer/payee layout.
    """
    def __init__(self, selection=None, *, notes=False):
        self.selection=selection
        self.notes = bool(selection) or notes
        self.sections = {}
        self.claims = defaultdict(list)
        self.success = set()

    @staticmethod
    def _columns(names, notes, statuses):
        """(outcome columns, unrecognised columns) of a section's transaction rows; the rest are the parties' words."""
        outcomes, others = set(), set()
        for i, name in enumerate(names):
            if i in statuses or name == _EFFECT_STATEMENT or name in table_amount_sign.KIND_HEADINGS:
                outcomes.add(i)
            elif i not in notes and not _PARTIES_HEADING.search(name):
                if _OUTCOME_HEADING.search(name):
                    outcomes.add(i)
                elif not _DESCRIPTION_HEADING.search(name):
                    others.add(i)
        return frozenset(outcomes), frozenset(others)

    @staticmethod
    def _source_line(row, names, others, shown, typed):
        """Whether a row that was not booked is a line of the source's own (a total, a footer), read whole.

        ``shown``: what of a transaction its cells show; ``typed``: its columns
        of a time, an account, a currency or a sum, whose cells hold no name
        (table_import._row_evidence). ``others``: the columns its parties do
        not write in. Where nothing settles it the row is no such line: what its
        note says then changes nothing.
        """
        if "total" in shown:
            return True
        if {"time", "account", "direction"} <= shown or {"time", "accounts"} <= shown:
            return False
        said = {i: unicodedata.normalize("NFKC", raw).strip() for i, cell in enumerate(row)
                if isinstance(raw := table._raw(cell), str) and raw.strip()}
        count = len(shown & {"time", "account", "accounts", "direction", "sum"})
        for i, text in said.items():
            words = _CURRENCY_WORDS.sub("", re.sub(r"\s+", "", text))
            total = any(map(_TOTAL_WORDS.search, _HAN.findall(words)))
            opens = _SOURCE_LINE.match(text)
            party = i < len(names) and i not in others
            name = i < len(names) and _NAME_HEADING.search(names[i])
            if (i in typed or not i) and not party and not name:
                if total or (opens or _LINE_WORDS.search(words) or "sum" in shown and _SUM_WORDS.search(words)) and (
                        typed.get(i) == "time" or count < 3 and "account" not in shown):
                    return True
            elif opens and (count < 2 and (not party or not i) or total and not party and not shown & {"account", "direction"}):
                return True
        first = min(said, default=None)
        if first and all(i < len(names) and i not in others for i in said):
            # Text in the parties' columns alone goes on from the row above,
            # unless it opens like a footnote itself (注：).
            return any(map(_SOURCE_LINE.match, said.values()))
        if first == 0 and "footer" in shown and _prose(said[0]):
            return not (names and _NAME_HEADING.search(names[0]))
        # A number or a time gives way to words only in such a line (盖章, 以下无正文).
        return count < 2 and "account" not in shown and any(
            _prose(text) > 1 for i, text in said.items()
            if typed.get(i) == "time" or not i and names and _SERIAL_HEADING.fullmatch(names[0]))

    def observe(self, path, header_row, headings, row, number, *, is_header=False, bound_columns=(),
                booked=False, evidence=(frozenset(), {})):
        """``booked``: the row was accepted as a transaction. ``evidence``, for the others: what of a transaction
        their cells show, and their typed columns (table_import._row_evidence)."""
        key = (path, header_row)
        fields = self.sections.get(key)
        if fields is None:
            names = [table._norm(table._text(h)) for h in headings]
            notes = frozenset(i for i,n in enumerate(names) if n in original._NOTE_HEADINGS | _ADDITIONAL_NOTES)
            statuses = tuple(i for i,n in enumerate(names) if n in table._ALIASES["status"])
            fields = (notes, statuses, *self._columns(names, notes, statuses), names) if header_row else (
                frozenset(), (), frozenset(), frozenset(), [])
            self.sections[key] = fields
        notes,statuses,outcomes,others,names = fields
        aligned = len(row)==len(headings)
        choice = posting_proposal.selected_choice(self.selection, number) if self.selection else ""
        if aligned and not is_header and any(table._enum(row[c]) in _STRONG_STATUS for c in statuses):
            self.success.add((path,number))
        # Below the header, a line of the source's own is read whole. In any
        # other row the parties' columns are not read, also where the row
        # cannot be booked or only continues a note wrapped from the row above.
        entry = (not self.notes and header_row is not None and not is_header
                 and (booked or not self._source_line(row, names, others, *evidence)))
        shown = entry and (booked or len(evidence[0] - {"footer"}) > 1)
        for i,cell in enumerate(row):
            if entry and i not in outcomes and i not in others:
                continue
            if i + 1 in bound_columns:
                # A complete scale or endpoint declaration already has an
                # independent consumer and does not state a posting outcome.
                continue
            raw=table._raw(cell)
            if not isinstance(raw,str) or not raw.strip():
                continue
            nominated = i in notes or i in statuses
            if shown and i in others and not _own_outcome(raw):
                # An unrecognised column counts only where its whole cell says
                # that this transaction was not posted (未入账).
                continue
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
                                             identifiers=self.notes):
                if (entry and (shown or i in outcomes) and names[i] != _EFFECT_STATEMENT
                        and (scope, target) != ("row", number)):
                    # An outcome cell reports its own transaction: R14 there is
                    # a response code, no row number.
                    if kind == "positive":
                        continue
                    scope, target, kind = "row", number, "pending"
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
            # Policy 3 bounds a note row written at 00:00:00 to its whole day. 4 reads no transaction's
            # summary or remark. A preview held under an earlier policy is read again.
            plan[table.SOURCE_POSTING_HOLDS_KEY]={"policy":4,"held":held}
