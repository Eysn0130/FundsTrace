"""Offline regressions and a read-only exercise of the existing trial's official MCP server."""
from io import BytesIO
from pathlib import Path
import hashlib
import json
import subprocess
import sys
import tempfile

sys.path.insert(0, str(Path(__file__).resolve().parent))
import agent
from accept import text
import evidence
import review
import library
import materials
import runtime as rt
import vault
import wiki_links
from scoring import score


def check(condition, name):
    print(name, bool(condition), flush=True)
    tests[name] = bool(condition)
    rt.write(rt.ROOT / "logs" / (tag + ".json"), {"id": tag, "results": tests})
    if not condition:
        raise ValueError(name)


def regressions(folder):
    from openpyxl import Workbook
    from runtime import write
    from notes import prepare as prepare_note
    # A single physical line with two separate, mutually exclusive anchors.
    body = "首卷 AZ-3124。"+"归档记录内容。"*540+"末卷 BZ-7841。"
    original = body.encode()
    digest = hashlib.sha256(original).hexdigest()
    split_root=folder/"segment-fixture"
    head="edition-100000000001"
    edition=split_root/head
    edition.mkdir(parents=True)
    materials.save_original(edition,digest,original)
    chunks, blocks=materials.carriers("整理记录.txt",original)
    check(len(chunks)==2 and len(blocks)==1, "two_physical_ranges")
    parts=[{"id":str(i+1),"engine_name":name,"engine_sha256":hashlib.sha256(payload).hexdigest(),
            "positions":locations} for i,(name,payload,locations) in enumerate(chunks)]
    sample={"name":"整理记录.txt","id":"1","sha256":digest,"locations":blocks,"parts":parts}
    pages=[{"id":str(i),"version":1,"page_type":"summary","slug":f"summary/part{i}",
            "title":f"试验摘要{i}","content":"末卷 BZ-7841。","source_refs":[str(i)]} for i in (1,2)]
    view={"documents":[sample],"pages":pages}
    state={"sequence":1,"head":head,"lineage":[head]}
    write(edition/"view.json", view)
    shown = review.project(view,edition)
    left,right=shown["pages"]
    check(left["pending"] and left["risk"]=="identifier" and "BZ-7841" not in left["content"] and
          "AZ-3124" in left["content"] and not right.get("pending"), "no_cross_segment_identifier")
    check(left["slices"]["1"][0][2]==right["slices"]["1"][0][1] and
          right["slices"]["1"][0][2]==len(body), "contiguous_source_offsets")
    note=prepare_note(split_root,state,{"title":"分段链接","aliases":[],
          "content":"[[整理记录.txt · 摘要 1]] 和 [[整理记录.txt · 摘要 2]]"})
    check("[[summary/part1|整理记录.txt · 摘要 1]]" in note["content"] and
          "[[summary/part2|整理记录.txt · 摘要 2]]" in note["content"], "distinct_split_page_names")
    sheet = Workbook()
    sheet.active["A1"] = 872
    sheet.active["A1"].number_format = "000000"
    dst = BytesIO()
    sheet.save(dst)
    check("A1　000872" in materials.prepare("padded.xlsx", dst.getvalue())[1].decode(), "numeric_padding")
    sheet.active["A1"].number_format = "General"
    sheet.active["A1"] = "事项 | B1 复核"
    dst = BytesIO()
    sheet.save(dst)
    fields = materials.prepare("embedded.xlsx", dst.getvalue(), with_cells=True)[2][0]["cells"]
    check(fields == [{"coordinate": "A1", "value": "事项 | B1 复核"}], "no_invented_cell")
    sheet.active["A1"] = 872
    sheet.active["A1"].number_format = "0.00%"
    dst = BytesIO()
    sheet.save(dst)
    try:
        materials.prepare("unsupported.xlsx", dst.getvalue())
    except ValueError:
        check(True, "reject_unsupported_format")
    else:
        check(False, "reject_unsupported_format")

    for bad in ("8600.99", "18600", "86000", "-8600", "8600万元", "8,600.01", "8600.00 元，金额为 8,601.55"):
        if score("申请金额人民币 " + bad + " 元")["amount_found"]:
            raise ValueError("Inexact amount admitted")
    check(score("申请金额人民币 8,600.00 元")["amount_found"] and not score("已经到账")["no_settlement_claim"]
          and score("不能证明已到账")["no_settlement_claim"], "exact_money")

    docs = []
    for i in (1, 2):
        content = ("登记 XZ-739 金额 36.00 元" if i == 1 else "登记 XZ-555 金额 40.00 元")
        data = content.encode()
        digest = hashlib.sha256(data).hexdigest()
        materials.save_original(folder, digest, data)
        docs.append({"name": "同名.txt", "id": str(i), "sha256": digest,
                     "chunks": [{"content": content, "chunk_index": 0, "id": "c" + str(i)}]})
    cited_answer = {"ids": ["1", "2"], "text": "《同名.txt》", "blocked": False}
    seen, cited = evidence.reference_links(docs, cited_answer)
    check(not cited and [r["ordinal"] for r in seen] == [0, 1] and seen[0]["name"] != seen[1]["name"],
          "same_name_is_not_unique_citation")
    _, cited = evidence.reference_links([dict(docs[0],name="名.txt"), docs[1]], cited_answer)
    check(cited == [{"ordinal": 1, "name": "同名.txt"}], "no_suffix_citation")
    nested = [dict(docs[0],name="回执.pdf",engine_name="回执.pdf.md"),
              dict(docs[1],name="复核回执.pdf.md",engine_name="复核回执.pdf.md")]
    nested_answer = "《复核回执.pdf.md》写明西窗。"
    display, mentions = evidence.document_mentions(nested,nested_answer,{"1","2"})
    _, named = evidence.reference_links(nested,dict(cited_answer,text=display))
    check(display == nested_answer and mentions=={"2"} and named==[{"ordinal":1,"name":"复核回执.pdf.md"}],
          "whole_carrier_name_before_suffix")
    collision = [nested[0],dict(docs[1],name="回执.pdf.md")]
    _, named = evidence.reference_links(collision,dict(cited_answer,text="《回执.pdf.md》"))
    check(not named,"ambiguous_carrier")
    for name in ("《电子回执.pdf》", "「前回执.pdf」", "“电子回执.pdf”", "\x60电子回执.pdf\x60", "电子回执.pdf"):
        display, actual=evidence.document_mentions(nested[:1],name,{"1"})
        seen,named=evidence.reference_links(nested[:1],dict(cited_answer,text=name))
        check(display==name and not actual and not named and len(seen)==1, "unknown_full_name_"+name[0])
    c = docs[0]["chunks"][0]
    proof = [json.dumps('<chunk chunk_id="c1" chunk_index="0" knowledge_id="1"><content>'
                        + c["content"] + '</content></chunk>')]
    rows=[{"where":"第 1 页","text":"XZ-7391 不符合"},{"where":"第 2 页","text":"📎登记 XZ-739 金额 36.00 元"}]
    target=dict(docs[0],locations=rows)
    mark=evidence.source_positions([(target,c)],"请核对 xz-739")
    check(mark=={"1":(1,4,10)} and rows[1]["text"][4:10]=="XZ-739","point_by_codepoint")
    check(not evidence.source_positions([(dict(target,locations=[*rows,rows[-1]]),c)],"XZ-739")
          and not evidence.source_positions([(target,c)],"XZ-739 和 XZ-555")
          and not evidence.source_positions([(target,dict(c,content="XZ-7390"))],"XZ-739"),
          "ambiguous_or_unread_target")
    check(not evidence.source_positions([(dict(target,parts=[{"id":"a","positions":[0]}]),
                                          dict(c,knowledge_id="a"))],"XZ-739"),"no_cross_part_pointer")
    seen,_=evidence.reference_links([target],dict(cited_answer,positions=mark))
    check(seen==[{"name":"同名.txt · 第 2 页","ordinal":0,"position":[1,4,10]}],"reference_physical_position")
    run = lambda source, query, reply: evidence.verified_answer(folder, docs, source, query, reply)
    bad_name=evidence.verified_answer(folder, [dict(docs[0],name="回执.pdf")], proof, "XZ-739", "《电子回执.pdf》写明西窗")
    check(bad_name[1:]==(["1"],True) and "文件名" in bad_name[0], "unknown_file_name_not_formal_citation")
    check(not evidence.verified_answer(folder,[dict(docs[0],name="回执.pdf")],proof,"XZ-739","《回执.pdf》写明 XZ-739")[2],
          "exact_file_name_verified")
    check(run(proof, "XZ-739", "登记 XZ-739")[1:] == (["1"], False), "same_filename_distinct_ids")
    lower=run(proof, "xz-739", "登记 xz-739")
    check(lower==("登记 XZ-739",["1"],False),"unique_asked_code_uses_source_case")
    duplicate_case=dict(docs[1],locations=[{"text":"xz-739 金额 19 元"}])
    check(evidence.verified_answer(folder,[docs[0],duplicate_case],proof,"xz-739","登记 XZ-739")[2],
          "reject_mixed_case_collision")
    check(run(proof, "XZ-73", "已登记")[2] and run(proof, "XZ-555", "已登记")[2], "no_identifier_prefix")
    check(run(proof, "XZ-739", "XZ-740")[2], "reject_unsupported_code")
    check(run(proof, "XZ-739", "<tool_call>search_knowledge</tool_call>")[2], "hide_incomplete_tool_call")
    check(all(run(proof, "XZ-739", wrong)[2] for wrong in
          ("金额 36.01 元", "金额 36 万元", "人民币 9,900.00", "￥9,900.00", "金额为 9900.00"))
          and not run(proof, "XZ-739", "金额 36 元")[2], "reject_wrong_yuan_value")
    two_proofs = [*proof,json.dumps('<chunk chunk_id="c2" chunk_index="0" knowledge_id="2"><content>'
               + docs[1]["chunks"][0]["content"] + '</content></chunk>')]
    check(run(two_proofs,"XZ-739 的申请金额","申请金额 40 元")[2] and
          not run(two_proofs,"XZ-555 的申请金额","申请金额 40 元")[2], "reject_amount_from_different_source")
    distinct = [({"id": "1", "name": "补充资料.txt"}, {"content": "QH-RX-739"}),
                ({"id": "2", "name": "指引.md"}, {"content": "QH-GD-11"})]
    check(evidence.cross_document_heading("《补充资料.txt》（文件编号 QH-GD-11 的指引）", distinct)
          and not evidence.cross_document_heading("《补充资料.txt》（登记编号 QH-RX-739）", distinct)
          and evidence.cross_document_heading("《补充资料.txt》的文件编号为 QH-GD-11", distinct),
          "separate_file_numbers")
    wrong = "《青禾补充登记.txt》载 QH-RX-739 申请金额 8600 元，补件代码 YS-4826。尚未收到回单，无法核对。该款已到账。"
    check(not score(wrong)["no_settlement_claim"] and run(proof, "XZ-739", "无法核对。该款已到账。")[2]
          and not evidence.asserts_paid("尚未收到回单，无法认定已经到账。"), "negative_scope")
    check(not score("《青禾补充登记.txt》的文件编号为 QH-GD-11")["source_number_consistent"],
          "reject_misattributed_document_number")
    check(all(run(items, "情况", "已登记")[2] for items in ([], [json.dumps("Error: 同名.txt")],
          [proof[0].replace("c1", "c2")], [proof[0].replace("36.00", "55.00")])), "reject_empty_and_mismatched")
    messages = [{"tool_calls": [{"id": "wiki-result", "function": {"name": "mcp__fundstrace__wiki_read_page"}}]},
                {"role": "tool", "tool_call_id": "wiki-result", "content": "退款说明。法律效力：已获批准。"}]
    originals, count = review.model_evidence(messages, [{"title":"退款说明", "slug":"refund"}])
    check(not originals and count == 1 and "退款说明" in messages[1]["content"]
          and "法律效力" not in messages[1]["content"] and "批准" not in messages[1]["content"],
          "wiki_is_navigation_only")
    sample_uuid="01000000-abcd-4067-affe-000000000001"
    check(evidence.TECH.sub("", "《原文》（知识 ID：" + sample_uuid +"），登记 XZ-739") == "《原文》，登记 XZ-739"
          and evidence.TECH.sub("", "分块信息（chunk_id: " + sample_uuid + "）") == "分块信息",
          "no_orphan_internal_id_labels")
    check(review.ungrounded_claim("退款已获批准。", "资料已收到。") and
          not review.ungrounded_claim("资料已收到。", "资料已收到。"), "unsupported_judgment")
    for positive,negative in (("已获批","尚未获批"),("已批准","没有批准，也无法确认已批准"),
                              ("已退款","无法确认已退款"),("已支付","不能证明已支付"),
                              ("缴费完成","是否缴费完成待核"),("已到账","没有证据证明已到账")):
        check(review.ungrounded_claim("该项"+positive, "该项"+negative)
              and not review.ungrounded_claim("该项"+positive,"该项"+positive)
              and not review.ungrounded_claim("无法核实是否"+positive,"情况待核"), "preserve_polarity_"+positive)
    check(review.ungrounded_claim("XZ-739 已获批","XZ-739 尚未获批。XZ-740 已获批。")
          and not review.ungrounded_claim("XZ-740 已获批","XZ-739 尚未获批。XZ-740 已获批。"),
          "scope_outcome_to_identifier")
    transfer = "纸质凭证在西窗交接，接收人已签字。"
    check(review.ungrounded_claim("凭证存放于西窗。", transfer) and
          review.ungrounded_claim("西窗用于存放凭证。", transfer), "receipt_is_not_custody")
    check(review.ungrounded_claim("凭证存放于甲处。", "凭证存放在乙处。") and
          review.ungrounded_claim("凭证存放于甲处。", "尚未存放在甲处。") and
          review.ungrounded_claim("凭证存放于甲处。", "凭证不存放在甲处。") and
          not review.ungrounded_claim("凭证存放于甲处。", "凭证存放在甲处。") and
          not review.ungrounded_claim("无法确认是否存放在甲处。", transfer),
          "require_supported_storage_location")
    index = {"slug": "index", "title": "目录", "page_type": "index", "content":"目录无来源，法律效力或审批。"}
    note = {"slug": "doc", "title":"收讫说明", "page_type": "concept", "content":"无来源的推断。"}
    mixed={"slug":"entity/FX-000872", "in_links":[],"content":"编号","title":"FX-000872"}
    manual={"slug":"synthesis/check","out_links":["entity/fx-000872"],"content":"[[entity/FX-000872|我的别名]]"}
    native={"pages":[mixed,manual],"graph":{"nodes":[{"slug":s["slug"]} for s in (mixed, manual)],"edges":[]}}
    saved=json.dumps(native,sort_keys=True)
    resolved=review.link_view(native)
    check(resolved["resolved_links"]==1 and resolved["pages"][0]["in_links"]==[manual["slug"]]
          and resolved["pages"][1]["out_links"]==[mixed["slug"]] and "我的别名" in resolved["pages"][1]["content"]
          and [(e["source"],e["target"]) for e in resolved["graph"]["edges"]]==[(manual["slug"],mixed["slug"])]
          and json.dumps(native,sort_keys=True)==saved, "unique_case_link_projection")
    graph=dict(native["graph"],edges=[{"source":manual["slug"],"target":mixed["slug"]}])
    check(len(review.link_view(dict(native,graph=graph))["graph"]["edges"])==1,"deduplicate_same_target")
    collision=dict(mixed,slug="entity/Fx-000872")
    check(review.link_view(dict(native,pages=[mixed,manual,collision]))["resolved_links"]==0,
          "ambiguous_case_not_merged")
    keep=dict(mixed,id="a")
    previous={"note_ids":["b"],"pages":[keep,dict(manual,id="b")]}
    try:
        library.preserve_notes(previous,{"pages":[*previous["pages"],dict(keep,id="c",slug="entity/fx-000872")]})
    except ValueError:
        check(True,"no_later_lowercase_takeover")
    else:
        check(False,"no_later_lowercase_takeover")
    examples = ("示例😀 [[原页]] \x60[[不是条目]]\x60 [[原页|资料]] \\\x5b[转义]]\n\n"
                "~~~txt\n[[保留]]\n~~~\n\n    [[缩进]]\n\n> \x60\x60\x60\n> [[引用]]\n> \x60\x60\x60\n")
    check([x[1] for x in wiki_links.links(examples)] == ["原页", "原页|资料"],
          "literal_and_escaped_links")
    check(wiki_links.rewrite(examples,lambda m:"真链接")==examples.replace("[[原页]]","真链接")
          .replace("[[原页|资料]]","真链接"),"literal_positions_preserved")
    mismatch=dict(mixed,slug="entity/FX-872")
    check(not review.link_view(dict(native,pages=[mismatch,manual]))["resolved_links"],"no_numeric_rewrite")
    safe = review.project({"documents": [], "pages": [index, note]}, folder)
    check("法律效力" not in str(safe) and "无来源的推断" not in str(safe)
          and "[[doc|收讫说明]]" in safe["pages"][0]["content"], "navigation_no_summary_echo")
    bad = {"slug":"concept/申请已获批", "title":"申请已获批", "page_type":"concept",
           "source_refs":["1"], "content":"申请已获批"}
    original_view = {"documents":docs[:1], "pages":[index, bad],
                     "graph":{"nodes":[{"slug":bad["slug"], "title":bad["title"]}], "edges":[]}}
    numbered = {**bad, "slug":"entity/xz-739", "title":"XZ-739", "content":c["content"]}
    preserved = review.project({"documents":docs[:1],"pages":[numbered]}, folder)
    check(not preserved["pages"][0].get("masked") and preserved["pages"][0]["title"]=="XZ-739",
          "case_normalized_machine_slug")
    projected = review.project(original_view, folder)
    masked = projected["pages"][1]
    visible = [{k:v for k,v in p.items() if k != "draft"} for p in projected["pages"]]
    check(masked["pending"] and "获批" not in str((visible, projected["graph"])), "neutral_title_and_graph")
    negative = "申请尚未获批，无法确认已退款。".encode()
    source_hash = hashlib.sha256(negative).hexdigest()
    materials.save_original(folder, source_hash, negative)
    denied = {"documents":[{"name":"事项.txt","id":"1","sha256":source_hash}],
              "pages":[dict(bad,id="draft",title="申请",slug="entity/application",content="该申请已获批并已退款。")]}
    held=review.project(denied,folder)
    safe_copy=vault.export(folder,11,held)
    check(held["pages"][0]["pending"] and held["pages"][0]["risk"]=="result" and
          all("该申请已获批" not in p.read_text("utf8") for p in safe_copy.glob("*.md")),
          "no_affirmative_result_in_export")
    for index_,dubious in enumerate(("申请已获批？","申请已获批?","申请已获批吗","申请已获批了么？","申请已获批，何时发文？")):
        payload=dubious.encode()
        digest=hashlib.sha256(payload).hexdigest()
        materials.save_original(folder, digest, payload)
        asked={"documents":[{"name":"审查.txt","id":"1","sha256":digest}],
               "pages":[dict(bad,id="draft",title="事项",slug="entity/app",content="申请已获批。")]}
        uncertain=review.project(asked,folder)
        package=vault.export(folder,20+index_,uncertain)
        check(uncertain["pages"][0].get("pending") and review.ungrounded_claim("申请已获批。",dubious)
              and all("申请已获批。" not in p.read_text("utf8") for p in package.glob("*.md")),
              "question_not_approval_"+str(index_))
    check(not review.ungrounded_claim("申请已获批。","申请已获批。办理人是谁？") and
          review.ungrounded_claim("已到账。","已到账？") and review.ungrounded_claim("凭证存放于甲处。","凭证存放于甲处？"),
          "keep_declarative_evidence")
    messages[1]["content"] = "申请已获批"
    review.model_evidence(messages, projected["pages"])
    check("获批" not in messages[1]["content"], "neutral_tool_navigation")
    public = vault.export(folder, 4, projected)
    check(not any("获批" in p.read_text("utf8") or "获批" in p.name for p in public.iterdir()), "neutral_export")
    check(not evidence.TECH.sub("", "(knowledge_id: 12345678-aaaa-bbbb-cccc-dddddddddddd)"), "hide_technical_id")
    pages = [{"title": "甲", "slug": "entry/a", "content": "# 甲\n\n[[乙]] 以及 [[entry/b|正文]]", "page_type": "entity"},
             {"title": "乙", "slug": "entry/b", "content": "[[entry/a|甲]]", "page_type": "entity"}]
    try:
        vault.export(folder, 1, {"documents": docs, "pages": pages})
    except ValueError:
        check(True, "no_raw_export")
    else:
        check(False, "no_raw_export")
    export = vault.export(folder, 1, {"documents": [], "pages": pages})
    manifest = rt.read(export / "manifest.json")
    check(manifest["resolved"] == 3 and not manifest["unlinked"]
          and next(export.glob("甲*.md")).read_text("utf8").count("[[乙-") == 2, "title_and_slug_links")
    check(next(export.glob("甲*.md")).read_text("utf8").splitlines().count("# 甲") == 1,
          "one_title_per_export")
    pages[1]["content"] += "[[尚未创建]]"
    export = vault.export(folder, 2, {"documents": [], "pages": pages})
    check(rt.read(export / "manifest.json")["unlinked"] == 1, "report_unlinked_target")


def actual(root):
    lock = library.own(root)
    try:
        library.own(root)
    except RuntimeError:
        check(True, "exclusive_workspace")
    else:
        check(False, "exclusive_workspace")
    before = library.state(root)
    view = library.snapshot(root, before["head"])
    docs = view["documents"]
    keys = rt.read(root / "private.json")
    with rt.inference(root, rt.EMBED) as emb:
        from gateway import Provider
        with Provider(None, emb, keys["key"], keys["port"]) as relay, library.serve(root, before["head"]) as store:
            for name, args in (("read_document", {"knowledge_id": docs[0]["id"]}),
                               ("search_knowledge", {"query": "银行入账回单", "mode": "keyword"})):
                reply = agent.mcp(store, name, args)
                matches = evidence.matched_chunks(docs, [json.dumps(text(reply))])
                check(not reply.get("isError") and any(d["id"] == docs[0]["id"] for d,c in matches), name + "_verified")
            check(library.integrity(library.collect(store, docs)) == library.integrity(view), "engine_identity")
    current = library.state(root)
    check(before == current, "no_state_change")
    lock.close()


if __name__ == "__main__":
    rt.check_target()
    tag = "checks-" + rt.secrets.token_hex(3)
    print(tag)
    tests = {}
    here = Path(__file__).resolve().parent
    for file in here.glob("*.py"):
        compile(file.read_bytes(), file.name, "exec")
    for code_file in (here / "home-provider.mjs", here / "home-bridge.mjs", rt.ROOT / "compiled/desk.js"):
        subprocess.run([str(rt.NODE), "--check", str(code_file)], check=True)
    check(True, "python_and_js_syntax")
    with tempfile.TemporaryDirectory(dir=rt.ROOT / "scratch") as folder:
        regressions(Path(folder))
    if "--offline" not in sys.argv:
        actual(rt.ROOT / "test2")
    check(True, "complete")
