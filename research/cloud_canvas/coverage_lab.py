"""Check the real clipped scene independently at many camera positions."""

import argparse
import json
import os
from pathlib import Path
import tempfile

from playwright.sync_api import sync_playwright

from interaction_lab import idle, report
from lab import HERE, serve, stop_service
from workbench import mount


def observe(page, phase):
    evidence = page.evaluate('canvasCoverage()')
    counters = {k: len(v) if isinstance(v, list) else v for k, v in evidence.items()}
    reasons = {k: v[:3] for k, v in evidence.items() if isinstance(v, list) and v}
    report(phase=phase, counts=counters, examples=reasons)
    return evidence


def raster(page, args, phase):
    if not args.ink:
        return None
    if args.shots:
        page.screenshot(path=args.shots / f'{phase}.png')
    metrics = page.evaluate((HERE / 'ink.js').read_text())
    lines = metrics.pop('words')
    report(phase=phase, ink=metrics)
    assert metrics['observerDifference'] == 0 and metrics['samples'] and metrics['lines'], metrics
    return lines


def legend_state(page):
    return page.evaluate("""()=>{
      const el=document.getElementById('legend'),r=el.getBoundingClientRect();
      const labels=Array.from(el.querySelectorAll('.lg'),item=>item.textContent);
      const key=el.querySelector('.lg'),size=parseFloat(getComputedStyle(key).fontSize)*r.width/el.offsetWidth;
      const visible=el.checkVisibility({opacityProperty:true,visibilityProperty:true}) &&
        r.left>=0 && r.top>=0 && r.right<=innerWidth && r.bottom<=innerHeight;
      return {labels,visible,size,position:[r.x,r.y,r.width,r.height],moved:!!el.style.translate};
    }""")


def check_sibling(page, before):
    """Independent check for a visible sibling which still permits a G6 hit."""
    control = page.evaluate("""async()=>{
      const g=state.graph,el=g.get('canvas').get('el'),surface=el.getBoundingClientRect();
      const key=g.findById('A0').getKeyShape().getCanvasBBox();
      const left=surface.left+(key.minX+key.maxX)/2-5,top=surface.top+(key.minY+key.maxY)/2-5;
      const prior=await auditVisibleFrame();
      const host=document.createElement('div'),cover=document.createElement('span');
      host.className='graph-status-stack';
      host.style.display='contents';
      cover.id='testStatus';cover.textContent='X';
      cover.style.cssText='position:fixed;z-index:10000;width:10px;height:10px;padding:0;pointer-events:none;';
      cover.style.left=left+'px';cover.style.top=top+'px';
      host.append(cover);document.body.append(host);
      try {
        const visual=await auditVisibleFrame();
        cover.style.pointerEvents='auto';
        const pointer=await auditVisibleFrame();
        return {prior:prior.overlays,visual:visual.overlays,blocked:pointer.blocked,
          nativeSame:prior.hits===visual.hits && prior.hits===pointer.hits,
          through:JSON.stringify(prior.blocked)===JSON.stringify(visual.blocked)};
      }finally{host.remove();}
    }""")
    assert control['nativeSame'] and control['through'], control
    wanted = ['body', 'A0', 'testStatus']
    assert wanted in control['visual'] and wanted in control['blocked'], control
    assert sorted(row[1:] for row in control['prior'] if row[2] in ('legend', 'graphMinimapPanel')) == sorted(
        before['overlayBodies'] + before['overlayText']
    )
    report(overlayControl=control)


def require_legend(page, previous, view, phase):
    current = legend_state(page)
    report(legend=phase, state=current)
    assert current['visible'] and previous['labels'] == current['labels'] and all(current['labels'])
    targets = page.evaluate("""()=>{
      const host=document.getElementById('graphMinimapPanel');
      const buttons=Array.from(host.querySelectorAll('.minimap-capsule button'));
      return {moved:!!host.style.translate,buttons:buttons.map(b=>{
        const r=b.getBoundingClientRect(),x=(r.left+r.right)/2,y=(r.top+r.bottom)/2;
        const target=document.elementFromPoint(x,y);
        return [b.id,b.contains(target),r.width,r.height];
      })};
    }""")
    assert [row[0] for row in targets['buttons']] == [
        'btnMinimapToggle',
        'btnMinimapZoomOut',
        'minimapZoomValue',
        'btnMinimapZoomIn',
        'btnMinimapFit',
    ]
    assert all(hit and w >= 16 and h >= 16 for _, hit, w, h in targets['buttons']), targets
    report(controls=phase, **targets)
    if phase == 'undo':
        assert not targets['moved']
        assert current == previous, current
        return
    assert not any(view[k] for k in ('overlayText', 'overlayBodies', 'blockedCenters')), view
    assert not view['overlayPaths'], view
    frame = page.evaluate('auditVisibleFrame()')
    assert not frame['overlays'] and not frame['blocked'], frame
    assert current['size'] + 0.05 >= previous['size'], current
    if current['moved']:
        assert current['size'] >= 11.9, current


def check_retirement(page, prior):
    if page.evaluate("!!document.querySelector('#graphMinimapPanel').style.translate"):
        # Two consecutive real presses must reach the same physical button.
        plus = page.locator('#btnMinimapZoomIn')
        at = plus.bounding_box()
        zoom = page.evaluate('state.graph.getZoom()')
        for _ in range(2):
            page.mouse.click(at['x'] + at['width'] / 2, at['y'] + at['height'] / 2)
            page.wait_for_function('z=>state.graph.getZoom()>z', arg=zoom)
            idle(page)
            zoom = page.evaluate('state.graph.getZoom()')
            assert plus.bounding_box() == at, (at, plus.bounding_box())
        raised = zoom
        minus = page.locator('#btnMinimapZoomOut')
        minus_at = minus.bounding_box()
        minus.focus()
        page.mouse.move(8, 8)
        for key in ('Enter', 'Space'):
            assert minus.evaluate('el=>document.activeElement===el')
            await_zoom = zoom
            page.keyboard.press(key)
            page.wait_for_function('z=>state.graph.getZoom()<z', arg=await_zoom)
            idle(page)
            zoom = page.evaluate('state.graph.getZoom()')
            assert minus.bounding_box() == minus_at, (minus_at, minus.bounding_box())
        page.locator('#graphContainer').focus()
        idle(page)
        assert not page.evaluate("document.querySelector('#graphMinimapPanel').style.translate")
        assert legend_state(page) == prior
        report(repeatedZoom=raised, keyboardZoom=zoom, retiredOnBlur=True)
        return
    if not legend_state(page)['moved']:
        return
    changed = page.evaluate("""()=>{
      const g=state.graph,matrix=()=>JSON.stringify(g.get('group').getMatrix());
      const before=matrix();
      g.translate(17,21);
      return before!==matrix();
    }""")
    idle(page)
    retired = legend_state(page)
    assert changed and retired == prior, retired
    report(retiredOnPan=True)


def sweep(page, args):
    n = args.n
    errors = []
    if args.dense:
        page.evaluate('gestures.layout(true)')
        idle(page)
        before = observe(page, 'dense')
        prior = legend_state(page) if args.require_clear else None
        if args.require_clear:
            check_sibling(page, before)
        ink = page.evaluate('gestures.clearance()')
        report(beforeStrokes=ink['hits'])
        lines = raster(page, args, 'dense')
        if not args.base:
            measured = None
            if args.placements:
                measured = page.evaluate('count=>measureClearance(count)', args.placements)
                report(placement=measured)
            labels = page.evaluate('gestures.inspect().labels')
            moves = page.evaluate('regional=>arrangeCanvasLabels({regional})', args.regional)
            idle(page)
            after = observe(page, 'placed')
            placed = page.evaluate('gestures.clearance()')
            report(planner=moves, afterStrokes=placed['hits'])
            if args.require_clear:
                require_legend(page, prior, after, 'placed')
            assert lines == raster(page, args, 'placed')
            assert ink['texts'] == placed['texts']
            assert set(placed['hits']).issubset(ink['hits'])
            assert after['overlap'] <= before['overlap'] and after['bodyOverlap'] <= before['bodyOverlap']
            for key in ('nodes', 'paths', 'labels', 'tiny', 'clipped'):
                assert before[key] == after[key], key
            if moves['moved']:
                page.evaluate('keys=>gestures.verifyPlacement(keys)', moves['moved'])
                saved = page.evaluate('gestures.inspect().labels')
                if measured is not None:
                    actual = page.evaluate(
                        'keys=>keys.map(key=>key+"@"+state.edgeLabelPos[key])', moves['moved']
                    )
                    assert actual == measured['selected'], (actual, measured['selected'])
                for action, expected in [('undo', labels), ('redo', saved)]:
                    assert page.evaluate('FundsCanvasEditor.history.' + action + '()')
                    idle(page)
                    assert page.evaluate('gestures.inspect().labels') == expected
                    assert lines == raster(page, args, action)
                    if args.require_clear:
                        require_legend(page, prior, observe(page, action + '-coverage'), action)
                    if args.ink and not args.regional:
                        stats = page.evaluate('window.placementTravel')
                        report(action=action, travel=stats)
                        assert stats['drawn'] == (1 if action == 'undo' else 2), stats
                page.evaluate('keys=>gestures.verifyPlacement(keys)', moves['moved'])
            if args.require_clear:
                check_retirement(page, prior)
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
      const pick=(x,y)=>c.getShape(x,y,{type:'mousemove',buttons:0});
      const owner=shape=>shape?.get('parent')?.get('item');
      const hit=(x,y)=>owner(pick(x,y));
      if (hit(x,y)!==item || document.elementFromPoint(x+r.left,y+r.top)!==c.get('el'))
        throw Error('closing edge is not accessible');
      let ink=0,owned=0,strokePoint;
      const path=edgePts(item),shape=item.getKeyShape(),misses=[],other=[];
      const test=document.createElement('canvas').getContext('2d');
      const curve=new Path2D();
      for (const [op,...v] of shape.attr('path')) {
        const fn={M:'moveTo',L:'lineTo',Q:'quadraticCurveTo',C:'bezierCurveTo'}[op];
        if (!fn) throw Error('unmeasured command '+op);
        curve[fn](...v);
      }
      test.lineWidth=Math.max(1,Number(shape.attr('lineWidth'))||1);
      for(let i=1;i<200;i++) {
        const p=ptAtRatio(path,i/200),q=g.getCanvasByPoint(p.x,p.y);
        if (q.x<2 || q.y<2 || q.x>g.getWidth()-2 || q.y>g.getHeight()-2 ||
            (q.x>=box.minX-3 && q.x<=box.maxX+3 && q.y>=box.minY-3 && q.y<=box.maxY+3)) continue;
        ink++;
        const winner=pick(q.x,q.y),actual=owner(winner);
        if (!test.isPointInStroke(curve,p.x,p.y)) throw Error('sample not on stroke '+i);
        if (actual===item) {
          owned++;
          // The physical press can be rounded by compatibility mouse events.
          // Require a free 1px neighborhood and canvas DOM ownership as well.
          const near=[[-1,-1],[-1,1],[1,-1],[1,1]];
          if (!strokePoint && winner===shape && near.every(([dx,dy])=>pick(q.x+dx,q.y+dy)===shape)
              && document.elementFromPoint(r.left+q.x,r.top+q.y)===c.get('el'))
            strokePoint=[r.left+q.x,r.top+q.y];
          continue;
        }
        const m=actual?.getModel(),record={i,x:q.x,y:q.y,direct:shape.isHit?.(p.x,p.y)};
        if (!actual) misses.push(record);
        else {
          const b=winner.getCanvasBBox(),node=m.source===undefined;
          const bounded=q.x>=b.minX && q.y>=b.minY && q.x<=b.maxX && q.y<=b.maxY;
          const direct=!!winner.isHit?.(p.x-(node?m.x:0),p.y-(node?m.y:0));
          const visible=winner.get('visible')!==false && actual.getContainer().get('visible')!==false;
          other.push({...record,id:node?m.id:edgeKey(m),shape:winner.get('name'),bounded,
            confirmed:visible && direct && bounded});
        }
      }
      return {point:[x+r.left,y+r.top],pathSamples:ink,owned,misses,other,strokePoint,visibleText:text.attr('text')};
    }""",
        key,
    )
    report(edge=key, **target)
    assert all(o['confirmed'] for o in target['other']), target
    assert target.get('strokePoint'), 'no open path target'
    page.mouse.click(*target['strokePoint'])
    page.wait_for_function('key=>state.graphView.selectedEdge===key', arg=key, timeout=15000)
    page.keyboard.press('Escape')
    page.wait_for_function('!state.graphView.selectedEdge', timeout=15000)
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
    assert target['owned'] > 0 and not target['misses'], target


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
            if args.placements:
                page.add_init_script(path=HERE / 'placement_cost.js')
            if args.light:
                page.add_init_script("""if(location.protocol==='http:')localStorage.setItem('fund_appearance',
                  JSON.stringify({version:1,theme:'light',accent:'blue',translucency:false}));""")
            page.goto(url + ('/' if args.base else '/lab/'))
            page.wait_for_function(
                'n=>state.lastGraph?.nodes.length===n && !state.firstScreen && !layoutJob', arg=args.n
            )
            if args.base:
                page.evaluate('()=>{lab.reference=FundsGraphView.createIndex;}')
            else:
                page.wait_for_function("document.documentElement.dataset.canvasLab==='ready'")
            idle(page)
            assert page.evaluate('graphTheme()') == ('light' if args.light else 'dark')
            if args.through_only:
                failures = []
                page.evaluate('dense=>gestures.layout(dense)', args.dense)
                idle(page)
            else:
                failures = sweep(page, args)
            if args.through or args.through_only:
                crossing(page, args)
            page.evaluate('n=>auditCanvas(n,false)', args.n)
            assert not errors, errors
            browser.close()
            assert not failures, json.dumps(failures)
    finally:
        stop_service(server, thread)


if __name__ == '__main__':
    cli = argparse.ArgumentParser()
    cli.add_argument('--wasm', type=Path, required=True)
    cli.add_argument('--n', type=int, default=8000)
    cli.add_argument('--base', action='store_true')
    cli.add_argument(
        '--through-only', action='store_true', help='focus just the closing edge on the opening graph'
    )
    cli.add_argument(
        '--through',
        action='store_true',
        help='check and drill a crossing with both endpoints outside the viewport',
    )
    cli.add_argument('--dense', action='store_true')
    cli.add_argument(
        '--require-clear',
        action='store_true',
        help='Require uncluttered label and node regions after explicit placement',
    )
    cli.add_argument(
        '--placements', type=int, default=0, help='compare the measured Wasm and exhaustive plans'
    )
    cli.add_argument('--light', action='store_true')
    cli.add_argument(
        '--regional', action='store_true', help='retain the original G6 regional redraw for placement'
    )
    cli.add_argument(
        '--ink', action='store_true', help='compare filled glyphs with their backdrops, dense only'
    )
    cli.add_argument('--capture', action='store_true', help='keep dense screenshots in temporary storage')
    cli.add_argument('--reuse', action='store_true')
    cli.add_argument('--width', type=int, default=1600)
    cli.add_argument('--height', type=int, default=1000)
    cli.add_argument('--dpr', type=int, choices=(1, 2), default=1)
    cli.add_argument('--browser', default='/usr/bin/chromium')
    args = cli.parse_args()
    if args.require_clear and (not args.dense or args.base or args.through_only):
        cli.error('Use the candidate dense placement fixture to check control coverage.')
    if args.placements and (args.base or not args.dense or args.through_only or args.placements < 1):
        cli.error('Use a positive --placements count on the candidate dense camera.')
    args.ink = args.ink or args.capture
    if args.ink and (not args.dense or args.through_only):
        cli.error('Use --dense to measure glyphs.')
    args.shots = Path(tempfile.mkdtemp(prefix='canvas-ink-')) if args.capture else None
    if args.shots:
        report(shots=str(args.shots))
    if args.n < (32 if args.dense else 104):
        cli.error('Use at least 32 accounts in dense mode or 104 for the sweep.')
    with tempfile.TemporaryDirectory(prefix='canvas-coverage-') as tmp:
        os.environ['FUND_DATA_DIR'] = tmp
        run(args)
