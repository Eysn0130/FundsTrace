"""Documents of the case folder read for the Agent: words with their places, and a name for everything left out."""
import json
from io import BytesIO

import pytest
from test_canvas_query import desktop  # noqa: F401

from app.services.knowledge import intake, reading

PATH = "/__desktop/read-document"


def pdf(*pages):
    """Pages of text, or None for one without words. Latin letters: the base fonts hold no others."""
    objects, kids = ["<</Type/Catalog/Pages 2 0 R>>", None, "<</Type/Font/Subtype/Type1/BaseFont/Helvetica>>"], []
    for lines in pages:
        text = "BT /F1 9 Tf 30 800 Td " + " ".join(f"({line}) Tj 0 -10 Td" for line in lines or ()) + " ET" if lines else ""
        objects.append(f"<</Length {len(text)}>>stream\n{text}\nendstream")
        objects.append(f"<</Type/Page/Parent 2 0 R/MediaBox[0 0 595 842]/Resources<</Font<</F1 3 0 R>>>>/Contents {len(objects)} 0 R>>")
        kids.append(f"{len(objects)} 0 R")
    objects[1] = f"<</Type/Pages/Count {len(kids)}/Kids[{' '.join(kids)}]>>"
    out, places = b"%PDF-1.4\n", []
    for number, body in enumerate(objects, 1):
        places.append(len(out))
        out += f"{number} 0 obj\n{body}\nendobj\n".encode()
    table = "".join(f"{at:010d} 00000 n \n" for at in places)
    return out + f"xref\n0 {len(objects) + 1}\n0000000000 65535 f \n{table}trailer<</Size {len(objects) + 1}/Root 1 0 R>>\nstartxref\n{len(out)}\n%%EOF".encode()


def ask(desktop, kind, data, start=(1, 0), status=200):  # noqa: F811
    response = desktop.post(PATH, content=json.dumps({"kind": kind, "from": list(start)}).encode() + b"\n" + data)
    assert response.status_code == status, response.text
    return response.json()


def test_a_pdf_is_read_and_a_page_without_words_is_named(desktop):  # noqa: F811
    found = ask(desktop, ".pdf", pdf(["Payee A 890.12"], None, ["End 5,190.12"]))
    assert found["items"] == [["第 1 页", "Payee A 890.12"], ["第 3 页", "End 5,190.12"]]
    assert found["total"] == 3 and found["next"] is None
    assert any("第 2 页没有读出文字" in line for line in found["unread"])


def test_long_files_go_on_where_they_stopped_and_lose_nothing():
    lines = [f"row {n} amount {n}.{n % 100:02d} " + "x" * 60 for n in range(300)]
    for name, data in (("a.pdf", pdf(lines[:70], lines[70:140], lines[140:220], lines[220:])), ("a.docx", word(lines))):
        start, words, parts = [1, 0], "", 0
        while start:
            found = reading.read(name, data, start)
            words += "\n".join(text for _, text in found["items"])
            assert len("".join(text for _, text in found["items"])) <= 2 * reading.SIZE
            start, parts = found["next"], parts + 1
            assert parts < 40
        assert parts > 3 and all(f"row {n} amount {n}.{n % 100:02d} x" in words for n in range(300)), name


def word(lines):
    from docx import Document
    document, out = Document(), BytesIO()
    for line in lines:
        document.add_paragraph(line)
    table = document.add_table(1, 2)
    table.cell(0, 0).text, table.cell(0, 1).text = "收款方", "张三 四千三百元整"
    document.save(out)
    return out.getvalue()


def test_chinese_words_and_tables_keep_their_places(desktop):  # noqa: F811
    found = ask(desktop, ".docx", word(["对账说明，合计 5,190.12 元"]))
    assert found["items"][0] == ["正文 · 第 1 段", "对账说明，合计 5,190.12 元"]
    assert "张三 四千三百元整" in found["items"][-1][1] and found["items"][-1][0].startswith("表 1")


def test_what_cannot_be_opened_is_refused_with_a_reason(desktop):  # noqa: F811
    # Any owner's and user's key that do not fit make a file ask for its password.
    locked = pdf(["secret"]).replace(b"/Root 1 0 R", b"/Root 1 0 R/ID[<00><00>]/Encrypt<</Filter/Standard/V 2/R 3/Length 128/P -4/O<" + b"11" * 32 + b">/U<" + b"22" * 32 + b">>>")
    assert "密码" in ask(desktop, ".pdf", locked)["refused"]
    assert "损坏" in ask(desktop, ".pdf", b"%PDF-1.4 no")["refused"]
    assert "损坏" in ask(desktop, ".docx", b"PK\x03\x04")["refused"]


@pytest.mark.parametrize("head", [{"kind": ".exe", "from": [1, 0]}, {"kind": ".pdf", "from": [0, 0]}, {"kind": ".pdf"}, []])
def test_only_known_requests_of_main_are_served(desktop, head, monkeypatch):  # noqa: F811
    monkeypatch.setattr(intake, "run_isolated", lambda *_: pytest.fail("not reached"))
    assert desktop.post(PATH, content=json.dumps(head).encode() + b"\nx").status_code == 400
    assert desktop.post(PATH, content=b"x", headers={"x-ft-canvas-owner": "page"}).status_code == 403
    assert desktop.post(PATH, content=b"x", headers={"sec-fetch-site": "same-origin"}).status_code == 403


def test_a_damaged_page_is_named_and_the_others_are_read():
    data = pdf(["one"], ["two"], ["three"])
    at = data.index(b"<</Type/Page/", data.index(b"(two)"))
    end = data.index(b"\nendobj", at)
    found = reading.read("a.pdf", data[:at] + b"<</Type/Pag".ljust(end - at) + data[end:], [1, 0])
    assert [text for _, text in found["items"]] == ["one", "three"]
    assert found["unread"] == ["第 2 页打不开，可能已损坏"]


def test_a_note_on_a_long_page_keeps_its_name():
    note = b"/Annots[<</Type/Annot/Subtype/Text/Rect[10 10 30 30]/Contents(DRAFT 1.00)>>]/MediaBox"
    data = pdf([f"row {n} " + "x" * 60 for n in range(75)]).replace(b"/MediaBox", note)
    start, words = [1, 0], ""
    while start:
        found = reading.read("a.pdf", data, start)
        words += "".join(text for _, text in found["items"])
        start = found["next"]
    assert "批注 1（批注）】DRAFT 1.00" in words
