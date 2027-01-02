"""One case tool for the canvas: what the case's own documents say, quoted by the program.

A question often sets the books against a contract. The model names the contract or the words to look for; the
documents, the clauses and how the agreed price and what was paid differ are the program's. No amount or conclusion about a document is taken from the model's words.
"""
from dataclasses import dataclass
from decimal import Decimal, localcontext
import re
import unicodedata

from ..money import money_decimal
from . import canvas_asked, canvas_paths
from .canvas_flows import plain
from .knowledge import library, lookup, materials

NAME = "case_library_search"
DESCRIPTION = ("查本案知识库里的合同、协议、笔录等文字资料，返回资料名和原文。问题提到合同、编号或约定时用它，不要用命令或读文件去找。"
               "钱实际转了多少仍用 case_db_summary。两边是否一致由程序比对。")
SCHEMA = {"type": "object", "additionalProperties": False, "required": ["query"], "properties": {
    "query": {"type": "string", "minLength": 1, "maxLength": 120,
              "description": "合同编号和要找的内容，用空格隔开，如 HT-001 价款"}}}
NUMBER = re.compile(r"(?<![A-Za-z0-9])(?=[A-Za-z0-9_/-]*\d)[A-Za-z]{1,8}[A-Za-z0-9]*(?:[-_/][A-Za-z0-9]+)+(?![A-Za-z0-9])")
ABOUT = re.compile(r"合同(?!款)|协议|笔录|知识库|资料里|约定")
_PRICE = re.compile(r"(?:合同|协议)?(?:总?价款|总价|总金额|总额)|合同金额|协议金额")
_NUMERAL = re.compile(r"[\d０-９〇零二两三四五六七八九十百千万亿壹贰叁肆伍陆柒捌玖拾佰仟%％]|一[个年月日天期次份笔元成半倍]")
_FIGURE = re.compile(r"\d|[壹贰叁肆伍陆柒捌玖拾佰仟]")
# A price that is still open, partial or of another agreement settles nothing.
_OPEN = re.compile(r"暂定|暂估|预计|不超过|不低于|以上|以下|约为|变更|调整|原定|原价|修订|补充|另行|若|如果|违约|赔偿|已付|未付|支付至|尾款|首付|预付|定金|%|％|不含|除外")
# Said beside the price or anywhere else, these may change or divide it. The person is told which.
_CHANGED = re.compile(r"第[一二三四五六七八九十\d]+[期次笔批]|分期|每[年季月周日天吨台件个次套米]|单价|改为|更改|变更|调整|作废|取消|无效|失效|草稿|解除|终止"
                      r"|折|优惠|减免|减价|下调|上调|扣减|抵扣|抵销|另付|另计|增加|追加|修订|补充协议|协商|结算")
CLAUSES, WIDTH, DOCUMENTS = 6, 220, 3
EXCHANGE = 660  # An answer on record may run to several sentences.
_ASKED, _TOLD = (re.compile(rf"(?:\S{{0,8}}?{word}|{letter})\s*[：:]") for word, letter in ("问Q", "答A"))
EMPTY = "**本案知识库里还没有资料**，合同、笔录等文字内容无从查起。"


@dataclass(frozen=True)
class Agreed:
    """The one price a single document gives for the one contract asked about."""
    number: str
    document: str
    amount: Decimal | None
    currency: str
    text: str
    open: str = ""  # Why this price is set against nothing.
    hints: str = ""


def numbers(text):
    return list(dict.fromkeys(match[0].upper() for match in NUMBER.finditer(text)))


# The number of a payment reads like a contract's.
_PAYMENT = re.compile(rf"(?:流水|交易|订单|凭证|单)(?:编?号码?)?(?:是|为|[：:])?\s*(?:{NUMBER.pattern})", NUMBER.flags)


def contracts(question):
    return numbers(_PAYMENT.sub(" ", canvas_asked.without_accounts(question)))


def _clauses(text):
    """The sentences of a text. A question put on record and the answer to it are one: neither says anything alone."""
    split = [one.strip() for one in re.split(r"(?<=[。；;])|\n+|(?<![\w一-鿿])(?=[问答QA]\s*[：:])", text) if one.strip()]
    found, at = [], 0
    while at < len(split):
        end = at + 1
        if _ASKED.match(split[at]):
            told = next((n for n in range(end, min(end + 5, len(split))) if _TOLD.match(split[n])), None)
            if told and not any(_ASKED.match(one) for one in split[end:told]):
                end = told + 1
                while end < len(split) and not _ASKED.match(split[end]) and sum(map(len, split[at:end + 1])) <= EXCHANGE:
                    end += 1
        found.append("\n".join(split[at:end]))
        at = end
    return found


def _passages(doc, *, keep_repeated=False):
    """All of a document's sentences, read across the pieces it was cut into, which may overlap."""
    text = ""
    for chunk in doc["chunks"]:
        more = chunk["content"]
        shared = next((n for n in range(min(len(text), len(more), 2000), 9, -1) if text.endswith(more[:n])), 0)
        text += more[shared:] if shared else "\n" + more
    clauses = _clauses(text)
    return clauses if keep_repeated else list(dict.fromkeys(clauses))


_PRICE_LEAD = re.compile(r"(?:第[\d一二三四五六七八九十百]+条[、:：.，,]?)?(?:本|该|此)?(?:合同|协议)?"
                         r"(?:(?:编号[：:]?)?#[，,：:]?)?(?:约定)?的?(?:含税)?")
_PRICE_END = re.compile(r"(?:[,，]\s*(?:含税|分[一二两三四五六七八九十\d]+次付清)|（含税）|\(含税\))$")
_UNIT_LINE = re.compile(r"(?:本|此|该)?(?:合同|协议)?(?:计价|金额|货币|价格|结算)?"
                        r"(币种|币别|单位)[为是：:]([^。；;]+)[。；;]?")
_ALL_AMOUNTS = re.compile(r"(?:本|此|该)?(?:合同|协议)?(?:所有|全部|所列)?金额(?:均|都|一律)?"
                           r"(?:为|用|以|采用)([^。；;]+?)(?:计价|计|记)?[。；;]?")
# References on a separate page can change every price without containing
# another number. Unread instructions can veto a comparison, never scale it.
_PRICE_TERMS = re.compile(r"不再|替代|废除|停用|暂停|作廢|撤銷|無效|有误|勿用|请勿|存在错误|不准确"
                          r"|币种|币别|幣種|幣別|(?:计价|金额|货币)?单位[为是：:(（]|以[十百千万亿]+元为单位"
                          r"|金额(?:均|都|一律)?(?:为|用|以|采用)|乘以|除以|减半|翻倍|加倍|[×÷]\d")
_ADJUSTMENT = re.compile(r"(?:改为|变更为|调整为|下调|上调|只付|扣减|抵扣)([^。；;]+)[。；;]?$")
_OTHER_ITEM = re.compile(r"押金|定金|保证金|违约金|首付|预付|尾款|单价|利息|运费|手续费|税费|[费税]总额")
_ROLE = r"[甲乙丙买卖]方|出卖人|买受人"
_PARTY = re.compile(rf"({_ROLE})(?:[（(][^()（）\n]{{1,20}}[）)]|[）)])?\s*[：:]\s*([^\n　，,；;。]+?)"
                    rf"(?=\s+(?:{_ROLE})|[\n　，,；;。]|$)")
_PRICE_TRANSFER = re.compile(r"(?:^|[与和跟，,。？?；;])\s*(?P<payer>[^与和跟，,。？?；;]{0,30}?)(?:实际|一共|已经|已)?"
                             r"(?:支付|转账|[付转汇打退])给\s*(?P<payee>[^，。？?；;]{1,30}?)的?流水")


def _agreed(number, documents, gone=(), *, known=None):
    from .canvas_answer import mentions_money, price_of

    def left(why):
        return Agreed(number, "", None, "", "", why)

    if not documents:
        return None
    if gone:
        return left("有资料的原件已损坏或缺失，不能确定价款只有一处")
    if len(documents) != 1:
        return left("写有这个编号的资料不止一份")
    doc, clauses = documents[0]
    if doc.get("scans"):
        return left("合同是图像识别稿，数字以原图为准")
    if known and _qualified_elsewhere(known, doc, contract=True):
        return left("其他资料提到这份合同的变动或限制，价款需要核实")
    for row in doc.get("locations") or ():
        # The label may be visible while a sign, decimal point, currency or scale is hidden.
        label = _PRICE.search(row["text"])
        if label and (row.get("aside") in ("hidden", "remark") or any(
                row["text"][start:end].strip() and (end > label.start() or _FIGURE.search(row["text"][start:end]))
                for start, end in row.get("veiled") or ())):
            return left("批注或隐藏的内容里可能另有价款")
    # Quotation elides repeated lines. Proof counts occurrences, including two
    # equal prices, but not the overlap between adjacent chunks.
    if doc.get("chunks"):
        clauses = _passages(doc, keep_repeated=True)
    priced = [(line, label) for line in clauses for label in _PRICE.finditer(line)]
    if len(priced) != 1:
        return left("合同里没有读到唯一的价款")
    line, label = priced[0]
    lead = line[:label.start()]
    # Only the named contract can own the label. A deposit's 总额 or a
    # different item's price in the same sentence cannot supply the figure.
    subject = re.sub(re.escape(number), "#", lead, flags=re.I)
    if _OPEN.search(line) or not _PRICE_LEAD.fullmatch("".join(subject.split())):
        return left("合同价款写得不确定")
    value = re.sub(r"^(?:为|是|共计|合计)?\s*[:：=]?\s*", "", line[label.end():].strip())
    if value[-1:] in ("。", "；", ";", ".", "，", ","):
        value = value[:-1].rstrip()
    rest = [one for one in clauses if one != line]
    # A signed price such as CNY-10 is not a second contract number.
    identifiers = "\n".join([lead, *rest])
    if numbers(identifiers) != [number] or re.search(re.escape(number) + r"\.\d", identifiers, re.I):
        return left("资料里还写有别的合同编号")
    declarations, notes = [], []
    for one in rest:
        words = unicodedata.normalize("NFKC", "".join(one.split()))
        if declared := _UNIT_LINE.fullmatch(words):
            declarations.append(declared.groups())
        elif stated := _ALL_AMOUNTS.fullmatch(words):
            declarations.append(("单位", stated[1]))
        else:
            notes.append(_PARTY.sub("", one))
    price = price_of(_PRICE_END.sub("", value), declarations)
    if price is None:
        return left("合同价款的金额、单位或币种不能唯一确定到分")
    amount, currency = price
    # A notice can span two lines or chunks even though a price cannot.
    compact = unicodedata.normalize("NFKC", "".join("".join(one.split()) for one in notes))
    if (_ITEM_CHANGED.search(compact) or _PRICE_TERMS.search(compact) or _ITEM_CHANGED.search(doc["name"])
            or _CHANGED.search(doc["name"]) or _OPEN.search(doc["name"])):
        return left("合同另有变动或限制，价款需要核实")
    # What a late delivery costs is in every contract and changes nothing of its price.
    notes = [one for one in notes if not re.search(r"违约|逾期|滞纳|赔偿", one)
             or re.search(r"作废|取消|无效|失效|变更|调整|改为|废止", one)]
    terms = "".join("".join(one.split()) for one in notes)
    hints = list(dict.fromkeys(match[0] for match in _CHANGED.finditer(terms)))[:4]
    if other := [one for one in notes if mentions_money(one)]:
        # A separately stated adjustment is reported beside a historical
        # discrepancy. It must itself be complete, never a second price.
        change = _ADJUSTMENT.search(other[0])
        if (len(other) != 1 or not hints or not change or mentions_money(other[0][:change.start()])
                or not (adjusted := price_of(change[1])) or adjusted[1] != currency):
            return left("合同里还写有别的金额")
        hints.append("别的金额")
    return Agreed(number, doc["name"], amount, currency, "\n".join(clauses), hints="、".join(hints))


def _parties(text, payer, payee):
    """A name elsewhere in the document cannot displace either named party."""
    if not payer or not payee or payer == payee:
        return False
    declared = {(role, name.strip()) for role, name in _PARTY.findall(text)}
    if declared:
        return (len(declared) == 2 and {role for role, _ in declared} in ({"甲方", "乙方"}, {"买方", "卖方"}, {"出卖人", "买受人"})
                and {name for _, name in declared} == {payer, payee})
    # Without role fields the parties must at least be named together.
    return any(re.search(r"(?:^|[^\w]|由)" + re.escape(a) + r"\s*(?:与|和|及|、|向)\s*" + re.escape(b)
                         + r"(?=$|[^\w]|签订|订立|约定|双方)", text) for a, b in ((payer, payee), (payee, payer)))


def contract_parties(known, title):
    """A title can identify a document to quote even when the proposed payee is not a party.

    Inspect the entire edition, never just the hits for the model's search.
    Quote only the actual declarations, without treating a role as proof of payment.
    """
    if known is None:
        return "本案知识库现在读不了。", ()
    if gone := _gone(doc for doc, _ in known.all):
        return _unread(gone), ()
    found = [(doc, clauses) for doc, clauses in known.all if title in stem(doc["name"])
             or clauses and title in clauses[0]]
    if len(found) != 1:
        return "没有查到唯一对应的资料，请核对文书名称和编号。", ()
    doc, clauses = found[0]
    uncertain = "文书编号或签约方没有核实，请查看原件。", ()
    if (title not in (stem(doc["name"]), clauses[0] if clauses else "") or doc.get("scans")
            or any(row.get("aside") in ("hidden", "remark") or row.get("veiled") for row in doc.get("locations") or ())
            or _qualified_elsewhere(known, doc, contract=True)):
        return uncertain
    identifiers = [one for one in clauses if re.fullmatch(rf"(?:合同|协议)编号[：:]\s*{NUMBER.pattern}[。；;]?", one)]
    text = "\n".join([doc["name"], *clauses])
    if len(identifiers) != 1 or numbers(text) != numbers(identifiers[0]):
        return uncertain
    number, = numbers(identifiers[0])
    if any(number in numbers("\n".join([other["name"], *lines])) for other, lines in known.all if other is not doc):
        return uncertain
    parties = [one for one in clauses if _PARTY.fullmatch(one.rstrip("。；;"))]
    names = [name.strip() for _, name in _PARTY.findall(text)]
    roles = re.findall(r"[（(]([^()（）\n]{1,20})[）)]\s*[：:]", "\n".join(parties))
    other_lines = "\n".join(one for one in clauses if one not in parties)
    if (len(parties) != 2 or len(names) != 2 or not _parties(text, *names)
            or any(len(one) > WIDTH for one in parties) or len(set(roles)) != len(roles)
            or any(re.search(re.escape(role) + r"\s*(?:[：:]|为|是|由)", other_lines) for role in roles)
            or any(re.search(r"未定|待定|不详|未知|待填|待核|[?？*＊]", name) for name in names)
            or re.search("变更|作废|取消|无效|失效|草稿|解除|终止|修订|补充协议|改为|更改", text)
            or _ITEM_CHANGED.search(text)):
        return uncertain
    return _quoted(doc, identifiers + parties), names


def _asked_pair(facts, payer, payee):
    """Reading a contract can bring back both directions, even for a one-way question."""
    roles = facts.ways or {role: [name] for role, name in zip(("payer", "payee"), facts.pair)}
    # A person absent from the ledger is also absent from the resolved roles.
    explicit = _PRICE_TRANSFER.search(facts.question)
    for role, name in (("payer", payer), ("payee", payee)):
        wanted = roles.get(role)
        if wanted and name not in wanted and not (None in wanted and name in facts.own):
            return False
        if not wanted and explicit and explicit[role].strip() not in ("", name):
            return False
    return True


# What follows a name: words no name of a firm begins with, then signs of a firm, then words some firms do begin with.
_OWES = re.compile("人民币|先生|女士|应(?![急用])|未(?!来)|已|尚|须|需|将|仍|共欠|同意|承诺|归还|本人|欠|所(?=[欠借付收退还])|向(?![阳上日导])|[与及]|和(?![平谐美顺信])")
_FIRM = re.compile("公司|集团|中心|[店厂社院行部所](?:$|[尚应同承归本共仍未欠借退还收付在为与向])")
_DOES = re.compile("[给的为是在按于付支退还借收偿曾因从]")


def named(text, name, known):
    """Whether the text speaks of this party: 合成丁尚欠, not 合成丁香 or 合成丁未来科技公司."""
    for match in re.finditer(re.escape(name), text):
        rest = re.match("[一-鿿]*", text[match.end():])[0]
        for other in known:
            if len(other) > 1 and other in rest:
                rest = rest[:rest.index(other)]
        if not re.match(r"\w", text[match.end():]) or _OWES.match(rest) or not _FIRM.search(rest) and _DOES.match(rest):
            return True
    return False


def shown(clause):
    """The lines a passage is quoted in."""
    clause, width = plain(clause), EXCHANGE if _ASKED.match(clause) and "\n" in clause else WIDTH
    return (clause if len(clause) <= width else clause[:width] + "……").split("\n")


def _registered(grant):
    """The documents of the edition. One whose original is missing or damaged keeps its name only."""
    documents = library.snapshot(grant.root, grant.head)["documents"]
    gone = materials.lost(grant.root / grant.head, documents)
    return [{**doc, "chunks": [], "unavailable": True} if doc["id"] in gone else doc for doc in documents]


def _gone(documents):
    return [doc for doc in documents if doc.get("unavailable")]


def _unread(gone):
    names = "、".join("《" + re.sub(r"[\r\n*`\[\]<>|]", " ", doc["name"]) + "》" for doc in gone[:DOCUMENTS])
    more = f"等 {len(gone)} 份" if len(gone) > DOCUMENTS else ""
    return f"**资料{names}{more}的原件已损坏或缺失，这次没有查到其中的内容**，以上不能当作本案资料的全部。请在知识库的原始文档中补回原件。"


def _absent(what, gone):
    return f"**读得到的资料里没有出现 {what}**，有资料读不了，不能说明本案没有。" if gone else f"**本案知识库里没有出现 {what}**。"


def _quoted(doc, clauses):
    name = re.sub(r"[\r\n*`\[\]<>|]", " ", doc["name"])
    return "\n".join([f"**资料《{name}》**" + ("（图像识别稿，数字以原图为准）" if doc.get("scans") else ""), "",
                      *("> " + "\n>\n> ".join(shown(one)) + "\n>" for one in clauses[:CLAUSES])]).removesuffix("\n>")


def remember(facts, case, grant):
    """Keep one edition per question. A later read cannot renew earlier quotations."""
    saved = str(case), grant
    if (previous := getattr(facts, "library_read", None)) is not None and saved != previous:
        raise lookup.Unavailable("Knowledge binding changed during lookup")
    facts.library_read = saved


def current(facts, case=None):
    """Check the source again when returning the tool result or reusing a prior answer."""
    for item in (facts, getattr(facts, "earlier", None)):
        saved = getattr(item, "library_read", None)
        if saved is None:
            continue
        registered, grant = saved
        if case is not None and str(case) != registered:
            return False
        try:
            if lookup.bind(registered) != grant:
                return False
        except lookup.Unavailable:
            return False
    return True


def look(case, query, facts):
    """The quoted passages, as one block of the answer."""
    from .canvas_claims import asks_books
    facts.used = True
    grant = lookup.bind(case)
    remember(facts, case, grant)
    facts.absent = {*contracts(facts.question)}
    if grant is None or not grant.head:
        return EMPTY
    documents = _registered(grant)
    gone = _gone(documents)
    # The person's own words decide which contract is meant, over a number the model may have mistyped.
    asked = numbers(facts.question) or numbers(query)
    words = [one for one in re.split(r"[\s，、,]+", NUMBER.sub(" ", query)) if len(one) > 1]
    found = []
    if asked:
        published = []
        for doc in documents:
            if doc in gone:
                continue
            clauses = _passages(doc)
            published.append((doc, clauses))
            if set(asked) & set(numbers("\n".join([doc["name"], *clauses]))):
                found.append((doc, clauses))
        blocks = [_quoted(doc, [one for one in clauses if set(asked) & set(numbers(one)) or _PRICE.search(one)
                                or any(word in one for word in words)])
                  for doc, clauses in found[:DOCUMENTS]]
        facts.read |= {doc["id"] for doc, _ in found}
        if len(asked) == 1:
            facts.agreed = _agreed(asked[0], found, gone, known=Known(grant, published))
        missing = [one for one in asked if not any(one in numbers("\n".join([doc["name"], *clauses])) for doc, clauses in found)]
        facts.absent = set() if found or gone else facts.absent
        if missing:
            blocks.append(_absent("、".join(missing), gone))
        if len(found) > DOCUMENTS:
            blocks.append(f"另有 {len(found) - DOCUMENTS} 份资料也写有这个编号，未列。")
    else:
        by_id = {doc["id"]: doc for doc in documents}
        hits, loose = {}, {}
        for hit in lookup.search(case, query, 4, binding=grant):
            if hit.get("unavailable"):
                continue
            here = _clauses(hit["text"])
            told = [one for one in here if any(word in one for word in words)]
            # The answer may stand in the next piece of the document.
            both = lambda part: lambda one: len({*part.split("\n")} & {*one.split("\n")})  # noqa: E731
            whole = [one for one in _passages(by_id[hit["document"]]) if "\n" in one]
            told = [max(whole, key=both(part)) if any(map(both(part), whole)) else part for part in told]
            (hits if told else loose).setdefault(hit["document"], []).extend(told or here[:2])
        # Half of 押金多少，合计多少 may be all the model looked for. The other figures are found by the question's own words.
        for doc in documents if hits and not asks_books(facts.question) else ():
            if more := [one for one in _passages(doc) if re.search(r"\d", one) and _shared(facts.question, one, 3)]:
                hits.setdefault(doc["id"], []).extend(more)
        # The model may write a space into the name the person gave. That document is quoted as `ahead` does.
        by_name = [doc for doc in documents if doc not in gone and doc["id"] not in hits and stem(doc["name"]) in stem(query)
                   and (stem(doc["name"]) in called(facts) or doc["id"] in facts.read)]
        hits = hits or {key: clauses for key, clauses in loose.items() if key not in {doc["id"] for doc in by_name}}  # What has none of the words is no answer beside one that has.
        # A wider search can repeat the verified prices alongside headings
        # or text from unrelated files. The exact selection checked every
        # published document for competing labels and later corrections.
        selected = selected_items(facts, facts.documents)
        if selected and not gone and (selected.lines.issubset(hits.get(selected.source, ())) or
                                      any(doc["id"] == selected.source for doc in by_name)):
            blocks = [selected]
        else:
            blocks = [_told((doc, _passages(doc)), facts, [], True) for doc in by_name[:DOCUMENTS]]
            blocks += [_quoted(by_id[key], list(dict.fromkeys(clauses))) for key, clauses in hits.items()]
        blocks = blocks or [f"**{'读得到的资料' if gone else '本案知识库'}里没有查到“{' '.join(words) or query}”**。"]
        facts.absent = set() if gone else facts.absent
    blocks += [_unread(gone)] * bool(gone)
    if lookup.bind(case) != grant:
        raise lookup.Unavailable("Knowledge binding changed during lookup")
    return "\n\n".join(blocks)


def _beside(question, asked):
    """The questions that stand beside one with a number, in sentences of their own: a search by number leaves them out."""
    parts = [one.strip() for one in re.split(r"[?？。；;\n]", question)]
    return [one for one in parts if not numbers(one) and not any(number in one for number in asked) and re.search("合同|协议|借款|资料|笔录|约定", one)
            and re.search("多少|什么|哪|是否|有没有|吗$|几", one)]


def _shared(question, text, run=2):
    """Whether a text has two characters running of the question's own words, or as many as `run`."""
    words = re.sub(r"人民币|多少|什么|怎么|哪里|[^\w]", " ", question)
    return any(" " not in words[at:at + run] and words[at:at + run] in text for at in range(len(words) - run + 1))


def _segment(text, short):
    """The whole numbers a short one stands for, or the short one where the text gives it as a number of its own."""
    full = [number for number in numbers(text) if short in re.split(r"[-_/]", number)]
    return full or [short] * bool(re.search(
        rf"(?:编号|登记号?|备案号?|案号|文书号?|第)\s*[：:]?\s*{short}(?![\d.,])|(?<![\d.,]){short}\s*号", text))


_KINDS = ("合同", "协议", "笔录", "借条", "欠条", "收条", "收据")  # Two characters that name a document by themselves, as 记录 does not.


def _title(question, doc, clauses):
    """The part of the document's title, up to its end, that the question says: 笔录 of 询问笔录, 催告函."""
    best = ""
    for title in (canvas_paths.bare(doc["name"]), clauses[0] if clauses and len(clauses[0]) <= 30 else ""):
        title = re.sub(r"[^一-鿿]+$", "", title)
        best = max(best, next((title[-n:] for n in range(len(title), 1, -1) if title[-n:] in question and (n > 2 or title[-2:] in _KINDS)), ""), key=len)
    return best


_ITEM_ASK = re.compile(r"(?:请问|请查一下|查一下)?([一-鿿]{2,24}?)(?:是|为|有)?多少(?:钱|元)?")
_ITEM_SUM = re.compile(r"(?:[一-鿿]{0,22})(?:合计|总计|小计|共计|总额)")
_ITEM_FIGURE = r"[+-]?(?:[0-9]+|[0-9]{1,3}(?:,[0-9]{3})+)(?:[.][0-9]{1,2})?"
_ITEM_VALUE = re.compile(rf"\s*[：:=]?\s*(?:(?:人民币|[¥￥])\s*{_ITEM_FIGURE}(?:\s*[元圆])?|"
                         rf"{_ITEM_FIGURE}\s*(?:元|圆|人民币))\s*[。;；]?")

_ITEM_HEADING = re.compile(r"(?:报价页|(?:收费|费用|项目|报价|价格|结算|付款)?(?:明细|清单|价目|报价|费用)(?:表|页|单)?)[:：]?")
_ITEM_LABEL = re.compile("[一-鿿]{1,22}(?:费用|项目|材料|人工|[费金价款税])")
_ITEM_CHANGED = re.compile("更正|修正|重算|修改|替换|取代|变动|旧版|原版|废止|草案|暂行|预估|备选|示例|参考|样本|模拟|新旧"
                           "|执行|应付|实际|改成|更名|另有|重定|撤销|撤回|调减|调增|另附|更替|另见|为准")


def _plain_schedule(doc, clauses, selected):
    """Only elide other literal prices and a heading. A condition elsewhere may govern every amount."""
    name = canvas_paths.bare(doc["name"])
    if _OPEN.search(name) or _CHANGED.search(name.replace("结算", "")) or _ITEM_CHANGED.search(name):
        return False
    # Search results normally collapse identical sentences. Two separate
    # sections with the same price need their own scope even if the text agrees.
    parts = _passages(doc, keep_repeated=True) if doc.get("chunks") else clauses
    remaining = set(selected)
    heading = False
    for line in parts:
        if line in remaining:
            remaining.remove(line)
            continue
        if line in selected:
            return False
        if not heading and _ITEM_HEADING.fullmatch(line):
            heading = True
            continue
        match = _ITEM_LABEL.match(line)
        if (not match or not _ITEM_VALUE.fullmatch(line[match.end():]) or _ITEM_SUM.fullmatch(match[0])
                or _OPEN.search(match[0]) or _CHANGED.search(match[0]) or _ITEM_CHANGED.search(match[0])):
            return False
    return not remaining


def _qualified_elsewhere(known, selected, *, contract=False):
    """A separate notice may change all prices without repeating an item label."""
    def compact(text):
        return "".join(unicodedata.normalize("NFKC", text).casefold().split())

    name = compact(selected["name"]).replace("\\", "/").rsplit("/", 1)[-1]
    if not name:
        return True
    stem = canvas_paths.bare(name)
    quoted = re.compile(r"[《「『“‘〈\x22\x27]([^》」』”’〉\x22\x27]{1,260})[》」』”’〉\x22\x27]")

    def named(title):
        # NFKC has already normalized the punctuation. Strip only a
        # document role, never an edition number or a different suffix.
        title = re.sub(r"^(?:附件|附表|文件)(?:[一二三四五六七八九十\d]+)?:", "", title)
        title = re.sub(r"\((?:原件|正本|原文)\)$", "", title)
        return title in (name, stem)

    for doc, clauses in known.all:
        if doc is selected:
            continue
        # A file reference and its qualification can be on consecutive
        # lines or in the title. Never use a different schedule's amount.
        body = compact(doc["name"]) + "；" + "".join(map(compact, clauses))
        if not any(named(m[1]) for m in quoted.finditer(body)):
            bare = quoted.sub(" ", body)
            if name not in bare or not any(
                    re.sub(r"^(?:关于|涉及|依据|撤销|废止)", "", candidate) == stem or candidate == stem
                    for candidate in canvas_paths.split(bare)[1]):
                continue
        rest = body.replace(name, "").replace(stem, "") if stem else body
        if (_PRICE_TERMS.search(rest) or contract and _PRICE.search(rest) and _FIGURE.search(rest)
                or _OPEN.search(rest) or _CHANGED.search(rest) or _ITEM_CHANGED.search(rest)
                or re.search(r"不再|暂停|停用|废除|作廢|撤銷|無效|取消|\b(?:void(?:ed)?|revoked|superseded|cancelled)\b", rest)):
            return True
    return False


def _itemized(known, question):
    """An exact item and a written total may locate a single published document.

    Keep the quoted source lines. Do not infer a total, search by a partial
    label, combine documents, or treat the quoted prices as money booked.
    """
    from . import canvas_claims

    if not 0 < len(question) <= 240 or canvas_claims.asks_books(question):
        return None
    parts = re.split(r"[？?，,；;。]+", re.sub(r"\s+", "", question).rstrip("？?，,；;。"))
    if not 2 <= len(parts) <= CLAUSES:
        return None
    matches = [_ITEM_ASK.fullmatch(part) for part in parts]
    if not all(matches):
        return None
    labels = {m[1] for m in matches}
    if len(labels) != len(parts) or not 0 < sum(bool(_ITEM_SUM.fullmatch(x)) for x in labels) < len(labels):
        return None
    found, seen = [], set()
    prefixes = tuple(labels)
    for doc, clauses in known.all:
        if doc.get("unavailable"):
            return "", []
        items = []
        for line in clauses:
            if not line.startswith(prefixes):
                # A qualifying sentence can refer to the item in the middle
                # of a line, even in a separate document.
                compact = "".join(line.split())
                if any(label in compact for label in labels):
                    return "", []
                continue
            label = max((label for label in labels if line.startswith(label)), key=len)
            if len(line) > WIDTH or label in seen or not _ITEM_VALUE.fullmatch(line[len(label):]):
                return "", []
            items.append(line)
            seen.add(label)
        if items:
            if not _plain_schedule(doc, clauses, items):
                return "", []
            found.append((doc, items))
    if len(found) != 1 or seen != labels or _qualified_elsewhere(known, found[0][0]):
        return "", []
    return max(labels, key=lambda word: (len(word), word)), found


def titled(known, question):
    """The most any title is said of in the question, and the documents that have it."""
    # A first amount line may look like a document title after removing
    # its trailing digits. Never use that shortcut for an itemized request.
    title, found, _ = _selection(known, question)
    return title, found


def _selection(known, question):
    selection = _itemized(known, question)
    if selection is not None:
        title, found = selection
        return title, found, bool(found)
    said = [_title(question, *one) for one in known.all]
    best = max(said, key=len, default="")
    return best, [one for one, title in zip(known.all, said) if best and len(title) == len(best)], False


_SIDES = re.compile("[甲乙丙]方")  # Of whichever contract: no one's name, nor the 乙 of one.
_NOBODY = re.compile("[甲乙丙]方|流水|实际|对方|账上|账面|银行|合同|上面|上述|前面|这|那|他|她|本案|案里|知识库|资料|我们|签订|签的|双方|去年|今年|上传|要查")
_FIRMS = re.compile("[有限责任股份集团公司]+")  # The end of many a name, and no one's.
_LEAD = re.compile("^(?:.*[给欠]了?|(?:请|帮我|麻烦|我想|想|知道|查|看|问|核对|一下|下|了|[和与跟])+)")  # 看一下丙物流的合同 names 丙物流.


def _someone_else(question, text, others, own):
    """付给乙的合同款 is not in the contract with 丙. Whoever the question names, in full, by the end of the name or by one
    the books do not have, the document has to name too."""
    known, rest = {*others, *own}, question
    ends = {name: [name[at:] for at in range(1, len(name) - 1) if not _FIRMS.fullmatch(name[at:])] for name in others}
    for name in sorted(known, key=len, reverse=True):
        if len(name) > 1 and name in rest:
            rest = rest.replace(name, " ")
            if name not in own and not named(text, name, known):
                return True
    said = re.findall(r"(?:[付转打汇退还]给|欠|[和与跟])([^\s，。？的]{2,20})(?:的| 《)", rest) + re.findall(r"([一-鿿]{2,12})的(?:[这那]?[份个])?[《“\"「]? 《 ", rest)
    plain = _SIDES.sub(" ", text)
    if any(_LEAD.sub("", one) not in plain and not _NOBODY.search(one) for one in said):
        return True
    tails = {name: next((len(end) for end in parts if end in rest), 0) for name, parts in ends.items()}
    best = max(tails.values(), default=0)
    return bool(best) and not any(named(text, name, known) for name, size in tails.items() if size == best)


def stem(name):
    """What two spellings of a name have in common. W1 页眉文本框 is W1页眉文本框."""
    return canvas_paths.bare(re.sub(r"\s", "", name)).casefold()


def called(facts):
    """What the documents or files are called that the question names, as 收据.pdf or 《借款合同》."""
    return {stem(one) for one in [*facts.files, *re.findall("《([^《》\n]{1,80})》", facts.question)] if one.strip()}


def filed(known, names):
    """The documents that are called so."""
    return [one for one in known.all if stem(one[0]["name"]) in names] if known and names else []


def also(known, files):
    """The numbers in the names of these files that a document has. One that none has is asked for by nobody."""
    said = [number for one in files for number in numbers(one)]
    return [one for one in said if any(one in numbers("\n".join([doc["name"], *clauses])) for doc, clauses in known.all)] if known and said else []


def telling(documents, question, asked):
    """The clauses a question is likely after: with its number, an amount, or its own words, in their order."""
    from .canvas_answer import amounts_of
    return [one for _, clauses in documents for one in clauses
            if set(asked) & set(numbers(one)) or amounts_of(one) or _shared(question, one)]


def unread(case):
    """Why the case's documents cannot be read now, for the person who asked."""
    if lookup.busy_elsewhere(case):
        return "**知识库正在整理另一案件的资料，整理完才能查本案的合同、笔录等文字内容**。这次没有查，不等于资料里没有。"
    return "**本案知识库现在读不了**，合同、笔录等文字内容没有查到。"


def documents(case):
    """[(document, its clauses)] of the published edition with the grant they were read under, None where it cannot be read."""
    try:
        grant = lookup.bind(case)
        known = _registered(grant) if grant and grant.head else []
    except (lookup.Unavailable, ValueError, OSError):
        return None
    return Known(grant, [(doc, _passages(doc)) for doc in known])


def empty(case):
    """Whether the case has no document at all, without reading any."""
    try:
        grant = lookup.bind(case)
        return not (grant and grant.head and library.snapshot(grant.root, grant.head)["documents"])
    except (lookup.Unavailable, ValueError, OSError):
        return False


@dataclass(frozen=True)
class Known:
    grant: object
    all: list

    def __bool__(self):
        return bool(self.all)


def _told(one, facts, whole, by_name):
    """A document, quoted as the question asks for it. Asked for `by_name`, what is left out is said."""
    doc, clauses = one
    told = clauses if len(clauses) <= CLAUSES else telling([one], facts.question, whole) or clauses[:2]
    if by_name and len(clauses) > CLAUSES:
        if re.search("数字|数值|数额|号码|数据", facts.question):
            told = [clause for clause in clauses if _NUMERAL.search(clause)] or told
        elif re.search("什么|哪些内容|内容是|大意|主要", facts.question) and len(told) < CLAUSES:
            more = [clause for clause in clauses if clause not in told][:CLAUSES - len(told)]
            told = [clause for clause in clauses if clause in told or clause in more]
    told, notes = told[:CLAUSES], []
    if by_name and len(told) < len(clauses):
        notes.append(f"这份资料共 {len(clauses)} 段，这里只列出 {len(told)} 段，其余请看原文。")
    if by_name and any(shown(clause)[-1].endswith("……") for clause in told):
        notes.append("较长的段落只列出开头。")
    return _quoted(doc, told) + ("\n\n" + "".join(notes) if notes else "")


class _ItemQuote(str):
    """A single schedule verified for every part of this exact question."""
    question: str
    source: str
    lines: frozenset[str]


def selected_items(facts, blocks):
    if not (facts.pieces or facts.agreed or facts.against):
        return next((one for one in blocks if isinstance(one, _ItemQuote) and one.question == facts.question
                     and facts.read == {one.source}), None)


def ahead(case, known, facts, whole, short, loose, others):
    """The documents the question itself names, quoted. Returns them and the full numbers they are known by."""
    def say(block):
        facts.used = True
        facts.blocks.append(block)
        facts.documents.append(block)

    asked, short = [*whole, *short, *loose], [*short, *loose]
    if known is None:
        if asked:
            say(unread(case))
        return [], whole
    texts = ["\n".join([doc["name"], *clauses]) for doc, clauses in known.all]
    named_so = filed(known, called(facts))
    gone = _gone(doc for doc, _ in known.all)
    selected = False
    if asked:
        stands = {one: list(dict.fromkeys(full for text in texts for full in ([one] * (one in numbers(text)) if one in whole else _segment(text, one))))
                  for one in asked}
        full = list(dict.fromkeys(number for one in asked for number in stands[one]))
        found = named_so + [one for one, text in zip(known.all, texts) if one not in named_so and any(
            number in numbers(text) or number in short and _segment(text, number) == [number] for number in full)]
        missing = [one for one in asked if not stands[one] and one not in loose]
        if not found and not missing:
            return [], whole
        whole = list(dict.fromkeys([*whole, *(number for number in full if number not in short)]))
    elif named_so:
        found, missing = named_so, []
    else:
        rest = facts.question
        for name in sorted({*others, *facts.own}, key=len, reverse=True):
            rest = rest.replace(name, " ") if len(name) > 1 else rest
        (title, found, itemized), missing = _selection(known, rest), []
        selected = itemized and rest == facts.question and not facts.pieces
        if len(found) != 1 or _someone_else(facts.question.replace(title, " 《 "), "\n".join(found[0][1]), others, facts.own):
            return [], whole  # Which one is meant is not clear.
        if len(title) == 2 and re.search(rf"[一-鿿](?<![的份个这那本该和与跟在从看付签按照据问下查案]){title}|(?:[询讯]问|调查|备案){title}", rest):
            return [], whole  # 采购合同 is not the only contract there is.
    remember(facts, case, known.grant)
    if lookup.bind(case) != known.grant:
        raise lookup.Unavailable("Knowledge binding changed during lookup")
    facts.read |= {doc["id"] for doc, _ in found}
    if len(whole) == 1 and any(re.search("合同|协议", "\n".join([doc["name"], *clauses])) for doc, clauses in found):
        facts.agreed = _agreed(whole[0], [one for one in found if one[0] not in gone], gone, known=known)
    facts.absent = {one for one in missing if one in whole} if not found and not gone else set()
    said = []
    for one in found[:DOCUMENTS]:
        doc, clauses = one
        if doc in gone:
            continue
        said.append(_told(one, facts, whole, one in named_so))
    if missing:
        said.append(_absent("、".join(missing), gone) if known else f"**本案知识库里还没有资料**，{'、'.join(missing)} 的内容无从查起。")
    if len(found) > DOCUMENTS:
        said.append(f"另有 {len(found) - DOCUMENTS} 份" + ("资料也写有这个编号" if asked else "同名资料") + "，未列。")
    if beside := _beside(facts.question, asked) if asked and known else []:
        said.append(f"资料这次只按编号查，没有去查“{'”“'.join(beside)}”，请单独再问。")
    said += [_unread(gone)] * bool(gone)
    block = "\n\n".join(said)
    if selected and not found[0][0].get("scans"):
        block = _ItemQuote(block)
        block.question = facts.question
        block.source, block.lines = found[0][0]["id"], frozenset(found[0][1])
    say(block)
    return found[:DOCUMENTS], whole


def compared(facts):
    """The two numbers side by side, and by how much they differ. Whether they are one and the same money is the
    person's to say: no wording of a contract is read for that."""
    agreed = facts.agreed
    if not agreed or not facts.found():
        return ""
    if _OTHER_ITEM.search(facts.question) and not re.search(r"价款|合同金额|协议金额|总价", facts.question):
        return ""
    if (asked := contracts(facts.question)) and asked != [agreed.number]:
        return ""
    if not facts.paid:
        return f"没有比对合同 {agreed.number} 与流水的金额：查到的不是双方之间全部往来的合计。"
    lines = []
    if not agreed.open:
        for (payer, payee), sums in facts.paid.items():
            if not _parties(agreed.text, payer, payee) or not _asked_pair(facts, payer, payee):
                continue
            if None in sums:
                lines.append(f"流水里 {payer} 付给 {payee} 的合计还不确定，有待核或没有计入的，没有与合同比对。")
                continue
            for paid in sums:
                try:
                    value = money_decimal(paid.amount)
                except ValueError:
                    lines.append(f"流水里 {payer} 付给 {payee} 的合计不能确定到分，没有与合同比对。")
                    continue
                said = f"流水里 {payer} 付给 {payee} 合计 {paid.currency} {value:,.2f}（{paid.count} 笔），"
                if paid.currency.upper() != agreed.currency:
                    lines.append(said + "与合同币种不同，没有比对。")
                    continue
                with localcontext() as context:
                    context.prec = 40  # Exact cents through the full money_decimal range, including a carry.
                    gap = value - agreed.amount
                if agreed.hints and not gap:
                    lines.append(said + "不能据此认定价款相符。")
                    continue
                lines.append(said + ("与合同价款**两数相等**。" if not gap else
                                     f"比合同价款{'多' if gap > 0 else '少'} {paid.currency} {gap.copy_abs():,.2f}，**两数不相等**。"))
    if not lines:
        return f"没有比对合同 {agreed.number} 与流水的金额：{agreed.open or '合同双方与查到的收付双方对不上'}。请对照上面两边的原文。"
    caution = f"合同里还写有“{agreed.hints}”，没有比对合同的现行价款。以下只列原文数字和账面差额。" if agreed.hints else ""
    return "\n\n".join(filter(None, [caution, f"合同 {agreed.number} 写的价款是 {agreed.currency} {agreed.amount:,.2f}。", *lines,
                                     "这里只比数字，是不是同一笔款请看合同原文。"]))
