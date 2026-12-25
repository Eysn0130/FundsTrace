"""Native manual notes and edition-local revisions of published generated pages."""
from collections import defaultdict
from datetime import datetime, timezone
import re
import secrets
from urllib.parse import quote

from . import library
from . import review
from .wiki_links import links, rewrite
from .engine import read, write
from .materials import lost


_SENTENCE_END = re.compile(r"[。！？!?\n]")


def fields(data, draft=False):
    title, text, aliases = (data.get(x) for x in ("title", "content", "aliases"))
    if (draft and isinstance(title,str) and len(title) <= 200 and isinstance(text,str) and len(text) <= 30000
            and isinstance(aliases,list) and all(isinstance(s,str) for s in aliases)
            and sum(len(s)+1 for s in aliases) <= 2400):
        return {"title":title, "content":text, "aliases":aliases}
    if (draft or not isinstance(title, str) or not isinstance(text, str) or not isinstance(aliases, list)
            or len(text) > 24000 or "\0" in text or len(aliases) > 12
            or any(not isinstance(x, str) or len(x) > 100 or re.search(r"[\x00-\x1f\[\]|]", x)
                   for x in [title, *aliases])):
        raise ValueError("标题或别名最多 100 字，正文最多 24000 字。标题和别名不能带方括号或竖线。")
    if not title.strip() or not text.strip():
        raise ValueError("请填写标题和笔记正文。")
    return {"title": title.strip(), "content": text, "aliases": list(dict.fromkeys(
        name.strip() for name in aliases if name.strip() and name.strip() != title.strip()))}


def wiki_page(visible, data):
    page = next((p for p in visible if p["id"] == data.get("id")), None)
    if (not page or not page.get("editable") or type(data.get("version")) is not int
            or data["version"] != page["version"]):
        raise ValueError("此页面不可编辑或版本已更新。请重新打开页面。")
    return page


def _sentence(match):
    """The whole sentence around a link and where the link stands in it. A comma ends nothing: 首期款，见 [[…]]."""
    text = match.string
    start = max((end.end() for end in _SENTENCE_END.finditer(text, 0, match.start())), default=0)
    end = _SENTENCE_END.search(text, match.end())
    part = text[start:end.start() if end else len(text)]
    return part.strip(), match.start() - start - (len(part) - len(part.lstrip()))


def _kept_labels(shown, stored, held):
    """{page id: [(sentence, the words its link had)]} where the reader shows its own words for a page whose original
    is lost. `held` gives that page for each link target the reader shows. Projection keeps links in number and order."""
    kept = defaultdict(list)
    pairs = links(shown), links(stored)
    if len(pairs[0]) == len(pairs[1]):
        for now, was in zip(*pairs):
            slug, _, label = now[1].replace("\\|", "|").partition("|")
            page = held.get(slug)
            if page and label == page["title"]:
                kept[page["id"]].append((_sentence(now), was[1].replace("\\|", "|").partition("|")[2]))
    return kept


def _kept_words(match, kept, title):
    """What a link shown with the reader's words said before. All such links look alike while the original is lost,
    and one may have said an amount, so nothing but an untouched sentence tells which was which."""
    if not kept:
        return "相关页"  # A link made now: nothing the lost original said can be checked.
    here = {words for sentence, words in kept if sentence == _sentence(match)}
    if len(here) == 1:
        return here.pop()
    every = {words for _, words in kept}
    if every <= {"", title}:
        return title if title in every else ""
    raise ValueError("这句话里的双链指向待补原件的条目，原来的显示文字现在无法核对。请保留这句话原样，自己写明这条双链的显示文字，或先补回原件再改。")


def _wiki_edit(root, before, view, page, data, resolve, targets):
    key, target = page["id"], data.get("restore")
    raw = next(p for p in view["pages"] if p["id"] == key)
    base = review.page_base(raw, view)
    if target is None:
        if data.get("title") != page["title"] or data.get("aliases") != []:
            raise ValueError("只可修订提炼页正文。")
        text = data.get("content")
        if not isinstance(text, str) or not text.strip() or "\0" in text or len(text) > 24000:
            raise ValueError("请填写正文，最多 24000 字。")
        content = rewrite(text, resolve)
        if len(content) > 32000:
            raise ValueError("双链展开后正文过长。")
    else:
        if type(target) is not int or not 0 < target < page["version"]:
            raise ValueError("找不到可恢复的页面版本。")
        for old, historical, stored in _history(root, before, key):
            if old["version"] == target and old.get("editable") and historical == base:
                if old.get("revision_held"):
                    raise ValueError("此版修订未通过原件核对，不能恢复。")
                # Restore the exact stored text and target identities, never a client
                # copy or a new title lookup. None selects the original native view.
                content = stored.get("content")
                targets = stored.get("targets", {})
                break
        else:
            raise ValueError("历史版本不属于当前原稿和来源。")
    # Identical wording can still have a different author when restoring history.
    stored = view.get("page_edits", {}).get(key, {}).get("content")
    if target is not None:
        same_text = content == stored
    else:
        # The words of a link can be the reader's own (_kept_words), so the stored text counts too, unless it is held.
        same_text = (content == page.get("body", page["content"])
                     or not page.get("revision_held") and content == (raw["content"] if stored is None else stored))
    if same_text:
        raise ValueError("页面正文没有变化。")
    edit = dict(base=base, version=page["version"] + 1, content=content, targets=targets,
                updated_at=datetime.now(timezone.utc).isoformat())
    result = {**view, "page_edits": {**view.get("page_edits", {}), key: edit}}
    review.project(result, root / before["head"], workspace=True)
    return dict(wiki=True, id=key, version=page["version"], edit=edit, restore=target)


def prepare(root, before, data):
    """Resolve short human links once. Stable slugs keep backlinks intact on rename."""
    view = library.snapshot(root, before["head"])
    visible = review.project(view, root / before["head"], workspace=True)["pages"] if before["head"] else []
    by_id = {p["id"]: p for p in view["pages"]}
    key = data.get("id")
    note = by_id.get(key) if isinstance(key, str) else None
    wiki = wiki_page(visible, data) if data.get("wiki") is True else None
    if not wiki and key is not None and (not note or key not in view.get("note_ids", [])
                                        or note["version"] != data.get("version")):
        raise ValueError("请刷新笔记版本。")
    target = data.get("restore")
    if wiki:
        values = None
    elif target is not None:
        if not note or type(target) is not int or not 0 < target < note["version"]:
            raise ValueError("找不到可恢复的笔记版本。")
        # The reader may mask an unverified target. Restore only the original published
        # content, and compare it to WeKnora's own revision before asking it to revert.
        for edition in reversed(before["lineage"]):
            archived = library.snapshot(root, edition)
            old = next((p for p in archived["pages"] if p["id"] == key and p["version"] == target), None)
            if old and key in archived.get("note_ids", []) and old["slug"] == note["slug"]:
                values = dict(title=old["title"], content=old["content"], aliases=old.get("aliases") or [])
                break
        else:
            raise ValueError("该版本不属于本次修订历史。")
    else:
        values = fields(data)
    names = defaultdict(set)
    slugs = {}
    for p in visible:
        slugs[p["slug"]] = p["id"]
        labels = [p["title"]]
        if p["page_type"] == "index":
            labels.append("知识目录")
        if p["page_type"] == "summary" and not p.get("masked"):
            referenced = {x.partition("|")[0] for x in p.get("source_refs") or []}
            if len(referenced) == 1:
                suffix = f" {p['part']}" if p.get("part") else ""
                labels.extend(d["name"] + " · 摘要" + suffix for d in view["documents"] if d["id"] in referenced)
        if p.get("manual"):
            labels.extend(p.get("aliases") or [])
        for name in labels:
            names[name.casefold()].add(p["id"])
    if values and any(names[n.casefold()] - {key} for n in [values["title"], *values["aliases"]]):
        raise ValueError("标题或别名与已有条目重名。请换一个更具体的名称。")

    canonical = defaultdict(set)
    for p in by_id.values():
        canonical[review.folded_slug(p["slug"])].add(p["id"])

    targets = {}
    held = {p["slug"]: p for p in visible if p.get("risk") == "source"}
    withheld = {p["id"]: p for p in held.values()}
    kept = {}
    if withheld and target is None and key:
        shown = next(p for p in visible if p["id"] == key)
        edit = (view.get("page_edits", {}).get(key) or {}).get("content") if wiki else None
        kept = _kept_labels(shown.get("body", shown["content"]), edit or by_id[key]["content"], held)

    def resolve(match):
        name, _, label = match[1].replace("\\|", "|").partition("|")
        name = name.strip()
        dest = slugs.get(name)
        if not dest:
            matches = names[name.casefold()]
            if len(matches) != 1:
                raise ValueError("双链目标不存在或有同名条目。输入 [[ 后从建议中选择。")
            dest = next(iter(matches))
        if dest == key:
            raise ValueError("请移除页面对自身的引用。")
        page = by_id[dest]
        if dest in withheld and label.strip() in ("", withheld[dest]["title"]):
            # The reader's own words for it must not outlast the lost original.
            words = _kept_words(match, kept.get(dest), page["title"])
            if not words and not wiki:
                targets[page["slug"]] = dest
                return "[[" + page["slug"] + "]]"
            label = words or page["slug"]
        elif wiki and (dest not in withheld and slugs.get(page["slug"]) != dest or "|" in label):
            raise ValueError("请检查双链目标和显示文字。")
        if len(canonical[review.folded_slug(page["slug"])]) != 1:
            raise ValueError("当前库中存在仅大小写不同的页面地址。这条双链没有唯一目标。")
        targets[page["slug"]] = dest
        return "[[" + page["slug"] + "|" + (label.strip() or name) + "]]"

    if wiki:
        return _wiki_edit(root, before, view, wiki, data, resolve, targets)
    if target is None:
        values["content"] = rewrite(values["content"], resolve)
    if len(values["content"]) > 32000:
        raise ValueError("双链展开后正文过长，请分成多页。")
    if note and same(values, note):
        raise ValueError("笔记内容没有变化。")
    slug = note["slug"] if note else "synthesis/ft-" + secrets.token_hex(10)
    return dict(values, slug=slug, id=key, version=note["version"] if note else 0, restore=target)


def same(a, b):
    return (a["title"] == b["title"] and a["content"] == b["content"]
            and (a.get("aliases") or []) == (b.get("aliases") or []))


def save(root, before, request, progress, *, engine, model, embedding, operation=None):
    if before != library.state(root):
        raise RuntimeError("Version changed before save")
    old = before["head"]
    view = library.snapshot(root, old)
    missing = lost(root / old, view["documents"]) if old else set()
    progress("writing")
    head, folder = library.stage(root, old, operation)
    if request.get("wiki"):
        current = review.project(view, root / old, workspace=True)
        page = wiki_page(current["pages"], request)
        edit = request["edit"]
        if edit["version"] != page["version"] + 1:
            raise ValueError("Stale review")
        change = dict(kind="wiki_restore" if request["restore"] else "wiki_edit", id=page["id"],
                      title=page["title"], version=edit["version"], restored=request["restore"])
        result = {**view, "page_edits": {**view.get("page_edits", {}), page["id"]: edit}, "change": change}
        result["desk_edges"] = len(review.project(result, folder, workspace=True)["graph"]["edges"])
        write(folder / "view.json", result)
        progress("candidate")
        if library.verify_snapshot(root, head, engine=engine, missing=missing) != result:
            raise ValueError("Changed Wiki revision")
        progress("cold_verified")
        return head, change
    slug = request["slug"]
    with library.serve(root, head, engine=engine, create=not old) as store:
        if not old:
            cfg = read(root / "private.json")
            write(folder / "binding.json", store.create(cfg["port"], cfg["key"], model, embedding))
        base = "/knowledgebase/" + store.kb + "/wiki/"
        values = {k: request[k] for k in ("title", "content", "aliases")}
        if request["restore"]:
            change_kind = "revert"
            restored = store.wiki("revisions/" + quote(slug) + "?version=" + str(request["restore"]))
            if (restored.get("page_id") != request["id"] or restored["version"] != request["restore"]
                    or not same(values, restored)):
                raise ValueError("Wrong page revision")
            changed = store.api(base + "revert", {"slug": slug, "version": request["restore"]})
        elif request["id"]:
            change_kind = "edit"
            changed = store.api(base + "pages/" + quote(slug), dict(values, version=request["version"]), "PUT")
        else:
            change_kind = "create"
            changed = store.api(base + "pages", dict(values, slug=slug, page_type="synthesis", status="published"))
        if (changed["knowledge_base_id"] != store.kb or changed["slug"] != slug or not same(values, changed)
                or changed["version"] != request["version"] + 1
                or request["id"] and changed["id"] != request["id"]):
            raise ValueError("Unexpected write result")
        if request["id"]:
            snapshots = store.wiki("revisions/" + quote(slug))
            if (snapshots["current_version"] != changed["version"]
                    or not any(r["version"] == request["version"] for r in snapshots["revisions"])):
                raise ValueError("Superseded version not in native history")
        progress("candidate")
        result = library.consistent_view(store, view["documents"])
        key = changed["id"]
        library.preserve_notes(view, result, key)
        result["note_ids"] = list(dict.fromkeys([*view.get("note_ids", []), key]))
        result["change"] = {"kind": change_kind, "id": key, "title": changed["title"],
                            "version": changed["version"], "restored": request["restore"]}
        pages = {p["slug"]: p for p in result["pages"]}
        if (pages[slug]["id"] != key or not same(values, pages[slug]) or pages[slug].get("source_refs")
                or pages[slug].get("chunk_refs") or pages[slug]["page_type"] != "synthesis"):
            raise ValueError("Unexpected stored note")
        # Outbound normalization applies to mixed-case slugs, including
        # pages generated by the engine. Validate both directions of the
        # unambiguous view; ordinary native links must still have native inverses.
        related = {p["slug"]: p for p in review.link_view(result)["pages"]}
        for linked in related[slug].get("out_links") or []:
            if linked not in related or slug not in (related[linked].get("in_links") or []):
                raise ValueError("Backlink not saved")
        for p in view["pages"]:
            if p["id"] != key and not same(p, pages[p["slug"]]):
                raise ValueError("An unrelated page would change")
        library.check_citations(result)
        visible = review.project(result, folder, workspace=True)
        result["desk_edges"] = len(visible["graph"]["edges"])
        write(folder / "view.json", result)
    library.verify_candidate(root, head, result, engine=engine, missing=missing)
    progress("cold_verified")
    return head, result["change"]


def _history(root, version, page_id):
    previous = None
    for head in reversed(version["lineage"]):
        view = library.snapshot(root, head)
        row = next((p for p in view["pages"] if p["id"] == page_id), None)
        if not row or row.get("status") != "published":
            continue
        edit = view.get("page_edits", {}).get(page_id, {})
        number = edit.get("version", row["version"])
        if previous == number:
            continue
        previous = number
        visible = review.project(view, root / head, workspace=True)
        page = next(p for p in visible["pages"] if p["id"] == page_id)
        yield page, review.page_base(row, view), edit


def versions(root, version, page_id):
    """Show prior published values only, with the safety projection of their original edition."""
    result = []
    for page, base, _ in _history(root, version, page_id):
        if not result:
            current = base
            held = page.get("revision_held")
        entry = {k: page.get(k) for k in ("version", "title", "content", "updated_at", "pending", "manual", "edited")}
        if page.get("manual"):
            entry["aliases"] = page.get("aliases")
        elif page.get("revision_held"):
            entry["pending"] = True
            entry["content"] = "此版修订未通过原件核对，已隐藏。\n\n" + entry["content"]
        elif page.get("editable"):
            entry["restorable"] = bool(result and current == base and (held or any(
                entry[k] != result[0][k] for k in ("content", "edited"))))
        result.append(entry)
    return result
