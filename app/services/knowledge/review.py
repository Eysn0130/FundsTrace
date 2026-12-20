"""Keep generated hypotheses apart from source evidence. No write to upstream Wiki pages."""
import hashlib
import json
import re

from .amount_binding import facts, same_subject, subjects
from .evidence import (CODE, QUOTED_FILE, asserts_paid, attributed_statements, check_citations,
                       misattributed_amount, statements, unsupported_amount)
from .materials import reread
from .wiki_links import rewrite

# A narrow review signal for observed errors, not a classifier for legal or financial facts.
TERMS = ("法律效力", "法律责任", "必须", "须前往", "犯罪", "违法",
         "唯一标识", "一律", "均需", "均须", "不得", "强制")


# A hand-off or signature at a room does not establish where an item is
# kept. Compare affirmative storage predicates and any explicit location.
_CUSTODY = re.compile(r"(存放|保管|寄存|封存)(?:(?:在|于|地点[为是:：])\s*(.+))?")
_QUALIFIED = re.compile(r"未|没有|并非|不(?:再|能|会|得|确定|$)|无法|是否|计划|拟|将要|尚无|待核")


def custody_claims(text):
    claims = set()
    for part in statements(text):
        for m in _CUSTODY.finditer(part):
            if _QUALIFIED.search(part[:m.start()]):
                continue
            claims.add(m[1])
            if m[2]:
                claims.add((m[1], m[2].strip()))
    return claims


_RESULT = re.compile(
    r"(?P<approval>获(?:得)?批(?:准)?|已(?:经)?(?:予以|被|正式)?批准|审批(?:已)?通过|(?:已)?通过审批|批准通过)"
    r"|(?P<refund>已(?:经|成功|完成)?退款|退款(?:已)?(?:完成|成功))"
    r"|(?P<payment>已(?:经|成功|完成)?支付|支付(?:已)?(?:完成|成功))"
    r"|(?P<fee>已(?:经|完成)?缴费|完成缴费|缴费(?:已)?(?:完成|成功))"
    r"|(?P<arrival>已(?:经|成功)?到账|到账(?:已)?(?:完成|成功))")
_UNCERTAIN = re.compile(r"无法|不能|是否|能否|不(?:能|代表|证明|等于|表示|足以|确定)|未(?:能|知|确认|核实|证明)|待核|难以|假如|如果|拟|计划")
_DENIED = re.compile(r"未|并非|否认|尚无|没有|并无|不是|不予|不曾|无证据|不$")


def results(text):
    for clause, codes in attributed_statements(text):
        for match in _RESULT.finditer(clause):
            before = clause[max(0,match.start()-30):match.start()]
            after = clause[match.end():match.end()+12]
            if _UNCERTAIN.search(before) or re.match(r"(?:的说法|与否)?(?:尚未确认|仍待核实|待核|未证实|不详|存疑)",after):
                continue
            yield match.lastgroup, not bool(_DENIED.search(before)), match[0], codes


def unsupported_result(text, evidence, question=""):
    stated=list(results(text))
    if not stated:
        return ""
    found=list(results(evidence))
    for kind,positive,phrase,codes in stated:
        # A positive for another identifier cannot establish this one. If multiple
        # alternatives conflict without an identifier, retain the excerpt for review.
        target = codes or subjects(QUOTED_FILE.sub(" ", question))
        related = [polarity for name, polarity, _, refs in found
                   if kind == name and (not target or same_subject(target, refs))]
        if not related or set(related)!={positive}:
            return phrase
    return ""


def risk(text, evidence, question=""):
    if unsupported_result(text, evidence, question):
        return "result"
    if any(term in text and term not in evidence for term in TERMS):
        return "qualification"
    if _CUSTODY.search(text) and custody_claims(text) - custody_claims(evidence):
        return "custody"
    if asserts_paid(text) and not asserts_paid(evidence):
        return "payment"
    if unsupported_amount(text, evidence, question):
        return "amount"
    if set(CODE.findall(text)) - set(CODE.findall(evidence)):
        return "identifier"
    return None


def risk_text(reason, text, evidence):
    if reason == "result":
        return unsupported_result(text,evidence)
    if reason == "qualification":
        return next((term for term in TERMS if term in text and term not in evidence), "")
    if reason == "identifier":
        return next((code for code in CODE.findall(text) if code not in CODE.findall(evidence)), "")
    if reason == "custody":
        return next((match[1] for match in _CUSTODY.finditer(text) if match[1] not in custody_claims(evidence)),
                    next((match[1] for match in _CUSTODY.finditer(text)), ""))
    if reason == "payment":
        return "到账"
    return ""


def ungrounded_claim(text, evidence, question=""):
    return risk(text, evidence, question) is not None


def decision_key(page, sources):
    # A different source scope or a regenerated page always needs a fresh review.
    identity = [page.get(k) for k in ("id", "version", "content", "source_refs", "chunk_refs")]
    return hashlib.sha256(json.dumps([identity, sources], sort_keys=True).encode()).hexdigest()


def folded_slug(slug):
    # WeKnora v0.9.1 normalizes outbound slugs when parsing links, but it
    # can store the target itself with capital letters. Never fold titles,
    # original values, punctuation, zeroes or Unicode identifiers.
    return re.sub("[A-Z]", lambda m: m[0].lower(), slug)


def link_view(view, *, allow_helper=True):
    """Resolve only unique, engine-parsed case variants inside this snapshot.

    The official graph can already contain a same-source edge between the
    two pages. Deduplicate by direction and leave the native snapshot intact.
    """
    rows = {p["slug"]:dict(p) for p in view["pages"]}
    aliases = {}
    for key in rows:
        lower = folded_slug(key)
        aliases[lower] = key if lower not in aliases else None
    graph = view.get("graph") or {"nodes": [], "edges": []}
    nodes = {p["slug"] for p in graph["nodes"]}
    edges = list(graph["edges"])
    present = {(e["source"],e["target"]) for e in edges}
    resolved = 0
    for source, page in rows.items():
        corrected = {link:aliases[link] for link in page.get("out_links") or []
                     if link not in rows and aliases.get(link) and aliases[link] != source}
        if not corrected:
            continue
        def canonical(match):
            key, separator, label = match[1].replace("\\|","|").partition("|")
            target = corrected.get(folded_slug(key.strip()))
            return "[[" + target + separator + label + "]]" if target else match[0]
        page["content"] = rewrite(page["content"], canonical, allow_helper=allow_helper)
        page["out_links"] = list(dict.fromkeys(corrected.get(k,k) for k in page["out_links"]))
        for target in corrected.values():
            incoming = rows[target].get("in_links") or []
            rows[target]["in_links"] = list(dict.fromkeys([*incoming,source]))
            resolved += 1
            if source in nodes and target in nodes and (source,target) not in present:
                present.add((source,target))
                edges.append({"source":source,"target":target,"resolved_by":"ascii_case"})
    return {**view, "pages":list(rows.values()), "graph":{**graph, "edges":edges},
            "resolved_links":resolved}


def project(view, folder, *, allow_helper=True):
    """Return a reader/export projection, never overwrite the raw semantic fingerprint."""
    check_citations(view)
    view = link_view(view, allow_helper=allow_helper)
    docs, visible, decisions = {}, [], {}
    for d in view["documents"]:
        # Regenerate exact offsets from the hash-verified carrier also for old snapshots.
        spans = []
        blocks = reread(folder, d, with_cells=True, spans=spans)
        visible.append({**d, "locations": blocks})
        for number, part in enumerate(d.get("parts") or [d], 1):
            docs[part["id"]] = (d, spans[number-1], number)

    by_id = {d["id"]:d for d in visible}

    def anchors(p):
        result = {}
        for key in dict.fromkeys(r.partition("|")[0] for r in p.get("source_refs") or []):
            doc, spans, _ = docs[key]
            result.setdefault(doc["id"], set()).update(spans)
        return {key: sorted(spans) for key,spans in result.items()}

    def cited(p):
        result = []
        for doc_id, spans in anchors(p).items():
            doc = by_id[doc_id]
            blocks = []
            for i, start, end in spans:
                row = doc["locations"][i]
                if start == 0 and end == len(row["text"]):
                    blocks.append(row)
                else:
                    blocks.append({"where":f"{row['where']} · 第 {start+1} 至 {end} 字",
                                   "text":row["text"][start:end]})
            result.append((doc["name"],blocks))
        return result

    def body(items):
        # A "本次登记" reference may not bridge physical blocks or originals.
        return "\n\n".join(b["text"] for name, blocks in items for b in blocks)

    def named_facts(items):
        for name, blocks in items:
            yield name, {fact for block in blocks for fact in facts(block["text"])}

    # An assertion in a generated title or slug can reappear in the graph,
    # other pages' link labels, the index and Markdown aliases.
    labels = {}
    neutral = {}
    notes = set(view.get("note_ids", []))
    for p in view["pages"]:
        if p.get("id") in notes:
            if p["page_type"] != "synthesis" or p.get("source_refs") or p.get("chunk_refs"):
                raise ValueError("Notes cannot masquerade as evidence")
            continue
        sources = cited(p)
        original = body(sources)
        # WeKnora normalizes machine slugs to lower case. The visible title
        # still has to match source case for case-sensitive identifiers.
        if (ungrounded_claim(p["title"], original) or ungrounded_claim(p["slug"].upper(), original.upper())
                or misattributed_amount(p["title"], named_facts(sources))):
            code = hashlib.sha256(p["slug"].encode()).hexdigest()[:10]
            title, key = "待核条目 " + code, "review/" + code
            neutral[p["slug"]] = key
            labels[p["slug"]] = labels[p["title"]] = (key, title)

    def link(match):
        key = match[1].split("|")[0]
        if key not in labels:
            return match[0]
        return "[[%s|%s]]" % labels[key]

    def manual_link(match):
        key, _, alias = match[1].partition("|")
        if key not in labels:
            return match[0]
        dest, safe_title = labels[key]
        if not alias or alias in labels or ungrounded_claim(alias, ""):
            alias = safe_title
        return "[[" + dest + "|" + alias + "]]"

    def replace_keys(row):
        result = dict(row)
        if row["slug"] in neutral:
            result["slug"], result["title"] = labels[row["slug"]]
            result["masked"] = True
        for field in ("in_links", "out_links"):
            if row.get(field):
                result[field] = [neutral.get(x, x) for x in row[field]]
        return result

    pages = []
    safe = [replace_keys(p) for p in view["pages"]]
    by_slug = {p["slug"]: p for p in safe}
    safe_by_id = {p.get("id"): p for p in safe}
    for p in safe:
        sources = cited(p)
        if p.get("id") in notes:
            pages.append({**p, "manual": True, "content": rewrite(p["content"], manual_link, allow_helper=allow_helper)})
            continue
        if not sources or p["page_type"] in ("index", "overview"):
            # WeKnora's index can repeat summaries from other pages. Navigation
            # here must not re-introduce text that the source projection withheld.
            targets = [x for x in safe if x["slug"] != p["slug"] and
                       (p["page_type"] in ("index", "overview") or x["slug"] in (p.get("out_links") or []))]
            links = [f"- [[{x['slug']}|{x['title']}]]" for x in sorted(targets, key=lambda x: x["title"])]
            pages.append({**p, "content": "\n".join(links), "summary": "", "navigation": True})
            continue
        excerpt = "\n\n".join(f"## {name}　{block['where']}\n\n{block['text']}"
                              for name, blocks in sources for block in blocks)
        origin = body(sources)
        plain = rewrite(p["content"], lambda m: m[1].split("|")[-1], allow_helper=allow_helper)
        spans = anchors(p)
        where = {key:sorted({i for i, _, _ in entries}) for key,entries in spans.items()}
        slices = {key:entries for key, entries in spans.items() if any(
            start or end != len(by_id[key]["locations"][i]["text"]) for i,start,end in entries)}
        p = {**p, "source_refs": list(where), "anchors": where, "slices":slices}
        if p["page_type"] == "summary" and len(sources) == 1:
            doc, _, number = docs[safe_by_id[p.get("id")]["source_refs"][0].partition("|")[0]]
            if len(doc.get("parts", [])) > 1:
                p["part"] = number
        ocr = any(by_id[key].get("scans") for key in where)
        reason = ("scan" if ocr else "title" if p.get("masked") else risk(plain, origin))
        if not reason and misattributed_amount(plain, named_facts(sources)):
            reason = "amount"
        if reason:
            links = [f"[[{key}|{by_slug[key]['title']}]]" for key in dict.fromkeys(p.get("out_links") or [])
                     if key in by_slug]
            if links:
                excerpt += "\n\n## 相关条目\n\n" + "　".join(links)
            token = decision_key(safe_by_id[p.get("id")], sources)
            if p.get("id"):
                decisions[p["id"]] = token
            resolved = bool(p.get("id") and view.get("resolutions", {}).get(p["id"]) == token)
            pages.append({**p, "content": excerpt, "draft": p["content"], "summary": "", "risk": reason, "riskText":risk_text(reason,plain,origin),
                          "pending": not resolved, "excerpt": True, "reviewed": resolved})
        else:
            pages.append({**p, "content": rewrite(p["content"], link, allow_helper=allow_helper)})
    graph = view.get("graph", {"nodes": [], "edges": []})
    if neutral:
        nodes = [replace_keys(n) for n in graph["nodes"]]
        edges = [{**e, **{k: neutral.get(e[k], e[k]) for k in ("source", "target")}} for e in graph["edges"]]
        graph = {**graph, "nodes": nodes, "edges": edges}
    for page in pages:
        if page.get("navigation"):
            page["source_refs"] = list(anchors(page))
    return {**view, "pages": pages, "graph": graph, "documents": visible, "source_projection": True, "_decision_keys": decisions}


def model_evidence(messages, pages):
    """Only original retrieval may supply evidence. A Wiki tool returns navigation, never raw draft claims."""
    names = {c["id"]: c["function"]["name"] for m in messages for c in m.get("tool_calls", []) if c.get("id")}
    sources = []
    count = 0
    for m in messages:
        if m.get("role") != "tool":
            continue
        count += 1
        name = names.get(m.get("tool_call_id"))
        raw = json.dumps(m.get("content"), ensure_ascii=False)
        if name in ("mcp__fundstrace__read_document", "mcp__fundstrace__search_knowledge"):
            sources.append(raw)
        else:
            index = [{"title": p["title"], "slug": p["slug"]} for p in pages
                     if not p.get("masked") and not p.get("manual") and (p["slug"] in raw or p["title"] in raw)] if name in (
                         "mcp__fundstrace__wiki_read_page", "mcp__fundstrace__wiki_search") else []
            m["content"] = json.dumps({"note": "仅作导航。回答事实前必须查阅原文。", "pages": index[:5]},
                                      ensure_ascii=False)
    return sources, count
