"""Exercise the optional lookup in the downloaded file, with the network disabled."""

import argparse
import json
import os
from pathlib import Path
import tempfile
import time
from statistics import median

from playwright.sync_api import sync_playwright

from interaction_lab import check_html, idle, open_page, report
from lab import HERE, Peak, serve, stop_service
from summarize import p95
from workbench import mount


class OriginCopy:
    """Keep the server's actual bytes before Chromium's text decoding."""

    def __init__(self, app, body):
        self.app = app
        self.body = body

    async def __call__(self, scope, receive, send):
        if scope.get('path') != '/api/export/graph.html':
            return await self.app(scope, receive, send)
        self.body.clear()

        async def capture(message):
            if message['type'] == 'http.response.body':
                self.body.extend(message.get('body', b''))
            await send(message)

        return await self.app(scope, receive, capture)


def download(page, enabled, origin):
    if not page.evaluate('exportWorkspace.status().dialogOpen'):
        page.evaluate('exportWorkspace.open()')
    page.locator('#exportActions label:has(input[value=html])').click()
    option = page.locator('#labReaderChoice')
    option.set_checked(enabled)
    assert option.is_visible()
    with page.expect_response('**/api/export/graph.html') as response:
        with page.expect_download(timeout=180000) as dl:
            page.locator('#btnExportSubmit').click()
    file = dl.value.path()
    original = bytes(origin)
    assert original.startswith(b'<!doctype html>')
    if len(original) < 5_000_000:
        cdp = response.value.body()
        if cdp != original:
            report(
                origin=len(original),
                cdp=len(cdp),
                cdpFirstDifference=next((i for i, (x, y) in enumerate(zip(cdp, original)) if x != y), None),
            )
    assert file and response.value.status == 200
    raw = file.read_bytes()
    if enabled:
        start = raw.index(b'<script id="canvasReader">')
        assert raw[:start] + b'</body></html>' == original
        assert raw.endswith(b'</script></body></html>')
    else:
        assert raw == original, (len(raw), len(original), raw[:24], original[:24])
    return file


def stale(page, downloads):
    # Age just the outgoing analysis revision. Exercise the server rejection
    # as well as retirement after the body starts in a separate valid request.
    def reject(route):
        body = route.request.post_data_json
        key = body['view']['analysis_revision']
        body['view']['analysis_revision'] = ('a' if not key.startswith('a') else 'b') + key[1:]
        route.continue_(post_data=json.dumps(body))

    page.route('**/api/export/graph.html', reject, times=1)
    count = len(downloads)
    page.evaluate('()=>{window.beforeRejection=state.lastGraph;}')
    with page.expect_response('**/api/export/graph.html') as bad:
        page.evaluate("exportWorkspace.submit('html')")
    assert bad.value.status == 409, (bad.value.status, bad.value.text()[:200])
    assert count == len(downloads)
    # A revision rejection invokes refreshChangedScreen and retires the
    # obsolete dialog. Require the new publication, not a stale error label.
    page.wait_for_function("""state.lastGraph && state.lastGraph!==window.beforeRejection &&
      !state.firstScreen && !state.graphLoading && !state.screenFailed && !exportWorkspace.status().pending""")
    page.evaluate("()=>{delete window.beforeRejection;}")
    status = page.evaluate("""async()=>{
      const fetch=window.fetch;
      let retired=false;
      window.fetch=async function(url,...rest) {
        const res=await fetch.call(this,url,...rest);
        if (res.ok && url==='/api/export/graph.html') {
          return new Proxy(res,{get(target,property) {
            if (property==='blob') return async function() {
              const out=await target.blob();
              exportWorkspace.revoke();
              retired=true;
              return out;
            };
            return Reflect.get(target,property,target);
          }});
        }
        return res;
      };
      try {await exportWorkspace.submit('html');}
      finally {window.fetch=fetch;}
      return {retired,pending:exportWorkspace.status().pending};
    }""")
    assert status == dict(retired=True, pending=False) and count == len(downloads), status
    report(stale=bad.value.status, retired=status['retired'], unexpectedDownloads=len(downloads) - count)


def check_zones(page, n, width, shots, complete=False):
    """Follow the actual offline controls, then measure shape coverage without any plan data."""
    page.add_script_tag(path=HERE / 'atlas_check.js')
    trigger = page.locator('#atlasStart')
    bar = page.locator('#atlasBar')
    number = bar.locator('input')
    more = bar.locator('button').nth(1)
    note = page.locator('#atlasError')

    def wait(index):
        page.wait_for_function(
            """index=>{
          const bar=document.querySelector('#atlasBar');
          return !!document.getElementById('atlasError').textContent ||
            (!bar.hidden && bar.getAttribute('aria-busy')==='false' && (!index || bar.querySelector('input').valueAsNumber===index));
        }""",
            arg=index,
        )
        assert not note.text_content(), note.text_content()

    if n < 1000:
        page.evaluate("""()=>{
          document.querySelector('#atlasStart').click();
          const bar=document.querySelector('#atlasBar');
          if(bar.getAttribute('aria-busy')!=='true')throw Error('expected pending');
          document.getElementById('atlasExit').click();
        }""")
        idle_frames(page)
        assert bar.is_hidden() and page.evaluate('atlasAudit.restored()') < 1e-8
    start = time.monotonic()
    trigger.press('Enter')
    wait(0)
    opened = 1000 * (time.monotonic() - start)
    first = int(number.input_value())
    total = int(number.get_attribute('max'))
    assert 1 <= first <= total and total > 1
    assert page.evaluate("['下一区','本区文字'].includes(document.activeElement.textContent)")
    if shots:
        page.screenshot(path=shots / f'{width}-first-zone.png')
    read = page.locator('#atlasText')
    read.press('Enter')
    rows = page.locator('#atlasRows')
    rows.locator('li').first.wait_for()
    if shots:
        page.screenshot(path=shots / f'{width}-zone-text.png')
    assert rows.evaluate('d=>d.open&&d.contains(document.activeElement)')
    page.keyboard.press('Escape')
    rows.wait_for(state='hidden')
    assert not bar.is_hidden() and int(number.input_value()) == first
    assert read.evaluate('b=>document.activeElement===b')
    if first != 1:
        number.fill('1')
        number.press('Enter')
        wait(1)
    details = page.evaluate('atlasAudit.measure(1)')
    assert details['of'] == total and details['page'] == 1, details
    report(zones=total, width=width, openingMs=opened, initialZone=first, first=details)
    sweep = width == 1600 or n < 1000 or complete
    travel = []
    if sweep:
        for i in range(2, total + 1):
            page.evaluate("atlasAudit.arm()")
            start = time.monotonic()
            more.press('Space')
            wait(i)
            travel.append(1000 * (time.monotonic() - start))
            details = page.evaluate('index=>atlasAudit.measure(index)', i)
            if i % 25 == 0 or i == total:
                report(zoneProgress=details)
            if shots and i == total // 2:
                page.screenshot(path=shots / f'{width}-middle-zone.png')
        samples = page.evaluate('atlasAudit.timings()')
        assert len(samples) == len(travel) == total - 1

        def timing(key):
            values = [r[key] for r in samples]
            return [median(values), p95(values), max(values)]

        report(
            zoneKeys=len(samples),
            width=width,
            queue=timing('queue'),
            ready=timing('ready'),
            longestGap=timing('gap'),
            ticks=sum(r['ticks'] for r in samples),
        )
        stats = page.evaluate('atlasAudit.coverage()')
        assert stats['pages'] == total and stats['labels'] == 2 * n and stats['nodes'] == n, stats
        report(zoneCoverage=stats, width=width, wallMs=[median(travel), p95(travel), max(travel)])
    else:
        number.fill(str(total))
        number.press('Enter')
        wait(total)
        report(last=page.evaluate('index=>atlasAudit.measure(index)', total), width=width)
    # The last page must not advance, including via a repeated keyboard event.
    more.press('Space')
    idle_frames(page)
    assert number.input_value() == str(total)
    more.press('ArrowLeft')
    wait(total - 1)
    number.fill('1')
    number.press('Enter')
    wait(1)
    if shots:
        page.screenshot(path=shots / f'{width}-jump.png')
    page.keyboard.press('Escape')
    idle_frames(page)
    assert bar.is_hidden() and page.evaluate("document.activeElement===document.querySelector('#atlasStart')")
    report(zoneRestored=width, cameraError=page.evaluate('atlasAudit.restored()'))
    if width == 640 and n < 1000:
        # A real wheel action takes over without a stale automatic restore.
        trigger.press('Enter')
        wait(0)
        prior = page.evaluate('__g.getZoom()')
        page.mouse.move(310, 435)
        page.mouse.wheel(0, -100)
        page.wait_for_function("z=>document.querySelector('#atlasBar').hidden && __g.getZoom()>z", arg=prior)
        idle_frames(page)
        assert page.evaluate('__g.getZoom()') > prior
        page.set_viewport_size({'width': 320, 'height': 300})
        idle_frames(page)
        trigger.press('Enter')
        page.wait_for_function("!!document.querySelector('#atlasError').textContent")
        assert bar.is_hidden()
        page.set_viewport_size({'width': 640, 'height': 780})
        idle_frames(page)
        trigger.press('Enter')
        wait(0)
        page.set_viewport_size({'width': 641, 'height': 780})
        idle_frames(page)
        assert bar.is_hidden() and not note.text_content()
        page.set_viewport_size({'width': 640, 'height': 780})
        idle_frames(page)
        report(manualWheel=True, smallDeclined=True, resizeRetired=True)


def idle_frames(page):
    page.evaluate("()=>new Promise(ok=>requestAnimationFrame(()=>requestAnimationFrame(()=>ok(true))))")


def visit(
    browser, file, n, errors, shots=None, check_print=False, zones=False, placements=None, complete=False
):
    context = browser.new_context(offline=True, viewport={'width': 1600, 'height': 1000})
    try:
        page = context.new_page()
        page.set_default_timeout(180000)
        page.on('pageerror', lambda error: errors.append(str(error)))
        page.on(
            'request',
            lambda req: errors.append(req.url[:110]) if req.url.startswith(('http:', 'https:')) else None,
        )
        page.set_content(file.read_text(), wait_until='load')
        page.wait_for_function('!!window.__g && !!document.querySelector("#readGraph")')
        page.wait_for_timeout(400)
        if placements:
            restored = page.evaluate("""()=>Object.fromEntries(DATA.edges.filter(e=>Number.isFinite(e.labelRatio))
              .map(e=>[e.source+'=>'+e.target,e.labelRatio]))""")
            assert restored == placements, (restored, placements)
        page.locator('#readGraph').click()
        stats = page.evaluate((HERE / 'reader_check.js').read_text(), n)
        report(verification=stats)
        assert stats['rows'] == 2 * n and stats['flows'] == n
        if check_print:
            from print_check import appendix

            appendix(page, file, n, shots)
        panel = page.locator('#graphReader')
        for width, height in [(1600, 1000), (640, 780)]:
            if width != 1600:
                page.set_viewport_size(dict(width=width, height=height))
                page.wait_for_timeout(280)
                page.locator('#readGraph').press('Enter')
            before = page.evaluate("Array.from(__g.get('group').getMatrix())")
            panel.locator('input').fill('#2')
            assert panel.locator('li').count() == 1
            item = panel.locator('li').first
            assert '9999999999999999.99' in item.text_content()
            item.locator('summary').click()
            raw = json.loads(item.locator('pre').text_content())
            assert list(map(str, raw['ids'])) == ['2']
            assert raw['funds']['totals'] == [
                dict(amount=None, currency='EUR', lower='0.00', upper='9999999999999999.99')
            ]
            item.locator('summary').click()
            for search, kind in [('#2', 'edge'), ('#5', 'edge'), ('A4', 'node')]:
                panel.locator('input').fill(search)
                row = panel.locator(f'li[data-kind="{kind}"]').first
                if kind == 'node':
                    row = panel.locator(f'li[data-kind="node"][data-index="{stats["a4"]}"]')
                row.locator('button').click()
                focused = page.evaluate("""async()=>{
                  await new Promise(ok=>requestAnimationFrame(()=>requestAnimationFrame(ok)));
                  const li=document.querySelector('#graphReader li[aria-current]');
                  const node=li.dataset.kind==='node';
                  const m=DATA[node?'nodes':'edges'][Number(li.dataset.index)];
                  const item=node?__g.findById(m.id):__g.getEdges().find(e=>
                    e.getModel().source===m.source && e.getModel().target===m.target);
                  const label=item.getContainer().get('children').find(s=>s.get('name')==='text-shape');
                  const b=label.getCanvasBBox(),c=__g.get('canvas').get('el').getBoundingClientRect();
                  const x=c.x+(b.minX+b.maxX)/2,y=c.y+(b.minY+b.maxY)/2;
                  const hit=document.elementFromPoint(x,y);
                  const panel=document.getElementById('graphReader');
                  const list=panel.querySelector('ol').getBoundingClientRect();
                  const visible=e=>{
                    const b=e.getBoundingClientRect();
                    return b.top>=list.top-1 && b.bottom<=list.bottom+1;
                  };
                  return {name:node?m.id:m.source+' → '+m.target,visible:hit===__g.get('canvas').get('el'),
                    whole:visible(li),action:visible(li.querySelector('button')),
                    rowHeight:li.offsetHeight,available:Math.floor(list.height),
                    inset:[li.getBoundingClientRect().top-list.top,list.bottom-li.getBoundingClientRect().bottom],
                    size:label.attr('fontSize')*__g.getZoom(),label:label.attr('text')===m.label,
                    overflow:[panel,panel.querySelector('ol'),li].some(e=>e.scrollWidth>e.clientWidth+1)};
                }""")
                if shots and (search == '#2' or kind == 'node'):
                    page.screenshot(path=shots / f'{width}-{kind}.png')
                assert (
                    focused['visible']
                    and focused['size'] >= 13.99
                    and focused['action']
                    and focused['whole']
                    and not focused['overflow']
                    and focused['label']
                ), focused
                report(width=width, focus=focused)
            panel.locator('input').fill('#-1')
            assert not panel.locator('li').count()
            panel.locator('input').press('Escape')
            assert panel.is_hidden()
            after = page.evaluate("Array.from(__g.get('group').getMatrix())")
            error = max(abs(a - b) for a, b in zip(before, after, strict=True))
            assert error < 1e-8, (before, after)
            report(restored=width, cameraError=error)
            if zones:
                with Peak() as peak:
                    check_zones(page, n, width, shots, complete)
                report(zoneMemory=peak.results(), width=width)
        metrics = page.evaluate((HERE / 'offline.js').read_text(), n)
        assert metrics['hidden'] == 0 and metrics['edges'] == metrics['nodes'] == n
        report(original=metrics)
    finally:
        context.close()


def run(args):
    from app import main

    mount(main.app, reader=True, all_tools=args.all_tools)
    origin = bytearray()
    main.app.add_middleware(OriginCopy, body=origin)
    server, thread, url, _ = serve(args.n, args.wasm, True)
    try:
        with sync_playwright() as pw:
            browser = pw.chromium.launch(executable_path=args.browser)
            errors = []
            page = open_page(browser, url + '/lab/', args, errors)
            placements = {}
            if args.placed:
                summary = page.evaluate("arrangeCanvasLabels()")
                assert summary.get("accepted") and summary.get("moved"), summary
                idle(page)
                page.evaluate('ids=>gestures.verifyPlacement(ids)', summary['moved'])
                placements = page.evaluate("({ ...state.edgeLabelPos })")
                report(moved=len(summary['moved']), ratios=len(placements))
            downloads = []
            page.on('download', lambda item: downloads.append(item.suggested_filename))
            if args.n < 1000:
                check_html(download(page, False, origin), args.n)
            file = download(page, True, origin)
            check_html(file, args.n)
            report(downloads=len(downloads), size=file.stat().st_size)
            shots = Path(tempfile.mkdtemp(prefix='canvas-reader-images-')) if args.capture else None
            if shots:
                report(screens=str(shots))
            visit(
                browser,
                file,
                args.n,
                errors,
                shots,
                args.appendix,
                args.zones or args.all_zones,
                placements,
                args.all_zones,
            )
            if args.n < 1000:
                stale(page, downloads)
                page.evaluate('n=>auditCanvas(n,false)', args.n)
            assert not errors, errors
            browser.close()
    finally:
        stop_service(server, thread)


if __name__ == '__main__':
    cli = argparse.ArgumentParser()
    cli.add_argument('--wasm', type=Path, required=True)
    cli.add_argument('--capture', action='store_true')
    cli.add_argument(
        '--placed', action='store_true', help='Apply and check the explicit label command before export'
    )
    cli.add_argument(
        '--zones', action='store_true', help='Inspect readable G6 views across the exported drawing'
    )
    cli.add_argument(
        '--all-zones',
        action='store_true',
        help='Sweep the complete regional grid at both widths even for the largest graphs',
    )
    cli.add_argument('--appendix', action='store_true', help='print and verify the full text companion')
    cli.add_argument(
        '--all-tools', action='store_true', help='Enable reuse, settled hover, curves and the export reader'
    )
    cli.add_argument('--n', type=int, default=72)
    cli.add_argument('--browser', default='/usr/bin/chromium')
    cli.set_defaults(base=False)
    args = cli.parse_args()
    with tempfile.TemporaryDirectory(prefix='canvas-reader-') as tmp:
        os.environ['FUND_DATA_DIR'] = tmp
        run(args)
