"""Verify actual model-facing WeKnora tool replies against this edition, never filenames or query echoes."""
from decimal import Decimal
from html import unescape
import unicodedata
import json
import re

from .materials import read_original

CODE = re.compile(r"(?<![A-Za-z0-9_-])[A-Za-z]{2,}(?:-[A-Za-z0-9]+)*-\d{2,}(?![A-Za-z0-9_-])")
UUID = r"[0-9a-f]{8}-(?:[0-9a-f]{4}-){3}[0-9a-f]{12}"
TECH = re.compile(r"(?i)[（(]?\s*(?:(?:knowledge(?:_base)?[_ ]?id|chunk[_ ]?id|(?:知识(?:库)?|分块|文档)\s*ID)"
                  r"\s*[:=：]\s*)?[\x60]?" + UUID + r"[\x60]?\s*[)）]?")
CHUNK = re.compile(r"<chunk\s+([^>]{1,2048})>(.*?)</chunk>", re.S)
ATTR = re.compile(r'\b([a-z_]+)="([^"]+)"')


def raw_text(serialized):
    content = json.loads(serialized)
    if isinstance(content, list):
        return "\n".join(x["text"] for x in content if isinstance(x, dict)
                         and x.get("type") == "text" and isinstance(x.get("text"), str))
    return content if isinstance(content, str) else ""


def matched_chunks(documents, evidence):
    """The two pinned read tools return chunk attributes + content, not just a document title."""
    known = {c["id"]: (d, c) for d in documents for c in d["chunks"]}
    seen = {}
    for item in evidence:
        text = raw_text(item)
        for attrs, body in CHUNK.findall(text):
            ids = dict(ATTR.findall(attrs))
            pair = known.get(ids.get("chunk_id"))
            if not pair:
                continue
            doc, chunk = pair
            did = chunk.get("knowledge_id", doc["id"])
            if ids.get("knowledge_id", did) != did:
                continue
            if ids.get("chunk_index") != str(chunk["chunk_index"]):
                continue
            expected = chunk["content"].strip()
            content = re.search(r"<content>(.*?)</content>", body, re.S)
            if content and expected and expected in (content[1].strip(), unescape(content[1].strip())):
                seen[chunk["id"]] = (doc, chunk)
    return list(seen.values())


def amounts_in_yuan(text):
    """Recognize explicit yuan amounts in this short-text trial. Never infer a missing amount."""
    values = set()
    plain = unicodedata.normalize("NFKC", text.replace("**", ""))
    for item in re.finditer(r"(?<![0-9.\-])([+-]?(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?)(?!\d|[.,]\d)", plain):
        before, after = plain[max(0, item.start()-16):item.start()], plain[item.end():item.end()+12]
        money = re.search(r"(人民币|¥|CNY|RMB|金额)[\s:为是约合计共]*$", before, flags=re.I)
        suffix = re.match(r"\s*(万?元|人民币|CNY|RMB)", after, flags=re.I)
        if money or suffix:
            scale = Decimal(10000 if re.match(r"\s*万", after) else 1)
            values.add(Decimal(item[1].replace(",", "")) * scale)
    return values


def statements(text):
    """Preserve sentence boundaries until after distinguishing questions from assertions."""
    for row in re.findall(r"[^。！？!?\r\n]+[。！？!?]?", text.replace("**", "")):
        if row.endswith(("?", "？")) or re.search(r"[吗么呢][了吧]?[。\s”」]*$", row):
            continue
        yield from re.split(r"[，,；;]|但是|然而|实际上", row.rstrip("。!！"))


def asserts_paid(text):
    for clause in statements(text):
        for hit in re.finditer(r"已(?:经|成功)?到账|实际到账(?:金额)?(?:为|是)[ ¥￥]*[0-9]", clause):
            if not re.search(r"无法|不能|尚未|不代表|未能|是否|未确认|不等于|不确定|不表示|能否|未收到|不足以|不证明|待核",
                             clause[max(0, hit.start()-18):hit.start()]):
                return True
    return False


def cross_document_heading(answer, pairs):
    """Check explicit file-number attributions. Do not treat co-retrieval as proof of ownership."""
    for title, tail in re.findall(r"《([^》\r\n]+)》([^\r\n。；，]{0,84})", answer):
        label = re.match(r"\s*(?:[（(]([^()（）\r\n]*)[）)]|(?:的)?\s*((?:文件|材料|登记|受理|原订单)?(?:编号|文号|号)[^。；，\n]*))", tail)
        if not label:
            continue
        codes = CODE.findall(label[1] or label[2] or "")
        if not codes:
            continue
        named = [(d, c) for d, c in pairs if title in (d["name"], d.get("engine_name"))]
        if len({d["id"] for d, _ in named}) != 1 or any(
                not any(token in CODE.findall(c["content"]) for d, c in named) for token in codes):
            return True
    return False


def document_mentions(documents, answer, allowed, *, unverified=None):
    """Replace complete engine labels once; ambiguous aliases are never unique citations."""
    owners = {}
    for doc in documents:
        labels = {doc["name"], doc.get("engine_name")}
        labels.update(p.get("engine_name") for p in doc.get("parts", []))
        for name in labels:
            if name:
                owners.setdefault(name.casefold(), {})[doc["id"]] = doc["name"]
    cited = set()
    if not owners:
        return answer, cited

    def display(match):
        quoted = match[1] is not None
        label = match[1] if quoted else match[0]
        labels = owners.get(label.casefold(), {})
        if len(labels) == 1:
            ident, name = next(iter(labels.items()))
            if ident in allowed:
                cited.add(ident)
                return match[0][0] + name + match[0][-1] if quoted else name
        if quoted and unverified is not None:
            unverified.append(True)
        return match[0]

    # Match a delimited file as a whole, including an unregistered name. A filename
    # suffix inside another name never turns a retrieval into a formal citation.
    quoted = r'[《「『“"\x60〈]([^》」』”"\x60〉\n\r]{1,180}\.(?:docx|xlsx|md|txt|pdf|csv|png|jpe?g))[》」』”"\x60〉]'
    bare = "|".join(re.escape(name) for name in sorted(owners, key=len, reverse=True))
    pattern = quoted + r"|(?<![\w.-])(?:" + bare + r")(?![\w-]|\.[\w.])"
    return re.sub(pattern, display, answer, flags=re.I), cited


def identifier_spellings(documents, wanted):
    """Only restore the spelling of a queried identifier that is unique across this snapshot."""
    variants = {value: set() for value in wanted}
    for doc in documents:
        for row in doc.get("locations") or doc["chunks"]:
            for value in CODE.findall(row.get("text", row.get("content", ""))):
                if value.casefold() in variants:
                    variants[value.casefold()].add(value)
    return variants


def verified_answer(folder, documents, proof, question, answer, *, diagnostics=None):
    def hold(reason, message, refs):
        if diagnostics is not None:
            diagnostics["guard_reason"] = reason
        return message, refs, True
    pairs = matched_chunks(documents, proof)
    for key in {doc["id"]: doc for doc, _ in pairs}.values():
        read_original(folder, key)
    available = {value.casefold() for _, c in pairs for value in CODE.findall(c["content"])}
    missing = [value for value in sorted(set(CODE.findall(question))) if value.casefold() not in available]
    refs = list(dict.fromkeys(d["id"] for d, c in pairs))
    if missing:
        return hold("identifier_not_in_retrieved_chunks", "本次检索到的原文中未找到完整编号 " + "、".join(missing)
                    + "。现有材料无法确认对应事实，请核对编号或补充原文。", [])
    if not pairs:
        return hold("no_source", "本次没有取得可回查的原文分块，无法确认。请换个词或补充原文。", [])
    if any(d.get("scans") for d, _ in pairs):
        return hold("scan_requires_original", "本次检索涉及图像识别稿。请打开下方原件逐页核实，识别文字不作为办理依据。", refs)
    if re.search(r"<(?:tool_call|function|parameter)\b|mcp__fundstrace__|<\|im_start\|>", answer):
        return hold("tool_markup", "这次没有形成可核对的答复。请直接查阅已检索到的原文，或切换本机模型后重试。", refs)
    answer = TECH.sub("", answer).strip()
    unknown = []
    answer, _ = document_mentions(documents, answer, set(refs), unverified=unknown)
    if unknown:
        return hold("unknown_filename", "答复中的文件名与本次查阅到的原件不能唯一对应，请直接核对下方原文。", refs)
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
    unsupported = {v for v in CODE.findall(answer) if v.casefold() not in available}
    values = {v for _, c in pairs for v in amounts_in_yuan(c["content"])}
    if asserts_paid(answer) and not any(asserts_paid(c["content"]) for _, c in pairs):
        return hold("payment_not_proven", "检索到的材料无法证明实际到账，请核对收款方银行回单。", refs)
    if len(asked) == 1 and amounts_in_yuan(answer):
        relevant = {d["id"] for d,c in pairs if asked & {v.casefold() for v in CODE.findall(c["content"])}}
        local_values = {v for d,c in pairs if d["id"] in relevant for v in amounts_in_yuan(c["content"])}
        if not amounts_in_yuan(answer).issubset(local_values):
            return hold("amount_from_other_source", "金额与所问编号未能在同一份原文中核实，请核对来源。", refs)
    reason = ("unverified_identifier" if unsupported else "no_text" if not answer else
              "file_number_mismatch" if cross_document_heading(answer, pairs) else
              "unsupported_yuan" if not amounts_in_yuan(answer).issubset(values) else None)
    if reason:
        return hold(reason, "回答中的编号、金额或出处未能通过原文核对，暂时无法确认。请查看下方材料。", refs)
    return answer, refs, False


def source_positions(pairs, question):
    """Point to a unique full identifier in both a retrieved part and the frozen physical text.

    A position is only a navigation aid, never evidence of a payment or an identity.
    Return code-point offsets, not fragments of the user's question.
    """
    wanted = {value.casefold() for value in CODE.findall(question)}
    if len(wanted) != 1:
        return {}
    found = {}
    for doc, chunk in pairs:
        if doc["id"] in found or not wanted.intersection(code.casefold() for code in CODE.findall(chunk["content"])):
            continue
        positions = [(i, m.start(), m.end()) for i, row in enumerate(doc.get("locations", []))
                     for m in CODE.finditer(row["text"]) if m[0].casefold() in wanted]
        if len(positions) != 1:
            continue
        part = next((p for p in doc.get("parts", []) if p["id"] == chunk.get("knowledge_id")), None)
        if doc.get("parts") and (not part or positions[0][0] not in part["positions"]):
            continue
        found[doc["id"]] = positions[0]
    return found


def reference_links(documents, answer):
    """A name in prose cannot identify one of multiple same-named attachments."""
    seen, citations = [], []
    names = [d["name"].casefold() for d in documents]
    _, mentions = document_mentions(documents,answer["text"],set(answer["ids"]))
    for ordinal, doc in enumerate(documents):
        if doc["id"] not in answer["ids"]:
            continue
        name = doc["name"]
        shared = names.count(name.casefold()) > 1
        label = f"{name} · 第 {ordinal + 1} 份" if shared else name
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
