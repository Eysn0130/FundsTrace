"""Local parsing of synthetic sources, with physical locations and original-byte checks."""
from hashlib import sha256
import importlib.util
from io import BytesIO
from types import SimpleNamespace

import pytest
from knowledge_fixtures import FIRST, SECOND

from app.services.knowledge import intake, materials


def has(module):
    return importlib.util.find_spec(module) is not None


def test_plain_text_keeps_original_bytes_and_line_ranges():
    name, data = SECOND
    engine_name, blob, blocks = materials.prepare(name, data)
    assert engine_name == name and blob == data
    assert blocks == [{"where": "原文 · 第 1 至 6 行", "text": data.decode()}]
    parts, located = materials.carriers(*FIRST)
    assert len(parts) == 1 and parts[0][1] == FIRST[1] and located[0]["where"].startswith("原文")
    csv = "单号,金额\n000872,8600.00\n".encode()
    # The same bytes as text: a .csv name sets off the engine's own table summary by the chat model.
    assert materials.prepare("补件.csv", csv)[:2] == ("补件.csv.txt", csv)
    assert materials.carriers("补件.csv", csv)[0][0][0] == "补件.csv.txt"


def test_long_text_is_split_without_renumbering_lines():
    text = "".join(f"第 {i} 行 登记编号 QH-{i:04d}，金额人民币 {i}.00 元。\n" for i in range(1, 400))
    spans = []
    parts, blocks = materials.carriers("长登记.txt", text.encode(), spans=spans)
    assert len(parts) > 1 and all(name.startswith("长登记.txt · ") for name, _, _ in parts)
    assert "".join(b["text"] for b in blocks) == text
    assert blocks[0]["where"] == "原文 · 第 1 至 24 行"
    assert sum(end - start for bounds in spans for _, start, end in bounds) == len(text)


@pytest.mark.parametrize("name,data", [
    ("a.exe", b"x"), ("../a.txt", b"x"), (" a.txt", b"x"), ("a.txt", b""), ("a.txt", b"   "),
    ("a.txt", b"a\0b"),
    # An explicit id: a 12 MiB bytes value would become a 12 MiB test name in every report and CI log line.
    pytest.param("a.txt", b"x" * (materials.LIMIT + 1), id="a.txt-over-limit"),
])
def test_validate_refuses_unsupported_sources(name, data):
    with pytest.raises(ValueError):
        materials.validate(name, data)


def test_xlsx_keeps_cells_and_leading_zeros():
    from openpyxl import Workbook

    def book(extra=None):
        workbook = Workbook()
        sheet = workbook.active
        sheet.title = "补件"
        sheet.append(["单号", "材料类别", "登记编号", "金额"])
        sheet.append(["000872", "缴存回执", "FX-0472", 8600])
        sheet["D2"].number_format = "0.00"
        if extra:
            extra(sheet)
        out = BytesIO()
        workbook.save(out)
        return out.getvalue()

    _, blob, blocks = materials.prepare("sheet.xlsx", book(), with_cells=True)
    assert "A2　000872" in blob.decode() and "D2　8600.00" in blob.decode()
    row = next(b for b in blocks if b["where"] == "补件 · 第 2 行")
    assert {"coordinate": "A2", "value": "000872"} in row["cells"]
    with pytest.raises(ValueError, match="Formula"):
        materials.prepare("sheet.xlsx", book(lambda s: s.__setitem__("E2", "=D2*2")), reader=1)
    rounded = book(lambda s: (s.__setitem__("D3", 1.005), setattr(s["D3"], "number_format", "0.00")))
    with pytest.raises(ValueError, match="round"):
        materials.prepare("sheet.xlsx", rounded, reader=1)
    # The current reading keeps the workbook and says which cell has no saved result.
    unread = []
    blocks = materials.prepare("sheet.xlsx", book(lambda s: s.__setitem__("E2", "=D2*2")), unread=unread)[2]
    assert "D2　8600.00 | E2　（未读出：" in blocks[1]["text"] and unread == ["公式单元格 1 处（补件 E2）"]
    assert materials.prepare("sheet.xlsx", rounded)[2][-1]["text"] == "D3　1.01（存储值 1.005）"


@pytest.mark.skipif(not has("docx"), reason="python-docx is not installed")
def test_docx_paragraphs_and_tables_keep_positions():
    from docx import Document
    word = Document()
    word.add_heading("档案接收办法", 0)
    word.add_paragraph("受理号 WS-3019 对应青禾资料室。仅登记纸质附件。")
    word.add_table(rows=1, cols=2).rows[0].cells[1].text = "登记簿页 009"
    out = BytesIO()
    word.save(out)
    _, blob, blocks = materials.prepare("register.docx", out.getvalue())
    assert [b["where"] for b in blocks if "WS-3019" in b["text"]] == ["正文 · 第 2 段"]
    assert any(b["where"] == "表 1 · 第 1 行" and "第 2 列　登记簿页 009" in b["text"] for b in blocks)


def _pdf(pages):
    from reportlab.pdfgen.canvas import Canvas
    out = BytesIO()
    canvas = Canvas(out)
    for lines in pages:
        for i, line in enumerate(lines):
            canvas.drawString(72, 700 - 20 * i, line)
        canvas.showPage()
    canvas.save()
    return out.getvalue()


@pytest.mark.skipif(not (has("pypdfium2") and has("reportlab")), reason="pypdfium2 or reportlab is not installed")
def test_pdf_pages_keep_their_numbers_and_preview():
    data = _pdf([["Review scope for refund material."], ["Return window QF-6208.", "Receipt only."]])
    _, blob, blocks = materials.prepare("review.pdf", data)
    assert [b["where"] for b in blocks if "QF-6208" in b["text"]] == ["第 2 页"]
    assert "QF-6208" in blob.decode()
    assert materials.preview_pdf(data, 2).startswith("iVBOR")
    with pytest.raises(ValueError):
        materials.preview_pdf(data, 3)


def test_originals_are_stored_once_and_checked_on_read(tmp_path):
    name, data = FIRST
    digest = sha256(data).hexdigest()
    with pytest.raises(ValueError):
        materials.save_original(tmp_path, digest, data + b"x")
    materials.save_original(tmp_path, digest, data)
    materials.save_original(tmp_path, digest, data)
    assert materials.read_original(tmp_path, {"sha256": digest}) == data
    (tmp_path / "originals" / digest).write_bytes(data + b" ")
    with pytest.raises(ValueError, match="changed"):
        materials.read_original(tmp_path, {"sha256": digest})
    with pytest.raises(ValueError):
        materials.read_original(tmp_path, {"sha256": "../" + digest[3:]})


def test_reread_detects_a_changed_projection(tmp_path):
    from knowledge_fixtures import document
    item = document(tmp_path, 1, *SECOND)
    assert materials.reread(tmp_path, item) == item["locations"]
    with pytest.raises(ValueError, match="projection"):
        materials.reread(tmp_path, {**item, "parts": [{**item["parts"][0], "engine_sha256": "0" * 64}]})


def _upload(name, data):
    return SimpleNamespace(filename=name, file=BytesIO(data))


def test_intake_parses_in_an_isolated_interpreter_and_confirms_once():
    preview = intake.inspect(None, 3, [], [_upload(*SECOND), _upload("坏.txt", b"\xff\xfe\x00"), _upload(*SECOND)])
    first, bad, repeat = preview["items"]
    assert first["sections"] == 1 and first["parts"] == 1 and first["recognized"] == 0 and "error" not in first
    assert bad["error"] and repeat["error"]
    assert list(preview["inputs"]) == [0]
    preview["session"] = "s1"
    body = {"ticket": preview["ticket"], "session": "s1", "selected": [0]}
    assert [v["name"] for v in intake.confirm(preview, body, 3)] == [SECOND[0]]
    for wrong in ({**body, "session": "s2"}, {**body, "selected": [1]}, {**body, "ticket": "x"}):
        with pytest.raises(ValueError):
            intake.confirm(preview, wrong, 3)
    with pytest.raises(ValueError):
        intake.confirm(preview, body, 4)


def test_intake_refuses_known_content_and_oversized_batches():
    preview = intake.inspect(None, 1, [{"sha256": sha256(FIRST[1]).hexdigest()}], [_upload(*FIRST)],
                             run=lambda _: pytest.fail("nothing to parse"))
    assert preview["items"][0]["error"] and not preview["inputs"]
    with pytest.raises(ValueError):
        intake.inspect(None, 1, [], [])


def test_frozen_intake_runs_the_backend_executable(monkeypatch):
    # desktop_backend.py dispatches this argument to intake.main() before reading any bootstrap.
    seen = {}

    def run(command, **options):
        seen["command"] = command
        return SimpleNamespace(stdout=b"[]")

    monkeypatch.setattr(intake.sys, "frozen", True, raising=False)
    monkeypatch.setattr(intake.subprocess, "run", run)
    assert intake.run_isolated([]) == []
    assert seen["command"] == [intake.sys.executable, "--knowledge-intake"]


@pytest.mark.skipif(not (has("pypdfium2") and has("reportlab")), reason="pypdfium2 or reportlab is not installed")
def test_pdf_without_text_reports_ocr_unavailable_off_windows():
    import base64
    import os
    if os.name == "nt":
        pytest.skip("Windows OCR may be available")
    data = _pdf([[]])
    result = intake.parse_batch([{"name": "scan.pdf", "data": base64.b64encode(data).decode()}])
    assert result == [{"error": intake.reason(ValueError("Windows OCR unavailable"), ".pdf")}]
    assert "识别" in result[0]["error"]


def test_source_staging_never_extends_the_verified_target_name(tmp_path, monkeypatch):
    from pathlib import Path

    _, content = FIRST
    identity = sha256(content).hexdigest()
    target = tmp_path / "originals" / identity
    replace = materials.os.replace
    seen = []

    def checked(source, destination):
        source, destination = Path(source), Path(destination)
        assert source.parent == destination.parent == target.parent
        assert len(source.name) <= len(identity) and destination == target
        assert source.read_bytes() == content
        seen.append(source.name)
        replace(source, destination)

    monkeypatch.setattr(materials.os, "replace", checked)
    materials.save_original(tmp_path, identity, content)
    assert seen and list(target.parent.iterdir()) == [target]
    assert materials.read_original(tmp_path, {"sha256": identity}) == content


def test_interrupted_wiki_save_preserves_other_artifacts_and_the_original(tmp_path, monkeypatch):
    _, content = FIRST
    identity = sha256(content).hexdigest()
    root = tmp_path / "originals"
    root.mkdir()
    existing = root / identity
    existing.write_bytes(b"synthetic prior edition")
    other = root / ".partial"
    other.write_bytes(b"unrelated synthetic file")

    def interrupted(*args):
        raise OSError("simulated failure before replacement")

    monkeypatch.setattr(materials.os, "replace", interrupted)
    with pytest.raises(OSError, match="simulated failure"):
        materials.save_original(tmp_path, identity, content)
    assert sorted(root.iterdir()) == sorted([existing, other])
    assert existing.read_bytes() == b"synthetic prior edition"
    assert other.read_bytes() == b"unrelated synthetic file"
