"""Synthetic observation membership, races, rival and original-row checks."""

import argparse
import json
import os
from pathlib import Path
import sys
import tempfile
import time

import httpx
from playwright.sync_api import sync_playwright

from lab import HERE, serve


def fixture(url):
    from app import db

    sys.path.insert(0, str(HERE.parents[1] / 'tests'))
    from test_event_graph import imported, pair, track

    with httpx.Client(base_url=url, timeout=90) as client:
        rows = imported(client, 1, pair('SYN-RIVAL', '37.41'))
        anchor = next(x['id'] for x in rows if x['raw_self_account'] == 'SYN-A')
        changed = imported(
            client,
            1,
            pair('SYN-OTHER-ONE', day='02')
            + pair('SYN-OTHER-TWO', day='03')
            + pair('SYN-RIVAL', '38.42', day='04')[:1],
        )
        rival = next(x['id'] for x in changed if x['amount'] == '38.42')
        track(client, 1, rows)
    # Disjoint source ranges. None participate in identity decisions.
    for i, count in enumerate([499, 500, 501, 501]):
        db.x(
            """insert into flows(id,case_id,trade_no,trade_time,payer_account,payee_account,
               self_account,amount,balance,currency,summary)
               select ?+i,1,'LAB-'||(?+i),timestamp '2026-08-01'+i*interval 1 second,
               ?,case when ? then 'Peer'||i else 'Target' end,?,case when i=1 then
               9999999999999999.99 else 0.01 end,null,case when i%2=0 then 'CNY' else 'EUR' end,
               'Observation '||(?+i) from range(1,?) t(i)""",
            [
                10000 + i * 1000,
                10000 + i * 1000,
                'Root' + str(i),
                i == 3,
                'Root' + str(i),
                10000 + i * 1000,
                count + 1,
            ],
        )
    db.x("insert into tracked_flows(case_id,flow_id,canvas_id) select 1,id,0 from flows where id>10000")
    db.x("insert into cases(name) values ('Second synthetic case')")
    return str(anchor), str(rival)


def open_edge(page, source, target='Target'):
    page.evaluate(
        """async ([source,target])=>{
      const item=state.graphView.edgeItems.get(edgeKey({source,target}));
      if (!item) throw Error('missing edge '+source+' '+target);
      await showEdgeDrawer(item.getModel(),item);
    }""",
        [source, target],
    )


def pages(page, i, count, mode):
    expected = {str(10000 + i * 1000 + j) for j in range(1, count + 1)}
    seen = set()
    elapsed = []
    for num in range(1, (count + 49) // 50 + 1):
        start = time.monotonic()
        ok = page.evaluate('([p,m])=>ledgerLab.current.read(p,m)', [num, mode])
        assert ok, page.locator('#labLedger p').inner_text()
        rows = page.evaluate('ledgerLab.current.rows')
        assert len(rows) == min(50, count - (num - 1) * 50)
        selector = '#edgeTbody tr[data-flow-id]' if mode == 'events' and i != 3 else '#labLedger tbody tr'
        assert page.locator(selector).count() == len(rows)
        for row in rows:
            key = str(row['id'])
            assert key in expected and key not in seen
            seen.add(key)
            offset = int(key) - 10000 - i * 1000
            assert row['payer_account'] == 'Root' + str(i)
            assert row['payee_account'] == ('Peer' + str(offset) if i == 3 else 'Target')
            assert row['amount'] == ('9999999999999999.99' if offset == 1 else '0.01')
            assert row['currency'] == ('EUR' if offset % 2 else 'CNY')
            assert row['balance'] is None and row['summary'] == 'Observation ' + key
            assert list(map(str, row['observation_ids'])) == [key]
        elapsed.append(round((time.monotonic() - start) * 1000, 1))
    assert seen == expected
    print(json.dumps(dict(kind=mode, count=count, fan=i == 3, ms=elapsed)), flush=True)


def relations(page):
    """Enumerate all 501 directed targets independently of index and wire order."""
    all_ids = {f'Root3=>Peer{i}': str(13000 + i) for i in range(1, 502)}
    seen = set()
    page.evaluate("()=>{window.retiredRelation=null;}")
    for num in range(1, 12):
        assert page.evaluate("n=>ledgerLab.current.read(n,'relations')", num), page.locator(
            '#labLedger p'
        ).inner_text()
        result = page.evaluate("""()=>{
          const items=[...document.querySelectorAll('#labLedger [data-relation]')];
          if (!window.retiredRelation) window.retiredRelation=items[0].querySelector('button');
          return items.map((tr,i)=>{
            const row=ledgerLab.current.rows[i],item=state.graphView.edgeItems.get(tr.dataset.relation);
            return [tr.dataset.relation,row.ids.map(String),Array.from(tr.cells,c=>c.textContent),
              item.getModel().fundsLabel,!!tr.querySelector('button:not(:disabled)')];
          });
        }""")
        assert len(result) == (50 if num <= 10 else 1)
        for key, ids, cells, label, active in result:
            assert key in all_ids and key not in seen and ids == [all_ids[key]], (key, ids)
            assert active and cells == ['查看流向', *key.split('=>'), label, '1'], (key, cells, label)
            seen.add(key)
    assert seen == set(all_ids)
    assert page.locator('#labLedger [data-next]').is_disabled()
    assert page.evaluate("""()=>{
      const before=ledgerLab.current;
      retiredRelation.click();
      window.retiredRelation=null;
      return ledgerLab.current===before && before.page===11 && !edgeWorkspace;
    }""")
    last = result[0][0]
    page.locator('#labLedger tr[data-relation] button').click()
    page.wait_for_function("key=>edgeWorkspace?.key===key && ledgerLab.current?.rows.length===1", arg=last)
    assert page.locator('#edgeTbody tr').get_attribute('data-flow-id') == all_ids[last]
    print('501 incident relationships, detached action and last edge verified', flush=True)


def races(page):
    result = page.evaluate("""async () => {
      const pager=ledgerLab.current, real=window.fetch;
      // Delay a genuine response after the network returns, even if aborted.
      let release,arrived;
      const gate=new Promise(r=>release=r), seen=new Promise(r=>arrived=r);
      let slow=true;
      window.fetch=async (url,opts)=>{
        if (!slow || !String(url).startsWith('/api/flows?')) return real(url,opts);
        slow=false;
        const r=await real(url,{...opts,signal:undefined});arrived();await gate;return r;
      };
      try {
        const old=pager.read(1);
        await seen;
        const newest=await pager.read(2);
        release();
        const prior=await old;
        return [prior,newest,pager.page,ledgerLab.stats.stale,ledgerLab.stats.aborted];
      } finally {window.fetch=real;release();}
    }""")
    assert result[:3] == [False, True, 2] and min(result[3:]) >= 1, result
    print('out of order', result, flush=True)
    result = page.evaluate("""async () => {
      const p=ledgerLab.current;
      const pending=p.read(3);
      closeDrawer();
      return [await pending,document.querySelector('#labLedger')===null,ledgerLab.current===null];
    }""")
    assert result == [False, True, True], result


def originals(page, anchor, rival):
    endpoints = page.evaluate(
        'id=>{const e=state.lastGraph.edges.find(e=>e.ids.map(String).includes(id));return [e.source,e.target]}',
        anchor,
    )
    open_edge(page, *endpoints)
    assert page.evaluate("ledgerLab.current.read(1,'observations')")
    assert anchor in page.evaluate('ledgerLab.current.members')
    page.locator(f'#labLedger tr[data-flow="{anchor}"] button').click()
    page.wait_for_function("state.ctx?.phase==='ready'")
    data = page.evaluate("""() => {
      const {rows,review}=state.ctx.data;
      return [review.pair.status,review.pair.candidate_ids.map(String),rows.map(r=>String(r.id)),
        review.directional_funds.forward.totals[0]];
    }""")
    assert data[0] == 'conflict' and rival in data[1] and rival in data[2] and data[3]['amount'] is None, data
    for key, amount in [(anchor, '37.41'), (rival, '38.42')]:
        button = page.locator(f'.ctx-record[data-id="{key}"],.ctx-peer-record[data-id="{key}"]').first
        with page.expect_response(
            lambda r: f'/record/{key}?' in r.url and 'check_only=true' not in r.url
        ) as response:
            button.click()
        record = response.value.json()
        original = record['originals'][0]
        fields = {cell['header']: cell['value'] for cell in original['cells']}
        assert (
            fields['交易金额'] == amount and fields['付款账号'] == 'SYN-A' and fields['收款账号'] == 'SYN-B'
        ), fields
        assert original['source_row'] == (2 if key == anchor else 6), original['source_row']
        page.wait_for_function(
            "a=>document.querySelector('#ctxDetailContent').innerText.includes(a)", arg=amount
        )
        page.click('#ctxDetailBack')
    page.click('#ctxClose')
    print('original rows, exact amounts, conflicting rival and unknown bound verified', flush=True)


def run(args):
    from app import main
    from workbench import mount

    mount(main.app)
    server, thread, url, _ = serve(0, args.wasm)
    try:
        anchor, rival = fixture(url)
        with sync_playwright() as pw:
            browser = pw.chromium.launch(executable_path=args.browser)
            page = browser.new_page(viewport={'width': 1600, 'height': 1000})
            errors = []
            page.on('pageerror', lambda e: errors.append(str(e)))
            page.set_default_timeout(60000)
            page.goto(url)
            page.wait_for_function('state.lastGraph?.edges.length>=504 && !state.firstScreen && !layoutJob')
            open_edge(page, 'Root2')
            assert page.evaluate('[edgeWorkspace.rows.length,edgeWorkspace.total]') == [500, 501]
            page.goto(url + '/lab/')
            page.wait_for_function("document.documentElement.dataset.canvasLab==='ready'")
            open_edge(page, 'Root2')
            print(page.locator('#labLedger p').inner_text(), flush=True)
            assert page.locator('#edgeTbody tr[data-flow-id]').count() == 50
            races(page)
            originals(page, anchor, rival)
            for i, count in enumerate([] if args.faults_only else [499, 500, 501, 501]):
                if i == 3:
                    page.evaluate("showNodeDrawer('Root3')")
                else:
                    open_edge(page, 'Root' + str(i))
                for mode in ['observations', 'events']:
                    pages(page, i, count, mode)
                if i == 3:
                    relations(page)
            page.add_script_tag(path=HERE / 'faults.js')
            print(page.evaluate("detailFailures()"), flush=True)
            assert not errors, errors
            browser.close()
    finally:
        server.should_exit = True
        thread.join(15)


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('--faults-only', action='store_true')
    parser.add_argument('--browser', default='/usr/bin/chromium')
    parser.add_argument('--wasm', type=Path, required=True)
    with tempfile.TemporaryDirectory(prefix='canvas-detail-') as folder:
        os.environ['FUND_DATA_DIR'] = folder
        run(parser.parse_args())
