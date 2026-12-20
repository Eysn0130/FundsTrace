"""Export an offline, navigable Markdown snapshot with no model state or access handles."""
from hashlib import sha256
from pathlib import Path
import json
import os
import re
import secrets

from .engine import write
from .review import table_link_columns
from .wiki_links import links as body_links, rewrite


# Tolaria reads one root Type note for each used category. Definitions have
# their own checksums and never count as published Wiki pages or graph nodes.
TYPES = {
    "concept": ("概念", "lightbulb", "#38a169"),
    "entity": ("实体", "shapes", "#805ad5"),
    "summary": ("摘要", "file-text", "#4285d4"),
    "synthesis": ("笔记", "note-pencil", "#319795"),
    "comparison": ("对比", "brackets-curly", "#319795"),
    "index": ("目录", "list-bullets", "#bb7726"),
    "overview": ("概览", "stack", "#bb7726"),
}


def _markdown_links(source, convert):
    columns = table_link_columns(source)

    def render(match):
        value = convert(match)
        return value.replace("|", r"\|") if match.start() in columns else value

    return rewrite(source, render)


def export(root, version, view, desk=None):
    if view["documents"] and view.get("source_projection") is not True:
        raise ValueError("Only a verified reader projection can be exported")
    pages = view["pages"]
    if not pages:
        raise ValueError("Empty snapshot")
    kinds = {p["page_type"] for p in pages}
    if not kinds.issubset(TYPES):
        raise ValueError("Unsupported Wiki type")
    refs = {doc["id"]: doc for doc in view["documents"]}
    folder = root / "exports"
    folder.mkdir(exist_ok=True)
    suffix = secrets.token_hex(4)
    temp = folder / (".draft-" + suffix)
    temp.mkdir()
    target = folder / f"wiki-v{version}-{suffix}"
    names = {}
    original = {p["slug"]: p["title"] for p in pages}
    display = dict(original)
    for p in pages:
        if p["page_type"] == "index":
            display[p["slug"]] = "知识目录"
        elif p["page_type"] == "summary" and not p.get("masked"):
            sources = {refs[r.partition("|")[0]]["name"] for r in p.get("source_refs") or []}
            if len(sources) == 1:
                display[p["slug"]] = next(iter(sources)) + " · 摘要" + (f" {p['part']}" if p.get("part") else "")
        safe = re.sub(r'[^\w -]', '-', display[p["slug"]])[:48].strip()
        tag = sha256(p["slug"].encode()).hexdigest()[:10]
        names[p["slug"]] = f"{safe or '页面'}-{tag}"

    titles = {}
    for page in pages:
        titles.setdefault(page["title"], []).append(page["slug"])
    links = {"resolved": 0, "unlinked": 0}

    def convert(match):
        destination, _, label = match[1].replace("\\|", "|").partition("|")
        if destination not in names and len(titles.get(destination, [])) == 1:
            destination = titles[destination][0]
        stem = names.get(destination)
        if not stem:
            links["unlinked"] += 1
            return label or destination
        links["resolved"] += 1
        if not label or label in (destination, original[destination]):
            label = display[destination]
        return "[[" + stem + "|" + label + "]]"

    files = {}
    for p in pages:
        origins = [refs[ref.partition("|")[0]] for ref in p.get("source_refs") or []]
        title = display[p["slug"]].replace("\n", " ")
        lines = ["---", "type: " + TYPES[p["page_type"]][0], "aliases: " + json.dumps([title, *(p.get("aliases") or [] if p.get("manual") else [])], ensure_ascii=False),
                 f"revision: {version}", "status: " + ("manual" if p.get("manual") else "user-revised" if p.get("edited") else "source-excerpt" if p.get("excerpt") or p.get("pending") else "navigation" if p.get("navigation") else "generated"),
                 "---", "", "# " + title, "",
                 "> " + ("人工笔记。请沿链接回查原件，笔记内容不作为原始依据。" if p.get("manual") else
                         "模型提炼 · 用户修订。正文仅供整理，原稿出处不为修订内容作证。" if p.get("edited") else
                         "此页仅供导航。" if p.get("navigation") else
                         "本机图像识别稿。务必对照原图，不可作为原文凭证。" if p.get("risk") == "scan" else
                         "已决定只保留原文摘录，生成草稿未采用。" if p.get("reviewed") else
                         "待核。本页仅导出原文摘录和关联，未附生成草稿。" if p.get("pending")
                         else "本页由模型提炼，核对事实请以对应原件为准。"), ""]
        if p.get("editable"):
            lines.insert(3, f'page_version: {p["version"]}')
        if desk:
            key = p["id"]
            tags = desk["tags"].get(key, [])
            properties = []
            if tags:
                properties.append("tags: " + json.dumps(tags, ensure_ascii=False))
            if key in desk["favorites"]:
                properties.append("_favorite: true")
            if key in desk.get("organized", []):
                properties.append("_organized: true")
            if key in desk.get("properties", {}):
                # Keep user-defined annotations namespaced, never overwrite provenance or system fields.
                for name, value in desk["properties"][key].items():
                    properties.append(json.dumps("备注·" + name, ensure_ascii=False) + ": " +
                                      json.dumps(value, ensure_ascii=False))
            if key in desk["archived"]:
                properties.append("_archived: true")
            # An arbitrary tag or property value like [[note]] is metadata, not a link.
            # A quoted YAML scalar round-trips a Unicode escape without spawning a backlink.
            lines[3:3] = [line.replace("[[", r"\u005b\u005b").replace("]]", r"\u005d\u005d")
                          for line in properties]
        source = p["content"]
        first, _, rest = source.lstrip().partition("\n")
        if not p.get("excerpt") and not p.get("pending") and first.strip() in ("# " + title, "# " + p["title"]):
            source = rest.lstrip("\n")
        content = _markdown_links(source, convert)
        # Technical links from an upstream reader are not portable or public.
        if re.search(r"(?:resource|file|local)://|https?://(?:localhost|127\.)|[?&](sig|token|api_key)=", content, re.I):
            raise ValueError("Nonportable link")
        lines += [content, ""]
        if origins:
            lines += ["## 提炼原稿出处" if p.get("edited") else "## 原文索引", ""]
            for item in origins:
                lines.append(f'- {item["name"]}　SHA-256　`{item["sha256"]}`')
        name = names[p["slug"]] + ".md"
        payload = ("\n".join(lines) + "\n").encode()
        with (temp / name).open("xb") as file:
            file.write(payload)
        files[name] = sha256(payload).hexdigest()
    verified = 0
    for filename, digest in files.items():
        raw = (temp / filename).read_bytes()
        if sha256(raw).hexdigest() != digest:
            raise ValueError("Export digest mismatch")
        _, separator, body = raw.decode().partition("\n---\n")
        if not separator:
            raise ValueError("Missing front matter boundary")
        for link in body_links(body):
            if link[1].replace(r"\|", "|").partition("|")[0] + ".md" not in files:
                raise ValueError("Unresolved link")
            verified += 1
    if verified != links["resolved"]:
        raise ValueError("Lost internal links")
    definitions = {}
    for order, (key, (title, icon, color)) in enumerate(TYPES.items(), 1):
        if key not in kinds:
            continue
        name = title + ".md"
        data = (f'---\ntype: Type\n_icon: {icon}\n_color: "{color}"\n_sidebar_label: {title}\n'
                f'_order: {order * 10}\n_organized: true\n---\n\n# {title}\n').encode()
        with (temp / name).open("xb") as page:
            page.write(data)
        if (temp / name).read_bytes() != data:
            raise ValueError("Type document changed during export")
        definitions[name] = sha256(data).hexdigest()
    write(temp / "manifest.json", {"revision": version, "pages": files, "types": definitions, **links})
    os.replace(temp, target)
    return target
