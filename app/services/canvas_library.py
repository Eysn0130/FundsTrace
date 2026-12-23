"""One case tool for the canvas: what the case's own documents say, quoted by the program.

A question often sets the books against a contract. The model names the contract or the words to look for; the
documents, the clauses and, where they leave no doubt, whether the agreed price equals what was paid are the
program's. No amount or conclusion about a document is taken from the model's words.
"""
from dataclasses import dataclass
from decimal import Decimal
import re

from .knowledge import library, lookup

NAME = "case_library_search"
DESCRIPTION = ("查本案知识库里的合同、协议、笔录等文字资料，返回资料名和原文。问题提到合同、编号或约定时用它，不要用命令或读文件去找。"
               "钱实际转了多少仍用 case_db_summary。两边是否一致由程序比对。")
SCHEMA = {"type": "object", "additionalProperties": False, "required": ["query"], "properties": {
    "query": {"type": "string", "minLength": 1, "maxLength": 120,
              "description": "合同编号和要找的内容，用空格隔开，如 HT-001 价款"}}}
NUMBER = re.compile(r"(?<![A-Za-z0-9])(?=[A-Za-z0-9_/-]*\d)[A-Za-z]{1,8}[A-Za-z0-9]*(?:[-_/][A-Za-z0-9]+)+(?![A-Za-z0-9])")
ABOUT = re.compile(r"合同(?!款)|协议|笔录|知识库|资料里|约定")
_PRICE = re.compile(r"(?:合同|协议)?(?:总?价款|总价|总金额|总额)|合同金额|协议金额")
# A price that is still open, partial or of another agreement settles nothing.
_OPEN = re.compile(r"暂定|暂估|预计|不超过|不低于|以上|以下|约为|变更|调整|原定|原价|修订|补充|另行|若|如果|违约|赔偿|已付|未付|支付至|尾款|首付|预付|定金|%|％|不含|除外")
# Said anywhere in the document, these may change or divide the price.
_CHANGED = re.compile(r"第[一二三四五六七八九十\d]+[期次笔批]|分期|每[年季月周日天吨台件个次套米]|单价|改为|更改|变更|调整|作废|解除|终止|折|优惠|减免|减价|扣减|抵扣|抵销|另付|追加|修订|补充协议")
_PAYS = "买方|买受人|购买方|购货方|需方|采购方|付款方|付款人|委托方|委托人|定作方|定作人|承租方|承租人|发包方|发包人|受让方|受让人|托运方|托运人"
_PAID = "卖方|出卖人|销售方|销货方|供方|供货方|收款方|收款人|受托方|受托人|承揽方|承揽人|出租方|出租人|承包方|承包人|转让方|出让方|转让人|承运方|承运人"
CLAUSES, WIDTH, DOCUMENTS = 6, 220, 3


@dataclass(frozen=True)
class Agreed:
    """The one price a single document gives for the one contract asked about."""
    number: str
    document: str
    amount: Decimal
    currency: str
    text: str
    open: str = ""  # Why this price is set against nothing.


def numbers(text):
    return list(dict.fromkeys(match[0].upper() for match in NUMBER.finditer(text)))


def _clauses(text):
    return [one.strip() for one in re.split(r"(?<=[。；;])|\n+", text) if one.strip()]


def _agreed(number, documents):
    from .canvas_answer import amounts_of

    def left(why, amount=None, currency=""):
        return Agreed(number, "", amount, currency, "", why)

    if not documents:
        return None
    if len(documents) != 1:
        return left("写有这个编号的资料不止一份")
    doc, clauses = documents[0]
    text = "\n".join(clauses)
    if doc.get("scans"):
        return left("合同是图像识别稿，数字以原图为准")
    if numbers(text) != [number]:
        return left("资料里还写有别的合同编号")
    if match := _CHANGED.search(text):
        return left(f"合同里写有“{match[0]}”，价款可能分次或有变动")
    priced = [one for one in clauses if _PRICE.search(one) and re.search(r"\d|[壹贰叁肆伍陆柒捌玖拾佰仟]", one)]
    found = set()
    for one in priced:
        amounts = set(amounts_of(one))
        if _OPEN.search(one) or len(amounts) != 1 or not next(iter(amounts))[1]:
            return left("合同价款写得不确定")
        found |= amounts
    if len(found) != 1:
        return left("合同里没有读到唯一的价款")
    (amount, currency), = found
    return Agreed(number, doc["name"], amount, currency, text)


def _pays(text, payer, payee):
    """Whether the contract names `payer` as the side that pays `payee`, and nothing in it says otherwise."""
    text = re.sub(r"[ \t\u3000*“”\"]", "", text)
    for letter in "甲乙丙丁":
        if match := re.search(rf"{letter}方(?:[（(][^）)\n]{{0,16}}[）)])?[:：为是](?P<name>{re.escape(payer)}|{re.escape(payee)})(?![\w])", text):
            # 甲方（买方）：name keeps its role beside the name.
            text = text.replace(match[0], f"{match[0]}\n").replace(f"{letter}方", match["name"])

    def role(name, words):
        name = re.escape(name)
        return re.search(rf"(?:{words})[）)]?(?:{name})?[:：为是]?{name}|{name}[（(][^）)\n]{{0,12}}(?:{words})", text)

    def gives(one, other):
        return re.search(rf"{re.escape(one)}[^。；;\n]{{0,8}}[向给]{re.escape(other)}[^。；;\n]{{0,16}}付", text)

    says = role(payer, _PAYS) or role(payee, _PAID) or gives(payer, payee)
    denies = role(payer, _PAID) or role(payee, _PAYS) or gives(payee, payer)
    return bool(says and not denies)


def _quoted(doc, clauses):
    clauses = [re.sub(r"(?<=\])(?=[(\[])", " ", one.replace("<", "＜").replace("`", "'")) for one in clauses]
    cut = [one if len(one) <= WIDTH else one[:WIDTH] + "……" for one in clauses[:CLAUSES]]
    name = re.sub(r"[\r\n*`\[\]<>|]", " ", doc["name"])
    return "\n".join([f"**资料《{name}》**" + ("（图像识别稿，数字以原图为准）" if doc.get("scans") else ""), "",
                      *("> " + one.replace("\n", " ") + "\n>" for one in cut)]).removesuffix("\n>")


def look(case, query, facts):
    """The quoted passages, as one block of the answer."""
    facts.used = True
    grant = lookup.bind(case)
    if grant is None or not grant.head:
        return "**本案知识库里还没有资料**，合同、笔录等文字内容无从查起。"
    documents = library.snapshot(grant.root, grant.head)["documents"]
    # The person's own words decide which contract is meant, over a number the model may have mistyped.
    asked = numbers(facts.question) or numbers(query)
    words = [one for one in re.split(r"[\s，、,]+", NUMBER.sub(" ", query)) if len(one) > 1]
    found = []
    if asked:
        for doc in documents:
            clauses = list(dict.fromkeys(one for chunk in doc["chunks"] for one in _clauses(chunk["content"])))
            if set(asked) & set(numbers("\n".join([doc["name"], *clauses]))):
                found.append((doc, clauses))
        blocks = [_quoted(doc, [one for one in clauses if set(asked) & set(numbers(one)) or _PRICE.search(one)
                                or any(word in one for word in words)])
                  for doc, clauses in found[:DOCUMENTS]]
        if len(asked) == 1:
            facts.agreed = _agreed(asked[0], found)
        missing = [one for one in asked if not any(one in numbers("\n".join([doc["name"], *clauses])) for doc, clauses in found)]
        if missing:
            blocks.append(f"**本案知识库里没有出现 {'、'.join(missing)}**。")
        if len(found) > DOCUMENTS:
            blocks.append(f"另有 {len(found) - DOCUMENTS} 份资料也写有这个编号，未列。")
    else:
        by_id = {doc["id"]: doc for doc in documents}
        hits = {}
        for hit in lookup.search(case, query, 4, binding=grant):
            hits.setdefault(hit["document"], []).extend(
                [one for one in _clauses(hit["text"]) if any(word in one for word in words)] or _clauses(hit["text"])[:2])
        blocks = [_quoted(by_id[key], list(dict.fromkeys(clauses))) for key, clauses in hits.items()]
        blocks = blocks or [f"**本案知识库里没有查到“{' '.join(words) or query}”**。"]
    if lookup.bind(case) != grant:
        raise lookup.Unavailable("Knowledge binding changed during lookup")
    return "\n\n".join(blocks)


def compared(facts):
    """Whether what was paid equals the agreed price, stated only where both sides are certain. Else why it is not."""
    agreed = facts.agreed
    if not agreed or not facts.paid:
        return ""
    why, sums = agreed.open, []
    if not why:
        named = {pair: sums for pair, sums in facts.paid.items() if all(name in agreed.text for name in pair)}
        fit = [sums for pair, sums in named.items() if _pays(agreed.text, *pair)]
        if len(fit) != 1:
            why = "合同没有写明由谁付给谁，或与查到的付款方向不同" if named else "合同双方与查到的收付双方对不上"
        elif None in (sums := fit[0]):
            why = "有流水待核或没有计入，合计还不确定"
        elif len(sums) != 1 or sums[0].currency.upper() != agreed.currency:
            why = "币种不同"
    if why:
        return f"没有比对合同 {agreed.number} 与流水的金额：{why}。请对照上面两边的原文。"
    paid, = sums
    gap = paid.amount - agreed.amount
    said = (f"流水里 {paid.payer} 付给 {paid.payee} 合计 {paid.currency} {paid.amount:,.2f}（{paid.count} 笔），"
            f"合同 {agreed.number} 约定价款 {agreed.currency} {agreed.amount:,.2f}：")
    return said + ("**金额一致**。" if not gap else f"**金额不一致**，流水比约定{'多' if gap > 0 else '少'} {paid.currency} {abs(gap):,.2f}。")
