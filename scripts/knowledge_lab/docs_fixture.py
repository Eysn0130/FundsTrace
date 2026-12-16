"""Generate private synthetic office/PDF inputs on the Windows acceptance machine only."""
from pathlib import Path
import os
import sys
sys.path.insert(0, str(Path(__file__).resolve().parent))
from runtime import ROOT, check_target, digest, write
from fixtures import FIRST, SECOND, QUESTION


def fixtures():
    from reportlab.pdfgen.canvas import Canvas
    from reportlab.pdfbase import pdfmetrics
    from reportlab.pdfbase.ttfonts import TTFont
    from reportlab.lib.pagesizes import A4
    from reportlab.lib.colors import HexColor
    import pypdfium2 as pdfium
    from docx import Document
    from openpyxl import Workbook

    folder = ROOT / "samples"
    folder.mkdir(exist_ok=True)
    for name, data in [FIRST, SECOND]:
        (folder / name).write_bytes(data)
    (folder / "question.txt").write_text(QUESTION, encoding="utf8")
    out = folder / "review.pdf"
    font = Path(os.environ["WINDIR"]) / "Fonts/msyh.ttc"
    if not font.is_file():
        font = font.with_name("simsun.ttc")
    pdfmetrics.registerFont(TTFont("Lab-CN", str(font), subfontIndex=0))
    page = Canvas(str(out), pagesize=A4)
    page.setTitle("青禾资料核对说明 · 合成样例")
    for number, (title, lines) in enumerate([
        ("青禾资料核对说明", ["核对范围为退款申请材料的补交手续。", "第一部分记录受理范围，第二部分说明补交地点。"]),
        ("补交地点与登记凭证", ["补交地点为青禾资料室北窗，窗口编号 QF-6208。", "补交回执仅确认资料收讫，不能证明款项到账。"])
    ], start=1):
        page.setFillColor(HexColor("#3056a7"))
        page.rect(45, 766, 22, 5, fill=1, stroke=0)
        page.setFont("Lab-CN", 11)
        page.drawString(45, 740, "循迹   /   合成验证资料")
        page.setFillColor(HexColor("#16263f"))
        page.setFont("Lab-CN", 24)
        page.drawString(45, 670, title)
        page.setFont("Lab-CN", 14)
        for i, line in enumerate(lines):
            page.drawString(45, 605 - 35*i, line)
        page.setStrokeColor(HexColor("#c8d4e4"))
        page.line(45, 69, 549, 69)
        page.setFont("Lab-CN", 10)
        page.drawString(45, 46, "青禾项目   /   样本 FT-03")
        page.drawRightString(548, 46, f"第 {number} 页   /   共 2 页")
        page.showPage()
    page.save()
    with pdfium.PdfDocument(str(out)) as document:
        if len(document) != 2:
            raise ValueError("PDF pages")
        for i in range(2):
            p = document[i]
            p.render(scale=1.25).to_pil().save(folder / f"preview-{i+1}.png")
            actual = p.get_textpage().get_text_range()
            if ("QF-6208" in actual) != (i == 1):
                raise ValueError("Lost page anchor")
            p.close()
    word = Document()
    word.add_heading("档案接收办法", 0)
    word.add_paragraph("受理号 WS-3019 对应青禾资料室。仅登记纸质附件。")
    word.add_table(rows=1, cols=2).rows[0].cells[1].text = "登记簿页 009"
    word.save(folder / "register.docx")
    workbook = Workbook()
    sheet = workbook.active
    sheet.title = "补件"
    sheet.append(["单号", "材料类别", "登记编号"])
    sheet.append(["000872", "缴存回执", "FX-0472"])
    workbook.save(folder / "sheet.xlsx")
    answer = {p.name: {"size": p.stat().st_size, "hash": digest(p)}
              for p in folder.iterdir() if p.suffix in (".docx", ".xlsx", ".md", ".pdf", ".txt")}
    write(ROOT / "logs/fixture.json", answer)
    print("Synthetic fixtures", len(answer), "PDF pages", 2, "identifier on page two only")


if __name__ == "__main__":
    check_target()
    fixtures()
