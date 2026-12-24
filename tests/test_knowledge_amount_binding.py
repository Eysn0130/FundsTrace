"""Synthetic original, actual retrieval and Wiki review must agree on the same record."""
import pytest
from knowledge_fixtures import document, page, record_only
from test_knowledge_projection import HEAD, _reply, assets, workspace

from app.services.knowledge import evidence, library, offline, review, vault

pytestmark = pytest.mark.usefixtures("record_only")


def check(tmp_path, source, question, claim, hold):
    doc = document(tmp_path, 1, "合同.txt", source.encode())
    proof = [_reply(doc, doc["chunks"][0])]
    answer, refs, blocked = evidence.verified_answer(tmp_path, [doc], proof, question, claim)
    assert (blocked, review.ungrounded_claim(claim, source, question)) == (hold, hold)
    assert (answer != claim) is hold
    if not hold:
        assert refs == [doc["id"]]


@pytest.mark.parametrize("target,other", [
    ("AA-100", "BB-200"), ("20260101", "20260102"), ("HT202601", "HT202602"),
    ("A-100", "B-200"), ("甲字第11号", "乙字第12号"), ("000123", "123"), ("A", "B"),
])
@pytest.mark.parametrize("target_record,other_value,claimed,hold", [
    ("未记载金额", 900, "900元", True),
    ("金额100元", 900, "100元", False),
    ("金额100元", 900, "900", True),
    (None, 900, "900元", True),
    ("金额100元", 100, "100元", False),
    ("金额100元", 900, "900元", True),
    ("金额100元", 900, "100", True),
])
def test_contract_amount(tmp_path, target, other, target_record, other_value, claimed, hold):
    source = f"合同 {other}，金额{other_value}元。"
    if target_record:
        source = f"合同 {target}，{target_record}。\n" + source
    statement = f"合同 {target} 的金额为{claimed}。"
    check(tmp_path, source, f"合同 {target} 的金额是多少？", statement, hold)
    # Page review has no question to supply an identifier.
    assert review.ungrounded_claim(statement, source) is hold


@pytest.mark.parametrize("source,claim,hold", [
    ("合同001，金额100元，合同002，金额900元。", "合同001金额100元。", False),
    ("合同001，金额100元，合同002，金额900元。", "合同001金额900元。", True),
    ("合同001金额100元 合同002金额900元。", "合同002金额900元。", False),
    ("合同001与合同002合计金额900元。", "合同001金额900元。", True),
    ("合同001与002合计金额900元。", "合同001金额900元。", True),
    ("合同001，其他合同金额900元。", "合同001金额900元。", True),
    ("合同A—200金额900元。", "合同A—100金额900元。", True),
    ("有关合同甲字第11号金额100元。", "合同甲字第11号金额100元。", False),
    ("合同001，未记载金额。\n金额900元。", "合同001金额900元。", True),
    ("合同001\n金额900元。", "合同001金额900元。", True),
    ("合同001。\n金额900元。", "合同001。金额900元。", True),
    ("001，金额900元。", "002，金额900元。", True),
    ("001，金额900元。002，金额100元。", "002，金额100元。", False),
    ("HT202601　金额900元。", "HT202602　金额900元。", True),
    ("HT202601　金额900元。", "HT202601金额900元。", False),
    ("金额900元。", "合同001金额900元。", True),
    ("合同001，金额100元。\n合同001，金额900元。", "合同001金额100元。", True),
    ("合同001，金额100元。\n合同001，金额100美元。", "合同001金额100元。", True),
    ("合同001，金额100美元，合同002，金额100元。", "合同001金额100元。", True),
    ("合同001，金额100美元，合同002，金额100元。", "合同001金额USD 100。", False),
    ("合同001，申请退款100元，已到账20元。", "合同001已到账100元。", True),
    ("合同001，申请退款100元，已到账20元。", "合同001已到账20元。", False),
    ("合同001，金额100元，合同002，已到账。", "合同001金额100元，已到账。", True),
    ("合同001，金额并非100元。", "合同001金额100元。", True),
    ("不能确认合同001金额100元。", "合同001金额100元。", True),
    ("合同001，金额100元，尚未确认。", "合同001金额100元。", True),
    ("合同001，金额未记载，另列900元。", "合同001金额900元。", True),
    ("合同001，金额100元。\n合同001，未记载金额。", "合同001金额100元。", True),
    ("合同001，金额未记载，合同002，金额900元。", "合同002金额900元。", False),
    ("合同001，签约日期20260101，金额100元，尚未到账。", "合同001金额100元。", False),
    ("合同001，登记日期2026年1月1日，金额100元。", "合同001金额100元。", False),
    ("合同001，登记日期2026年1月1日，金额100元。", "合同001申请金额100元。", True),
    ("合同001，退款时间20260101，金额100元。", "合同001退款100元。", True),
    ("合同 编号：0001，金额100元。", "合同0001金额100元。", False),
    ("合同001，金额100元，订单001已到账。", "合同001金额100元，已到账。", True),
    ("合同001，金额100元。", "合同001#2金额100元。", True),
    ("合同001，金额100元。", "合同001金额CNY100.00。", False),
    ("合同001，金额100元。", "合同001金额CAD100。", True),
    ("合同001，金额100元。", "合同001支付900。", True),
    ("合同001 USD 100。", "合同001金额100美元。", False),
    ("合同001，已支付20元，金额100元。", "合同001金额100元。", False),
    ("合同001，已支付20元，金额100元。", "合同001已支付100元。", True),
    ("合同001，没有支付100元。", "合同001支付100元。", True),
    ("合同001，金额100元尚未确认。", "合同001金额100元。", True),
    ("合同001，金额100元。\n合同001，金额不是100元。", "合同001金额100元。", True),
    ("合同001，金额100元。", "合同001金额并非100元。", True),
    ("合同001，金额100元。", "合同001和合同002金额100元。", True),
    ("合同001，金额100元。", "合同（编号不明）金额100元。", True),
    ("订单001，金额100元。", "合同001金额100元。", True),
    ("合同001，金额100元。", "合同001A金额100元。", True),
    ("合同001，金额100元。", "合同001金额100元。", False),
])
def test_subject_relation_and_counterevidence(tmp_path, source, claim, hold):
    check(tmp_path, source, "", claim, hold)


@pytest.mark.parametrize("source,question,claim,hold", [
    ("合同001金额100元，合同002金额900元。", "合同001的金额？", "100元。", False),
    ("合同001金额100元，合同002金额900元。", "合同001的金额？", "900元。", True),
    ("合同001金额100元，合同002金额900元。", "合同001的金额？", "合同002。金额100元。", True),
    ("合同001，申请退款100元，已到账20元。", "合同001申请和到账金额？", "合同001申请退款100元，已到账20元。", False),
    ("合同001，申请退款100元，已到账20元。", "合同001申请和到账金额？", "20元。", True),
    ("合同001金额100元。", "合同001的金额？", "100。", True),
    ("合同001金额100元。", "合同001的金额？", "合同900元。", True),
    ("合同001支付100元，退款20元。", "合同001的退款金额？", "合同001支付100元。", True),
    ("合同001支付100元，退款20元。", "合同001的退款金额？", "20元。", False),
    ("合同AA-100金额100元。", "合同aa-100金额？", "合同AA-100金额100元。", False),
    ("合同002金额900元。", "合同001的金额？", "合同002金额900元。", True),
    ("合同002金额900元。", "合同编号待核的金额？", "900元。", True),
    ("合同002金额900元。", "合同001和合同002的金额？", "900元。", True),
    ("合同001金额100元。", "合同001和002的金额？", "100元。", True),
    ("合同001金额100元，合同002金额900元。", "合同001和002的金额？", "合同001金额100元，合同002金额900元。", False),
    ("合同001，未记载金额。合同002，金额900元。", "", "金额900元。", True),
    ("签约日期20260101，合同20260102金额900元。", "合同20260101金额？", "900元。", True),
    ("合同20260101，签约日期2026-01-02，金额100元。", "合同20260101金额？", "100元。", False),
    ("2026年1月2日，合同HT202601金额100元。", "2026年1月2日合同HT202601金额？", "100元。", False),
    ("登记编号0001，原订单0002。\n本次退款申请登记的金额为100元。", "登记编号0001退款申请金额？", "登记金额100元。", False),
    ("登记编号0001，原订单0002。\n本次退款申请登记的金额为100元。", "原订单0002退款申请金额？", "登记金额100元。", True),
    ("登记编号0001。\n登记编号0002。\n本次登记金额100元。", "登记编号0001的申请金额？", "100元。", True),
    ("登记编号0001。\n\n本次登记金额100元。", "登记编号0001的申请金额？", "100元。", True),
    ("登记编号0001。\n合同002，未记载金额。\n本次登记金额100元。", "登记编号0001的申请金额？", "100元。", True),
    ("登记编号0001。合同0002。\n本次登记金额100元。", "登记编号0001申请金额？", "100元。", True),
])
def test_question_supplies_only_a_unique_target(tmp_path, source, question, claim, hold):
    check(tmp_path, source, question, claim, hold)


def test_amount_needs_the_cited_original_and_the_retrieved_record(tmp_path):
    first = document(tmp_path, 1, "甲.txt", "合同001，未记载金额。\n合同002，金额900元。".encode())
    second = document(tmp_path, 2, "乙.txt", "合同001，金额900元。".encode())
    question = "合同001的金额？"
    claim = "合同001金额900元。"
    # A flattened or mislabelled chunk cannot replace the physical row.
    first["chunks"][0]["content"] = claim
    proof = [_reply(first, first["chunks"][0])]
    assert evidence.verified_answer(tmp_path, [first], proof, question, claim)[2]
    proof.append(_reply(second, second["chunks"][0]))
    assert evidence.verified_answer(tmp_path, [first, second], proof, question, "《甲.txt》" + claim)[2]


@pytest.mark.parametrize("swap", [False, True])
def test_two_correct_amounts_cannot_cross_their_citations(tmp_path, swap):
    docs = [document(tmp_path, 1, "甲合同.txt", "合同001，金额100元。".encode()),
            document(tmp_path, 2, "乙合同.txt", "合同002，金额900元。".encode())]
    proof = [_reply(d, d["chunks"][0]) for d in docs]
    names = ["乙合同.txt", "甲合同.txt"] if swap else ["甲合同.txt", "乙合同.txt"]
    text = f"《{names[0]}》合同001金额100元。\n《{names[1]}》合同002金额900元。"
    question = "合同001和合同002的金额？"
    assert evidence.verified_answer(tmp_path, docs, proof, question, text)[2] is swap
    generated = page("p", "amount", "两份合同", "comparison", text, [d["id"] for d in docs])
    projected = review.project({"documents": docs, "pages": [generated]}, tmp_path)
    assert bool(projected["pages"][0].get("excerpt")) is swap
    titled = {**generated, "title": text.splitlines()[0], "content": "两份合同"}
    projected = review.project({"documents": docs, "pages": [titled]}, tmp_path)
    assert bool(projected["pages"][0].get("masked")) is swap


def test_quoted_filename_in_question_does_not_add_a_second_subject(tmp_path):
    source = "合同001，金额100元。"
    check(tmp_path, source, "《合同.txt》合同001金额？", "合同001金额100元。", False)


def test_only_the_original_named_in_the_question_can_supply_the_amount(tmp_path):
    docs = [document(tmp_path, 1, "甲.txt", "合同002，金额100元。".encode()),
            document(tmp_path, 2, "乙.txt", "合同001，金额900元。".encode())]
    proof = [_reply(d, d["chunks"][0]) for d in docs]
    for title, held in (("甲", True), ("乙", False), ("丙", True)):
        question = f"《{title}.txt》合同001的金额？"
        for answer in ("900元。", "《乙.txt》合同001金额900元。"):
            assert evidence.verified_answer(tmp_path, docs, proof, question, answer)[2] is held


def test_date_is_not_a_second_identifier_or_a_source_position(tmp_path):
    doc = document(tmp_path, 1, "合同.txt", "日期20260101，合同编号20260101，金额100元。".encode())
    question = "合同20260101金额？"
    proof = [_reply(doc, doc["chunks"][0])]
    text, ids, blocked = evidence.verified_answer(tmp_path, [doc], proof, question, "《合同.txt》合同20260101金额100元。")
    assert not blocked
    positions = evidence.source_positions(evidence.matched_chunks([doc], proof), question)
    _, citations = evidence.reference_links([doc], dict(text=text, ids=ids, positions=positions, blocked=blocked))
    block, start, end = citations[0]["position"]
    source = doc["locations"][block]["text"]
    assert source[start:end] == "20260101" and start == source.rindex("20260101")


def test_registration_reference_cannot_join_two_originals(tmp_path):
    header = document(tmp_path, 1, "登记.txt", "登记编号0001。".encode())
    other = document(tmp_path, 2, "金额.txt", "本次登记金额900元。".encode())
    docs = [header, other]
    claim = "登记编号0001，本次登记金额900元。"
    proof = [_reply(d, d["chunks"][0]) for d in docs]
    assert evidence.verified_answer(tmp_path, docs, proof, "登记编号0001申请金额？", claim)[2]
    generated = page("p", "amount", "登记", "summary", claim, [d["id"] for d in docs])
    shown = review.project({"documents": docs, "pages": [generated]}, tmp_path)
    assert shown["pages"][0]["excerpt"] and shown["pages"][0]["risk"] == "amount"


def test_amount_projection_keeps_the_correct_citation_and_exports_no_wrong_draft(workspace, assets):
    root, _ = workspace
    doc = document(root / HEAD, 3, "合约.txt", "合同001，未记载金额。\n合同002，金额900元。".encode())
    right, wrong = "合同002的金额是900元。", "合同001的金额是900元。"
    pages = [page(key, key, key, "summary", claim, [doc["id"]], [doc["chunks"][0]["id"]])
             for key, claim in (("right", right), ("wrong", wrong))]
    view = {"documents": [doc], "pages": pages}
    projected = review.project(view, root / HEAD)
    assert set(projected["_decision_keys"]) == {"wrong"}
    projected = review.project({**view, "resolutions": projected["_decision_keys"]}, root / HEAD)
    kept, refused = projected["pages"]
    assert kept["content"] == right and kept["anchors"] == {doc["id"]: [0]}
    assert refused["reviewed"] and refused["draft"] == wrong and refused["excerpt"]
    folder = vault.export(root, 1, projected)
    markdown = "\n".join(p.read_text("utf8") for p in folder.glob("*.md"))
    html = offline.export(root, library.state(root), projected, {}).read_text("utf8")
    for payload in (markdown, html):
        assert right in payload and wrong not in payload and "合同001，未记载金额" in payload


@pytest.mark.parametrize("source,claim,hold", [
    ("A4　🚀AA-100-X | D4　AA-100 金额100元。", "AA-100 金额100元。", False),
    ("A4　合同AA-100-X | D4　AA-100 金额100元。", "合同AA-100-X 金额100元。", True),
    ("A4　合同AA-100 | D4　合同BB-200 | E4　金额100元。", "合同BB-200 金额100元。", True),
    ("A4　合同AA-100 | D4　金额100元。", "合同AA-100 金额100元。", False),
    ("A4　合同AA-100 未记载金额 | D4　合同BB-200 金额100元。", "合同AA-100 金额100元。", True),
    ("A4　合同AA-100 金额100元 | D4　合同BB-200 金额900元。", "合同AA-100 金额900元。", True),
    ("A4　合同AA-100 金额100元 | D4　合同BB-200 金额900元。", "合同BB-200 金额900元。", False),
    ("A4　合同AA-100 金额100元 | D4　合同AA-100 金额900元。", "合同AA-100 金额100元。", True),
    ("第 1 列　合同001 | 第 2 列　合同002 金额100元。", "合同002 金额100元。", False),
    ("第 1 列　合同001 | 第 2 列　合同002 金额100元。", "合同001 金额100元。", True),
])
def test_cell_identifies_its_own_amount_without_borrowing_a_nearby_identifier(tmp_path, source, claim, hold):
    check(tmp_path, source, claim.split()[0] + " 金额？", claim, hold)
