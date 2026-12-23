"""Verify actual model-facing WeKnora tool replies against this edition, never filenames or query echoes."""
from html import unescape
import json
import re
import unicodedata
from typing import NamedTuple

from . import amount_binding
from .amount_binding import (CODE, EXTENT, FAILURE, PAYMENT_MODIFIER, RESERVATION, WHEN, period,
                             same_subject, subjects, visible_text)
from .materials import read_original, reread

UUID = r"[0-9a-f]{8}-(?:[0-9a-f]{4}-){3}[0-9a-f]{12}"
TECH = re.compile(r"(?i)[（(]?\s*(?:(?:knowledge(?:_base)?[_ ]?id|chunk[_ ]?id|(?:知识(?:库)?|分块|文档)\s*ID)"
                  r"\s*[:=：]\s*)?[\x60]?" + UUID + r"[\x60]?\s*[)）]?")
_EXT = r"\.(?:docx|xlsx|md|txt|pdf|csv|png|jpe?g)"
_QUOTED = r'[《「『“"\x60〈]([^》」』”"\x60〉\n\r]{1,180}' + _EXT + r')[》」』”"\x60〉]'
_BARE = r"[\w.-]{1,180}" + _EXT + r"(?: · \d{2} of \d{2}\.md)?"


def _file_pattern(names=()):
    # Registered labels can have spaces (including the engine's part suffix).
    # Also capture unknown filenames in full, never a registered suffix of one.
    choices = [re.escape(name) for name in sorted(names, key=len, reverse=True)]
    bare = "|".join([*choices, _BARE])
    end = r"(?:(?![\w-]|\.[\w.]| · \d{2} of \d{2}\.md)|(?=中|内|的|记载|显示|载明|合同|订单|编号))"
    return re.compile(_QUOTED + r"|(?<![\w.-])(?:" + bare + ")" + end, re.I)


FILE = _file_pattern()
CHUNK = re.compile(r"<chunk\s+([^>]{1,2048})>(.*?)</chunk>", re.S)
ATTR = re.compile(r'\b([a-z_]+)="([^"]+)"')


def raw_text(serialized):
    content = json.loads(serialized)
    if isinstance(content, list):
        return "\n".join(x["text"] for x in content if isinstance(x, dict)
                         and x.get("type") == "text" and isinstance(x.get("text"), str))
    return content if isinstance(content, str) else ""


def chunk_owners(documents):
    """A chunk belongs to exactly one engine input, which belongs to exactly one original."""
    owners, parts = {}, set()
    for doc in documents:
        listed = [p["id"] for p in doc.get("parts", [doc])]
        if (not listed or listed[0] != doc["id"] or not all(isinstance(p, str) and p for p in listed)
                or len(set(listed)) != len(listed) or parts.intersection(listed)):
            raise ValueError("Ambiguous engine input")
        parts.update(listed)
        for chunk in doc["chunks"]:
            key = chunk["id"]
            # Editions before partitioning have no parts and may omit knowledge_id.
            part = chunk.get("knowledge_id", doc["id"] if "parts" not in doc else None)
            if not isinstance(key, str) or not key or key in owners or part not in listed:
                raise ValueError("Ambiguous source chunk")
            owners[key] = (doc, chunk, part)
    return owners


def check_citations(view):
    chunks = chunk_owners(view["documents"])
    parts = {part["id"] for d in view["documents"] for part in d.get("parts") or [d]}
    for page in view["pages"]:
        docids = {x.partition("|")[0] for x in page.get("source_refs") or []}
        if docids - parts:
            raise ValueError("Unknown source")
        for cid in page.get("chunk_refs") or []:
            if cid not in chunks or chunks[cid][2] not in docids:
                raise ValueError("Unknown evidence chunk")


def matched_chunks(documents, evidence):
    """The two pinned read tools return chunk attributes + content, not just a document title."""
    known = chunk_owners(documents)
    seen = {}
    for item in evidence:
        text = raw_text(item)
        for attrs, body in CHUNK.findall(text):
            ids = dict(ATTR.findall(attrs))
            pair = known.get(ids.get("chunk_id"))
            if not pair:
                continue
            doc, chunk, did = pair
            if ids.get("knowledge_id", did if len(doc.get("parts", [])) <= 1 else None) != did:
                continue
            if ids.get("chunk_index") != str(chunk["chunk_index"]):
                continue
            expected = chunk["content"].strip()
            content = re.search(r"<content>(.*?)</content>", body, re.S)
            if content and expected and expected in (content[1].strip(), unescape(content[1].strip())):
                seen[chunk["id"]] = (doc, chunk)
    return list(seen.values())


def amounts_in_yuan(text):
    return {fact.value for fact in amount_binding.facts(text) if fact.currency == "CNY" and fact.value is not None}


_ATTRIBUTION = re.compile(r"(?:(?:资料|文件|数据|信息|原文)?来源|出处|出自|原文(?:见)?|[参详]?见|参考(?:文件|资料)?|依据)"
                          r"(?:为|是)?$")
_LABEL_TRIM = " \t（(【】[]-*：:"


def _statement(text, question=""):
    return (any(s.number for s in subjects(text)) or bool(amount_binding.claims(text, ""))
            or next(results(text), None) is not None or bool(_short_category(text, question)))


def _named_statements(text, pattern, question=""):
    """Scope each filename separately, even if a sentence closes two citations."""
    text = visible_text(text)
    if "|" in text:
        # A source in a table applies to all fields in that row, wherever
        # the source column appears. Keep the header for each local check.
        remaining = []
        for block in amount_binding.blocks(text):
            if isinstance(block, amount_binding.TableRow):
                body = pattern.sub(" ", block.markdown)
                for value in block.source_fields():
                    if not pattern.search(value):
                        yield value, body
                for hit in pattern.finditer(block.markdown):
                    yield hit[1] or hit[0], body
                remaining.append(body + "\n")
            else:
                remaining.append(block)
        text = "\n".join(remaining)
    # Punctuation inside a registered title is not a sentence boundary.
    plain = pattern.sub(lambda hit: " " * len(hit[0]), text)
    start = 0
    active, body, previous = None, [], ""
    for boundary in re.finditer(r"[。；;！？!?\r\n]+|$", plain):
        row = text[start:boundary.start()]
        start = boundary.end()
        offset = 0
        if active and not text[start:].strip(" \t\r\n*") and _own_summary("".join(body), row):
            # The answer's own last words are not a statement of the last file
            # quoted; the whole answer's check still covers them.
            break
        hits = list(pattern.finditer(row))
        for i, hit in enumerate(hits):
            name = hit[1] or hit[0]
            prefix = row[offset:hit.start()]
            offset = hit.end()
            tail = row[offset:hits[i+1].start() if i+1 < len(hits) else len(row)]
            label = prefix.strip(_LABEL_TRIM)
            heading = prefix.lstrip().startswith("#")
            # A suffix can close a claim on this line or on the previous
            # line. A leading title remains in force up to the next title.
            inline = (not heading and _statement(prefix, question) and
                      (_ATTRIBUTION.search(label) or prefix.rstrip().endswith(("（", "(")) or not _statement(tail)))
            if active:
                yield active, "".join(body) + prefix
                active, body, prefix = None, [], "" if not inline else prefix
            if inline:
                yield name, prefix
            elif (not heading and previous and _statement(previous, question)
                  and (_ATTRIBUTION.fullmatch(label) or (not label and not _statement(tail)))):
                yield name, previous
            else:
                active, body = name, [prefix + " "]
            previous = ""
        rest = row[offset:] + boundary[0]
        if active:
            body.append(rest)
        elif previous and (_CONTINUATION.match(rest) or rest.lstrip().startswith(("-", "*", "+", "|"))):
            previous += rest
        else:
            previous = rest
    if active:
        yield active, "".join(body)


_NOT_PROVEN = (r"(?:根据)?现有材料|(?:目前|现在)?(?:尚)?(?:无法|不能)(?:确认|认定|证明)(?:该笔)?(?:退款|款项)?(?:是否)?(?:已经?)?(?:实际)?到账")
_SUMMARY_PART = re.compile(rf"\s*(?:但是?|且|而)?\s*(?:(?:(?:退款申请|登记编号)?\s*{CODE.pattern}\s*(?:的)?\s*)?"
                           rf"{amount_binding.APPLIED}|{_NOT_PROVEN})\s*")
_SUMMARY = re.compile(r"\**(?:综上(?:所述)?|总之)[ \t*]*[，,：:](.+)")


def _own_summary(before, row):
    """An unindented closing paragraph outside any quotation, made only of the record, its applied amount and what is unproven."""
    if (not re.search(r"\n[ \t]*\n\s*$", before) or before.count('"') % 2
            or any(before.count(left) != before.count(right) for left, right in ("“”", "‘’", "「」", "『』"))
            or re.search(r"(?m)^\s*(?:>|#|```|~~~)|如下\s*[:：]", before)):
        return False
    found = _SUMMARY.fullmatch(row.strip("\r\n"))
    return bool(found) and all(_SUMMARY_PART.fullmatch(part) for part in re.split(r"[，,](?!\d{3})", found[1]))


_CONTINUATION = re.compile(r"\s*(?:该笔|这笔|此笔|该款|上述款|该合同|款项|退款|已经?|尚未|未|其?[收付]款|其的?性质)")
_ACTION = re.compile(r"退款|支付(?!人|方|单位)|(?<!预)付款(?!人|方|单位)|[到入]账|收款(?!人|方|单位)")
_SAME_ACTION = re.compile(rf"\s*(?:该|这|此)笔\s*({_ACTION.pattern})")
_CLASSIFY = r"(?:并非|并?不?(?:就?是|属于|系|为|计入|归入|认定为|归类为|视作))"
_NATURE = rf"(?:的?性质\s*(?:[:：]\s*{_CLASSIFY}?|{_CLASSIFY}))"
_CLASSIFIED = re.compile(rf"(退款|款项|预付款|支付)({_NATURE}|{_CLASSIFY})(?:一笔)?"
                         r"(?![\u4e00-\u9fff]{1,23}元(?:$|\s))([\u4e00-\u9fff]{2,24})(?![\u4e00-\u9fff\d])")
_CONTINUED_PREDICATE = re.compile(
    rf"\s*(?:但|却|而)?(?:该笔|这笔|该|其)?(?:交易|款项)?(?:最终|实际)?"
    rf"(?P<predicate>(?:已经?)?(?:完成|成功|{FAILURE})|{_NATURE}|{_CLASSIFY})")


class Action(NamedTuple):
    verb: str
    dates: frozenset
    parties: frozenset
    amounts: frozenset = frozenset()

    @classmethod
    def read(cls, clause, verb):
        dates, parties = amount_binding.action_scope(clause[:verb.end()])
        facts = amount_binding.action_facts(clause.rstrip("？?"))
        dates |= frozenset(f.when for f in facts if f.when)
        parties |= frozenset(party for f in facts for party in f.parties)
        return cls(verb[0], dates, parties, _amount_keys(facts))

    def in_question(self, question):
        verb = _ACTION.search(question)
        if not verb or verb[0] != self.verb:
            return self
        asked = Action.read(question, verb)
        return Action(self.verb, self.dates | asked.dates, self.parties | asked.parties,
                      self.amounts | asked.amounts)

    def matches(self, dates, parties, amounts):
        return ((not self.dates or {period(d) for d in self.dates} == {period(d) for d in dates})
                and self.parties.issubset(parties) and (not self.amounts or self.amounts == amounts))


def _amount_keys(facts):
    return frozenset((fact.currency, fact.value) for fact in facts
                     if fact.value is not None and fact.currency and not fact.comparison and not fact.uncertain)


def _predicates(row, action):
    """Keep the referent separate from the predicate asserted about it."""
    row = re.sub(rf"[（(]\s*(其?{_NATURE}[^()（）]+)[）)]", r"，\1", row)
    for part in amount_binding.payment_clauses(row):
        for clause in re.split(rf"(?<=\S)(?<!性质)(?=并非)|并(?=(?:已|未|完成|成功|失败|{_CLASSIFY}))", part):
            if not clause.strip():
                continue
            if action and (continuation := _CONTINUED_PREDICATE.match(clause)) and not subjects(clause):
                clause = action.verb + clause[continuation.start("predicate"):]
            elif action and (ref := _SAME_ACTION.match(clause)) and ref[1] == action.verb and not subjects(clause):
                # An explicit reference repeats the verb, not necessarily
                # the date and parties identifying that very occurrence.
                clause = clause[ref.start(1):]
            else:
                verbs = list(_ACTION.finditer(clause))
                action = None
                if len(verbs) == 1:
                    verb, = verbs
                    action = Action.read(clause, verb)
            yield clause, action


def _scoped_statements(text):
    """A continuation can refer only to the immediately preceding record in the same block."""
    # A reservation on a whole quote covers the predicates and any nested
    # signature. It also ends the scope for subsequent references.
    for line in amount_binding.assertion_lines(visible_text(FILE.sub(" ", text))):
        previous = frozenset()
        action = None
        for row, term in amount_binding.sentences(line):
            owners = previous if _CONTINUATION.match(row) else frozenset()
            if len(owners) != 1 or not (re.match(rf"\s*其{_NATURE}", row) or _SAME_ACTION.match(row)):
                action = None
            previous = term.owners if term and not term.uncertain else frozenset()
            if row.endswith(("?", "？")) or re.search(r"[吗么呢][了吧]?[。\s”」]*$", row):
                action = None
                continue
            if action:
                previous |= owners
            # Keep a trailing qualification with the assertion it modifies.
            row = re.sub(rf"[，,]\s*(?={RESERVATION})", "", row.rstrip("。!！"))
            for part, action in _predicates(row, action):
                clause, notes = amount_binding.record_statuses(part)
                # Strip the individual notes before looking for an outer
                # denial or reservation. B's 未签署 does not qualify A.
                if notes:
                    # An independent payment has its own status. Its failure
                    # or reservation says nothing about the signature.
                    scope = clause
                    if verb := _FINANCIAL.search(clause):
                        scope = re.sub(r"未能(?:确认)?\s*$", "", clause[:verb.start()])
                    if not (_UNCERTAIN.search(scope) or re.search(RESERVATION, scope)
                            or re.search(r"否认|并非|不属实", scope)):
                        for note, refs in notes:
                            yield note, refs, None
                explicit = subjects(clause)
                # A matched reference was resolved by _predicates. If the
                # reference remains, the preceding action did not match.
                if not explicit and _SAME_ACTION.match(clause):
                    previous = owners = frozenset()
                    action = None
                else:
                    previous |= explicit
                    owners = explicit or owners
                yield clause, owners, action


def attributed_statements(text):
    for clause, owners, _ in _scoped_statements(text):
        yield clause, owners


def statements(text):
    for clause, _ in attributed_statements(text):
        yield clause


def _arrivals(text):
    for (kind, positive, owners, _), _phrase in results(text):
        if kind == "arrival" and positive:
            yield owners


def asserts_paid(text):
    return any(True for _ in _arrivals(text))


_RECEIPT = (rf"(?:(?:退款)?[到入][账帐]|收款(?!人|方|单位|账户)|收到(?:了)?(?:该笔|这笔|此笔)?(?:{EXTENT})?"
            r"(?:退款|款项|货款|款)(?!申请|通知|回单|凭证|材料|单据|证明|信息))")
_STATUS = r"(?:已经?|(?<=未)|(?<=未曾)|(?<=未能)|(?<=没有)|(?<=不曾)|(?<=并非))"
_TERMINAL = rf"(?:已经?)?(?:完成|成功|{FAILURE})"
_FUNDS = rf"(?:了)?(?:[该这此]笔|上述)?(?:{EXTENT})?(?:退还的)?(?:预付款|退款|货款|款项)"
_PAPER = r"(?!申请|通知|回单|凭证|材料|单据|证明|信息)"
_RESULT = re.compile(
    r"(?P<approval>获(?:得)?批(?:准)?|已(?:经)?(?:予以|被|正式)?批准|审批(?:已|未)?通过|(?<=未)批准|(?:已)?通过审批|批准通过)"
    rf"|(?P<refund>退款{_TERMINAL}|{_STATUS}(?:成功|完成|{EXTENT})?退款(?![到入]账))"
    rf"|(?P<performance>(?:{_STATUS}|实际)(?:{EXTENT})?(?:履行了?退款义务|(?:向[\u4e00-\u9fff]{{1,24}}?)?(?:退还|返还)"
    rf"|[把将]{_FUNDS}(?:退还?|返还)|退清|转账|汇入|存入)"
    rf"|(?:退还|返还|支付)了|(?:收取|收到){_FUNDS}{_PAPER})"
    rf"|(?P<classification>{_CLASSIFIED.pattern})"
    rf"|(?P<payment>(?:支付|付款|打款){_TERMINAL}"
    rf"|{_STATUS}{PAYMENT_MODIFIER}{{0,3}}(?:向[\u4e00-\u9fff]{{1,24}}?)?(?:支付|付款?|打款)"
    r"|实付(?=\s*(?:金额|[（(:：]|\d)))"
    r"|(?P<settled>已经?结清|结清了)"
    r"|(?P<fee>已(?:经|完成)?缴费|完成缴费|缴费(?:已)?(?:完成|成功))"
    rf"|(?P<arrival>(?:{_STATUS}|成功|确认|{EXTENT}){PAYMENT_MODIFIER}{{0,3}}{_RECEIPT}"
    rf"|{_RECEIPT}(?:了|{_TERMINAL})|(?:款项|退款|货款)已经?收到|已经?(?:{EXTENT})收到(?=[了\s]|$)"
    r"|实际[到入]账(?:金额)?(?:为|是)(?=[ ¥￥]*\d))"
    r"|(?P<missing>(?:未|没有)(?:记载|注明|列明)(?:该)?金额|没有金额)"
    r"|(?P<custody>(?:保管|存放|寄存|封存)(?:在|于|地点[为是:：])[^，,。；;]+)"
    r"|(?P<signing>(?:在|于)[^，,。；;]{1,32}?(?:签署|签订)|(?:签署|签订)(?:(?:于|地(?:点)?[为是:：])[^，,。；;]{1,32})?)")
_UNCERTAIN = re.compile(r"无法|不能|是否|能否|不(?:能|代表|证明|等于|表示|足以|确定)|未(?:能|知|确认|核实|证明)|待核|难以|假如|如果|拟|计划|可能|尚无证据|无证据")
_DENIED = re.compile(r"未|并非|否认|尚无|没有|并无|不是|不予|不曾|无证据|不$")
_FINANCIAL = re.compile(r"退款|预付款|退还|返还|收款|收取|收妥|收讫|收到|支付|付款|转账|[到入]账|还款")
_ASSERTIVE = re.compile(rf"已经?(?!更正)|没有|未曾|未能|{FAILURE}|完成|成功|投资收益|收讫|收妥")


class PaymentDetail(NamedTuple):
    extent: str
    when: str
    parties: frozenset
    failure: str
    amounts: frozenset

    @classmethod
    def read(cls, facts, before, phrase, failure):
        modifier = re.search(rf"(?:{EXTENT}|{WHEN})$", before)
        text = (modifier[0] if modifier else "") + phrase
        extent = re.search(EXTENT, text)
        when = re.search(WHEN, text)
        extent = extent[0] if extent else ""
        if extent in ("全部", "足额", "悉数", "全数"):
            extent = "全额"
        parties = frozenset(party for fact in facts for party in fact.parties)
        times = {fact.when for fact in facts if fact.when}
        attached = next(iter(times)) if len(times) == 1 else ""
        # 未能 modifies the result verb here, not the certainty of a report.
        failure = re.sub(r"^(?:未能|没有)(?=成功|完成)", "未", failure)
        return cls(extent, when[0] if when else attached, parties, failure, _amount_keys(facts))


def results(text):
    for clause, codes, occurrence in _scoped_statements(text):
        facts = None
        matches = list(_RESULT.finditer(clause))
        # A recognized outcome never certifies an unparsed second assertion.
        # Preserve uncertain statements, but do not use them as proof.
        remainder = _RESULT.sub(" ", clause)
        if ((_FINANCIAL.search(clause) and _ASSERTIVE.search(remainder) or re.search(_NATURE, remainder))
                and not (_UNCERTAIN.search(clause) or re.search(RESERVATION, clause))):
            yield ("unresolved", True, codes, clause.strip()), clause.strip()
        for index, match in enumerate(matches):
            before = clause[max(0, match.start()-30):match.start()]
            after = clause[match.end():match.end()+12]
            # “未能到账” denies the action. “未能确认已到账” is uncertain.
            context = before.removesuffix("未能") if match.lastgroup in ("arrival", "payment", "refund") else before
            if (_UNCERTAIN.search(context) or re.match(RESERVATION, after.lstrip(" （("))
                    or (match[0].startswith("确认") and before.endswith(("未", "待")))):
                continue
            if "若" in before or after.startswith(("后", "之后", "方可", "才")):
                yield ("condition", True, codes, clause.strip()), match[0]
                continue
            place = ""
            if match.lastgroup in ("arrival", "payment", "refund"):
                # A qualification after the scalar belongs to this action.
                # Stop before the next predicate, even inside the same clause.
                end = matches[index + 1].start() if index + 1 < len(matches) else len(clause)
                if amount_binding.qualified_outcome(clause[match.end():end]):
                    continue
                if facts is None:
                    facts = amount_binding.action_facts(clause)
                # A separately quantified unpaid balance does not deny that
                # another instalment was paid. Its amount has its own role.
                if (match.lastgroup == "payment" and before.endswith("未")
                        and any(f.role == "未付" and f.value is not None for f in facts)):
                    continue
                # A pending payment need not have failed. Keep the stated
                # outcome separate from both non-payment and success.
                failure = re.search(FAILURE, match[0])
                place = PaymentDetail.read(facts, before, match[0], failure[0] if failure else "")
            elif match.lastgroup == "custody":
                if not codes:
                    continue
                place = match[0]
            elif match.lastgroup == "performance":
                # A statement about carrying out a return needs its own
                # evidence. It cannot serve as a bank receipt or vice versa.
                place = clause.strip()
            elif match.lastgroup == "signing":
                place = re.sub(r"^[在于]|签[署订](?:于|地(?:点)?[为是:：])?", "", match[0]).strip()
            positive = not _DENIED.search(before) and match[0] != "审批未通过"
            if match.lastgroup == "classification":
                action, relation, category = _CLASSIFIED.fullmatch(match[0]).groups()
                positive = positive and not re.search("不|非", relation)
                if not occurrence or occurrence.verb != action:
                    occurrence = Action(action, *amount_binding.action_scope(clause[:match.start() + len(action)]))
                place = occurrence, category
            elif isinstance(place, PaymentDetail):
                positive = positive and not place.failure
            yield (match.lastgroup, positive, codes, place), match[0]


def _separate_refunds(outcomes):
    """Keep distinct, individually quantified refund actions together only on their source line."""
    by_scope = {}
    for kind, positive, owners, detail in outcomes:
        if (kind == "refund" and positive and len(owners) == 1 and detail.when
                and len(detail.amounts) == 1):
            (unit, value), = detail.amounts
            scope = amount_binding.RefundScope(owners, period(detail.when), detail.parties, unit)
            by_scope.setdefault(scope, set()).add(value)
    for scope, values in by_scope.items():
        if len(values) > 1:
            yield scope, frozenset(values)


class Records(NamedTuple):
    """Comparable observations. Never carry an owner between blocks or documents."""
    identifiers: set
    outcomes: set
    amounts: set
    refund_sets: set

    @classmethod
    def read(cls, blocks):
        records = cls(set(), set(), set(), set())
        for text in blocks:
            text, observations = amount_binding.assertions(text, carrier=True)
            records.identifiers.update(s for s in subjects(text) if s.number)
            for line in text.splitlines():
                outcomes = {outcome for outcome, _ in results(line)}
                records.outcomes.update(outcomes)
                records.refund_sets.update(_separate_refunds(outcomes))
            records.amounts.update(observations)
        return records

    @classmethod
    def combine(cls, records):
        combined = cls(set(), set(), set(), set())
        for record in records:
            combined.identifiers.update(record.identifiers)
            combined.outcomes.update(record.outcomes)
            combined.amounts.update(record.amounts)
            combined.refund_sets.update(record.refund_sets)
        return combined

    def common(self, other):
        return Records(self.identifiers & other.identifiers, self.outcomes & other.outcomes,
                       self.amounts & other.amounts, self.refund_sets & other.refund_sets)


def _classification_support(place, target, found, question):
    """A category must belong to the same occurrence. Count also the
    occurrences that have no category of their own before resolving ellipsis.
    """
    action, category = place
    action = action.in_question(question)
    kind = {"退款": "refund", "支付": "payment"}.get(action.verb)
    related, times, people, values = set(), set(), set(), set()
    for name, polarity, refs, detail in found:
        if (target and not same_subject(target, refs)) or (not target and refs):
            continue
        if name == "classification" and detail[0].verb == action.verb:
            occurrence, other = detail
            when, actors, observed = occurrence.dates, occurrence.parties, occurrence.amounts
        elif name == kind:
            other = None
            when = {detail.when} if detail.when else set()
            actors, observed = detail.parties, detail.amounts
        else:
            continue
        if not action.matches(when, actors, observed):
            continue
        times.update(period(d) for d in when)
        people.update(actors)
        values.update(observed)
        if other == category:
            related.add(polarity)
    if len(times) > 1 or len(values) > 1 or len({side for side, _ in people}) != len(people):
        return set()
    return related


def _short_answer(text):
    # Keep the registered label for source selection. Only the answer body
    # can supply a classification or a currency in response to a question.
    trim = _LABEL_TRIM + "\n。，,）)"
    lines = re.sub(r"(?m)^[ \t]*#{1,6}[ \t]+", "", FILE.sub(" ", text)).splitlines()
    answer = "\n".join(line for line in lines if not _ATTRIBUTION.fullmatch(line.strip(trim))).strip(trim)
    if label := _ATTRIBUTION.search(answer):
        answer = answer[:label.start()].strip(trim)
    return answer


def _short_category(text, question):
    # A standalone label asserts no transaction. In a direct question
    # about one action's nature, the answer supplies its classification.
    if "性质" in question:
        verbs = _ACTION.findall(question)
        answer = _short_answer(text)
        if len(verbs) == 1 and re.fullmatch(r"[\u4e00-\u9fff]{2,24}", answer) and not _ACTION.search(answer):
            return verbs[0] + (answer if re.match(_CLASSIFY, answer) else "属于" + answer)


def _refund_continuations(text):
    # A line wrap before an explicit reference does not start a new
    # answer. Never join physical source rows or cross a paragraph break.
    lines = []
    for line in text.splitlines():
        ref = _SAME_ACTION.match(line)
        if ref and ref[1] == "退款" and lines and lines[-1].strip():
            lines[-1] = lines[-1].rstrip(" \t。") + "。" + line
        else:
            lines.append(line)
    return "\n".join(lines)


def unsupported_result(text, found, question=""):
    asked = subjects(question)
    text = _short_category(text, question) or _refund_continuations(text)
    classification = ""
    described_refund = False
    for (kind, positive, codes, place), phrase in results(text):
        target = codes or asked
        if codes and asked and not any(same_subject(codes, {s}) for s in asked):
            return phrase
        if kind == "classification":
            # A resolved reference carries its owner's code. A detached
            # one cannot substitute the refund from the question.
            detached = described_refund and not codes and place[0].verb == "退款"
            if detached or _classification_support(place, target, found, question) != {positive}:
                # Report an unsupported payment first if both claims fail.
                classification = phrase
            continue
        related = set()
        refund = None
        if kind == "refund":
            described_refund = described_refund or bool(codes)
            dates = frozenset([place.when]) if place.when else frozenset()
            refund = Action("退款", dates, place.parties, place.amounts)
            # A reply may describe several completed refunds before
            # classifying one of them. Only fill in an omitted amount.
            if not place.amounts:
                refund = refund.in_question(question)
        for name, polarity, refs, location in found:
            if kind != name or (target and not same_subject(target, refs)):
                continue
            if not target and refs and kind in ("arrival", "missing", "performance"):
                continue
            if isinstance(place, PaymentDetail):
                if place.parties and not place.parties.issubset(location.parties):
                    continue
                if place.when and period(place.when) != period(location.when):
                    continue
                if refund and not refund.matches({location.when}, location.parties, location.amounts):
                    # A denial with no amount cannot prove a distinct refund.
                    if location.amounts or polarity == positive:
                        continue
                if polarity != positive or place.failure != location.failure:
                    return phrase
                if place.extent and location.extent and place.extent != location.extent:
                    return phrase
                if (not place.extent or location.extent) and (not place.when or location.when):
                    related.add(polarity)
                continue
            # A signature alone supplies no place. Competing places on
            # the same record cannot establish a single location.
            if place and location and place != location and polarity:
                return phrase
            if not place or place == location:
                related.add(polarity)
        if related != {positive}:
            return phrase
    return classification


def record_risk(text, records, question="", *, named=False):
    try:
        text, claims = amount_binding.assertions(text, question)
    except ValueError:
        return "amount"
    if unsupported_result(text, records.outcomes, question):
        return "result"
    if not claims and question and (unit := amount_binding.currency_answer(_short_answer(text), question)):
        claims = [unit]
    if claims and not amount_binding.supported(claims, records.amounts, question, records.refund_sets):
        return "amount"
    # A detached result cannot silently promote an application or contract
    # price to a larger transfer. An explicit result amount is checked above.
    transfers = {"payment": "支付", "arrival": "到账", "refund": "退款"}
    for (kind, positive, owners, _), _phrase in results(text) if claims else ():
        if not positive or kind not in transfers:
            continue
        role = transfers[kind]
        target = owners or subjects(question)
        if any(f.role == role and f.value is not None and f.owners == owners for f in claims):
            continue
        receipts = [f for f in records.amounts if f.role == role and f.value is not None
                    and same_subject(target, f.owners) and f.revision != "更正前"]
        for claim in claims:
            if claim.value is not None and claim.role in ("", "申请", "应付", "应收", "总额") and same_subject(target, claim.owners) and any(
                    r.uncertain or (r.currency, r.value) != (claim.currency, claim.value) for r in receipts):
                return "amount"
    # In a multi-file answer the entire question must be grounded, but each
    # named original need only establish the claims assigned to it.
    wanted = {s for s in subjects(text) if s.number}
    asked = {s for s in subjects(question) if s.number}
    if len(asked) == 1:
        # A bare code can name a contract on either side of the exchange.
        # Do not confuse a separate supplement code with another contract.
        target, = asked
        contracts = {s for s in records.identifiers if s.kind == "合同"}
        if any(target.matches(ref) for ref in contracts) and any(
                not target.matches(s) and any(s.matches(ref) for ref in contracts) for s in wanted):
            return "identifier"
    for owner in wanted:
        # An answer may supply a different field (e.g. a supplement code
        # for an application), but cannot silently replace the asked record.
        if owner.kind and any(s.kind == owner.kind for s in asked) and not any(owner.matches(s) for s in asked):
            return "identifier"
    if not named:
        wanted |= asked
    for owner in wanted:
        matches = [s for s in records.identifiers if owner.matches(s)]
        if not matches or (not owner.kind and len({s.kind for s in matches if s.kind}) > 1):
            return "identifier"
    return None


class SourceNames:
    """Resolve names against the entire edition. A document id is also its first part id."""

    def __init__(self, documents):
        labels = {}
        self.originals = {}
        self._split = {}
        self._whole = {}
        for doc in documents:
            parts = doc.get("parts") or [doc]
            keys = frozenset(p["id"] for p in parts)
            # In the Wiki projection locations have just been regenerated
            # from immutable bytes. An engine part can end *inside* a line.
            positions = [i for p in parts for i in p.get("positions", ())]
            if len(set(positions)) < len(positions):
                self._split[doc["id"]] = doc.get("locations", ())
            labels.setdefault(doc["name"].casefold(), set()).add(keys)
            for part in parts:
                key = part["id"]
                self.originals[key] = doc["id"], doc["name"]
                if name := part.get("engine_name"):
                    labels.setdefault(name.casefold(), set()).add(frozenset({key}))
        self.pattern = _file_pattern(labels)
        self.scopes = {name: next(iter(options)) for name, options in labels.items() if len(options) == 1}

    def split_originals(self, sources):
        """Rebuild cut lines once per Wiki snapshot, only for documents in scope."""
        result = {}
        for key in sources:
            doc, _ = self.originals[key]
            if doc in self._split:
                if doc not in self._whole:
                    self._whole[doc] = Records.read(block["text"] for block in self._split[doc])
                result[key] = self._whole[doc]
        return result

    def select(self, text, allowed):
        """Each explicit label must overlap the prior question and retrieval scope."""
        selected = set()
        for match in self.pattern.finditer(text):
            scope = self.scopes.get((match[1] or match[0]).casefold(), frozenset())
            if not (available := scope.intersection(allowed)):
                return None
            selected.update(available)
        return selected or allowed

    def bind_question(self, question, sources):
        """When several sections are requested, keep each named identifier in its own section."""
        if len(sources) < 2 or not self.pattern.search(question):
            return sources
        requested = {}
        for name, body in _named_statements(question, self.pattern):
            for owner in subjects(body):
                if owner.number:
                    requested.setdefault(owner, set()).update(self.scopes.get(name.casefold(), ()))
        result = {}
        for key, records in sources.items():
            excluded = [s for s, keys in requested.items() if key not in keys]
            if not excluded:
                result[key] = records
                continue

            def allowed(owners):
                return not any(s.matches(ref) for s in excluded for ref in owners)

            result[key] = Records({s for s in records.identifiers if allowed([s])},
                                  {r for r in records.outcomes if allowed(r[2])},
                                  {f for f in records.amounts if allowed(f.owners)},
                                  {(scope, values) for scope, values in records.refund_sets if allowed(scope.owners)})
        return result

    def display(self, text, allowed):
        """Only after verification, use original filenames and document-level navigation."""
        cited = set()

        def replace(match):
            scope = self.scopes.get((match[1] or match[0]).casefold())
            if not scope:
                return match[0]
            ident, name = self.originals[next(iter(scope))]
            if ident not in allowed:
                return match[0]
            cited.add(ident)
            return match[0][0] + name + match[0][-1] if match[1] else name

        return self.pattern.sub(replace, text), cited


def citation_risk(text, sources, names, question="", *, originals=None):
    """Check each attribution before accepting the combined set of facts."""
    selected = names.select(text, sources.keys())
    if selected is None:
        return "identifier"
    plain = names.pattern.sub(" ", text)
    if originals is None:
        originals = names.split_originals(sources)
    if originals:
        # A complete physical row may veto the reading of a cut unit or
        # qualification. It cannot add any facts to the cited part/chunk.
        complete = Records.combine((sources | originals).values())
        if reason := record_risk(plain, complete, question):
            return reason
        sources = {k: local.common(originals[k]) if k in originals else local
                   for k, local in sources.items()}
    for name, body in _named_statements(text, names.pattern, question):
        keys = names.scopes.get(name.casefold(), frozenset()).intersection(selected)
        if not keys:
            return "identifier"
        if reason := record_risk(body, Records.combine(sources[key] for key in keys), question, named=True):
            return reason
    return record_risk(plain, Records.combine(sources[key] for key in selected), question)


def _verified_records(folder, pairs, names, requested, question, answer):
    # Prove each fact in a returned chunk AND in the corresponding physical
    # section. Other sections may contradict it but cannot provide the proof.
    chunks = {}
    for doc, chunk in pairs:
        chunks.setdefault(chunk.get("knowledge_id", doc["id"]), []).append(chunk["content"])
    retrieved = {key: Records.read(texts) for key, texts in chunks.items()}
    physical, common = {}, {}
    for doc in {d["id"]: d for d, _ in pairs}.values():
        spans = []
        blocks = reread(folder, doc, spans=spans)
        whole = Records.read(block["text"] for block in blocks)
        for part, locations in zip(doc.get("parts") or [doc], spans, strict=True):
            physical[part["id"]] = whole
            if part["id"] in requested:
                records = whole if len(spans) == 1 else Records.read(
                    blocks[i]["text"][start:end] for i, start, end in locations)
                common[part["id"]] = records.common(retrieved[part["id"]])
    common = names.bind_question(question, common)
    question = names.pattern.sub(" ", question)
    plain = names.pattern.sub(" ", answer)
    return (citation_risk(answer, common, names, question, originals=physical)
            or record_risk(plain, Records.combine(retrieved.values()), question))


def cross_document_heading(answer, pairs, names):
    """Check explicit file-number attributions. Do not treat co-retrieval as proof of ownership."""
    for title, tail in re.findall(r"《([^》\r\n]+)》([^\r\n。；，]{0,84})", answer):
        label = re.match(r"\s*(?:[（(]([^()（）\r\n]*)[）)]|(?:的)?\s*((?:文件|材料|登记|受理|原订单)?(?:编号|文号|号)[^。；，\n]*))", tail)
        if not label:
            continue
        codes = CODE.findall(label[1] or label[2] or "")
        if not codes:
            continue
        scope = names.scopes.get(title.casefold(), ())
        named = [(d, c) for d, c in pairs if c.get("knowledge_id", d["id"]) in scope]
        if len({d["id"] for d, _ in named}) != 1 or any(
                not any(token in CODE.findall(c["content"]) for d, c in named) for token in codes):
            return True
    return False


def identifier_spellings(documents, wanted):
    """Only restore the spelling of a queried identifier that is unique across this snapshot."""
    variants = {value: set() for value in wanted}
    for doc in documents:
        for row in doc.get("locations") or doc["chunks"]:
            for value in CODE.findall(row.get("text", row.get("content", ""))):
                if value.casefold() in variants:
                    variants[value.casefold()].add(value)
    return variants


# The scope of an amount: an answer may use these words freely. Any other word in its sentence has to stand
# in the original's own clause for that amount, so an unforeseen qualifier is held rather than let through.
_FREE = re.compile(
    r"但是?|不过|因此|所以|结论|综上(?:所述)?|总之|回答|答(?=\s*[:：])|也就是说|具体(?:来说)?|"
    r"(?:(?:根据|依据|按照?|从|由)?(?:该|现有|上述|本次)?(?:(?:退款)?(?:申请|登记)表?|原文|原件|文件|材料|资料|合同|协议)?\s*中?(?:明确)?"
    r"(?:显示|载明|记载|写明|注明|可知|规定|约定))|(?:根据|依据|按照?)(?:现有|该|上述)?(?:登记表?|原文|原件|文件|材料|资料|合同|协议)|"
    r"(?:资料|文件|数据|信息|原文)?来源|出处|出自|参考|依据|原文|原件|文件名?|材料|资料|[参详]?见|等于|违约(?:后|时)?[需应要]?(?:赔偿|支付)的?|登记编号|编号|合同|协议|"
    r"(?:以下|如下)(?:是|为)?|(?:本次|所)?(?:检索|查询|查阅|查|找)到?的?|知识库|信息|内容|结果|情况|明细|详情|答复|核对|整理|关于|针对|根据|依据|您的?问题|"
    r"中(?=\s*[，,：:|]|\s*$)|已经?|本次|目前|现在|[该这此]笔|上述|该|此|您(?:查询|询问|所问)的|所问的|申请人|客户|退款|申请|登记|金额|总额|价款|款项|币种|[大小]写|"
    r"共(?![计同])|一共|了|的|为|是|人民币|美元|美金|港[元币]|欧元|英镑|日元|元|整|"
    + _NOT_PROVEN + "|" + amount_binding._RELATION.pattern)
# One whole amount however it is written: sign, currency, digits or words, unit, 角 and 分. Its value, currency and
# sign are compared as a claim, so here it only has to be recognized. Words without a unit need their own currency:
# 违约金万三 and 8600 元三人 are not amounts. A lone 万元 or currency code heads a column.
_SIGN = r"[-+−➖＋➕负]?\s*"
_FIGURE = re.compile(
    rf"{_SIGN}(?:(?:{amount_binding._UNIT})\s*)?{_SIGN}(?:\d[\d,]*(?:\.\d+)?|"
    rf"(?![万亿萬億])[{amount_binding._HAN}]{{2,}}(?=\s*(?:{amount_binding._UNIT}|[圆圓])))\s*[万亿]?"
    rf"(?:\s*(?:{amount_binding._UNIT}|[圆圓])\s*(?:零?[{amount_binding._HAN}]角)?(?:零?[{amount_binding._HAN}]分)?(?:[整正](?![\u4e00-\u9fff]))?)?|"
    rf"{_SIGN}(?:人民币|美元|美金|港币|港元|欧元|英镑|日元|[¥$€£])\s*{_SIGN}(?![万亿萬億])"
    rf"[{amount_binding._HAN}]+(?!\s*[\d{amount_binding._HAN}])(?![\u4e00-\u9fff])|"
    rf"[A-Z]{{3}}(?![A-Za-z])|[（(/／]\s*[万亿]?\s*(?={amount_binding._UNIT})|[万亿](?={amount_binding._UNIT}|\W|$)")
# What the original says its amount covers. An answer that leaves such a word out has widened it.
# Totals, limits and corrections are read as fields of the amount (`Fact`), not here.
_COVERS = re.compile(r"每[一个]?[月年季周日天期]|第[一二三四五六七八九十\d]+[期笔次]|另案|另一?[份笔项]|剩余|其余|首[期付笔]|尾[款期]|不?含税|暂[定估]|预估")
_SEVERAL = re.compile(r"[两二三四五六七八九十\d]+[份笔项][^，,。；;]*(?:合计|共计|总计)")
_SUMS = {"合计", "共计", "总计"}
# An amount that is only named ("申请金额为"). Who paid whom is checked by its fields already.
_NAMED_ROLES = {"", "申请", "预付款", "保证金", "违约金", "手续费", "本金", "利息", "余额", "定金", "约定金额"}


def _scope_words(text):
    text = re.sub(r"\s+", " ", text)  # Long runs of blanks would make the optional blanks of `_FIGURE` slow.
    # An unresolved label ("另一份合同") has no number and stays: it names some other record.
    for start, end, owner in reversed(list(amount_binding.mentions(text))):
        if owner.number:
            text = text[:start] + "|" + text[end:]
    text = _FREE.sub("|", _FIGURE.sub("|", CODE.sub("|", text)))
    return {word for word in re.split(r"[^\u4e00-\u9fffA-Za-z/]+", text) if word}


def _own_field(part, clauses):
    # Eight characters or more copied from the original say what the original says, unless they qualify the amount.
    copied = part.strip()
    if len(copied) >= 8 and not _COVERS.search(copied) and any(copied in c for c in clauses):
        return True
    codes = CODE.findall(part)
    return bool(codes) and any(all(code in c for code in codes) and all(w in c for w in _scope_words(part))
                               for c in clauses)


def _amount_scope_risk(answer, pairs):
    """An amount that is in the original can still be given to another matter, person or period.

    Read each sentence that states an amount as a whole, with the heading or lead-in above it, and compare
    its remaining words with the original clause that states the same amount."""
    clauses = [c for _, chunk in pairs
               for c in re.split(r"[。；;！!？?\n]|[，,](?!\d{3})", visible_text(chunk["content"]))]
    values = [{f.value for f in amount_binding.facts(c) if f.value is not None} for c in clauses]
    lead = ""
    for line in visible_text(answer).split("\n"):
        before = ""
        for sentence in re.split(r"[。；;！!？?]", line):
            before, opening = sentence, before
            stated = [f for f in amount_binding.claims(sentence, "") if f.value is not None]
            if not stated:
                continue
            numbers = {f.value for f in stated}
            named = all(f.role in _NAMED_ROLES and not (f.parties or f.comparison or f.allocation or f.revision or f.when)
                        for f in stated)
            # "下面是另一笔。申请金额为…": the sentence just before may name the matter.
            opening = opening if _COVERS.search(opening) and not amount_binding.claims(opening, "") else ""
            # Another field with its own number ("补件代码 YS-4826") is proven by that number.
            own = [part for part in re.split(r"[，,](?!\d{3})", sentence)
                   if amount_binding.claims(part, "") or not _own_field(part, clauses)]
            words = _scope_words("|".join([lead, opening, *own])) if named else ()
            same = [c for c, found in zip(clauses, values, strict=True) if numbers & found]
            joint = any(len(f.owners) > 1 for f in stated) or amount_binding._TOTAL.search(sentence)
            if same and not any(
                    all(w in c or w in _SUMS and amount_binding._TOTAL.search(c) for w in words)
                    and all(m in lead + sentence for m in _COVERS.findall(c))
                    and (joint or not _SEVERAL.search(c)) for c in same):
                return True
        if line.strip():
            lead = line if line.lstrip().startswith("#") or re.search(r"[:：]\W*$", line) else ""
    return False


# What is not an amount is said only as the original says it. No list of opposites is kept: a clause of the answer has
# to be a clause of the original about the same record, with the rest of its sentence, and otherwise the original
# speaks for itself.
_SAME = [(re.compile(a), b) for a, b in (
    (r"(?:尚|还|仍|并|从|至今)*(?:未曾?|没有|没(?!收))(?!收款人)", "未"), (r"并不|并非|不是", "不"), (r"(?:全部|全额)?(?:付清|结清|还清|付讫|清偿)", "付清"))]
_MARKUP = re.compile(r"[*_`#<>\s“”\"'《》「」（）()]+")
_PARTICLES = re.compile(r"目前|现在|仍然?|依然|是(?!否)|[了为：:]|的(?!$)")
_DATED = re.compile(r"(?:于|在|自)?\d{4}年\d{1,2}月(?:\d{1,2}日)?")
_DONE = re.compile(r"已经?")
_NOT = re.compile(r"[未不无非没否]|拒绝")
_KIND = "合同|协议|借据|订单|单据|凭证|流水|业务|申请|登记|受理"
_THIS = re.compile(rf"[本该此](?:{_KIND})书?")
_LABEL = re.compile(rf"(?:原)?(?:{_KIND})?书?(?:的?(?:编|文|单)?号码?)?[:：为是]*(?=<)")
_NAMED_ONLY = re.compile(rf"(?:中?(?:明确)?(?:显示|载明|记载|写明|注明)[:：])?(?:(?:{_KIND})?书?(?:的?(?:编|文|单)?号码?)?[:：为是]*<[^>]+>[、和及与]*)+")
# Words that only point at the source. A clause made of nothing else states nothing.
_META = (r"(?:根据|依据|按照?|从|由|以上|现有|上述|本次|以下|如下|检索|查询|查阅|查|找到|到|提供|这份|该|此|的|中|里|文件|文档|材料|资料|原文|原件|"
         r"出处|来源|引用|表格|台账|内容|信息|明确(?=显示|载明|记载|写明|注明|约定|规定)|文件名称?|下表|核对|见|出自|第\d+页|经核实|经查|金额|结论|回答|答复|显示|载明|记载|写明|注明|约定|规定|为|是|[:：、,\-])")
_ONLY_META = re.compile(rf"(?:\d{{1,2}}[.、])?{_META}*")
_FRAME = re.compile(
    r"^(?:\d{1,2}[.、])?(?:(?:结论|依据原文|原文如下)[：:]|因此|所以|综上所述|综上|总之|此外|同时|并且|且|其中|即|(?:以?及|和|与|、)(?=<|合同|协议)|"
    r"(?:关于)?(?:申请|到账|付款|支付|退款|交货|履行|签署|签字|验收)情况[：:]|"
    rf"(?:根据|依据|按照?)(?:{_META})*?(?:显示|载明|记载|写明|注明|约定|规定|内容|文件)|(?:文件|材料|资料|原文|原件)中?(?:明确)?(?:显示|载明|记载|写明|注明))[：:,]*")
# "无法确认是否到账" claims nothing. Any other word in it would.
_DOUBT = re.compile(
    r"(?:但|因此|所以|目前)?(?:<[^>]+>的?)?(?:据此)?(?:无法|不能|难以)(?:据此)?(?:确认|判断|证明|认定)(?:该|此|这)?(?:笔|项)?(?:款项|退款|货款|<[^>]+>|合同|协议|的)*"
    r"(?:(?:是否|能否|有无)[^而但且,，]{1,12}|(?:已|实际|真正)*(?:到账|入账|收到|支付|付款))")
_ASIDE = re.compile(r"(?:(?<=[，,（()）。；;\n])|^)([^，,（()）。；;\n]{0,80})[（(]([^（()）]*(?:已|未|不|无|没)[^（()）]*)[)）]", re.M)
_ENDS = re.compile(r"[。；;！!？?：:]\s*[”」』\"）)]?\s*$")
_BLOCK = re.compile(r"\s*(?:#|\||[-*+>]\s|\d{1,2}[.、)）]|[（(]?[一二三四五六七八九十]+[)）、.]|第[一二三四五六七八九十百\d]+[条章节款]|[^\s：:，,。]{1,12}[：:])")
# Words that can withdraw what another sentence says.
CHANGES = re.compile(
    r"作废|解除|终止|撤销|撤回|无效|不发生效力|失效|草稿|草案|未签|未生效|更正|变更|调整|[上下]调|补充协议|补充合同|"
    r"暂定|暂估|预估|为准|取代|替代|不再|废止|停止|注销|未获|未经|拒绝|驳回|修改|修订|改为|改按|有误|错误|笔误|"
    r"[一二三四五六七八九\d]折|折扣|减免|扣减|冲销|核减|不作数|作罢")


_STANDS = re.compile("有效(?!期)|继续(?:履行|执行|使用)|已生效")


class _Clause(NamedTuple):
    owner: str  # The record it is about, "" when none is named, "?" when that cannot be told.
    text: str
    done: bool
    header: str = ""
    label: str = ""  # "甲方" in "甲方为张测试"


class _Sentence(NamedTuple):
    clauses: tuple
    # Clauses that state an amount or a payment are compared by their own rules.
    needed: tuple


def _plain_clause(text):
    text = re.sub(r"\s+", " ", unicodedata.normalize("NFKC", text))
    if len(text) > 600:
        return text  # No sentence is this long. It is compared as it stands.
    text = re.sub(r"^\s*(?:[-*+>•]|\d{1,2}[.、)）])\s+", "", text)
    parts, start = [], 0
    for begin, end, owner in amount_binding.mentions(text):
        if owner.number:
            parts += [_MARKUP.sub("", text[start:begin]), f"<{_MARKUP.sub('', owner.number).casefold()}>"]
            start = end
    text = "".join([*parts, _MARKUP.sub("", text[start:])])
    frame = _FRAME.match(text)
    if frame and not _DONE.search(frame[0]) and not _NOT.search(frame[0]):
        text = text[frame.end():]
    for pattern, same in _SAME:
        text = pattern.sub(same, text)
    return _LABEL.sub("", text)


def _codes(text):
    return re.findall(r"<([^>]+)>", text)


def _settle(text):
    return _PARTICLES.sub("", _DONE.sub("", text)).strip("、|-:： ,")


def _joined(text):
    """Undo hard line breaks, so that a broken line cannot lose its "尚未"."""
    lines = []
    for line in visible_text(text).split("\n"):
        if lines and line.strip() and lines[-1].strip() and not _ENDS.search(lines[-1]) and not (
                _BLOCK.match(line) or _BLOCK.match(lines[-1])):
            lines[-1] += line.strip()
        else:
            lines.append(line)
    return lines


def _parts(sentence):
    return [part for part in re.split(r"[，,](?!\d{3})", sentence) if part.strip()]


def _read_part(part, plain, owner):
    """The clause and the record the next clause is about."""
    clause, owner = _read_clause(plain, owner)
    label = re.match(r"([^为是:]{1,8})[为是:]", re.sub(r"<[^>]+>的?", "", plain))
    return clause._replace(label=label[1] if label else ""), owner


def _read_clause(plain, owner):
    codes = list(dict.fromkeys(_codes(plain)))
    if len(codes) > 1:
        return _Clause("?" if not owner else owner, _settle(plain), bool(_DONE.search(plain))), owner
    before, owner = owner, codes[0] if codes else owner
    bare = _THIS.sub("", plain)
    if codes:
        # "由协议乙取代" is about the record named before it.
        if re.match(r"[由被向与和同将把]", bare) and before not in ("", owner):
            return _Clause(before, _settle(plain), bool(_DONE.search(plain))), before
        bare = bare.replace(f"<{owner}>", "")
    return _Clause(owner, _settle(bare), bool(_DONE.search(bare))), owner


def _table(lines, sole=""):
    """Cells under their own column, only for a table whose heading is there to be read."""
    rows = [line.strip().removeprefix("|").removesuffix("|").split("|") for line in lines]
    if len(rows) < 3 or not all(re.fullmatch(r"\s*:?-+:?\s*", cell) for cell in rows[1]):
        return
    headers = [_settle(_plain_clause(cell)) for cell in rows[0]]
    for row in rows[2:]:
        plain = [_plain_clause(cell) if re.search(r"[\u4e00-\u9fff]", cell) else _MARKUP.sub("", cell) for cell in row]
        codes = [cell.strip().casefold() for cell, header in zip(row, rows[0]) if re.search("编号|单号|合同号|协议号", header)]
        for header, cell in zip(headers, plain):
            # A cell that cannot be told its column is kept, but it proves nothing and nothing proves it.
            known = header and headers.count(header) == 1 and len(row) == len(headers)
            yield _Clause((codes[0] if len(codes) == 1 else sole or "?") if known else "?", _settle(cell),
                          bool(_DONE.search(cell)), header if known else "?")
        for cell in plain[len(headers):]:
            yield _Clause("?", _settle(cell), False, "?")


def _original(text, sole=""):
    """The sentences of an original part, and the cells of its tables."""
    owner, table, sentences, cells, lead = sole, [], [], [], []
    for line in [*_joined(_ASIDE.sub(r"\1\2，\1", text)), ""]:
        if line.lstrip().startswith("|"):
            table.append(line)
            continue
        if table:
            cells += _table(table, sole)
            table = []
        # "以下说法不属实：" speaks of every line below it, up to a blank one.
        if not line.strip():
            lead = []
        elif re.search(r"[:：]\W*$", line):
            lead = [text for part in _parts(line) if (text := _settle(_plain_clause(part))) and not (
                _NAMED_ONLY.fullmatch(_plain_clause(part)) or _ONLY_META.fullmatch(re.sub("<[^>]+>", "", text)) or
                amount_binding.claims(part, ""))]
        for match in re.finditer(r"([^。；;！!？?]+)([。；;！!？?]?)", line):
            sentence, first = match[1], owner
            clauses, needed = [], []
            for part in _parts(sentence):
                plain = _plain_clause(part)
                clause, owner = _read_part(part, plain, owner)
                clauses.append(clause)
                if clause.text and not _NAMED_ONLY.fullmatch(plain) and not (
                        amount_binding.claims(part, "") or list(results(part))):
                    needed.append(clause.text)
            named = list(dict.fromkeys(code for part in _parts(sentence) for code in _codes(_plain_clause(part))))
            if len(named) > 1:
                # What follows a sentence naming several records is about the one it opens with, if it opens so.
                owner = named[0] if _plain_clause(sentence).startswith(f"<{named[0]}>") and re.search("原(?:订单|合同|协议)", sentence) else "?"
            elif not named:
                owner = first
            # A question states nothing.
            if clauses and match[2] not in ("？", "?"):
                sentences.append(_Sentence(tuple(clauses), tuple([*lead, *needed])))
    return sentences, cells


# What the payment rules have compared, with the words that go with it.
def _compared(answer):
    return [r"(?:尚|还|并|从)*(?:未曾|未能|未|没有|不曾|并非)?" + re.escape(phrase) if kind != "classification" else
            "(?:其|该笔?|并|性质|款项|退款|不|非|属于|是|为)*" + re.escape(re.split("属于|不是|并非|是|非", phrase)[-1])
            for (kind, *_), phrase in results(answer) if kind != "unresolved"]


def _statement_risk(answer, pairs, question):
    """A clause without an amount that the original does not say about the same record."""
    asked = list(dict.fromkeys(_codes(_plain_clause(question)) if len(question) <= 600 else ()))
    sentences, cells = [], []
    for doc, chunk in pairs:
        whole = {owner.number.casefold() for row in doc.get("locations", ()) for owner in subjects(row["text"]) if owner.number}
        read = _original(chunk["content"], next(iter(whole)) if len(whole) == 1 else "")
        sentences += read[0]
        cells += read[1]
    asking = _settle(_THIS.sub("", re.sub(r"<[^>]+>", "", _plain_clause(question))))
    compared = _compared(answer)
    table, stated = [], set()
    pending = []
    if re.search(r"(?m)^\s*:?-+:?\s*\|", answer):
        # A table drawn without its outer lines. An empty first cell stays a cell.
        answer = "\n".join(f"|{line}|" if "|" in line else line for line in answer.split("\n"))
    for line in [*_joined(_ASIDE.sub(r"\1\2，\1", answer)), ""]:
        if line.lstrip().startswith("|"):
            table.append(line)
            continue
        if table:
            read = list(_table(table))
            if read:
                # Amount and currency columns have been compared already.
                pending += [("", cell, True) for cell in read if not re.search("金额|价款|[元额币]|款$", cell.header)]
            else:
                for cell in "|".join(table).split("|"):
                    if cell.strip() and not re.fullmatch(r"\s*:?-+:?\s*", cell):
                        claim, _ = _read_part(cell, _plain_clause(cell), "?")
                        pending.append((cell, claim, False))
            table = []
        owner = asked[0] if len(asked) == 1 else "?" if asked else ""
        for sentence in re.split(r"[。；;！!？?]", line):
            parts = _parts(sentence)
            for part in parts:
                claim, owner = _read_part(part, _plain_clause(part), owner)
                pending.append((part, claim, False))
                # What a stated amount depends on has been compared with it.
                if len(pending) > 1 and amount_binding.claims(part, "") and pending[-2][0] in parts and re.search("[后前时]$", pending[-2][1].text) \
                        and not pending[-2][1].done:
                    pending.pop(-2)
    several = len({ref.owner for sent in sentences for ref in sent.clauses if ref.owner}) > 1
    texts = {claim.text for _, claim, _ in pending}
    for part, claim, cell in pending:
        plain = _plain_clause(part) if part else ""
        meta = re.sub(r"^(.*?)<[^>]+>", r"\1", plain, count=1)
        # "12。" states a number and not of what.
        if part and re.fullmatch(r"[\d.,]+", _MARKUP.sub("", part)):
            return True
        if cell and not claim.text or not cell and (
                _NAMED_ONLY.fullmatch(plain) or _ONLY_META.fullmatch(meta) and not re.fullmatch("[是为]的?", meta)):
            continue
        if not cell and (_DOUBT.fullmatch(plain.strip("、: ")) or amount_binding.claims(part, "")
                         or any(fact.parties for fact in amount_binding.claims(part, question))):
            continue

        def about(ref):
            return ref.owner == claim.owner and claim.owner != "?" or not claim.owner and not asked and not (
                several and ref.owner)

        def denied():
            """The same words both stated and denied settle nothing, unless the answer gives both."""
            return any(about(ref) and ref.text not in texts and _DATED.sub("", ref.text) not in texts
                       and _NOT.sub("", ref.text) == _NOT.sub("", claim.text) for sent in sentences for ref in sent.clauses)

        rest = part
        for phrase in compared:
            rest = re.sub(phrase, "|", rest)
        if rest != part:
            # Only names that the same original sentence gives may stand beside a compared payment.
            words = [w for w in re.split(r"[|<>\s，,、:：]+|(?:并且|而且|且|并|和|的|该笔?)", re.sub(r"<[^>]+>", "|", _plain_clause(rest))) if w]
            if all(_ONLY_META.fullmatch(w) or w in ("款项", "货款", "退款") or not _NOT.search(w) and not _DONE.search(w) and len(w) <= 12 and any(
                    w in ref.text and not _NOT.search(ref.text.replace(w, "|")[:ref.text.replace(w, "|").find("|")])
                    for sent in sentences for ref in sent.clauses) and not CHANGES.search(w) for w in words):
                if denied():
                    return True
                continue
        if not claim.text:
            return True
        if cell and claim.owner != "?" and claim.text == claim.owner:
            continue
        found = any(about(ref) and (ref.done or not claim.done) and (
            cell and (claim.header, claim.text) == (ref.header, ref.text) or
            not cell and claim.text == ref.header + ref.text) for ref in cells if ref.text)
        # "尚未付清" leaves its subject to the question, when only one clause of the record can be meant.
        endings = {ref.text for sent in sentences for ref in sent.clauses
                   if about(ref) and _NOT.sub("", ref.text).endswith(_NOT.sub("", claim.text))}
        for sent in sentences if not cell and not found else ():
            for ref in sent.clauses:
                if not about(ref) or claim.done and not ref.done:
                    continue
                left = ref.text[:-len(claim.text)] if ref.text.endswith(claim.text) else ""
                same = claim.text in (ref.text, _DATED.sub("", ref.text)) or (
                    left and not _NOT.search(left) and (left in asking and len(endings) == 1 or
                                                        re.match(r"未(?:收到|取得|见到?).*(?:回单|凭证)$", claim.text)))
                # The rest of the sentence may be a condition, a denial or a later change.
                if same and all(n == ref.text or n in texts or _DATED.sub("", n) in texts for n in sent.needed):
                    found = True
        if not found:
            return True
        if denied():
            return True
        for sent in sentences:
            for ref in sent.clauses:
                # Another value of the same field, or a change the answer leaves out, settles nothing either.
                if about(ref) and ref.text not in texts and _DATED.sub("", ref.text) not in texts and (
                        claim.owner and claim.label and ref.label == claim.label or claim.owner and (CHANGES.search(ref.text) or CHANGES.search(claim.text) and _STANDS.search(ref.text))):
                    return True
    return False


def verified_answer(folder, documents, proof, question, answer, *, diagnostics=None):
    def hold(reason, message, refs):
        if diagnostics is not None:
            diagnostics["guard_reason"] = reason
        return message, refs, True
    pairs = matched_chunks(documents, proof)
    names = SourceNames(documents)
    retrieved_parts = {c.get("knowledge_id", d["id"]) for d, c in pairs}
    original_question = question
    requested = names.select(question, retrieved_parts)
    question = names.pattern.sub(" ", question)
    for key in {doc["id"]: doc for doc, _ in pairs}.values():
        read_original(folder, key)
    available = {value.casefold() for _, c in pairs for value in CODE.findall(c["content"])}
    missing = [value for value in sorted(set(CODE.findall(question))) if value.casefold() not in available]
    refs = list(dict.fromkeys(d["id"] for d, c in pairs))
    if missing:
        if diagnostics is not None:
            diagnostics["missing"] = missing
        return hold("identifier_not_in_retrieved_chunks", "本次检索到的原文中未找到完整编号 " + "、".join(missing)
                    + "。现有材料无法确认对应事实，请核对编号或补充原文。", [])
    if not pairs:
        return hold("no_source", "本次没有取得可回查的原文分块，无法确认。请换个词或补充原文。", [])
    if any(d.get("scans") for d, _ in pairs):
        return hold("scan_requires_original", "本次检索涉及图像识别稿。请打开下方原件逐页核实，识别文字不作为办理依据。", refs)
    if re.search(r"<(?:tool_call|function|parameter)\b|mcp__fundstrace__|<\|im_start\|>", answer):
        return hold("tool_markup", "这次没有形成可核对的答复。请直接查阅已检索到的原文，或切换本机模型后重试。", refs)
    answer = TECH.sub("", answer).strip()
    if names.select(answer, retrieved_parts) is None:
        return hold("unknown_filename", "答复中的文件名与本次查阅到的原件不能唯一对应，请直接核对下方原文。", refs)
    if requested is None or names.select(answer, requested) is None:
        return hold("file_number_mismatch", "所问文件与答复出处无法对应，请核对原件。", refs)
    asked = {v.casefold() for v in CODE.findall(question)}
    if asked:
        variants = identifier_spellings(documents, asked)
        if any(len(values) != 1 for values in variants.values()):
            return hold("identifier_spelling_ambiguous", "所问编号在原件中不能唯一对应，请核实大小写和来源。", refs)
        spellings = {key:next(iter(values)) for key,values in variants.items()}
        retrieved = {v for _, c in pairs for v in CODE.findall(c["content"])}
        if not set(spellings.values()).issubset(retrieved):
            return hold("identifier_spelling_mismatch", "原件编号与检索结果不一致，请核对原文。", refs)
        answer = CODE.sub(lambda match: spellings.get(match[0].casefold(), match[0]), answer)
    plain = names.pattern.sub(" ", answer)
    unsupported = {v for v in CODE.findall(plain) if v.casefold() not in available}
    if arrivals := list(_arrivals(plain)):
        asked = subjects(question)
        found = [owners for _, c in pairs for owners in _arrivals(c["content"])]
        if not found or any(target and not any(same_subject(target, ref) for ref in found)
                            for target in (owners or asked for owners in arrivals)):
            return hold("payment_not_proven", "检索到的材料无法证明实际到账，请核对收款方银行回单。", refs)
    issue = _verified_records(folder, pairs, names, requested, original_question, answer)
    if issue == "amount":
        return hold("amount_from_other_source", "编号、金额、币种或款项用途无法在同一条原文中核实，请核对来源。", refs)
    # A number the answer added is not a conflict about the asked record's own number.
    reason = ("unverified_identifier" if unsupported else "identifier_conflict" if issue == "identifier" else
              "no_text" if not answer else
              "file_number_mismatch" if cross_document_heading(answer, pairs, names) else issue)
    if reason:
        return hold(reason, "回答中的编号、金额或出处未能通过原文核对，暂时无法确认。请查看下方材料。", refs)
    if _amount_scope_risk(plain, pairs):
        return hold("amount_scope", "编号、金额、币种或款项用途无法在同一条原文中核实，请核对来源。", refs)
    if original_question.strip() and _statement_risk(plain, pairs, question):
        return hold("statement", "答复的说法与原文写法不一致，没有采用。请以原文为准。", refs)
    display, _ = names.display(answer, set(refs))
    return display, refs, False


def source_positions(pairs, question):
    """Point to a unique full identifier in both a retrieved part and the frozen physical text.

    A position is only a navigation aid, never evidence of a payment or an identity.
    Return code-point offsets, not fragments of the user's question.
    """
    names = SourceNames({d["id"]: d for d, _ in pairs}.values())
    requested = names.select(question, {c.get("knowledge_id", d["id"]) for d, c in pairs})
    wanted = subjects(names.pattern.sub(" ", question))
    if not requested or len(wanted) != 1:
        return {}
    target = next(iter(wanted))
    found = {}
    for doc, chunk in pairs:
        if chunk.get("knowledge_id", doc["id"]) not in requested:
            continue
        if doc["id"] in found or not any(target.matches(s) for s in amount_binding.subjects(chunk["content"])):
            continue
        positions = [(i, start, end) for i, row in enumerate(doc.get("locations", []))
                     for start, end, s in amount_binding.mentions(row["text"]) if target.matches(s)]
        if len(positions) != 1:
            continue
        part = next((p for p in doc.get("parts", []) if p["id"] == chunk.get("knowledge_id")), None)
        if doc.get("parts") and (not part or positions[0][0] not in part["positions"]):
            continue
        found[doc["id"]] = positions[0]
    return found


def _label(documents, ordinal):
    name = documents[ordinal]["name"]
    same = sum(doc["name"].casefold() == name.casefold() for doc in documents) > 1
    return (f"{name} · 第 {ordinal + 1} 份" if same else name), same


def excerpt_links(documents, excerpts):
    """Every listed sentence with the file and position it was read from."""
    ordinals = {doc["id"]: i for i, doc in enumerate(documents)}
    rows = [{"text": row["text"], "bare": row["bare"], "hits": row.get("hits", []), "ordinal": ordinals[row["id"]], "position": list(row["position"]),
             "name": _label(documents, ordinals[row["id"]])[0] + " · " + row["where"]} for row in excerpts["rows"]]
    notes = [{"text": text, "files": [{"name": _label(documents, ordinals[i])[0], "ordinal": ordinals[i]} for i in ids]}
             for text, ids in excerpts["notes"]]
    return {"lead": excerpts["lead"], "rows": rows, "notes": notes}


def reference_links(documents, answer):
    """A name in prose cannot identify one of multiple same-named attachments."""
    seen, citations = [], []
    _, mentions = SourceNames(documents).display(answer["text"], set(answer["ids"]))
    for ordinal, doc in enumerate(documents):
        if doc["id"] not in answer["ids"]:
            continue
        label, shared = _label(documents, ordinal)
        row = {"name": label, "ordinal": ordinal}
        point = answer.get("positions", {}).get(doc["id"])
        if point is not None:
            block, start, end = point
            where = doc["locations"][block]["where"]
            location = re.sub(r"第 (\d+) 至 \1 行$", r"第 \1 行", where.removeprefix("原文 · "))
            row.update(position=[block, start, end], name=label + " · " + location)
        seen.append(row)
        if not shared and not answer["blocked"] and doc["id"] in mentions:
            citations.append(row)
    return seen, citations
