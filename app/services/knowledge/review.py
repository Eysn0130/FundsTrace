"""Keep generated hypotheses apart from source evidence. No write to upstream Wiki pages."""
from functools import cache
import hashlib
import json
import re

from . import same_line
from .amount_binding import claims
from .evidence import (CODE, FILE, Records, SourceNames, asserts_paid, check_citations, citation_risk, record_risk,
                       statements, unsupported_result)
from .materials import SourceUnavailable, current, left_unread, reread, without
from .person_names import Names, flowing, people
from .reversals import left_out
from .wiki_links import ANY_LINK, rewrite, without_broken

# A narrow review signal for observed errors, not a classifier for legal or financial facts.
TERMS = ("法律效力", "法律责任", "必须", "须前往", "犯罪", "违法",
         "唯一标识", "一律", "均需", "均须", "不得", "强制")


class StoredRevision(dict):
    """A revision loaded from an edition. New edits and restores are always fresh dicts."""


# A hand-off or signature at a room does not establish where an item is
# kept. Compare affirmative storage predicates and any explicit location.
_CUSTODY = re.compile(r"(存放|保管|寄存|封存)(?:(?:在|于|地点[为是:：])\s*(.+))?")
_QUALIFIED = re.compile(r"未|没有|并非|不(?:再|能|会|得|确定|$)|无法|是否|计划|拟|将要|尚无|待核")
_SOURCE_PREFIX = re.compile(r"(?:来源于?|出处|出自|来自|源自|摘自|引自|依据|根据|原文|引文|据)(?:为|是|见)?[\s：:*《（(]*$")
_SOURCE_SUFFIX = re.compile(r"[\s》*]*(?:中|内)?(?:记载|载明|显示|证明|指出|可知|[：:])")
_SOURCE_COLUMN = re.compile(r"来源|出处|原文|依据|凭证|引用|证据")
_OLD_LABEL = re.compile(r"待核条目 [0-9a-f]{10}")  # titles of held pages before they quoted their original
HIDDEN_MARK = "（原显示文字 "
LOST = "待补原件："  # begins the title of a page whose original is lost
_SUMMARY_LABEL = re.compile(r"(.+) · 摘要(?: \d+)?")


def plain_name(name):
    """A file name that can stand in a link."""
    return re.sub(r"[\[\]|]", " ", name)


def parts(match):
    """(target, bar, label) of a link. In a table the bar is written \\|."""
    target, bar, label = match[1].replace("\\|", "|").partition("|")
    return target, ("\\|" if "\\|" in match[1] else bar), label.strip()


def hidden_mark(target, label):
    """What stands for a label that cannot be shown: made of the label itself, so it can only ever mean this one."""
    return HIDDEN_MARK + hashlib.sha256(f"{target}\0{label}".encode()).hexdigest()[:10] + "）"


def table_link_columns(text):
    """Map Wiki link offsets in GFM tables to column headings, including tables without outer pipes.

    Only rewrite() decides which links are live. Its offsets stay relative to
    the intact Markdown, including code examples and original line endings.
    """
    columns = {}
    if "[[" not in text:
        return columns
    previous = headings = None
    for line in re.finditer(r"[^\r\n]*(?:\r\n?|\n|$)", text):
        row = line[0].lstrip(" \t>").strip()
        if not row:
            previous = headings = None
            continue
        if previous and ("|" in row or ":" in row) and "-" in row and re.fullmatch(r"[\t |:-]+", row):
            # A heading may itself contain an alias separator.
            for link in re.finditer(r"\[\[", previous[0]):
                columns[previous.start() + link.start()] = ""
            header = re.sub(r"\[\[([^\[\]]+)\]\]", lambda m: m[1].split("|")[-1], previous[0])
            headings = re.split(r"(?<!\\)\|", header.lstrip(" \t>").removeprefix("|"))
        elif headings and re.match(r"(?:#{1,6}|[-+*]|\d+[.)])\s", row):
            headings = None
        elif headings and "[[" in row:
            index = -1 if row.startswith("|") else 0
            for token in re.finditer(r"\\[\\|]|\[\[[^\[\]]+\]\]|\|", line[0]):
                if token[0] == "|":
                    index += 1
                elif token[0].startswith("[["):
                    columns[line.start() + token.start()] = headings[index] if index < len(headings) else ""
        previous = line
    return columns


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


def risk(text, evidence, question=""):
    text, question = FILE.sub(" ", text), FILE.sub(" ", question)
    if reason := record_risk(text, Records.read([evidence]), question):
        return reason
    return _language_risk(text, evidence)


def _language_risk(text, evidence):
    if any(term in text and term not in evidence for term in TERMS):
        return "qualification"
    if _CUSTODY.search(text) and custody_claims(text) - custody_claims(evidence):
        return "custody"
    if asserts_paid(text) and not asserts_paid(evidence):
        return "payment"
    if set(CODE.findall(text)) - set(CODE.findall(evidence)):
        return "identifier"
    return None


def risk_text(reason, text, evidence):
    if reason == "result":
        return unsupported_result(text, Records.read([evidence]).outcomes)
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


def page_base(page, view):
    """Bind user text to a specific native page, its source sections and originals."""
    refs = {r.partition("|")[0] for r in page.get("source_refs") or []}
    sources = [(doc["id"], doc["sha256"], part["id"], part.get("engine_sha256"), part.get("positions"))
               for doc in view["documents"]
               for part in doc.get("parts") or [doc] if part["id"] in refs]
    return decision_key(page, [page["slug"], page["title"], page["page_type"], sources])


def _edited_links(pages, graph, outgoing):
    """Replace only body links. A native summary association survives removal of a link."""
    by_slug = {p["slug"]: p for p in pages}
    edges = {(e["source"], e["target"]) for e in graph["edges"]}
    nodes = {n["slug"]: n for n in graph["nodes"]}
    removed, added = set(), []
    for source, targets in outgoing.items():
        page = by_slug[source]
        for slug in set(page.get("out_links") or []) - set(targets):
            dest = by_slug.get(slug)
            if not dest:
                continue
            dest["in_links"] = [k for k in dest.get("in_links") or [] if k != source]
            if page["page_type"] != "summary" or not set(page["source_refs"]).intersection(dest.get("source_refs") or []):
                removed.add((source, slug))
        page["out_links"] = targets
        for slug in targets:
            dest = by_slug[slug]
            dest["in_links"] = list(dict.fromkeys([*(dest.get("in_links") or []), source]))
            for key in (source, slug):
                nodes.setdefault(key, {"slug": key, "title": by_slug[key]["title"]})
            if (source, slug) not in edges:
                added.append({"source": source, "target": slug})
    kept = [e for e in graph["edges"] if (e["source"], e["target"]) not in removed]
    return {**graph, "nodes": list(nodes.values()), "edges": kept + added}


_FIGURES = r"[\d,，.．\s〇零一二两三四五六七八九十百千万亿壹贰叁肆伍陆柒捌玖拾佰仟元圆角分整￥¥$-]+$"


def source_title(passages, wanted, taken, names=()):
    """A title for an entry whose own cannot be shown: the sentence of its originals that is nearest to it.

    `passages` are (place, text). `names` are people whose names must not be cut."""
    def pairs(text):
        return {text[i:i + 2] for i in range(len(text) - 1)}

    def cut(line):
        if len(line) <= 28:
            return line
        # Never a part of a number or a name: a cut amount would be another amount.
        short = re.sub(_FIGURES, "", line[:28])
        beginnings = [name[:n] for name in names for n in range(1, len(name) + 1) if short.endswith(name[:n])]
        short = re.sub(r"[，,、：:\s]+$", "", short.removesuffix(max(beginnings, key=len, default="")))
        # What is left out must not turn the sentence around.
        return short + "…" if len(short) >= 6 and not re.search("[不未无否没非]|作废|取消|撤", line[len(short):]) else None

    found = []
    for place, text in passages:
        for sentence in re.split(r"[。；;\r\n\ue000]| \| ", text):
            line = re.sub(r"^(?:[A-Z]{1,3}\d+|第 \d+ 列)　", "", sentence.strip())
            line = re.sub(r"[\[\]|`*#<>\\~]", "", line).strip(" 　-_=")
            if re.search(r"[A-Za-z\u3400-\u9fff]{2}", line) and not (names and line.endswith(wanted)) and (short := cut(line)):
                found.append((wanted in line, "待核：" + short not in taken, len(pairs(wanted) & pairs(line)), short))
    place = re.sub(r"[\[\]|`*#<>\\~]", " ", passages[0][0]).strip() if passages else "原件未提供文字"
    line = max(found, key=lambda row: row[:3])[3] if found else place
    title, number = "待核：" + line, 2
    while title in taken:
        title = f"待核：{line}（{number}）"
        number += 1
    taken.add(title)
    return title


def project(view, folder, *, allow_helper=True, workspace=False):
    """Return a reader/export projection, never overwrite the raw semantic fingerprint."""
    # Agent and background lookup use the default, native-only projection. Never hand
    # out the private overlay map, even to the desk (it may contain obsolete links).
    view = dict(view)
    edits = view.pop("page_edits", {})
    if workspace:
        view["pages"] = [p for p in view["pages"] if p.get("status") == "published"]
        raw = {p["id"]: p for p in view["pages"]}
        visible_slugs = {p["slug"]: p["id"] for p in view["pages"]}
        if (len(raw) != len(view["pages"]) or len(visible_slugs) != len(raw)
                or not isinstance(edits, dict) or edits.keys() - raw.keys()):
            raise ValueError("无法确认修订所属的页面。")
        graph = view["graph"]
        view["graph"] = {**graph, "nodes": [n for n in graph["nodes"] if n["slug"] in visible_slugs],
                         "edges": [e for e in graph["edges"] if e["source"] in visible_slugs and e["target"] in visible_slugs]}
    check_citations(view)
    view = link_view(view, allow_helper=allow_helper)
    written = view.get("note_ids", [])
    for p in view["pages"]:
        if p.get("id") not in written:
            p.update({field: without_broken(p[field]) for field in ("content", "summary") if p.get(field)})
    docs, visible, decisions, missing = {}, [], {}, {}
    for d in view["documents"]:
        # Regenerate exact offsets from the hash-verified carrier also for old snapshots.
        spans = []
        try:
            blocks = reread(folder, d, with_cells=True, spans=spans)
        except SourceUnavailable:
            # Nobody can check this document now. It keeps its row, without any of its text, and the pages that
            # rest on it are withheld below. The stored edition stays as it is: with the original back, all of it returns.
            missing[d["id"]] = d["name"]
            visible.append({**d, "locations": [], "chunks": [], "unread": [], "unavailable": True})
            docs.update({part["id"]: (d, [], number) for number, part in enumerate(d.get("parts") or [d], 1)})
            continue
        visible.append({**d, "locations": blocks, "unread": left_unread(d)})
        for number, part in enumerate(d.get("parts") or [d], 1):
            docs[part["id"]] = (d, spans[number-1], number)

    withheld = {}
    for p in view["pages"]:
        if p.get("id") not in written and p["page_type"] not in ("index", "overview"):
            gone = [missing[key] for key in dict.fromkeys(docs[r.partition("|")[0]][0]["id"] for r in p.get("source_refs") or [])
                    if key in missing]
            if gone:
                withheld[p["slug"]] = gone
    by_id = {d["id"]:d for d in visible}
    names = SourceNames(visible)
    opened = {d["id"]: without(d["locations"], "hidden", "remark") for d in visible}  # what may prove a statement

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
                                   "text":row["text"][start:end],
                                   **({"aside":row["aside"]} if row.get("aside") else {})})
            result.append((doc["name"],blocks))
        return result

    def body(p):
        # A "本次登记" reference may not bridge physical blocks or originals.
        return "\n\n".join(opened[key][i]["text"][start:end] for key, spans in anchors(p).items() for i, start, end in spans
                             if not opened[key][i].get("aside"))

    def words(p):
        rows = [(by_id[key]["name"], opened[key][i]) for key, spans in anchors(p).items()
                for i in dict.fromkeys(i for i, _, _ in spans) if not opened[key][i].get("aside")]
        return [(f"{name} · {row['where']}", row["text"] if name.lower().endswith((".docx", ".xlsx", ".pptx")) else flowing([row["text"]], headings=True))
                for name, row in rows]

    def also(text, shown, keys):
        """What the same originals say against `text`, cited part or not, unless `shown` has it already."""
        found = []
        for key in keys:
            blocks = tuple((row["where"], row["text"]) for row in by_id[key]["locations"] if current(row))
            for record, where, sentence in left_out(text, blocks):
                if sentence.rstrip("。；;") not in shown:
                    source = "　".join(filter(None, (record, by_id[key]["name"], where)))
                    # The words of the original, never its markup: no live link, address, heading or list.
                    found.append(re.sub(r"([\\`*_\[\]<>#|~!=]|(?<=\])\(|(?<=:)/)", r"\\\1", f"{sentence}\n\n{source}"))
        if not found:
            return ""
        more = f"\n\n另有 {len(found) - 5} 处，请打开原件查看。" if found[5:] else ""
        return "\n\n## 同一份原件另有说明\n\n" + "\n\n".join(
            "> " + item.replace("\n\n", "\n>\n> ") for item in found[:5]) + more

    @cache
    def records(key, proof=False):
        doc, spans, _ = docs[key]
        blocks = opened[doc["id"]] if proof else by_id[doc["id"]]["locations"]
        return Records.read(blocks[i]["text"][start:end] for i, start, end in spans
                            if not (proof and blocks[i].get("aside")))

    def page_evidence(p):
        # Preserve the original engine part ids before replacing them with
        # document-level navigation anchors. Other parts can only veto a claim.
        return evidence_for(frozenset(r.partition("|")[0] for r in p.get("source_refs") or []),
                            frozenset(p.get("chunk_refs") or []))

    @cache
    def evidence_for(cited_parts, chunks):
        evidence, complete = {}, []
        for doc_id in {docs[key][0]["id"] for key in cited_parts}:
            doc = by_id[doc_id]
            for part in doc.get("parts") or [doc]:
                key = part["id"]
                physical = records(key)
                complete.append(physical)
                if key not in cited_parts:
                    continue
                physical = records(key, True)
                if chunks:
                    used = [c["content"] for c in doc["chunks"]
                            if c["id"] in chunks and c.get("knowledge_id", doc_id) == key]
                    if not used:
                        continue
                    physical = physical.common(Records.read(used))
                evidence[key] = physical
        return evidence, Records.combine(complete)

    known = Names({d["id"]: [row["text"] for row in d["locations"] if current(row)] for d in visible},
                  {d["id"] for d in visible if d["name"].lower().endswith((".docx", ".xlsx", ".pptx"))})
    called = {name for p in view["pages"] if p["page_type"] == "entity" and p.get("source_refs")
              if p["slug"] not in withheld for title in (p["title"], *(p.get("aliases") or [])) for name in people(title)}

    def name_risk(text, p):
        """A name in `text` that the originals of this page do not show to be complete, or None."""
        return known.risk(names.pattern.sub(" ", text), tuple(sorted(anchors(p))), called)

    @cache
    def lines(cited_parts, chunks):
        """Every line of the cited originals in order, with whether it may prove an amount: cited, current and read by the model."""
        found = []
        for doc_id in sorted({docs[key][0]["id"] for key in cited_parts}):
            doc, spans = by_id[doc_id], []
            for part in doc.get("parts") or [doc]:
                if part["id"] in cited_parts:
                    used = re.sub(r"\s+", "", "\n".join(c["content"] for c in doc["chunks"] if c["id"] in chunks
                                                         and c.get("knowledge_id", doc_id) == part["id"])) if chunks else None
                    if used != "":
                        spans += [(*span, used) for span in docs[part["id"]][1]]
            rows = []
            for i, block in enumerate(doc["locations"]):
                if not current(block):
                    continue
                proves, at = not block.get("aside") and not opened[doc_id][i].get("aside"), 0
                for line in block["text"].splitlines(keepends=True):
                    sure = proves and any(
                        i == place and start <= at and at + len(line.rstrip()) <= end and (used is None or re.sub(r"\s+", "", line) in used)
                        for place, start, end, used in spans)
                    rows.append((block["where"].rpartition(" · 第 ")[0], line, sure and not block.get("veiled")))
                    at += len(line)
            # A cell that could not be read may be the one that gives the unit.
            found += same_line.sources(doc["name"], rows, None if doc["unread"] else "\n".join(
                f"{b['where']}\n{b['text']}" for b in doc["locations"]))
        return found

    def page_risk(text, original, proof, p=None):
        selected, complete = proof
        plain = names.pattern.sub(" ", text)
        settle = p and (lambda part: same_line.unsettled(part, p["title"], lines(
            frozenset(r.partition("|")[0] for r in p.get("source_refs") or []), frozenset(p.get("chunk_refs") or []))))
        return (citation_risk(text, selected, names, settle=settle) or record_risk(plain, complete, settle=settle)
                or _language_risk(plain, original))

    # An assertion in a generated title or slug can reappear in the graph,
    # other pages' link labels, the index and Markdown aliases.
    labels = {}
    neutral = {}
    summary_labels = {}
    summary_names = set()
    notes = set(view.get("note_ids", []))
    taken = {p["title"] for p in view["pages"]}
    for p in view["pages"]:
        if p.get("id") in notes:
            if p["page_type"] != "synthesis" or p.get("source_refs") or p.get("chunk_refs"):
                raise ValueError("Notes cannot masquerade as evidence")
            continue
        if p["slug"] in withheld:
            # Its title and address came from the original that is gone, like its text.
            title = base = LOST + plain_name(withheld[p["slug"]][0])
            count = 1
            while title in taken:
                count += 1
                title = f"{base}（{count}）"
            taken.add(title)
            key = "review/" + hashlib.sha256(p["slug"].encode()).hexdigest()[:10]
            neutral[p["slug"]] = key
            labels[p["slug"]] = labels[p["title"]] = (key, title)
            continue
        sources = cited(p)
        original = body(p)
        # WeKnora normalizes machine slugs to lower case. The visible title
        # still has to match source case for case-sensitive identifiers.
        proof = page_evidence(p)
        slug = p["slug"]
        # Graph and link search also index aliases. Filter only the reader's
        # copy, preserving the original edition and manual note aliases.
        if p.get("aliases"):
            p["aliases"] = [alias for alias in p["aliases"] if not page_risk(alias, original, proof) and not name_risk(alias, p)]
        # A numbered ASCII route alone need not be a record number.
        unsafe = page_risk(p["title"], original, proof) or name_risk(p["title"], p)
        # Only an exact machine rendering of the verified title can rely
        # on its spelling. An independent slug may contain a different claim.
        if not unsafe and slug != folded_slug(p["title"]):
            unsafe = (_language_risk(slug.upper(), original.upper())
                      if slug.isascii() and not claims(slug, "") else page_risk(slug, original, proof))
        if unsafe:
            code = hashlib.sha256(p["slug"].encode()).hexdigest()[:10]
            title = source_title(words(p), next(iter(people(p["title"])), p["title"]), taken, called | known.listed)
            key = "review/" + code
            neutral[p["slug"]] = key
            labels[p["slug"]] = labels[p["title"]] = (key, title)
        if p["page_type"] == "summary":
            # Compute the same caption for every target before processing any
            # edits. The first document reference need not own the chosen chunk.
            p.pop("part", None)
            part_name = None
            selected, _ = proof
            if len(selected) == 1:
                doc, _, number = docs[next(iter(selected))]
                if len(doc.get("parts", [])) > 1:
                    p["part"] = number
                    part_name = doc["parts"][number-1]["engine_name"]
            if workspace and edits and len(sources) == 1 and slug not in neutral and not p.get("masked"):
                original_name = sources[0][0]
                name = original_name.replace("[", "［").replace("]", "］")
                summary_names.add(name)
                caption = name + " · 摘要" + (f" {p['part']}" if p.get("part") else "")
                summary_labels[slug] = caption, part_name or original_name

    held = {neutral[slug]: next(p["title"] for p in view["pages"] if p["slug"] == slug) for slug in withheld}

    def link(match):
        key, bar, alias = parts(match)
        if key not in labels:
            return match[0]
        dest, title = labels[key]
        if key in neutral and dest not in held and alias and "|" not in alias and in_original(match, alias):
            # 今收到[[林合]]成交来借款 is the original's own sentence. The title of the held page would stand in the middle of it.
            title = alias
        return f"[[{dest}{bar or '|'}{title}{marked(dest, alias)}]]"

    def in_original(match, alias):
        """Whether the label stands, with the words on both sides of it, in the originals of the page being written."""
        line = match.string[match.string.rfind("\n", 0, match.start()) + 1:match.start()], re.split(r"\n", match.string[match.end():], maxsplit=1)[0]
        before, after = (re.sub(r"\s", "", ANY_LINK.sub(lambda one: one[1].split("|")[-1], side)) for side in line)
        words = before[-4:] + re.sub(r"\s", "", alias) + after[:4]
        return len(words) > len(re.sub(r"\s", "", alias)) + 3 and words in re.sub(r"\s", "", origin)

    def marked(dest, alias):
        """A label of its own on a link to a withheld page may be an amount. It is not shown, but an edit gives it back."""
        return hidden_mark(dest, alias) if dest in held and alias and alias != held[dest] else ""

    def manual_link(match):
        key, bar, alias = parts(match)
        if key not in labels:
            return match[0]
        dest, safe_title = labels[key]
        if not alias or alias in labels or _OLD_LABEL.fullmatch(alias) or ungrounded_claim(alias, ""):
            alias = safe_title + marked(dest, alias)
        return "[[" + dest + (bar or "|") + alias + "]]"

    def replace_keys(row):
        result = dict(row)
        if row["slug"] in neutral:
            result["slug"], result["title"] = labels[row["slug"]]
            result["masked"] = True
        for field in ("in_links", "out_links"):
            if row.get(field):
                result[field] = [neutral.get(x, x) for x in row[field]]
        return result

    pages, outgoing = [], {}
    raw_titles = {p.get("id"): p["title"] for p in view["pages"]}
    safe = [replace_keys(p) for p in view["pages"]]
    by_slug = {p["slug"]: p for p in safe}
    safe_by_id = {p.get("id"): p for p in safe}

    def apply_revision(page, edit, proof, origin, *, excerpt_only):
        if not isinstance(edit, dict):
            raise ValueError("无法读取页面修订。")
        if (edit["base"] != page_base(raw[page["id"]], view)
                or type(edit["version"]) is not int or edit["version"] <= page["version"]):
            raise ValueError("提炼原稿或来源已变化。")
        if excerpt_only and not isinstance(edit, StoredRevision):
            raise ValueError("无法在待核页或摘录上应用修订。")
        page.update(version=edit["version"], updated_at=edit["updated_at"])
        if edit["content"] is None:
            return
        targets = {}
        columns = table_link_columns(edit["content"])
        mislabeled = False

        def label(match):
            nonlocal mislabeled
            key, _, alias = match[1].partition("|")
            # Check the stored destination before masking a newly unsafe title.
            if key not in visible_slugs or visible_slugs[key] == page["id"] or not alias or "|" in alias:
                raise ValueError("修订中的双链目标无效。")
            targets[key] = visible_slugs[key]
            # Its own title cannot be computed now. A stored revision was checked when it was saved, a new one is below.
            if key in withheld and (isinstance(edit, StoredRevision) or _SUMMARY_LABEL.fullmatch(alias)):
                return "相关页"
            if key in neutral and (alias == labels[key][1] or _OLD_LABEL.fullmatch(alias)):
                return "相关页"  # the title this reader itself gave to a held page
            # Only a verified menu caption is navigation. Explicit attributions
            # and all custom text still have to pass this page's own evidence.
            summary = summary_labels.get(key)
            if summary and alias == summary[0]:
                if (_SOURCE_COLUMN.search(columns.get(match.start(), ""))
                        or _SOURCE_PREFIX.search(match.string, 0, match.start())
                        or _SOURCE_SUFFIX.match(match.string, match.end())):
                    # A numbered summary names its own verified part, never
                    # every section that happens to share the filename.
                    return f"《{summary[1]}》"
                return "相关页"
            if (caption := _SUMMARY_LABEL.fullmatch(alias)) and caption[1] in summary_names:
                mislabeled = True
            return alias

        text = rewrite(edit["content"], label, allow_helper=allow_helper)
        if targets != edit["targets"]:
            raise ValueError("修订中的双链目标已改变。")
        if excerpt_only or mislabeled or page_risk(text, origin, proof, page):
            if not isinstance(edit, StoredRevision):
                raise ValueError("修订含原件未能证实的内容，请核对原文后再保存。")
            # A stricter reader can withhold the stored overlay without losing
            # its version or exposing its text, aliases or links to other pages.
            page["revision_held"] = True
            return
        content = edit["content"]
        if targets.keys() & neutral.keys():
            content = rewrite(content, manual_link, allow_helper=allow_helper)
        outgoing[page["slug"]] = [neutral.get(key, key) for key in targets]
        page.update(content=content, summary="", edited=True)

    for p in safe:
        if workspace:
            p.pop("editable", None)
            p.pop("edited", None)
            p.pop("revision_held", None)
        if p["slug"] in held:
            # Folders of the engine's Wiki are named after the page.
            p = {k: v for k, v in p.items() if k not in ("wiki_path", "category_path")}
            pages.append({**p, "content": "依据的原件已损坏或缺失，暂不显示。补回原件后恢复。", "summary": "", "aliases": [],
                          "source_refs": list(anchors(p)), "anchors": {}, "slices": {}, "risk": "source", "pending": True})
            continue
        sources = cited(p)
        if workspace and p["id"] in edits and (not sources or p["page_type"] in ("index", "overview")):
            raise ValueError("无法在笔记或导航页上应用修订。")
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
        origin = body(p)
        plain = rewrite(p["content"], lambda m: m[1].split("|")[-1], allow_helper=allow_helper)
        proof = page_evidence(p)
        spans = anchors(p)
        where = {key:sorted({i for i, _, _ in entries}) for key,entries in spans.items()}
        slices = {key:entries for key, entries in spans.items() if any(
            start or end != len(by_id[key]["locations"][i]["text"]) for i,start,end in entries)}
        generated = p  # with the part ids of the engine, before they become document ids
        p = {**p, "source_refs": list(where), "anchors": where, "slices":slices}
        ocr = any(by_id[key].get("scans") for key in where)
        unsure = name_risk(raw_titles[p.get("id")], p) if p.get("masked") and not ocr else None
        reason = "scan" if ocr else "name" if unsure else "title" if p.get("masked") else page_risk(plain, origin, proof, generated)
        if not reason and (unsure := name_risk(plain, p)):
            reason = "name"
        if reason and not ocr:
            # The excerpt alone would mislead just the same.
            excerpt += also(p["title"] + "\n" + plain, excerpt, where)
        if reason:
            links = [f"[[{key}|{by_slug[key]['title']}]]" for key in dict.fromkeys(p.get("out_links") or [])
                     if key in by_slug]
            if links:
                excerpt += "\n\n## 相关条目\n\n" + "　".join(links)
            token = decision_key(safe_by_id[p.get("id")], sources)
            if p.get("id"):
                decisions[p["id"]] = token
            resolved = bool(p.get("id") and view.get("resolutions", {}).get(p["id"]) == token)
            p.update(content=excerpt, draft=p["content"], summary="", risk=reason,
                     riskText=unsure or risk_text(reason, plain, origin), pending=not resolved, excerpt=True, reviewed=resolved)
        else:
            p["content"] = rewrite(p["content"], link, allow_helper=allow_helper)
            if p.get("summary") and (page_risk(p["summary"], origin, proof, generated) or name_risk(p["summary"], p)):
                p["summary"] = ""
            if workspace:
                p["editable"] = True
        if workspace and p["id"] in edits:
            apply_revision(p, edits[p["id"]], proof, origin, excerpt_only=bool(reason))
        if not reason:
            # The name of another page is no statement of this one.
            text = rewrite(p["content"], lambda m: "" if re.search(r"\.\w|摘要", m[1]) else m[1].split("|")[-1], allow_helper=allow_helper)
            if told := also(p["title"] + "\n" + text, text, where):
                # A page that says "已付清" of money its original calls returned. The user edits `body` alone.
                p.update(body=p["content"], content=p["content"] + told, summary="")
        pages.append(p)
    graph = view.get("graph", {"nodes": [], "edges": []})
    if neutral:
        nodes = [replace_keys(n) for n in graph["nodes"]]
        edges = [{**e, **{k: neutral.get(e[k], e[k]) for k in ("source", "target")}} for e in graph["edges"]]
        graph = {**graph, "nodes": nodes, "edges": edges}
    for page in pages:
        if page.get("navigation"):
            page["source_refs"] = list(anchors(page))
    if workspace and edits:
        graph = _edited_links(pages, graph, outgoing)
        view["desk_edges"] = len(graph["edges"])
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
                     if p.get("status") == "published" and not p.get("masked") and not p.get("manual")
                     and (p["slug"] in raw or p["title"] in raw)] if name in (
                         "mcp__fundstrace__wiki_read_page", "mcp__fundstrace__wiki_search") else []
            m["content"] = json.dumps({"note": "仅作导航。回答事实前必须查阅原文。", "pages": index[:5]},
                                      ensure_ascii=False)
    return sources, count
