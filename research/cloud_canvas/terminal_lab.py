"""Prove membership and source details for nodes whose payments have no graph edge."""

import argparse
import csv
import io
from datetime import datetime, timedelta
from decimal import Decimal
import json
import os
from pathlib import Path
import sys
import tempfile
import time

import httpx
from playwright.sync_api import sync_playwright

from lab import HERE, serve, stop_service
from workbench import mount


def emit(**data):
    print(json.dumps(data, ensure_ascii=False), flush=True)


def fixture(url, count):
    sys.path.insert(0, str(HERE.parents[1] / 'tests'))
    from test_counterparty_terminals import statement, HEADER
    from test_source_ledger import add_source
    from test_unknown_direction_source import unknown
    from test_native_bank_observations import upload_bytes
    from test_event_graph import track

    a, b, c = ('622200009876000' + str(i) for i in (1, 2, 3))
    rows, declared = [], {}

    def add(own, other, name, sign, amount, unit, tag):
        instant = datetime(2026, 2, 17, 12) + timedelta(seconds=len(rows))
        source = [str(instant), own, '合成' + own[-1], other, name, sign, amount, unit, tag]
        declared[tag] = (len(rows) + 2, dict(zip(HEADER.split(','), source, strict=True)))
        rows.append(source)

    for i in range(count):
        add(
            a,
            '',
            '',
            ('进', '出')[i % 2],
            format(Decimal(i + 1) / 100, '.2f'),
            ('CNY', 'EUR')[i % 2],
            'SYN-SINGLE-%04d' % i,
        )
    add(a, b, '合成2', '出', '10.01', 'CNY', 'SYN-OUT')
    add(a, b, '合成2', '进', '0.02', 'EUR', 'SYN-IN')
    add(a, '', '仅有名称', '出', '0.08', 'CNY', 'SYN-NAME')
    add(c, '', '', '进', '1.27', 'CNY', 'SYN-ONLY')
    add(a, '', '', '出', '8.88', 'CNY', 'SYN-UNTRACKED')
    loose = [unknown(), unknown('0.00', 交易时间='2026-01-01 10:01:00')]
    with httpx.Client(base_url=url, timeout=150) as client:
        add_source(client, 1, statement(*rows), 'synthetic-terminal.csv', timeout=240)
        raw, name = upload_bytes(loose)
        originals = list(csv.DictReader(io.StringIO(raw.decode('utf-8-sig'))))
        assert len(originals) == len(loose)
        declared_unknown = {row['交易流水号']: (i + 2, row) for i, row in enumerate(originals)}
        add_source(client, 1, raw, name, timeout=120)
        actual = []
        total = len(rows) + len(loose)
        for i in range((total + 499) // 500):
            res = client.get(
                '/api/flows', params=dict(case_id=1, granularity='observations', page=i + 1, size=500)
            )
            res.raise_for_status()
            value = res.json()
            assert value['total'] == total, (value['total'], total)
            actual += value['rows']
        accounts = {}
        expected = {}
        untracked = []
        for row in actual:
            key = str(row['id'])
            assert key not in expected
            tag = row['summary']
            if row.get('trade_no') in declared_unknown:
                pos, source = declared_unknown.pop(row['trade_no'])
                assert (
                    row['amount'] == source['交易金额']
                    and not row['payer_account']
                    and not row['payee_account']
                )
                assert (
                    row['source_ledger']['direction'] == 'unknown'
                    and row['raw_self_account'] == 'SYN-UNORIENTED'
                )
                assert row['source_ledger']['economic_effect'] == (
                    'unknown' if row['amount'] == '12.34' else 'no_movement'
                )
                owner = 'unknown'
                who = [owner]
                tag = row['trade_no']
                assert accounts.setdefault(owner, row['self_account']) == row['self_account']
            else:
                pos, source = declared.pop(tag)
                assert (row['amount'], row['currency']) == (source['交易金额'], source['交易币种'])
                if tag == 'SYN-UNTRACKED':
                    untracked.append(key)
                    continue
                own = source['本方账号']
                owner = 'only' if own == c else 'mixed'
                other = source['对方账号']
                source_number, target_number = (own, other) if source['收付标志'] == '出' else (other, own)
                for side, number in [('payer', source_number), ('payee', target_number)]:
                    endpoint = row[side + '_account']
                    if number:
                        assert (row.get('raw_' + side + '_account') or endpoint) == number
                        label = {a: 'mixed', b: 'reverse', c: 'only'}[number]
                        assert endpoint and accounts.setdefault(label, endpoint) == endpoint
                    else:
                        assert not endpoint, (tag, side, endpoint)
                who = [owner, 'reverse'] if other else [owner]
            expected[key] = dict(
                tag=tag,
                origin=pos,
                fields=source,
                who=who,
                row=[row[k] for k in ('payer_account', 'payee_account', 'amount', 'currency', 'summary')],
            )
        assert not declared and not declared_unknown and len(untracked) == 1
        assert len(set(accounts.values())) == 4 and len(expected) == total - 1
        track(client, 1, [{'id': key} for key in expected])
    return accounts, expected


def audit(page, accounts, expected):
    graph = page.evaluate("""()=>{
      const data=state.lastGraph,v=state.graphView,g=state.graph;
      const node=n=>[n.account,n.terminal_subtotals,n.source_ledger,n.name_leaf,
        n.in_amt,n.out_amt,n.in_totals,n.out_totals,n.in_cnt,n.out_cnt];
      const edge=e=>[e.source,e.target,e.ids.map(String),e.amount_totals];
      const negative=data.nodes.map(n=>{
        const keys=[...(v.fullIndex.incidentEdges.get(n.account)||[])];
        return [n.account,[...new Set(keys.flatMap(key=>v.fullIndex.edgeByKey.get(key).ids.map(String)))]];
      });
      return {members:data.tracked_ids.map(String),local:[...state.tracked].map(String),
        links:data.edges.map(edge),nodes:data.nodes.map(node),
        drawnNodes:g.getNodes().map(item=>node(item.getModel().data)),
        drawnEdges:g.getEdges().map(item=>edge(item.getModel().data)),
        indexedNodes:[...v.fullIndex.nodeById.values()].map(node),
        indexedEdges:[...v.fullIndex.edgeByKey.values()].map(edge),negative};
    }""")
    for name in ('local', 'members'):
        assert len(graph[name]) == len(expected) and set(graph[name]) == set(expected)
    for projection in ('drawn', 'indexed'):
        for kind, source in [('Nodes', 'nodes'), ('Edges', 'links')]:
            actual = graph[projection + kind]
            assert sorted(actual) == sorted(graph[source]), (projection, kind)
    nodes = {row[0]: row[1:] for row in graph['nodes']}
    assert len(nodes) == len(graph['nodes']) == 5 and len(graph['links']) == 3
    (leaf,) = set(nodes) - {value for kind, value in accounts.items() if kind != 'leaf'}
    assert nodes[leaf][2]['own_account'] == accounts['mixed']
    assert accounts.setdefault('leaf', leaf) == leaf
    assert nodes[accounts['unknown']][3:5] == ['0.00', '0.00']
    unknown = [r for r in expected.values() if r['who'] == ['unknown']]
    assert nodes[accounts['unknown']][1] == dict(
        count=len(unknown), unknown_effect_count=sum(r['fields']['交易金额'] == '12.34' for r in unknown)
    )
    tagged = {row['tag']: key for key, row in expected.items()}
    named = expected[tagged['SYN-NAME']]['who']
    if 'leaf' not in named:
        named.append('leaf')
    endpoints = {
        tagged[tag]: (accounts[src], accounts[dst])
        for src, dst, tag in [
            ('mixed', 'reverse', 'SYN-OUT'),
            ('reverse', 'mixed', 'SYN-IN'),
            ('mixed', 'leaf', 'SYN-NAME'),
        ]
    }
    assert {(src, dst, tuple(ids)) for src, dst, ids, _ in graph['links']} == {
        (src, dst, (key,)) for key, (src, dst) in endpoints.items()
    }
    for _, _, (key,), amounts in graph['links']:
        r = expected[key]['fields']
        assert amounts == [dict(currency=r['交易币种'], amount=r['交易金额'])]
    # The old edge-only calculation is a negative control, including the
    # mixed account's original three IDs when all five single rows are present.
    old = dict(graph['negative'])
    for kind, a in accounts.items():
        incident = {key for key, ends in endpoints.items() if a in ends}
        assert set(old[a]) == incident and len(old[a]) == len(incident)
        if kind in ('mixed', 'only', 'unknown'):
            assert len(incident) == (3 if kind == 'mixed' else 0)
            assert len(incident) < sum(kind in r['who'] for r in expected.values())
    balances = {a: {'in': {}, 'out': {}} for a in nodes}
    counts = {a: {'in': 0, 'out': 0} for a in nodes}
    for key, record in expected.items():
        if record['who'] == ['unknown']:
            continue
        raw = record['fields']
        if key in endpoints:
            src, dst = endpoints[key]
        else:
            own = accounts[record['who'][0]]
            src, dst = (own, None) if raw['收付标志'] == '出' else (None, own)
        for direction, side in [('out', src), ('in', dst)]:
            if not side:
                continue
            unit = raw['交易币种']
            totals = balances[side][direction]
            totals[unit] = totals.get(unit, Decimal(0)) + Decimal(raw['交易金额'])
            counts[side][direction] += 1
    for kind, a in accounts.items():
        for offset, direction in enumerate(('in', 'out')):
            totals = balances[a][direction]
            wanted = [
                dict(currency=unit, amount=format(value, '.2f')) for unit, value in sorted(totals.items())
            ]
            assert nodes[a][5 + offset] == wanted, (kind, direction, nodes[a][5 + offset], wanted)
            assert nodes[a][7 + offset] == counts[a][direction], (
                kind,
                direction,
                nodes[a][7 + offset],
                counts[a][direction],
            )
    for kind in ('mixed', 'only'):
        lines = nodes[accounts[kind]][0]
        declared = {}
        for row in expected.values():
            if kind not in row['who'] or len(row['who']) > 1:
                continue
            payer, payee, amount, unit, _ = row['row']
            key = ('out' if payer else 'in', unit)
            declared[key] = declared.get(key, Decimal(0)) + Decimal(amount)
        assert sum(line['cnt'] for line in lines) == sum(r['who'] == [kind] for r in expected.values())
        assert {
            (line['direction'], t['currency']): Decimal(t['amount'])
            for line in lines
            for t in line['amount_totals']
        } == declared, lines
    emit(
        links=len(graph['links']),
        tracked=len(expected),
        nodes=len(nodes),
        incidentOnly={
            kind: [len(old[a]), sum(kind in r['who'] for r in expected.values())]
            for kind, a in accounts.items()
            if kind in ('mixed', 'only', 'unknown')
        },
        mixed={
            d: {k: format(v, '.2f') for k, v in values.items()}
            for d, values in balances[accounts['mixed']].items()
        },
        only=nodes[accounts['only']][0],
        unknown=nodes[accounts['unknown']][1],
    )


def open_node(page, account):
    return page.evaluate(
        """async account=>{
      await showNodeDrawer(account,state.graph.findById(account));
      return {ids:ledgerLab.current?.members||[],rows:ledgerLab.current?.rows?.length||0,
        phase:nodeWorkspace.phase,notice:document.querySelector('#labLedger p')?.textContent};
    }""",
        account,
    )


def check_unoriented(page, key, wanted):
    row = page.locator(f'#labLedger tr[data-flow="{key}"]')
    trigger = row.locator('button')
    context = page.request.get(
        f"{page.url.split('/lab/')[0]}/api/context/{key}?case_id=1&canvas_id=0&review=true&x=5"
    )
    assert context.status == 422 and '该侧账号缺失' in context.json()['detail'], context.status
    with page.expect_response(lambda res: f'/lab/unoriented/{key}?' in res.url) as pending:
        trigger.click()
    response = pending.value
    assert response.ok, (response.status, response.text()[:170])
    assert response.headers.get('cache-control') == 'no-store'
    original = response.json()
    pos = wanted['origin']
    assert original['flow_id'] == key
    assert (original['filename'], original['source_row'], original['member_path']) == (
        'native.csv',
        pos,
        'table.csv',
    )
    source = list(wanted['fields'].items())
    assert [(x['column'], x['header'], x['value']) for x in original['cells']] == [
        (i, *pair) for i, pair in enumerate(source, 1)
    ]
    dialog = page.locator('#labOriginal')
    dialog.locator('[role=status]').filter(has_text='已核对原件').or_(
        dialog.locator('[role=status]').filter(has_text='请关闭')
    ).first.wait_for()
    assert dialog.evaluate(
        "e=>e.matches(':modal') && e.contains(document.activeElement) && e.scrollWidth<=e.clientWidth+1"
    )
    effect = '资金影响未知' if wanted['row'][2] == '12.34' else '无资金变动'
    assert '方向未知' in dialog.locator('h2').inner_text() and effect in dialog.inner_text()
    article = dialog.locator('article')
    assert article.count() == 1, dialog.inner_text()[:210]
    assert article.locator(':scope > p').inner_text() == f'native.csv · table.csv · 原行 {pos}'
    assert article.locator('dl').evaluate("dl=>Array.from(dl.children,n=>[n.tagName,n.textContent])") == [
        item for label, value in source for item in (['DT', label], ['DD', value or '—'])
    ]
    article.locator('summary').click()
    details = article.locator('details').inner_text()
    assert (
        original['sha256'] in details and '来源登记 imported' in details and '原行处置 unresolved' in details
    ), details
    assert dialog.evaluate("e=>e.scrollWidth<=e.clientWidth+1")
    widths = []
    view = page.viewport_size
    if pos == 3:
        for width in [640, 384, view['width']]:
            page.set_viewport_size(dict(width=width, height=640 if width < view['width'] else view['height']))
            dialog.evaluate(
                'e=>new Promise(resolve=>requestAnimationFrame(()=>requestAnimationFrame(()=>resolve(true))))'
            )
            metrics = dialog.evaluate("""e=>{
              const box=e.getBoundingClientRect(), button=e.querySelector('header button').getBoundingClientRect();
              const cells=Array.from(e.querySelectorAll('dd,dt'));
              const bad=cells.filter(c=>c.scrollWidth>c.clientWidth+1 || c.scrollHeight>c.clientHeight+1);
              return {width:innerWidth,overflow:e.scrollWidth-e.clientWidth,clipped:bad.length,
                font:Math.min(...cells.map(c=>parseFloat(getComputedStyle(c).fontSize))),
                fits:box.left>=0 && box.right<=innerWidth && button.top>=0 && button.bottom<=innerHeight};
            }""")
            widths.append(metrics)
            assert (
                metrics['width'] == width
                and metrics['overflow'] <= 1
                and metrics['clipped'] == 0
                and metrics['font'] >= 14
                and metrics['fits']
            ), metrics
        emit(originalWidths=widths)
    if pos == 3:
        page.keyboard.press('Escape')
    else:
        dialog.locator('header button').click()
    assert not dialog.count() and trigger.evaluate('e=>document.activeElement===e')
    emit(
        original=key,
        source='native.csv',
        line=pos,
        cells=len(source),
        nativeContext=context.status,
        unknown=effect,
    )


def check_original(page, key, wanted):
    if wanted['who'] == ['unknown']:
        return check_unoriented(page, key, wanted)
    row = page.locator(f'#labLedger tr[data-flow="{key}"]')
    row.locator('button').click()
    page.wait_for_function("state.ctx?.phase==='ready' || state.ctx?.phase==='error'")
    assert page.evaluate("state.ctx.phase==='ready' && String(state.ctx.flowId)") == key, (
        key,
        page.evaluate(
            "({phase:state.ctx.phase,id:state.ctx.flowId,body:document.querySelector('#ctxDetailContent')?.innerText?.slice(0,200),error:state.ctx.error,notice:document.querySelector('#ctxStatus')?.innerText})"
        ),
    )
    trigger = page.locator(f'.ctx-record[data-id="{key}"],.ctx-peer-record[data-id="{key}"]').first
    assert trigger.count() and trigger.is_visible(), (
        key,
        page.locator('#ctxDetailContent').inner_text()[:180],
    )
    with page.expect_response(
        lambda res: f'/record/{key}?' in res.url and 'check_only=true' not in res.url
    ) as pending:
        trigger.click()
    response = pending.value
    assert response.ok, response.status
    (original,) = response.json()['originals']
    pos = wanted['origin']
    filename = 'synthetic-terminal.csv'
    assert (original['filename'], original['source_row']) == (filename, pos), (
        original['filename'],
        original['source_row'],
        filename,
        pos,
    )
    assert (original.get('sheet') or original['member_path']) == 'table.csv', (
        original.get('sheet'),
        original['member_path'],
    )
    cells = [(x['header'], x['value']) for x in original['cells']]
    source = list(wanted['fields'].items())
    assert cells == source, (key, cells, source)
    article = page.locator('#ctxDetailContent > article')
    article.wait_for()
    assert (
        article.count() == 1 and article.locator('p').inner_text() == f'{filename} · table.csv · 原行 {pos}'
    ), article.locator('p').inner_text()
    shown = article.locator('dl').evaluate("dl=>Array.from(dl.children,n=>[n.tagName,n.textContent])")
    assert shown == [item for label, value in source for item in (['DT', label], ['DD', value or '—'])], (
        key,
        shown,
    )
    page.click('#ctxDetailBack')
    page.click('#ctxClose')
    page.wait_for_function('state.ctx.closed && state.ctx.phase==="closed"')
    emit(original=key, source=filename, line=pos, cells=len(cells))


def original_faults(page, accounts, expected):
    key, other = [k for k, r in expected.items() if r['who'] == ['unknown']]
    ordinary = next(k for k, r in expected.items() if r['tag'] == 'SYN-OUT')
    open_node(page, accounts['unknown'])
    result = page.evaluate(
        (HERE / 'original_faults.js').read_text(),
        dict(key=key, other=other, ordinary=ordinary, accounts=accounts),
    )
    emit(originalFaults=result)
    assert not result['failures'], result['failures']
    assert len(result['denied']) == 11 and result['checks'] == 29 and len(result['holds']) == 6
    page.click('#btnCloseDrawer')


def browse(page, kind, account, expected, selected):
    target = {key for key, row in expected.items() if kind in row['who']}
    t = time.perf_counter()
    first = open_node(page, account)
    opening = round((time.perf_counter() - t) * 1000, 2)
    emit(
        node=kind,
        actual=len(first['ids']),
        expected=len(target),
        phase=first['phase'],
        first=first['rows'],
        status=first.get('notice'),
        opening=opening,
    )
    assert first['phase'] == 'ready' and len(first['ids']) == len(target) and set(first['ids']) == target, (
        kind
    )
    order = sorted(target, key=int)
    assert first['ids'] == order and '按来源编号升序' in first['status']
    assert first['rows'] == min(len(target), 50)
    for mode in ['observations', 'events']:
        seen = set()
        for step in range(1, 1 + (len(target) + 49) // 50):
            ok = page.evaluate('([n,m])=>ledgerLab.current.read(n,m)', [step, mode])
            assert ok, page.locator('#labLedger p').inner_text()
            rows = page.evaluate("""()=>ledgerLab.current.rows.map((row,i)=>({
                id:String(row.id),members:row.observation_ids.map(String),
                fields:[row.payer_account,row.payee_account,row.amount,row.currency,row.summary],
                cells:Array.from(document.querySelectorAll('#labLedger tbody tr')[i].cells,c=>c.textContent),
                source:row.source_ledger?.direction
            }))""")
            assert len(rows) == min(50, len(target) - len(seen))
            if mode == 'observations':
                assert [r['id'] for r in rows] == order[50 * (step - 1) : 50 * step]
            for entry in rows:
                key = entry['id']
                assert key in target and key not in seen and entry['members'] == [key]
                seen.add(key)
                assert entry['fields'] == expected[key]['row'], (
                    kind,
                    key,
                    entry['fields'],
                    expected[key]['row'],
                )
                cells = entry['cells']
                assert cells[1] == key and cells[-1] == entry['fields'][-1]
                value, unit = entry['fields'][2:4]
                # Declared synthetic values have two decimals and no grouping.
                assert unit in ('CNY', 'EUR') and cells[5] == ('¥' if unit == 'CNY' else 'EUR ') + value, (
                    cells
                )
                if kind == 'unknown':
                    assert entry['source'] == 'unknown' and '方向未知' in cells[-2], cells
                    assert ('资金影响未知' in cells[-2]) == (value == '12.34'), cells
                for side in (0, 1):
                    assert cells[3 + side] == (entry['fields'][side] or '未提供'), cells
                if mode == 'observations' and key in selected:
                    check_original(page, key, expected[key])
                    selected.remove(key)
        assert seen == target
        emit(node=kind, mode=mode, verified=len(seen), pages=step)
    page.click('#btnCloseDrawer')
    assert page.evaluate('!ledgerLab.current')


def run(args):
    from app import main

    mount(main.app, all_tools=True)
    server, thread, url, _ = serve(0, args.wasm)
    try:
        accounts, expected = fixture(url, args.count)
        with sync_playwright() as pw:
            browser = pw.chromium.launch(executable_path=args.browser)
            errors = []
            page = browser.new_page(viewport={'width': 1600, 'height': 1000})
            page.set_default_timeout(90000)
            page.on('pageerror', lambda error: errors.append(str(error)))
            page.goto(url + '/lab/')
            page.wait_for_function("document.documentElement.dataset.canvasLab==='ready'")
            audit(page, accounts, expected)
            if args.source_faults:
                original_faults(page, accounts, expected)
            if args.faults:
                targets = {
                    kind: [key for key, row in expected.items() if kind in row['who']]
                    for kind in ('mixed', 'unknown')
                }
                result = page.evaluate(
                    (HERE / 'terminal_faults.js').read_text(), dict(accounts=accounts, **targets)
                )
                emit(terminalChecks=result)
                assert not result['problems'], result['problems']
                assert len(result['denied']) == 21 and len(result['held']) == 3
            failures = []
            wanted = {'SYN-SINGLE-0000', 'SYN-SINGLE-%04d' % (args.count - 1), 'SYN-ONLY', 'SYN-NAME'}
            selected = {
                k
                for k, row in expected.items()
                if args.originals and (row['tag'] in wanted or row['who'] == ['unknown'])
            }
            if args.originals:
                assert len(selected) == 6
            for kind, account in accounts.items():
                try:
                    browse(page, kind, account, expected, selected)
                except AssertionError as error:
                    if not args.diagnose:
                        raise
                    failures.append([kind, str(error)[:200]])
                    page.evaluate('closeDrawer()')
            assert not failures, failures
            assert not selected, selected
            assert not errors, errors
            browser.close()
    finally:
        stop_service(server, thread)


if __name__ == '__main__':
    cli = argparse.ArgumentParser()
    cli.add_argument('--wasm', required=True, type=Path)
    cli.add_argument('--browser', default='/usr/bin/chromium')
    cli.add_argument('--count', type=int, default=5)
    cli.add_argument('--originals', action='store_true', help='Open six representative original articles')
    cli.add_argument(
        '--source-faults', action='store_true', help='Hold, close and deny unknown original requests'
    )
    cli.add_argument('--faults', action='store_true', help='Interrupt or alter tracked account pages')
    cli.add_argument('--diagnose', action='store_true', help='Check the other account types before failing')
    args = cli.parse_args()
    if args.faults and args.count < 51:
        cli.error('Use at least 51 one-sided records for interrupted reads')
    if not 2 <= args.count <= 1000:
        cli.error('Use 2 to 1000 one-sided records')
    with tempfile.TemporaryDirectory(prefix='canvas-terminals-') as tmp:
        os.environ['FUND_DATA_DIR'] = tmp
        run(args)
