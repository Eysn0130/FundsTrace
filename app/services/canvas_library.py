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
# A price that is still open, changed, partial or of another agreement settles nothing.
_OPEN = re.compile(r"暂定|暂估|预计|不超过|不低于|以上|以下|约为|变更|调整|原定|原价|修订|补充|另行|若|如果|违约|赔偿|已付|未付|支付至|尾款|首付|预付|定金|%|％|不含|除外")
CLAUSES, WIDTH, DOCUMENTS = 6, 220, 3


@dataclass(frozen=True)
class Agreed:
    """The one price a single document gives for the one contract asked about."""
    number: str
    document: str
    amount: Decimal
    currency: str
    text: str


def numbers(text):
    return list(dict.fromkeys(match[0].upper() for match in NUMBER.finditer(text)))


def _clauses(text):
    return [one.strip() for one in re.split(r"(?<=[。；;])|\n+", text) if one.strip()]


def _agreed(number, documents):
    from .canvas_answer import amounts_of

    if len(documents) != 1 or documents[0][0].get("scans"):
        return None
    doc, clauses = documents[0]
    if numbers("\n".join(clauses)) != [number]:
        return None
    priced = [one for one in clauses if _PRICE.search(one)]
    found = set()
    for one in priced:
        amounts = amounts_of(one)
        if not re.search(r"\d", one) and not re.search(r"[壹贰叁肆伍陆柒捌玖拾佰仟]", one):
            continue
        if _OPEN.search(one) or len(set(amounts)) != 1 or not amounts[0][1]:
            return None
        found |= set(amounts)
    if len(found) != 1:
        return None
    (amount, currency), = found
    return Agreed(number, doc["name"], amount, currency, "\n".join(clauses))


def _quoted(doc, clauses):
    cut = [one if len(one) <= WIDTH else one[:WIDTH] + "……" for one in clauses[:CLAUSES]]
    name = re.sub(r"[\r\n*`\[\]<>|]", " ", doc["name"])
    return "\n".join([f"**资料《{name}》**" + ("（图像识别稿，数字以原图为准）" if doc.get("scans") else ""), "",
                      *("> " + one.replace("\n", " ") + "\n>" for one in cut)]).removesuffix("\n>")


def look(case, query, facts):
    """The quoted passages, as one block of the answer."""
    facts.used = True
    facts.library += 1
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
    """Whether what was paid equals the agreed price, stated only where both sides are certain."""
    agreed, paid = facts.agreed, facts.latest
    if not agreed or not paid or paid.amount is None or not (paid.payer and paid.payee) or paid.currency.upper() != agreed.currency:
        return ""
    if not any(name in agreed.text for name in (paid.payer, paid.payee) if name not in facts.own):
        return ""
    gap = paid.amount - agreed.amount
    said = (f"流水里 {paid.payer} 付给 {paid.payee} 合计 {paid.currency} {paid.amount:,.2f}（{paid.count} 笔），"
            f"合同 {agreed.number} 约定价款 {agreed.currency} {agreed.amount:,.2f}：")
    return said + ("**金额一致**。" if not gap else f"**金额不一致**，流水比约定{'多' if gap > 0 else '少'} {paid.currency} {abs(gap):,.2f}。")
