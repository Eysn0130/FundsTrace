"""Exercise real G6 input, retained history, snapshot restore and downloads."""

import argparse
import base64
import io
import json
import math
import os
from pathlib import Path
import tempfile
import time
import zipfile

from PIL import Image
from playwright.sync_api import sync_playwright

from lab import HERE, Peak, serve, stop_service


def report(**data):
    print(json.dumps(data, ensure_ascii=False), flush=True)


def idle(page):
    page.wait_for_function("""!state.graphLoading && !layoutJob && !FundsCanvasEditor.history.status().busy
      && !state.graphSelection?.status?.().dragging && state.graphView.viewportFrame==null""")
    page.evaluate("()=>new Promise(r=>requestAnimationFrame(()=>requestAnimationFrame(()=>r(true))))")


def open_page(browser, url, args, errors, initial=True):
    page = browser.new_page(viewport={'width': 1600, 'height': 1000}, accept_downloads=True)
    page.set_default_timeout(90000)
    page.on('pageerror', lambda error: errors.append(str(error)))
    start = time.monotonic()
    page.add_init_script(path=HERE / 'probe.js')
    page.goto(url)
    page.wait_for_function(f"state.lastGraph?.nodes.length==={args.n} && !state.firstScreen && !layoutJob")
    if not args.base:
        page.wait_for_function("document.documentElement.dataset.canvasLab==='ready'")
    if getattr(args, 'all_tools', False):
        assert page.evaluate("auditWorkbenchTools()")
    if not initial:
        page.wait_for_timeout(450)
    idle(page)
    page.add_script_tag(path=HERE / 'gesture.js')
    page.add_script_tag(path=HERE / 'check.js')
    if initial:
        page.evaluate('dense=>gestures.layout(dense)', args.n < 1000)
        idle(page)
    if args.base:
        page.evaluate('()=>{lab.reference=FundsGraphView.createIndex;}')
    else:
        assert page.evaluate("!!lab.reference && !!canvasDelta && !!canvasExact && !!canvasCamera")
    report(
        startupMs=(time.monotonic() - start) * 1000,
        initial=initial,
        viewport=page.evaluate('gestures.verifyViewport()'),
        clarity=page.evaluate('clarity()'),
    )
    return page


def coords(page, account):
    point = page.evaluate('id=>gestures.point(id)', account)
    return point['x'], point['y']


def drag(page, start, dx, dy, steps=6):
    x, y = start
    page.mouse.move(x, y)
    page.mouse.down()
    page.mouse.move(x + dx, y + dy, steps=steps)
    page.mouse.up()


def interaction(page, account):
    assert page.evaluate('id=>gestures.pickNode(id)', account)
    page.evaluate('gestures.start()')
    page.mouse.click(*coords(page, account))
    idle(page)
    assert account in page.evaluate('[...state.graphSelection.ids]')

    def position():
        return page.evaluate('id=>gestures.position(id)', account)

    before = position()
    drag(page, coords(page, account), 32, -23)
    idle(page)
    after = position()
    assert math.dist(before, after) > 15, [before, after]
    report(selectDrag=page.evaluate('gestures.finish()'), move=[before, after])
    for action, expected in [('undo', before), ('redo', after)]:
        assert page.evaluate('FundsCanvasEditor.history.' + action + '()'), action
        idle(page)
        assert math.dist(position(), expected) < 0.5, [action, position(), expected]
    assert page.evaluate('id=>gestures.pickNode(id)', account)
    start = page.evaluate('gestures.matrix()')
    page.evaluate('gestures.start()')
    page.keyboard.down('Space')
    drag(page, (900, 530), -70, 35)
    page.keyboard.up('Space')
    idle(page)
    pan = page.evaluate('gestures.matrix()')
    assert math.dist(start[6:8], pan[6:8]) > 40, (start, pan)
    page.mouse.wheel(0, -120)
    page.wait_for_function('z=>Math.abs(state.graph.getZoom()-z)>.001', arg=pan[0])
    page.wait_for_timeout(300)
    idle(page)
    report(
        panZoom=page.evaluate('gestures.finish()'),
        view=page.evaluate('gestures.matrix()'),
        viewport=page.evaluate('gestures.verifyViewport()'),
    )


def membership(page, n):
    captured = page.evaluate('gestures.inspect()')
    for action, add in [
        ('membership.set([' + str(n + 1) + '],true)', True),
        ('history.undo()', False),
        ('history.redo()', True),
        ('membership.set([' + str(n + 1) + '],false)', False),
    ]:
        result = page.evaluate('FundsCanvasEditor.' + action)
        assert result is True or (isinstance(result, dict) and result.get('ok')), result
        idle(page)
        now = page.evaluate('gestures.inspect()')
        assert now['tracked'] == n + int(add)
        assert math.dist(captured['matrix'], now['matrix']) < 0.01, (captured, now)
        for key in ('labels', 'bends', 'nodes', 'edges'):
            assert captured[key] == now[key], (key, captured[key], now[key])
        page.evaluate('([n,a])=>auditCanvas(n,a)', [n, add])
    report(camera=True, membershipHistory=True, manual=True)


def check_book(path, n):
    from openpyxl import load_workbook

    with zipfile.ZipFile(path) as archive:
        assert archive.testzip() is None
    with path.open('rb') as data:
        book = load_workbook(data, read_only=True, data_only=True)
        try:
            for sheet, identifier, money, trade in [
                ('追踪流水', '流水ID', '交易金额', '交易流水号'),
                ('原始账簿观察', '原流水ID', '观察金额', '原流水号'),
            ]:
                entries = book[sheet].iter_rows(values_only=True)
                header = next(entries)
                seen = set()
                for values in entries:
                    row = dict(zip(header, values))
                    key = row[identifier]
                    assert isinstance(key, str) and key.isdecimal() and key not in seen, (sheet, key)
                    seen.add(key)
                    i = int(key)
                    assert row[trade] == 'LAB-' + key
                    assert row[money] == ('9999999999999999.99' if i == 2 else '10.01')
                    assert row['币种'] == ('EUR' if i == 2 else 'CNY')
                    assert row['付款账号'] == 'A' + str(i - 1) and row['收款账号'] == 'A' + str(i % n), (
                        sheet,
                        key,
                        row,
                    )
                    if sheet == '追踪流水':
                        assert row['摘要'] == 'synthetic-' + key
                    else:
                        assert row['本方原余额'] is None
                assert seen == {str(i + 1) for i in range(n)}
        finally:
            book.close()


def check_html(path, n):
    payload = json.JSONDecoder().raw_decode(path.read_text().split('var DATA = ', 1)[1])[0]
    assert len(payload['nodes']) == n and len(payload['edges']) == n
    assert {node['id'] for node in payload['nodes']} == {'A' + str(i) for i in range(n)}
    seen = set()
    for edge in payload['edges']:
        i = int(edge['source'][1:])
        assert edge['source'] == 'A' + str(i) and edge['target'] == 'A' + str((i + 1) % n)
        assert i not in seen and 0 <= i < n
        seen.add(i)
        row = edge['data']
        assert list(map(str, row['ids'])) == [str(i + 1)] and row['cnt'] == 1
        currency, amount = ('EUR', '9999999999999999.99') if i == 1 else ('CNY', '10.01')
        assert row['amount_totals'] == [dict(currency=currency, amount=amount)]
        assert row['funds']['totals'] == [dict(currency=currency, lower='0.00', upper=amount, amount=None)]
        assert edge['label'] and edge['labelVisible']
        if i == 4:
            point = {'x': -10, 'y': 115} if n < 1000 else {'x': 575, 'y': -240}
            assert edge['controlPoints'] == [point] and edge['labelRatio'] == 0.37, edge
        if i == 2:
            assert edge['labelRatio'] == 0.5


def verify_pixels(file, format_name, body, n, binding):
    case, canvas, revision, digest = binding
    assert body['case_id'] == case and body['canvas_id'] == canvas
    assert body['expected_revision'] == revision and body['membership_digest'] == digest
    assert len(body['flow_ids']) == n
    assert set(body['flow_ids']) == {str(i + 1) for i in range(n)}
    prefix = 'data:image/png;base64,'
    assert body['image'].startswith(prefix)
    png = base64.b64decode(body['image'][len(prefix) :], validate=True)
    with Image.open(io.BytesIO(png)) as original:
        assert original.width > 1000 and original.height > 700
        assert any(a != b for a, b in original.getextrema())
        if format_name == 'png':
            with Image.open(file) as image:
                assert image.size == original.size and image.mode == original.mode
                assert image.tobytes() == original.tobytes()
                description = image.info.get('Description', '')
            with Image.open(file) as image:
                image.verify()
        else:
            import pypdfium2 as pdfium

            with pdfium.PdfDocument(str(file)) as pdf:
                assert len(pdf) == 1
                description = pdf.get_metadata_value('Subject')
                sheet = pdf[0]
                objects = list(sheet.get_objects(filter=[pdfium.raw.FPDF_PAGEOBJ_IMAGE]))
                assert len(objects) == 1
                bitmap = objects[0].get_bitmap()
                image = bitmap.to_pil()
                assert image.size == original.size, (image.size, original.size)
                if 'A' in original.getbands():
                    assert original.getchannel('A').getextrema() == (255, 255)
                assert image.convert('RGB').tobytes() == original.convert('RGB').tobytes()
                # The PIL view can borrow the native PDFium bitmap. Let the
                # view go first and let the wrapper release its own storage.
                image.close()
                del image, bitmap
                sheet.close()
        assert body['description'] in description
        return [original.width, original.height]


def verify_offline(browser, file, n):
    # No origin, filesystem URL or external fetch. The export is self-contained.
    context = browser.new_context(viewport={'width': 1600, 'height': 1000}, offline=True)
    try:
        errors = []
        page = context.new_page()
        page.on('pageerror', lambda error: errors.append(str(error)))
        page.on(
            'request',
            lambda req: errors.append(req.url[:120]) if req.url.startswith(('http:', 'https:')) else None,
        )
        start = time.monotonic()
        page.set_content(file.read_text(), wait_until='load', timeout=240000)
        page.wait_for_function('!!window.__g', timeout=120000)
        page.wait_for_timeout(400)
        opened = (time.monotonic() - start) * 1000
        metrics = page.evaluate((HERE / 'offline.js').read_text(), n)
        report(offline=metrics, openedMs=opened)
        assert not errors, errors
        assert metrics['hidden'] == 0 and metrics['nodes'] == metrics['edges'] == n
    finally:
        context.close()


def export_files(page, n, offline):
    page.add_script_tag(path=HERE / 'export_check.js')
    for format_name in ['html', 'png', 'pdf', 'xlsx']:
        start = page.evaluate('gestures.inspect()')
        binding = page.evaluate("""[state.caseId,state.canvasId||0,state.lastGraph.analysis_revision,
                                  state.lastGraph.membership_digest]""")
        paint = format_name in ('png', 'pdf')
        audit = {}
        requests = []

        def observe(req):
            if req.url.endswith('/api/export/graph.' + format_name) and req.method == 'POST':
                requests.append(req)

        if paint:
            page.on('request', observe)
            page.evaluate('observePrint()')
        try:
            clock = time.monotonic()
            with page.expect_download(timeout=180000) as download:
                status = page.evaluate(
                    """async fmt=>{
                  await exportWorkspace.submit(fmt);
                  return [exportWorkspace.status().phase,document.querySelector('#exportError').textContent];
                }""",
                    format_name,
                )
                assert status[0] == 'done', status
            file = download.value.path()
            elapsed = 1000 * (time.monotonic() - clock)
            assert file and file.stat().st_size > 1024
        finally:
            if paint:
                page.remove_listener('request', observe)
                printouts = page.evaluate('finishPrint()')
        if format_name == 'html':
            check_html(file, n)
            if offline:
                verify_offline(page.context.browser, file, n)
        if paint:
            assert len(requests) == len(printouts) == 1, (len(requests), printouts)
            info = printouts[0]
            report(printScene=format_name, metrics=info)
            dimensions = verify_pixels(file, format_name, requests[0].post_data_json, n, binding)
            assert dimensions == [info['w'], info['h']], (dimensions, info)
            assert info['nodes'] + info['edges'] + info['hidden'] == 2 * n
            audit = dict(lossless=True, allFlowIds=n)
        if format_name == 'xlsx':
            check_book(file, n)
        idle(page)
        restored = page.evaluate('gestures.inspect()')
        for k in ('labels', 'bends', 'tracked', 'nodes', 'edges', 'matrix'):
            assert restored[k] == start[k], (format_name, k)
        report(export=format_name, bytes=file.stat().st_size, observedMs=elapsed, **audit)


def restore(page, browser, url, args, errors):
    snapshot = page.evaluate("""async ()=>{
      const snap=await __collectSnapshot({scope:'all',embedPhotos:false});
      const result=await api('/api/canvases/clone',{method:'POST',...jsonOpts({
        case_id:state.caseId,from_canvas:state.canvasId||0,name:'Synthetic restore',snapshot:snap})});
      return {camera:snap.display.canvasLabCamera,expect:gestures.matrix(),clarity:clarity(),canvas:result.canvas_id,positions:snap.nodes.map(n=>[n.id,n.x,n.y]),copied:result.copied};
    }""")
    assert snapshot['copied'] == args.n
    page.close()
    fresh = open_page(
        browser, url.rstrip('/') + '/?canvas_id=' + str(snapshot['canvas']), args, errors, False
    )
    assert fresh.evaluate('state.canvasId') == snapshot['canvas']
    expected_bend = {'x': -10, 'y': 115} if args.n < 1000 else {'x': 575, 'y': -240}
    fresh.evaluate('bend=>gestures.verifyPlacement([],bend)', expected_bend)
    fresh.evaluate('n=>auditCanvas(n,false)', args.n)
    positions = fresh.evaluate(
        'Object.fromEntries(state.graph.getNodes().map(v=>{const m=v.getModel();return [m.id,[m.x,m.y]]}))'
    )
    for account, x, y in snapshot['positions']:
        assert math.dist(positions[account], [x, y]) < 0.01, account
    actual = fresh.evaluate('gestures.matrix()')
    clarity = fresh.evaluate('clarity()')
    retained = math.dist(actual, snapshot['expect']) < 0.01
    report(
        coldPositions=len(positions),
        coldFacts=True,
        coldCamera=retained,
        expected=snapshot['expect'],
        actual=actual,
        savedClarity=snapshot['clarity'],
        coldClarity=clarity,
    )
    if not args.base:
        assert snapshot.get('camera') and retained, fresh.evaluate('canvasCamera')
        assert clarity['small'] == 0 and clarity == snapshot['clarity']
        assert fresh.evaluate("""async ()=>{
          const snap=await __collectSnapshot({scope:'all',embedPhotos:false});
          const context=caseContext(), valid=canvasCamera.valid;
          if (!valid(snap,context) || valid(snap,{...context,canvasGeneration:context.canvasGeneration-1}) ||
              valid(snap,{...context,generation:context.generation-1})) return false;
          return [s=>s.display.canvasLabCamera.width++,
            s=>s.display.canvasLabCamera.digest='wrong',s=>s.display.canvasLabCamera.resolution='old',
            s=>s.view.analysis_revision='old',s=>s.case_id++,s=>s.view.scope='visible',
            s=>s.display.canvasLabCamera.matrix[3]=1,s=>s.display.canvasLabCamera.matrix[0]=NaN,
            s=>s.nodes[0].id=s.nodes[1].id,s=>s.nodes[0].x=Infinity,
            s=>s.edges[0].source='missing',s=>s.edges[0].data.ids[0]='0',
            s=>s.edges[0]=s.edges[1],s=>s.edges[0].data.ids=[],
            s=>s.display.canvasLabCamera.matrix[6]=1e10].every(change=>{
              const copy=structuredClone(snap);change(copy);return !valid(copy,context);
            });
        }""")

    return fresh


def endurance(page, cycles, account):
    session = page.context.new_cdp_session(page)
    session.send('Performance.enable')
    samples = []

    def sample(i, collect=False):
        idle(page)
        if collect:
            session.send('HeapProfiler.collectGarbage')
        metrics = {v['name']: v['value'] for v in session.send('Performance.getMetrics')['metrics']}
        history = page.evaluate('FundsCanvasEditor.history.status()')
        assert history['count'] <= 40 and history['bytes'] <= 8 * 1024**2
        samples.append(
            dict(
                i=i,
                gc=collect,
                entries=history['count'],
                heap=metrics['JSHeapUsedSize'],
                dom=metrics['Nodes'],
                listeners=metrics['JSEventListeners'],
                history=history['bytes'],
                wasm=page.evaluate('window.canvasDelta?.wasmBytes||0'),
            )
        )

    sample(0, True)
    page.evaluate('gestures.start()')
    with Peak() as peak:

        def pose():
            return page.evaluate(
                'id=>[...gestures.position(id),...gestures.matrix().slice(6,8),state.graphSelection.ids.has(id)]',
                account,
            )

        prev = pose()
        for i in range(cycles):
            sign = 1 if i % 2 == 0 else -1
            page.keyboard.down('Space')
            drag(page, (870, 536), sign * 18, -sign * 12, 3)
            page.keyboard.up('Space')
            page.mouse.click(*coords(page, account))
            drag(page, coords(page, account), sign * 12, sign * 8, 3)
            idle(page)
            actual = pose()
            assert actual[-1] and math.dist(prev[:2], actual[:2]) > 5, (i, prev, actual)
            assert math.dist(prev[2:4], actual[2:4]) > 5, (i, prev, actual)
            prev = actual
            if (i + 1) % 20 == 0 or i + 1 == cycles:
                sample(i + 1)
        stats = page.evaluate('gestures.finish()')
        sample(cycles, True)
    report(endurance=stats, samples=samples, **peak.results())
    assert page.evaluate('id=>gestures.pickNode(id)', account)


def run(args):
    if args.base and args.all_tools:
        raise ValueError('Use --all-tools only on the candidate')
    if not args.base:
        from app import main
        from workbench import mount

        mount(main.app, reuse=args.reuse, all_tools=args.all_tools)
    server, thread, url, _ = serve(args.n, args.wasm, True)
    if not args.base:
        url += '/lab/'
    try:
        with sync_playwright() as pw:
            browser = pw.chromium.launch(executable_path=args.browser, args=['--enable-precise-memory-info'])
            errors = []
            page = open_page(browser, url, args, errors)
            small = args.n < 1000
            if small and not args.base:
                before = page.evaluate('clarity()')
                ink = page.evaluate('gestures.clearance()')
                original = page.evaluate('gestures.inspect().labels')
                result = page.evaluate('arrangeCanvasLabels()')
                idle(page)
                after = page.evaluate('clarity(true)')
                final = page.evaluate('gestures.clearance()')
                report(
                    before=before,
                    placement=result,
                    after=after,
                    beforeStrokes=ink['hits'],
                    afterStrokes=final['hits'],
                    overlaps=final['overlaps'],
                )
                assert ink['texts'] == final['texts']
                assert set(final['hits']).issubset(ink['hits'])
                assert result['moved'] and after['collisions'] < before['collisions']
                assert all(after[k] >= before[k] for k in ('nodes', 'edges'))
                page.evaluate('keys=>gestures.verifyPlacement(keys)', result['moved'])
                applied = page.evaluate('gestures.inspect().labels')
                for action, want in [('undo', original), ('redo', applied)]:
                    assert page.evaluate('FundsCanvasEditor.history.' + action + '()')
                    idle(page)
                    assert page.evaluate('gestures.inspect().labels') == want
                page.evaluate('keys=>gestures.verifyPlacement(keys)', result['moved'])
            account = 'A0' if small else 'A102'
            interaction(page, account)
            membership(page, args.n)
            if args.cycles:
                endurance(page, args.cycles, account)
            if small or args.exports or args.offline:
                export_files(page, args.n, args.offline)
            if small or args.restore:
                page = restore(page, browser, url, args, errors)
            assert not errors, errors
            browser.close()
    finally:
        stop_service(server, thread)


if __name__ == '__main__':
    cli = argparse.ArgumentParser()
    cli.add_argument('--reuse', action='store_true', help='research incremental label and node refresh')
    cli.add_argument('--wasm', type=Path, required=True)
    cli.add_argument('--n', type=int, default=72)
    cli.add_argument('--exports', action='store_true')
    cli.add_argument('--offline', action='store_true', help='also open the full HTML in an offline context')
    cli.add_argument('--restore', action='store_true')
    cli.add_argument('--cycles', type=int, default=0)
    cli.add_argument(
        '--all-tools', action='store_true', help='Enable reuse, settled hover, curves and the export reader'
    )
    cli.add_argument('--base', action='store_true')
    cli.add_argument('--browser', default='/usr/bin/chromium')
    with tempfile.TemporaryDirectory(prefix='canvas-input-') as folder:
        os.environ['FUND_DATA_DIR'] = folder
        run(cli.parse_args())
