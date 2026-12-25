"""A physical record must support the whole assertion, including its qualifications."""
import pytest

from app.services.knowledge import engine, evidence, library, lookup, paths, review
from knowledge_fixtures import document, record_only
from test_knowledge_citation_binding import split_doc, verify
from test_knowledge_generated_claims import QUESTION, SOURCE
from test_knowledge_reference_scope import summary
from test_knowledge_service import bind, kb
from test_knowledge_wiki_edit import HEAD, change, desk, post, publish, row
from test_knowledge_wiki_publication import exports

pytestmark = pytest.mark.usefixtures("record_only")


@pytest.mark.parametrize("first,last", [("A", "B"), ("甲", "乙"), ("001", "002"), ("0001", "1"),
                                        ("HT101", "HT102"), ("甲字第11号", "乙字第12号")])
@pytest.mark.parametrize("separator", ["号", "", "号的", "的"])
def test_record_before_label_in_last_part(tmp_path, first, last, separator):
    source = f"合同 {first} 已签署，{last}{separator}合同金额900元。"
    doc = split_doc(tmp_path, first="合同 C 登记。", last=source)
    chunks = [(doc, doc["chunks"][-1])]
    for key, ok in ((first, False), (last, True)):
        question = f"合同 {key} 的金额？"
        for prefix in (f"合同 {key}", f"{key}{separator}合同"):
            verify(tmp_path, [doc], chunks, question, prefix + "金额900元。", answer_ok=ok, page_ok=ok)
    pos, start, end = evidence.source_positions(chunks, question)[doc["id"]]
    assert doc["locations"][pos]["text"][start:end] == last


@pytest.mark.parametrize("records", ["合同 A 和合同 B", "合同 A、合同 B", "A号合同以及B号合同", "合同 A 与 B"])
@pytest.mark.parametrize("amount", ["金额共900元", "的金额之和为900元", "合计金额900元"])
def test_listing_contracts_never_assigns_the_total_to_one(tmp_path, records, amount):
    doc = split_doc(tmp_path, first="合同 C 已签署。", last=records + amount + "。")
    for key in ("A", "B"):
        verify(tmp_path, [doc], [(doc, doc["chunks"][-1])], f"合同 {key} 金额？",
               f"合同 {key} 金额900元。", answer_ok=False, page_ok=False)


@pytest.mark.parametrize("source,correct,wrong", [
    ("低于", "小于", "不超过"), ("超过", "高于", "不少于"), ("不足", "不到", "高于"),
    ("不高于", "至多", "至少"), ("将近", "将近", "超过"), ("并不等于", "不等于", "等于"),
    ("≤", "不超过", "低于"), ("约", "大约", "至少"),
    ("不超", "不超过", "不足"), ("不得超出", "至多", "超过"),
])
def test_comparison_is_part_of_the_amount(tmp_path, source, correct, wrong):
    doc = document(tmp_path, 1, "金额.txt", f"合同甲金额{source}900.05美元。".encode())
    for prefix, ok in ((correct, True), (wrong, False), ("为", False)):
        verify(tmp_path, [doc], [(doc, doc["chunks"][0])], "合同甲金额？",
               f"合同甲金额{prefix} USD 900.05。", answer_ok=ok, page_ok=ok)


@pytest.mark.parametrize("header,bound", [("最高金额", "不超过"), ("最低金额", "至少"), ("上限金额", "至多")])
def test_column_limit_is_not_an_exact_amount(tmp_path, header, bound):
    table = f"| 合同编号 | {header}（元） |\n|---|---|\n| A | 100 |"
    doc = document(tmp_path, 1, "明细.md", table.encode())
    for word, ok in (("为", False), (bound, True)):
        verify(tmp_path, [doc], [(doc, doc["chunks"][0])], "合同 A 金额？",
               f"合同 A 金额{word}100元。", answer_ok=ok, page_ok=ok)


@pytest.mark.parametrize("claim,ok", [
    ("合同 A 为900。", False), ("合同 A 是100。", False), ("合同 A 是九百。", False),
    ("为900。", False), ("合同 A 为100.00元。", True), ("合同 A 等于人民币100元。", True),
    ("合同 A 为900（含税）。", False), ("合同 A 是一百整。", False), ("合同 A 900（税后）。", False),
])
def test_abbreviated_value_still_requires_a_unit(tmp_path, claim, ok):
    doc = document(tmp_path, 1, "金额.txt", "合同 A 金额100元。合同 B 金额900元。".encode())
    verify(tmp_path, [doc], [(doc, doc["chunks"][0])], "合同 A 金额？", claim, answer_ok=ok, page_ok=ok)


@pytest.mark.parametrize("source,correct,wrong", [
    ("甲已支付100元", "甲已付款100元", "乙已付款100元"),
    ("乙已到账100元", "乙已入账100元", "甲已入账100元"),
    ("甲已向乙支付100元", "甲已支付100元给乙", "乙已向甲付款100元"),
    ("甲已向乙支付100元", "甲已支付一百元给乙", "甲已支付100元给丙"),
    ("甲已支付100元给乙", "甲已向乙付款100元", "丙已向乙付款100元"),
    ("甲已向乙支付100元", "甲已支付给乙100元", "乙已支付给甲100元"),
    ("甲已向乙支付", "甲已付款给乙", "甲已付款给丙"),
    ("已支付100元，付款人甲，收款人乙", "甲已支付100元给乙", "乙已支付100元给甲"),
    ("甲已向乙支付1000元", "甲已支付1,000元给乙", "甲已支付1,000元给丙"),
    ("甲借给乙100元", "甲借给乙100元", "乙借给甲100元"),
    ("借款100元", "借款100元", "还款100元"),
    ("甲应支付900元，已支付第一期", "甲应付900元", "甲已支付900元"),
    ("已支付100元", "已付款100元", "尚未支付"),
    ("已付200元，未付520元", "未付为520元", "尚未付款"),
    ("甲已支付200元，未付五百元", "未付为500元", "未付为200元"),
    ("尚未付款", "未支付", "已付款"),
    ("退款申请100元，已到账20元", "已入账20元", "退款申请100元，已到账"),
    ("金额100元，已支付20元", "已支付20元", "金额100元，已支付"),
    ("甲已支付100元，乙支付金额100元", "甲已支付100元", "乙已支付100元"),
    ("甲已支付100元，乙已支付20元", "乙已支付20元", "乙已支付100元"),
    ("甲已支付", "甲已付款", "乙已支付"),
    ("退款不属于投资收益", "退款不是投资收益", "退款是投资收益"),
    ("退款不属于投资收益", "退款并非投资收益", "退款就是投资收益"),
    ("退款已经完成", "退款已完成", "退款失败"),
    ("张三已支付100元", "张三已付款100元", "李四已支付100元"),
    ("甲昨日已支付100元", "甲已于昨日支付100元", "乙昨日已支付100元"),
    ("张三 已向李四支付100元", "张三已支付100元给李四", "王五 已向李四付款100元"),
    ("甲昨日已付100元，甲今日已付200元", "甲今日已付200元", "甲今日已付100元"),
    ("甲支付失败", "甲付款失败", "甲已支付"),
    ("支付未完成", "付款未完成", "支付失败"),
    ("张三已支付100元", "张三为付款人", "李四为付款人"),
    ("张三未支付", "张三尚未付款", "李四未支付"),
    ("张三未能到账", "张三未能入账", "李四未能到账"),
    ("张三支付未完成", "张三付款未完成", "李四付款未完成"),
    ("张三付款失败", "张三支付失败", "张三为付款人"),
    ("已支付100元", "支付成功", "支付失败"),
    ("已到账100元", "已入账100元", "未能到账"),
    ("已支付100元", "已支付100元", "已支付100元，但未完成"),
])
def test_same_action_and_parties(tmp_path, source, correct, wrong):
    doc = document(tmp_path, 1, "明细.txt", f"合同 A {source}。".encode())
    for statement, ok in ((correct, True), (wrong, False)):
        verify(tmp_path, [doc], [(doc, doc["chunks"][0])], "合同 A 的情况？",
               f"合同 A {statement}。", answer_ok=ok, page_ok=ok)


@pytest.mark.parametrize("field,answer,ok,page_ok", [
    ("付款人是谁", "张三", True, True), ("付款人是谁", "李四", False, True),
    ("支付金额是多少", "900（含税）", False, False),
])
def test_short_answer_preserves_question_role(tmp_path, field, answer, ok, page_ok):
    doc = document(tmp_path, 1, "支付.txt", "合同 A 张三已支付100元。合同 B 李四已支付900元。".encode())
    verify(tmp_path, [doc], [(doc, doc["chunks"][0])], f"合同 A {field}？", answer,
           answer_ok=ok, page_ok=page_ok)


@pytest.mark.parametrize("extra", [
    "乙已收到这笔预付款。", "退款已经汇入乙的账户。", "预付款已全部退清。", "退款是投资收益。",
    "甲已将预付款退还给乙。", "乙已收到该笔退款。", "乙尚未收到预付款。",
    "退款已经完成。", "退款就是投资收益。", "退款应归类为投资收益。",
])
def test_return_condition_does_not_prove_an_independent_statement(tmp_path, extra):
    doc = split_doc(tmp_path, first="退货清单。", last=SOURCE)
    chunks = [(doc, doc["chunks"][-1])]
    verify(tmp_path, [doc], chunks, QUESTION, SOURCE, answer_ok=True, page_ok=True)
    verify(tmp_path, [doc], chunks, QUESTION, SOURCE + extra, answer_ok=False, page_ok=False)


@pytest.mark.parametrize("title,slug,ok", [
    ("合同KB-001退货办法", "合同kb-001退货办法", True),
    ("合同KB-001退货办法", "合同kb-002退货办法", False),
    ("合同KB-002退货办法", "合同kb-001退货办法", False),
    ("合同KB-001退货办法", "合同kb-001退款已到账", False),
])
def test_only_a_route_derived_from_the_verified_title_can_change_case(tmp_path, title, slug, ok):
    doc = document(tmp_path, 1, "原文.txt", SOURCE.encode())
    view = summary([doc], SOURCE)
    view["pages"][0].update(title=title, slug=slug)
    for workspace in (False, True):
        page, = review.project(view, tmp_path, workspace=workspace)["pages"]
        assert bool(page.get("masked")) != ok
        assert (page["content"] == SOURCE) == ok
        if ok:
            assert (page["title"], page["slug"]) == (title, slug)


@pytest.mark.parametrize("old", ["退款是投资收益。", "退款已经完成。", "退款就是投资收益。"])
def test_publication_and_history_recheck_old_claims(desk, old):
    client, window, _, view = desk
    root = paths.case_root("7")
    original = "合同 A 已签署，B号合同金额900元。合同 C 甲已支付100元。合同 D 借款100元。合同 E 甲已向乙支付100元。" + SOURCE
    doc = document(root / HEAD, 3, "明细.txt", original.encode())
    view["documents"].append(doc)
    native = view["pages"][-1]
    native.update(content=SOURCE, source_refs=[doc["id"]], chunk_refs=[doc["chunks"][0]["id"]])
    for name in ("view.json", "data/native.json"):
        engine.write(root / HEAD / name, view)

    wrong = ["合同 A 金额900元。", "合同 B 为900。", "合同 B 为900（含税）。", "合同 C 乙已支付100元。", "合同 D 还款100元。",
             "合同 E 甲已支付100元给丙。", "合同 E 乙已支付100元给甲。",
             "合同 C 支付失败。", SOURCE + "乙已收到这笔预付款。", SOURCE + old]
    # Simulate a previously published unsafe revision without bypassing the reader.
    before = library.state(root)
    head, folder = library.stage(root, HEAD)
    edit = dict(base=review.page_base(native, view), version=2, content=wrong[-1], targets={},
                updated_at="2026-12-18T00:00:00+00:00")
    event = dict(kind="wiki_edit", id="other", title=native["title"], version=2, restored=None)
    engine.write(folder / "view.json", dict(view, page_edits={"other": edit}, desk_edges=1, change=event))
    library.activate(root, before, head)
    snapshot = (folder / "view.json").read_bytes()
    bound = bind(client, window, request=3).json()
    assert row(bound, "other")["content"] == SOURCE
    pointer = library.state(root)
    for text in wrong:
        assert post(client, bound, "note", **change(bound, text, "other")).status_code == 400
        assert library.state(root) == pointer

    correct = "合同 B 金额900元。合同 C 甲已付款100元。合同 D 借款100元。合同 E 甲已支付100元给乙。"
    saved = publish(client, bound, **change(bound, correct, "other"))
    history = post(client, saved, "versions", id="other").json()["versions"]
    assert history[1]["pending"] and not history[1].get("restorable")
    pointer = library.state(root)
    assert post(client, saved, "note", wiki=True, id="other", version=3, restore=2).status_code == 400
    assert library.state(root) == pointer and (folder / "view.json").read_bytes() == snapshot
    restored = publish(client, saved, wiki=True, id="other", version=3, restore=1)
    assert row(restored, "other")["content"] == SOURCE
    restored = publish(client, restored, wiki=True, id="other", version=4, restore=3)
    fresh = bind(client, window, request=4).json()
    assert row(fresh, "other")["content"] == row(restored, "other")["content"] == correct
    assert lookup.wiki_page("7", "Topic")["content"] == SOURCE
    files, offline = exports(client, fresh)
    md = "\n".join(files.values())
    assert row(offline, "other")["content"] == correct and correct in md
    assert all(text not in md and text not in str(offline) and text not in str(history) for text in wrong)


_SIGNED = "合同 A（已签署）和合同 B（已签署）合计金额900元。"
_EACH = "| 合同编号 | 每份金额（元） |\n|---|---|\n| A、B | 900 |"
_TOTAL = _EACH.replace("每份", "合计")
_PARTY = "| 合同编号 | 支付人 | 支付金额（元） |\n|---|---|---|\n| A | 李四 | 100 |"
_LIMIT = "合同 A 金额为900元，该金额仅为上限。"
_REFUND = "合同 A 退款已完成，退款不属于投资收益。"
_UNPAID = "合同 A 张三未支付100元。"
_PAID = "合同 A 张三已支付100元。"
_FAILURE = "合同 A 支付未能成功。"
_SYNONYM = "合同 A 支付未成功。"

_SCOPE = [
    pytest.param(_SIGNED, "合同 B 金额900元。", False, id="S1-last"),
    pytest.param(_EACH, "合同 A、B 合计金额900元。", False, id="S1-table"),
    pytest.param("合同 A 已支付100元，但未完成。", "合同 A 支付成功。", False, id="S2-result"),
    pytest.param(_LIMIT, "合同 A 金额900元。", False, id="S3-exact"),
    pytest.param(_UNPAID, "合同 A：张三是实际付款人。", False, id="S4-colon"),
    pytest.param(_PAID, _PARTY, False, id="S4-table"),
    pytest.param(_REFUND, "合同 A 退款已完成，性质为投资收益。", False, id="S5-kind"),
    pytest.param(_FAILURE, _SYNONYM, True, id="S6-short"),
    pytest.param(_SYNONYM, _FAILURE, True, id="S6-long"),
]


_ADVANCE = "合同 A（预付款100元）和 B 合计金额900元。"
_EACH_CONFLICT = "合同 A、B 每份金额900元。合同 A 金额100元。"
_INCOMPLETE = "合同 A 已支付100元，但未完成，收款人：李四。"
_UNCONFIRMED = "无法确认‘合同 A（已签署）’是否属实。"
_CEILING = "合同 A 金额为900元，该金额仅为最高限额。"
_TRANSFER = "合同 A 张三已向李四支付100元。"
_WRONG_PAYER = "合同 A：王五是付款人，李四是收款人"
_DUE = "合同 A 张三应支付100元。"
_ACTUAL = "| 合同编号 | 实际付款人 | 应付金额（元） |\n|---|---|---|\n| A | 张三 | 100 |"
_WRONG_KIND = "合同 A 退款已完成，其性质为投资收益"
_NOT_SUCCESSFUL = "合同 A 支付没有成功。"

_COMBINED = [
    pytest.param(_ADVANCE, "合同 B 金额900元。", False, id="T1a-member"),
    pytest.param(_EACH_CONFLICT, "合同 A、B 每份金额900元。", False, id="T1b-value"),
    pytest.param(_EACH_CONFLICT.replace("100元", "900美元"), "合同 A、B 每份金额900元。", False, id="T1b-unit"),
    pytest.param(_INCOMPLETE, "合同 A 已支付100元。", False, id="T2a-amount"),
    pytest.param(_INCOMPLETE, "合同 A 支付成功。", False, id="T2a-result"),
    pytest.param(_UNCONFIRMED, "合同 A 已签署。", False, id="T2b-status"),
    pytest.param(_CEILING, "合同 A 金额900元。", False, id="T3-exact"),
    pytest.param("合同 A 金额为900元。", _CEILING, False, id="T3-inverse"),
    pytest.param(_TRANSFER, _WRONG_PAYER, False, id="T4a-both"),
    pytest.param(_DUE, _ACTUAL, False, id="T4b-actual"),
    pytest.param(_REFUND, _WRONG_KIND, False, id="T5-kind"),
    pytest.param(_FAILURE, _NOT_SUCCESSFUL, True, id="T6-forward"),
    pytest.param(_NOT_SUCCESSFUL, _FAILURE, True, id="T6-back"),
]


_GROUP_NOTE = "合同 A、B（两份合计金额900元）。"
_EACH_NOTE = "合同 A、B（每份金额900元）。合同 A 金额100元。"
_GROUP_ORIGINAL = _GROUP_NOTE + "\n" + "合成占位。\n" * 800 + _EACH_NOTE.replace("100元", "900元")
_GROUP_DIGEST = "26f252fb3d712bac4ac3cf8d34ecbcf84c51c789adc1f99d380cfe6f51131323"
_REFER_PAYMENT = "合同 A 已支付100元，收款人：李四，该笔支付尚未确认。"
_UNSIGNED = "合同 A 未签署。合同 A 支付未能成功。"
_SIGNED_FAILURE = "合同 A（已签署）支付未能成功。"
_EXCLUSIVE = "合同 A 金额为900元，该金额仅为最高限额（不含本数）。"
_PENDING_ROLE = "合同 A 实际付款人：张三（未确认）。"
_ANNOTATED_ROLE = "合同 A：王五是付款人（已支付100元），李四是收款人"
_DAYS = "合同 A 昨日退款已完成。合同 A 今日退款已完成。其性质为投资收益。"
_YESTERDAY = "合同 A 昨日退款属于投资收益。"
_DENY_KIND = "合同 A 退款已完成，其性质并非投资收益。"
_SUBTOTAL = _ADVANCE.replace("预付款", "预付款合计")
_RESERVED = "“合同 A（已签署）支付未能成功”的说法尚未确认。"
_DISPUTED = "合同 A 今日退款属于投资收益。该笔退款不属于投资收益。"
_ADVANCE_PAID = _REFER_PAYMENT.replace("支付100", "支付预付款100")
_TWO_SIDES = "合同 A：李四是收款人、王五是付款人（已支付100元）"

_DISPUTED_UNIT = _GROUP_NOTE + "合同 A、B 每份金额450美元。"
_UNIT_CLAIM = "合同 A 币种为美元。"
_TOTAL_LIMIT = "合同 A、B 合计金额小于1800元。"
_EACH_LIMIT = "合同 A、B 每份金额高于900元。"
_MEMBER_DISPUTE = _GROUP_NOTE + _EACH_NOTE
_REFUND_CHAIN = "合同 A 今日退款已完成。该笔退款属于投资收益。该笔退款不属于投资收益。"
_TWO_REFUNDS = "合同 A 今日已退款100元。合同 A 今日已退款200元。该笔退款属于投资收益。"
_JOINT_PAYMENT = "合同 A 金额900元。合同 A：付款人张三、王五（已支付100元）。"
_AMOUNT_Q = "合同 A 的金额？"
_CATEGORY_Q = "合同 A 今日退款的性质？"
_SUBGROUP = "合同 A、B（两份预付款合计100元）和合同 C（三份合计金额900元）。"
_QUOTED_PRICE = "“合同 A 金额900元，已签署”的说法尚未确认。"
_GROUP_Q = "合同 A、B 的金额？"

_QUALIFIED = [
    pytest.param(_SUBTOTAL, "合同 B 金额900元。", False, id="V2-subtotal"),
    pytest.param(_RESERVED, "合同 A 已签署。", False, id="V3-signature"),
    pytest.param(_DISPUTED, "合同 A 今日退款是投资收益。", False, id="V4-occurrence"),
    pytest.param(_ADVANCE_PAID, "合同 A 支付成功。", False, id="V5-payment"),
    pytest.param(_TRANSFER, _TWO_SIDES, False, id="V6-payer"),
]

_LINKED = [
    pytest.param(_GROUP_NOTE, "合同 B 金额900元。", False, id="U1-total"),
    pytest.param(_EACH_NOTE, "合同 A 金额100元。", False, id="U1-each"),
    pytest.param(_REFER_PAYMENT, "合同 A 支付成功。", False, id="U2-reference"),
    pytest.param(_UNSIGNED, _SIGNED_FAILURE, False, id="U2-signature"),
    pytest.param(_EXCLUSIVE, "合同 A 金额900元。", False, id="U3-strict"),
    pytest.param("合同 A 金额900元。", _EXCLUSIVE, False, id="U3-inverse"),
    pytest.param(_DUE + _PENDING_ROLE, _ACTUAL, False, id="U4-table"),
    pytest.param(_TRANSFER, _ANNOTATED_ROLE, False, id="U4-role"),
    pytest.param(_DAYS, _YESTERDAY, False, id="U5-dates"),
    pytest.param(_REFUND.replace("不属于", "属于"), _DENY_KIND, False, id="U5-denial"),
    pytest.param(_SIGNED_FAILURE, "合同 A 已签署。", True, id="U6-signed"),
]


@pytest.mark.parametrize("original,text,allowed", _COMBINED + _LINKED + _QUALIFIED)
def test_combined_claims(tmp_path, original, text, allowed):
    doc = document(tmp_path, 1, "记录.md", original.encode())
    verify(tmp_path, [doc], [(doc, doc["chunks"][0])], _question(original, text), text,
           answer_ok=allowed, page_ok=allowed)


def _question(original, text):
    if original in (_ADVANCE, _SIGNED, _GROUP_NOTE, _SUBTOTAL):
        return "合同 B 的金额？"
    if original in (_MEMBER_DISPUTE, _JOINT_PAYMENT):
        return _AMOUNT_Q
    if original in (_DISPUTED, _REFUND_CHAIN):
        return "合同 A 今日退款的性质？"
    if original == _EACH_NOTE:
        return "合同 A 的金额？"
    return "合同 A、B 的金额？" if "每份" in text else "合同 A 的情况？"


@pytest.mark.parametrize("original,ok", [
    pytest.param(_PENDING_ROLE, False, id="U4-pending"),
    pytest.param(_DUE, False, id="U4-due"),
    pytest.param(_PAID, True, id="U4-paid"),
])
def test_actual_payer_short_answer(tmp_path, original, ok):
    doc = document(tmp_path, 1, "记录.txt", original.encode())
    verify(tmp_path, [doc], [(doc, doc["chunks"][0])], "合同 A 实际付款人是谁？", "张三",
           answer_ok=ok, page_ok=True)


# Historical v2 overlays on a neutral, independently editable original.
_UPGRADES = [
    pytest.param("合同A号和B号合计支付900元。", "合同 A 支付900元。", False, id="M00"),
    pytest.param("合同 A 张三未支付100元。", "合同 A 张三是实际付款人。", False, id="N00"),
    pytest.param("合同 A 张三已向李四支付100元。", "合同 A 张三已支付100元（王五收款）。", False, id="N12"),
    pytest.param("合同 A 金额为900元（仅为上限）。", "合同 A 金额900元。", False, id="N16"),
    pytest.param("合同 A 退款已完成，退款不属于投资收益。", "合同 A 退款已完成并属于投资收益。", False, id="N35"),
    pytest.param("合同 A 金额合计900元。", "合同 A 金额合计900元。", True, id="N44"),
    pytest.param("合同 A 合计金额900元。", "合同 A 合计金额900元。", True, id="N47"),
]
_DELIVERY = _UPGRADES + [
    pytest.param(_DISPUTED_UNIT, _UNIT_CLAIM, False, id="W1-unit"),
    pytest.param(_MEMBER_DISPUTE, "合同 A 金额为100.00元。", False, id="W1-history"),
    pytest.param(_REFUND_CHAIN, "合同 A 今日退款是投资收益。", False, id="W5-history"),
    pytest.param(_JOINT_PAYMENT, "合同 A 金额为900元。", True, id="W7-history"),
    pytest.param("合同 A 金额100元。合同 A 金额共900元。", "合同 A 金额为100.00元。", False, id="X1"),
    pytest.param("合同 A 金额100元。合同 A 金额共100美元。", "合同 A 金额为100.00元。", False, id="X2"),
]


@pytest.mark.parametrize("original,text,allowed", _DELIVERY + _SCOPE + _COMBINED + _LINKED + _QUALIFIED + [
    pytest.param(_GROUP_ORIGINAL, "合同 A、B 合计金额900元。", False, id="V1-total"),
])
def test_reopen_and_restore_each_assertion(desk, request, original, text, allowed):
    from test_knowledge_history_preview import reopen

    client, _, _, view = desk
    root = paths.case_root("7")
    native = view["pages"][-1]
    doc = document(root / HEAD, 3, "明细.txt", original.encode())
    view["documents"].append(doc)
    native.update(content="资料整理。", source_refs=[doc["id"]], chunk_refs=[doc["chunks"][0]["id"]])
    for name in ("view.json", "data/native.json"):
        engine.write(root / HEAD / name, view)
    before = library.state(root)
    head, folder = library.stage(root, HEAD)
    edit = dict(base=review.page_base(native, view), version=2, content=text, targets={},
                updated_at="2026-12-18T00:00:00+00:00")
    event = dict(kind="wiki_edit", id="other", title=native["title"], version=2, restored=None)
    engine.write(folder / "view.json", dict(view, page_edits={"other": edit}, desk_edges=1, change=event))
    library.activate(root, before, head)
    snapshot = (folder / "view.json").read_bytes()

    def check(book, version):
        current = row(book, "other")
        assert current["version"] == version and current["editable"]
        expected = doc["parts"][0]["positions"] if original == _GROUP_ORIGINAL else [0]
        assert current["anchors"] == {doc["id"]: expected}
        assert bool(current.get("revision_held")) == (not allowed)
        assert current["content"] == (text if allowed else native["content"])
        assert lookup.wiki_page("7", "Topic")["content"] == native["content"]
        files, offline = exports(client, book)
        assert row(offline, "other")["content"] == current["content"]
        assert (text in "\n".join(files.values())) == allowed
        assert (text in str(offline)) == allowed

    client, current = reopen(client, request)
    check(current, 2)
    prior = publish(client, current, wiki=True, id="other", version=2, restore=1)
    history = post(client, prior, "versions", id="other").json()["versions"]
    assert [v["version"] for v in history] == [3, 2, 1]
    assert bool(history[1].get("restorable")) == allowed and (text in str(history)) == allowed
    restore = dict(wiki=True, id="other", version=3, restore=2)
    if allowed:
        check(publish(client, prior, **restore), 4)
    else:
        pointer = library.state(root)
        assert history[1]["pending"] and "核对" in history[1]["content"]
        assert post(client, prior, "note", **restore).status_code == 400
        assert post(client, prior, "note", **change(prior, text, "other")).status_code == 400
        assert library.state(root) == pointer
    assert (folder / "view.json").read_bytes() == snapshot


@pytest.mark.parametrize("reverse", [False, True])
@pytest.mark.parametrize("split", [False, True])
@pytest.mark.parametrize("other,ok", [
    ("A 金额共900元", False), ("A 金额共100美元", False), ("A 合计金额900元", False),
    ("A 金额合计100美元", False), ("A 金额900元", False), ("A 价款合计100.00元", True),
    ("B 金额共900元", True), ("A 违约金共900元", True), ("A 已支付90元", True),
])
def test_same_record_competition(tmp_path, other, ok, split, reverse):
    target = "合同 A 金额100元。"
    lines = [target, f"合同 {other}。"]
    if reverse:
        lines.reverse()
    doc = (split_doc(tmp_path, *lines) if split else
           document(tmp_path, 1, "合同.txt", "".join(lines).encode()))
    chunk, = [c for c in doc["chunks"] if target in c["content"]]
    verify(tmp_path, [doc], [(doc, chunk)], "合同 A 的金额？", "合同 A 金额为100.00元。", answer_ok=ok, page_ok=ok)


@pytest.mark.parametrize("original,text,allowed", _UPGRADES + [
    ("合同 A 金额共900元。", "合同 A 合计金额900元。", True),
    ("合同 A 合计金额900元。", "合同 A 金额合计900元。", True),
    ("合同 A 金额共900元，已更正为100元。", "合同 A 金额100元。", True),
    ("合同 A 金额共900元，已更正为100元。", "合同 A 金额900元。", False),
    ("合同 A 金额为900元（仅为上限）。", "合同 A 金额不超过900元。", True),
    ("合同 A 金额为900元（上限）。", "合同 A 金额不超过900元。", True),
    ("合同 A 付款限额为900元。", "合同 A 支付900元。", False),
    ("合同 A 支付限额为900元。", "合同 A 支付不超过900元。", True),
    ("合同 A 支付金额为900元。", "合同 A 支付限额为900元。", False),
    ("合同 A 支付金额为900元。", "合同 A 支付900元。", True),
    ("合同 A 金额为900元。", "合同 A 金额为900元（仅为上限）。", False),
    ("合同 A 张三未支付100元。", "合同 A 张三未支付100元。", True),
    ("合同 A 张三应支付100元。", "合同 A 张三是实际付款人。", False),
    ("合同 A 张三已支付100元。", "合同 A 张三是实际付款人。", True),
    ("合同 A 张三已支付100元。", "合同 A 支付人为李四。", False),
    ("合同 A 张三已支付100元。", "合同 A 由李四支付。", False),
    ("合同 A 张三已支付100元。", "合同 A 由张三支付。", True),
    ("合同 A 张三已支付100元。", "合同 A 张三已支付100元（李四支付）。", False),
    ("合同 A 张三已向李四支付100元。", "合同 A 张三已支付100元（李四收款）。", True),
    ("合同 A 张三已向李四支付100元。", "合同 A 张三已支付100元，李四收款。", True),
    ("合同 A 已支付100元。", "合同 A 支付未能成功。", False),
    ("合同 A 支付未能成功。", "合同 A 支付未能成功。", True),
    ("合同 A 未能确认支付成功。", "合同 A 支付失败。", False),
    ("合同 A 未能确认支付失败。", "合同 A 支付未能成功。", False),
    ("合同 A 退款不属于投资收益。", "合同 A 退款不属于投资收益并已完成。", False),
    ("合同 A 退款不属于投资收益。", "合同 A 退款不属于投资收益，已完成。", False),
    ("合同 A 退款已完成。", "合同 A 退款已完成并计入投资收益。", False),
    ("合同 A 退款已完成，退款不属于投资收益。", "合同 A 退款已完成并不属于投资收益。", True),
    ("合同 A 退款已完成，退款不属于投资收益。", "合同 A 退款已完成，退款不属于投资收益。", True),
    ("合同 A 已支付100元。", "合同 A 已支付100元，但交易失败。", False),
    ("合同 A 已支付100元。", "合同 A 已支付100元，最终失败。", False),
    ("合同 A 支付已完成。", "合同 A 支付未能完成。", False),
])
def test_all_assertions_in_last_part(tmp_path, original, text, allowed):
    doc = split_doc(tmp_path, first="合同 C 登记。", last=original)
    verify(tmp_path, [doc], [(doc, doc["chunks"][-1])], "合同 A 的情况？", text,
           answer_ok=allowed, page_ok=allowed)
    page, = review.project(summary([doc], text), tmp_path)["pages"]
    if not allowed:
        assert page["risk"] and page["anchors"] and original in page["content"] and page["pending"]


@pytest.mark.parametrize("source,keys,role", [
    ("合同001号、002号合计支付900元。", ("001", "002"), "支付"),
    ("合同A号和B号合计支付900元。", ("A", "B"), "支付"),
    ("合同A（主）和合同B（附）总额为900元。", ("A", "B"), "总额"),
])
def test_aggregate_neither_member(tmp_path, source, keys, role):
    doc = document(tmp_path, 1, "清单.txt", source.encode())
    pairs = [(doc, doc["chunks"][0])]
    for key in keys:
        question = f"合同 {key} 的{role}情况？"
        verify(tmp_path, [doc], pairs, question, f"合同 {key} {role}900元。", answer_ok=False, page_ok=False)
        pos, start, end = evidence.source_positions(pairs, question)[doc["id"]]
        assert doc["locations"][pos]["text"][start:end] == key


@pytest.mark.parametrize("source,text,ok", [
    ("合同A号和B号合计支付900元。", "合同 A 和合同 B 共支付900元。", True),
    ("合同A号和B号合计支付900元。", "合同 A 和合同 B 共支付900美元。", False),
    ("合同A号和B号合计支付900元。", "合同 A 和合同 B 共支付90元。", False),
    ("合同A号和B号合计支付900元。", "合同 A 和合同 B 支付900元。", False),
    ("合同A已签署，合同B金额合计900元。", "合同 B 金额900元。", True),
    ("合同 A 退款已完成，退款不属于投资收益。", "合同 A 退款已完成，且属于投资收益。", False),
    ("合同 A 退款已完成，退款不属于投资收益。", "合同 A 退款已完成并非投资收益。", True),
    ("合同 A 退款已完成。", "合同 A 退款已完成并属于违约金。", False),
    ("合同 A 张三已支付100元（昨日）。", "合同 A 张三今日已支付100元。", False),
    ("合同 A 张三已支付100元（昨日）。", "合同 A 张三昨日已支付100元。", True),
    ("合同 A 张三已向李四支付100元。", "合同 A 张三已支付100元（王五已收款）。", False),
    ("合同 A 支付金额100元。", "合同 A 支付金额为100元（此为上限）。", False),
])
def test_scope_and_qualifications(tmp_path, source, text, ok):
    doc = document(tmp_path, 1, "合同.txt", source.encode())
    verify(tmp_path, [doc], [(doc, doc["chunks"][0])], "", text, answer_ok=ok, page_ok=ok)


@pytest.mark.parametrize("original,text,allowed", _DELIVERY + _SCOPE + _COMBINED + _LINKED + _QUALIFIED)
def test_home_and_generated_page_delivery(desk, monkeypatch, original, text, allowed):
    from test_knowledge_wiki_publication import rebind

    client, _, _, view = desk
    folder = paths.case_root("7") / HEAD
    engine.write(folder / "binding.json", {"kb": "syn", "mcp": "/mcp/syn", "bearer": "syn"})
    view["documents"][0] = document(folder, 1, "明细.txt", original.encode())
    view["pages"][0].update(title="明细摘要", content=text, summary=text)
    current = rebind(desk)
    page = row(current)
    assert bool(page.get("editable")) == allowed
    assert page["anchors"] == {"doc-1-1": [0]}
    if not allowed:
        assert page["risk"] and page["pending"] and not page["summary"]
        assert page["draft"] == text and original in page["content"]
    assert lookup.wiki_page("7", "guide")["content"] == page["content"]
    files, offline = exports(client, current)
    assert row(offline)["content"] == page["content"]
    if not allowed and text in original:
        # The disputed wording is itself one of two original observations.
        # Preserve both together in the excerpt, never the generated draft.
        assert row(offline)["pending"] and row(offline)["excerpt"] and "draft" not in row(offline)
        assert original in page["content"] and text not in str(offline).replace(original, "")
        body, = [body for body in files.values() if text in body]
        assert "status: source-excerpt" in body and original in body and text not in body.replace(original, "")
    else:
        assert (text in "\n".join(files.values())) == (text in str(offline)) == allowed

    _check_home(client, current, monkeypatch, _question(original, text), text, allowed)

    if allowed:
        alternative = (original if original in (_FAILURE, _SYNONYM, _NOT_SUCCESSFUL, _SIGNED_FAILURE)
                       else "合同 A 的金额共900.00元。")
        draft = change(current, alternative)
        assert post(client, current, "draft", draft=draft, request=3, stamp=1).status_code == 200
        saved = publish(client, current, **draft)
        files, offline = exports(client, saved)
        assert row(saved)["content"] == row(offline)["content"] == alternative
        assert alternative in "\n".join(files.values())
        assert lookup.wiki_page("7", "guide")["content"] == text


def _check_home(client, current, monkeypatch, question, text, allowed):
    from test_knowledge_service import P, home_ticket, panel_worker, wait

    with monkeypatch.context() as setup:
        panel_worker(client, setup, "record:" + text)
        ticket = home_ticket(client, "a" * 36)
        headers = {"x-ftkb-owner": "desktop-main"}
        start = dict(ticket, op="start", question=question, model="9b", skipped=0)
        assert client.post(P + "/home", headers=headers, json=start).json() == {"busy": True}
        wait(client, current, lambda task: not task["busy"])
        result = client.post(P + "/home", headers=headers, json=dict(ticket, op="status")).json()
        assert (result["text"] == text) == allowed
        ref, = result["references"]
        assert ref["ordinal"] == 0 and ref["locator"] and result["revision"] == current["seq"]


@pytest.mark.parametrize("day,ok", [("昨日", False), ("今日", True)])
@pytest.mark.parametrize("answer", ["投资收益。来源：《明细.txt》", "## 来源：《明细.txt》\n投资收益。"],
                         ids=["suffix", "heading"])
def test_short_answer_home(desk, monkeypatch, day, ok, answer):
    from test_knowledge_wiki_publication import rebind

    client, _, _, view = desk
    folder = paths.case_root("7") / HEAD
    engine.write(folder / "binding.json", {"kb": "syn", "mcp": "/mcp/syn", "bearer": "syn"})
    view["documents"][0] = document(folder, 1, "明细.txt", _DAYS.encode())
    view["pages"][0].update(title="投资收益", content="资料整理。")
    current = rebind(desk)
    assert not row(current).get("masked")
    _check_home(client, current, monkeypatch, f"合同 A {day}退款的性质？", answer, ok)


def test_generated_aliases_cannot_bypass_the_verified_title(tmp_path):
    original = "合同 A 张三未支付100元。"
    unsafe = "合同 A 张三是实际付款人"
    doc = document(tmp_path, 1, "合同.txt", original.encode())
    view = summary([doc], original)
    view["pages"][0].update(aliases=["合同说明", unsafe], summary=unsafe)
    for workspace in (True, False):
        page, = review.project(view, tmp_path, workspace=workspace)["pages"]
        assert page["aliases"] == ["合同说明"] and not page["summary"]
        assert page["content"] == original
    assert view["pages"][0]["aliases"] == ["合同说明", unsafe]


@pytest.mark.parametrize("original,correct,wrong", [
    ("张共明已支付100元", "张共明已付款100元", "张明是实际付款人"),
    ("李四已支付100元", "由李四支付", "由王五支付"),
    ("支付未能成功", "支付未能成功", "支付已完成"),
    ("确认支付失败", "支付失败", "支付成功"),
    ("退款已完成，退款不属于投资收益，退款属于保证金", "退款已完成并属于保证金", "退款属于投资收益"),
])
def test_action_scope_and_intact_names(tmp_path, original, correct, wrong):
    doc = document(tmp_path, 1, "合同.txt", f"合同 A {original}。".encode())
    for assertion, allowed in ((correct, True), (wrong, False)):
        verify(tmp_path, [doc], [(doc, doc["chunks"][0])], "合同 A 的情况？",
               f"合同 A {assertion}。", answer_ok=allowed, page_ok=allowed)


@pytest.mark.parametrize("original,text,allowed", _SCOPE + [
    pytest.param(_SIGNED, "合同 A 金额900元。", False, id="S1-first"),
    pytest.param(_SIGNED.translate(str.maketrans("AB", "BA")),
                 "合同 A 金额900元。", False, id="S1-reverse"),
    pytest.param(_SIGNED, "合同 A、B 合计金额900元。", True, id="S1-both"),
    pytest.param(_SIGNED, "合同 A 已签署。", True, id="S1-annotation"),
    pytest.param("合同 A（已签署）和合同 B（未签署）合计金额900元。",
                 "合同 B 已签署。", False, id="S1-other"),
    pytest.param("合同 A（已签署）和合同 B（未签署）合计金额900元。",
                 "合同 A、B 合计金额900元。", True, id="S1-separate"),
    pytest.param(_TOTAL, "合同 A、B 合计金额900元。", True, id="S1-total"),
    pytest.param(_TOTAL, _EACH, False, id="S1-inverse"),
    pytest.param(_EACH, _EACH, True, id="S1-each"),
    pytest.param("合同 A 已签署，合同 B 金额合计900元。", "合同 B 金额900元。", True, id="S1-single"),
    pytest.param("合同 A 已支付100元，但未成功。", "合同 A 支付成功。", False, id="S2-unsuccessful"),
    pytest.param("合同 A 已支付100元，但未完成。", "合同 A 已支付100元。", False, id="S2-amount"),
    pytest.param("合同 A 已支付100元（但未完成）。", "合同 A 支付成功。", False, id="S2-annotation"),
    pytest.param("合同 A 张三已支付100元，李四支付失败。", "合同 A 张三支付成功。", True, id="S2-payer"),
    pytest.param("合同 A 已支付100元，但未能确认。", "合同 A 支付成功。", False, id="S2-unknown"),
    pytest.param("合同 A 已支付100元，合同 B 支付失败。", "合同 A 支付成功。", True, id="S2-independent"),
    pytest.param(_LIMIT, "合同 A 金额不超过900元。", True, id="S3-bound"),
    pytest.param("合同 A 金额为900元（该金额仅为上限）。", "合同 A 金额不超过900元。", True, id="S3-annotation"),
    pytest.param(_LIMIT, "合同 A 金额小于900元。", False, id="S3-strict"),
    pytest.param("合同 A 金额为900元。", _LIMIT, False, id="S3-inverse"),
    pytest.param("合同 A 金额为900元，合同 B 金额上限为800元。", "合同 A 金额900元。", True, id="S3-independent"),
    pytest.param(_UNPAID, "合同 A: 张三是实际付款人。", False, id="S4-ascii"),
    pytest.param(_PAID, "合同 A：张三是实际付款人。", True, id="S4-paid"),
    pytest.param(_PAID, "合同 A：李四已支付100元。", False, id="S4-action"),
    pytest.param(_PAID, "合同 A：张三已支付100元。", True, id="S4-action-control"),
    pytest.param(_PAID, _PARTY.replace("李四", "张三"), True, id="S4-payer"),
    pytest.param(_REFUND, "合同 A 退款已完成，性质不属于投资收益。", True, id="S5-negative"),
    pytest.param(_REFUND, "合同 A 退款已完成（性质为投资收益）。", False, id="S5-annotation"),
    pytest.param(_REFUND, "合同 A 退款已完成，性质：投资收益。", False, id="S5-colon"),
    pytest.param(_REFUND, "合同 A 退款已完成（性质不属于投资收益）。", True, id="S5-annotation-control"),
    pytest.param("合同 A 退款属于投资收益。", "合同 A 退款性质为投资收益。", True, id="S5-direct"),
    pytest.param("合同 A 退款已完成。", "合同 A 退款已完成，性质为投资收益。", False, id="S5-completion"),
    pytest.param("合同 A 退款不属于投资收益。", "合同 A 退款已完成，性质不属于投资收益。", False, id="S5-only"),
    pytest.param("合同 A 退款已完成，性质为投资收益。", "合同 A 退款属于投资收益。", True, id="S5-positive"),
    pytest.param("合同 A 退款已完成，性质为投资收益。", "合同 A 退款不属于投资收益。", False, id="S5-inverse"),
    pytest.param(_FAILURE, "合同 A 支付未完成。", False, id="S6-incomplete"),
    pytest.param("合同 A 未能确认支付成功。", _SYNONYM, False, id="S6-uncertain"),
    pytest.param(_FAILURE, "合同 A 支付成功。", False, id="S6-success"),
])
def test_qualified_assertions(tmp_path, original, text, allowed):
    doc = document(tmp_path, 1, "记录.md", original.encode())
    question = "" if "|" in text or "|" in original or "、" in text else text[:4] + " 的情况？"
    verify(tmp_path, [doc], [(doc, doc["chunks"][0])], question, text, answer_ok=allowed, page_ok=allowed)


@pytest.mark.parametrize("original,unsafe", [
    (_UNPAID, "合同 A：张三是实际付款人"), (_UNPAID, "合同 A: 张三是实际付款人"),
    (_TRANSFER, _WRONG_PAYER), (_REFUND, _WRONG_KIND), (_UNCONFIRMED, "合同 A 已签署"),
    (_TRANSFER, _ANNOTATED_ROLE), (_DAYS, _YESTERDAY), (_UNSIGNED, _SIGNED_FAILURE),
    (_REFUND.replace("不属于", "属于"), _DENY_KIND),
    (_SUBTOTAL, "合同 B 金额900元"), (_RESERVED, "合同 A 已签署"),
    (_DISPUTED, "合同 A 今日退款是投资收益"), (_ADVANCE_PAID, "合同 A 支付成功"),
    (_TRANSFER, _TWO_SIDES),
    pytest.param(_DISPUTED_UNIT, _UNIT_CLAIM, id="W1-unit"),
    (_MEMBER_DISPUTE, "合同 A 金额为100.00元"), (_REFUND_CHAIN, "合同 A 今日退款是投资收益"),
    (_SUBGROUP, "合同 C 金额为900元"), (_QUOTED_PRICE, "合同 A 金额为900元"),
])
def test_qualified_title(tmp_path, original, unsafe):
    doc = document(tmp_path, 1, "记录.txt", original.encode())
    view = summary([doc], original)
    view["pages"][0].update(title=unsafe, aliases=["说明", unsafe], summary=unsafe)
    for workspace in (False, True):
        page, = review.project(view, tmp_path, workspace=workspace)["pages"]
        assert page.get("masked") and page["aliases"] == ["说明"] and not page["summary"]
        assert page["pending"] and page["anchors"] and original in page["content"]


@pytest.mark.parametrize("original,text", [
    (_FAILURE, _SYNONYM), (_SYNONYM, _FAILURE), (_FAILURE, _NOT_SUCCESSFUL), (_NOT_SUCCESSFUL, _FAILURE),
    (_SIGNED_FAILURE, "合同 A 已签署。"), (_SIGNED_FAILURE.replace("未能", "没有"), "合同 A 已签署。"),
])
def test_qualified_revision_round_trip(desk, request, original, text):
    from test_knowledge_history_preview import reopen
    from test_knowledge_wiki_publication import rebind

    client, _, _, view = desk
    view["documents"][0] = document(paths.case_root("7") / HEAD, 1, "支付说明.txt", original.encode())
    view["pages"][0].update(title="支付说明", content=original)
    current = rebind(desk)
    draft = change(current, text)
    assert post(client, current, "draft", draft=draft, request=3, stamp=1).status_code == 200
    edited = publish(client, current, **draft)
    assert row(edited)["content"] == text
    client, cold = reopen(client, request)
    assert row(cold)["content"] == text
    prior = publish(client, cold, wiki=True, id="p-guide", version=2, restore=1)
    history = post(client, prior, "versions", id="p-guide").json()["versions"]
    assert history[1]["restorable"] and history[1]["content"] == text
    restored = publish(client, prior, wiki=True, id="p-guide", version=3, restore=2)
    files, offline = exports(client, restored)
    assert row(restored)["version"] == 4 and row(offline)["edited"]
    assert row(restored)["content"] == row(offline)["content"] == text
    assert any(text in body and "status: user-revised" in body and "提炼原稿出处" in body for body in files.values())
    assert lookup.wiki_page("7", "guide")["content"] == original


@pytest.mark.parametrize("subtotal", ["", "合计"])
@pytest.mark.parametrize("repeat", ["", "合同 "])
@pytest.mark.parametrize("reverse", [True, False])
def test_nested_advance(tmp_path, repeat, reverse, subtotal):
    a, b = ("B", "A") if reverse else ("A", "B")
    original = f"合同 {a}（预付款{subtotal}100元）和 {repeat}{b} 合计金额900元。"
    doc = document(tmp_path, 1, "合同.txt", original.encode())
    for record, text, ok in [
        (a, f"合同 {a} 预付款100元。", True), (b, f"合同 {b} 预付款100元。", False),
        (a, f"合同 {a} 金额900元。", False), (b, f"合同 {b} 金额900元。", False),
        ("A、B", "合同 A、B 合计金额900元。", True),
    ]:
        verify(tmp_path, [doc], [(doc, doc["chunks"][0])], f"合同 {record} 的金额？", text,
               answer_ok=ok, page_ok=ok)


@pytest.mark.parametrize("reverse", [True, False])
@pytest.mark.parametrize("split", [True, False])
@pytest.mark.parametrize("other,ok", [
    ("A 金额100元", False), ("A 金额900美元", False), ("B 金额99元", False),
    ("A 金额900元", True), ("C 金额80元", True), ("A 违约金80元", True),
    ("A 金额100元，已更正为900元", True),
])
def test_each_member_competition(tmp_path, other, ok, reverse, split):
    group = "合同 A、B 每份金额900元。"
    member = f"合同 {other}。"
    lines = [member, group] if reverse else [group, member]
    doc = (split_doc(tmp_path, *lines) if split else
           document(tmp_path, 1, "合同.txt", "".join(lines).encode()))
    chunk, = [c for c in doc["chunks"] if group in c["content"]]
    verify(tmp_path, [doc], [(doc, chunk)], "合同 A、B 的金额？", group, answer_ok=ok, page_ok=ok)
    if not ok:
        chunk, = [c for c in doc["chunks"] if member in c["content"]]
        verify(tmp_path, [doc], [(doc, chunk)], f"合同 {other[0]} 的金额？", member, answer_ok=False, page_ok=False)


@pytest.mark.parametrize("source,text,ok", [
    (_ADVANCE.replace("和 B", "和 B（预付款200元）"), "合同 B 预付款200元。", True),
    (_EACH, "合同 A 金额900元。", True),
    (_EACH_CONFLICT, "合同 B 金额900元。", True),
    (_EACH + "\n\n合同 B 金额900美元。", _EACH, False),
    (_EACH_CONFLICT, _EACH, False),
    (_TOTAL, "合同 B 金额900元。", False),
    (_INCOMPLETE.replace("未完成", "未成功"), "合同 A 已支付100元。", False),
    (_INCOMPLETE.replace("未完成", "未能确认"), "合同 A 支付成功。", False),
    ("合同 A 已支付100元，收款人：李四，但未完成。", "合同 A 支付成功。", False),
    ("合同 A 收款人：李四，已支付100元，但未完成。", "合同 A 已支付100元。", False),
    ("合同 A 已支付100元，收款人：李四，合同 B 支付未完成。", "合同 A 支付成功。", True),
    ("合同 A（已签署）。", "合同 A 已签署。", True),
    ("合同 A（已签署）和合同 B（未签署）合计金额900元。", "合同 B 未签署。", True),
    ("合同 A（已签署），无法确认合同 B（已签署）。", "合同 A 已签署。", True),
    (_CEILING, "合同 A 金额不超过900元。", True),
    (_CEILING, "合同 A 金额低于900元。", False),
    ("合同 A 金额为900元（该金额仅为最高限额）。", "合同 A 金额不超过900元。", True),
    ("合同 A 金额为900元。该金额仅为最高限额。", "合同 A 金额900元。", False),
    ("合同 A 金额为900元。该金额仅为最高限额。", "合同 A 金额至多900元。", True),
    ("合同 A 金额为900元，合同 B 金额最高限额为100元。", "合同 A 金额900元。", True),
    (_TRANSFER, "合同 A：张三是付款人，李四是收款人", True),
    (_TRANSFER, "合同 A：李四是收款人，张三是付款人", True),
    (_TRANSFER, "合同 A：王五是收款人，张三是付款人", False),
    (_TRANSFER, "合同 A：李四是收款人，王五是付款人", False),
    (_DUE, _ACTUAL.replace("付款人", "支付人"), False),
    (_DUE, _ACTUAL.replace("实际", ""), True),
    (_DUE, "| 合同编号 | 实际付款人 |\n|---|---|\n| A | 张三 |", False),
    (_DUE + _PAID, _ACTUAL, True),
    (_DUE + "合同 A 李四已支付100元。", _ACTUAL, False),
    (_REFUND, "合同 A 退款已完成，其性质不属于投资收益", True),
    (_REFUND, "合同 A 退款已完成。其性质为投资收益。", False),
    (_REFUND, "合同 A 退款已完成。其性质不属于投资收益。", True),
    (_REFUND, "合同 A 退款已完成（其性质为投资收益）。", False),
    (_REFUND, "合同 A 退款已完成。", True),
    (_REFUND, "合同 A 退款不属于投资收益。", True),
    (_REFUND.replace("不属于", "属于"), "合同 A 退款已完成，其性质不属于投资收益。", False),
    (_REFUND + "合同 B 退款属于投资收益。", "合同 B 退款属于投资收益。", True),
    ("合同 A 支付未完成。", _NOT_SUCCESSFUL, False),
    ("合同 A 尚未支付。", _NOT_SUCCESSFUL, False),
    ("合同 A 未能确认支付成功。", _NOT_SUCCESSFUL, False),
])
def test_combined_controls(tmp_path, source, text, ok):
    doc = document(tmp_path, 1, "明细.md", source.encode())
    verify(tmp_path, [doc], [(doc, doc["chunks"][0])], "", text, answer_ok=ok, page_ok=ok)


@pytest.mark.parametrize("source,text,ok", [
    ("合同 A（已签署），合同 B 金额合计900元。", "合同 B 金额900元。", True),
    ("合同 A（预付款100元），合同 B 金额合计900元。", "合同 B 金额900元。", True),
    ("合同 A（预付款100元）但未能确认。", "合同 A 预付款100元。", False),
    ("合同 A（已签署）尚未付款。", "合同 A 已签署。", True),
    ("合同 A（已签署）是否属实尚未确认。", "合同 A 已签署。", False),
    ("合同 A（已签署）和合同 B（未签署）合计金额900元。", "合同 A 已签署。", True),
    ("合同 A 金额900元，该金额为最高下限。", "合同 A 金额不超过900元。", False),
    ("合同 A 金额900元，该金额为最高下限。", "合同 A 金额900元。", False),
    ("合同 A 金额900元，该金额为最高限额。合同 B 金额100元。", "合同 B 金额100元。", True),
    (_TRANSFER, "合同 A：付款人：，李四是收款人。", False),
    (_TRANSFER, "合同 A：王五是付款人。李四是收款人。", False),
    (_TRANSFER, "合同 A：张三是付款人。李四是收款人。", True),
    (_DUE, "合同 A 张三是实际付款人，应付金额100元。", False),
    (_DUE, "合同 A 张三应支付100元，实际付款人：张三。", False),
    (_DUE + _PAID, _ACTUAL.replace("应付金额", "已支付金额"), True),
    (_DUE + _PAID, _ACTUAL.replace("付款人", "支付人"), True),
    (_REFUND, "合同 A 退款已完成。其性质为保证金。", False),
    (_REFUND + "合同 B 退款属于投资收益。", "合同 A 退款已完成，其性质为投资收益。", False),
    ("合同 A 退款已完成。其性质不属于投资收益。", "合同 A 退款不属于投资收益。", True),
    ("合同 A 未能确认支付失败。", _NOT_SUCCESSFUL, False),
    (_NOT_SUCCESSFUL, "合同 A 支付未完成。", False),
    (_NOT_SUCCESSFUL, "合同 A 尚未支付。", False),
    ("合同 A 退款已完成，合同 B 退款已完成。其性质为投资收益。",
     "合同 A 退款已完成，合同 B 退款已完成。其性质为投资收益。", False),
    (_DUE + _PAID, "合同 A 张三是实际付款人，应付金额100元。", True),
    (_DUE + _PAID, "合同 A 张三应支付100元，实际付款人：张三。", True),
])
def test_composite_boundaries(tmp_path, source, text, ok):
    doc = document(tmp_path, 1, "明细.md", source.encode())
    verify(tmp_path, [doc], [(doc, doc["chunks"][0])], "", text, answer_ok=ok, page_ok=ok)


@pytest.mark.parametrize("statement,ok", [
    ("X 是付款人，李四是收款人", False),
    ("王五是付款人、李四是收款人", False), ("张三是付款人、李四是收款人", True),
    ("王五是付款人，李四是实际收款人", False), ("张三是付款人，李四是实际收款人", True),
    ("付款人为王五，收款人为李四", False), ("付款人为张三，收款人为李四", True),
    ("王五是实际付款人，李四是实际收款人", False), ("张三是实际付款人，李四是实际收款人", True),
])
def test_each_named_side(tmp_path, statement, ok):
    doc = document(tmp_path, 1, "支付.txt", _TRANSFER.encode())
    verify(tmp_path, [doc], [(doc, doc["chunks"][0])], "合同 A 的情况？", "合同 A：" + statement,
           answer_ok=ok, page_ok=ok)


@pytest.mark.parametrize("records", ["合同 A、B", "合同 B 和合同 A"])
@pytest.mark.parametrize("other,ok", [
    ("金额100元", False), ("金额900美元", False), ("违约金100元", True),
    ("金额900元", True), ("金额100元，已更正为900元", True),
])
def test_parenthesized_group(tmp_path, records, other, ok):
    total = f"{records}（两份合计金额900元）。"
    each = f"{records}（每份金额900元）。"
    member = f"合同 A {other}。"
    docs = [document(tmp_path, 1, "合计.txt", total.encode()),
            document(tmp_path, 2, "每份.txt", (each + member).encode())]
    for index, question, text, allow in [
        (0, "合同 A、B 的金额？", "合同 A、B 合计金额900元。", True),
        (0, "合同 A 的金额？", "合同 A 金额900元。", False),
        (0, "合同 B 的金额？", "合同 B 金额900元。", False),
        (1, "合同 B 的金额？", "合同 B 金额900元。", True),
        (1, "合同 A、B 的金额？", "合同 A、B 每份金额900元。", ok),
    ]:
        doc = docs[index]
        verify(tmp_path, [doc], [(doc, doc["chunks"][0])], question, text, answer_ok=allow, page_ok=allow)


@pytest.mark.parametrize("reverse", [False, True])
@pytest.mark.parametrize("value", ["100元", "900美元"])
def test_each_note_split(tmp_path, reverse, value):
    each, member = "合同 A、B（每份金额900元）。", f"合同 A 金额{value}。"
    doc = split_doc(tmp_path, *([member, each] if reverse else [each, member]))
    for claim in (each, member):
        chunk, = [c for c in doc["chunks"] if claim in c["content"]]
        verify(tmp_path, [doc], [(doc, chunk)], "", claim, answer_ok=False, page_ok=False)


@pytest.mark.parametrize("original,text,allowed", [
    (_REFER_PAYMENT, "合同 A 已支付100元。", False),
    ("合同 A 已支付100元。该笔支付尚未确认。", "合同 A 支付成功。", False),
    ("合同 A 收款人：李四，已支付100元，该笔付款尚未确认。", "合同 A 支付成功。", False),
    ("合同 A 已支付100元，合同 B 支付尚未确认。", "合同 A 支付成功。", True),
    ("合同 A 已支付100元，该笔退款尚未确认。", "合同 A 支付成功。", True),
    (_UNSIGNED, _SIGNED_FAILURE.replace("未能", "没有"), False),
    (_UNSIGNED, _SIGNED_FAILURE.replace("已签署", "未签署"), True),
    (_SIGNED_FAILURE, _SIGNED_FAILURE.replace("未能", "没有"), True),
    (_SIGNED_FAILURE.replace("未能", "没有"), _SIGNED_FAILURE, True),
    ("合同 A（已签署）支付尚未确认。", "合同 A 已签署。", True),
    ("未能确认合同 A（已签署）。", "合同 A 已签署。", False),
    (_EXCLUSIVE, "合同 A 金额不超过900元。", False),
    (_EXCLUSIVE, "合同 A 金额小于900元。", True),
    (_EXCLUSIVE.replace("，", "。"), "合同 A 金额900元。", False),
    (_EXCLUSIVE.replace("，", "。"), "合同 A 金额小于900元。", True),
    ("合同 A 金额900元。", _EXCLUSIVE.replace("，", "。"), False),
    (_EXCLUSIVE + "合同 B 金额900元。", "合同 B 金额900元。", True),
    (_PENDING_ROLE, "合同 A 张三是实际付款人。", False),
    (_TRANSFER, _ANNOTATED_ROLE.replace("王五", "张三"), True),
    (_TRANSFER, "合同 A：张三是付款人（已支付100元），王五是收款人", False),
    (_TRANSFER, "合同 A：李四是收款人，王五是付款人（已支付100元）", False),
    (_TRANSFER, "合同 A：李四是收款人，张三是付款人（已支付100元）", True),
    (_DAYS, "合同 A 今日退款属于投资收益。", True),
    (_DAYS, "合同 A 昨日退款已完成。", True),
    (_DAYS, "合同 A 昨日退款已完成，其性质为投资收益。", False),
    (_DAYS, "合同 A 退款属于投资收益。", False),
    (_DAYS.replace("。其", "，其"), _YESTERDAY, False),
    (_DAYS.replace("。其", "，其"), "合同 A 今日退款属于投资收益。", True),
    ("合同 A 今日退款已完成。其性质为投资收益。合同 A 昨日退款已完成。", _YESTERDAY, False),
    ("合同 A 今日退款已完成，合同 A 昨日退款已完成，其性质为投资收益。", _YESTERDAY, True),
    ("合同 A 昨日退款属于投资收益。合同 A 今日退款并非投资收益。", _YESTERDAY, True),
    ("合同 A 昨日退款属于保证金。合同 A 今日退款属于投资收益。", _YESTERDAY, False),
    ("合同 A 张三退款已完成。合同 A 李四退款已完成。其性质为投资收益。", "合同 A 张三退款属于投资收益。", False),
    ("合同 A 张三退款已完成。合同 A 李四退款已完成。其性质为投资收益。", "合同 A 李四退款属于投资收益。", True),
    (_REFUND, _DENY_KIND, True),
    (_DENY_KIND, "合同 A 退款不属于投资收益。", True),
    (_DENY_KIND, "合同 A 退款属于投资收益。", False),
    (_DENY_KIND, "合同 A 退款属于保证金。", False),
    ("合同 A 退款已完成。", _DENY_KIND, False),
])
def test_action_references(tmp_path, original, text, allowed):
    doc = document(tmp_path, 1, "记录.txt", original.encode())
    verify(tmp_path, [doc], [(doc, doc["chunks"][0])], "", text, answer_ok=allowed, page_ok=allowed)


@pytest.mark.parametrize("original,text,allowed", [
    ("合同 A（已签署）未能支付。", "合同 A 已签署。", True),
    ("合同 A（已签署）未能确认支付成功。", "合同 A 已签署。", True),
    ("合同 A（已签署）仍未确认。", "合同 A 已签署。", False),
    ("合同 A 已支付100元，收款人：李四。该笔支付尚未确认。", "合同 A 支付成功。", False),
    ("合同 A 张三已支付100元，李四已支付200元，该笔支付尚未确认。", "合同 A 张三已支付100元。", True),
    ("合同 A 张三已支付100元，李四已支付200元，该笔支付尚未确认。", "合同 A 李四已支付200元。", False),
    (_EXCLUSIVE.replace("不含本数", "含本数"), "合同 A 金额不超过900元。", True),
    (_EXCLUSIVE.replace("不含本数", "含本数"), "合同 A 金额小于900元。", False),
    ("合同 A 今日已退款，其性质为投资收益。", "合同 A 今日退款属于投资收益。", True),
    ("合同 A 今日已退款，其性质为投资收益。", _YESTERDAY, False),
    ("合同 A 今日退款已完成，其性质：并非投资收益。", "合同 A 今日退款不属于投资收益。", True),
    ("合同 A 今日退款属于投资收益。", "合同 A 今日退款性质并非投资收益。", False),
    ("合同 A 向张三退款已完成。合同 A 向李四退款已完成。其性质为投资收益。",
     "合同 A 向李四退款属于投资收益。", True),
    ("合同 A 向张三退款已完成。合同 A 向李四退款已完成。其性质为投资收益。",
     "合同 A 向张三退款属于投资收益。", False),
])
def test_independent_actions(tmp_path, original, text, allowed):
    doc = document(tmp_path, 1, "记录.txt", original.encode())
    verify(tmp_path, [doc], [(doc, doc["chunks"][0])], "合同 A 的情况？", text,
           answer_ok=allowed, page_ok=allowed)


@pytest.mark.parametrize("day,ok", [("昨日", False), ("今日", True)])
def test_question_cannot_change_the_classified_refund(tmp_path, day, ok):
    original = "合同 A 今日退款已完成。其性质为投资收益。"
    doc = document(tmp_path, 1, "记录.txt", original.encode())
    verify(tmp_path, [doc], [(doc, doc["chunks"][0])], f"合同 A {day}退款的性质？",
           "合同 A 退款属于投资收益。", answer_ok=ok, page_ok=True)


@pytest.mark.parametrize("total,ok", [(900, False), (1800, True)])
@pytest.mark.parametrize("reverse", [False, True])
@pytest.mark.parametrize("index", [0, 1], ids=["total", "each"])
def test_same_group_across_parts(tmp_path, total, ok, reverse, index):
    lines = [f"合同 A、B（两份合计金额{total}元）。", "合同 A、B（每份金额900元）。合同 A 金额900元。"]
    doc = split_doc(tmp_path, *(lines[::-1] if reverse else lines))
    if not reverse and total == 900:
        assert doc["sha256"] == _GROUP_DIGEST
    claim = [f"合同 A、B 合计金额{total}元。", "合同 A、B 每份金额900元。"][index]
    chunk = doc["chunks"][1 - index if reverse else index]
    result = verify(tmp_path, [doc], [(doc, chunk)], "合同 A、B 的金额？", claim, answer_ok=ok, page_ok=ok)
    if not ok:
        assert result["ids"] == [doc["id"]] and "金额" in result["text"]
        verify(tmp_path, [doc], [(doc, c) for c in doc["chunks"]], "合同 A、B 的金额？", claim,
               answer_ok=False, page_ok=False)


@pytest.mark.parametrize("index,claim", [(0, "合同 A、B 合计金额900元。"), (1, "合同 A、B 每份金额900元。")])
def test_disputed_group_publication(desk, index, claim):
    from test_knowledge_wiki_publication import rebind

    client, _, _, view = desk
    doc = document(paths.case_root("7") / HEAD, 1, "合同.txt", _GROUP_ORIGINAL.encode())
    assert doc["sha256"] == _GROUP_DIGEST and len(doc["parts"]) == 2
    part = doc["parts"][index]
    view["documents"][0] = doc
    view["pages"][0].update(title=claim, aliases=[claim], content=claim, summary=claim,
                            source_refs=[part["id"]], chunk_refs=[doc["chunks"][index]["id"]])
    current = rebind(desk)
    page = row(current)
    assert page["masked"] and page["pending"] and page["risk"] and page["excerpt"]
    assert page["anchors"] == {doc["id"]: part["positions"]}
    assert page["draft"] == claim and not page["aliases"] and not page["summary"]
    original = _GROUP_ORIGINAL.splitlines()[0 if index == 0 else -1]
    assert original in page["content"] and page["title"].startswith("待核：合同 A、B（")
    files, offline = exports(client, current)
    assert row(offline)["content"] == page["content"] and row(offline)["pending"]
    assert claim not in str(offline) and claim not in "\n".join(files.values())
    assert any("status: source-excerpt" in body and original in body for body in files.values())


@pytest.mark.parametrize("original,text,ok", [
    (_RESERVED.replace("未能", "没有"), "合同 A 已签署。", False),
    (_RESERVED, "合同 A 支付没有成功。", False),
    ("“合同 A（已签署）已支付100元”的说法尚未确认。", "合同 A 已支付100元。", False),
    ("“合同 A（已签署）已支付100元”的说法尚未确认。", "合同 A 支付成功。", False),
    ("“合同 A（已签署）支付没有成功”的说法尚未确认。", "合同 A 支付未能成功。", False),
    (_RESERVED + "合同 B（已签署）支付失败。", "合同 B 已签署。", True),
    ("合同 A 今日退款已完成。“合同 B 已退款”的说法尚未确认。该笔退款属于投资收益。",
     "合同 A 今日退款属于投资收益。", False),
    (_DISPUTED, "合同 A 今日退款属于投资收益。", False),
    (_DISPUTED, "合同 A 今日退款不属于投资收益。", False),
    ("合同 A 今日退款已完成。该笔退款属于投资收益。", "合同 A 今日退款属于投资收益。", True),
    ("合同 A 向李四退款已完成。该笔退款属于投资收益。", "合同 A 向李四退款属于投资收益。", True),
    (_ADVANCE_PAID, "合同 A 已支付预付款100元。", False),
    (_ADVANCE_PAID.replace("，该笔", "。该笔"), "合同 A 支付成功。", False),
    (_ADVANCE_PAID.replace("，该笔支付尚未确认", ""), "合同 A 已支付预付款100元。", True),
    (_ADVANCE_PAID.replace("该笔支付", "该笔退款"), "合同 A 已支付预付款100元。", True),
    (_ADVANCE_PAID.replace("该笔支付", "合同 B 支付"), "合同 A 已支付预付款100元。", True),
    ("合同 A 张三已支付预付款100元，李四已支付预付款200元，该笔支付尚未确认。", "合同 A 张三已支付预付款100元。", True),
    ("合同 A 张三已支付预付款100元，李四已支付预付款200元，该笔支付尚未确认。", "合同 A 李四已支付预付款200元。", False),
    (_TRANSFER, _TWO_SIDES.replace("王五", "张三"), True),
    (_TRANSFER, _TWO_SIDES.replace("王五", "张三").replace("李四", "王五"), False),
    (_TRANSFER, _TWO_SIDES.replace("王五", "X"), False),
    (_TRANSFER, "合同 A：收款人李四、付款人X（已支付100元）", False),
    (_TRANSFER, "合同 A：收款人李四、付款人张三（已支付100元）", True),
    (_TRANSFER, "合同 A：付款人张三、王五（已支付100元）", False),
    (_TRANSFER, "合同 A：李四是收款人、张三是付款人（已支付200元）", False),
])
def test_scoped_qualifiers(tmp_path, original, text, ok):
    doc = document(tmp_path, 1, "明细.txt", original.encode())
    verify(tmp_path, [doc], [(doc, doc["chunks"][0])], "", text, answer_ok=ok, page_ok=ok)


@pytest.mark.parametrize("day,answer,ok,page_ok", [
    ("昨日", "投资收益", False, True), ("今日", "投资收益", True, True), ("今日", "保证金", False, True),
    ("昨日", "合同 A 退款属于投资收益。", False, False), ("今日", "合同 A 退款属于投资收益。", True, False),
])
def test_refund_nature_answer(tmp_path, day, answer, ok, page_ok):
    doc = document(tmp_path, 1, "明细.txt", _DAYS.encode())
    verify(tmp_path, [doc], [(doc, doc["chunks"][0])], f"合同 A {day}退款的性质？", answer,
           answer_ok=ok, page_ok=page_ok)


@pytest.mark.parametrize("other,claim,ok", [
    ("合同 B 和合同 A 每份金额900元。", "合同 A、B 合计金额900元。", False),
    ("合同 B 和合同 A 每份金额900元。", "合同 B 金额900元。", False),
    ("合同 A、B 今日每份金额900元。", "合同 A、B 合计金额900元。", False),
    ("合同 A、B 每份金额450美元。", "合同 A、B 合计金额900元。", False),
    ("合同 A、B 每份金额900元，已更正为450元。", "合同 A、B 每份金额900元。", False),
    ("合同 B 和合同 A 每份金额900元。合同 A 违约金200元。", "合同 A 违约金200元。", True),
    ("合同 A、C 每份金额900元。", "合同 A、B 合计金额900元。", True),
    ("合同 A、B 每份预付款900元。", "合同 A、B 合计金额900元。", True),
    ("合同 A、B 每份金额450元。", "合同 A、B 合计金额900元。", True),
    ("合同 A、B 每份金额450元。", "合同 B 金额450元。", True),
    ("合同 A、B 每份金额450.01元。", "合同 A、B 合计金额900元。", False),
    ("合同 A、B 每份金额900元，已更正为450元。", "合同 A、B 合计金额900元。", True),
    ("合同 A、B 每份金额900元，已更正为450元。", "合同 A、B 每份金额450元。", True),
])
def test_group_counterevidence(tmp_path, other, claim, ok):
    doc = document(tmp_path, 1, "分组.txt", (_GROUP_NOTE + other).encode())
    verify(tmp_path, [doc], [(doc, doc["chunks"][0])], "", claim, answer_ok=ok, page_ok=ok)


@pytest.mark.parametrize("total,each", [
    ("昨日合计金额900元", "今日每份金额900元"),
    ("合计金额0.06元", "每份金额0.03元"),
])
def test_compatible_scoped_groups(tmp_path, total, each):
    first, last = [f"合同 A、B {value}。" for value in (total, each)]
    doc = split_doc(tmp_path, first, last)
    for index, text in enumerate((first, last)):
        for cited in (0, 1):
            verify(tmp_path, [doc], [(doc, doc["chunks"][cited])], "", text,
                   answer_ok=index == cited, page_ok=index == cited)


@pytest.mark.parametrize("original,answer,ok", [
    (_DISPUTED, "投资收益", False),
    ("合同 A 今日退款不属于投资收益。", "不属于投资收益", True),
    ("合同 A 今日退款不属于投资收益。", "投资收益", False),
    ("合同 A 今日退款已完成。合同 A 昨日退款属于投资收益。", "投资收益", False),
])
def test_refund_polarity_in_short_answer(tmp_path, original, answer, ok):
    doc = document(tmp_path, 1, "明细.txt", original.encode())
    verify(tmp_path, [doc], [(doc, doc["chunks"][0])], "合同 A 今日退款的性质？", answer,
           answer_ok=ok, page_ok=True)


@pytest.mark.parametrize("source,question,claim,ok", [
    pytest.param(_DISPUTED_UNIT, "合同 A 的币种是什么？", _UNIT_CLAIM, False, id="W1-unit"),
    pytest.param("合同 A、B 每份金额450美元。", "合同 A 的币种是什么？", _UNIT_CLAIM, True, id="W1-unit-ok"),
    pytest.param(_DISPUTED_UNIT + _UNIT_CLAIM, "合同 A 的币种是什么？", _UNIT_CLAIM, True, id="W1-independent"),
    pytest.param(_TOTAL_LIMIT + _EACH_LIMIT, _GROUP_Q, _TOTAL_LIMIT, False, id="W2-total"),
    pytest.param(_TOTAL_LIMIT + _EACH_LIMIT, _GROUP_Q, _EACH_LIMIT, False, id="W2-each"),
    pytest.param("合同 A、B 今天合计金额900元。合同 A、B 今日合计金额900元。",
                 _GROUP_Q, "合同 A、B 今日合计金额900元。", True, id="W2-same-day"),
    pytest.param("合同 A、B 今天合计金额900元。合同 A、B 今日合计金额901元。",
                 _GROUP_Q, "合同 A、B 今日合计金额900元。", False, id="W2-same-day-conflict"),
    pytest.param(_TWO_REFUNDS, "合同 A 今日退款200元的性质？",
                 "合同 A 今日已退款200元。该笔退款属于投资收益。", True, id="W5-second"),
    pytest.param(_TWO_REFUNDS, "合同 A 今日退款100元的性质？",
                 "合同 A 今日已退款100元。该笔退款属于投资收益。", False, id="W5-first"),
    pytest.param(_TWO_REFUNDS, "合同 A 今日退款的金额？", "合同 A 今日退款金额200元。", False, id="W5-ambiguous"),
    pytest.param(_TWO_REFUNDS + "该笔退款不属于投资收益。", "合同 A 今日退款200元的性质？",
                 "合同 A 今日已退款200元。该笔退款属于投资收益。", False, id="W5-opposite"),
    pytest.param(_MEMBER_DISPUTE, _AMOUNT_Q, "合同 A 金额100元。", False, id="W1-member"),
    pytest.param(_REFUND_CHAIN, _CATEGORY_Q, "合同 A 今日退款是投资收益。", False, id="W5-chain"),
    pytest.param(_JOINT_PAYMENT, _AMOUNT_Q, "合同 A 金额900元。", True, id="W7-price"),
    pytest.param(_JOINT_PAYMENT, "", "合同 A 张三已支付100元。", False, id="W7-payer"),
    pytest.param("合同 A、B 合计金额900元。合同 A、B 每份金额900元，尚未更正为450元。",
                 _GROUP_Q, "合同 A、B 合计金额900元。", False, id="W2-correction"),
    pytest.param("合同 A、B 今天合计金额900元。合同 A、B 今日每份金额900元。",
                 _GROUP_Q, "合同 A、B 今日每份金额900元。", False, id="W2-day"),
    pytest.param("合同 A、B 合计金额小于1800元。合同 A、B 每份金额900元。",
                 _GROUP_Q, "合同 A、B 每份金额900元。", False, id="W2-limit"),
    pytest.param(_SUBGROUP, "合同 C 的金额？", "合同 C 金额900元。", False, id="W3-member"),
    pytest.param(_SUBGROUP, "合同 A、B 的预付款？", "合同 A、B 预付款合计100元。", True, id="W3-subtotal"),
    pytest.param(_SUBGROUP, "合同 A、B、C 的金额？", "合同 A、B、C 合计金额900元。", True, id="W3-total"),
    pytest.param(_QUOTED_PRICE, _AMOUNT_Q, "合同 A 金额900元。", False, id="W4-price"),
    pytest.param(_QUOTED_PRICE, "", "合同 A 已签署。", False, id="W4-signed"),
])
def test_fact_scope(tmp_path, source, question, claim, ok):
    doc = document(tmp_path, 1, "明细.txt", source.encode())
    verify(tmp_path, [doc], [(doc, doc["chunks"][0])], question, claim, answer_ok=ok, page_ok=ok)


@pytest.mark.parametrize("members,total,each,ok", [
    ("A、B", "合计金额不超过1800元", "每份金额不少于900元", True),
    ("A、B", "合计金额不超过1800元", "每份金额高于900元", False),
    ("A、B", "合计金额高于1800元", "每份金额不超过900元", False),
    ("A、B", "合计金额小于1801元", "每份金额高于900元", True),
    ("A、B、C", "合计金额小于1801元", "每份金额高于900元", False),
    ("A、B", "昨日合计金额小于1800元", "今日每份金额高于900元", True),
    ("A、B", "合计金额不超过1800元", "每份金额不少于900美元", False),
])
def test_group_limits(tmp_path, members, total, each, ok):
    statements = [f"合同 {members} {bound}。" for bound in (total, each)]
    doc = document(tmp_path, 1, "明细.txt", "".join(statements).encode())
    for text in statements:
        verify(tmp_path, [doc], [(doc, doc["chunks"][0])], f"合同 {members} 的金额？", text,
               answer_ok=ok, page_ok=ok)


@pytest.mark.parametrize("unit", ["100元", "200美元"])
def test_refund_question_must_match_the_cited_action(tmp_path, unit):
    doc = document(tmp_path, 1, "明细.txt", _TWO_REFUNDS.encode())
    verify(tmp_path, [doc], [(doc, doc["chunks"][0])], f"合同 A 今日退款{unit}的性质？",
           "合同 A 今日已退款200元。该笔退款属于投资收益。", answer_ok=False, page_ok=True)


@pytest.mark.parametrize("amount,ok", [(100, False), (200, True)])
def test_classification_of_one_refund(tmp_path, amount, ok):
    from test_knowledge_projection import _reply

    source = _TWO_REFUNDS
    doc = document(tmp_path, 1, "明细.txt", source.encode())
    question = f"合同 A 今日退款{amount}元的性质？"
    claim = "合同 A 今日退款属于投资收益。"
    shown, refs, held = evidence.verified_answer(tmp_path, [doc], [_reply(doc, doc["chunks"][0])], question, claim)
    assert (not held, shown == claim) == (ok, ok)
    assert refs == [doc["id"]]
    assert review.ungrounded_claim(claim, source, question) != ok


@pytest.mark.parametrize("day,ok", [("昨日", False), ("今日", True)])
@pytest.mark.parametrize("text", ["投资收益。来源：《明细.txt》", "投资收益（来源：《明细.txt》）。",
                                  "来源：《明细.txt》\n投资收益", "投资收益，见《明细.txt》。"])
def test_short_category_with_citation(tmp_path, day, ok, text):
    doc = document(tmp_path, 1, "明细.txt", _DAYS.encode())
    verify(tmp_path, [doc], [(doc, doc["chunks"][0])], f"合同 A {day}退款的性质？",
           text, answer_ok=ok, page_ok=True)


@pytest.mark.parametrize("parts", [(0,), (1,), (0, 1)])
def test_member_counterevidence_across_parts(tmp_path, parts):
    doc = split_doc(tmp_path, _GROUP_NOTE, _EACH_NOTE)
    print("member", doc["sha256"], "returned", parts)
    verify(tmp_path, [doc], [(doc, doc["chunks"][i]) for i in parts], _AMOUNT_Q,
           "合同 A 金额100元。", answer_ok=False, page_ok=False)


@pytest.mark.parametrize("source,claim,ok", [
    (_MEMBER_DISPUTE, "合同 B 金额900元。", False),
    (_MEMBER_DISPUTE.replace("100元", "900美元"), "合同 A 金额900美元。", False),
    (_MEMBER_DISPUTE.replace("100元", "900元"), "合同 A 金额900元。", True),
    (_MEMBER_DISPUTE + "合同 A 违约金200元。", "合同 A 违约金200元。", True),
    ("合同 A、B 合计金额不超过1800元。合同 A、B 每份金额900元。", "合同 A、B 每份金额900元。", True),
    ("合同 A、B 合计金额不超过1800元。合同 A、B 每份金额900元。", "合同 A、B 合计金额1800元。", False),
    ("合同 A、B 合计金额1800元。合同 A、B 每份金额高于900元。", "合同 A、B 合计金额1800元。", False),
    ("合同 A、B 合计金额900元。合同 A、B 每份金额900元，已更正为450元。", "合同 A、B 合计金额900元。", True),
    ("合同 A、B 今日合计金额900元。合同 A、B 今日每份金额900元，昨日更正为450元。", "合同 A、B 今日合计金额900元。", False),
    (_SUBGROUP, "合同 A 预付款100元。", False),
    (_SUBGROUP, "合同 C 预付款100元。", False),
    (_QUOTED_PRICE + "合同 A 金额900元。", "合同 A 金额900元。", True),
    (_REFUND_CHAIN, "合同 A 今日退款已完成。", True),
    (_REFUND_CHAIN, "合同 A 今日退款不属于投资收益。", False),
    ("合同 A 今日退款已完成。该笔退款不属于投资收益。该笔退款属于投资收益。", "合同 A 今日退款不属于投资收益。", False),
    ("合同 A 今日退款已完成。该笔退款属于投资收益。", "合同 A 今日退款属于投资收益。", True),
    ("合同 A 今日退款已完成。该笔退款属于投资收益。合同 B 今日退款不属于投资收益。", "合同 A 今日退款属于投资收益。", True),
])
def test_scope_controls(tmp_path, source, claim, ok):
    doc = document(tmp_path, 1, "明细.txt", source.encode())
    verify(tmp_path, [doc], [(doc, doc["chunks"][0])], "", claim, answer_ok=ok, page_ok=ok)


@pytest.mark.parametrize("original,question,claim,ok", [
    ("合同 A 金额900元。合同 A：实际付款人张三（未确认）。", _AMOUNT_Q, "合同 A 金额900元。", True),
    ("合同 A 金额900元。合同 A：付款人张三、王五。", _AMOUNT_Q, "合同 A 金额900元。", True),
    ("合同 A 金额900元。合同 A 已支付100元，该笔支付尚未确认。", _AMOUNT_Q, "合同 A 金额900元。", True),
    (_JOINT_PAYMENT, "合同 A 实际付款人是谁？", "张三", False),
    (_TWO_REFUNDS,
     "合同 A 今日退款200美元的性质？", "投资收益", False),
    (_TWO_REFUNDS,
     "合同 A 今日退款200元的性质？", "投资收益。来源：《明细.txt》", True),
    (_TWO_REFUNDS,
     "合同 A 今日退款100元的性质？", "投资收益。来源：《明细.txt》", False),
    ("合同 A 今日已退款100元。合同 A 昨日已退款200元。该笔退款属于投资收益。",
     "合同 A 今日退款100元的性质？", "投资收益", False),
    (_REFUND_CHAIN, _CATEGORY_Q, "投资收益。来源：《明细.txt》", False),
    (_REFUND_CHAIN, _CATEGORY_Q, "投资收益", False),
    ("合同 A 今日退款已完成。合同 B 今日退款已完成。该笔退款属于投资收益。", _CATEGORY_Q, "投资收益", False),
    ("合同 A 今日已支付100元。该笔退款属于投资收益。", "合同 A 退款的性质？", "投资收益", False),
    ("合同 A 今日已退款100元，收款人：李四。该笔退款属于投资收益。", "合同 A 今日向李四退款的性质？", "投资收益", True),
    ("合同 A 今日已退款100元，收款人：李四。该笔退款属于投资收益。", "合同 A 今日向王五退款的性质？", "投资收益", False),
])
def test_question_scope_controls(tmp_path, original, question, claim, ok):
    from test_knowledge_projection import _reply

    doc = document(tmp_path, 1, "明细.txt", original.encode())
    shown, refs, held = evidence.verified_answer(tmp_path, [doc], [_reply(doc, doc["chunks"][0])], question, claim)
    assert (not held, shown == claim) == (ok, ok)
    assert review.ungrounded_claim(claim, original, question) != ok


@pytest.mark.parametrize("name,ok", [("明细.txt", True), ("其他.txt", False), ("缺档.txt", False)])
@pytest.mark.parametrize("answer", ["投资收益。来源：《{}》", "## 来源：《{}》\n投资收益。"],
                         ids=["suffix", "heading"])
def test_short_answer_bound_to_named_file(tmp_path, name, ok, answer):
    from test_knowledge_projection import _reply

    docs = [document(tmp_path, 1, "明细.txt", _DAYS.encode()),
            document(tmp_path, 2, "其他.txt", "合同 A 今日退款已完成。".encode())]
    question = "合同 A 今日退款的性质？"
    claim = answer.format(name)
    proof = [_reply(d, d["chunks"][0]) for d in docs]
    shown, refs, held = evidence.verified_answer(tmp_path, docs, proof, question, claim)
    assert (not held, shown == claim) == (ok, ok)


_UNIT_Q = "合同 A 的币种是什么？"
_UNIT_HEADING = "## 来源：《明细.txt》\n美元。"
_REFUND_Q = "合同 A 今日退款200元的性质？"
_FIRST_FULL = _TWO_REFUNDS.replace("已退款100", "已全额退款100")


@pytest.mark.parametrize("source,claim,ok", [
    (_FIRST_FULL, "合同 A 今日已全额退款200元。", False),
    (_FIRST_FULL, "合同 A 今日已退款200元。", True),
    (_FIRST_FULL.replace("已退款200", "已全额退款200"), "合同 A 今日已全额退款200元。", True),
], ids=["other-full", "refunded", "both-full"])
def test_refund_extent_by_action(tmp_path, source, claim, ok):
    doc = document(tmp_path, 1, "明细.txt", source.encode())
    verify(tmp_path, [doc], [(doc, doc["chunks"][0])], "合同 A 今日退款200元的情况？", claim,
           answer_ok=ok, page_ok=ok)


@pytest.mark.parametrize("gap", ["", "\n"], ids=["inline", "newline"])
@pytest.mark.parametrize("amount,ok", [(100, False), (200, True)])
def test_refund_reference_by_action(tmp_path, gap, amount, ok):
    doc = document(tmp_path, 1, "明细.txt", _TWO_REFUNDS.encode())
    answer = f"合同 A 今日已退款{amount}元。{gap}该笔退款属于投资收益。"
    verify(tmp_path, [doc], [(doc, doc["chunks"][0])], _REFUND_Q, answer, answer_ok=ok, page_ok=ok)


@pytest.mark.parametrize("source,ok", [
    (_DISPUTED_UNIT, False), (_DISPUTED_UNIT + _UNIT_CLAIM, True), ("合同 A、B 每份金额450美元。", True),
], ids=["disputed", "explicit", "each"])
@pytest.mark.parametrize("answer", ["美元。", _UNIT_HEADING], ids=["bare", "heading"])
def test_currency_answer_body(tmp_path, source, ok, answer):
    doc = document(tmp_path, 1, "明细.txt", source.encode())
    verify(tmp_path, [doc], [(doc, doc["chunks"][0])], _UNIT_Q, answer, answer_ok=ok, page_ok=True)
    assert review.ungrounded_claim(answer, source, _UNIT_Q) != ok


@pytest.mark.parametrize("name", ["其他.txt", "缺档.txt"])
def test_currency_answer_source(tmp_path, name):
    from test_knowledge_projection import _reply

    docs = [document(tmp_path, 1, "明细.txt", _UNIT_CLAIM.encode()),
            document(tmp_path, 2, "其他.txt", "合同 A 已签署。".encode())]
    proof = [_reply(d, d["chunks"][0]) for d in docs]
    answer = _UNIT_HEADING.replace("明细.txt", name)
    shown, _, held = evidence.verified_answer(tmp_path, docs, proof, _UNIT_Q, answer)
    assert held and shown != answer


@pytest.mark.parametrize("source,question,answer,ok", [
    (_TWO_REFUNDS, _REFUND_Q, "合同 A 今日已退款100元。该笔退款属于投资收益。", False),
    (_TWO_REFUNDS, _REFUND_Q, "合同 A 今日已退款100元。\n该笔退款属于投资收益。", False),
    (_TWO_REFUNDS, _REFUND_Q, "合同 A 今日已退款200元。\n该笔退款属于投资收益。", True),
    (_DISPUTED_UNIT, _UNIT_Q, "美元。", False),
    (_DISPUTED_UNIT, _UNIT_Q, _UNIT_HEADING, False),
    (_DISPUTED_UNIT + _UNIT_CLAIM, _UNIT_Q, _UNIT_HEADING, True),
    ("合同 A、B 每份金额450美元。", _UNIT_Q, _UNIT_HEADING, True),
], ids=["inline", "newline", "matched", "bare", "heading", "explicit", "each"])
def test_action_and_currency_home(desk, monkeypatch, source, question, answer, ok):
    from test_knowledge_wiki_publication import rebind

    client, _, _, view = desk
    folder = paths.case_root("7") / HEAD
    engine.write(folder / "binding.json", {"kb": "syn", "mcp": "/mcp/syn", "bearer": "syn"})
    view["documents"][0] = document(folder, 1, "明细.txt", source.encode())
    view["pages"][0].update(title="明细摘要", content="资料整理。")
    _check_home(client, rebind(desk), monkeypatch, question, answer, ok)


@pytest.mark.parametrize("amount,ok", [(100, True), (200, False)])
def test_question_selects_refund_extent(tmp_path, amount, ok):
    from test_knowledge_projection import _reply

    doc = document(tmp_path, 1, "明细.txt", _FIRST_FULL.encode())
    answer = "合同 A 今日已全额退款。"
    shown, _, held = evidence.verified_answer(tmp_path, [doc], [_reply(doc, doc["chunks"][0])],
                                              f"合同 A 今日退款{amount}元的情况？", answer)
    assert (not held, shown == answer) == (ok, ok)


@pytest.mark.parametrize("index,ok", [(0, False), (1, True)])
def test_currency_answer_part(tmp_path, index, ok):
    from test_knowledge_projection import _reply

    doc = split_doc(tmp_path, "合同 A 已签署。", _UNIT_CLAIM)
    answer = _UNIT_HEADING.replace("明细.txt", doc["parts"][index]["engine_name"])
    proof = [_reply(doc, c) for c in doc["chunks"]]
    shown, _, held = evidence.verified_answer(tmp_path, [doc], proof, _UNIT_Q, answer)
    assert (not held, "美元" in shown) == (ok, ok)


def test_refund_question_keeps_both_explicit_actions(tmp_path):
    doc = document(tmp_path, 1, "明细.txt", _TWO_REFUNDS.encode())
    verify(tmp_path, [doc], [(doc, doc["chunks"][0])], _REFUND_Q, _TWO_REFUNDS, answer_ok=True, page_ok=True)


def test_unresolved_refund_reference_cannot_switch_to_question(tmp_path):
    doc = document(tmp_path, 1, "明细.txt", _TWO_REFUNDS.encode())
    verify(tmp_path, [doc], [(doc, doc["chunks"][0])], _REFUND_Q,
           "合同 A 今日已退款100元。\n\n该笔退款属于投资收益。", answer_ok=False, page_ok=False)
