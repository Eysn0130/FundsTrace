"""Paths and file names in a question are nothing to look up in the case; all else in it still is. Synthetic."""
import pytest

from app.services import canvas_ahead, canvas_answer, canvas_claims, canvas_paths, case_database_review as review
from app.services.knowledge import lookup
from tests.test_canvas_flows import ask  # noqa: F401  the synthetic books
from tests.test_canvas_library import HEAD, PRICE, filed  # noqa: F401

PATHS = [
    r"C:\Users\win92\AppData\DATA-V2\cases\LINED-4D54CA\收据.pdf", r"D:\案件 资料\合成 用户\LINED-4D54CA\收据.pdf", "C:\\\\Users\\\\DATA-V2\\\\LINED-4D54CA\\\\收据.pdf",
    r"\\server\share\DATA-V2\LINED-4D54CA\收据.pdf", "C:/Program Files/DATA-V2/LINED-4D54CA/收据.pdf", r".\DATA-V2\LINED-4D54CA\收据.pdf",
    "/home/win/DATA-V2/LINED-4D54CA/收据.pdf", "/Volumes/My Disk/案件/DATA-V2/LINED-4D54CA/收据.pdf", "~/桌面/DATA-V2/LINED-4D54CA/收据.pdf", "file:///C:/DATA-V2/LINED-4D54CA/收据.pdf",
    "data/DATA-V2/LINED-4D54CA/收据.pdf", r'"D:\DATA-V2\a b\LINED-4D54CA"',
    r"D:\张三、李四\LINED-4D54CA\收据.pdf", r"D:\“甲”《乙》，丙\LINED-4D54CA\收据.pdf", r"案件\DATA-V2\LINED-4D54CA\收据.pdf", "案件/DATA-V2/LINED-4D54CA/收据.pdf", r"%USERPROFILE%\DATA-V2\LINED-4D54CA\收据.pdf",
    "/Volumes/案件 资料/LINED-4D54CA/收据.pdf", "/Users/a/张三、李四/LINED-4D54CA/收据.pdf", r"D:\a.zip\LINED-4D54CA\收据.pdf", r"\DATA-V2\LINED-4D54CA\收据.pdf",
    r"D:\案件\中国银行 LINED-4D54CA 收据.pdf", r"D:\上海 付款\LINED-4D54CA\收据.pdf", "LINED-4D54CA.pdf"]


def asking(ask, question):  # noqa: F811
    asked = ask()
    asked.facts.ask(question)
    revision = review.analysis_snapshot.revision(asked.case)
    canvas_ahead.read(asked.case, asked.facts, lambda name, given: asked(**given), lambda: review.sides(asked.case, revision, asked.facts))
    return asked


@pytest.mark.parametrize("path", PATHS)
@pytest.mark.parametrize("before, after", [("读一下 ", " 里的收款人是谁？"), ("读一下", "，再查合成丁付了多少钱？"), ("合成丁付了多少钱？对照 ", "")])
def test_a_path_is_taken_out_and_the_rest_is_kept(path, before, after):
    question, files, pieces, *_ = canvas_paths.split(before + path + after)
    assert "".join(question.split()) == "".join((before + after).split())
    assert "LINED-4D54CA" in pieces and files[-1:] == ([] if path.endswith('"') else ["LINED-4D54CA" if path.startswith("LINED") else "中国银行 LINED-4D54CA 收据" if "银行" in path else "收据"])


@pytest.mark.parametrize("question", [
    "合成甲/合成丁之间转入/转出多少？", "HT/2026/001 合同约定多少？", "QH-RX-739 退款到账了吗？", "2026/03/19 收了多少，占 1/2 还是 3/4？", "A/B 两方 3.5 元", "http://example.com/a/b-1",
    "6200000000000101.csv 里付了多少？", r"合成甲\合成丁之间付了多少", r"收入\支出各多少", "（合成甲）/合成丁/合成丙物流之间付了多少", "他说：付了 10:30 那一笔？"])
def test_what_is_no_path_stays(question):
    assert canvas_paths.split(question) == (question, [], set(), question, question)


@pytest.mark.parametrize("question, kept", [
    (r"打开 D:\DATA-V2\资料里合成丁付了多少", "合成丁付了多少"), (r"C:\DATA-V2\收据.pdf合成丁付了多少", "合成丁付了多少"), ("看合成甲的收据.pdf", "合成甲"),
    ("核对合成丁付了多少并对照收据.pdf", "合成丁付了多少"), (r"QH-HT-21 的价款和 C:\QH-HT-22\表.docx 一致吗", "QH-HT-21 的价款"),
    ("2026/03/01合成丁付给合成甲多少钱对照收据.pdf", "2026/03/01合成丁付给合成甲多少钱"), ("合同QH-HT-21/22合同约定的价款和收据.pdf一致吗", "合同QH-HT-21/22合同约定的价款"),
    ("HT/2026/001合同约定多少和收据.pdf一致吗", "HT/2026/001合同约定多少"), (r"打开 D:\资料 查合成丁付给合成甲多少钱 并对照收据.pdf", "查合成丁付给合成甲多少钱"),
    (r"D:\资料 合成丁付了多少 \\server\b\c.pdf", "合成丁付了多少"), (r"D:\资料合成丁付给合成甲多少钱？", "合成丁付给合成甲多少钱"), (r"D:\DATA-V2\合成丁付了多少钱", "合成丁付了多少钱"),
    ("合成丁付款金额是不是收据.pdf上写的600元？", "合成丁付款金额是不是 上写的600元"), ("合成丁付给合成甲多少钱是否等于收据.pdf的金额？", "合成丁付给合成甲多少钱是否等于"),
    ("合同 QH-HT-21 和收据.pdf 一致吗", "合同 QH-HT-21"), ("QH-HT-21 和收据.pdf 一致吗", "QH-HT-21"),
    ("SYN0009 这笔流水和收据.pdf 一致吗？", "SYN0009 这笔流水和"), ("QH-HT-99 合同价款与收据.pdf 一致吗？", "QH-HT-99 合同价款"), ("QH-HT-21 价款和收据.pdf 一致吗？", "QH-HT-21 价款"),
    ("看合同QH-HT-99.pdf 约定多少", "合同QH-HT-99"), (r"读 D:\资料，合成丁3月流水总额，收据.pdf", "合成丁3月流水总额"),
    ("看 /home/x/收据.pdf 合成乙和合成丁/丙之间付了多少", "合成乙和合成丁/丙之间付了多少")])
def test_a_name_beside_a_path_is_not_lost(question, kept):
    assert kept in canvas_paths.split(question)[0] and "QH-HT-22" not in canvas_paths.split(question)[0]


@pytest.mark.parametrize("before, name, after", [
    ("把合成丁的付款做成 Excel，保存为 ", "合成丁付款", "，最后一行合计"), ("把合成丁的付款做成 Excel，保存为", "合成丁付款", ""), ("合成丁的付款，文件名用 ", "合成丁付款明细", ""),
    ("合成丁的付款另存为“", "合成丁的付款", "”"), ("把合成丁的付款命名为", "合成丁付款", " 存好"), ("合成丁的付款保存为 ", "合成丁的收款", "，按月汇总"),
    ("合成丁的付款保存为：", "合成丁的付款", ""), ("合成丁的付款，文件名：", "合成丁的付款", ""), ("合成丁的付款保存为「", "合成丁的付款", "」")])
def test_the_name_of_a_file_to_be_made_names_nobody_twice(before, name, after):
    question, files, *_ = canvas_paths.split(f"{before}{name}.xlsx{after}")
    assert question.count("合成丁") == 1 and name in files


@pytest.mark.parametrize("question, kept", [
    ("把付款整理成清单并附上合成丁的收据.xlsx", "合成丁"), *((one, "合成丁") for one in (
        "导出合成丁付款明细.xlsx", "生成合成丁付款明细.xlsx", "给我一份合成丁付款明细.xlsx", "查合成丁付款明细.xlsx", "把合成丁付款明细.xlsx发给我", "把流水整理成合成丁付款明细.xlsx", "把流水保存为 合成丁付款.xlsx",
        "把合成甲的付款保存为 合成丁付款.xlsx", "把流水做成 Excel参照合成丁的收据.xlsx", "把流水保存到 桌面按合成丁的收据.xlsx",
        "读 合成丁收据.pdf，整理成 合成丁付款.xlsx", "把 合成丁流水.xlsx 整理成 合成丁付款明细.xlsx", "把流水保存为 合成丁付款.xlsx，另存为 合成丁转账.xlsx")),
    ("根据文件夹 QH-HT-21 里的收据，文件名用QH-HT-21付款明细.xlsx", "QH-HT-21"),
    ("查合成丁三月付款明细.xlsx", "合成丁三月"), ("把合成丁的付款保存为 合成丁三月付款.xlsx", "合成丁三月"),
    ("把流水整理成明细核对合成丁的收据.xlsx", "合成丁"), ("把流水做成图表对照合成丁的收据.xlsx", "合成丁"),
    ("文件名里有合成丁的收据.xlsx有几份", "合成丁"), ("把流水汇总成总数和合成丁的流水.xlsx比一比", "合成丁"), ("周生成付给合成丁的收据.xlsx", "合成丁"),
    ("把流水保存为明细表对照合成丁的收据.xlsx", "合成丁"), ("把流水保存为清单和合成丁的收据.xlsx核对", "合成丁"), ("把合成丁付款导成表.xlsx", "合成丁"),
    ("把合成丁付款整理成明细.xlsx", "合成丁"), ("把合成丁三月付款整理成明细.xlsx", "合成丁三月"), ("把合成丁付款生成明细.xlsx", "合成丁"), ("查合成丁付款对应流水.xlsx里哪一笔", "合成丁"),
    ("导出成Excel再核对合成丁的收据.xlsx", "合成丁"), ("把流水存为表格并核对合成丁的回单.pdf", "合成丁"), ("导出到Excel并对照合同QH-HT-21.pdf", "QH-HT-21"),
    ("保存到桌面后查合成丁三月的付款对照收据.xlsx", "合成丁三月"), ("现金存到合成丁卡里的有几笔对照存款单.pdf", "合成丁"), ("合成丁存到合成乙账户的钱和收据.xlsx对得上吗", "合成乙"),
    ("查付款户名为合成丁的流水并对照收据.xlsx", "合成丁"), ("收款人名为合成丁的付款对照收据.xlsx", "合成丁"), ("对方名称是合成丁的付款对照收据.xlsx", "合成丁"),
    ("名叫合成丁的人付了多少对照收据.xlsx", "合成丁"), ("核对名为 6200000000000101.xlsx 的流水", "6200000000000101")])
def test_who_is_asked_about_beside_a_file_stays(question, kept):
    assert kept in canvas_paths.split(question)[0]


def test_a_folder_on_the_way_names_no_contract():
    assert "QH-HT-99" not in canvas_paths.split(r"读 D:\案件\合同QH-HT-99 对应表\收据.pdf 里的金额")[0]


def test_the_number_of_a_contract_is_still_found_in_its_name():
    assert "QH-HT-21" in canvas_paths.split("合同名称为借款合同QH-HT-21.pdf约定多少")[1]


def test_an_order_for_a_file_is_answered_for_its_person(ask):  # noqa: F811
    for question in ("把合成丁付款整理成明细.xlsx", "导出合成丁付款明细.xlsx", "把流水保存为 合成丁付款.xlsx", "读 合成丁收据.pdf，整理成 合成丁付款.xlsx", "把付款整理成清单并附上合成丁的收据.xlsx", "导出成Excel再核对合成丁的收据.xlsx"):
        assert "合成丁" in asking(ask, question)().split("（本案")[0], question


@pytest.mark.parametrize("path", [
    PATHS[0], PATHS[1], PATHS[7], PATHS[12], PATHS[14], "文件夹 LINED-4D54CA 里的收据", "LINED-4D54CA的收据.pdf", r"D:\案件\付款明细 LINED-4D54CA (1).pdf", r"D:\案件\用户协议 LINED-4D54CA 签字版.pdf",
    "中国银行 LINED-4D54CA 回单.pdf", "收据 LINED-4D54CA (1).pdf", "资料 LINED-4D54CA.pdf", "LINED-4D54CA 中国银行回单.pdf", "LINED-4D54CA 转账回单.pdf", "LINED-4D54CA 合成丁的收据.pdf", "采购合同LINED-4D54CA.pdf", "租赁合同 (LINED-4D54CA).pdf", "文件夹名叫 LINED-4D54CA 里的收据", "LINED-4D54CA子文件夹", "http://example.com/ 和 案件/LINED-4D54CA/收据.pdf"])
@pytest.mark.parametrize("empty", [True, False])
def test_nothing_is_said_to_be_missing_for_a_file_that_is_read(ask, filed, path, empty):  # noqa: F811
    filed(*([] if empty else [[HEAD, PRICE]]))
    asked = asking(ask, f"读一下 {path}，收款人是谁，金额多少钱？")
    assert not asked.facts.blocks and not asked.facts.used and not asked.facts.absent
    # Nor when the model searches for the pieces, or for what the file is to say.
    for query in ("LINED-4D54CA", "收据 DATA-V2", "付款凭据"):
        asked.tools["library_search"].run({"query": query})
    asked(trade_no="LINED-4D54CA")
    asked(party="LINED-4D54CA")
    asked(summary="DATA-V2") if "DATA-V2" in path else None
    assert not asked.facts.blocks and not asked.facts.used and asked.facts.repeats >= 1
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


def test_a_contract_asked_for_by_its_file_is_said_to_be_missing(ask, filed):  # noqa: F811
    filed([HEAD, PRICE])
    for question in ("合同 QH-HT-99.pdf 约定价款多少？", "合同QH-HT-99.pdf 约定价款多少？", "合同(QH-HT-99).pdf 约定价款多少？", "知识库里的 QH-HT-99.pdf 约定价款多少？"):
        asked = asking(ask, question)
        asked.tools["library_search"].run({"query": "QH-HT-99 价款"})
        said = asked.answer("")
        assert "没有出现 QH-HT-99" in said and "50,000.00" not in said, question
    # The contract that is the file itself is not looked for among the case's papers.
    for question in (r"看看 C:\x\a.docx 这份借款合同的利率是多少？", r"帮我看下合同（C:\x\a.docx）的利率是多少？", r"C:\x\a.docx 是什么合同？",
                     r"读一下 C:\x\a.docx 并总结这份合同的利率", r"读 C:\x\a.docx 再总结一下这份合同", r"请看 C:\x\a.docx 并说明合同的利率"):
        asked = asking(ask, question)
        asked.tools["library_search"].run({"query": "借款利率"})
        assert not asked.facts.blocks and not asked.facts.used, question
    # Its number in a path alone finds no other contract's price either.
    asked = asking(ask, r"C:\DATA-V2\QH-HT-99.pdf 价款多少？")
    asked.tools["library_search"].run({"query": "QH-HT-99 价款"})
    assert not asked.facts.blocks


def test_what_the_papers_do_not_say_or_cannot_be_read_is_still_told(ask, filed, monkeypatch):  # noqa: F811
    filed([HEAD, PRICE])
    for question in (r"先读 C:\x\收据.pdf。再看本案合同约定的违约金是多少？", r"对照 C:\x\收据.pdf 看本案合同约定的违约金是多少？", r"合同约定的违约金和 C:\x\收据.pdf 上的一致吗？",
                     r"C:\x\收据.pdf 的金额是否符合合同约定的违约金？", r"读一下 C:\x\收据.pdf 再查合同约定的违约金是多少？"):
        asked = asking(ask, question)
        asked.tools["library_search"].run({"query": "违约金"})
        assert "没有查到“违约金”" in asked.answer(""), question
    for name in ("SYN0999", "SYN0999 (1)"):
        asked = asking(ask, rf"C:\回单\{name}.pdf 这笔流水在本案里有没有？")
        asked(trade_no="SYN0999")
        assert "流水号：SYN0999" in asked.answer("")

    def broken(case):
        raise lookup.Unavailable("x")
    asked = asking(ask, r"先读 C:\x\收据.pdf，再看有没有和周测试有关的借条？")
    monkeypatch.setattr(lookup, "bind", broken)
    asked.tools["library_search"].run({"query": "LINED 收据"})
    assert "本案知识库现在读不了" in asked.answer("")


def test_what_the_case_has_under_the_name_of_a_file_or_folder_is_found(ask, filed):  # noqa: F811
    filed([HEAD, PRICE])
    asked = asking(ask, r"C:\合成丙物流\SYN0009.pdf 这笔流水是谁付给谁的，多少钱？")
    assert "SYN0009" in asked(trade_no="SYN0009") and asked.facts.found()
    assert "合成丙物流" in asked.tools["library_search"].run({"query": "合成丙物流"})[0] and asked.facts.documents


@pytest.mark.parametrize("question, only", [
    (r"把 C:\DATA-V2\收据.docx 转成 PDF", True), ("把收据.docx 转成 PDF", True), (r"把 D:\a\1.pdf 和 D:\a\2.pdf 合并成一个 PDF", True), (r"把付给合成丙物流的流水导出成 D:\a\b.xlsx", False)])
def test_work_on_a_file_is_still_known_as_such(ask, question, only):  # noqa: F811
    asked = asking(ask, question)
    assert canvas_claims.file_work(asked.facts) is only


def test_a_file_on_the_disk_is_not_compared_as_one_of_the_case_s_papers(ask, filed):  # noqa: F811
    for documents in ([], [[HEAD, PRICE]]):
        filed(*documents)
        asked = asking(ask, r"C:\DATA-V2\收据.pdf 写合成丁付给合成甲多少钱？流水里一致吗？")
        revision = review.analysis_snapshot.revision(asked.case)
        canvas_ahead.settle(asked.case, asked.facts, lambda name, given: asked(**given), lambda: review.sides(asked.case, revision, asked.facts),
                            lambda *one: review.stands(asked.case, revision, asked.facts, *one))
        assert not asked.facts.against


HIDDEN = ["隐藏工作表：保底数 12345。", *(f"第 {n} 项，数量 {n}0。" for n in range(1, 9)), "说明：仅供测试。"]


@pytest.mark.parametrize("question, held", [
    ("《资料2》里有哪些数字？", True), ("《资料2.docx》里有哪些数字？", True), ("《资料 2》里有哪些数字？", True), ("《资料2.xlsx》里有哪些数字？", False), ("资料2.xlsx 里有哪些数字？", False), ("资料2.docx 里有哪些数字？", True), ("《资料9》里有哪些数字？", False), ("合成丁付了多少钱？", False),
    (r"D:\a\资料2.docx 里有哪些数字？", False), ("桌面上的资料2.docx 里有哪些数字？", False), ("把资料2.docx 转成 PDF", False), ("本案文件夹里的 资料2.docx 有哪些数字？", False)])
def test_a_document_of_the_library_is_known_by_its_name_before_the_model(ask, filed, question, held):  # noqa: F811
    filed([HEAD, PRICE], HIDDEN)
    asked = ask()
    asked.facts.ask(question)
    assert canvas_claims.in_library(asked.case, asked.facts, question) is held


def test_a_document_named_in_full_is_quoted_with_its_numbers_and_what_is_left_out_is_said(ask, filed):  # noqa: F811
    filed([HEAD, PRICE], HIDDEN)
    said = asking(ask, "《资料2》里有哪些数字？").answer("当前工作目录中似乎没有文件，这个文件是否应该被创建？")
    assert "保底数 12345" in said and "这份资料共 10 段，这里只列出 6 段" in said and "50,000.00" not in said
    assert "是否应该被创建" not in said


@pytest.mark.parametrize("name, question, held", [
    ("附件1.docx", "附件1.docx 里有哪些数字？", True), ("附件1.docx", "《附件1》里有哪些数字？", True), ("上传说明.docx", "《上传说明》里有哪些数字？", True), ("开户目录.pdf", "《开户目录》里有哪些数字？", True),
    ("1.借款合同.docx", "1.借款合同.docx 里有哪些数字？", True), ("1.借款合同.docx", "《1.借款合同》里有哪些数字？", True), ("2026.03.01催款函.docx", "《2026.03.01催款函》里有哪些数字？", True),
    ("借款合同.docx", "《借款合同》里约定借款转为投资款吗？", True), ("借款合同.docx", "把《借款合同》转成 PDF", False),
    ("借款合同.docx", "把 借款合同.docx 里的甲方改成合成甲", False), ("借款合同.docx", "修改 借款合同.docx，加上违约条款", False), ("收据.pdf", "打开 收据.pdf", False), ("收据.pdf", "工作区里的 收据.pdf 写了什么？", False)])
def test_words_in_a_name_are_no_work_on_the_computer_and_a_dot_in_it_is_no_ending(ask, filed, name, question, held):  # noqa: F811
    filed([HEAD, PRICE], names=[name])
    asked = asking(ask, question)
    assert canvas_claims.in_library(asked.case, asked.facts, question) is held
    assert "50,000.00" in asked.answer("")


def test_numbers_in_chinese_count_and_a_long_document_says_how_much_is_shown(ask, filed):  # noqa: F811
    lines = ["租赁合同", "租期二十四个月。", "租金每月叁仟元整。", "押金为两个月租金。", "违约金为百分之五。", "第 1 条 地址甲路 8 号。", "双方友好协商。", "争议由法院处理。", "另行约定。"]
    filed(lines, names=["租赁合同.docx"])
    said = asking(ask, "《租赁合同》里有哪些数字？").answer("")
    assert all(one in said for one in lines[1:6]) and "这份资料共 9 段，这里只列出 5 段" in said
    said = asking(ask, "《租赁合同》讲了什么？").answer("")
    assert "租期二十四个月" in said and "这份资料共 9 段，这里只列出 6 段" in said


def test_documents_of_one_name_are_called_so_and_the_named_one_comes_first(ask, filed):  # noqa: F811
    filed(*[[f"收到第 {n} 笔。"] for n in range(5)], names=["收据.pdf"] * 5)
    said = asking(ask, "《收据》里有哪些数字？").answer("")
    assert "另有 2 份同名资料" in said and "编号" not in said
    filed(*[["函件，合同编号：QH-HT-21。"]] * 5, [HEAD, PRICE], names=[f"函{n}.docx" for n in range(5)] + ["补充协议.docx"])
    assert "50,000.00" in asking(ask, "《补充协议》里 QH-HT-21 的价款是多少？").answer("")


@pytest.mark.parametrize("name, query", [("W1页眉文本框.docx", "W1 页眉文本框"), ("W1页眉文本框.docx", "《w1页眉文本框》 数字"), ("资料.docx", "没有这样的词")])
def test_a_space_in_the_name_does_not_make_a_document_missing(ask, filed, name, query):  # noqa: F811
    filed(["页眉 YM-7788", "正文：合成说明。", "文本框 9,876.00"], names=[name])
    asked = asking(ask, f"《{name[:-5]}》里有哪些数字？")
    asked.tools["library_search"].run({"query": query})
    said = asked.answer("")
    assert said.count("页眉 YM-7788") == 1 and "9,876.00" in said
    assert ("没有查到" in said) is (name == "资料.docx")


@pytest.mark.parametrize("documents, question, query, wanted", [
    ({"房屋租约.docx": ["违约方应支付相当于两个月租金的违约金。"], "合同.docx": ["钢材采购，数量 5 吨。"]}, "租赁合同的违约责任怎么约定？", "租赁合同违约责任", "两个月租金"),
    ({"补充协议.docx": ["年利息按百分之六计付。"], "借款合同.docx": ["借款金额 50,000.00 元。"]}, "借款合同利率后来改成多少了？", "借款合同利率变更", "百分之六"),
    ({"补充协议.docx": ["年利息按百分之六计付。"], "借款合同.docx": ["借款金额 50,000.00 元。"]}, "《借款合同》的利率后来改成多少了？", "借款合同利率变更", "百分之六")])
def test_a_name_in_the_models_words_alone_hides_no_other_document(ask, filed, monkeypatch, documents, question, query, wanted):  # noqa: F811
    filed(*documents.values(), names=[*documents])
    # The index finds pairs of characters, no whole words.
    monkeypatch.setattr(lookup, "search", lambda case, query, limit, binding: [
        {"document": str(n), "text": text} for n, (text,) in enumerate(documents.values(), 1)])
    asked = ask()
    asked.facts.ask(question)
    asked.tools["library_search"].run({"query": query})
    assert wanted in asked.answer("")


def test_a_name_without_marks_is_found_with_a_space_too(ask, filed):  # noqa: F811
    filed(["页眉 YM-7788", "文本框 9,876.00"], names=["W1页眉文本框.docx"])
    asked = asking(ask, "W1页眉文本框写了什么？")
    asked.tools["library_search"].run({"query": "W1 页眉文本框"})
    said = asked.answer("")
    assert said.count("页眉 YM-7788") == 1 and "没有查到" not in said


def test_long_text_takes_no_time():
    from time import perf_counter
    began = perf_counter()
    for text in ("a\\" * 1000, "/a" * 1000, "合成丁 " * 660, "C:\\" + "案件 资料" * 390, "a/" * 1000, "a.b-" * 500, "收据" * 1000, "\\" * 2000, "/" * 2000, "看的" * 990 + ".pdf", "\"C:\\a" * 400):
        canvas_paths.split(text)
    assert perf_counter() - began < 10  # A runner under load took 2.2 seconds. What grows with the square or worse takes minutes.
