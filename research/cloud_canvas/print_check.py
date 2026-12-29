"""Check an offline appendix with real Chromium print layout. Synthetic ring only."""

import json
import math
from pathlib import Path
import re
import tempfile

import pypdfium2 as pdfium

from interaction_lab import report


def compact(value):
    return ''.join(str(value).split())


def ring_truth(n, index):
    return ('EUR', '9999999999999999.99') if index % n == 1 else ('CNY', '10.01')


def money(n, index, direction=''):
    unit, amount = ring_truth(n, index)
    return f'{direction}交易额{unit}{amount}·资金金额{unit}未知·资金范围{unit}0.00至{amount}'


def expected(file, n):
    data = json.JSONDecoder().raw_decode(file.read_text().split('var DATA = ', 1)[1])[0]
    refs = {node['id']: f'N{i:05d}' for i, node in enumerate(data['nodes'], 1)}
    assert len(refs) == n and len(data['edges']) == n
    labels = {node['id']: compact(node['label']) for node in data['nodes']}
    result = {}
    for key, tag in refs.items():
        i = int(key[1:])
        assert labels[key] == '(未知)' + key, (key, labels[key])
        result[tag] = f'[{tag}]' + labels[key] + money(n, i - 1, '转入') + money(n, i, '转出')
    seen = set()
    for k, edge in enumerate(data['edges'], 1):
        tag = f'E{k:05d}'
        a, b = edge['source'], edge['target']
        i = int(a[1:])
        assert b == 'A' + str((i + 1) % n) and a not in seen
        seen.add(a)
        head = f'[{tag}]' + refs[a] + '→' + refs[b] + labels[a] + '→' + labels[b]
        caption = 'EUR9,999,999,999,999,999.991笔' if i == 1 else '¥10.011笔'
        assert compact(edge['label']) == caption
        result[tag] = head + caption + money(n, i) + '流水编号' + str(i + 1)
    assert len(seen) == n
    return result


def check_pdf(path, want, capture, scope):
    seen = {}
    minimum = float('inf')
    boxes = 0
    with pdfium.PdfDocument(str(path)) as pdf:
        pages = len(pdf)
        for index in range(pages):
            sheet = pdf[index]
            w, h = sheet.get_size()
            assert abs(w - 595) < 3 and abs(h - 842) < 3, (index, w, h)
            if capture and index in {0, pages // 2, pages - 1}:
                bitmap = sheet.render(scale=1.25)
                image = bitmap.to_pil()
                image.save(path.with_name(f'page-{index + 1}.png'))
                image.close()
                bitmap.close()
            text = sheet.get_textpage()
            raw = compact(text.get_text_range())
            footer = 'FundsTrace·资金图谱清单'
            # Chromium serializes CSS margin boxes before page content.
            # The original graph's fixed wordmark is last on every page.
            prefix = footer + f'{index + 1}/{pages}'
            assert raw.startswith(prefix) and raw.endswith('FundsTrace'), (index, raw[:129], raw[-96:])
            content = raw.removeprefix(prefix).removesuffix('FundsTrace')
            if not index:
                assert '资金图谱清单' in content and '分析修订' in content and compact(scope) in content, (
                    content[:300]
                )
            marks = list(re.finditer(r'\[([NE]\d{5,})\]', content))
            assert marks, (index, raw[:160])
            for i, part in enumerate(marks):
                code = part[1]
                assert code in want and code not in seen, (index, code)
                row = content[part.start() : marks[i + 1].start() if i + 1 < len(marks) else None]
                assert row == want[code], (index, code, row, want[code])
                seen[code] = index
            for obj in sheet.get_objects(filter=[pdfium.raw.FPDF_PAGEOBJ_TEXT]):
                left, bottom, right, top = obj.get_bounds()
                assert min(left, bottom) >= 0 and right <= w and top <= h, (index, left, bottom, right, top)
                boxes += 1
                matrix = obj.get_matrix()
                size = obj.get_font_size() * math.hypot(matrix.c, matrix.d)
                if size > 0:
                    minimum = min(minimum, size)
            text.close()
            sheet.close()
    assert list(seen) == list(want) and boxes >= len(want)
    assert 9.5 <= minimum < 20, minimum
    report(pages=pages, records=len(seen), textBoxes=boxes, minimumPt=minimum, pdfBytes=path.stat().st_size)


def appendix(page, file, n, shots):
    truth = expected(file, n)
    scope = page.locator('#viewScope').text_content()
    panel = page.locator('#graphReader')
    panel.locator('input').fill('#2')
    camera = page.evaluate("Array.from(__g.get('group').getMatrix())")
    opener = panel.get_by_role('button', name='打印清单')
    sheet = page.locator('#readerPrint')
    opener.click()
    sheet.locator('nav button').first.press('Escape')
    assert sheet.count() == 0
    assert page.evaluate('!document.body.classList.contains("printingIndex")')
    opener.click()
    if len(truth) > 250:
        last = (2 * n - 1) // 250
        page.wait_for_function('document.querySelector("#readerPrint")?.dataset.ready==="0"')
        assert sheet.locator('article').count() == 250
        select = sheet.locator('select')
        select.select_option('all')
        select.select_option(str(last))
        page.wait_for_function(
            'part=>document.querySelector("#readerPrint")?.dataset.ready===part', arg=str(last)
        )
        keys = sheet.locator('article').evaluate_all('cards=>cards.map(row=>row.dataset.entry)')
        assert keys == list(truth)[last * 250 :]
        select.select_option('all')
    page.wait_for_function('document.querySelector("#readerPrint")?.dataset.ready==="all"')
    assert sheet.locator('article').count() == 2 * n
    assert sheet.locator('button[data-send]').is_enabled()
    report(printedList=len(truth), cancel=True)
    # Exercise the UI handoff without involving any printer. Then ask the
    # headless browser to render the same CSS to a private temporary PDF.
    page.evaluate("""()=>{
      window.nativePrint=window.print;window.printCount=0;
      window.print=()=>{window.printCount++;};
    }""")
    sheet.locator('button[data-send]').click()
    assert page.evaluate('window.printCount') == 1
    page.evaluate('()=>{window.print=window.nativePrint;}')
    with tempfile.TemporaryDirectory(prefix='canvas-report-') as temp:
        out = (shots or Path(temp)) / 'appendix.pdf'
        if shots:
            page.screenshot(path=shots / 'preview.png')
        page.pdf(path=out, prefer_css_page_size=True, print_background=True, display_header_footer=False)
        sheet.locator('nav button').first.click()
        assert sheet.count() == 0
        assert opener.evaluate('el=>document.activeElement===el')
        after = page.evaluate("Array.from(__g.get('group').getMatrix())")
        assert camera == after, (camera, after)
        check_pdf(out, truth, bool(shots), scope)
