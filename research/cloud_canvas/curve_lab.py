"""Exercise explicit curve refinement without changing the primary benchmark."""

import argparse
import json
import math
import os
from pathlib import Path
from statistics import median
import tempfile

from playwright.sync_api import sync_playwright

from coverage_lab import check_retirement, legend_state, observe, raster, require_legend
from interaction_lab import idle, open_page, report
from lab import HERE, serve, stop_service
from summarize import p95
from workbench import mount


def inspect(page):
    return page.evaluate("""()=>({
      ...gestures.inspect(), pose:curveAudit.pose(),
      points:state.graph.getNodes().map(n=>{
        const m=n.getModel();
        return [m.id,m.x,m.y];
      }).sort((a,b)=>a[0]<b[0]?-1:1),
    })""")


def same_geometry(expected, actual, pose=True):
    for name in ['nodes', 'edges', 'bends', 'points', 'tracked']:
        assert expected[name] == actual[name], name
    assert math.dist(expected['matrix'], actual['matrix']) < 0.01
    if pose:
        assert expected['labels'] == actual['labels']
        if actual['pose'] != expected['pose']:
            pairs = zip(json.loads(expected['pose']), json.loads(actual['pose']), strict=True)
            for prior, current in pairs:
                assert prior == current, (prior, current)
            assert actual['pose'] == expected['pose']


def bend(args):
    return dict(x=-10.123456789, y=115.0625) if args.fractional else dict(x=-10, y=115)


def check(page, args, keys):
    page.evaluate('n=>auditCanvas(n,false)', args.n)
    assert page.evaluate("([ids,p])=>gestures.verifyPlacement(ids,p)", [keys, bend(args)])


def perform(page, kind):
    page.evaluate("kind=>curveAudit.trial(kind)", kind)
    if kind == 'hold':
        page.wait_for_function('curveAudit.held()||curveSettled')
        assert page.evaluate('curveAudit.held()'), page.evaluate('testFlight')
        page.keyboard.press('Shift')
    result = page.evaluate('curveAudit.finish()')
    idle(page)
    report(mode=kind, **result)
    assert result['result']['accepted'] and result['result']['moved'], result
    return result['result'], result['stage']


def compare(page, rounds):
    for_worker = {False: [], True: []}
    for i in range(rounds):
        for background in [bool(i % 2), not bool(i % 2)]:
            sample = page.evaluate('flag=>curveAudit.compare(flag)', background)
            assert sample['worker'] == background
            for_worker[background].append(sample)
    for background, rows in for_worker.items():

        def timing(name):
            values = [r[name] for r in rows]
            return [median(values), p95(values), max(values)]

        report(
            rounds=len(rows),
            worker=background,
            compute=timing('compute'),
            wall=timing('wall'),
            frameGaps=timing('maxGap'),
            frames=sum(r['ticks'] for r in rows),
        )


def cold(browser, page, url, args, errors, placed):
    result = page.evaluate(
        """async ids=>{
      const snap=await __collectSnapshot({scope:'all',embedPhotos:false});
      if (!snap || !window.canvasSnapshotCounts) throw Error('incomplete precise capture');
      for (const node of snap.nodes) {
        const m=state.graph.findById(node.id)?.getModel();
        if (!m || m.x!==node.x || m.y!==node.y) throw Error('node projection '+node.id);
      }
      for (const edge of snap.edges) {
        const k=edgeKey(edge),m=state.graphView.edgeItems.get(k).getModel();
        const controls=m.controlPoints || [];
        if (controls.length!==edge.controlPoints.length || controls.some((p,i)=>
            p.x!==edge.controlPoints[i].x || p.y!==edge.controlPoints[i].y))
          throw Error('control point projection '+k);
        const anchor=state.graphView.edgeLabelGeometry.get(k)?.anchor;
        if (anchor && (anchor.x!==edge.lx || anchor.y!==edge.ly))
          throw Error('label anchor '+k);
      }
      const selected=snap.edges.filter(e=>ids.includes(edgeKey(e)));
      if (selected.length!==ids.length || selected.some(e=>e.routeManual!==false ||
           e.curvePolicy!=='obstacle-aware' || e.labelRatio!==state.edgeLabelPos[edgeKey(e)] ||
           JSON.stringify(e.controlPoints)!==JSON.stringify(state.graphView.autoRoutes[edgeKey(e)].controlPoints)))
        throw Error('automatic route snapshot');
      const clone=await api('/api/canvases/clone',{method:'POST',...jsonOpts({
        case_id:state.caseId,from_canvas:state.canvasId||0,name:'Synthetic curves',snapshot:snap})});
      return {count:clone.copied,id:clone.canvas_id,precise:canvasSnapshotCounts};
    }""",
        placed,
    )
    report(snapshot=result['precise'])
    if args.fractional:
        assert result['precise']['nodes'] and result['precise']['controls']
    assert result['count'] == args.n
    page.close()
    target = open_page(browser, url + '?canvas_id=' + str(result['id']), args, errors, False)
    assert target.evaluate('state.canvasId') == result['id']
    target.add_script_tag(path=HERE / 'curve_check.js')
    target.add_script_tag(path=HERE / 'coverage.js')
    return target


def exercise(page, browser, url, args, errors):
    page.add_script_tag(path=HERE / 'curve_check.js')
    page.add_script_tag(path=HERE / 'coverage.js')
    page.evaluate('gestures.layout(true)')
    idle(page)
    if args.fractional:
        page.evaluate(
            """bend=>{
            const key=edgeKey({source:'A4',target:'A5'});
            state.edgeBendPos[key]=[bend];
            state.positions.A11.x+=.00390625;
            state.positions.A11.y-=.03125;
            renderGraph();
            applyGraphViewport(true);
            state.graph.paint();
        }""",
            bend(args),
        )
        idle(page)
    original = inspect(page)
    check(page, args, [])
    before = observe(page, 'start')
    prior = legend_state(page) if args.require_clear else None
    words = raster(page, args, 'start')
    if args.faults:
        for mode, reason in [
            ('hold', 'input'),
            ('timeout', 'timeout'),
            ('invalid', 'slot'),
            ('rollback', 'rendered-quality'),
        ]:
            event, stage = perform(page, mode)
            assert event.get('curves', {}).get('declined') == reason, event
            assert stage['unchanged']
            same_geometry(original, inspect(page), False)
            check(page, args, event['moved'])
            assert page.evaluate('FundsCanvasEditor.history.undo()')
            idle(page)
            same_geometry(original, inspect(page))
            check(page, args, [])
    event, stage = perform(page, 'retire' if args.retire else 'native')
    if args.retire:
        retired = event.get('curves', {}).get('retired', [])
        assert len(set(retired)) >= 12 and 'case-aba' in retired and 'canvas-aba' in retired, retired
        report(staleProposals=retired)
    moved = event['moved']
    curves = event.get('curves') or {}
    changed = curves.get('changed', [])
    assert set(changed) <= set(moved)
    assert page.evaluate("args=>curveAudit.checkGeometry(...args)", [original['pose'], changed])
    final = inspect(page)
    same_geometry(original, final, False)
    check(page, args, moved)
    after = observe(page, 'refined')
    contacts = page.evaluate('gestures.clearance().hits')
    report(placementContacts=stage['hits'], curveContacts=contacts)
    assert set(contacts) <= set(stage['hits'])
    assert not any(
        after[k] for k in ['missing', 'misplaced', 'invisible', 'missed', 'outOfIndex', 'unmeasured']
    )
    if args.require_clear:
        require_legend(page, prior, after, 'refined')
    assert all(after[k] == before[k] for k in ['nodes', 'paths', 'labels', 'clipped', 'tiny'])
    assert after['overlap'] <= before['overlap'] and after['bodyOverlap'] <= before['bodyOverlap']
    assert words == raster(page, args, 'refined')
    if args.require_change:
        assert changed and set(contacts) < set(stage['hits']), curves
    if args.iterations:
        compare(page, args.iterations)
    for action, expected in [('undo', original), ('redo', final)]:
        assert page.evaluate(f'FundsCanvasEditor.history.{action}()')
        idle(page)
        actual = inspect(page)
        same_geometry(expected, actual)
        check(page, args, moved if action == 'redo' else [])
        assert words == raster(page, args, action)
        if args.require_clear:
            require_legend(page, prior, observe(page, action + '-coverage'), action)
        report(history=action, routes=len(changed))
    assert page.evaluate('gestures.clearance().hits') == contacts
    for added in [True, False]:
        result = page.evaluate("([k,on])=>FundsCanvasEditor.membership.set([k],on)", [args.n + 1, added])
        assert result['ok'], result
        idle(page)
        page.evaluate("([n,a])=>auditCanvas(n,a)", [args.n, added])
        actual = inspect(page)
        same_geometry({**final, 'tracked': args.n + int(added)}, actual, False)
        assert final['labels'] == actual['labels']
        # The changed edge's amount text legitimately changes. Compare
        # every path and the remaining labels through both edits.
        for old, new in zip(json.loads(final['pose']), json.loads(actual['pose']), strict=True):
            assert old[:4] == new[:4] and ((added and old[0] == 'A0=>A1') or old[4] == new[4]), (old, new)
        report(edit=added, matched=args.n)
    if args.cold:
        page = cold(browser, page, url, args, errors, changed)
        same_geometry(final, inspect(page))
        check(page, args, moved)
        assert page.evaluate('gestures.clearance().hits') == contacts
        if args.require_clear:
            require_legend(page, prior, observe(page, 'cold-coverage'), 'cold')
            check_retirement(page, prior)
        report(cold=args.n, routes=len(changed), labels=len(moved))
    assert not errors, errors


def run(args):
    from app import main

    mount(main.app, reuse=True, curves=True)
    server, thread, url, _ = serve(args.n, args.wasm, True, True)
    url += '/lab/'
    try:
        with sync_playwright() as pw:
            browser = pw.chromium.launch(executable_path=args.browser)
            errors = []
            page = open_page(browser, url, args, errors)
            exercise(page, browser, url, args, errors)
            browser.close()
    finally:
        stop_service(server, thread)


if __name__ == '__main__':
    cli = argparse.ArgumentParser()
    cli.add_argument('--wasm', required=True, type=Path)
    cli.add_argument('--n', type=int, default=8000)
    cli.add_argument('--browser', default='/usr/bin/chromium')
    cli.add_argument('--iterations', type=int, default=0)
    cli.add_argument('--cold', action='store_true')
    cli.add_argument(
        '--fractional',
        action='store_true',
        help='preserve sub-centipixel coordinates and a hand-authored bend',
    )
    cli.add_argument('--require-change', action='store_true')
    cli.add_argument('--require-clear', action='store_true', help='Fail on a label or node behind controls')
    cli.add_argument('--faults', action='store_true')
    cli.add_argument(
        '--retire',
        action='store_true',
        help='Reject positive worker proposals under obsolete synthetic bindings',
    )
    cli.add_argument('--capture', action='store_true')
    args = cli.parse_args()
    if args.n < 42 or args.iterations < 0:
        cli.error('Use at least 42 accounts and a nonnegative repetition count.')
    args.shots = Path(tempfile.mkdtemp(prefix='canvas-curves-')) if args.capture else None
    args.ink = True
    args.base = False
    if args.shots:
        report(shots=str(args.shots))
    with tempfile.TemporaryDirectory(prefix='canvas-route-') as folder:
        os.environ['FUND_DATA_DIR'] = folder
        run(args)
