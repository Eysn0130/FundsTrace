"""Use synthetic original CSV rows and verified two-ledger pairs on /lab/."""

import argparse
from datetime import datetime, timedelta
from decimal import Decimal
import os
from pathlib import Path
import sys
import tempfile

import httpx
from playwright.sync_api import sync_playwright

from lab import HERE, serve
from workbench import mount


def population(url, count, fan):
    sys.path.insert(0, str(HERE.parents[1] / 'tests'))
    from test_event_graph import pair, track
    from test_event_import import csv_rows
    from test_folder_evidence import preview, complete

    records = []
    totals = {}
    for i in range(count):
        key = 'Synthetic-%04d' % i
        amount = format(Decimal(i + 1) / 100, '.2f')
        unit = 'EUR' if i % 3 else 'CNY'
        totals[unit] = totals.get(unit, Decimal(0)) + Decimal(amount)
        date = datetime(2026, 7, 1) + timedelta(seconds=i)
        peer = 'SYN-B-%04d' % i if fan else 'SYN-B'
        for side, row in enumerate(pair(key, amount, currency=unit)):
            row.update(
                {
                    '记账顺序号': str(i + 1),
                    '交易时间': str(date),
                    '收款账号': peer,
                    '本方账号': peer if side else 'SYN-A',
                }
            )
            records.append(row)
    ground = {r['交易流水号']: (i + 2, r) for i, r in enumerate(records)}
    assert len(ground) == len(records)
    with httpx.Client(base_url=url, timeout=120) as client:
        view = preview(client, 1, [('synthetic-pairs.csv', csv_rows(records))], scope_bank=None)
        job = complete(client, 1, view, timeout=240)
        assert job['stage'] == 'done', job.get('message')
        expected = {}
        for page in range(1, (len(ground) + 499) // 500 + 1):
            response = client.get(
                '/api/flows', params=dict(case_id=1, granularity='observations', size=500, page=page)
            )
            response.raise_for_status()
            data = response.json()
            assert data['total'] == len(records), data['total']
            for row in data['rows']:
                source = ground.pop(row['trade_no'])
                assert row['amount'] == source[1]['交易金额'] and row['currency'] == source[1]['交易币种']
                expected[str(row['id'])] = source
        assert not ground and len(expected) == len(records)
        track(client, 1, [{'id': k} for k in expected])
    return expected, [{'amount': format(totals[k], '.2f'), 'currency': k} for k in sorted(totals)]


def check_record(page, key, expected):
    row_number, source = expected[key]
    page.locator(f'#labLedger tr[data-flow="{key}"] button').click()
    page.wait_for_function("state.ctx?.phase==='ready' || state.ctx?.phase==='error'")
    assert page.evaluate("state.ctx.phase==='ready'")
    assert page.evaluate("String(state.ctx.flowId)") == key
    button = page.locator(f'.ctx-record[data-id="{key}"],.ctx-peer-record[data-id="{key}"]').first
    with page.expect_response(
        lambda r: f'/record/{key}?' in r.url and 'check_only=true' not in r.url
    ) as response:
        button.click()
    original = response.value.json()['originals'][0]
    fields = {cell['header']: cell['value'] for cell in original['cells']}
    assert original['source_row'] == row_number, (key, original['source_row'], row_number)
    assert all(fields[k] == v for k, v in source.items()), (key, fields)
    page.wait_for_function(
        "s=>document.querySelector('#ctxDetailContent').innerText.includes(s)", arg=source['交易流水号']
    )
    page.click('#ctxDetailBack')
    page.click('#ctxClose')
    print('verified source row', row_number, 'for', key, flush=True)


def verify_all(page, expected):
    """Read every member under the active aggregate review, without copying its ticket."""
    keys = list(expected)
    seen = set()
    for offset in range(0, len(keys), 25):
        batch = keys[offset : offset + 25]
        records = page.evaluate(
            """async ids=>{
          const s=state.ctx, load=s.load, out=[];
          const current=()=>s.phase==='ready'&&s.load===load&&contextIsCurrent(s,s.context)&&contextEdgeIsCurrent(s);
          for(const id of ids){
            if(!current()) throw Error('stale before record');
            const record=await readContextRecord(s,id,undefined,{open:true});
            if(!current()) throw Error('stale after record');
            out.push([id,record.originals.map(o=>[o.filename,o.member_path,o.source_row,o.cells.map(c=>[c.header,c.value])])]);
          }
          return out;
        }""",
            batch,
        )
        assert [key for key, _ in records] == batch
        for key, originals in records:
            assert key not in seen and len(originals) == 1, key
            filename, member, position, cells = originals[0]
            row, source = expected[key]
            assert (filename, member, position) == ('目录原件.zip', 'synthetic-pairs.csv', row), (
                filename,
                member,
                position,
                row,
            )
            assert cells == [list(item) for item in source.items()], (
                key,
                len(cells),
                list(source),
                [c[0] for c in cells],
            )
            seen.add(key)
        if len(seen) % 25 == 0 or len(seen) == len(expected):
            print('checked every original field through', len(seen), flush=True)
    assert seen == set(expected)


def pages(page, expected, kind, count, fan):
    seen = set()
    refs = set()
    for n in range(1, (count + 49) // 50 + 1):
        ok = page.evaluate('([p,k])=>ledgerLab.current.read(p,k)', [n, kind])
        assert ok, page.locator('#labLedger p').inner_text()
        rows = page.evaluate('ledgerLab.current.rows')
        assert len(rows) == min(50, count - 50 * (n - 1))
        selector = '#edgeTbody tr[data-flow-id]' if kind == 'events' and not fan else '#labLedger tbody tr'
        assert page.locator(selector).count() == len(rows)
        for row in rows:
            group = [str(k) for k in row['observation_ids']]
            assert len(group) == (1 if kind == 'observations' else 2)
            assert not seen.intersection(group)
            assert str(row['id']) in group
            declarations = [expected[k][1] for k in group]
            reference = declarations[0]['跨账簿事件参考号']
            assert all(
                r['跨账簿事件参考号'] == reference
                and r['交易金额'] == row['amount']
                and r['交易币种'] == row['currency']
                for r in declarations
            )
            if kind == 'events':
                assert reference not in refs
                assert len({r['本方账号'] for r in declarations}) == 2
                refs.add(reference)
            seen.update(group)
        if kind == 'observations' and (n == 1 or n == (count + 49) // 50):
            check_record(page, str(rows[-1]['id']), expected)
        print(kind, n, 'complete', len(seen), flush=True)
    assert seen == set(expected)
    if kind == 'events':
        assert len(refs) == count


def run(args):
    from app import main

    if args.all_originals and (args.fan or args.events > 512):
        raise ValueError('all-originals needs one edge within the native 1024-member cap')
    mount(main.app)
    server, thread, url, _ = serve(0, args.wasm)
    try:
        expected, totals = population(url, args.events, args.fan)
        print('source population', len(expected), totals, flush=True)
        with sync_playwright() as pw:
            browser = pw.chromium.launch(executable_path=args.browser)
            page = browser.new_page(viewport={'width': 1600, 'height': 1000})
            page.set_default_timeout(90000)
            errors = []
            page.on('pageerror', lambda error: errors.append(str(error)))
            page.goto(url + '/lab/')
            page.wait_for_function("document.documentElement.dataset.canvasLab==='ready'")
            result = page.evaluate(
                """async fan=>{
              const g=state.lastGraph,e=g.edges[0];
              const item=state.graphView.edgeItems.get(edgeKey(e));
              if (fan) await showNodeDrawer(e.source,state.graph.findById(e.source));
              else await showEdgeDrawer(item.getModel(),item);
              return {count:g.edges.length,observations:g.funds.observation_count,
                funds:g.funds.totals,members:ledgerLab.current?.members,events:g.funds.confirmed_event_count};
            }""",
                args.fan,
            )
            members = result.pop('members', None)
            print('served projection', result, flush=True)
            assert members and len(members) == len(expected) and set(members) == set(expected)
            assert result['count'] == (args.events if args.fan else 1)
            assert result['events'] == args.events and result['observations'] == len(expected)
            assert result['funds'] == [dict(t, lower=t['amount'], upper=t['amount']) for t in totals]
            if not args.fan and len(expected) > 1024:
                requests = []
                page.on(
                    'request',
                    lambda req: requests.append(req.url) if req.url.endswith('/api/context/edge') else None,
                )
                page.click('#edgeReview')
                page.wait_for_function("document.body.innerText.includes('该关系超过单次核对上限')")
                assert not requests
                print('server limit respected, no partial review', len(expected), flush=True)
            if not args.fan and len(expected) <= 1024:
                with page.expect_response(lambda r: r.url.endswith('/api/context/edge')) as response:
                    page.click('#edgeReview')
                reply = response.value
                body = reply.request.post_data_json
                assert reply.ok and set(map(str, body['forward_ids'])) == set(expected)
                assert not body['reverse_ids']
                review = reply.json()
                assert {str(row['id']) for row in review['rows']} == set(expected)
                money = review['review']['directional_funds']['forward']
                assert money['totals'] == result['funds']
                assert money['count'] == dict(lower=args.events, upper=args.events)
                page.wait_for_function("state.ctx?.phase==='ready'")
                assert page.evaluate("state.ctx.data.rows.length") == len(expected)
                if args.all_originals:
                    verify_all(page, expected)
                page.click('#ctxClose')
                print('complete aggregate edge review', len(expected), flush=True)
            pages(page, expected, 'events', args.events, args.fan)
            pages(page, expected, 'observations', len(expected), args.fan)
            assert not errors, errors
            browser.close()
    finally:
        server.should_exit = True
        thread.join(15)


if __name__ == '__main__':
    cli = argparse.ArgumentParser()
    cli.add_argument('--events', type=int, default=501)
    cli.add_argument('--fan', action='store_true')
    cli.add_argument('--all-originals', action='store_true')
    cli.add_argument('--browser', default='/usr/bin/chromium')
    cli.add_argument('--wasm', type=Path, required=True)
    with tempfile.TemporaryDirectory(prefix='canvas-source-') as tmp:
        os.environ['FUND_DATA_DIR'] = tmp
        run(cli.parse_args())
