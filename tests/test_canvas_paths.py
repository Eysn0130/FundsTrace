"""Paths and file names in a question are nothing to look up in the case; all else in it still is. Synthetic."""
import pytest

from app.services import canvas_ahead, canvas_answer, canvas_paths, case_database_review as review
from tests.test_canvas_flows import ask  # noqa: F401  the synthetic books
from tests.test_canvas_library import HEAD, PRICE, filed  # noqa: F401

PATHS = [
    r"C:\Users\win92\AppData\DATA-V2\cases\LINED-4D54CA\收据.pdf", r"D:\案件 资料\合成 用户\LINED-4D54CA\收据.pdf", "C:\\\\Users\\\\DATA-V2\\\\LINED-4D54CA\\\\收据.pdf",
    r"\\server\share\DATA-V2\LINED-4D54CA\收据.pdf", "C:/Program Files/DATA-V2/LINED-4D54CA/收据.pdf", r".\DATA-V2\LINED-4D54CA\收据.pdf",
    "/home/win/DATA-V2/LINED-4D54CA/收据.pdf", "/Volumes/My Disk/案件/DATA-V2/LINED-4D54CA/收据.pdf", "~/桌面/DATA-V2/LINED-4D54CA/收据.pdf", "file:///C:/DATA-V2/LINED-4D54CA/收据.pdf",
    "data/DATA-V2/LINED-4D54CA/收据.pdf", r'"D:\DATA-V2\a b\LINED-4D54CA"', "LINED-4D54CA.pdf"]


def asking(ask, question):  # noqa: F811
    asked = ask()
    asked.facts.ask(question)
    revision = review.analysis_snapshot.revision(asked.case)
    canvas_ahead.read(asked.case, asked.facts, lambda name, given: asked(**given), lambda: review.sides(asked.case, revision, asked.facts))
    return asked


@pytest.mark.parametrize("path", PATHS)
@pytest.mark.parametrize("before, after", [("读一下 ", " 里的收款人是谁？"), ("读一下", "，再查合成丁付了多少钱？"), ("合成丁付了多少钱？对照 ", "")])
def test_a_path_is_taken_out_and_the_rest_is_kept(path, before, after):
    question, files, pieces = canvas_paths.split(before + path + after)
    assert "".join(question.split()) == "".join((before + after).split())
    assert "LINED-4D54CA" in pieces and files[-1:] == ([] if path.endswith('"') else ["LINED-4D54CA" if path.startswith("LINED") else "收据"])


@pytest.mark.parametrize("question", [
    "合成甲/合成丁之间转入/转出多少？", "HT/2026/001 合同约定多少？", "QH-RX-739 退款到账了吗？", "2026/03/19 收了多少，占 1/2 还是 3/4？", "A/B 两方 3.5 元", "http://example.com/a/b-1",
    "6200000000000101.csv 里付了多少？", "他说：付了 10:30 那一笔？"])
def test_what_is_no_path_stays(question):
    assert canvas_paths.split(question) == (question, [], set())


@pytest.mark.parametrize("question, kept", [
    (r"打开 D:\DATA-V2\资料里合成丁付了多少", "合成丁付了多少"), (r"C:\DATA-V2\收据.pdf合成丁付了多少", "合成丁付了多少"), ("看合成甲的收据.pdf", "合成甲"),
    ("核对合成丁付了多少并对照收据.pdf", "合成丁付了多少"), (r"QH-HT-21 的价款和 C:\QH-HT-22\表.docx 一致吗", "QH-HT-21 的价款"),
    ("看 /home/x/收据.pdf 合成乙和合成丁/丙之间付了多少", "合成乙和合成丁/丙之间付了多少")])
def test_a_name_beside_a_path_is_not_lost(question, kept):
    assert kept in canvas_paths.split(question)[0] and "QH-HT-22" not in canvas_paths.split(question)[0]


@pytest.mark.parametrize("path", [PATHS[0], PATHS[1], PATHS[7], PATHS[-1]])
@pytest.mark.parametrize("empty", [True, False])
def test_nothing_is_said_to_be_missing_for_a_file_that_is_read(ask, filed, path, empty):  # noqa: F811
    filed(*([] if empty else [[HEAD, PRICE]]))
    asked = asking(ask, f"读一下 {path}，收款人是谁，金额多少钱？")
    assert not asked.facts.blocks and not asked.facts.used and not asked.facts.absent
    # Nor when the model searches for the pieces, or for what the file is to say.
    for query in ("LINED-4D54CA", "收据 DATA-V2", "付款凭据"):
        asked.tools["library_search"].run({"query": query})
    asked(trade_no="LINED-4D54CA")
    asked(summary="DATA-V2") if "DATA-V2" in path else None
    assert not asked.facts.blocks and not asked.facts.used
    said = asked.answer("收款人是周测试，600.00 元。")
    assert said.startswith("收款人是周测试，600.00 元。") and not any(word in said for word in ("知识库", "合同", "没有出现", "没有找到", "LINED", "DATA-V2"))


@pytest.mark.parametrize("path", [PATHS[0], PATHS[1], PATHS[7]])
def test_the_real_name_and_number_beside_a_path_are_answered_in_full(ask, filed, path):  # noqa: F811
    filed([HEAD, PRICE])
    plain = "合同 QH-HT-21 约定的价款多少？合成甲转给合成丙物流多少钱？"
    said = asking(ask, f"先读 {path}。{plain}").answer("")
    assert PRICE in said and "合成丙物流" in said and "付款方" in said
    assert said == asking(ask, plain).answer("") and "LINED" not in said and "DATA-V2" not in said
    # A number that is really missing is still said to be.
    said = asking(ask, f"先读 {path}。合同 QH-HT-99 约定的价款多少？").answer("")
    assert "没有出现 QH-HT-99" in said and "LINED" not in said


def test_a_document_of_the_case_is_found_by_the_name_of_its_file(ask, filed):  # noqa: F811
    filed([HEAD, PRICE], ["会议记录\n讨论运费。"])
    for question in ("资料1.docx 里约定的价款是多少？", r"C:\DATA-V2\资料1.docx 里约定的价款是多少？", "QH-HT-21.docx 里约定的价款是多少？"):
        said = asking(ask, question).answer("")
        assert PRICE in said and "讨论运费" not in said and "DATA-V2" not in said, question


def test_long_text_takes_no_time():
    from time import perf_counter
    began = perf_counter()
    for text in ("a\\" * 1000, "/a" * 1000, "合成丁 " * 660, "C:\\" + "案件 资料" * 390, "a/" * 1000, "a.b-" * 500, "收据" * 1000, "\\" * 2000, "/" * 2000, "看的" * 990 + ".pdf", "\"C:\\a" * 400):
        canvas_paths.split(text)
    assert perf_counter() - began < 2
