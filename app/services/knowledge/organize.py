"""Window preferences for one seeded workspace. Nothing here modifies evidence or model input."""
from .engine import read, write
from . import notes, review


def load(root):
    path = root / "organize.json"
    return read(path) if path.exists() else {"recent": [], "favorites": [], "archived": [], "tags": {}, "saved": []}


def visible(data, pages):
    known = {p["id"] for p in pages}
    return {**{k: [x for x in data.get(k, []) if x in known] for k in ("recent", "favorites", "archived", "organized")},
            "properties": {k: v for k, v in data.get("properties", {}).items() if k in known},
            "tags": {k: v for k,v in data["tags"].items() if k in known}, "saved": data["saved"]}


def reading(root, nine, changes=None):
    """Display and next-ingest defaults only. Never return notes, saved searches or a case ID."""
    data = load(root)
    selected = data.get("appearance", {})
    # 0.2.1 ships one local Qwen; the next-ingest model is not a choice.
    models = ("9b",)
    prefs = {"font": selected.get("font", 15), "compact": selected.get("compact", False),
             "wide": selected.get("wide", False), "widths": selected.get("widths", {}),
             "model": selected.get("model") if selected.get("model") in models else models[0]}
    if changes is not None:
        if not isinstance(changes, dict) or not changes or changes.keys() - prefs.keys():
            raise ValueError("无效的知识库设置。")
        prefs.update(changes)
        limits = {"nav":(170,260), "list":(196,370), "props":(232,590), "source":(300,590)}
        sizes = prefs["widths"]
        if (type(prefs["font"]) is not int or not 14 <= prefs["font"] <= 18
                or type(prefs["compact"]) is not bool or type(prefs["wide"]) is not bool
                or prefs["model"] not in models or not isinstance(sizes, dict)
                or any(k not in limits or type(v) is not int or not limits[k][0] <= v <= limits[k][1]
                       for k,v in sizes.items())):
            raise ValueError("请检查字体、栏宽和本机模型设置。")
        data["appearance"] = prefs
        write(root / "organize.json", data)
    return {**prefs, "nine":nine, "choice": len(models) > 1}


def update(root, pages, body):
    data = load(root)
    key, action = body.get("id"), body.get("action")
    if action == "saved":
        query = body.get("query")
        if not isinstance(query, str) or not 1 <= len(query.strip()) <= 100:
            raise ValueError("请提供要保存的搜索词。")
        key = query.strip()
    keys = body.get("ids", [key])
    if action != "saved" and (not isinstance(keys, list) or not keys or len(keys) > 500
                             or not all(isinstance(k, str) for k in keys)
                             or set(keys) - {p["id"] for p in pages}):
        raise ValueError("所选条目已不在当前版本。")
    if "ids" in body and action not in ("favorites", "archived", "organized"):
        raise ValueError("该操作不支持多选。")
    if action == "properties":
        values = body.get("values")
        if (not isinstance(values, dict) or len(values)>12 or any(
                not name.strip() or len(name)>24 or not name.isprintable() or
                not isinstance(value, str) or len(value)>200 or not value.isprintable()
                for name, value in values.items())):
            raise ValueError("最多 12 个自定义属性，名称 24 字、内容 200 字以内。")
        data.setdefault("properties", {})[key] = values
    elif action == "tags":
        tags = body.get("tags")
        if not isinstance(tags, list) or len(tags) > 12 or not all(
                isinstance(x, str) and 1 <= len(x.strip()) <= 32 and x.isprintable() for x in tags):
            raise ValueError("最多 12 个标签，每个 32 字。")
        data["tags"][key] = list(dict.fromkeys(t.strip() for t in tags))
    elif action in ("favorites", "archived", "organized", "recent", "saved") and type(body.get("on")) is bool:
        ordered = [x for x in data.get(action, []) if x not in keys]
        if body["on"]:
            ordered = list(dict.fromkeys(keys)) + ordered
        if action == "saved" and len(ordered) > 16:
            raise ValueError("已保存 16 个搜索词。请先移除不再使用的搜索词。")
        data[action] = ordered[:40] if action == "recent" else ordered
    else:
        raise ValueError("未知整理操作。")
    write(root / "organize.json", data)
    return visible(data, pages)


def draft(root, version):
    path = root / "drafts" / (str(version["sequence"]) + ".json")
    return read(path) if path.is_file() else None


def save_draft(root, version, view, value):
    path = root / "drafts" / (str(version["sequence"]) + ".json")
    if value is None:
        path.unlink(missing_ok=True)
        return
    if not isinstance(value, dict):
        raise ValueError("无效草稿。")
    key = value.get("id")
    previous = draft(root, version)
    if previous and (previous.get("id") != key or previous.get("wiki") != value.get("wiki")):
        raise ValueError("请先处理另一页的草稿。")
    if value.get("wiki") is True:
        visible = review.project(view, root / version["head"], workspace=True)["pages"] if version["head"] else []
        page = notes.wiki_page(visible, value)
        if (value.get("title") != page["title"] or value.get("aliases") != []
                or not isinstance(value.get("content"), str) or len(value["content"]) > 30000):
            raise ValueError("请检查页面草稿。")
        path.parent.mkdir(exist_ok=True)
        saved = dict(wiki=True, id=key, version=page["version"], title=page["title"],
                     aliases=[], content=value["content"])
        write(path, saved)
        return saved
    old = next((p for p in view["pages"] if p["id"] == key), None)
    if key is not None and (not old or old["version"] != value.get("version")
                            or key not in view.get("note_ids", [])):
        raise ValueError("笔记版本已变化。")
    doc = notes.fields(value, draft=True)
    path.parent.mkdir(exist_ok=True)
    saved = dict(doc, id=key, version=old["version"] if old else None)
    write(path, saved)
    return saved
