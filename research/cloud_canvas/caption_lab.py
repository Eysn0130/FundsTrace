"""Read overlapping live captions and enter their correct native drawers."""

import argparse
import os
from pathlib import Path
from statistics import median
import tempfile

from playwright.sync_api import sync_playwright

from interaction_lab import idle, open_page, report
from lab import HERE, Peak, serve, stop_service
from summarize import p95
from workbench import mount


def ready(page):
    page.wait_for_function("""()=>{
      const root=document.getElementById('labCaptions');
      return root.open && root.querySelector('ol').getAttribute('aria-busy')==='false';
    }""")


def reveal(page):
    trigger = page.locator('#labOpenCaptions')
    if not trigger.is_visible():
        if page.get_attribute('#ribbonTab-view', 'aria-selected') != 'true':
            page.click('#ribbonTab-view')
        if page.locator('#btnDisplayActions').is_visible() and not trigger.is_visible():
            page.click('#btnDisplayActions')
    trigger.wait_for()
    assert trigger.evaluate("""el=>{
      const group=el.parentElement;
      const children=Array.from(group.children);
      const usable=children.map(item=>{
        const r=item.getBoundingClientRect();
        return r.width>=24 && r.height>=24 && [r.left+4,r.right-4].every(x=>
          [r.top+4,r.bottom-4].every(y=>item.contains(document.elementFromPoint(x,y))));
      });
      return children.length===2 && usable.every(Boolean);
    }""")
    return trigger


def launch(page, index=0):
    trigger = reveal(page)
    page.evaluate('captionAudit.measure()')
    if index % 2:
        trigger.click()
    else:
        trigger.press('Enter')
    ready(page)
    page.wait_for_function('captionAudit.result()')
    data = page.evaluate('captionAudit.result()')
    assert data['ready'] >= data['queue'] >= 0 and data['ready'] >= data['maxGap'] and data['frames'] >= 1, (
        data
    )
    return data


def close(page):
    page.keyboard.press('Escape')
    page.locator('#labCaptions').wait_for(state='hidden')
    page.wait_for_function("!document.querySelector('#labCaptions ol').childElementCount")
    assert page.evaluate('captionAudit.stable()')


def all_rows(page, args, tag, count):
    samples = []
    with Peak() as peak:
        for i in range(args.rounds):
            samples.append(launch(page, i))
            if i + 1 < args.rounds:
                close(page)
        if args.shots:
            page.screenshot(path=args.shots / (tag + '.png'))
        size = contrast = float('inf')
        advance = page.locator('#labCaptions footer button').last
        for offset in range(0, count, 50):
            if offset:
                advance.press('Space')
            result = page.evaluate('n=>captionAudit.checkPage(n)', offset)
            assert result['seen'] == min(offset + 50, count)
            size = min(size, result['min'])
            contrast = min(contrast, result['contrast'])
        assert size >= 14 and contrast >= 4.5, (size, contrast)
        close(page)

    def timing(field):
        v = [row[field] for row in samples]
        return [median(v), p95(v), max(v)]

    report(
        scene=tag,
        compared=count,
        pages=(count + 49) // 50,
        minimum=size,
        contrast=contrast,
        opens=len(samples),
        ready=timing('ready'),
        queue=timing('queue'),
        maxGap=timing('maxGap'),
        **peak.results(),
    )


def native(page, n, index, edge):
    launch(page, index)
    name = '关系 · A' + str(index) + ' → A' + str(index + 1) if edge else '账户 · A' + str(index)
    search = page.locator('#labCaptions input')
    search.fill('missing ' + name)
    assert not page.locator('#labCaptions li').count()
    search.fill(name)
    target = page.get_by_role('button', name='查看详情 · ' + name, exact=True)
    target.press('Enter')
    page.wait_for_function('ledgerLab.current?.rows.length>0')
    actual = page.evaluate("""async()=>{
      const ledger=ledgerLab.current;
      if (!ledger.isBound() || !await ledger.read(1,'observations')) throw Error('missing source');
      return {members:ledger.members.map(Number).sort((a,b)=>a-b),
        records:ledger.rows.map(r=>[Number(r.id),r.payer_account,r.payee_account,r.currency,r.amount])
          .sort((a,b)=>a[0]-b[0]),page:ledger.page};
    }""")
    ids = [index + 1] if edge else sorted([index or n, index + 1])
    expected = [
        [
            k,
            'A' + str(k - 1),
            'A' + str(k % n),
            'EUR' if k == 2 else 'CNY',
            '9999999999999999.99' if k == 2 else '10.01',
        ]
        for k in ids
    ]
    assert actual == dict(members=ids, records=expected, page=1), (actual, expected)
    report(native=name, verified=actual)
    page.evaluate('closeDrawer()')
    idle(page)
    assert page.evaluate('captionAudit.stable()')


def exercise(page, args):
    page.add_script_tag(path=HERE / 'caption_check.js')
    for wide in [False, True]:
        page.evaluate('full=>captionAudit.prepare(full)', wide)
        idle(page)
        page.mouse.move(8, 8)
        info = page.evaluate('full=>captionAudit.inspect(full)', wide)
        tag = 'overview' if wide else 'coincident'
        report(scene=tag, **info)
        if wide:
            assert info['total'] == 2 * args.n and info['edges'] == args.n, info
            if args.n >= 1000:
                reveal(page)
                assert page.evaluate('captionAudit.escapeRace()')
                report(cancelledDuringScan=True)
        else:
            assert set(info['wrong']) & {'A0=>A1', 'A2=>A3'}, info
            assert set(info['wrong']) & {'A0', 'A2'}, info
        all_rows(page, args, tag, info['total'])
        if wide:
            continue
        if args.faults:
            stale = 'case canvas caseABA canvasABA view index full loading failed publication conflict membership analysis digest resolution'.split()
            for item in stale:
                launch(page)
                assert page.evaluate('kind=>captionAudit.reject(kind)', item)
            report(stale=stale)
        for index in (0, 2):
            for edge in [True, False]:
                native(page, args.n, index, edge)


def run(args):
    from app import main

    mount(main.app, all_tools=True)
    server, thread, url, _ = serve(args.n, args.wasm, True)
    try:
        with sync_playwright() as pw:
            browser = pw.chromium.launch(executable_path=args.browser)
            errors = []
            if args.compact or args.light:
                width, height = (1280, 720) if args.compact else (1600, 1000)
                page = browser.new_page(
                    viewport={'width': width, 'height': height}, device_scale_factor=2 if args.compact else 1
                )
                page.set_default_timeout(90000)
                page.on('pageerror', lambda e: errors.append(str(e)))
                for script in ['probe.js', 'gesture.js', 'check.js']:
                    page.add_init_script(path=HERE / script)
                if args.light:
                    page.add_init_script("""if(location.protocol==='http:')localStorage.setItem('fund_appearance',
                      JSON.stringify({version:1,theme:'light',accent:'blue',translucency:false}));""")
                page.goto(url + '/lab/')
                page.wait_for_function("document.documentElement.dataset.canvasLab==='ready'")
                assert page.evaluate('auditWorkbenchTools()')
            else:
                page = open_page(browser, url + '/lab/', args, errors, False)
            assert page.evaluate('graphTheme()') == ('light' if args.light else 'dark')
            exercise(page, args)
            assert not errors, errors
            browser.close()
    finally:
        stop_service(server, thread)


if __name__ == '__main__':
    cli = argparse.ArgumentParser()
    cli.add_argument('--wasm', required=True, type=Path)
    cli.add_argument('--browser', default='/usr/bin/chromium')
    cli.add_argument('--n', type=int, default=72)
    cli.add_argument('--rounds', type=int, default=1)
    cli.add_argument('--capture', action='store_true')
    cli.add_argument('--compact', action='store_true')
    cli.add_argument('--light', action='store_true')
    cli.add_argument('--faults', action='store_true')
    cli.set_defaults(base=False, all_tools=True)
    args = cli.parse_args()
    if args.rounds < 1 or args.n < 72:
        cli.error('Use at least 72 accounts and a positive number of rounds')
    args.shots = Path(tempfile.mkdtemp(prefix='canvas-caption-')) if args.capture else None
    if args.shots:
        report(shots=str(args.shots))
    with tempfile.TemporaryDirectory(prefix='canvas-caption-data-') as temp:
        os.environ['FUND_DATA_DIR'] = temp
        run(args)
