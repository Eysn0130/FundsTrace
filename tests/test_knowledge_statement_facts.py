"""Check the same visible statement in answers, generated pages and published revisions."""
import json
import re

import pytest
from knowledge_fixtures import SECOND, document, record_only
from test_knowledge_amount_roles import check
from test_knowledge_citation_binding import verify
from test_knowledge_service import Models, bind, kb
from test_knowledge_wiki_edit import change, desk, post, publish, row

from app import paths as app_paths
from app.services.knowledge import library, lookup, paths, service


@pytest.mark.parametrize("original,correct,incorrect", [
    ("100元", "*100* 元", "*900* 元"),
    ("100元", "_100_ 元", "_900_ 元"),
    ("100元", "人民币壹佰元整", "人民币玖佰元整"),
    ("一百元", "**100** 元", "九百元"),
    ("100元", "+ 100元", "- 100元"),
    ("-100元", "− *100* 元", "＋ 100元"),
    ("-100元", "负 人民币 壹佰元整", "人民币壹佰元整"),
    ("8600.05元", "捌仟陆佰元零伍分", "捌仟陆佰元伍角"),
    ("100.05元", "壹佰元零伍分", "壹佰元整"),
    ("100元", "人民币100元", "人民币壹佰佰元整"),
    ("100元", "人民币100元", "人民币壹佰元伍角叁"),
    ("100元", "人民币100元", "人民币9百元"),
    ("100元", "人民币100元", "玖佰"),
    ("100元", "100元（大写壹佰元整）", "100元（大写玖佰元整）"),
    ("100元", "***100*** 元", "-- 100元"),
    ("100元", "100元", "100元九分"),
    ("100元", "壹佰元整", "人民币X元"),
    ("12345.67元", "壹万贰仟叁佰肆拾伍元陆角柒分", "壹万贰仟叁佰肆拾伍元陆角捌分"),
])
def test_visible_value_is_bound_to_its_own_record(tmp_path, original, correct, incorrect):
    source = f"合同 AA-100，金额{original}。合同 BB-200，金额900元。"
    doc = document(tmp_path, 1, "合同.txt", source.encode())
    for value, allowed in ((correct, True), (incorrect, False)):
        check(tmp_path, doc, "合同 AA-100 的金额是多少？", f"合同 AA-100 的金额为{value}。", allowed)


def test_markdown_amount_column_retains_the_header_unit_and_row_identifier(tmp_path):
    doc = document(tmp_path, 1, "金额.txt", "合同001金额100元。合同002金额900元。".encode())
    for unit, value, allowed in (("元", "*100*", True), ("美元", "100", False), ("元", "900", False)):
        claim = f"合同001，金额见下表：\n\n| 编号 | 金额（{unit}） |\n| --- | --- |\n| 001 | {value} |"
        check(tmp_path, doc, "合同001的金额？", claim, allowed)


@pytest.mark.parametrize("text,allowed", [
    ("退款已入账", False), ("退款已经到账", False), ("退款已成功入账", False),
    ("退款入账成功", False), ("已收到退款", False), ("已收款", False),
    ("退款已确认入账", False), ("已收到该笔退款", False), ("退款未实际到账", False),
    ("退款已*入账*", False), ("退款尚未入账", False),
    ("无法确认是否已入账", True), ("不能确认退款已到账", True),
])
def test_application_or_missing_receipt_cannot_prove_payment(tmp_path, text, allowed):
    doc = document(tmp_path, 1, *SECOND)
    check(tmp_path, doc, "登记编号 QH-RX-739 是否到账？", f"登记编号 QH-RX-739 {text}。", allowed)


@pytest.mark.parametrize("material", ["退款申请", "退款通知", "退款回单"])
def test_receiving_paperwork_is_not_receiving_money(tmp_path, material):
    source = f"合同K7已收到{material}。"
    doc = document(tmp_path, 1, "申请.txt", source.encode())
    # Paperwork is not a payment, so an answer about it lists the original.
    verify(tmp_path, [doc], [(doc, doc["chunks"][0])], "合同K7的情况？", source, answer_ok=False, page_ok=True)
    check(tmp_path, doc, "合同K7的情况？", "合同K7退款已入账。", False)


@pytest.mark.parametrize("source,claim,allowed", [
    ("已入账", "已到账", True), ("已到账", "已入账", True),
    ("尚未入账", "尚未到账", True), ("尚未到账", "已入账", False),
    ("已入账", "尚未到账", False), ("未收到退款", "已收到退款", False),
    ("已到账，尚未核实", "已到账", False), ("已入账的说法未获证实", "已入账", False),
    ("未能确认已入账", "已到账", False), ("不能证明已到账", "已到账", False),
    ("已入账。合同001尚未到账", "已到账", False),
])
def test_arrival_polarity_and_uncertainty(tmp_path, source, claim, allowed):
    doc = document(tmp_path, 1, "进度.txt", f"合同001{source}。".encode())
    check(tmp_path, doc, "合同001是否到账？", f"合同001{claim}。", allowed)


@pytest.mark.parametrize("source,claim,allowed", [
    ("退款已到账12元", "退款已入账12元", True), ("退款已到账12元", "退款已入账21元", False),
    ("金额100元，已到账20元", "金额100元。该笔款项已入账", False),
    ("金额100元，已到账20元", "已入账20元", True),
    ("金额100元，已到账20元", "金额100元，已入账20元", True),
    ("金额100元", "没有记载金额", False),
])
def test_arrival_amount_and_nominal_amount_are_distinct(tmp_path, source, claim, allowed):
    doc = document(tmp_path, 1, "回单.txt", f"合同001{source}。".encode())
    check(tmp_path, doc, "合同001的情况？", f"合同001{claim}。", allowed)


@pytest.mark.usefixtures("record_only")
def test_a_missing_amount_belongs_to_its_record(tmp_path):
    doc = document(tmp_path, 1, "回单.txt", "合同001未记载金额。".encode())
    check(tmp_path, doc, "合同001的情况？", "合同001没有记载金额。", True)


def test_a_result_cannot_choose_between_two_possible_antecedents(tmp_path):
    source = "合同A金额100元，合同B金额900元。合同B已到账。"
    doc = document(tmp_path, 1, "两笔.txt", source.encode())
    prefix = "合同A金额100元，合同B金额900元。"
    for owner, allowed in (("该笔款项", False), ("合同A", False), ("合同B", True)):
        check(tmp_path, doc, "合同A与合同B的情况？", prefix + owner + "已入账。", allowed)


@pytest.mark.parametrize("first,second", [("AA-100", "BB-200"), ("合同001", "合同002"), ("合同甲字第11号", "合同乙字第12号")])
@pytest.mark.parametrize("continuation", ["，已入账", "。该笔款项已到账", "。已入账"])
def test_result_refers_to_the_same_record(tmp_path, first, second, continuation):
    claim = f"{first} 金额100元{continuation}。"
    for index, owner in enumerate((second, first), 1):
        source = f"{first} 金额100元，{second} 金额900元。{owner} 已到账。"
        doc = document(tmp_path, index, "回单.txt", source.encode())
        check(tmp_path, doc, f"{first} 金额？", claim, owner == first)


@pytest.mark.parametrize("payment,allowed", [
    ("甲方已支付12元给乙方", True), ("甲方向乙方已支付12元", True),
    ("甲方已向乙方支付12元", True), ("乙方已向甲方支付12元", False),
    ("已向乙方支付12元", True), ("已向甲方支付12元", False),
    ("已支付12元，收款人为乙方", True), ("收款人为乙方，已支付12元", True),
    ("已支付12元，付款人为甲方，收款人为乙方", True),
    ("已支付12元，收款人：乙方，付款人：甲方", True),
    ("乙方已支付12元给甲方", False), ("甲方向丙方已支付12元", False),
    ("已支付12元，收款人为丙方", False), ("收款人为丙方，已支付12元", False),
    ("已支付12元，付款人为乙方", False), ("已支付12元，收款人为甲方，付款人为乙方", False),
    ("甲方已支付12元给乙方，收款人为丙方", False), ("甲方已支付12元，收款人为乙方", True),
    ("已支付12元，实际收款人为丙方", False), ("已支付12元，实际收款人为乙方", True),
    ("已支付12元，付给丙方", False), ("已支付12元。收款人为乙方", True),
    ("已支付12元。收款人为丙方", False),
])
def test_payment_direction_is_independent_of_word_order(tmp_path, payment, allowed):
    doc = document(tmp_path, 1, "支付.txt", "合同K7，甲方已支付12元给乙方。".encode())
    check(tmp_path, doc, "合同K7已支付多少？", f"合同K7{payment}。", allowed)


def test_same_payment_must_supply_both_parties_and_amount(tmp_path):
    source = "合同K7已支付12元，付款人为甲方，收款人为乙方。合同K7已支付21元，付款人为丙方，收款人为丁方。"
    doc = document(tmp_path, 1, "清单.txt", source.encode())
    for payer, payee, value, allowed in (("甲方", "乙方", 12, True), ("丙方", "丁方", 21, True),
                                        ("甲方", "丁方", 12, False), ("丙方", "丁方", 12, False)):
        check(tmp_path, doc, "合同K7已支付多少？", f"合同K7{payer}已支付{value}元给{payee}。", allowed)


def test_rejected_drafts_do_not_reach_history_reopen_or_exports(desk):
    client, window, initial, _ = desk
    key = "other"
    correct = "登记编号 QH-RX-739 的申请金额为 *8600* 元。无法确认是否已入账。"
    invalid = ["登记编号 QH-RX-739 的申请金额为 *9600* 元。",
               "登记编号 QH-RX-739 的申请金额为人民币玖仟陆佰元整。",
               "登记编号 QH-RX-739 退款已入账。"]
    saved = publish(client, initial, **change(initial, correct, key))
    root = paths.case_root("7")
    pointer = library.state(root)
    for stamp, text in enumerate(invalid, 1):
        fields = change(saved, text, key)
        assert post(client, saved, "draft", draft=fields, request=2, stamp=stamp).status_code == 200
        response = post(client, saved, "note", **fields)
        assert response.status_code == 400 and "原件" in response.json()["detail"]
        assert library.state(root) == pointer
    again = bind(client, window, request=3).json()
    assert row(again, key)["content"] == correct and again["draft"]["content"] == invalid[-1]
    assert lookup.wiki_page("7", "Topic")["content"] == "整理说明"
    assert post(client, again, "draft", draft=None, request=3, stamp=4).status_code == 200
    restored = publish(client, again, wiki=True, id=key, version=2, restore=1)
    assert row(restored, key)["content"] == "整理说明"
    revised = publish(client, restored, wiki=True, id=key, version=3, restore=2)
    assert row(revised, key)["content"] == correct
    assets = paths.web_assets()
    for name in ("marked.umd.js", "MARKED-LICENSE"):
        (assets / name).write_bytes((app_paths.ROOT / "static/knowledge" / name).read_bytes())
    for name in ("reader.js", "reader.css", "inter.woff2", "THIRD_PARTY_NOTICES.txt"):
        (assets / name).write_bytes(b"synthetic")
    markdown = root / post(client, revised, "export").json()["folder"]
    md = "\n".join(path.read_text("utf8") for path in markdown.glob("*.md"))
    html = (root / post(client, revised, "export", reader=True).json()["folder"]).read_text("utf8")
    snapshot = json.loads(re.search(r'<script id="snapshot" type="application/json">(.*?)</script>', html)[1])
    assert row({"view": snapshot["views"][0]}, key)["content"] == correct and correct in md
    assert all(bad not in md and bad not in html for bad in invalid)
    client.service.close()
    fresh = service.KnowledgeService(client.service.engine, Models(), client.service.case_lookup)
    try:
        token = re.fullmatch(r'window\.FTKB="([0-9a-f]{32})";', fresh.open_page())[1]
        reopened = fresh.bind({"window": token, "generation": 0, "request": 1, "case": "7"})
        assert row(reopened, key) == row(revised, key)
        history = fresh.versions({"case": "7", "scope": "case", "session": reopened["session"],
                                  "seq": reopened["seq"], "page_binding": reopened["page_binding"], "id": key})
        assert [entry["content"] for entry in history["versions"]] == [correct, "整理说明", correct, "整理说明"]
    finally:
        fresh.close()
