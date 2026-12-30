"""Follow clipped or obstructed live G6 captions to the declared source rows."""

import argparse
import math
import os
from pathlib import Path
import tempfile
import time

from playwright.sync_api import sync_playwright

from caption_lab import all_rows, launch
from interaction_lab import idle
from lab import HERE, serve, stop_service
from ledger_input import install, prepare, oracle
from ledger_perf_lab import emit, full, measures, verify
from terminal_lab import check_original


# Ask G6 for the text and owner directly, before opening the chooser. A DOM
# overlay can cover a center even when G6 returns the correct owner.
INSPECT = """async ()=>{
  const report=await auditVisibleFrame(),g=state.graph,canvas=g.get('canvas');
  const width=g.getWidth(),height=g.getHeight();
  const impacted=[], all=[], controls=[...report.overlays,...report.blocked];
  for (const item of [...g.getNodes(),...g.getEdges()]) {
    if (item.getContainer().get('visible')===false) continue;
    const m=item.getModel(),edge=m.source!==undefined,key=edge?edgeKey(m):m.id;
    const shape=labelShapes(item).find(s=>s.get('name')==='text-shape' && s.get('visible')!==false);
    if (!shape?.attr('text')) continue;
    const b=shape.getCanvasBBox();
    if (b.minX>=width || b.minY>=height || b.maxX<=0 || b.maxY<=0) continue;
    const title=edge?'关系 · '+m.source+' → '+m.target:'账户 · '+m.id;
    const x=(b.minX+b.maxX)/2,y=(b.minY+b.maxY)/2;
    const clipped=b.minX<0 || b.minY<0 || b.maxX>width || b.maxY>height;
    const affected=controls.some(([kind,id])=>id===key && (kind==='edge')===edge);
    const missed=(x,y)=>x>=0 && x<width && y>=0 && y<height &&
      canvas.getShape(x,y,{type:'mousemove',buttons:0})?.get('parent')?.get('item')!==item;
    const body=edge?null:item.getKeyShape();
    const bb=body && body.get('visible')!==false?body.getCanvasBBox():null;
    const wrong=missed(x,y) || (!!bb && missed((bb.minX+bb.maxX)/2,(bb.minY+bb.maxY)/2));
    all.push([edge,key]);
    if (affected || clipped || wrong) {
      if (shape.attr('text')!==m.fundsLabel) throw Error('wrong caption');
      impacted.push({edge,key,title,text:m.fundsLabel,src:m.source,dst:m.target,clipped,affected,wrong});
    }
  }
  const unmatched=controls.filter(([kind,id])=>!all.some(([edge,key])=>
    id===key && (kind==='edge')===edge)).length;
  return {impacted,unmatched,controls:report.overlays.length,blocked:report.blocked.length,
    total:all.length,clipped:impacted.filter(r=>r.clipped).length,wrongOwner:report.wrongOwner,
    mismatch:report.mismatched,minimum:report.minimum};
}"""


def control_space(page):
    """Measure the existing automatic overlay placement as a separate operation."""
    return page.evaluate("""async()=>{
      const frame=()=>new Promise(ok=>requestAnimationFrame(ok));
      const audit=async()=>{
        await frame();await frame();
        const {overlays,blocked,...facts}=await auditVisibleFrame();
        return {signature:JSON.stringify([facts,await sceneDigest()]),
          overlays:overlays.length,blocked:blocked.length,
          panels:['legend','graphMinimapPanel'].map(id=>{
            const host=document.getElementById(id);
            const el=host.dataset.expanded==='false'?host.querySelector('.minimap-capsule'):host;
            const {left,top,width,height}=el.getBoundingClientRect();
            return [left,top,width,height];
          })};
      };
      const before=await audit(),start=performance.now();
      let moved,after,ms;
      try{
        moved=canvasLegend.move(state.graph,state.graphView);
        await frame();await frame();ms=performance.now()-start;
        after=await audit();
        if (!captionAudit.stable() || after.signature!==before.signature)
          throw Error('automatic control placement changed data or canvas');
      }finally{canvasLegend.clear();}
      const restored=await audit();
      if (JSON.stringify(before)!==JSON.stringify(restored) || !captionAudit.stable())
        throw Error('failed to restore the same view');
      return {outcome:Array.isArray(moved)?moved.map(m=>m.id):moved,ms,
        controls:[before.overlays,after.overlays],blocked:[before.blocked,after.blocked]};
    }""")


def expected_rows(target, accounts, records, edges):
    if target['edge']:
        ids = edges[(target['src'], target['dst'])][0]
    else:
        key = target['key']
        ids = {k for pair, (keys, _) in edges.items() if key in pair for k in keys}
        ids.update(k for k, r in records.items() if any(accounts.get(who) == key for who in r['who']))
    assert ids and ids <= records.keys()
    return {key: records[key] for key in ids}


def wait_page(page, mode, step):
    page.wait_for_function(
        """([m,n])=>{
      const p=ledgerLab.current;
      if (!p?.root.isConnected || !p.isBound() || p.root.querySelector('[aria-busy=true]')) return false;
      if (p.root.querySelector('p')?.textContent.includes('重试')) throw Error('source read refused');
      return p.page===n && p.rows.length && p.root.querySelector('[data-kind='+m+'][aria-pressed=true]');
    }""",
        arg=[mode, step],
    )


def follow(page, target, expected, index, articles):
    launch(page, index)
    name = target['title']
    page.locator('#labCaptions input').fill(name)
    button = page.get_by_role('button', name='查看详情 · ' + name, exact=True)
    assert button.count() == 1
    assert button.locator('..').locator('span').text_content() == target['text']
    page.evaluate("""()=>{window.pickedAt=null;
      document.getElementById('labCaptions').addEventListener('click',e=>{
        if (e.isTrusted) window.pickedAt=e.timeStamp;
      },{once:true,capture:true});}""")
    if index % 2:
        button.click()
    else:
        button.press('Enter')
    wait_page(page, 'events' if target['edge'] else 'observations', 1)
    assert page.evaluate(
        """t=>!document.querySelector('#labCaptions').open &&
      (t.edge ? edgeWorkspace?.key : nodeWorkspace?.account)===t.key""",
        target,
    )
    if target['edge']:
        page.locator('#labLedger [data-kind=observations]').click()
        wait_page(page, 'observations', 1)
    elapsed = page.evaluate("""async()=>{
      if (!Number.isFinite(window.pickedAt)) throw Error('trusted drawer selection required');
      await new Promise(ok=>requestAnimationFrame(()=>requestAnimationFrame(ok)));
      return performance.now()-window.pickedAt;
    }""")
    mode = 'edge' if target['edge'] else 'node'
    seen = set()
    selected = {min(expected, key=int), max(expected, key=int)} if articles else set()
    for n in range(1, math.ceil(len(expected) / 50) + 1):
        if n > 1:
            page.locator('#labLedger [data-next]').click()
            wait_page(page, 'observations', n)
        ids, _ = verify(page, mode, 'observations', n, expected)
        assert not seen.intersection(ids)
        seen.update(ids)
        for key in sorted(selected.intersection(ids), key=int):
            entry = expected[key]
            source = (
                'synthetic-load.csv' if entry['tag'].startswith('SYN-LOAD-') else 'synthetic-terminal.csv'
            )
            check_original(page, key, entry, filename=source)
            selected.remove(key)
            assert page.evaluate('n=>ledgerLab.current?.isBound() && ledgerLab.current.page===n', n)
    assert not selected and seen == set(expected)
    page.click('#btnCloseDrawer')
    idle(page)
    assert page.evaluate('!ledgerLab.current && captionAudit.stable()')
    return elapsed


def inspect(page, args, accounts, records, edges):
    total = visited = unmatched = 0
    for kind in ['mixed', 'edge', 'fan', 'unknown']:
        page.evaluate('kind=>pagingProbe.focus(kind)', kind)
        report = page.evaluate(INSPECT)
        targets = report.pop('impacted')
        unmatched += report['unmatched']
        ref = page.evaluate('captionAudit.inspect(true)')
        assert (
            report['mismatch'] == 0
            and ref['total'] == report['total']
            and ref['clipped'] == report['clipped']
        )
        emit(camera=kind, readableList=ref['total'], actions=len(targets), **report)
        if args.shots:
            page.screenshot(path=args.shots / (kind + '-native.png'))
        if report['controls'] or report['blocked']:
            result = control_space(page)
            emit(camera=kind, placement=result)
            assert report['controls'] == result['controls'][0] and report['blocked'] == result['blocked'][0]
        all_rows(page, args, kind, ref['total'])
        times = []
        assert len({(t['edge'], t['key']) for t in targets}) == len(targets)
        assert (
            sum(t['wrong'] for t in targets) <= report['wrongOwner'] <= 2 * sum(t['wrong'] for t in targets)
        )
        for i, t in enumerate(targets):
            expected = expected_rows(t, accounts, records, edges)
            start = time.monotonic()
            elapsed = follow(page, t, expected, i, args.articles)
            times.append(elapsed)
            visited += len(expected)
            total += 1
            emit(
                view=kind,
                index=i + 1,
                entries=len(expected),
                sourceMs=round(elapsed, 1),
                wallMs=round((time.monotonic() - start) * 1000, 1),
            )
        emit(complete=kind, actions=len(times), openToRows=measures(times))
    assert total and not unmatched, (total, unmatched)
    return total, visited


def run(args):
    from app import main

    if args.header_controls:
        from workbench import mount

        mount(main.app, all_tools=True, header_controls=True)
    else:
        install(main.app)
    server, thread, url, _ = serve(0, args.wasm)
    try:
        accounts, records, peers, number = prepare(url, args.n, args.size)
        with sync_playwright() as pw:
            browser = pw.chromium.launch(executable_path=args.browser)
            try:
                page = browser.new_page(viewport={'width': 1600, 'height': 1000})
                errors = []
                page.on('pageerror', lambda error: errors.append(str(error)))
                page.set_default_timeout(180000)
                page.goto(url + '/lab/')
                page.wait_for_function("document.documentElement.dataset.canvasLab==='ready'")
                idle(page)
                for name in ['check.js', 'paging_probe.js', 'caption_check.js']:
                    page.add_script_tag(path=HERE / name)
                leaf = page.evaluate(
                    'o=>pagingProbe.setup(o)', dict(accounts=accounts, peers=peers, number=number)
                )
                idle(page)
                nodes, edges = oracle(accounts, records, peers, number, leaf)
                key = next(k for k, v in records.items() if v['tag'] == 'SYN-SINGLE-0000')
                for flag in [False, True]:
                    changed = page.evaluate(
                        "([k,include])=>FundsCanvasEditor.membership.set([k],include)", [key, flag]
                    )
                    assert changed['ok'] and changed['status'] == 'confirmed'
                    idle(page)
                before = full(page, records, nodes, edges, False)
                if args.header_controls:
                    from header_check import run as check_header

                    total, visited = check_header(page, args, records, edges, key)
                    after = full(page, records, nodes, edges, False)
                    if args.header_input_only or args.header_cycle:
                        assert before == after and total == visited == 0
                    else:
                        assert after['updates'] == before['updates'] + 2
                    assert all(
                        before[k] == after[k] for k in ('content', 'models', 'ids', 'nodes', 'edges', 'frame')
                    )
                else:
                    total, visited = inspect(page, args, accounts, records, edges)
                    after = full(page, records, nodes, edges, False)
                    assert before == after
                assert not errors, errors
                emit(completed=total, entries=visited, articles=args.articles)
            finally:
                browser.close()
    finally:
        stop_service(server, thread)


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('--wasm', type=Path, required=True)
    parser.add_argument('--n', type=int, default=600)
    parser.add_argument('--size', type=int, default=501)
    parser.add_argument('--rounds', type=int, default=5)
    parser.add_argument('--articles', action='store_true')
    parser.add_argument('--capture', action='store_true')
    parser.add_argument(
        '--header-controls', action='store_true', help='separate placement and direct input check'
    )
    parser.add_argument(
        '--header-input-only',
        action='store_true',
        help='In a separate header control, suppress moving the elements on trusted activation',
    )
    parser.add_argument(
        '--header-cycle',
        action='store_true',
        help='An untimed sequence of no-op and live moves on one projection',
    )
    parser.add_argument('--browser', default='/usr/bin/chromium')
    args = parser.parse_args()
    if args.header_cycle and (
        args.header_input_only or not args.header_controls or args.articles or args.capture
    ):
        parser.error('The header cycle requires --header-controls alone')
    if args.header_input_only and (not args.header_controls or args.articles or args.capture):
        parser.error('Input-only requires --header-controls without article or capture options')
    if not 5 <= args.size <= 1000 or args.n < args.size + 16 or args.rounds < 1:
        parser.error('Use at least size+16 accounts, size 5..1000 and positive rounds')
    args.shots = Path(tempfile.mkdtemp(prefix='canvas-ledger-images-')) if args.capture else None
    if args.shots:
        print('Temporary views', args.shots, flush=True)
    with tempfile.TemporaryDirectory(prefix='canvas-ledger-access-') as root:
        os.environ['FUND_DATA_DIR'] = root
        run(args)
