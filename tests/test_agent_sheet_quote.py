"""Selection fidelity and the private desktop adapter, using generated documents."""
import io
import json
import zipfile

from fastapi import FastAPI
from fastapi.testclient import TestClient
import openpyxl
import pytest
import xlwt

from app.agent_sheet_quote import DisplayUnavailable, quote_cells
from desktop_backend import DesktopBoundary


def workbook(kind, *, merge=False):
    formats = [(0.375, '0.0%'), (42, '000000'), (45292, 'yyyy-mm-dd'),
               (987654, '"仅显示标签"'), (987655, ';;;'), (123, '[Red]0.0')]
    stream = io.BytesIO()
    if kind == 'xlsx':
        book = openpyxl.Workbook()
        sheet = book.active
        sheet.title = '显示'
        for col, (number, code) in enumerate(formats, 1):
            cell = sheet.cell(1, col, number)
            cell.number_format = code
        sheet.cell(2, 1, '私有隐藏行')
        sheet.row_dimensions[2].hidden = True
        sheet.cell(3, 2, '仅选范围外')
        if merge:
            sheet.merge_cells('A1:B1')
    else:
        book = xlwt.Workbook()
        sheet = book.add_sheet('显示')
        for col, (number, code) in enumerate(formats):
            if merge and col <= 1:
                continue
            sheet.write(0, col, number, xlwt.easyxf(num_format_str=code))
        if merge:
            sheet.write_merge(0, 0, 0, 1, '跨格')
        sheet.write(1, 0, '私有隐藏行')
        sheet.row(1).hidden = True
        sheet.write(2, 1, '仅选范围外')
    book.save(stream)
    return stream.getvalue()


@pytest.mark.parametrize('kind', ['xlsx', 'xls'])
def test_displayed_values_never_expose_raw_masked_hidden_or_unselected_cells(kind):
    data = workbook(kind)
    assert quote_cells(data, kind, '显示', 'A1:E2').splitlines() == [
        'A1 = 37.5%', 'B1 = 000042', 'C1 = 2024-01-01', 'D1 = 仅显示标签']
    with pytest.raises(DisplayUnavailable):
        quote_cells(data, kind, '显示', 'A1:F1')
    with pytest.raises(DisplayUnavailable):
        quote_cells(workbook(kind, merge=True), kind, '显示', 'A1:B1')


def test_negative_values_which_display_as_zero_match_the_visible_cell():
    from app.agent_sheet_quote import _number_text
    assert _number_text('-0.001','0',False) == '0'
    assert _number_text('-0.001','0.0',False) == '0.0'
    with pytest.raises(DisplayUnavailable):
        _number_text('1', '00.0', False)
    for mask in ('00000', '#,##0', '0%'):
        with pytest.raises(DisplayUnavailable):
            _number_text('-0.001',mask,False)


def test_delimited_quoted_multiline_and_selection_limits():
    data = '姓名,值\r\n"带,逗号","首行\n下一行"\r\n另名,00042'.encode('utf-16')
    assert quote_cells(data, 'csv', 'CSV', 'B:B') == 'B1 = 值\nB2 = 首行\n下一行\nB3 = 00042'
    assert quote_cells(data, 'csv', 'CSV', '3:3') == 'A3 = 另名\nB3 = 00042'
    with pytest.raises(OverflowError):
        quote_cells(b'a'*4000, 'csv','CSV','A1')
    with pytest.raises(ValueError):
        quote_cells(data, 'csv','CSV','A0:B1')
    with pytest.raises(ValueError):
        quote_cells(data, 'csv','other','A2')
    bomb = io.BytesIO()
    with zipfile.ZipFile(bomb, 'w', zipfile.ZIP_DEFLATED) as archive:
        archive.writestr('large', b'0' * (25*1024*1024))
    with pytest.raises(ValueError):
        quote_cells(bomb.getvalue(), 'xlsx', '显示', 'A1')


@pytest.mark.parametrize('kind,separator', [('csv', ','), ('tsv', '\t')])
def test_grid_quotes_require_consistent_record_endings(kind, separator):
    # The preview uses a single record delimiter. A universal-newline parser
    # would read 乙 on line three where the visible preview shows 丙.
    grid = '编号,金额\r\n甲,100\n乙,200\r\n丙,300'.replace(',', separator)
    with pytest.raises(DisplayUnavailable):
        quote_cells(grid.encode(), kind, kind.upper(), 'A3:B3')
    for ending in ('\r', '\n', '\r\n'):
        sample = ending.join(['名称,内容', '甲,"首\n行"', '乙,00042']).replace(',', separator)
        assert quote_cells(sample.encode(), kind, kind.upper(), 'A3:B3') == 'A3 = 乙\nB3 = 00042'


def test_desktop_parser_rejects_direct_browser_and_unauthenticated_inputs():
    token = 'e'*64
    private = {'X-FundsTrace-Desktop': token, 'X-FT-Sheet-Parser': '1'}
    body = json.dumps({'kind':'csv','sheet':'CSV','address':'A1'}).encode()+b'\nvisible,not-selected'
    with TestClient(DesktopBoundary(FastAPI(), token, 14321), base_url='http://127.0.0.1:14321') as client:
        def query(headers, payload=body):
            return client.post('/__desktop/sheet-quote', headers=headers, content=payload)
        assert query({'X-FT-Sheet-Parser':'1'}).status_code == 403
        assert query({'X-FundsTrace-Desktop':token}).status_code == 403
        assert query({**private, 'Sec-Fetch-Site':'same-origin'}).status_code == 403
        assert query(private).json() == {'text':'A1 = visible'}
        assert query(private, b'invalid').status_code == 422
        assert query(private, b'x'*(8*1024*1024+1025)).status_code == 413
