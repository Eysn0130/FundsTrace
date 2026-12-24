"""Synthetic local claims at the answer, page, revision and export boundaries."""
import json
import re

import pytest

from app import paths as app_paths
from app.services.knowledge import engine, library, lookup, paths, service
from knowledge_fixtures import document
from test_knowledge_amount_roles import check
from test_knowledge_citation_binding import split_doc, verify
from test_knowledge_service import Models, bind, kb
from test_knowledge_wiki_edit import HEAD, ORIGINAL, change, desk, old_edition, post, publish, row


def table(*rows):
    return "\n".join("| " + " | ".join(cells) + " |" for cells in
                     (rows[0], ["---"] * len(rows[0]), *rows[1:]))


@pytest.mark.parametrize("tail,false_value,true_value", [
    ("万元。", "1元", "10000元"),
    ("亿元。", "1元", "100000000元"),
    ("元，尚待核实。", "1元", None),
])
def test_truncated_amount_is_never_a_smaller_sum(tmp_path, tail, false_value, true_value):
    prefix = "合成采购清单列明如下：" + "".join(f"采购项目{i:04d}，" for i in range(1, 328))
    for i, pad in enumerate((prefix, prefix[11:]), 1):
        text = pad + "合同001金额人民币1" + tail + "附件清单，" * 200
        doc = document(tmp_path, i, "清单.txt", text.encode())
        first = doc["chunks"][0]
        assert first["content"].endswith("人民币1" if i == 1 else tail)
        for amount in (false_value, true_value) if true_value else (false_value,):
            ok = i == 2 and amount == true_value
            verify(tmp_path, [doc], [(doc, first)], "合同001金额？", f"合同001金额人民币{amount}。",
                   answer_ok=False, page_ok=ok)  # The answer leaves out the rest of that sentence.


@pytest.mark.parametrize("header,original,value", [
    ("价款（含税，元）", "含税价款100元", "100"),
    ("金额（人民币，元）", "金额100元", "100"),
    ("实付金额 (万元, 含税)", "已支付100元", "0.01"),
    ("已支付金额（含税，美元）", "已支付100美元", "100"),
    ("支付金额（含税，美元）", "支付金额100美元", "100"),
])
def test_money_column_keeps_its_own_header_and_scale(tmp_path, header, original, value):
    doc = document(tmp_path, 1, "明细.txt", f"合同001{original}。合同002金额900元。".encode())
    for cell in (value, "900", "9?00", "九百元"):
        claim = table([header, "合同编号"], [cell, "001"])
        check(tmp_path, doc, "", claim, cell == value)
    material = table(["合同编号", header], ["001", value], ["002", "900"])
    doc = document(tmp_path, 2, "明细.md", material.encode())
    check(tmp_path, doc, "", f"合同001{original}。", True)
    check(tmp_path, doc, "", "合同001金额900元。", False)
    if header.startswith("支付金额"):
        # A payment field alone does not certify completion.
        check(tmp_path, doc, "", "合同001已支付100美元。", False)


@pytest.mark.parametrize("position", [0, 1, 2])
@pytest.mark.parametrize("parts", [False, True])
def test_table_cites_the_part_for_each_row(tmp_path, position, parts):
    items = ["合同001金额100元。", "合同002金额900元。"]
    if parts:
        doc = split_doc(tmp_path, first=items[0], last=items[1])
        docs = [doc]
        labels = [part["engine_name"] for part in doc["parts"]]
    else:
        labels = ["甲.txt", "乙.txt"]
        docs = [document(tmp_path, i, label, items[i].encode()) for i, label in enumerate(labels)]
    chunks = [(doc, c) for doc in docs for c in doc["chunks"]]
    for swap in (True, False):
        rows = [["合同编号", "金额（元）"], ["001", "100"], ["002", "900"]]
        for cells, label in zip(rows, ["资料来源"] + [f"《{s}》" for s in (labels[::-1] if swap else labels)]):
            cells.insert(position, label)
        bordered = table(*rows)
        for claim in (bordered, "\n".join(line.strip("| ") for line in bordered.splitlines())):
            shown = claim
            if parts:
                for label in labels:
                    shown = shown.replace(label, doc["name"])
            verify(tmp_path, docs, chunks[::-1], "合同001和合同002的金额？", claim,
                   answer_ok=not swap, page_ok=not swap, displayed=shown)


@pytest.mark.parametrize("suffix,paid", [
    ("", 20), ("，已更正为80元", 80), ("，支付金额已更正为80元", 80),
    ("，支付金额更正后为80元", 80), ("，支付金额更正为待核", None),
    ("，退款金额更正为80元", 20), ("，合同002支付金额更正为80元", 20),
    ("。合同001支付金额已更正为80元", 80), ("，支付金额更正为80元，尚待核实", None),
    ("。合同001已更正为80元", 80), ("，合同价款更正为80元", 20),
])
def test_correction_preserves_the_payment_role(tmp_path, suffix, paid):
    doc = document(tmp_path, 1, "付款.txt", f"合同001已支付20元{suffix}。".encode())
    for amount in (20, 80):
        # With a refund in the same sentence, an answer that leaves it out lists the original.
        verify(tmp_path, [doc], [(doc, doc["chunks"][0])], "合同001已支付多少？", f"合同001已支付{amount}元。",
               answer_ok=amount == paid and "退款" not in suffix, page_ok=amount == paid)


@pytest.mark.parametrize("statement", [
    "合同001币种为{}", "合同001的币种是{}", "合同001金额100元，币种：{}",
    "合同001币种为{}，金额100元", "合同001金额100元（{}）", "合同001金额100元（币种：{}）",
    "合同001金额100元 币种：{}", "合同001币种为{} 金额100元",
    table(["合同编号", "币种"], ["001", "{}"]),
])
def test_currency_is_a_claim_even_without_a_value(tmp_path, statement):
    doc = document(tmp_path, 1, "清单.txt", "合同001金额人民币100元。合同002金额900美元。".encode())
    for currency in ("人民币", "美元"):
        check(tmp_path, doc, "合同001的币种是什么？", statement.format(currency), currency == "人民币")


@pytest.mark.parametrize("raw", ["合同001金额100。", "合同001金额100元，币种美元。",
                                 "合同001币种为美元。合同001金额100元。"])
def test_absent_or_conflicting_currency_cannot_prove_a_currency(tmp_path, raw):
    doc = document(tmp_path, 1, "清单.txt", (raw + "合同002金额900美元。").encode())
    for claim in ("合同001币种为人民币。", "合同001币种为美元。", "合同001金额100元。"):
        check(tmp_path, doc, "", claim, False)


def test_cell_currency_never_overrides_a_header_and_vice_versa(tmp_path):
    doc = document(tmp_path, 1, "清单.txt", "合同001金额100元。合同002金额100美元。".encode())
    for header, cell, ok in [
        ("金额（元）", "USD 100", False), ("金额（美元）", "人民币100", False),
        ("金额（万元）", "人民币0.01", True), ("金额（万元）", "人民币100", False),
        ("金额（分）", "100", False), ("金额（万元）", "100元", False),
        ("金额（元）", "100万", False), ("金额（元）", "100.00", True),
    ]:
        check(tmp_path, doc, "", table(["合同编号", header], ["001", cell]), ok)


def test_a_reservation_belongs_to_the_local_amount(tmp_path):
    source = "合同001金额100元，合同002金额900元，尚待核实。合同003已支付20元，仍有误。"
    doc = document(tmp_path, 1, "清单.txt", source.encode())
    chunks = [(doc, doc["chunks"][0])]
    # An answer that leaves out "尚待核实" lists the original, whichever amount it is about.
    verify(tmp_path, [doc], chunks, "", "合同001金额100元。", answer_ok=False, page_ok=True)
    check(tmp_path, doc, "", "合同002金额900元。", False)
    check(tmp_path, doc, "", "合同003已支付20元。", False)
    raw = table(["合同编号", "金额（元）", "备注"], ["001", "100", "待核"], ["002", "900", ""])
    doc = document(tmp_path, 2, "清单.md", raw.encode())
    check(tmp_path, doc, "", "合同001金额100元。", False)
    check(tmp_path, doc, "", "合同002金额900元。", True)


def test_explicit_row_currency_can_supply_a_missing_unit_only_locally(tmp_path):
    source = "合同001币种为美元，金额100。合同002金额100。"
    doc = document(tmp_path, 1, "明细.txt", source.encode())
    check(tmp_path, doc, "", "合同001金额100美元。", True)
    check(tmp_path, doc, "", "合同002金额100美元。", False)
    check(tmp_path, doc, "", "合同001金额100元。", False)
    doc = document(tmp_path, 2, "补充.txt", "合同001币种为美元或人民币。".encode())
    check(tmp_path, doc, "", "合同001币种为美元。", False)


def test_currency_only_and_corrected_history_are_not_generic_amounts(tmp_path):
    source = "合同001已支付20元，支付金额已更正为80元。合同002币种为美元。"
    doc = document(tmp_path, 1, "说明.txt", source.encode())
    for claim, ok in [
        ("合同001已支付20元，支付金额已更正为80元。", True),
        ("合同001已支付30元，支付金额已更正为80元。", False),
        ("合同001更正前的支付金额为20元。", True), ("合同001更正后的支付金额为20元。", False),
        ("合同001更正后的支付金额为80元。", True), ("合同001的支付币种是美元。", False),
        ("合同002币种为美元。", True), ("合同002金额80美元。", False),
    ]:
        check(tmp_path, doc, "", claim, ok)


def test_only_verified_table_can_be_saved_restored_and_exported(desk):
    client, window, _, view = desk
    root = paths.case_root("7")
    folder = root / HEAD
    docs = [document(folder, 3, "甲.txt", "合同001已支付20元，支付金额已更正为80元。".encode()),
            document(folder, 4, "乙.txt", "合同002已支付900美元。".encode())]
    view["documents"].extend(docs)
    view["pages"][-1].update(source_refs=[d["id"] for d in docs],
                              chunk_refs=[d["chunks"][0]["id"] for d in docs])
    for path in ("view.json", "data/native.json"):
        engine.write(folder / path, view)
    initial = bind(client, window, request=3).json()
    correct = table(["合同编号", "资料来源", "支付金额", "币种"],
                    ["001", "《甲.txt》", "80", "人民币"], ["002", "《乙.txt》", "900", "美元"])
    bad = [correct.translate(str.maketrans("甲乙", "乙甲")), correct.replace("80", "20"),
           correct.replace("人民币", "美元"), "合同001的支付币种是美元。"]
    saved = publish(client, initial, **change(initial, correct, "other"))
    pointer = library.state(root)
    for claim in bad:
        assert post(client, saved, "note", **change(saved, claim, "other")).status_code == 400
        assert library.state(root) == pointer
    original = publish(client, saved, wiki=True, id="other", version=2, restore=1)
    restored = publish(client, original, wiki=True, id="other", version=3, restore=2)
    assert row(restored, "other")["content"] == correct
    assert lookup.wiki_page("7", "Topic")["content"] == "整理说明"
    assets = paths.web_assets()
    for name in ("marked.umd.js", "MARKED-LICENSE"):
        (assets / name).write_bytes((app_paths.ROOT / "static/knowledge" / name).read_bytes())
    for name in ("reader.js", "reader.css", "inter.woff2", "THIRD_PARTY_NOTICES.txt"):
        (assets / name).write_bytes(b"synthetic")
    markdown = root / post(client, restored, "export").json()["folder"]
    md = "\n".join(path.read_text("utf8") for path in markdown.glob("*.md"))
    html = (root / post(client, restored, "export", reader=True).json()["folder"]).read_text("utf8")
    snapshot = json.loads(re.search(r'<script id="snapshot" type="application/json">(.*?)</script>', html)[1])
    assert row({"view": snapshot["views"][0]}, "other")["content"] == correct and correct in md
    assert all(text not in md and text not in html for text in bad)
    client.service.close()
    fresh = service.KnowledgeService(client.service.engine, Models(), client.service.case_lookup)
    try:
        token = re.fullmatch(r'window\.FTKB="([0-9a-f]{32})";', fresh.open_page())[1]
        opened = fresh.bind({"window": token, "generation": 0, "request": 1, "case": "7"})
        assert row(opened, "other")["content"] == correct
    finally:
        fresh.close()


def test_a_legacy_wrong_table_cannot_reenter_through_history(desk):
    client, window, _, _ = desk
    bad = table(["合同编号", "金额（人民币，元）"], ["001", "900"], ["002", "900"])
    folder = old_edition(desk, content=bad + "\n\n[[Topic|关联页]]")
    snapshot = (folder / "view.json").read_bytes()
    current = bind(client, window, request=3).json()
    assert row(current)["content"] == ORIGINAL
    restored = publish(client, current, wiki=True, id="p-guide", version=2, restore=1)
    history = post(client, restored, "versions", id="p-guide").json()["versions"]
    assert history[1]["pending"] and not history[1].get("restorable") and bad not in history[1]["content"]
    assert post(client, restored, "note", wiki=True, id="p-guide", version=3, restore=2).status_code == 400
    assert (folder / "view.json").read_bytes() == snapshot
