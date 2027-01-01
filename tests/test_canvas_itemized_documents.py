"""Synthetic published evidence for compound line item and total questions."""
import pytest

from app import analysis_snapshot
from app.services import case_database, canvas_library
from test_canvas_asked import told  # noqa: F401
from test_canvas_questions import PAPERS, _file, book, judge
from test_canvas_query import desktop  # noqa: F401
from test_event_import import csv_rows
from test_folder_evidence import accepted


@pytest.fixture
def books(client, make_case, monkeypatch):
    cid = make_case("Synthetic published fees")
    rows, files, _ = book("papers")
    _, result = accepted(client, cid, [(name, csv_rows(lines)) for name, lines in files.items()], scope_bank=None)
    assert result["ok"] == len(rows)
    _file(monkeypatch, PAPERS)
    yield {"case_id": cid, "analysis_revision": analysis_snapshot.revision(cid)}
    case_database.release(cid)


def test_a_search_only_in_transaction_descriptions_cannot_replace_a_published_fee_answer(told):
    rows, _, questions = book("papers")
    [(_, question, wanted, *_)] = [q for q in questions if q[0] == "p3"]
    _, text = told(question, {"summary": "设备押金"})
    assert not judge("p3", text, wanted, rows), text
    assert "费用清单.xlsx" in text and "没有查到符合条件的流水" not in text


def _known(*chapters):
    return canvas_library.Known(None, [({"id": str(i), "name": f"合成项目明细{i}.xlsx"}, parts)
                                       for i, parts in enumerate(chapters)])


def test_only_the_two_supported_lines_in_one_document_are_found():
    items = ["报价页", "装卸费：人民币 530.65 元", "结算总计 1,245.56 元"]
    lines = ["别的项目 88.00 元"] * 20
    known = _known([*lines, *items], ["无关项目 2026.01 元"])
    for question in ("装卸费多少钱，结算总计是多少？", "结算总计为多少元？装卸费是多少？"):
        _, pairs = canvas_library.titled(known, question)
        assert pairs == [(known.all[0][0], items[1:])]


@pytest.mark.parametrize("other", [
    "装卸费 40.00 元", "结算总计 899.00 元", "装卸费用 900.00 元",
])
def test_a_competing_document_prevents_an_implicit_price_selection(other):
    known = _known(["装卸费 20.00 元", "结算总计 150.00 元"], [other])
    assert not canvas_library.titled(known, "装卸费多少？结算总计多少？")[1]


@pytest.mark.parametrize("amount", [
    "5000 3000 元", "40元另加20元", "4.5万元", "5,00.00 元", "￥3.488", "2026-02-01", "90美元",
    "待核", "1900.00 元，已被修改", "500 元\n另一人 300 元", "0000201500130323",
])
def test_an_ambiguous_figure_or_unit_cannot_select_a_price_list(amount):
    known = _known([f"运杂费 {amount}", "税费合计 1,200.00 元"])
    assert not canvas_library.titled(known, "运杂费多少？税费合计多少？")[1]


def test_a_ledger_question_or_a_missing_original_never_turns_into_a_quotation():
    lines = ["设备款 123.00 元", "付款总额 456.00 元"]
    known = _known(lines)
    assert not canvas_library.titled(known, "实际转账多少钱？流水合计是多少？")[1]
    assert not canvas_library.titled(_known(lines[:1], lines[1:]), "设备款是多少钱？付款总额是多少？")[1]
    known.all[0][0]["unavailable"] = True
    assert not canvas_library.titled(known, "设备款是多少钱？付款总额是多少？")[1]


@pytest.mark.parametrize("qualification", [
    "上述清单作废，调整后的装卸费为40.00元，结算总计为170.00元。",
    "以上无效。", "原数不再执行。", "本页仅供参考。", "上述报价自下月起施行。",
    "本表价格均以千元为单位。", "装 卸 费 调整为 38 元。", "减免 10 元", "更正 170 元",
    "调整后结算总计 170.00 元。", "第二批", "实际执行新标准 40.00 元",
    "新应付费 40.00 元", "更正价款 170.00 元", "另有装车费 50 元",
])
def test_a_price_selection_never_drops_a_qualification_elsewhere_on_the_sheet(qualification):
    items = ["装卸费 20.00 元。", "结算总计 150.00 元。"]
    for at in range(3):
        known = _known([*items[:at], qualification, *items[at:]])
        assert not canvas_library.titled(known, "装卸费多少钱，结算总计是多少？")[1]


@pytest.mark.parametrize("title", ["旧版明细.xlsx", "报价草案.xlsx", "原清单（已作废）.xlsx", "明细-暂定.xlsx"])
def test_a_superseded_file_cannot_answer_an_unqualified_price_question(title):
    known = _known(["装卸费 20.00 元", "结算总计 150.00 元"])
    known.all[0][0]["name"] = title
    assert not canvas_library.titled(known, "装卸费多少钱，结算总计是多少？")[1]


def test_a_second_document_can_deny_the_first_prices_without_repeating_a_line_label():
    known = _known(["装卸费 20.00 元", "结算总计 150.00 元"], ["通知：本次装卸费调减到 10 元。"])
    assert not canvas_library.titled(known, "装卸费多少钱，结算总计是多少？")[1]


@pytest.mark.parametrize("pieces", [
    ["费用清单\n设备押金 3,000.00 元。费用合计 9,750.50 元。上述清单作", "废。"],
    ["费用清单\n设备押金 3,000.00 元\n费用合计 9,750.50 元", "备注。前两项以另页为准。"],
    ["费用清单\n设备押金 3,000.00 元\n费用合计 9,750.50 元\n设备押金 3,000.00 元\n费用合计 9,750.50 元"],
])
def test_implicit_price_answers_recheck_the_original_chunks_before_quoting(told, monkeypatch, pieces):
    _file(monkeypatch, {"费用清单.xlsx": pieces})
    _, text = told("设备押金是多少钱？费用合计是多少？", {"summary": "设备押金"})
    assert "3,000.00" not in text and "9,750.50" not in text, text


def test_one_unchanged_price_in_a_second_chunk_is_not_a_second_schedule(told, monkeypatch):
    shared = "设备押金 3,000.00 元\n运费 6,750.50 元"
    _file(monkeypatch, {"费用清单.xlsx": ["费用清单\n" + shared, shared + "\n费用合计 9,750.50 元"]})
    _, text = told("设备押金是多少钱？费用合计是多少？", {"summary": "设备押金"})
    assert "3,000.00" in text and "9,750.50" in text, text


@pytest.mark.parametrize("notice,chunks", [
    ("撤销通知.docx", ["《费用清单.xlsx》已作废，所有收费项目无效。"]),
    ("告知书.docx", ["费用清单．XLSX", "不再适用。"]),
    ("补充协议.docx", ["价格另行确定。详见《费用清单》。"]),
    ("作废通知.pdf", ["涉及文件", "《费 用 清 单.xlsx》"]),
    ("修订版.pdf", ["《费用清", "单.xlsx》的收费标准改为另一标准。"]),
    ("通知.txt", ["本通知废止《附件：费用清单.xlsx》。"]),
    ("公告.txt", ["本通知废止《费用清单.xlsx（原件）》。"]),
    ("告知书.txt", ["《附件二：费用清单.xlsx》所列金额单位为美元。"]),
    ("通知.txt", ["《费用清单.xlsx》中的计价单位为万元。"]),
    ("通知.txt", ["《费用清单.xlsx》中所有金额均以万元计。"]),
    ("通知.txt", ["《费用清单.xlsx》内全部金额有误。"]),
    ("通知.txt", ["《费用清单.xlsx》所列金额全部减半。"]),
    ("通知.txt", ["《费用清单.xlsx》", "中的金额全部乘以十。"]),
])
def test_another_published_file_can_qualify_the_schedule_by_name(told, monkeypatch, notice, chunks):
    _file(monkeypatch, {
        "费用清单.xlsx": ["费用清单\n设备押金 3,000.00 元\n运费 6,750.50 元\n费用合计 9,750.50 元"],
        notice: chunks,
    })
    _, text = told("设备押金是多少钱？费用合计是多少？", {"summary": "设备押金"})
    assert "3,000.00" not in text and "9,750.50" not in text, text


@pytest.mark.parametrize("name,body", [
    ("撤销通知.docx", "《旧清单.xlsx》已作废。"),
    ("通知.pdf", "《费用清单2021.xlsx》已经失效。"),
    ("资料目录.pdf", "归档文件《费用清单.xlsx》。"),
    ("资料目录.txt", "归档文件《附件二：费用清单.xlsx（原件）》。"),
    ("通知.txt", "《附件：旧费用清单.xlsx》计价单位为万元。"),
    ("撤销通知.txt", "旧费用清单.xlsx 作废。"),
    ("通知.txt", "《费用清单.xlsx（2024版）》所列金额单位为美元。"),
    ("通知.txt", "《费用清单.xls（原件）》中的计价单位为万元。"),
])
def test_unrelated_cancellations_and_a_catalogue_do_not_void_the_prices(name, body):
    quoted = ["设备押金 3,000.00 元", "费用合计 9,750.50 元"]
    original = {"id": "1", "name": "费用清单.xlsx"}
    known = canvas_library.Known(None, [(original, ["费用清单", *quoted]), ({"id": "2", "name": name}, [body])])
    assert canvas_library.titled(known, "设备押金是多少钱？费用合计是多少？")[1] == [(original, quoted)]
