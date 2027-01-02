"""Files whose whole content is known: every text and amount is either read, with its place, or named as unread."""
from io import BytesIO
import json
import re
from zipfile import ZIP_DEFLATED, ZipFile

from docx import Document
from knowledge_fixtures import document
import openpyxl
import pytest

from app.services.knowledge import evidence, excerpts, intake, materials, office, sheets

W = ('xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main" '
     'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships" '
     'xmlns:mc="http://schemas.openxmlformats.org/markup-compatibility/2006" '
     'xmlns:wps="http://schemas.microsoft.com/office/word/2010/wordprocessingShape" '
     'xmlns:v="urn:schemas-microsoft-com:vml" xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main" '
     'xmlns:m="http://schemas.openxmlformats.org/officeDocument/2006/math" '
     'xmlns:c="http://schemas.openxmlformats.org/drawingml/2006/chart"')
REL = "http://schemas.openxmlformats.org/officeDocument/2006/relationships/"


def package(main, content, parts=(), links=()):
    """An Office file with its main part, other parts {path: xml} and links {part: [(id, kind, target)]}."""
    out = BytesIO()
    with ZipFile(out, "w", ZIP_DEFLATED) as z:
        z.writestr("[Content_Types].xml", '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types"/>')
        rows = {"": [("rId1", "officeDocument", main)], **dict(links)}
        for part, found in rows.items():
            folder, _, name = part.rpartition("/")
            z.writestr(f"{folder}/_rels/{name}.rels".lstrip("/"), '<Relationships xmlns="http://schemas.openxmlformats.org/'
                       'package/2006/relationships">' + "".join(f'<Relationship Id="{i}" Type="{REL}{kind}" Target="{to}"/>'
                                                                for i, kind, to in found) + "</Relationships>")
        z.writestr(main, content)
        for path, xml in dict(parts).items():
            z.writestr(path, xml)
    return out.getvalue()


def p(text, inner=""):
    return f"<w:p><w:r><w:t>{text}</w:t></w:r>{inner}</w:p>"


def word(body, parts=(), links=(), section=""):
    files = {f"word/{name}.xml": f"<w:{root} {W}>{xml}</w:{root}>" for name, root, xml in parts}
    return package("word/document.xml", f"<w:document {W}><w:body>{body}<w:sectPr>{section}</w:sectPr></w:body></w:document>",
                   files, {"word/document.xml": [(i, kind, to + ".xml") for i, kind, to in links]})


def read(name, data, **options):
    unread = []
    _, _, blocks = materials.prepare(name, data, unread=unread, **options)
    assert len({b["where"] for b in blocks}) == len(blocks)
    return {b["where"]: b["text"] for b in blocks}, unread


BOX = ('<w:r><mc:AlternateContent><mc:Choice Requires="wps"><w:drawing><wps:wsp><wps:txbx><w:txbxContent>{0}</w:txbxContent>'
       '</wps:txbx></wps:wsp></w:drawing></mc:Choice><mc:Fallback><w:pict><v:shape><v:textbox><w:txbxContent>{0}'
       '</w:txbxContent></v:textbox></v:shape></w:pict></mc:Fallback></mc:AlternateContent></w:r>')


def test_word_reads_every_part_once_with_its_own_place():
    body = (p("合同正文。") + p("见附注", BOX.format(p("文本框金额 9,876.01 元"))
                            + '<w:r><w:footnoteReference w:id="2"/><w:endnoteReference w:id="2"/><w:commentReference w:id="0"/></w:r>')
            + f"<w:sdt><w:sdtPr/><w:sdtContent>{p('控件金额 9,876.02 元')}</w:sdtContent></w:sdt>"
            + '<w:tbl><w:tr><w:tc>' + p("名目") + '</w:tc><w:tc>' + p("外层") + '<w:tbl><w:tr><w:tc>' + p("内表金额 9,876.03 元")
            + '</w:tc></w:tr></w:tbl><w:p/></w:tc></w:tr></w:tbl>')
    separator = '<w:footnote w:type="separator" w:id="0"><w:p/></w:footnote>'
    parts = [("header1", "hdr", p("页眉金额 9,876.04 元")), ("footer1", "ftr", p("页脚金额 9,876.05 元")),
             ("footnotes", "footnotes", separator + f'<w:footnote w:id="2">{p("脚注金额 9,876.06 元")}</w:footnote>'),
             ("endnotes", "endnotes", f'<w:endnote w:id="2">{p("尾注金额 9,876.07 元")}</w:endnote>'),
             ("comments", "comments", f'<w:comment w:id="0" w:author="张 三">{p("批注金额 9,876.08 元")}</w:comment>'),
             ("header2", "hdr", p("没有启用的首页页眉"))]
    links = [("h1", "header", "header1"), ("f1", "footer", "footer1"), ("h2", "header", "header2"),
             *((name, name, name) for name in ("footnotes", "endnotes", "comments"))]
    found, unread = read("合同.docx", word(body, parts, links, '<w:headerReference w:type="default" r:id="h1"/>'
                                         '<w:footerReference w:type="default" r:id="f1"/><w:headerReference w:type="first" r:id="h2"/>'))
    assert found == {
        "正文 · 第 1 段": "合同正文。", "正文 · 第 2 段": "见附注", "正文 · 第 3 段": "控件金额 9,876.02 元",
        "表 1 · 第 1 行": "第 1 列　名目 | 第 2 列　外层", "表 1 第 1 行第 2 列的内表 1 · 第 1 行": "第 1 列　内表金额 9,876.03 元",
        "文本框 1（正文 第 2 段） · 第 1 段": "文本框金额 9,876.01 元",
        "页眉 1 · 第 1 段": "页眉金额 9,876.04 元", "页脚 1 · 第 1 段": "页脚金额 9,876.05 元",
        "脚注 1（正文 第 2 段） · 第 1 段": "脚注金额 9,876.06 元", "尾注 1（正文 第 2 段） · 第 1 段": "尾注金额 9,876.07 元",
        "批注 1（正文 第 2 段，张 三） · 第 1 段": "批注金额 9,876.08 元"}
    assert unread == ["未启用的页眉页脚 1 处"]


CHANGED = ('<w:p><w:r><w:t xml:space="preserve">合同 QH-RV-11 金额由 </w:t></w:r><w:del><w:r><w:delText>3,001.00</w:delText></w:r></w:del>'
           '<w:ins><w:r><w:t>3,002.00</w:t></w:r></w:ins><w:r><w:t xml:space="preserve"> 元确定</w:t></w:r></w:p>')


def test_word_changes_keep_the_current_text_whole_and_the_deleted_apart():
    found, unread = read("修订.docx", word(CHANGED + f"<w:del>{p('')}</w:del>" + '<w:p><w:del><w:r><w:delText>整段 7.00 元</w:delText></w:r></w:del></w:p>'
                                         + '<w:p><w:r><w:rPr><w:vanish/></w:rPr><w:t>看不见的 8.00 元</w:t></w:r></w:p>'))
    assert found == {"正文 · 第 1 段": "合同 QH-RV-11 金额由 3,002.00 元确定",
                     "删除 1（正文 第 1 段）": "修订中已删除的文字：3,001.00",
                     "插入 2（正文 第 1 段）": "修订中插入、尚未接受的文字：3,002.00",
                     "删除 3（正文 第 3 段）": "修订中已删除的文字：整段 7.00 元",
                     "隐藏 4（正文 第 4 段）": "隐藏文字：看不见的 8.00 元"} and not unread


def _held(folder, name, data, claim, question="合同 QH-RV-12 的金额是多少？"):
    doc = document(folder, 1, name, data)
    reply = [json.dumps(f'<chunk chunk_id="{c["id"]}" chunk_index="0"><content>{c["content"]}</content></chunk>') for c in doc["chunks"]]
    return evidence.verified_answer(folder, [doc], reply, question, claim)[2]


GONE, NOW = "合同 QH-RV-12 的合同金额为人民币 3,001.00 元。", "合同 QH-RV-12 的合同金额为人民币 3,002.00 元。"


def run(text, properties="", tag="t"):
    return f"<w:r><w:rPr>{properties}</w:rPr><w:{tag}>{text}</w:{tag}></w:r>"


@pytest.mark.parametrize("gone", [
    f"<w:p><w:del>{run(GONE, tag='delText')}</w:del></w:p>",
    f"<w:p><w:del>{run('第一条说明。' + GONE, tag='delText')}</w:del></w:p>",
    f"<w:p><w:del><w:r><w:delText>说明</w:delText><w:br/><w:delText>{GONE}</w:delText></w:r></w:del></w:p>",
    f"<w:tbl><w:tr><w:trPr><w:del/></w:trPr><w:tc>{p('说明')}{p(GONE)}</w:tc></w:tr></w:tbl>",
    f"<w:p><w:moveFrom>{run(GONE)}</w:moveFrom></w:p>", f"<w:p>{run(GONE, '<w:strike/>')}</w:p>",
], ids=["sentence", "several", "break", "row", "moved", "struck"])
def test_deleted_words_neither_prove_nor_contradict(tmp_path, gone):
    alone = word(p("合同 QH-RV-12 正文。") + gone)
    assert "3,001.00" not in materials.prepare("合同.docx", alone)[1].decode()
    shown = [b["text"] for b in materials.prepare("合同.docx", alone)[2] if "3,001.00" in b["text"]]
    assert shown and all(re.match("修订中|带删除线", text) for text in shown)
    assert _held(tmp_path, "合同.docx", alone, GONE)
    both = word(p(NOW) + gone)
    assert not _held(tmp_path, "合同.docx", both, NOW) and _held(tmp_path, "合同.docx", both, GONE)


def test_two_changes_in_one_paragraph_are_two_amounts():
    change = lambda old, new: f"<w:del>{run(old[:1], tag='delText')}{run(old[1:], tag='delText')}</w:del><w:ins>{run(new)}</w:ins>"
    found, _ = read("修订.docx", word(f"<w:p>{run('首付')}{change('100', '150')}{run('元，尾款')}{change('200', '250')}{run('元')}</w:p>"))
    assert list(found.values()) == ["首付150元，尾款250元", "修订中已删除的文字：100", "修订中插入、尚未接受的文字：150",
                                    "修订中已删除的文字：200", "修订中插入、尚未接受的文字：250"]


STYLES = ('<w:style w:type="character" w:styleId="H"><w:rPr><w:vanish/></w:rPr></w:style><w:style w:type="character" w:styleId="H2">'
          '<w:basedOn w:val="H"/></w:style><w:style w:type="paragraph" w:styleId="P"><w:rPr><w:vanish/></w:rPr></w:style>')


@pytest.mark.parametrize("inner", [
    f"<w:p>{run(GONE, '<w:vanish/>')}</w:p>", f"<w:p>{run(GONE, '<w:rStyle w:val=' + chr(34) + 'H2' + chr(34) + '/>')}</w:p>",
    f'<w:p><w:pPr><w:pStyle w:val="P"/></w:pPr>{run(GONE)}</w:p>',
    f"<w:tbl><w:tr><w:trPr><w:hidden/></w:trPr><w:tc>{p(GONE)}</w:tc></w:tr></w:tbl>",
    "<w:p>" + BOX.format(p(GONE)).replace("<w:r>", "<w:r><w:rPr><w:vanish/></w:rPr>", 1) + "</w:p>",
], ids=["run", "style", "paragraph", "row", "box"])
def test_hidden_words_are_marked_and_prove_nothing_alone(tmp_path, inner):
    data = word(p("合同 QH-RV-12 正文。") + inner, [("styles", "styles", STYLES)], [("s", "styles", "styles")])
    found, _ = read("合同.docx", data)
    assert [where[:2] for where, text in found.items() if "3,001.00" in text] == ["隐藏"]
    assert "3,001.00" in materials.prepare("合同.docx", data)[1].decode()
    assert _held(tmp_path, "合同.docx", data, GONE)


def test_a_remark_can_contradict_but_not_prove(tmp_path):
    def paper(body):
        return word(body, [("comments", "comments", f'<w:comment w:id="0">{p(GONE)}</w:comment>')], [("c", "comments", "comments")])
    mark = '<w:r><w:commentReference w:id="0"/></w:r>'
    assert _held(tmp_path, "合同.docx", paper(p("合同 QH-RV-12 正文。", mark)), GONE)
    assert _held(tmp_path, "合同.docx", paper(p(NOW, mark)), GONE)


@pytest.mark.parametrize("state", ["hidden row", "hidden column", "hidden sheet"])
def test_a_hidden_worksheet_amount_is_shown_with_its_place_instead_of_answered(tmp_path, state):
    workbook = openpyxl.Workbook()
    sheet = workbook.active
    sheet["A1"] = GONE
    visible = BytesIO()
    workbook.save(visible)
    assert not _held(tmp_path, "台账.xlsx", visible.getvalue(), GONE)
    if state == "hidden sheet":
        workbook.create_sheet("空")
        workbook.active = 1
        sheet.sheet_state = "hidden"
    elif state == "hidden row":
        sheet.row_dimensions[1].hidden = True
    else:
        sheet.column_dimensions["A"].hidden = True
    out = BytesIO()
    workbook.save(out)
    assert "隐藏" in materials.prepare("台账.xlsx", out.getvalue())[2][0]["where"]
    assert _held(tmp_path, "台账.xlsx", out.getvalue(), GONE)


def _sheet(cells, *, hide=(), strike=()):
    workbook = openpyxl.Workbook()
    sheet = workbook.active
    for ref, value in cells.items():
        sheet[ref] = value
        if ref in strike:
            sheet[ref].font = openpyxl.styles.Font(strike=True)
    for letter in hide:
        sheet.column_dimensions[letter].hidden = True
    out = BytesIO()
    workbook.save(out)
    return out.getvalue()


def test_a_hidden_column_does_not_silence_the_visible_cells_beside_it(tmp_path):
    cells = {"A1": "合同编号", "B1": "合同金额", "C1": "签订日期", "A2": "QH-RV-12", "B2": "人民币 3,001.00 元", "C2": "2025-03-04"}
    assert not _held(tmp_path, "台账.xlsx", _sheet(cells), GONE)
    data = _sheet(cells, hide="C")
    assert not _held(tmp_path, "台账.xlsx", data, GONE)
    assert _held(tmp_path, "台账.xlsx", _sheet(cells, hide="B"), GONE)
    row = materials.prepare("台账.xlsx", data, with_cells=True)[2][1]
    assert row["where"] == "Sheet · 第 2 行（隐藏列 C）" and "aside" not in row
    assert [row["text"][a:b] for a, b in row["veiled"]] == ["2025-03-04"]
    first = {"A1": "签订日期", "B1": "合同编号", "C1": "合同金额", "A2": "2025-03-04", "B2": "QH-RV-12", "C2": "人民币 3,001.00 元"}
    assert not _held(tmp_path, "台账.xlsx", _sheet(first, hide="A"), GONE)
    # The hidden cell still speaks about its own row.
    void = {**cells, "C1": "状态", "C2": "已作废", "D1": "签订日期", "D2": "2025-03-04"}
    assert _held(tmp_path, "台账.xlsx", _sheet(void, hide="CD"), GONE)
    stored = document(tmp_path, 2, "台账.xlsx", data)
    assert materials.reread(tmp_path, stored)[1]["veiled"] == row["veiled"]


@pytest.mark.parametrize("plain", [False, True], ids=["marked", "by the cell"])
def test_a_new_amount_in_a_struck_cell_is_current(tmp_path, plain):
    old = "<r><t>甲</t></r>" if plain else "<r><rPr><strike/></rPr><t>甲</t></r>"
    rows = '<sheetData><row r="1"><c r="A1" s="0" t="s"><v>0</v></c><c r="B1" s="1" t="s"><v>0</v></c></row></sheetData>'
    styles = '<fonts><font/><font><strike/></font></fonts><cellXfs><xf fontId="0"/><xf fontId="1"/></cellXfs>'
    words = f"<sst {S}><si>{old.replace('甲', '3,001.00')}<r><rPr><b/></rPr><t>3,002.00</t></r></si></sst>"
    data = book(rows, parts={"xl/styles.xml": f"<styleSheet {S}>{styles}</styleSheet>", "xl/strings.xml": words},
                links={"xl/workbook.xml": [("st", "styles", "styles.xml"), ("ss", "sharedStrings", "strings.xml"),
                                           ("s1", "worksheet", "worksheets/sheet1.xml")]})
    assert read("改.xlsx", data)[0] == {
        "表1 · 第 1 行": f"A1　{'3,001.00' if plain else ''}3,002.00 | B1　3,002.00",
        "表1 · 带删除线 · 第 1 行": f"{'' if plain else 'A1　（带删除线）3,001.00 | '}B1　（带删除线）3,001.00"}


def _slide(*runs):
    words = "".join(f'<a:r><a:rPr{" strike=" + chr(34) + "sngStrike" + chr(34) if gone else ""}/><a:t>{text}</a:t></a:r>' for text, gone in runs)
    space = f'xmlns:p="u:p" xmlns:a="u:a" xmlns:r="{REL.rstrip("/")}"'
    return package("ppt/presentation.xml", f'<p:presentation {space}><p:sldIdLst><p:sldId id="256" r:id="s"/></p:sldIdLst></p:presentation>',
                   {"ppt/slides/slide1.xml": f"<p:sld {space}><p:cSld><p:spTree><p:sp><p:txBody><a:p>{words}</a:p></p:txBody></p:sp>"
                                             "</p:spTree></p:cSld></p:sld>"},
                   {"ppt/presentation.xml": [("s", "slide", "slides/slide1.xml")]})


def _page(*lines, struck=()):
    """A page of Chinese lines. A strikeout mark lies over the numbered ones."""
    words = "BT /F1 12 Tf 20 700 Td " + " 0 -30 Td ".join(f"<{line.encode('utf-16-be').hex()}> Tj" for line in lines) + " ET"
    marks = [f"<</Type/Annot/Subtype/StrikeOut/Rect[10 {690 - 30 * n} 590 {715 - 30 * n}]/QuadPoints[10 {715 - 30 * n} 590 {715 - 30 * n} "
             f"10 {690 - 30 * n} 590 {690 - 30 * n}]>>" for n in struck]
    return _pdf(["<</Type/Catalog/Pages 2 0 R>>", "<</Type/Pages/Count 1/Kids[3 0 R]>>",
                 "<</Type/Page/Parent 2 0 R/MediaBox[0 0 600 800]/Resources<</Font<</F1 5 0 R>>>>/Contents 4 0 R/Annots["
                 + " ".join(f"{8 + n} 0 R" for n in range(len(marks))) + "]>>",
                 f"<</Length {len(words)}>>stream\n{words}\nendstream",
                 "<</Type/Font/Subtype/Type0/BaseFont/STSong-Light/Encoding/UniGB-UCS2-H/DescendantFonts[6 0 R]>>",
                 "<</Type/Font/Subtype/CIDFontType0/BaseFont/STSong-Light/CIDSystemInfo<</Registry(Adobe)/Ordering(GB1)/Supplement 4>>"
                 "/FontDescriptor 7 0 R/DW 1000>>",
                 "<</Type/FontDescriptor/FontName/STSong-Light/Flags 6/FontBBox[-25 -254 1000 880]/ItalicAngle 0/Ascent 880/Descent -120"
                 "/CapHeight 880/StemV 93>>", *marks])


HEAD = "合同 QH-RV-12 正文。"


@pytest.mark.parametrize("name, alone, both", [
    ("合同.xlsx", lambda: _sheet({"A1": HEAD, "A2": GONE}, strike=["A2"]), lambda: _sheet({"A1": NOW, "A2": GONE}, strike=["A2"])),
    ("合同.pptx", lambda: _slide((HEAD, False), (GONE, True)), lambda: _slide((NOW, False), (GONE, True))),
    ("合同.pdf", lambda: _page(HEAD, GONE, struck=[1]), lambda: _page(NOW, GONE, struck=[1])),
], ids=["cell", "slide", "page"])
def test_struck_words_prove_nothing_and_leave_the_current_amount_usable(tmp_path, name, alone, both):
    alone, both = alone(), both()
    blocks = materials.prepare(name, alone)[2]
    assert [b["aside"] for b in blocks if "3,001.00" in b["text"]] == ["apart"]
    assert "3,001.00" not in materials.prepare(name, alone)[1].decode()
    assert _held(tmp_path, name, alone, GONE)
    assert not _held(tmp_path, name, both, NOW) and _held(tmp_path, name, both, GONE)


def test_a_strikeout_mark_takes_only_the_words_under_it():
    found, unread = read("页.pdf", _page("第一行 1.00", "第二行 2.00", "第三行 3.00", struck=[0, 2]))
    assert found == {"第 1 页": "第二行 2.00", "第 1 页 · 删除线 1": "带删除线的文字：第一行 1.00",
                     "第 1 页 · 删除线 2": "带删除线的文字：第三行 3.00"} and unread == []


def test_each_property_of_a_style_is_looked_up_by_itself():
    styles = ('<w:style w:type="character" w:styleId="Bold"><w:rPr><w:b/></w:rPr></w:style><w:style w:type="paragraph" w:styleId="P">'
              '<w:rPr><w:vanish/></w:rPr></w:style><w:style w:type="paragraph" w:styleId="Q"><w:basedOn w:val="P"/><w:rPr><w:strike w:val="0"/>'
              '</w:rPr></w:style>')
    body = (f'<w:p><w:pPr><w:pStyle w:val="P"/></w:pPr>{run("甲 1.00", "<w:rStyle w:val=" + chr(34) + "Bold" + chr(34) + "/>")}</w:p>'
            f'<w:p><w:pPr><w:pStyle w:val="Q"/></w:pPr>{run("乙 2.00")}{run("丙 3.00", "<w:vanish w:val=" + chr(34) + "0" + chr(34) + "/>")}</w:p>')
    found, _ = read("样式.docx", word(body, [("styles", "styles", styles)], [("s", "styles", "styles")]))
    assert list(found.values()) == ["丙 3.00", "隐藏文字：甲 1.00", "隐藏文字：乙 2.00"]


def test_a_field_without_a_stored_result_leaves_a_mark():
    char = lambda kind: f'<w:r><w:fldChar w:fldCharType="{kind}"/></w:r>'
    code = lambda text: f"<w:r><w:instrText>{text}</w:instrText></w:r>"
    circled = r"eq \o\ac(○,1)"
    body = (f"<w:p>{run('编号')}{char('begin')}{code(circled)}{char('end')}{run('元')}</w:p>"
            f"<w:p>{run('第')}{char('begin')}{code('PAGE')}{char('end')}{run('页')}</w:p>"
            f"<w:p>{run('未关')}{char('begin')}{run('5.00 元')}</w:p>" + p("后文"))
    found, unread = read("域.docx", word(body))
    assert list(found.values()) == ["编号〔域〕元", "第页", "未关", "后文"]
    assert unread == ["域 2 处（正文 第 1 段、正文 第 3 段）"]
    nested = (f"<w:p>{char('begin')}{code('TOC')}{char('separate')}{run('目录')}{char('begin')}{code('PAGEREF')}{run('丢 7.00')}</w:p>" + p("后文"))
    assert read("域.docx", word(nested))[1] == ["域 1 处（正文 第 1 段）"]


def test_word_symbols_fields_and_what_cannot_be_read():
    field = lambda code, result: ('<w:r><w:fldChar w:fldCharType="begin"/></w:r><w:r><w:instrText>' + code + '</w:instrText></w:r>'
                                  '<w:r><w:fldChar w:fldCharType="separate"/></w:r><w:r><w:t>' + result + '</w:t></w:r>'
                                  '<w:r><w:fldChar w:fldCharType="end"/></w:r>')
    body = ('<w:p><w:r><w:sym w:font="Wingdings" w:char="F0FE"/><w:t>已付</w:t><w:sym w:font="Wingdings" w:char="F0A8"/><w:t>未付</w:t></w:r></w:p>'
            f'<w:p>{field("= SUM(ABOVE)", "1,200.00")}<w:r><w:t> 元</w:t></w:r></w:p>'
            '<w:p><w:r><w:t>利率</w:t></w:r><m:oMath><m:r><m:t>12</m:t></m:r></m:oMath></w:p>'
            '<w:p><w:r><w:drawing><a:blip r:embed="x"/></w:drawing><w:drawing><c:chart r:id="y"/></w:drawing><w:object/></w:r></w:p>'
            '<w:p><w:pPr><w:numPr><w:ilvl w:val="0"/><w:numId w:val="1"/></w:numPr></w:pPr><w:r><w:t>付款</w:t></w:r></w:p>'
            '<w:p><w:r><w:pict><v:shape><v:textpath string="作废"/></v:shape></w:pict></w:r></w:p>')
    numbering = '<w:abstractNum w:abstractNumId="3"><w:lvl w:ilvl="0"><w:numFmt w:val="decimal"/></w:lvl></w:abstractNum><w:num w:numId="1"><w:abstractNumId w:val="3"/></w:num>'
    found, unread = read("表单.docx", word(body, [("numbering", "numbering", numbering)], [("n", "numbering", "numbering")]))
    assert list(found.values()) == ["☑已付☐未付", "1,200.00 元", "利率〔公式〕", "付款", "作废"]
    assert unread == ["公式 1 处（正文 第 3 段）", "图片 1 张（正文 第 4 段）", "图表 1 处（正文 第 4 段）", "嵌入对象 1 处（正文 第 4 段）",
                      "自动编号 1 处（正文 第 5 段）"]


def test_a_document_stored_with_the_first_reading_keeps_its_positions(tmp_path):
    paper = Document()
    paper.add_paragraph("金额 100.00 元")
    paper.sections[0].header.paragraphs[0].text = "页眉"
    out = BytesIO()
    paper.save(out)
    doc = document(tmp_path, 1, "旧.docx", out.getvalue())
    assert [b["where"] for b in doc["locations"]] == ["正文 · 第 1 段", "页眉 1 · 第 1 段"]
    parts, blocks = materials.carriers("旧.docx", out.getvalue(), reader=1)
    old = {**doc, "locations": blocks, "parts": [{**doc["parts"][0], "positions": [0],
           "engine_sha256": materials.sha256(parts[0][1]).hexdigest()}]}
    del old["reader"]
    assert [b["where"] for b in materials.reread(tmp_path, old)] == ["正文 · 第 1 段"]
    assert materials.left_unread(old) and not materials.left_unread(doc)


# -- Excel

ACCOUNTING = '_ "¥"* #,##0.00_ ;_ "¥"* -#,##0.00_ ;_ "¥"* "-"??_ ;_ @_ '


@pytest.mark.parametrize("stored,code,shown", [
    ("1250.5", "General", "1250.5"), ("1250.5", '"¥"#,##0.00', "¥1,250.50"), ("1250.5", "[$¥-804]#,##0.00", "¥1,250.50"),
    ("1250.5", ACCOUNTING, "¥1,250.50"), ("-1250.5", ACCOUNTING, "¥-1,250.50"), ("0", ACCOUNTING, "¥-（存储值 0）"),
    ("0.125", "0.00%", "12.50%"), ("0.12345", "0.00%", "12.35%（存储值 0.12345）"), ("46086", "yyyy/m/d", "2026/3/5"),
    ("46086.5569444444", "yyyy/m/d", "2026/3/5（存储值 2026-03-05 13:22:00）"), ("46086.5569444444", "yyyy/m/d h:mm", "2026/3/5 13:22"),
    ("46086", 'yyyy"年"m"月"d"日";@', "2026年3月5日"), ("46086", 'm"月"d"日"', "3月5日（存储值 2026-03-05）"),
    ("46086", "[$-F800]dddd\\,\\ mmmm\\ dd\\,\\ yyyy", "2026年3月5日"), ("46086", "m/d/yyyy", "3/5/2026（存储值 2026-03-05）"), ("46086", "d-mmm-yyyy", "5-Mar-2026"), ("0.5569444444", "h:mm", "13:22"),
    ("0.5569444444", "h:mm AM/PM", "1:22 PM"), ("1.5", "[h]:mm", "36:00"), ("46086.55", "mm:ss.0", "12:00.0（存储值 2026-03-05 13:12:00）"),
    ("1.005", "0.00", "1.01（存储值 1.005）"), ("0.30000000000000004", "0.0", "0.3"), ("1250.4999999999998", "0.00", "1250.50"),
    ("-1250.5", "#,##0.00;(#,##0.00)", "(1,250.50)（存储值 -1250.5）"), ("-1250.5", "#,##0.00;[Red]#,##0.00", "1,250.50（存储值 -1250.5）"),
    ("1250000", "#,##0,", "1,250（存储值 1250000）"), ("125.5", '0.00"万元"', "125.50万元"), ("12", '"2026-"000', "2026-012（存储值 12）"),
    ("872", "000000", "000872"), ("1.2505E3", "General", "1250.5"), ("99.5", ";;;", "（存储值 99.5）"),
    ("1.5", "# ?/?", "1.5（存储值，未还原显示格式）"), ("0", "yyyy/m/d", "0（存储值，未还原显示格式）"), ("0.5", "yyyy/m/d h:mm", "0.5（存储值，未还原显示格式）"),
    ("46086", '[$-804]yyyy"年"m"月"d"日" dddd', "2026年3月5日 星期四"), ("46086", "[$-411]ggge", "2026-03-05（存储值，未还原显示格式）"),
    ("46086", "@", "46086"), ("1250.5", "0.00E+00", "1250.5（存储值，未还原显示格式）"),
    ("1250", "[DBNum2]General", "1250（存储值，未还原显示格式）"), ("60", "yyyy/m/d", "60（存储值，未还原显示格式）"),
    ("1234567.891", "#,##0.###", "1,234,567.891"), ("5", "#,##0.##", "5."), ("0.5", "#.00", ".50"),
])
def test_a_number_reads_as_excel_shows_it_and_never_loses_its_value(stored, code, shown):
    assert sheets.display(stored, code) == shown


def test_the_1904_calendar_is_followed_and_a_cut_number_is_refused():
    assert sheets.display("44624", "yyyy-mm-dd", mac=True) == "2026-03-05"
    with pytest.raises(ValueError, match="15 位"):
        sheets.display("6.2220212345678901E+18", "0")


S = 'xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" xmlns:r="' + REL.rstrip("/") + '"'


def book(rows, *, states=("",), properties="", extra="", parts=(), links=(), formats=()):
    formats = ["General", *formats]
    parts = {"xl/styles.xml": f"<styleSheet {S}><numFmts>" + "".join(
        f'<numFmt numFmtId="{164 + i}" formatCode="{f.replace(chr(34), "&quot;")}"/>' for i, f in enumerate(formats) if type(f) is str)
        + "</numFmts><cellXfs>" + "".join(f'<xf numFmtId="{164 + i if type(f) is str else f}"/>' for i, f in enumerate(formats)) + "</cellXfs></styleSheet>",
        **{f"xl/worksheets/sheet{i}.xml": f"<worksheet {S}>{rows}{extra}</worksheet>" for i in range(1, len(states) + 1)}, **dict(parts)}
    sheets_ = "".join(f'<sheet name="表{i}" sheetId="{i}" r:id="s{i}" {state}/>' for i, state in enumerate(states, 1))
    return package("xl/workbook.xml", f"<workbook {S}><sheets>{sheets_}</sheets>{properties}</workbook>", parts, {
        "xl/workbook.xml": [("st", "styles", "styles.xml"), *((f"s{i}", "worksheet", f"worksheets/sheet{i}.xml") for i in range(1, len(states) + 1))],
        **dict(links)})


def test_one_unusual_cell_does_not_refuse_the_workbook():
    rows = ('<cols><col min="4" max="4" hidden="1"/></cols><sheetData>'
            '<row r="1"><c r="A1" t="inlineStr"><is><t>金额</t></is></c><c r="B1" s="1"><v>1250.5</v></c></row>'
            '<row r="2"><c r="A2" s="1"><f>B1*2</f><v>2501</v></c><c r="B2"><f>B1*3</f></c><c r="C2" t="str"><f>A1</f><v>金额</v></c></row>'
            '<row r="3" hidden="1"><c r="A3"><v>7</v></c><c r="B3" t="b"><v>1</v></c><c r="C3" t="e"><f>1/0</f><v>#DIV/0!</v></c></row>'
            '<row r="4"><c r="A4"><v>6.2220212345678901E+18</v></c><c r="D4"><v>8</v></c><c r="E4" s="2"><v>5</v></c></row></sheetData>')
    cells = {}
    unread = []
    for where, text, *_ in materials.sections("账.xlsx", book(rows, formats=['"¥"#,##0.00', 44]), cell_rows=cells, unread=unread):
        cells[where] = text, cells[where]
    assert {where: text for where, (text, _) in cells.items()} == {
        "表1 · 第 1 行": "A1　金额 | B1　¥1,250.50",
        "表1 · 第 2 行": "A2　¥2,501.00（公式结果） | B2　（未读出：公式没有保存结果） | C2　金额（公式结果）",
        "表1 · 第 3 行（隐藏）": "A3　7 | B3　TRUE | C3　#DIV/0!（公式结果）",
        "表1 · 第 4 行（隐藏列 D）": "A4　（未读出：数字超过 15 位，文件没有保存末位） | D4　8 | E4　5.00（币种未写明）"}
    assert cells["表1 · 第 1 行"][1][1] == {"coordinate": "B1", "value": "¥1,250.50", "stored": "1250.5"}
    assert unread == ["公式单元格 1 处（表1 B2）", "数值单元格 1 处（表1 A4）"]


def test_a_broken_cell_or_shape_is_named_and_the_rest_read():
    rows = ('<sheetData><row r="1"><c r="A1" s="99"><v>1</v></c><c r="B1" t="s"><v>7</v></c><c r="C1" t="b"><v>true</v></c>'
            '<c r="D1"><v>12<!-- x -->50</v></c><c r="E1" t="inlineStr"><is><r><rPr><strike/></rPr><t>5,000</t></r><r><t>6,000</t></r></is></c></row></sheetData>')
    drawing = '<x:wsDr xmlns:x="u:x"><x:twoCellAnchor><x:graphicFrame/></x:twoCellAnchor></x:wsDr>'
    found, unread = read("账.xlsx", book(rows, parts={"xl/drawings/d.xml": drawing},
                                        links={"xl/worksheets/sheet1.xml": [("d", "drawing", "../drawings/d.xml")]}))
    lost = "（未读出：单元格内容无法识别）"
    assert found == {"表1 · 第 1 行": f"A1　{lost} | B1　{lost} | C1　TRUE | D1　1250 | E1　6,000",
                     "表1 · 带删除线 · 第 1 行": "E1　（带删除线）5,000"}
    assert unread == ["无法识别的单元格 2 处（表1 A1、表1 B1）"]


def test_a_placeholder_result_is_not_read_as_an_amount():
    rows = '<sheetData><row r="1"><c r="A1"><v>5</v></c><c r="B1"><f>A1*2</f><v>0</v></c></row></sheetData>'
    found, unread = read("账.xlsx", book(rows, properties='<calcPr fullCalcOnLoad="1"/>'))
    assert found == {"表1 · 第 1 行": "A1　5 | B1　（未读出：公式需要重新计算，没有可用的保存结果）"} and unread


def test_hidden_sheets_comments_text_boxes_and_headers_are_marked():
    rows = '<sheetData><row r="1"><c r="A1"><v>5</v></c></row></sheetData>'
    drawing = ('<x:wsDr xmlns:x="u:x" xmlns:a="u:a"><x:twoCellAnchor><x:from><x:col>2</x:col><x:row>3</x:row></x:from><x:grpSp><x:sp><x:txBody>'
               '<a:p><a:r><a:t>框内 6.00 元</a:t></a:r></a:p></x:txBody></x:sp><x:pic/></x:grpSp></x:twoCellAnchor></x:wsDr>')
    comments = f'<comments {S}><authors><author>李四</author></authors><commentList><comment ref="A1" authorId="0"><text><r><t>批注 7.00 元</t></r></text></comment></commentList></comments>'
    found, unread = read("账.xlsx", book(
        rows, states=("", 'state="veryHidden"'), extra='<headerFooter><oddHeader>&amp;C&amp;"宋体"&amp;12内部资料&amp;R第 &amp;P 页</oddHeader></headerFooter>',
        parts={"xl/drawings/d.xml": drawing, "xl/comments1.xml": comments},
        links={"xl/worksheets/sheet1.xml": [("d", "drawing", "../drawings/d.xml"), ("c", "comments", "../comments1.xml")]}))
    assert found == {"表1 · 第 1 行": "A1　5", "表1 · 批注（A1，李四）": "批注 7.00 元", "表1 · 文本框 1（C4 处）": "框内 6.00 元",
                     "表1 · 页眉页脚": "内部资料 第 〔页码〕 页", "表2（隐藏工作表） · 第 1 行": "A1　5",
                     "表2（隐藏工作表） · 页眉页脚": "内部资料 第 〔页码〕 页"}
    assert unread == ["图片 1 张（表1 C4）"]


def test_a_formula_total_can_be_answered_and_a_rounded_one_is_shown_instead(tmp_path):
    def held(cell, claim):
        workbook = openpyxl.Workbook()
        for row in (["合同编号", "合同金额"], ["QH-AF-13", cell]):
            workbook.active.append(row)
        out = BytesIO()
        workbook.save(out)
        doc = document(tmp_path, 1, "台账.xlsx", out.getvalue())
        reply = [json.dumps(f'<chunk chunk_id="{c["id"]}" chunk_index="0"><content>{c["content"]}</content></chunk>') for c in doc["chunks"]]
        rows = excerpts.units(doc["name"], doc["locations"])
        return evidence.verified_answer(tmp_path, [doc], reply, "QH-AF-13 合同金额是多少？", claim)[2], rows
    blocked, rows = held("¥17,200.00（公式结果）", "QH-AF-13 合同金额为 17,200.00 元。")
    assert not blocked and rows[1].shown == "合同编号：QH-AF-13，合同金额：¥17,200.00（公式结果）"
    assert held("¥17,200.00（公式结果）", "QH-AF-13 合同金额为 17,200.01 元。")[0]
    assert held("¥17,200.01（存储值 17200.005）", "QH-AF-13 合同金额为 17,200.01 元。")[0]


# -- PowerPoint

def test_slides_tables_groups_and_notes_are_cited_by_slide():
    ns = f'xmlns:p="u:p" xmlns:a="u:a" xmlns:r="{REL.rstrip("/")}" xmlns:c="u:c"'
    box = lambda text, holder="": f'<p:sp><p:nvSpPr><p:cNvPr/><p:nvPr>{holder}</p:nvPr></p:nvSpPr><p:txBody><a:p><a:r><a:t>{text}</a:t></a:r></a:p></p:txBody></p:sp>'
    tc = lambda text, more="": f"<a:tc {more}><a:txBody><a:p><a:r><a:t>{text}</a:t></a:r></a:p></a:txBody></a:tc>"
    slide = lambda inner, name="sld", more="": f"<p:{name} {ns} {more}><p:cSld><p:spTree>{inner}</p:spTree></p:cSld></p:{name}>"
    table = ('<p:graphicFrame><a:graphic><a:graphicData><a:tbl><a:tr>' + tc("项目") + tc("金额") + '</a:tr><a:tr>' + tc("货款") + tc("1,250.50 元")
             + '</a:tr></a:tbl></a:graphicData></a:graphic></p:graphicFrame>')
    chart = '<p:graphicFrame><a:graphic><a:graphicData><c:chart r:id="z"/></a:graphicData></a:graphic></p:graphicFrame>'
    parts = {"ppt/slides/slide1.xml": slide(box("标题", '<p:ph type="title"/>') + f"<p:grpSp><p:grpSp>{box('组合内 2.00 元')}</p:grpSp></p:grpSp>"
                                            + table + chart + "<p:pic/>" + box("1", '<p:ph type="sldNum"/>')),
             "ppt/slides/slide2.xml": slide(box("第二张放映的 3.00 元"), more='show="0"'),
             "ppt/notesSlides/n.xml": slide(box("备注 4.00 元", '<p:ph type="body"/>') + box("1", '<p:ph type="sldNum"/>'), "notes"),
             "ppt/comments/c.xml": f"<p:cmLst {ns}><p:cm><p:text>批注 5.00 元</p:text></p:cm></p:cmLst>",
             "ppt/slideLayouts/l.xml": slide(box("单击此处编辑标题", '<p:ph type="title"/>') + box("内部资料"), "sldLayout")}
    # The order of the presentation counts, not the order of the file names.
    data = package("ppt/presentation.xml", f'<p:presentation {ns}><p:sldIdLst><p:sldId id="256" r:id="b"/><p:sldId id="257" r:id="a"/></p:sldIdLst></p:presentation>',
                   parts, {"ppt/presentation.xml": [("a", "slide", "slides/slide1.xml"), ("b", "slide", "slides/slide2.xml")],
                           "ppt/slides/slide1.xml": [("n", "notesSlide", "../notesSlides/n.xml"), ("c", "comments", "../comments/c.xml"),
                                                     ("l", "slideLayout", "../slideLayouts/l.xml")]})
    found, unread = read("汇报.pptx", data)
    assert found == {"第 1 页（隐藏）": "第二张放映的 3.00 元", "第 2 页": "标题\n\n组合内 2.00 元",
                     "第 2 页 · 表 1 · 第 1 行": "第 1 列　项目 | 第 2 列　金额", "第 2 页 · 表 1 · 第 2 行": "第 1 列　货款 | 第 2 列　1,250.50 元",
                     "第 2 页 · 备注": "备注 4.00 元", "第 2 页 · 批注 1": "批注 5.00 元", "版式 1（用于第 2 页）": "内部资料"}
    assert unread == ["图表 1 处（第 2 页）", "图片 1 张（第 2 页）"]
    assert materials.tabular("汇报.pptx", "第 2 页 · 表 1 · 第 2 行") and not materials.tabular("汇报.pptx", "第 2 页")


# -- text and PDF

def test_gb18030_text_is_read_and_other_encodings_are_refused():
    text = "登记编号 QH-1，收款人林某，金额人民币 8,600.00 元。\n"
    name, blob, blocks = materials.prepare("登记.txt", text.encode("gb18030"))
    assert blob.decode() == text == blocks[0]["text"]
    for data in ("登記編號，收款人，金額人民幣元。".encode("big5"), "résumé façade".encode("latin-1"), "金額は日本円です".encode("shift-jis"),
                 text.encode("utf-16"), text.encode("gb18030")[:-2]):
        with pytest.raises(UnicodeDecodeError):
            materials.plain_text(data)


def test_plain_files_lose_nothing():
    text = "a\x0bb\x0cc\u2028<!-- 注 -->\n" + "\n\n第 1 行\n" * 700 + "[x]: 1,250.50\n"
    assert "".join(t for _, t in materials.sections("说明.md", text.encode())) == text
    parts, _ = materials.carriers("说明.md", text.encode())
    assert "1,250.50" in parts[-1][1].decode()


def _pdf(objects):
    """A PDF from its numbered objects, with a correct cross-reference table."""
    out, offsets = b"%PDF-1.7\n", []
    for number, item in enumerate(objects, 1):
        offsets.append(len(out))
        out += b"%d 0 obj\n%s\nendobj\n" % (number, item if isinstance(item, bytes) else item.encode("latin-1"))
    start = len(out)
    out += b"xref\n0 %d\n0000000000 65535 f \n" % (len(objects) + 1) + b"".join(b"%010d 00000 n \n" % n for n in offsets)
    return out + b"trailer\n<</Size %d/Root 1 0 R>>\nstartxref\n%d\n%%%%EOF" % (len(objects) + 1, start)


def test_pdf_notes_and_form_fields_are_read_and_pictures_named(tmp_path):
    content = "BT /F1 12 Tf 20 700 Td (Amount 1.00) Tj ET q 9 0 0 9 9 9 cm /Im Do Q"
    page = "<</Type/Page/Parent 2 0 R/MediaBox[0 0 600 800]/Resources<</Font<</F1 5 0 R>>/XObject<</Im 6 0 R>>>>/Contents 4 0 R%s>>"
    data = _pdf(["<</Type/Catalog/Pages 2 0 R/AcroForm<</Fields[8 0 R 9 0 R]/DA(/F1 9 Tf)/DR<</Font<</F1 5 0 R>>>>>>>>",
                 "<</Type/Pages/Count 2/Kids[3 0 R 10 0 R]>>", page % "/Annots[7 0 R 8 0 R 9 0 R]",
                 f"<</Length {len(content)}>>stream\n{content}\nendstream", "<</Type/Font/Subtype/Type1/BaseFont/Helvetica>>",
                 "<</Type/XObject/Subtype/Image/Width 1/Height 1/ColorSpace/DeviceGray/BitsPerComponent 8/Length 1>>stream\n0\nendstream",
                 "<</Type/Annot/Subtype/FreeText/Rect[10 10 90 40]/DA(/F1 9 Tf)/Contents(Note 2,001.00)>>",
                 "<</Type/Annot/Subtype/Widget/FT/Tx/T(amount)/V(3,001.00)/Rect[10 50 90 70]/P 3 0 R/DA(/F1 9 Tf)>>",
                 "<</Type/Annot/Subtype/Widget/FT/Btn/T(paid)/V/Yes/AS/Yes/Rect[10 80 20 90]/P 3 0 R/AP<</N<</Yes 4 0 R/Off 4 0 R>>>>>>",
                 page % ""])
    found, unread = read("表单.pdf", data)
    assert found == {"第 1 页": "Amount 1.00", "第 2 页": "Amount 1.00", "第 1 页 · 表单": "amount：3,001.00\npaid：☑", "第 1 页 · 文本框 1": "Note 2,001.00"}
    assert unread == ["图片 2 张（第 1 页、第 2 页）"]
    assert [materials.page_number(where) for where in found] == [1, 2, 1, 1]


def test_pdf_choices_say_what_the_page_shows_and_the_rest_is_named():
    widget = "<</Type/Annot/Subtype/Widget/Rect[10 50 90 70]/P 3 0 R/DA(/F1 9 Tf)%s>>"
    note = "<</Type/Annot/Subtype/%s/Rect[10 10 90 40]%s>>"
    rows = [widget % "/FT/Ch/Ff 131072/T(cur)/Opt[[(1)(CNY)][(2)(USD)]]/V(1)", widget % "/FT/Ch/Ff 2097152/T(items)/Opt[(A)(B)(C)]/V[(A)(B)]/I[0 1]",
            widget % "/FT/Tx/T(secret)/V(9.00)/F 2", widget % "/FT/Sig/T(sign)/V<</Type/Sig>>",
            note % ("StrikeOut", "/QuadPoints[10 40 90 40 10 10 90 10]"), note % ("Ink", "/Contents(Ink 8.00)/InkList[[1 1 2 2]]"), note % ("FileAttachment", "")]
    refs = " ".join(f"{n} 0 R" for n in range(6, 6 + len(rows)))
    data = _pdf([f"<</Type/Catalog/Pages 2 0 R/AcroForm<</Fields[{refs}]/DR<</Font<</F1 5 0 R>>>>>>>>", "<</Type/Pages/Count 1/Kids[3 0 R]>>",
                 f"<</Type/Page/Parent 2 0 R/MediaBox[0 0 600 800]/Resources<</Font<</F1 5 0 R>>>>/Contents 4 0 R/Annots[{refs}]>>",
                 "<</Length 41>>stream\nBT /F1 12 Tf 20 700 Td (Amount 1.00) Tj ET\nendstream", "<</Type/Font/Subtype/Type1/BaseFont/Helvetica>>", *rows])
    found, unread = read("表单.pdf", data)
    assert found == {"第 1 页": "Amount 1.00", "第 1 页 · 表单": "cur：CNY\nitems：A、B", "第 1 页 · 批注 1": "Ink 8.00"}
    assert unread == ["删除线 1 处（第 1 页）", "隐藏的表单项 1 处（第 1 页）", "签名 1 处（第 1 页）", "附件 1 处（第 1 页）"]


def test_the_file_row_names_what_was_not_read():
    from types import SimpleNamespace
    data = word(p("正文") + '<w:p><w:r><w:drawing><a:blip r:embed="x"/></w:drawing></w:r></w:p>')
    preview = intake.inspect(None, 1, [], [SimpleNamespace(filename="有图.docx", file=BytesIO(data))])
    assert preview["items"][0]["unread"] == ["图片 1 张（正文 第 2 段）"] and "error" not in preview["items"][0]


@pytest.mark.parametrize("xml", ['<!DOCTYPE a [<!ENTITY x "1">]>', ""])
def test_unsafe_or_ambiguous_packages_are_refused(xml):
    data = package("word/document.xml", f"{xml}<w:document {W}><w:body>{p('文')}</w:body></w:document>",
                   {"WORD/document.xml": "<a/>"} if not xml else {})
    with pytest.raises(ValueError):
        office.Word(data, office.Unread())
