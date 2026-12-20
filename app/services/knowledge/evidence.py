"""Verify actual model-facing WeKnora tool replies against this edition, never filenames or query echoes."""
from html import unescape
import json
import re

from . import amount_binding
from .amount_binding import CODE
from .materials import read_original, reread

UUID = r"[0-9a-f]{8}-(?:[0-9a-f]{4}-){3}[0-9a-f]{12}"
TECH = re.compile(r"(?i)[（(]?\s*(?:(?:knowledge(?:_base)?[_ ]?id|chunk[_ ]?id|(?:知识(?:库)?|分块|文档)\s*ID)"
                  r"\s*[:=：]\s*)?[\x60]?" + UUID + r"[\x60]?\s*[)）]?")
QUOTED_FILE = re.compile(r'[《「『“"\x60〈]([^》」』”"\x60〉\n\r]{1,180}\.(?:docx|xlsx|md|txt|pdf|csv|png|jpe?g))[》」』”"\x60〉]', re.I)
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
    return {fact.value for fact in amount_binding.facts(text) if fact.currency == "CNY"}


def unsupported_amount(text, source, question=""):
    """A matching number elsewhere cannot supply the owner, currency or relationship."""
    question = QUOTED_FILE.sub(" ", question)
    claims = amount_binding.claims(QUOTED_FILE.sub(" ", text), question)
    return bool(claims) and not amount_binding.supported(claims, set(amount_binding.facts(source)), question)


def misattributed_amount(text, sources, question=""):
    """A named assertion must also hold in its own original, not just the union."""
    if not QUOTED_FILE.search(text):
        return False
    sources = list(sources)
    for row in re.split(r"[。；;！？!?\r\n]", text):
        parts = QUOTED_FILE.split(row)
        if len(parts) == 1:
            continue
        # One file may precede or follow the assertion. With several files in
        # one sentence, each leading citation starts its own scope.
        if len(parts) == 3:
            parts[2] = parts[0] + " " + parts[2]
        elif amount_binding.claims(parts[0], question):
            return True
        for name, body in zip(parts[1::2], parts[2::2]):
            claims = amount_binding.claims(body, question)
            if not claims:
                continue
            matched = [facts for title, facts in sources if title.casefold() == name.casefold()]
            if len(matched) != 1 or not amount_binding.supported(claims, matched[0], question):
                return True
    return False


def _verified_amounts(folder, pairs, cited, question, claims, answer):
    # A model-facing chunk can omit a competing value, or even lose a physical row
    # boundary. Require the fact in the reply AND in the same original section.
    retrieved, physical, common = {}, set(), []
    for doc, chunk in pairs:
        part = chunk.get("knowledge_id", doc["id"])
        retrieved.setdefault(part, set()).update(amount_binding.facts(chunk["content"]))
    for doc in {d["id"]: d for d, _ in pairs}.values():
        spans = []
        blocks = reread(folder, doc, spans=spans)
        local = set()
        for part, locations in zip(doc.get("parts") or [doc], spans, strict=True):
            facts = {fact for i, start, end in locations
                     for fact in amount_binding.facts(blocks[i]["text"][start:end])}
            physical.update(facts)
            local.update(facts.intersection(retrieved.get(part["id"], ())))
        if not cited or doc["id"] in cited:
            common.append((doc["name"], local))
    if misattributed_amount(answer, common, question):
        return False
    matched = set().union(*(facts for _, facts in common))
    return all(amount_binding.supported(claims, facts, question)
               for facts in (matched, physical, set().union(*retrieved.values())))


def attributed_statements(text):
    """A subject can continue after a comma, but never across a record or a new subject."""
    text = QUOTED_FILE.sub(" ", text)
    for row in re.findall(r"[^。；;！？!?\r\n]+[。！？!?]?", text.replace("**", "")):
        if row.endswith(("?", "？")) or re.search(r"[吗么呢][了吧]?[。\s”」]*$", row):
            continue
        owners = frozenset()
        for clause in re.split(r"[，,]|但是|然而|实际上", row.rstrip("。!！")):
            owners = amount_binding.subjects(clause) or owners
            yield clause, owners


def statements(text):
    for clause, _ in attributed_statements(text):
        yield clause


def _arrivals(text):
    for clause, owners in attributed_statements(text):
        for hit in re.finditer(r"已(?:经|成功)?到账|实际到账(?:金额)?(?:为|是)[ ¥￥]*[0-9]", clause):
            if not re.search(r"无法|不能|尚未|不代表|未能|是否|未确认|不等于|不确定|不表示|能否|未收到|不足以|不证明|待核",
                             clause[max(0, hit.start()-18):hit.start()]):
                yield owners


def asserts_paid(text):
    return any(True for _ in _arrivals(text))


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
    bare = "|".join(re.escape(name) for name in sorted(owners, key=len, reverse=True))
    pattern = QUOTED_FILE.pattern + r"|(?<![\w.-])(?:" + bare + r")(?![\w-]|\.[\w.])"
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
    original_question = question
    question = QUOTED_FILE.sub(" ", question)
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
    answer, cited = document_mentions(documents, answer, set(refs), unverified=unknown)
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
    if arrivals := list(_arrivals(answer)):
        asked = amount_binding.subjects(question)
        found = [owners for _, c in pairs for owners in _arrivals(c["content"])]
        if not found or any(target and not any(amount_binding.same_subject(target, ref) for ref in found)
                            for target in (owners or asked for owners in arrivals)):
            return hold("payment_not_proven", "检索到的材料无法证明实际到账，请核对收款方银行回单。", refs)
    claims = amount_binding.claims(QUOTED_FILE.sub(" ", answer), question)
    if claims:
        _, requested = document_mentions(documents, original_question, set(refs), unverified=unknown)
        if (unknown or (requested and not cited.issubset(requested))
                or not _verified_amounts(folder, pairs, cited or requested, question, claims, answer)):
            return hold("amount_from_other_source", "编号、金额、币种或款项用途无法在同一条原文中核实，请核对来源。", refs)
    reason = ("unverified_identifier" if unsupported else "no_text" if not answer else
              "file_number_mismatch" if cross_document_heading(answer, pairs) else None)
    if reason:
        return hold(reason, "回答中的编号、金额或出处未能通过原文核对，暂时无法确认。请查看下方材料。", refs)
    return answer, refs, False


def source_positions(pairs, question):
    """Point to a unique full identifier in both a retrieved part and the frozen physical text.

    A position is only a navigation aid, never evidence of a payment or an identity.
    Return code-point offsets, not fragments of the user's question.
    """
    wanted = amount_binding.subjects(QUOTED_FILE.sub(" ", question))
    if len(wanted) != 1:
        return {}
    target = next(iter(wanted))
    found = {}
    for doc, chunk in pairs:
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
