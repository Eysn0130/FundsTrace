"""Windows 8C32G acceptance with entirely synthetic material and physical expectations."""
import datetime
import hashlib
from io import BytesIO
import os
from pathlib import Path
import sys
sys.path.insert(0, str(Path(__file__).resolve().parent))
import runtime as rt
import materials


def fixtures(folder):
    from PIL import Image, ImageDraw, ImageFont
    from openpyxl import Workbook
    from reportlab.pdfgen.canvas import Canvas
    from reportlab.lib.utils import ImageReader
    font = ImageFont.truetype(str(Path(os.environ["WINDIR"]) / "Fonts/msyh.ttc"), 52)
    image = Image.new("RGB", (1560, 680), "white")
    graphics = ImageDraw.Draw(image)
    for i, text in enumerate(("清泉档案交接记录", "材料编号 QS-4178", "移交纸质材料三份", "登记时间以原件为准")):
        graphics.text((96, 80+i*124), text, font=font, fill="#131a2a")
    image.save(folder/"scan.png")
    pdf = Canvas(str(folder/"image-only.pdf"),pagesize=(780,340))
    pdf.drawImage(ImageReader(image),0,0,width=780,height=340)
    pdf.showPage()
    pdf.save()
    office = Workbook()
    sheet = office.active
    sheet.title = "签收记录"
    sheet.append(["编号","金额（元）","登记日期"])
    sheet.append([19,1380.2,datetime.datetime(2026,1,9)])
    for key, fmt in [("A2","000000"), ("B2","#,##0.00"), ("C2","yyyy-mm-dd")]:
        sheet[key].number_format = fmt
    office.save(folder/"decimal.xlsx")
    sheet["B2"]=1380.203
    rejected=BytesIO()
    office.save(rejected)
    try:
        materials.prepare("ambiguous.xlsx",rejected.getvalue())
    except ValueError:
        pass
    else:
        raise AssertionError("Hidden decimals must not be silently rounded")
    repeated = ("北辰归档工作记录（合成材料）\n\n第一卷由松林档案馆接收，登记编号 BC-3017。"
                "纸质回执仅证明文件交接。\n\n")
    steps = ["清点文件页数", "登记材料种类", "核对交接日期", "查看归档期限", "对照物品清册", "登记移交凭证", "复核材料名称", "记录接收时间"]
    for i in range(96):
        repeated += f"档案整理第{i+1}项。{steps[i%len(steps)]}，由经手人和接收人逐件记录，未注明的部分留空待核。\n"
    repeated += "\n末页另记，末卷交接回执编号为 XY-7642，接收窗口为南门三号窗。未提供收款人银行入账回单，不能确认实际到账。"
    (folder/"archive.txt").write_text(repeated, encoding="utf8")


def check():
    rt.check_target()
    directory = rt.ROOT/"samples/extended"
    directory.mkdir(parents=True, exist_ok=True)
    fixtures(directory)
    receipt = {}
    for name in ("decimal.xlsx", "archive.txt", "scan.png", "image-only.pdf"):
        raw=(directory/name).read_bytes()
        scans = {}
        parts, blocks = materials.carriers(name,raw,scans=scans,with_cells=True)
        combined = "\n".join(r["text"] for r in blocks)
        print(name,len(parts),len(raw),len(combined),len(scans),flush=True)
        if name == "decimal.xlsx":
            assert [c["value"] for c in blocks[1]["cells"]] == ["000019","1,380.20","2026-01-09"]
        if name == "archive.txt":
            assert len(combined)>3500 and len(parts)>1
            assert "BC-3017" in parts[0][1].decode() and "XY-7642" in parts[-1][1].decode()
            assert "".join(r["text"] for r in blocks)==raw.decode()
            assert set(range(len(blocks))) == set(i for _,_,ids in parts for i in ids)
        if name in ("scan.png","image-only.pdf"):
            assert len(scans)==1 and "4178" in combined.replace(" ","") and "材料" in combined.replace(" ","")
            if name.endswith(".pdf"):
                assert materials.preview_pdf(raw,1).startswith("iVBOR")
        receipt[name] = dict(bytes=len(raw),sha256=hashlib.sha256(raw).hexdigest(),
                             sections=len(blocks),parts=len(parts),scans=len(scans))
    print("4 document checks complete")
    rt.write(rt.ROOT/"logs/extended-inputs.json",receipt)


if __name__ == "__main__":
    check()
