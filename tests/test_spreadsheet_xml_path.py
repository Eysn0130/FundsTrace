"""The product reads and writes spreadsheets on openpyxl's standard-library XML path, lxml installed or not.

The knowledge base's python-docx brings lxml, and openpyxl switches to lxml whenever it can import it: cells
are then written differently (a formula's empty cached result, for one). Import readings and exported tables
are money data, so the application turns that switch off before anything imports openpyxl. Synthetic data only.
"""
import importlib.util
import json
import os
from pathlib import Path
import subprocess
import sys

import pytest

ROOT = Path(__file__).resolve().parents[1]

# Run in a fresh interpreter: once with lxml importable (as installed now), once with lxml hidden (main before the
# knowledge base). Each prints what the product reads from the same workbooks and what it writes for one table.
_PROBE = r'''
import base64, datetime as dt, decimal, hashlib, io, json, os, sys, tempfile, zipfile
from pathlib import Path
if sys.argv[1] == "hidden":
    class _Hide:
        def find_spec(self, name, path=None, target=None):
            if name == "lxml" or name.startswith("lxml."):
                raise ImportError("lxml hidden")
    sys.meta_path.insert(0, _Hide())
sandbox = tempfile.mkdtemp(prefix="funds-trace-xml-path-")
os.environ["FUND_DATA_DIR"] = str(Path(sandbox) / "data")
os.environ["MPLCONFIGDIR"] = str(Path(sandbox) / "matplotlib")
from app import table_import
import openpyxl.xml
import pandas as pd
from openpyxl import Workbook

def book(build):
    workbook = Workbook()
    build(workbook.active)
    stream = io.BytesIO()
    workbook.save(stream)
    return stream.getvalue()

def ledger(sheet):
    sheet.append(["流水号", "交易时间", "付款账号", "收款账号", "交易金额", "余额", "摘要"])
    sheet.append(["SYN-1", dt.datetime(2024, 1, 5, 9, 0, 0), "SYN-A", "SYN-B", 120.5, "=E2+1000", "=\"合成\"&\"摘要\""])
    sheet.append(["SYN-2", "2024-01-05 10:00:00", "0012345678901234567", "SYN-C", decimal.Decimal("0.10"), None, "=1/0"])
    sheet.append(["SYN-3", dt.date(2024, 1, 6), "SYN-D", "SYN-E", "=2.5*2", True, "'=不是公式"])
    sheet["B2"].number_format = "yyyy-mm-dd hh:mm:ss"
    sheet["E2"].number_format = "#,##0.00"

def wide(sheet):
    for row in range(1, 6):
        sheet.append([f"SYN-{row}-{column}" if column % 3 else row * column / 7 for column in range(1, 45)])

def plain(value):
    if isinstance(value, (list, tuple)):
        return [plain(item) for item in value]
    if isinstance(value, dict):
        return {str(key): plain(item) for key, item in sorted(value.items(), key=lambda pair: str(pair[0]))}
    if isinstance(value, (set, frozenset)):
        return sorted(plain(item) for item in value)
    if value is None or isinstance(value, (str, int, float, bool)):
        return value
    if isinstance(value, (dt.date, dt.time, decimal.Decimal)):
        return type(value).__name__ + ":" + str(value)
    return type(value).__name__ + ":" + json.dumps(plain(vars(value)) if hasattr(value, "__dict__") else str(value),
                                                    ensure_ascii=False, sort_keys=True)

source = json.loads(sys.stdin.read())
read = {name: plain(table_import._excel(base64.b64decode(blob), ".xlsx")) for name, blob in source.items()}
written = {name: base64.b64encode(book(build)).decode() for name, build in (("ledger", ledger), ("wide", wide))}
frame = pd.DataFrame({"流水ID": ["1", "2"], "交易金额": ["120.50", None], "摘要": ["=SUM(A1)", "合成"]})
stream = io.BytesIO()
with pd.ExcelWriter(stream, engine="openpyxl") as writer:
    frame.to_excel(writer, index=False, sheet_name="追踪流水")
exported = {}
with zipfile.ZipFile(io.BytesIO(stream.getvalue())) as archive:
    for member in archive.infolist():
        # Only the creation and modification times differ between two runs.
        if member.filename != "docProps/core.xml":
            exported[member.filename] = hashlib.sha256(archive.read(member)).hexdigest()
from openpyxl.cell import _writer
print(json.dumps({"lxml": openpyxl.xml.LXML, "etree_writer": _writer.write_cell is _writer.etree_write_cell,
                  "read": read, "written": written, "exported": exported}, ensure_ascii=False))
'''


def _run(mode, source):
    env = {key: value for key, value in os.environ.items() if key != "OPENPYXL_LXML"}
    result = subprocess.run([sys.executable, "-c", _PROBE, mode], input=json.dumps(source), cwd=ROOT, env=env,
                            capture_output=True, text=True, timeout=300, check=False)
    assert result.returncode == 0, result.stderr[-2000:]
    return json.loads(result.stdout)


def test_the_application_keeps_openpyxl_off_lxml():
    import app  # noqa: F401  (conftest imported it already; the switch is set at package import)
    import openpyxl.xml
    from openpyxl.cell import _writer

    assert os.environ["OPENPYXL_LXML"] == "False"
    assert openpyxl.xml.LXML is False
    assert _writer.write_cell is _writer.etree_write_cell


@pytest.mark.skipif(importlib.util.find_spec("lxml") is None, reason="lxml is not installed here")
def test_reading_and_writing_are_the_same_as_without_lxml():
    # Workbooks written by the environment without lxml: what main's fixtures and exports produce.
    hidden = _run("hidden", {})
    source = hidden["written"]
    hidden = _run("hidden", source)
    installed = _run("installed", source)
    assert hidden["lxml"] is False and installed["lxml"] is False
    assert hidden["etree_writer"] and installed["etree_writer"]
    # The same cells read from the same workbooks, the same workbooks written, the same table exported.
    assert installed["read"] == hidden["read"]
    assert installed["written"].keys() == hidden["written"].keys()
    for name in hidden["written"]:
        assert _members(installed["written"][name]) == _members(hidden["written"][name]), name
    assert installed["exported"] == hidden["exported"]


def _members(blob):
    import base64
    import hashlib
    import io
    import zipfile

    with zipfile.ZipFile(io.BytesIO(base64.b64decode(blob))) as archive:
        return {member.filename: hashlib.sha256(archive.read(member)).hexdigest()
                for member in archive.infolist() if member.filename != "docProps/core.xml"}
