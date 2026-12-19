"""Windows-only public WeKnora API exercise, reusing only a selected synthetic experiment."""
import json
from pathlib import Path
import re
import secrets
import shutil
import sys
import time

import runtime as rt
import library
import notes
import review
import vault

ROOT = rt.ROOT


def duplicate(label, dest):
    if not re.fullmatch(r"test[a-z0-9]+", label) or dest.parent != ROOT or dest.exists():
        raise ValueError("Use a new synthetic workspace")
    original = ROOT / label
    with library.own(original):
        before = library.state(original)
        if not before["head"]:
            raise ValueError("Select the published sample")
        dest.mkdir()
        heads = dict.fromkeys(h for chain in [before, *before.get("branches", [])]
                              for h in chain["lineage"] + chain.get("undone", []))
        for head in heads:
            if not re.fullmatch("edition-[0-9a-f]{12}", head):
                raise ValueError("Expected lab snapshot")
            folder = dest / head
            folder.mkdir()
            for name in ("data", "originals", "view.json", "binding.json"):
                src = original / head / name
                if src.is_dir():
                    shutil.copytree(src, folder / name)
                elif src.exists():
                    shutil.copyfile(src, folder / name)
        for name in ("private.json", "current.json"):
            shutil.copyfile(original / name, dest / name)


def exercise(root, log):
    def expect(test, name):
        if not test:
            raise AssertionError(name)
        log("passed", check=name)

    def reject(fn, name):
        try:
            fn()
        except ValueError:
            expect(True, name)
        else:
            raise AssertionError(name)

    def store(request):
        before = library.state(root)
        command = notes.prepare(root, before, request)
        head, change = notes.save(root, before, command, log)
        library.activate(root, before, head)
        return change["id"], library.snapshot(root, head)

    first = library.state(root)
    if not first["head"]:
        key, one = store(dict(title="试验笔记", content="## 空库\n没有原文。", aliases=[]))
        expect(one["note_ids"] == [key] and not one["documents"], "create_before_upload")
        return

    if "--examples" in sys.argv:
        from wiki_links import links
        examples = ("`[[FX-0472]]`  `[[NotInWiki]]`\n\n"
                    "```txt\n[[000872]]\n[[MissingPage]]\n```")
        text = "==A=1==\n\n[[000872]]\n\n" + examples
        key, created = store(dict(title="校验代码区边界", content=text, aliases=[]))
        current = library.state(root)
        recovered = library.snapshot(root, current["head"])
        expect(library.integrity(recovered)==library.integrity(created), "code_cold_open")
        item = next(p for p in recovered["pages"] if p["id"]==key)
        dest = next(p for p in recovered["pages"] if p["title"]=="000872")
        expect(item["content"].endswith(examples) and item["out_links"]==[dest["slug"]] and
               item["slug"] in dest["in_links"], "native_code_has_no_edges")
        shown = review.project(recovered,root/current["head"])
        expect(next(p for p in shown["pages"] if p["id"]==key)["content"].endswith(examples),
               "projected_literal_unchanged")
        exported = vault.export(root,current["sequence"],shown)
        manifest = rt.read(exported/"manifest.json")
        name = next(n for n in manifest["pages"] if n.startswith("校验代码区边界"))
        body = (exported/name).read_text("utf8").partition("\n---\n")[2]
        refs = links(body)
        expect(examples in body and len(refs)==1 and refs[0][1].split("|")[0]+".md" in manifest["pages"]
               and manifest["unlinked"]==0,"export_only_true_body_link")
        return

    if "--masked" in sys.argv:
        base = library.snapshot(root, first["head"])
        head,folder = library.stage(root,first["head"])
        with library.serve(root,head) as engine:
            bad = engine.api("/knowledgebase/" + engine.kb + "/wiki/pages", {
                "title": "申请已经获批", "slug": "concept/unsafe-sample",
                "content": "未确认。", "status": "published", "page_type": "concept"})
            changed = library.consistent_view(engine, base["documents"])
        rt.write(folder/"view.json",changed)
        library.activate(root,first,head)
        item = next(p for p in review.project(changed,folder)["pages"] if p["id"]==bad["id"])
        expect(item["masked"] and item["title"]!="申请已经获批","unsafe_title_neutral")
        a=dict(title="核查路径",content="[["+item["slug"]+"|我的依据]]",aliases=[])
        key,one=store(a)
        _,two=store(dict(a,id=key,version=1,content="待补查"))
        _,three=store(dict(id=key,version=2,restore=1))
        current=library.state(root)["head"]
        note=lambda v:next(p for p in v["pages"] if p["id"]==key)
        expect(notes.same(note(three),note(one)) and "我的依据" in note(three)["content"],"native_alias_preserved")
        reader=note(review.project(three,root/current))
        expect("申请已经获批" not in reader["content"] and "我的依据" in reader["content"] and
               bad["slug"] not in reader["content"],"masked_display_after_revert")
        expect(three["documents"]==base["documents"],"originals_unchanged")
        return
    data = library.snapshot(root, first["head"])
    safe = review.project(data, root / first["head"])
    node = next(p for p in safe["pages"] if p.get("source_refs") and not p.get("masked") and
                p["page_type"] in ("entity", "concept") and not p.get("pending"))
    original = dict(title="回单补查记录", content="## 复查\n\n- [ ] 回到 [[" + node["title"] + "]]\n\n仅作个人记录。",
                    aliases=["补件笔记"])
    reject(lambda: notes.prepare(root, first, dict(original, id=node["id"], version=node["version"])),
           "cannot_write_generated_page")
    reject(lambda: notes.prepare(root, first, dict(original, content="[[不属于本案的目标]]")), "deny_unknown_target")
    key, one = store(original)
    def get(view):
        return next(p for p in view["pages"] if p["id"] == key)
    note = get(one)
    expect(note["version"] == 1 and note["out_links"] == [node["slug"]], "native_create_links")
    expect(any(e["source"] == note["slug"] and e["target"] == node["slug"] for e in one["graph"]["edges"]),
           "manual_edge_in_graph")
    projected = review.project(one, root / library.state(root)["head"])
    expect(get(projected)["manual"] and not get(projected).get("navigation"), "manual_reader")
    msg = [{"tool_calls": [{"id": "t", "function": {"name": "mcp__fundstrace__wiki_read_page"}}]},
           {"role": "tool", "tool_call_id": "t", "content": note["content"] + note["title"]}]
    evidence, count = review.model_evidence(msg, projected["pages"])
    expect(count == 1 and not evidence and note["title"] not in msg[1]["content"]
           and "仅作个人记录" not in msg[1]["content"], "manual_not_model_evidence")
    update = dict(original, id=key, version=1, title="已补查", content="## 复查\n\n- [x] 本页已读。", aliases=[])
    _, two = store(update)
    expect(get(two)["version"] == 2 and not get(two)["out_links"] and not get(two)["aliases"], "edit_remove_links")
    expect(note["slug"] not in (next(p for p in two["pages"] if p["id"] == node["id"])["in_links"] or []),
           "backlink_removed")
    reject(lambda: notes.prepare(root, library.state(root), update), "stale_revision")
    reject(lambda: notes.prepare(root, library.state(root), dict(update, version=2, restore=8)), "unpublished_restore")
    _, three = store(dict(id=key, version=2, restore=1))
    expect(get(three)["version"] == 3 and notes.same(get(three), note), "native_revert_with_aliases")
    expect([x["version"] for x in notes.versions(root, library.state(root), key)] == [3,2,1], "revision_history")
    reject(lambda: library.preserve_notes(three, two), "no_automatic_overwrite")
    current = library.state(root)
    path = vault.export(root, current["sequence"], review.project(three, root / current["head"]))
    manifest = rt.read(path / "manifest.json")
    expect(any("status: manual" in (path / f).read_text("utf8") and "补件笔记" in (path / f).read_text("utf8")
               for f in manifest["pages"]) and manifest["unlinked"] == 0, "portable_note_and_alias")
    for expected in [two, one, data]:
        expect(library.integrity(library.rollback(root, library.state(root))) == library.integrity(expected),
               "rollback_to_" + str(expected.get("change", {}).get("version", 0)))
    for expected in [one, two, three]:
        expect(library.integrity(library.restore(root, library.state(root))) == library.integrity(expected),
               "restore_to_" + str(expected["change"]["version"]))


def main():
    rt.check_target()
    label = sys.argv[1] if len(sys.argv) > 1 else None
    if "--desk" in sys.argv:
        duplicate(label, ROOT / "testdesk")
        print("Created isolated desktop copy")
        return
    tag = "facts-" + secrets.token_hex(3)
    path = ROOT / "logs" / (tag + ".json")
    root = ROOT / ("testnotes" + tag[-6:])
    start = time.monotonic()
    report = {"id": tag, "lab": root.name, "tests": [], "complete": False}
    print(tag, root.name, flush=True)
    def log(event, **fields):
        if "check" in fields:
            report["tests"].append(fields["check"])
        report.update(stage=event, seconds=round(time.monotonic() - start, 1))
        rt.write(path, report)
        print(event, fields.get("check", ""), flush=True)
    if label:
        duplicate(label, root)
    else:
        library.seed(root)
    with library.own(root):
        exercise(root, log)
    report["complete"] = True
    log("done")


if __name__ == "__main__":
    main()
