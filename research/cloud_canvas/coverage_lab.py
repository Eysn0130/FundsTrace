"""Check the real clipped scene independently at many camera positions."""

import argparse
import json
import os
from pathlib import Path
import tempfile

from playwright.sync_api import sync_playwright

from interaction_lab import idle, report
from lab import HERE, serve
from workbench import mount


def observe(page, phase):
    evidence = page.evaluate('canvasCoverage()')
    counters = {k: len(v) if isinstance(v, list) else v for k, v in evidence.items()}
    reasons = {k: v[:3] for k, v in evidence.items() if isinstance(v, list) and v}
    report(phase=phase, counts=counters, examples=reasons)
    return evidence


def sweep(page, args):
    n = args.n
    errors = []
    if args.dense:
        page.evaluate('gestures.layout(true)')
        idle(page)
        before = observe(page, 'dense')
        ink = page.evaluate('gestures.clearance()')
        report(beforeStrokes=ink['hits'])
        if not args.base:
            labels = page.evaluate('gestures.inspect().labels')
            moves = page.evaluate('arrangeCanvasLabels()')
            idle(page)
            after = observe(page, 'placed')
            placed = page.evaluate('gestures.clearance()')
            report(planner=moves, afterStrokes=placed['hits'])
            assert ink['texts'] == placed['texts']
            assert set(placed['hits']).issubset(ink['hits'])
            assert after['overlap'] <= before['overlap'] and after['bodyOverlap'] <= before['bodyOverlap']
            for key in ('nodes', 'paths', 'labels', 'tiny', 'clipped'):
                assert before[key] == after[key], key
            if moves['moved']:
                page.evaluate('keys=>gestures.verifyPlacement(keys)', moves['moved'])
                saved = page.evaluate('gestures.inspect().labels')
                for action, expected in [('undo', labels), ('redo', saved)]:
                    assert page.evaluate('FundsCanvasEditor.history.' + action + '()')
                    idle(page)
                    assert page.evaluate('gestures.inspect().labels') == expected
                page.evaluate('keys=>gestures.verifyPlacement(keys)', moves['moved'])
            for key in ['missing', 'invisible', 'outOfIndex', 'misplaced', 'missed']:
                if after[key]:
                    errors.append(('dense', key, len(after[key])))
        return errors
    page.evaluate('gestures.layout(false)')
    idle(page)
    for phase, added in [('opening', False), ('add', True), ('remove', False)]:
        if phase != 'opening':
            outcome = page.evaluate('([id,a])=>FundsCanvasEditor.membership.set([id],a)', [n + 1, added])
            assert outcome['ok'], outcome
            idle(page)
        page.evaluate('([n,a])=>auditCanvas(n,a)', [n, added])
        for i, scale in [(102, 1), (4, 1.25), (n // 2, 0.85), (n - 1, 1.5), (0, 1)]:
            page.evaluate(
                """([id,z])=>{
              const g=state.graph;
              g.zoomTo(z);
              g.focusItem(g.findById(id),false);
              applyGraphViewport(true);
              g.paint();
            }""",
                ['A' + str(i), scale],
            )
            idle(page)
            assert page.evaluate('id=>gestures.pickNode(id)', 'A' + str(i))
            label = f'{phase} A{i} {scale}'
            metrics = observe(page, label)
            for key in ('missing', 'invisible', 'outOfIndex', 'misplaced', 'missed', 'unmeasured'):
                if metrics[key]:
                    value = metrics[key]
                    errors.append((label, key, len(value) if isinstance(value, list) else value))
        if not args.base and phase != 'opening':
            report(phase=phase, stats=page.evaluate('canvasDelta'))
    return errors


def crossing(page, args):
    # Center the true long closing edge, not a fixture with invented routes.
    key = f'A{args.n - 1}=>A0'
    page.evaluate(
        """key=>{
      const g=state.graph,v=state.graphView,item=v.edgeItems.get(key);
      const p=v.edgeLabelGeometry.get(key)?.anchor || ptAtRatio(edgePts(item),.5);
      g.zoomTo(1.25);
      const at=g.getCanvasByPoint(p.x,p.y);
      g.translate(g.getWidth()/2-at.x,g.getHeight()/2-at.y);
      applyGraphViewport(true);
      g.paint();
    }""",
        key,
    )
    idle(page)
    metrics = observe(page, 'through ' + key)
    assert metrics['through'] and not any(
        metrics[k] for k in ['unmeasured', 'missing', 'invisible', 'missed', 'misplaced', 'outOfIndex']
    ), metrics
    target = page.evaluate(
        """key=>{
      const g=state.graph,v=state.graphView,item=v.edgeItems.get(key),c=g.get('canvas');
      const m=item.getModel(),r=c.get('el').getBoundingClientRect();
      const text=labelShapes(item).find(s=>s.get('name')==='text-shape' && s.get('visible')!==false);
      for (const id of [m.source,m.target]) {
        const b=g.findById(id).getKeyShape().getCanvasBBox();
        if (b.maxX>=0 && b.maxY>=0 && b.minX<g.getWidth() && b.minY<g.getHeight())
          throw Error('endpoint still visible');
      }
      const box=text.getCanvasBBox(),x=(box.minX+box.maxX)/2,y=(box.minY+box.maxY)/2;
      const hit=(x,y)=>c.getShape(x,y,{type:'mousemove',buttons:0})?.get('parent')?.get('item');
      if (hit(x,y)!==item || document.elementFromPoint(x+r.left,y+r.top)!==c.get('el'))
        throw Error('closing edge is not accessible');
      let ink=0,owned=0;
      const path=edgePts(item);
      for(let i=1;i<200;i++) {
        const p=ptAtRatio(path,i/200),q=g.getCanvasByPoint(p.x,p.y);
        if (q.x<2 || q.y<2 || q.x>g.getWidth()-2 || q.y>g.getHeight()-2 ||
            (q.x>=box.minX-3 && q.x<=box.maxX+3 && q.y>=box.minY-3 && q.y<=box.maxY+3)) continue;
        ink++;
        if (hit(q.x,q.y)===item) owned++;
      }
      return {point:[x+r.left,y+r.top],pathSamples:ink,owned,visibleText:text.attr('text')};
    }""",
        key,
    )
    report(edge=key, **target)
    page.mouse.click(*target['point'])
    page.wait_for_function('key=>state.graphView.selectedEdge===key', arg=key, timeout=15000)
    page.keyboard.press('Enter')
    if args.base:
        page.wait_for_function('edgeWorkspace?.rows.length===1')
        keys = page.evaluate('edgeWorkspace.rows.map(row=>String(row.id))')
    else:
        page.wait_for_function('ledgerLab.current?.rows.length===1')
        keys = page.evaluate('ledgerLab.current.rows.map(row=>String(row.id))')
    assert keys == [str(args.n)], keys
    report(drill=key, ids=keys)
    page.evaluate('closeDrawer()')
    assert target['owned'] > 0, target


def run(args):
    from app import main

    if not args.base:
        mount(main.app, reuse=args.reuse)
    server, thread, url, _ = serve(args.n, args.wasm, True)
    try:
        with sync_playwright() as pw:
            browser = pw.chromium.launch(executable_path=args.browser)
            page = browser.new_page(
                viewport={'width': args.width, 'height': args.height}, device_scale_factor=args.dpr
            )
            page.set_default_timeout(150000)
            errors = []
            page.on('pageerror', lambda error: errors.append(str(error)))
            for file in ['probe.js', 'gesture.js', 'check.js', 'coverage.js']:
                page.add_init_script(path=HERE / file)
            page.goto(url + ('/' if args.base else '/lab/'))
            page.wait_for_function(
                'n=>state.lastGraph?.nodes.length===n && !state.firstScreen && !layoutJob', arg=args.n
            )
            if args.base:
                page.evaluate('()=>{lab.reference=FundsGraphView.createIndex;}')
            else:
                page.wait_for_function("document.documentElement.dataset.canvasLab==='ready'")
            idle(page)
            failures = sweep(page, args)
            if args.through:
                crossing(page, args)
            page.evaluate('n=>auditCanvas(n,false)', args.n)
            assert not errors, errors
            browser.close()
            assert not failures, json.dumps(failures)
    finally:
        server.should_exit = True
        thread.join(15)


if __name__ == '__main__':
    cli = argparse.ArgumentParser()
    cli.add_argument('--wasm', type=Path, required=True)
    cli.add_argument('--n', type=int, default=8000)
    cli.add_argument('--base', action='store_true')
    cli.add_argument(
        '--through',
        action='store_true',
        help='check and drill a crossing with both endpoints outside the viewport',
    )
    cli.add_argument('--dense', action='store_true')
    cli.add_argument('--reuse', action='store_true')
    cli.add_argument('--width', type=int, default=1600)
    cli.add_argument('--height', type=int, default=1000)
    cli.add_argument('--dpr', type=int, choices=(1, 2), default=1)
    cli.add_argument('--browser', default='/usr/bin/chromium')
    args = cli.parse_args()
    if args.n < (32 if args.dense else 104):
        cli.error('Use at least 32 accounts in dense mode or 104 for the sweep.')
    with tempfile.TemporaryDirectory(prefix='canvas-coverage-') as tmp:
        os.environ['FUND_DATA_DIR'] = tmp
        run(args)
