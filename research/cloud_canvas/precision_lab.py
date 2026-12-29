"""Preserve adjacent 64-bit IDs on the actual JSON, stream, frame and detail paths."""

import argparse
import os
from pathlib import Path
import tempfile

from playwright.sync_api import sync_playwright

from lab import serve
from workbench import mount

WIDE = [str(2**53), str(2**53 + 1), str(2**63 - 1)]


def run(args):
    from app import db, main

    mount(main.app, reader=args.reader)
    if args.reader:
        from reader_lab import OriginCopy, download

        origin = bytearray()
        main.app.add_middleware(OriginCopy, body=origin)
    server, thread, url, _ = serve(args.n, args.wasm, True)
    try:
        for i, key in enumerate(WIDE):
            db.x(
                """insert into flows(id,case_id,trade_no,trade_time,payer_account,payee_account,
                  self_account,amount,currency,summary) values (?,1,?,timestamp '2026-06-01',
                  'Wide-L','Wide-R','Wide-L',?,'EUR',?)""",
                [int(key), key, '0.0' + str(i + 1), 'Unchanged text ["x",' + key + ']'],
            )
            db.x('insert into tracked_flows(case_id,flow_id,canvas_id) values (1,?,0)', [int(key)])
        with sync_playwright() as pw:
            browser = pw.chromium.launch(executable_path=args.browser)
            page = browser.new_page(viewport={'width': 1600, 'height': 1000})
            page.set_default_timeout(90000)
            errors = []
            page.on('pageerror', lambda error: errors.append(str(error)))
            page.goto(url + '/lab/')
            page.wait_for_function("document.documentElement.dataset.canvasLab==='ready'")
            raw = page.evaluate("""async ()=>{
              const res=await fetch('/api/graph?case_id=1&canvas_id=0');
              return JSON.parse(await res.text()).edges.find(e=>e.source==='Wide-L').ids.map(String);
            }""")
            print('ordinary JSON.parse', raw, flush=True)
            assert raw != WIDE and len(set(raw)) < len(WIDE), raw
            for reload in (False, True):
                if reload:
                    page.evaluate('loadGraph(false,caseContext())')
                scene = page.evaluate("""()=>{
                  const idx=state.graphView.fullIndex,k=edgeKey({source:'Wide-L',target:'Wide-R'});
                  const item=state.graphView.edgeItems.get(k);
                  return {ids:idx.edgeByKey.get(k).ids,model:item.getModel().data.ids,
                    tracked:[...state.tracked].filter(id=>typeof id==='string').sort(),
                    amount:item.getModel().data.amount_totals};
                }""")
                assert scene == dict(
                    ids=WIDE, model=WIDE, tracked=WIDE, amount=[dict(currency='EUR', amount='0.06')]
                ), scene
            page.evaluate("""async ()=>{
              const e=state.graphView.edgeItems.get(edgeKey({source:'Wide-L',target:'Wide-R'}));
              await showEdgeDrawer(e.getModel(),e);
            }""")
            for kind in ('events', 'observations'):
                assert page.evaluate('mode=>ledgerLab.current.read(1,mode)', kind)
                rows = page.evaluate('ledgerLab.current.rows')
                assert sorted(r['id'] for r in rows) == WIDE
                for row in rows:
                    assert row['observation_ids'] == [row['id']]
                    assert row['summary'] == 'Unchanged text ["x",' + row['id'] + ']'
            status = page.evaluate(
                """async ids=>{
                const previous=ledgerLab.current;
                const response=await fetch('/api/flows/by-ids',{method:'POST',
                  ...jsonOpts({case_id:1,canvas_id:0,flow_ids:ids,page:1,size:50})});
                if(ledgerLab.current!==previous || previous.rows.length!==3) throw Error('lost source selection');
                return response.status;
            }""",
                [WIDE[1], str(2**53 + 2)],
            )
            assert status == 404, status
            print('mixed request with adjacent nonmember rejected by service', flush=True)
            page.locator(f'#labLedger tr[data-flow="{WIDE[1]}"] button').click()
            page.wait_for_function("state.ctx?.phase==='ready' || state.ctx?.phase==='error'")
            ctx = page.evaluate("""()=>[state.ctx.phase,state.ctx.flowId,state.ctx.data?.rows.map(r=>String(r.id)),
                   document.querySelector('#ctxStatus')?.innerText]""")
            assert ctx[0] == 'ready' and ctx[1] == WIDE[1] and set(ctx[2]) == set(WIDE), ctx
            stats = page.evaluate('canvasExact')
            assert stats['integers'] >= 6 and (stats['streams'] > 0) == (args.n + 2 >= 8000), stats
            print('exact scene, reload, events, observations and context', stats, flush=True)
            if args.reader:
                page.click('#ctxClose')
                page.evaluate('closeDrawer()')
                file = download(page, True, origin)
                offline = browser.new_context(offline=True, viewport={'width': 1600, 'height': 1000})
                try:
                    view = offline.new_page()
                    view.set_default_timeout(180000)
                    view.on('pageerror', lambda error: errors.append(str(error)))
                    view.set_content(file.read_text(), wait_until='load')
                    view.locator('#readGraph').click()
                    edge = view.evaluate(
                        """DATA.edges.find(m=>m.source==='Wide-L' && m.target==='Wide-R').data"""
                    )
                    assert edge['ids'] == WIDE and edge['amount_totals'] == [
                        dict(currency='EUR', amount='0.06')
                    ], edge
                    panel = view.locator('#graphReader')
                    for key in WIDE:
                        panel.locator('input').fill('#' + key)
                        assert panel.locator('li').count() == 1
                        row = panel.locator('li').first.text_content()
                        assert 'EUR 0.06' in row and '、'.join(WIDE) in row
                    panel.locator('input').fill('#' + str(2**53 + 2))
                    assert not panel.locator('li').count()
                    print(
                        'all three wide IDs, amount and adjacent negative lookup passed offline', flush=True
                    )
                finally:
                    offline.close()
            assert not errors, errors
            browser.close()
    finally:
        server.should_exit = True
        thread.join(15)


if __name__ == '__main__':
    cli = argparse.ArgumentParser()
    cli.add_argument('--wasm', type=Path, required=True)
    cli.add_argument('--reader', action='store_true')
    cli.add_argument('--n', type=int, default=12)
    cli.add_argument('--browser', default='/usr/bin/chromium')
    with tempfile.TemporaryDirectory(prefix='canvas-precision-') as tmp:
        os.environ['FUND_DATA_DIR'] = tmp
        run(cli.parse_args())
