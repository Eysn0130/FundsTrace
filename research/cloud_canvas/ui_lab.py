"""Hit real drawn labels and walk the served drawers using trusted input."""

import argparse
import json
import os
from pathlib import Path
import tempfile
import time

from playwright.sync_api import sync_playwright

from lab import HERE, serve, stop_service
from workbench import mount


def controls(page):
    result = page.evaluate("""()=>{
      const root=document.querySelector('#labLedger'),drawer=document.querySelector('#drawer');
      const box=drawer.getBoundingClientRect();
      const buttons=[...root.querySelectorAll('button[data-kind],button[data-next],button[data-prev]')];
      const sizes=buttons.map(b=>b.getBoundingClientRect());
      const overlap=sizes.some((a,i)=>sizes.slice(i+1).some(b=>
        a.left<b.right && a.right>b.left && a.top<b.bottom && a.bottom>b.top));
      return {body:document.documentElement.scrollWidth-innerWidth,
        drawer:document.querySelector('#drawerBody').scrollWidth-document.querySelector('#drawerBody').clientWidth,
        labels:buttons.map(b=>b.getAttribute('aria-label')||b.textContent),
        heights:sizes.map(b=>b.height),overlap,inside:sizes.every(r=>r.left>=box.left-1 && r.right<=box.right+1),
        mode:root.querySelector('[aria-pressed="true"]')?.dataset.kind,
        page:ledgerLab.current?.page,count:ledgerLab.current?.rows.length};
    }""")
    assert not result['overlap'] and result['inside'], result
    assert result['body'] <= 1 and result['drawer'] <= 1, result
    expected = 5 if page.locator('#drawer.account-detail').count() else 4
    assert len(result['heights']) == expected and min(result['heights']) >= 24 and all(result['labels']), (
        result
    )
    assert page.locator('#labLedger button.primary[aria-pressed=true]').count() == 1
    return result


def drawer(page, edge, shots, tag):
    point = page.evaluate(
        """edge=>{
      const graph=state.graph;
      const item=edge?state.graphView.edgeItems.get('A0=>A1'):graph.findById('A0');
      const shape=edge?labelShapes(item).find(v=>v.get('name')==='text-shape'):item.getKeyShape();
      const b=shape.getCanvasBBox(),x=(b.minX+b.maxX)/2,y=(b.minY+b.maxY)/2;
      const hit=graph.get('canvas').getShape(x,y,{type:'mousemove',buttons:0});
      if (hit?.get('parent')?.get('item')!==item) throw Error('missed drawn target');
      const c=graph.get('canvas').get('el').getBoundingClientRect();
      return [x+c.left,y+c.top];
    }""",
        edge,
    )
    page.mouse.click(*point)
    page.wait_for_function("document.activeElement===document.getElementById('graphContainer')")
    first = time.monotonic()
    page.keyboard.press('Enter')
    page.wait_for_function("ledgerLab.current?.rows.length===50")
    elapsed = (time.monotonic() - first) * 1000
    kind = 'edge' if edge else 'node'
    if shots:
        page.screenshot(path=shots / f'{tag}-{kind}.png')
    begin = controls(page)
    assert begin['mode'] == ('events' if edge else 'observations')
    assert begin['page'] == 1
    page.locator('#labLedger [data-next]').focus()
    page.keyboard.press('Enter')
    page.wait_for_function('ledgerLab.current?.page===2 && ledgerLab.current.rows.length>0')
    end = controls(page)
    assert end['count'] == (12 if edge else 13), end
    assert page.locator('#labLedger [data-next]').is_disabled()
    page.click('#labLedger [data-prev]')
    page.wait_for_function('ledgerLab.current?.page===1 && ledgerLab.current.rows.length===50')
    alternate = 'observations' if edge else 'events'
    page.locator(f'#labLedger [data-kind={alternate}]').press('Space')
    page.wait_for_function(
        "mode=>document.querySelector('#labLedger [aria-pressed=true]')?.dataset.kind===mode", arg=alternate
    )
    assert controls(page)['count'] == 50
    if shots:
        page.screenshot(path=shots / f'{tag}-{kind}-alternate.png')
    print(
        json.dumps(dict(view=tag, kind=kind, openMs=elapsed, controls=begin, last=end['count'])), flush=True
    )
    if not edge:
        page.locator('#labLedger [data-kind=relations]').press('Enter')
        page.wait_for_function(
            "ledgerLab.current.rows.length===2 && document.querySelector('#labLedger [data-relation]')"
        )
        listed = controls(page)
        assert listed['mode'] == 'relations' and listed['count'] == 2
        assert page.evaluate("""()=>{
          const rows=[...document.querySelectorAll('#labLedger tr[data-relation]')];
          return rows.length===2 && rows.every(row=>{
            const incoming=row.dataset.relation==='A143=>A0';
            const expected=incoming?['A143','A0']:['A0','A1'];
            const cells=[...row.cells].map(c=>c.textContent);
            return row.dataset.relation===expected.join('=>') && cells[1]===expected[0] && cells[2]===expected[1]
              && cells[4]===(incoming?'1':'62') && !!row.querySelector('button')
              && row.querySelector('button').getBoundingClientRect().height>=24 &&
              cells[3]===state.graphView.edgeItems.get(row.dataset.relation).getModel().fundsLabel;
          });
        }""")
        if shots:
            page.screenshot(path=shots / f'{tag}-relations.png')
        incoming_button = page.locator('#labLedger tr[data-relation="A143=>A0"] button')
        incoming_button.press('Space')
        page.wait_for_function("edgeWorkspace?.key==='A143=>A0' && ledgerLab.current?.rows.length===1")
        assert page.locator('#edgeTbody tr[data-flow-id="144"]').count() == 1
        print('incoming relation verified', tag, flush=True)
    page.click('#btnCloseDrawer')
    page.wait_for_function("!ledgerLab.current && !document.querySelector('#labLedger')")


def hub_drawer(page, n, added):
    """Reach an offscreen caption through actual incident rows after publication."""
    from interaction_lab import idle

    expected = {f'A{n - 1}=>A0': [str(n)], 'A0=>A1': ['1'] + ([str(n + 1)] if added else [])}
    expected.update({f'A0=>A{i}': [str(n + i)] for i in range(2, 502)})
    idle(page)
    page.evaluate('lab.camera()')
    idle(page)
    point = page.evaluate("""()=>{
      const g=state.graph,m=g.findById('A0').getModel(), p=g.getClientByPoint(m.x,m.y);
      if(!gestures.pickNode('A0')) throw Error('hub is not pickable');
      const item=state.graphView.edgeItems.get('A0=>A99');
      const text=labelShapes(item).find(s=>s.get('name')==='text-shape');
      const box=text?.getCanvasBBox();
      if(box && text.get('visible')!==false && box.minX<g.getWidth() && box.maxX>0 &&
          box.minY<g.getHeight() && box.maxY>0) throw Error('caption unexpectedly in view');
      return [p.x,p.y];
    }""")
    page.mouse.click(*point)
    page.wait_for_function("document.activeElement===document.getElementById('graphContainer')")
    page.keyboard.press('Enter')
    page.wait_for_function("ledgerLab.current?.rows.length===50")
    assert page.evaluate("nodeWorkspace?.account==='A0' && ledgerLab.current.members.length") == 502 + int(
        added
    )
    expected_order = sorted(expected, key=lambda k: min(map(int, expected[k])))
    expected_members = sorted((k for group in expected.values() for k in group), key=int)
    assert page.evaluate('ledgerLab.current.members') == expected_members
    page.locator('#labLedger [data-kind=relations]').press('Space')
    seen = set()
    target = None
    copies = 0
    for number in range(1, 12):
        if number > 1:
            page.locator('#labLedger [data-next]').press('Enter')
        page.wait_for_function(
            """p=>ledgerLab.current.page===p && document.querySelector(
          '#labLedger [data-kind=relations][aria-pressed=true]') &&
          document.querySelectorAll('#labLedger tr[data-relation]').length===(p===11?2:50)""",
            arg=number,
        )
        entries = page.evaluate("""()=>Array.from(document.querySelectorAll('#labLedger tr[data-relation]'),(tr,i)=>{
          const row=ledgerLab.current.rows[i], key=tr.dataset.relation, item=state.graphView.edgeItems.get(key);
          const button=tr.querySelector('button:enabled');
          const canonical=v=>JSON.stringify(v,(_,x)=>x && typeof x==='object' && !Array.isArray(x)
            ? Object.fromEntries(Object.keys(x).sort().map(k=>[k,x[k]])) : x);
          const model=item?.getModel();
          if (canonical(model?.data)!==canonical(row)) throw Error('different contents '+key);
          return [key,row.ids.map(String),tr.cells[1].textContent,tr.cells[2].textContent,
            tr.cells[3].textContent,edgeLabel(row),tr.cells[4].textContent,!!button,
            item?.getModel().data===row,parseFloat(getComputedStyle(tr.cells[3]).fontSize)];
        })""")
        assert [entry[0] for entry in entries] == expected_order[50 * (number - 1) : 50 * number]
        for entry in entries:
            key, ids, source, destination, caption, truth, count, active, same, size = entry
            assert key in expected and key not in seen and key == f'{source}=>{destination}', entry
            assert sorted(ids) == sorted(expected[key]) and count == str(len(ids)), entry
            copies += int(not same)
            assert active and size >= 10 and caption == truth and caption, entry
            if key == 'A0=>A99':
                target = number
            seen.add(key)
    assert seen == set(expected) and target
    assert page.evaluate("p=>ledgerLab.current.read(p,'relations')", target)
    denied = page.evaluate("""()=>{
      const key='A0=>A99',item=state.graphView.edgeItems.get(key),read=item.getModel;
      const trigger=document.querySelector('#labLedger tr[data-relation="A0=>A99"] button');
      const descriptor=Object.getOwnPropertyDescriptor(item,'getModel'),open=window.showEdgeDrawer;
      const model=read.call(item),data=model.data;
      let calls=0,denials=0;
      try{
        window.showEdgeDrawer=()=>{calls++;};
        for(const patch of [
          {data:{...data,ids:[0]}},{data:{...data,amount_totals:[]}},
          {data:{...data,funds:{...data.funds,totals:[]}}},
          {data:{...data,extra:'stale'}},{ids:[]},{source:model.target,target:model.source}
        ]){
          item.getModel=()=>({...model,...patch});
          trigger.click();
          if(calls) throw Error('accepted a stale relation');
          denials++;
        }
        item.getModel=()=>({...model,data:structuredClone(data)});
        trigger.click();
        if(calls!==1) throw Error('rejected an exact copy');
      } finally{
        window.showEdgeDrawer=open;
        if(descriptor) Object.defineProperty(item,'getModel',descriptor);
        else delete item.getModel;
      }
      return denials;
    }""")
    print('matching copied records', copies, 'denied conflicting models', denied, flush=True)
    page.locator('#labLedger tr[data-relation="A0=>A99"] button').press('Enter')
    page.wait_for_function("edgeWorkspace?.key==='A0=>A99' && ledgerLab.current?.rows.length===1")
    assert page.locator('#edgeTbody tr').get_attribute('data-flow-id') == str(n + 99)
    assert page.evaluate("ledgerLab.current.rows[0].amount") == '0.07'
    page.click('#btnCloseDrawer')
    page.wait_for_function('!ledgerLab.current')
    print('hub', n, added, 'all directed actions', len(seen), 'offscreen result', n + 99, flush=True)


def exercise_hub(args):
    from app import main
    from lab import seed_fan
    from interaction_lab import idle

    mount(main.app, reuse=True, all_tools=args.all_tools)
    server, thread, url, _ = serve(args.hub, args.wasm, True)
    try:
        seed_fan(args.hub, 500)
        with sync_playwright() as pw:
            browser = pw.chromium.launch(executable_path=args.browser)
            page = browser.new_page(viewport={'width': 1600, 'height': 1000})
            page.set_default_timeout(180000)
            errors = []
            page.on('pageerror', lambda error: errors.append(str(error)))
            for file in ['probe.js', 'check.js', 'gesture.js']:
                page.add_init_script(path=HERE / file)
            page.goto(url + '/lab/')
            page.wait_for_function("document.documentElement.dataset.canvasLab==='ready'")
            if args.all_tools:
                assert page.evaluate('auditWorkbenchTools()')
            page.evaluate('()=>{gestures.layout(false);lab.camera();}')
            idle(page)
            for step, added in enumerate([True, False], 1):
                receipt = page.evaluate(
                    '([id,add])=>FundsCanvasEditor.membership.set([id],add)', [args.hub + 1, added]
                )
                assert receipt['ok'], receipt
                idle(page)
                page.evaluate('([n,add])=>auditCanvas(n,add,500)', [args.hub, added])
                result = page.evaluate('canvasDelta')
                assert (
                    result['patches'] == step and result['dirtyEdges'] == 503 and not result['fallbacks']
                ), result
                hub_drawer(page, args.hub, added)
            assert not errors, errors
            browser.close()
    finally:
        stop_service(server, thread)


def run(args):
    from app import main, db

    mount(main.app, all_tools=args.all_tools)
    server, thread, url, _ = serve(144, args.wasm, True)
    shots = Path(tempfile.mkdtemp(prefix='canvas-shots-')) if args.capture else None
    if shots:
        print(shots, flush=True)
    try:
        # Include the ring's existing first observation plus 61 on that pair.
        db.x("""insert into flows(id,case_id,trade_no,trade_time,payer_account,payee_account,
                 self_account,amount,currency,summary)
                 select 1000+i,1,'UI-'||i,timestamp '2026-03-01'+i*interval 1 second,
                 'A0','A1','A0',0.01,'CNY','Synthetic row '||i from range(1,62) t(i)""")
        db.x("insert into tracked_flows(case_id,flow_id,canvas_id) select 1,id,0 from flows where id>1000")
        with sync_playwright() as pw:
            browser = pw.chromium.launch(executable_path=args.browser)
            for w, h, dpr in [(1600, 1000, 1), (1280, 720, 2)]:
                page = browser.new_page(viewport={'width': w, 'height': h}, device_scale_factor=dpr)
                page.set_default_timeout(45000)
                tag = f'{w}x{h}-{dpr}'
                errors = []
                page.on('pageerror', lambda err: errors.append(str(err)))
                page.on('console', lambda msg: errors.append(msg.text) if msg.type == 'error' else None)
                for filename in ['probe.js', 'gesture.js']:
                    page.add_init_script(path=HERE / filename)
                try:
                    page.goto(url + '/lab/')
                    page.wait_for_function("document.documentElement.dataset.canvasLab==='ready'")
                    if args.all_tools:
                        assert page.evaluate('auditWorkbenchTools()')
                    page.evaluate('()=>{gestures.layout(false);lab.camera();}')
                    page.wait_for_timeout(350)
                    drawer(page, True, shots, tag)
                    drawer(page, False, shots, tag)
                    page.click('#ribbonTab-view')
                    if page.locator('#btnDisplayActions').is_visible():
                        page.click('#btnDisplayActions')
                    button = page.get_by_role('button', name='避让重叠金额', exact=True)
                    button.wait_for()
                    bounds = button.bounding_box()
                    assert bounds and bounds['x'] >= 0 and bounds['x'] + bounds['width'] <= w + 1, bounds
                    assert button.evaluate('''el=>{
                      const r=el.getBoundingClientRect();
                      return [r.left+4,r.right-4].every(x=>[r.top+4,r.bottom-4].every(y=>
                        el.contains(document.elementFromPoint(x,y))));
                    }'''), bounds
                    if shots:
                        page.screenshot(path=shots / f'{tag}-placement.png')
                    button.press('Enter')
                    page.wait_for_function('!FundsCanvasEditor.history.status().busy')
                    assert not errors, errors
                except Exception:
                    if shots:
                        page.screenshot(path=shots / f'{tag}-failure.png')
                    raise
                finally:
                    page.close()
            browser.close()
    finally:
        stop_service(server, thread)


if __name__ == '__main__':
    cli = argparse.ArgumentParser()
    cli.add_argument('--wasm', type=Path, required=True)
    cli.add_argument('--browser', default='/usr/bin/chromium')
    cli.add_argument('--capture', action='store_true')
    cli.add_argument('--all-tools', action='store_true')
    cli.add_argument('--hub', type=int, help='test all 502 incident actions after each edit at this size')
    with tempfile.TemporaryDirectory(prefix='canvas-ui-') as tmp:
        os.environ['FUND_DATA_DIR'] = tmp
        args = cli.parse_args()
        if args.hub is not None:
            if not 502 <= args.hub <= 8001:
                cli.error('Use 502 to 8001 accounts for the full projection control.')
            exercise_hub(args)
        else:
            run(args)
