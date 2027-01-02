"""Verify actual model-facing WeKnora tool replies against this edition, never filenames or query echoes."""
from html import unescape
import json
import re
import unicodedata
from decimal import Decimal
from typing import NamedTuple

from . import amount_binding
from .amount_binding import (CODE, EXTENT, FAILURE, PAYMENT_MODIFIER, RESERVATION, WHEN, period,
                             same_subject, subjects, visible_text)
from .materials import FORMULA, lost, reread, without

UUID = r"[0-9a-f]{8}-(?:[0-9a-f]{4}-){3}[0-9a-f]{12}"
TECH = re.compile(r"(?i)[（(]?\s*(?:(?:knowledge(?:_base)?[_ ]?id|chunk[_ ]?id|(?:知识(?:库)?|分块|文档)\s*ID)"
                  r"\s*[:=：]\s*)?[\x60]?" + UUID + r"[\x60]?\s*[)）]?")
_EXT = r"\.(?:docx|xlsx|pptx|md|txt|pdf|csv|png|jpe?g)"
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


def _whole_text(doc):
    """What a document reads as, passage by passage with what is hidden or a note, or None when it cannot stand for
    another one: withheld, or recognized from an image."""
    if doc.get("scans") or not doc.get("chunks"):
        return None
    return (tuple(chunk["content"] for chunk in doc["chunks"]),
            tuple((block["text"], block.get("aside"), tuple(map(tuple, block.get("veiled", ()))))
                  for block in doc.get("locations", ())))


def with_equal_text(documents, pairs, folder):
    """The retrieved chunks, and the same ones of every other document that reads the same from beginning to end.

    The search returns one of several equal chunks, so an answer resting on it rests on each of these documents.
    A shared passage is not enough: the rest of the other document may say something else, or take it back."""
    read = {}
    for doc, chunk in pairs:
        if text := _whole_text(doc):
            read.setdefault(text, set()).add(next(i for i, c in enumerate(doc["chunks"]) if c["id"] == chunk["id"]))
    found = {chunk["id"] for _, chunk in pairs}
    equal = [(doc, doc["chunks"][i]) for doc in documents for i in sorted(read.get(_whole_text(doc), ()))
             if doc["chunks"][i]["id"] not in found]
    gone = lost(folder, {doc["id"]: doc for doc, _ in equal}.values())
    return [*pairs, *(pair for pair in equal if pair[0]["id"] not in gone)]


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


def record_risk(text, records, question="", *, named=False, settle=None):
    """`settle` takes out the lines of a page whose amounts one line of the original already proves.
    It gives None when the page puts a name, a date or a matter beside an amount that belongs elsewhere."""
    full = text
    try:
        text, claims = amount_binding.assertions(text, question)
    except ValueError:
        return "amount"
    if unsupported_result(text, records.outcomes, question):
        return "result"
    if not claims and question and (unit := amount_binding.currency_answer(_short_answer(text), question)):
        claims = [unit]
    rest = settle(full) if settle and claims else text
    if rest is None:
        return "amount"
    if claims and not amount_binding.supported(claims, records.amounts, question, records.refund_sets):
        left = amount_binding.assertions(rest, question)[1] if settle else claims
        if left and (not settle or not amount_binding.supported(left, records.amounts, question, records.refund_sets)):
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


def citation_risk(text, sources, names, question="", *, originals=None, settle=None):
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
        if reason := record_risk(plain, complete, question, settle=settle):
            return reason
        sources = {k: local.common(originals[k]) if k in originals else local
                   for k, local in sources.items()}
    for name, body in _named_statements(text, names.pattern, question):
        keys = names.scopes.get(name.casefold(), frozenset()).intersection(selected)
        if not keys:
            return "identifier"
        if reason := record_risk(body, Records.combine(sources[key] for key in keys), question, named=True, settle=settle):
            return reason
    return record_risk(plain, Records.combine(sources[key] for key in selected), question, settle=settle)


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
        # Deleted words say nothing either way. A remark or a hidden row can contradict a fact but not prove it.
        blocks = without(reread(folder, doc, spans=spans), "apart")
        whole = Records.read(block["text"] for block in blocks)
        proof = without(blocks, "hidden", "remark")
        for part, locations in zip(doc.get("parts") or [doc], spans, strict=True):
            physical[part["id"]] = whole
            if part["id"] in requested:
                records = whole if len(spans) == 1 and proof == blocks else Records.read(
                    proof[i]["text"][start:end] for i, start, end in locations)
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


# An answer may use its own words only for amounts and payments, which their own rules compare. Whatever else it says
# is not judged: the original's sentences are listed instead. An amount or a payment also has to bring along what its
# original sentence makes it depend on, and the sentence after it that takes it back.
_SAME = [(re.compile(a), b) for a, b in ((r"(?:尚|还|仍|并|从|至今)*(?:未曾?|没有|没(?!收))(?!收款人)", "未"),
                                         (r"并不|并非|不是", "不"), (r"已经", "已"), (r"是(?!否)|[为：:]", ""))]
_MARKUP = re.compile(r"[*_`#<>\s“”\"'《》「」（）()]+")
_NOT = re.compile(r"[未不无非没否]|拒绝")
_KIND = "合同|协议|借据|订单|单据|凭证|流水|业务|申请|登记|受理"
_THIS = re.compile(rf"[本该此](?:{_KIND})书?(?!人|方|编|单位)")
_LABEL = re.compile(rf"(?:原)?(?:{_KIND})?书?(?:的?(?:编|文|单)?号码?)?[:：为是]*(?=<)")
# "合同编号：X" at the start of a line is the number of the document itself. A number met elsewhere is only mentioned.
_OWN = re.compile(rf"^\W*(?:本)?(?:{_KIND})?书?(?:编|文|单|合同|协议)号码?[ \t]*[:：为是]?[ \t]*(?=<)")
_FIELD = re.compile(rf"^[^，,:：<]{{0,16}}(?:编|文|单|合同|协议)号码?[ \t]*[:：为是]?[ \t]*(?=<)")
# Words that only point at the source.
_META = (r"(?:根据|依据|以上|现有|上述|本次|以下|如下|检索到?|查询|这份|该|此|的|中|里|文件|文档|材料|资料|原文|原件|"
         r"(?:出处|来源|文件名称?)[为是]?|表格|台账|内容|信息|核对如下|见|出自|第\d+页|结论|回答|答复|"
         r"(?:金额|款项)(?:如下|见下表)|显示|载明|记载|写明|注明|明确(?=显示|载明|记载|写明|注明)|[:：、,\-])")
_ONLY_META = re.compile(rf"(?:关于)?(?:(?:申请|到账|付款|支付|退款)情况)?(?:{_META})*")
_FRAME = re.compile(
    r"^(?:(?:结论|依据原文|原文如下)[：:]|因此|所以|综上所述|综上|总之|此外|同时|其中|"
    r"(?:关于)?(?:申请|到账|付款|支付|退款)情况[：:]|"
    rf"(?:根据|依据)(?:{_META})*?(?:显示|载明|记载|写明|注明|内容|文件)|"
    r"(?:文件|材料|资料|原文|原件)中?(?:明确)?(?:显示|载明|记载|写明|注明))[：:,]*")
_DOUBT = re.compile(
    r"但?(?:目前)?(?:据此)?(?:无法|不能|难以)(?:据此)?(?:确认|判断|证明)(?:该|此|这)?(?:笔|项)?(?:款项|退款|货款)?"
    r"(?:是否|已)(?:已|实际|真正)*(?:到账|入账|收到|支付|付款)")
_NO_RECEIPT = re.compile(r"[^，,]{0,12}未(?:收到|取得|见到?)[^，,]*(?:回单|凭证)")
_ASIDE = re.compile(r"[（(]([^（()）\n]*[\u4e00-\u9fff][^（()）\n]*)[)）]([^，,（()）。；;！!？?：:|\n]*)")
# What brackets hold without adding a statement.
_PLAIN_ASIDE = re.compile(r"(?:(?:大写|小写|币种|单位)[:： ]*)?(?:人民币|[美港欧日]元)?[ \d,.零一二两三四五六七八九十壹贰叁肆伍陆柒捌玖拾佰仟百千万亿元圆角分整正]*|含税|"
                          r"大写|小写|(?:以下)?(?:简称|称)[:： ]*[“\"]?[^，,（()）]{1,12}|第\d+页")
_ENDS = re.compile(r"[。！!？?：:]\s*[”」』\"）)]?\s*$")
_BLOCK = re.compile(r"\s*(?:#|\||[-*+>]\s|\d{1,2}[.、)）]|[（(]?[一二三四五六七八九十]+[)）、.]|第[一二三四五六七八九十百\d]+[条章节款]|[^\s：:，,。]{1,12}[：:])")
# Words that can withdraw what another sentence says.
CHANGES = re.compile(
    r"作废|解除|终止|撤销|撤回|无效|不发生效力|失效|废弃|草稿|草案|未签|未生效|更正|变更|调整|[上下]调|补充协议|补充合同|"
    r"暂定|暂按|暂估|预估|为准|取代|替代|不再|废止|停止|注销|未获|未经|拒绝|驳回|修改|修订|改为|改按|有误|错误|笔误|"
    r"[一二三四五六七八九\d]折|折扣|减免|扣减|冲销|冲正|核减|不作数|作罢|取消")
# Words that speak of the truth of the lines around them, whichever record those are about.
RECANTS = re.compile(r"(?:说法|陈述|主张|记载|内容|情况|信息|数字|数据|金额)[^，,。]{0,8}(?:不实|不属实|有误|错误|误传|虚假|不认可)|并无此事|不属实|不成立|"
                     r"误传|误填|填错|误写|误记|伪造|虚构|虚报|虚假|谎称|样[表例张]|示例|范例|模板|待核|未经核实")
# A line that opens a list and says nothing about whether the list is true.
_OPENS = re.compile(r"(?:以下为|具体|主要|双方|本|合同|协议|约定|登记|付款|支付|退款|收款|费用|价款|金额|交货|履行|交易|基本|相关|申请|的)*"
                    r"(?:如下|情况|安排|信息|内容|条款|约定|事项|记录|明细|义务|责任|方式|地点|备注|说明)(?:如下)?")
# The next sentence, when it turns on the one before.
TURNS = re.compile("但|然而|不过|该|此|其|后来?|随后|之后|实际|经查|经核|上述|前述|另|除非|如")
# What a sentence may lose without the amount meaning anything else.
_OMITTED = re.compile(r"(?:付款|收款|出借|借款|经办|登记|审核)(?:人|单位|方)[：:为是][^未不无非没否已称退账错误拒系，,]{2,20}|"
                      r"(?:截至|登记|付款|支付|签订|申请)?(?:日期|时间)?[：:为是]?[\d年月日\-/.]+|原?(?:订单|合同|协议)[：:为是]?<[^>]+>")
_DISPUTES = re.compile("退|返还|冲|撤|冻结|异议|争议|款|金额|价|[付收入到]账?|账|汇")
_PAID = [re.compile(a) for a in ("付清|结清|还清|付讫|清偿", "到账|入账|收到", "支付|付款|打款|已付|未付", "退款|退还|退回", "收款|收取")]
_PART = re.compile("部分|余款|尾款|剩余|[未没不][^，,]{0,4}(?:全额|全部|足额)")
# Columns whose figures the amount rules compare.
_PRICED = re.compile(r"(?:合同|实付|已?支付|应付|申请|到账|退款|含税)*(?:金额|总额|价款|总价|单价|租金|本金|利息|余额|保证金|违约金|定金|订金|货款|退款|尾款|首付款?|预付款|手续费|费用|运费|实付|已付|应付|支付)"
                     r"(?:/[^/()]{1,3})?(?:\([^()]*\))*")
# Words that make an amount or a payment less than certain, or tell which one it is.
_BACKWARD = re.compile("退回|退汇|退还|原路退|已退|退款|退票|返还|冲正|冲回|冲销|红冲|撤回|撤销|撤单|拒付|止付|追回|划回|扣回|冻结|失败|未成功|待付|待审|审批中|处理中")
_REVERSAL = "退|返还|冲|撤|拒付|止付|追回|划回|扣回|冻结|失败|异议"
_HEDGE = re.compile("争议|预计|预期|计划|拟|打算|承诺|主张|要求|请求|声称|自称|据称|涉嫌|疑似|可能|或许|大约|约合|左右|原定|原为|曾|首笔|首批|最高|最低|不超过|上限|下限")
_SORT = re.compile("退款|货款|价款|定金|订金|保证金|押金|违约金|预付款|首付款?|尾款|余款|租金|借款|本金|利息|运费|手续费|奖金|工资")
# What an amount or a payment depends on, or who says so.
_LIMITS = re.compile(r"(?!如[期约数实]|若干|当[事日天]|待遇|因此)(?:如|若|据|除非|待|当|因).*|(?!.*是.*的$)[^，,]*[后前时的称]|.*(?:待核|核实).*")
# A column name of these words alone says no more than the amount rules compare.
_COLUMN = re.compile(r"\([^()]*(?:元|币|税|USD|CNY)[^()]*\)|/?[万亿]?元|人民币|合同|实际|实付|实收|已|应付|支付|付款|到账|申请|登记|交易|含税|金额|总额|总价|单价|费用|余额|的|"
                     + _SORT.pattern)
_NUMBERED = re.compile(rf"(?:交易)?(?:{_KIND})?书?(?:编号|单号|号码?)")
_NAMED = re.compile(r"(?:付款|收款|出借|借款|经办|登记|审核|申请)?(?:人|单位|方|姓名|户名|名称)|开户行|.*银行")
_CODE = re.compile(r"(?i)(?=.*\d)(?=.*[a-z])[a-z\d]+(?:-[a-z\d]+)+")
_CODES = re.compile(r"(?i)(?<![a-z\d-])[a-z\d]+(?:-[a-z\d]+)+(?![a-z\d-])")
# A cell that holds a number of a record, never the name of a column such as 2026年付款状态.
_NUMBER_CELL = re.compile(r"(?=.*\d)[^\u4e00-\u9fff]+|.*\d号")
_CLEAN = r"[^未不无非没否已称退账错误拒系撤冻（()）]{2,20}"
_FIGURE_TEXT = re.compile(r"(?:人民币|[A-Za-z]{3}|[美港欧日]元)?[-+¥￥$]?(\d[\d,]*(?:\.\d+)?)([万亿]?)(?:元整?|美元|港元|欧元)?")
# How a spreadsheet and a Word table are written down: "A2　…| B2　…" and "第 1 列　…| 第 2 列　…".
_CELL = re.compile(r"(?:^|\s\|\s)\s*(?:([A-Z]{1,3})\d+|第 (\d+) 列)\u3000")
_CURRENCY = re.compile("币种[为是:：]?(?:人民币|[美港欧日]元|英镑|[A-Za-z]{3})")
_PARTY = re.compile("(?:实际|最终)?(?:(?:收款|付款)(?:人|方|单位)|收取|收款)")
_ASKING = re.compile(r"什么|多少|多久|多长|是否|怎么|如何|何时|何人|几|哪[个些里份]?|谁|吗|呢|请问|有没有|了|的|是|为|[^\u4e00-\u9fffA-Za-z0-9]+")


def question_words(question):
    """Pairs of neighbouring characters the question uses, without its asking words and record numbers."""
    for start, end, owner in reversed(list(amount_binding.mentions(question))):
        if owner.number:
            question = question[:start] + " " + question[end:]
    return {part[i:i + 2] for part in _ASKING.split(question) for i in range(len(part) - 1)}


def _coded(text):
    """The text on one line without markup, every record number written as <number>."""
    text = re.sub(r"\s+", " ", unicodedata.normalize("NFKC", text))
    if len(text) > 2000:
        return text  # No sentence is this long. It is compared as it stands.
    text = re.sub(r"^\s*(?:[-*+>•]|\d{1,2}[.、)）])\s+", "", text)
    parts, start = [], 0
    for begin, end, owner in amount_binding.mentions(text):
        if owner.number:
            parts += [_MARKUP.sub("", text[start:begin]), f"<{_MARKUP.sub('', owner.number).casefold()}>"]
            start = end
    return "".join([*parts, _MARKUP.sub("", text[start:])])


def _unfold(text, answer=False):
    """A bracketed remark becomes a clause of its own, after the clause it interrupts.

    The reader's own mark on a formula's saved result is no remark of the original."""
    return _ASIDE.sub(lambda m: m[1] + m[2] if _PLAIN_ASIDE.fullmatch(m[1]) or (
        answer and _SORT.fullmatch(m[1])) else f"{m[2]}，{m[1]}", text.replace(FORMULA, ""))


def _settle(text):
    for pattern, same in _SAME:
        text = pattern.sub(same, text)
    return re.sub("了$", "", text.strip("、|-,"))


def _grid(line, name=""):
    """{column: cell} when the line is a row of a table."""
    if found := list(_CELL.finditer(line)):
        if found[0].start() == 0:
            ends = [m.start() for m in found[1:]] + [len(line)]
            return {m[1] or m[2]: line[m.end():end] for m, end in zip(found, ends)}
    if re.match(r"\s*\|", line):
        cells = line.strip().removeprefix("|").removesuffix("|").split("|")
    elif "\t" in line:
        cells = line.split("\t")
    elif name.lower().endswith(".csv") and "," in line or line.count(",") > 1:
        cells = line.split(",")
    else:
        return None
    return dict(enumerate(cells))


def _joined(text, rows=False):
    """Undo hard line breaks, so that a broken line cannot lose its "尚未"."""
    lines = []
    for line in visible_text(text).split("\n"):
        last = lines[-1] if lines else ""
        if not rows and line.strip() and last.strip() and not _CELL.match(line) and not _CELL.match(last) and "\0" not in line + last and not _ENDS.search(last) and not _BLOCK.match(line) and not (
                re.match(r"\s*[#|]", last) or re.search(r"号[^，,。]*[A-Za-z0-9]\W*$", last)):
            lines[-1] += line.strip()
        else:
            lines.append(line)
    return lines


def governs(line):
    """Whether a line puts the lines below it in doubt, like "以下说法不属实：". None when it opens nothing."""
    if line.lstrip().startswith("#"):
        return bool(RECANTS.search(line) or CHANGES.search(line))
    if re.match(r"\W*(?:以下|下列|下述|下表|本表)", line) and any(p.search(line) for p in (RECANTS, CHANGES, _HEDGE)):
        return True
    if not re.search(r"[:：]\W*$", line):
        return None
    text = re.sub("<[^>]+>", "", _coded(line)).rstrip(":：")
    return bool(text) and not _OPENS.fullmatch(text)


def turns(text):
    """Whether a sentence may take back or limit the one before it."""
    text = text.strip()
    return not text.startswith("#") and bool(TURNS.match(text) or _NOT.search(text) or CHANGES.search(text) or RECANTS.search(text)
                                             or re.search(_REVERSAL, text))


def doubted(lines):
    """{line: the line above that puts it in doubt}. Only a heading as high as the one above it ends the doubt."""
    under, lead, level, depth = {}, None, 0, 0
    for i, line in enumerate(lines):
        if heading := re.match(r"\s*(#+)", line):
            depth = len(heading[1])
            if lead is not None and depth <= max(level, 1):
                lead = None
        if lead is not None:
            under[i] = lead
        elif governs(line):
            lead, level = i, depth
    return under


class _Said(NamedTuple):
    owner: object  # A record number, a tuple of several, "" where the document has none, "?" when it cannot be told.
    clauses: tuple
    raw: tuple     # The same clauses before they were settled.


def _say(sentence, own, answer=False):
    """A sentence as compared clauses and its record. `own` is the record of a sentence that names none."""
    text = _coded(sentence)
    if own not in ("", "?") and isinstance(own, str):
        text = _THIS.sub(f"<{own}>", text)
    elif _THIS.search(text):
        own = "?"
    parts = re.split(r"[，,；;](?!\d{3})", text)
    text = _LABEL.sub("", ",".join(_FRAME.sub("", _FRAME.sub("", part)) for part in parts) if answer else ",".join(parts))
    codes = tuple(dict.fromkeys(re.findall(r"<([^>]+)>", text)))
    if len(codes) == 1:
        text = re.sub(rf"<{re.escape(codes[0])}>的?", "", text)
    raw = tuple(part for part in re.split(r"[，,；;](?!\d{3})", text) if part.strip("、|-:："))
    return _Said(codes[0] if len(codes) == 1 else codes or own, tuple(_settle(part) or part for part in raw), raw), codes


def _claimed(raw):
    if not re.search(r"\d|[一二两三四五六七八九十百千万亿零壹贰叁肆伍陆柒捌玖拾佰仟][^，,]*[元圆分角]", raw):
        return []  # No figure, so no need to look for one.
    return [fact for fact in amount_binding.claims(re.sub("<([^>]+)>", r" \1 ", raw), "") if fact.value is not None]


def _own_number(doc):
    """The number the document gives itself, "" for a document without any number, "?" when that cannot be told."""
    own, other, seen = set(), set(), set()
    for row in doc.get("locations", ()):
        seen |= {owner.number.casefold() for owner in subjects(row["text"]) if owner.number}
        for line in row["text"].split("\n"):
            if len(line) <= 200 and re.search("号", line):
                text = _coded(line)
                if _FIELD.match(text):
                    # "补充协议编号：Y" next to it leaves open which of the two an unnumbered line is about.
                    (own if _OWN.match(text) else other).add(re.search(r"<([^>]+)>", text)[1])
    return next(iter(own)) if len(own) == 1 and other <= own else "?" if seen else ""


class _Line(NamedTuple):
    said: _Said
    values: frozenset  # The amounts it states.
    paid: tuple        # The kinds of payment it speaks of.
    doubted: bool
    doc: str
    follows: object    # The sentence after it.
    against: bool = False  # A cell that says the payment did not go through.


class _Row(NamedTuple):
    cells: dict
    headers: list  # The rows of names above it, the nearest last.
    doubted: bool
    notes: list    # The lines around the table, and its rows of one cell.
    raws: dict     # The cells as written: a number can hold brackets.
    owners: list   # The records it is about, as _owners tells them.


class _Originals:
    """The original's sentences that state an amount or a payment, each with what it depends on."""

    def __init__(self, pairs):
        self.lines, self.recants, self.rows, own = [], set(), [], {}
        texts = {}
        for doc, chunk in pairs:
            if doc["id"] not in own:
                own[doc["id"]] = _own_number(doc)
                # A line above the retrieved part may put it in doubt, so the whole document is read.
                parts, last = [], None
                for row in doc.get("locations", ()):
                    # A new sheet or a new table starts with other columns.
                    sheet = str(row.get("where", "")).rsplit(" · ", 1)[0]
                    parts += ["\0" + sheet] * (sheet != last) + [row["text"]]
                    last = sheet
                texts[doc["id"]] = "\n".join(parts) or chunk["content"], str(doc.get("name", ""))
        for ident, (text, name) in texts.items():
            self._read(text, own[ident], ident, name)
        self.single = next(iter(own.values())) if len(own) == 1 else "?"

    def _read(self, text, own, doc, name):
        lines = _joined(_unfold(text), name.lower().endswith(".csv"))
        under, found, headers, notes, before, inside, card = doubted(lines), [], [], [], [], False, None
        start = len(self.rows)
        for number, line in enumerate(lines):
            if RECANTS.search(line):
                self.recants |= {(doc, _settle(_MARKUP.sub("", part))) for part in re.split(r"[。！!？?，,；;]", line) if RECANTS.search(part)}
            if line.startswith("\0"):
                # The name of a sheet may say what its rows are. A Word table keeps the paragraph above it.
                before = [*(before if re.match("\0(?:正文|表 )", line) else []), line[1:]]
            if line.startswith("\0") or not line.strip():
                headers, inside = [], False
                continue
            grid = _grid(line, name)
            cells = {k: _MARKUP.sub("", unicodedata.normalize("NFKC", cell)) for k, cell in (grid or {}).items()}
            cells = {k: cell for k, cell in cells.items() if cell}
            raws = {k: grid[k] for k in cells}
            if len(cells) > 1:
                if not inside:
                    headers, notes, before, inside, card = [], before[-10:], [], True, None
                values = list(cells.values())
                if card is None and (
                        len(values) % 2 == 0 and _NUMBERED.fullmatch(values[0]) and _NUMBER_CELL.fullmatch(values[1]) or
                        len(values) == 2 and len(self.rows) > start and self.rows[-1].notes is notes and len(self.rows[-1].cells) == 2 and
                        re.fullmatch("(?:交易|付款|支付|处理)?(?:状态|结果|情况|进度)|备注|附言", values[0])):
                    # A slip with its names on the left. The rows above it belong to it when they come in pairs too.
                    above = []
                    while len(self.rows) > start and self.rows[-1].notes is notes and len(self.rows[-1].cells) % 2 == 0:
                        above.append(self.rows.pop())
                    card = _Row({}, [{}], number in under, notes, {}, [])
                    self.rows.append(card)
                    for row in reversed(above):
                        self._pair(card, row.cells, row.raws)
                elif card is not None and _NUMBERED.fullmatch(values[0]) and values[0] in card.headers[0].values():
                    # The same name again starts the next slip.
                    card = _Row({}, [{}], number in under, notes, {}, [])
                    self.rows.append(card)
                if card is not None:
                    self._pair(card, cells, raws)
                    continue
                self.rows.append(_Row(cells, headers, number in under, notes, raws, []))
                if not any(_FIGURE_TEXT.fullmatch(cell) or _NUMBER_CELL.fullmatch(cell) or re.fullmatch(r"[-:]+|[\d年月日\-/.: ]+", cell)
                           for cell in cells.values()):
                    headers = [*headers, cells]
                if "," not in line or name.lower().endswith(".csv"):
                    continue
            else:
                # A line next to a table, or a row of one cell, may be about all of it.
                line = next(iter(cells.values()), line) if grid else line
                if not line.lstrip().startswith("#"):
                    notes.append(line)
                    before.append(line)
                if not grid:
                    headers, notes, inside = [], [], False
            if not line.lstrip().startswith("#"):
                found += [(match[1], number in under) for match in re.finditer(r"([^。！!？?]+)([。！!？?]?)", line)
                          if match[2] not in ("？", "?") and match[1].strip()]
        names = {id(cells) for row in self.rows[start:] for cells in row.headers}
        around = {}
        for row in self.rows[start:]:
            if id(row.cells) not in names:
                if id(row.notes) not in around:
                    around[id(row.notes)] = [code for note in row.notes for code in self._written(_MARKUP.sub("", note), note)]
                row.owners.extend(self._owners(row, own, around[id(row.notes)]))
                self._cells(row, doc)
        for i, (sentence, doubt) in enumerate(found):
            if not _DISPUTES.search(sentence) and not _BACKWARD.search(sentence) and not re.search(r"\d", sentence):
                continue
            said, _ = _say(sentence, own)
            values = frozenset(fact.value for raw in said.raw for fact in _claimed(raw))
            paid = tuple(k for k, pattern in enumerate(_PAID) if any(pattern.search(raw) for raw in said.raw))
            if values or paid or _BACKWARD.search(sentence):
                self.lines.append(_Line(said, values, paid, doubt, doc,
                                        _say(found[i + 1][0], own)[0] if i + 1 < len(found) else None))

    @staticmethod
    def _pair(card, cells, raws):
        """Names and values side by side become the columns of the one row of a slip."""
        columns = list(cells)
        if len(columns) % 2:
            card.notes.append(cells[columns.pop()])
        for name, value in zip(columns[::2], columns[1::2]):
            k = len(card.cells)
            card.cells[k], card.headers[0][k], card.raws[k] = cells[value], cells[name], raws[value]

    def _cells(self, row, doc):
        """A cell that speaks of a payment can contradict a sentence. It never carries an answer by itself."""
        owner = "?" if "?" in row.owners else tuple(row.owners)
        for k, cell in row.cells.items():
            name = row.headers[-1].get(k, "") if row.headers else ""
            paid = tuple(k for k, pattern in enumerate(_PAID) if pattern.search(cell))
            none = re.fullmatch(r"(?:人民币|[¥￥])?[0.,]+元?|无|否|[-/—]+", cell)
            done = re.fullmatch("正常|是|(?:已|交易|支付|付款|转账|处理)?(?:成功|完成)|已(?:支付|付款?|付清|到账|入账|结清)", cell)
            against = bool((_BACKWARD.search(name) or re.search("未付|欠付|尚欠", name)) and not none or
                           re.search("实付|已付|到账|实收", name) and none or not done and not _BACKWARD.search(name) and
                           re.search("状态|结果|情况|进度|是否.*(?:付|到账|入账|收|结清)", name))
            if paid or against or _BACKWARD.search(cell):
                self.lines.append(_Line(_Said(owner, (_settle(cell) or cell,), (cell,)), frozenset(), paid, True, doc, None, against))

    @staticmethod
    def _written(cell, raw):
        """The numbers in a text, read as sentences are read, so that both name a record the same way."""
        if not re.search(r"\d", cell):
            return []
        return [*(code for code in _CODES.findall(cell) if _CODE.fullmatch(code)), *re.findall("<([^>]+)>", _coded(raw))]

    def _owners(self, row, own, around):
        """Every record a row is about. Only a contract it names itself takes it away from the contract its document or table is about."""
        found, contract = [], False
        for k, cell in row.cells.items():
            if not re.search(r"\d", cell):
                continue
            raw = row.raws[k]
            name = row.headers[-1].get(k, "") if row.headers else ""
            if _NUMBERED.fullmatch(name):
                found.append(cell)
                contract |= bool(re.search("合同|协议|借据", name)) or not around and own in ("", "?")
            # A remark such as 付2026-001货款 names the contract without the word.
            if _NUMBERED.fullmatch(name) or re.search("附言|备注|用途|摘要|说明", name) and not re.search(r"\d(?:元|万|年|月|日|%|次|笔|期)", cell):
                found += re.findall("<([^>]+)>", _coded("合同 " + re.sub(r"^\s*(?:支付|付|转|汇)", "", raw)))
            found += self._written(cell, raw)
            contract |= bool(re.search("(?:合同|协议|借据)[^<]{0,6}<", _coded(raw)))
        if not contract:
            found += around
            # A document that leaves its own number open says nothing against the number a row gives.
            found += [own] if own not in ("", "?") or not found else []
        return dict.fromkeys(code.casefold() for code in found)

    def about(self, owner):
        owners = set(owner) if isinstance(owner, tuple) else {owner}
        return [line for line in self.lines if line.said.owner == "?" or owners & (
            set(line.said.owner) if isinstance(line.said.owner, tuple) else {line.said.owner})]

    def keeps(self, owner, values, sorts, stated):
        """Whether every sentence that gives this record this amount lets the answer give it."""
        lines = [line for line in self.about(owner) if values & line.values]
        named = [line for line in lines if any(values & {fact.value for fact in _claimed(raw)} and sorts & set(_SORT.findall(raw))
                                               for raw in line.said.raw)]
        rows = [row for row in self.rows if any(self._amount(cell, values) for cell in row.cells.values()) and (
            not isinstance(owner, str) or owner in ("", "?") or not {owner, "", "?"}.isdisjoint(row.owners or ("",)))]
        return bool(lines or rows) and all(self.complete(line, stated, False) for line in named or lines) and all(
            self._plain(row, owner, values, "".join(stated)) for row in rows)

    @staticmethod
    def _amount(cell, values):
        return any(Decimal(number.replace(",", "")) * scale in values for number in re.findall(r"\d[\d,]*(?:\.\d+)?", cell)
                   for scale in (1, 10**4, 10**8, Decimal("0.01")))

    def _plain(self, row, owner, values, everything):
        """Whether the answer keeps every remark in the row, in the name of the amount's column and around the table."""
        if row.doubted or any((turns(line) or _HEDGE.search(line)) and _settle(_MARKUP.sub("", line)).rstrip("。") not in everything
                              for line in row.notes):
            return False
        # A cell may open with the number the answer is about, which the answer's own words leave out.
        opening = re.compile(rf"{re.escape(owner)}(?![a-z\d\-])" if isinstance(owner, str) and owner not in ("", "?") else "(?!)", re.I)
        for k, cell in row.cells.items():
            names = [header[k] for header in row.headers if k in header]
            name = names[-1] if names else ""
            if _FIGURE_TEXT.fullmatch(cell):
                if self._amount(cell, values) and any(
                        part not in everything for one in names for part in re.split(r"\W+", _COLUMN.sub(" ", one)) if part):
                    return False
            elif not (re.fullmatch(r"无|正常|人民币|[美港欧日]元|[A-Z]{3}|[\d年月日时分秒\-/.: ]+|(?i:(?=.*\d)[a-z\d\-]+)", cell) or _NUMBERED.fullmatch(name) or
                      _NAMED.fullmatch(name) and re.fullmatch(_CLEAN, cell) or _settle(opening.sub("", cell, count=1) if opening.match(cell) else cell).rstrip("。") in everything):
                return False
        return True

    def complete(self, line, stated, payment):
        """Whether the answer keeps what the sentence depends on and does not hide what takes it back."""
        if line.doubted or any(doc == line.doc and text not in stated for doc, text in self.recants):
            return False
        everything = "".join(stated)
        for clause, raw in zip(line.said.clauses, line.said.raw):
            if any(word not in everything for word in _HEDGE.findall(raw)):
                return False
            if _claimed(raw) and re.search("退还|退回|冲", raw) and not {
                    fact.value for fact in _claimed(raw)} & self.stated:
                return False
            if clause in stated or _claimed(raw) or _OMITTED.fullmatch(raw) or _CURRENCY.fullmatch(raw) or not payment and (
                    _NO_RECEIPT.fullmatch(raw) or _DOUBT.fullmatch(raw)):
                continue
            # The payment itself is said in the answer's words. A condition or a source of it is not a payment.
            if payment and any(p.search(raw) for p in _PAID) and not _LIMITS.fullmatch(raw) and (
                    all(re.search(words, everything) or not re.search(words, raw) for words in (_REVERSAL, _NOT.pattern, "称|认为|表示"))):
                continue
            return False
        after = line.follows
        if after and after.owner in (line.said.owner, "?", "") and not all(clause in stated for clause in after.clauses):
            text = "，".join(after.raw)
            if any(kind == "classification" for (kind, *_), _ in results(text)):
                return True  # What the money is has its own rule.
            if not all(_NO_RECEIPT.fullmatch(raw) or _DOUBT.fullmatch(raw) for raw in after.raw) or payment:
                plain = after.owner == line.said.owner and any(_claimed(raw) for raw in after.raw) and not re.search(_REVERSAL, text)
                return not (TURNS.match(text) or _NOT.search(text) or CHANGES.search(text) or RECANTS.search(text) or
                            _DISPUTES.search(text) and not plain)
        return True


def _paid_words(answer):
    """What the payment rules have compared, with the words that go with it."""
    return [r"(?:尚|还|并|从)*(?:未曾|未能|未|没有|不曾|并非)?" + re.escape(
        re.sub("<[^>]+>的?", "", _LABEL.sub("", _coded(phrase)))) if kind != "classification" else
            "(?:其|该笔?|并|性质|款项|退款|不|非|属于|是|为)*" + re.escape(re.split("属于|不是|并非|是|非", phrase)[-1])
            for (kind, *_), phrase in results(answer) if kind != "unresolved"]


def _rest(raw, phrases):
    for phrase in phrases:
        raw = re.sub(phrase, "|", raw)
    return [w for w in re.split(r"[|<>\s，,、:：已向给由]+|该笔?|的", raw)
            if w and w not in ("款项", "货款", "退款", "价款", "已", "尚", "也", "均") and not _ONLY_META.fullmatch(w)]


def _returned(owner, originals, stated):
    """Whether the money went back according to another sentence, and the answer does not say so."""
    everything = "".join(stated)
    told = _BACKWARD.search(everything)
    return any(line.against and line.said.clauses[0] not in everything or not told and any(
        _BACKWARD.search(text) and not _DOUBT.search(text) for text in line.said.raw) for line in originals.about(owner))


def _contrary(said, owner, originals, stated):
    """Another payment clause says it the other way, or only of a part, and the answer leaves it out."""
    for raw in said:
        kinds = [k for k, pattern in enumerate(_PAID) if pattern.search(raw)]
        if kinds and _returned(owner, originals, stated):
            return True
        for line in originals.about(owner) if kinds else ():
            for clause, text in zip(line.said.clauses, line.said.raw):
                if clause not in stated and not _DOUBT.search(text) and any(_PAID[k].search(text) for k in kinds) and (
                        bool(_NOT.search(clause)) != bool(_NOT.search(_settle(raw))) or _PART.search(text) and not _PART.search(raw)):
                    return True
    return False


def _paid(raw, owner, phrases, originals, stated, question):
    """Whether the clause is a compared payment and nothing else that this record's own payment sentence lacks."""
    if re.fullmatch("[^，,]{0,12}[未已](?:收到|支付|付清|结清)(?:款项|货款|退款|价款|租金)", raw) and any(
            _settle(raw) in line.said.clauses for line in originals.about(owner)):
        phrases = [*phrases, re.escape(raw)]  # The number stood inside it: "未收到合同 X 的款项".
    words, kinds = _rest(raw, phrases), {k for k, pattern in enumerate(_PAID) if pattern.search(raw)}
    if owner == "?" or not any(re.search(phrase, raw) for phrase in phrases):
        return False
    lines = [line for line in originals.about(owner) if kinds & set(line.paid)]
    if not kinds:  # Signing, approval or "未记载金额" are not payments, and would leave out "但已作废" or "后补记100元".
        return False
    if _contrary((raw,), owner, originals, stated):
        return False
    sorts = set(_SORT.findall(raw))
    if sorts and not any(sorts <= set(_SORT.findall("".join(line.said.raw))) for line in lines):
        return False
    lines = [line for line in lines if not (named := set(_SORT.findall("".join(line.said.raw)))) or named & (
        sorts or set(_SORT.findall(question)))]
    if not lines:
        return False
    joint = re.search("[与和及、]", re.sub("<[^>]+>[与和及、]?", "", _coded(question)))
    for line in lines:
        for clause, text in zip(line.said.clauses, line.said.raw):
            if line.doubted or not any(_PAID[k].search(text) for k in kinds) or _DOUBT.search(text) or clause in stated:
                continue
            # Whose payment it is may be left out only when the question names that one alone.
            who = [w for w in _rest(text, [p.pattern for p in _PAID]) if re.search(r"[\u4e00-\u9fff]", w) and not re.fullmatch(
                r"(?:人民币)?\d[\d,.]*(?:[万亿]?元|美元)?|[\d年月日\-/.]+", w)]
            if any(w not in raw and (w not in question or joint) and not re.fullmatch("(?:全额|足额|全部|部分|实际|已|未|本次)+", w) for w in who):
                return False
    if words and not any(all(any(w in text for text in line.said.raw) for w in words) for line in lines) or CHANGES.search("".join(words)) or \
            _NOT.search("".join(words)):
        return False
    return any(originals.complete(line, stated, True) for line in lines)


def _statement_risk(answer, pairs, question):
    """Whether the answer says anything but amounts and payments, or cuts one of these out of its sentence."""
    originals = _Originals(pairs)
    asked = tuple(dict.fromkeys(re.findall(r"<([^>]+)>", _coded(question))))
    if asked:
        base = asked[0] if len(asked) == 1 else "?"
    else:
        # Without a number only a single document can be meant.
        base = originals.single
    phrases, said, table = _paid_words(answer), [], []
    if re.search(r"(?m)^\s*:?-+:?\s*\|", answer):
        # A table drawn without its outer lines. An empty first cell stays a cell.
        answer = "\n".join(f"|{line}|" if "|" in line else line for line in answer.split("\n"))
    owner, proven, tables = base, False, []
    for line in [*answer.split("\n"), ""]:
        if line.lstrip().startswith("|"):
            table.append(line)
            continue
        if table:
            tables.append(table)
            table = []
        for sentence in re.split(r"[。！!？?]", _unfold(line, True)):
            # "补件代码 X" next to an amount does not make X the record of that amount.
            sentence = re.sub(r"[，,]\s*[\u4e00-\u9fff]{1,6}代码[:：为是\s]*[A-Za-z0-9-]+\s*$", lambda m: "" if any(
                _MARKUP.sub("", m[0][1:]) in _MARKUP.sub("", chunk["content"]) for _, chunk in pairs) else m[0], sentence)
            one, codes = _say(sentence, owner, True)
            owner = "?" if len(codes) > 1 else one.owner
            said.append(one)
    stated = {clause for one in said for clause in one.clauses}
    originals.stated = {fact.value for one in said for raw in one.raw for fact in _claimed(raw)}
    for table in tables:
        if not _figures(table, base, originals, stated):
            return True
        proven = True
    alone = sum(bool(one.clauses) for one in said) == 1
    for one in said:
        for clause, raw in zip(one.clauses, one.raw):
            if re.fullmatch(r"[\d.,、]+", raw):
                return True  # A number, and not of what.
            if _ONLY_META.fullmatch(re.sub("<[^>]+>", "", raw)):
                continue
            proven = True
            if values := {fact.value for fact in _claimed(raw)}:
                if not originals.keeps(one.owner, values, set(_SORT.findall(raw)), stated) or (
                        re.search("已|到账|入账|付清|付款|支付", raw) and _returned(one.owner, originals, stated)):
                    return True
                continue
            if _paid(raw, one.owner, phrases, originals, stated, question):
                continue
            if _CURRENCY.fullmatch(raw):
                continue
            if (_PARTY.search(raw) or alone and re.fullmatch("[甲乙丙丁戊]方", raw)) and not CHANGES.search(raw):
                # Who pays whom has been compared, but not what it depends on. The names stand in that sentence.
                names = [w for w in re.split(_PARTY.pattern + "|[、|\\s,:：为是由向给的]+", raw)
                         if w and w not in ("款项", "该笔款项", "这笔款项") and not _ONLY_META.fullmatch(w)]
                if any(originals.complete(line, stated, True) and all(any(w in text for text in line.said.raw) for w in names)
                       for line in originals.about(one.owner)):
                    continue
                return True
            if _DOUBT.fullmatch(raw) and one.owner != "?" and not any(
                    pattern.search(text) and not _NOT.search(text) for line in originals.about(one.owner)
                    for text in line.said.raw for pattern in _PAID[1:3]):
                continue
            # What the amount depends on, or its date, as the same sentence of the original has it.
            if (_LIMITS.fullmatch(raw) and not re.match("[^据]*已", raw) or _OMITTED.fullmatch(raw)) and any(
                    clause in line.said.clauses and stated & set(line.said.clauses) - {clause} for line in originals.about(one.owner)):
                continue
            # "尚未收到…回单" may leave out who has not received it, when the original says nothing else with it.
            if _NO_RECEIPT.fullmatch(raw) and any(
                    text.endswith(clause) and all(_NO_RECEIPT.fullmatch(r) or _DOUBT.fullmatch(r) for r in line.said.raw)
                    for line in originals.about(one.owner) for text in line.said.clauses):
                continue
            return True
    return not proven


def _figures(lines, base, originals, stated):
    """Whether a table of the answer holds only record numbers, sources and amounts that its originals let it give."""
    rows = [line.strip().removeprefix("|").removesuffix("|").split("|") for line in lines]
    if len(rows) < 3 or not all(re.fullmatch(r"\s*:?-+:?\s*", cell) for cell in rows[1]):
        return False
    headers = [_MARKUP.sub("", header) for header in rows[0]]
    keyed = [i for i, name in enumerate(headers) if re.fullmatch(rf"(?:{_KIND})?书?(?:编号|单号|号码?)", name)]
    for row in rows[2:]:
        if len(row) != len(headers):
            return False
        owner = _MARKUP.sub("", row[keyed[0]]).casefold() if len(keyed) == 1 else base
        for name, header, cell in zip(headers, rows[0], row):
            cell = _MARKUP.sub("", unicodedata.normalize("NFKC", cell))
            if not cell or re.fullmatch(rf"(?:{_KIND})?书?(?:编号|单号|号码?)", name) or re.fullmatch("资料来源|来源|出处|文件名?", name) and \
                    re.fullmatch(rf"(?:{_META})*", cell):
                continue
            if name in ("币种", "货币") and re.fullmatch(r"[A-Za-z]{3}|人民币|[美港欧日]元|英镑", cell):
                continue
            if not (_PRICED.fullmatch(re.sub(r"[\s*_`#]", "", unicodedata.normalize("NFKC", header))) and (number := re.fullmatch(
                    r"(?:人民币|[A-Za-z]{3}|[美港欧日]元)?[-+¥￥$]?(\d[\d,]*(?:\.\d+)?)([万亿]?)(?:元|美元|港元|欧元)?", cell))):
                return False
            value = Decimal(number[1].replace(",", "")) * {"": 1, "万": 10**4, "亿": 10**8}[
                number[2] or next(iter(re.findall("[万亿](?=元)", header)), "")]
            if not originals.keeps(owner, {value}, set(_SORT.findall(name)), stated):
                return False
    return True


def verified_answer(folder, documents, proof, question, answer, *, diagnostics=None):
    def hold(reason, message, refs):
        if diagnostics is not None:
            diagnostics["guard_reason"] = reason
        return message, refs, True
    stored = matched_chunks(documents, proof)
    if missing := lost(folder, {doc["id"]: doc for doc, _ in stored}.values()):
        # The model has read text that nobody can check now, so nothing of the answer is shown.
        gone = "》、《".join(dict.fromkeys(doc["name"] for doc, _ in stored if doc["id"] in missing))
        return hold("source_unavailable", f"本次查到的《{gone}》原件已损坏或缺失，无法核对，暂不答复。请在知识库的原始文档中补回原件后再问。",
                    list(dict.fromkeys(doc["id"] for doc, _ in stored if doc["id"] not in missing)))
    stored = with_equal_text(documents, stored, folder)
    documents = [{**doc, "locations": without(doc["locations"], "apart")} if doc.get("locations") else doc for doc in documents]
    reading = {doc["id"]: doc for doc in documents}
    pairs = [(reading[doc["id"]], chunk) for doc, chunk in stored]
    names = SourceNames(documents)
    retrieved_parts = {c.get("knowledge_id", d["id"]) for d, c in pairs}
    original_question = question
    requested = names.select(question, retrieved_parts)
    question = names.pattern.sub(" ", question)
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
    issue = _verified_records(folder, stored, names, requested, original_question, answer)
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
    open_ = [({**d, "locations": without(d["locations"], "hidden", "remark")} if d.get("locations") else d, c) for d, c in pairs]
    if _statement_risk(plain, pairs, question) or open_ != pairs and _statement_risk(plain, open_, question):
        return hold("statement", "这一点不采用模型的说法，请以原文为准。", refs)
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
        positions = [(i, start, end) for i, row in enumerate(without(doc.get("locations", []), "apart"))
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
    rows = [{"text": row["text"], "bare": row["bare"], "hits": row.get("hits", []), "other": row.get("other", False), "ordinal": ordinals[row["id"]], "position": list(row["position"]),
             "name": _label(documents, ordinals[row["id"]])[0] + " · " + row["where"]} for row in excerpts["rows"]]
    notes = [{"text": text, "files": [{"name": _label(documents, ordinals[i])[0], "ordinal": ordinals[i]} for i in ids]}
             for text, ids in excerpts["notes"]]
    return {"lead": excerpts["lead"], "rows": rows, "notes": notes}


def reference_links(documents, answer):
    """A name in prose cannot identify one of multiple same-named attachments."""
    seen, citations = [], []
    _, mentions = SourceNames(documents).display(answer["text"], set(answer["ids"]))
    # Of documents that read the same, the answer may name only one.
    texts = {_whole_text(doc) for doc in documents if doc["id"] in mentions} - {None}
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
        if not shared and not answer["blocked"] and (
                doc["id"] in mentions or _whole_text(doc) in texts):
            citations.append(row)
    return seen, citations
