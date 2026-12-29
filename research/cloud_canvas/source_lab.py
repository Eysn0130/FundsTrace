"""Use synthetic original CSV rows and verified two-ledger pairs on /lab/."""

import argparse
from datetime import datetime, timedelta
from decimal import Decimal
import json
import os
from pathlib import Path
from statistics import median
import sys
import tempfile
import time

import httpx
from playwright.sync_api import sync_playwright

from lab import HERE, Peak, serve, stop_service
from summarize import p95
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
        directions, entities, numbers = {}, {}, {}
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
                # Bind the generator's raw endpoints to the case's own identifiers
                # before looking at any graph. The fixture uses a single bank.
                ends = []
                for prefix, field in [('payer', '付款账号'), ('payee', '收款账号')]:
                    number = source[1][field]
                    account = row[prefix + '_account']
                    assert row['raw_' + prefix + '_account'] == number, (
                        prefix,
                        number,
                        row.get('raw_' + prefix + '_account'),
                    )
                    assert isinstance(account, str) and account
                    assert entities.setdefault(number, account) == account
                    assert numbers.setdefault(account, number) == number
                    ends.append(account)
                expected[str(row['id'])] = source
                directions[str(row['id'])] = tuple(ends)
        assert not ground and len(expected) == len(records)
        track(client, 1, [{'id': k} for k in expected])
    assert len(entities) == (count + 1 if fan else 2)
    return expected, directions, [{'amount': format(totals[k], '.2f'), 'currency': k} for k in sorted(totals)]


def check_record(page, key, expected):
    row_number, source = expected[key]
    start = time.perf_counter()
    page.locator(f'#labLedger tr[data-flow="{key}"] button').click()
    page.wait_for_function("state.ctx?.phase==='ready' || state.ctx?.phase==='error'")
    assert page.evaluate("state.ctx.phase==='ready'")
    assert page.evaluate("String(state.ctx.flowId)") == key
    context_ready = time.perf_counter()
    button = page.locator(f'.ctx-record[data-id="{key}"],.ctx-peer-record[data-id="{key}"]').first
    with page.expect_response(
        lambda r: f'/record/{key}?' in r.url and 'check_only=true' not in r.url
    ) as response:
        button.click()
    originals = response.value.json()['originals']
    assert len(originals) == 1, key
    original = originals[0]
    assert (original['filename'], original['member_path'], original['source_row']) == (
        '目录原件.zip',
        'synthetic-pairs.csv',
        row_number,
    ), key
    pairs = [(cell['header'], cell['value']) for cell in original['cells']]
    assert pairs == list(source.items()), (key, pairs)
    page.wait_for_function(
        "s=>document.querySelector('#ctxDetailContent').innerText.includes(s)", arg=source['交易流水号']
    )
    article = page.locator('#ctxDetailContent > article')
    assert article.count() == 1 and article.is_visible()
    assert article.locator('p').inner_text() == f'目录原件.zip · synthetic-pairs.csv · 原行 {row_number}'
    shown = article.locator('dl').evaluate("""dl=>Array.from(dl.children,c=>[c.tagName,c.textContent])""")
    assert shown == [
        part for field, value in source.items() for part in (['DT', field], ['DD', value or '—'])
    ], (key, shown)
    page.evaluate("()=>new Promise(ok=>requestAnimationFrame(()=>requestAnimationFrame(()=>ok(true))))")
    article_ready = time.perf_counter()
    page.click('#ctxDetailBack')
    page.click('#ctxClose')
    closed = time.perf_counter()
    print('verified source row', row_number, 'for', key, flush=True)
    return [
        1000 * (right - left)
        for left, right in [
            (start, context_ready),
            (context_ready, article_ready),
            (start, article_ready),
            (start, closed),
        ]
    ]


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


class OriginalVisits:
    """Controller-side timing includes response, independent checks and DOM work."""

    def __init__(self, page):
        self.page = page
        self.session = page.context.new_cdp_session(page)
        self.session.send('Performance.enable')
        self.rows = []
        self.memory(True)

    def memory(self, collect):
        if collect:
            self.session.send('HeapProfiler.collectGarbage')
            self.session.send('HeapProfiler.collectGarbage')
        metrics = self.session.send('Performance.getMetrics')['metrics']
        live = {
            r['name']: int(r['value'])
            for r in metrics
            if r['name'] in ('JSHeapUsedSize', 'Nodes', 'JSEventListeners')
        }
        assert len(live) == 3
        print(json.dumps(dict(visited=len(self.rows), collected=collect, **live)), flush=True)

    def report(self, expected, peak):
        assert len(self.rows) == len(expected)
        self.memory(True)
        summary = {
            k: [median(v), p95(v), max(v)]
            for k, v in zip(
                ('context', 'original', 'present', 'close'), zip(*self.rows, strict=True), strict=True
            )
        }
        print(json.dumps(dict(originals=len(self.rows), ms=summary, **peak.results())), flush=True)
        self.session.detach()


def pages(page, expected, directions, kind, count, fan, visit=None):
    seen = set()
    refs = set()
    order = sorted(expected, key=int)
    for n in range(1, (count + 49) // 50 + 1):
        ok = page.evaluate('([p,k])=>ledgerLab.current.read(p,k)', [n, kind])
        assert ok, page.locator('#labLedger p').inner_text()
        rows = page.evaluate('ledgerLab.current.rows')
        assert len(rows) == min(50, count - 50 * (n - 1))
        if kind == 'observations' and fan:
            assert [str(r['id']) for r in rows] == order[50 * (n - 1) : 50 * n]
        selector = '#edgeTbody tr[data-flow-id]' if kind == 'events' and not fan else '#labLedger tbody tr'
        assert page.locator(selector).count() == len(rows)
        for row in rows:
            group = [str(k) for k in row['observation_ids']]
            assert len(group) == (1 if kind == 'observations' else 2)
            assert not seen.intersection(group)
            assert str(row['id']) in group
            pair = row['payer_account'], row['payee_account']
            assert all(directions[key] == pair for key in group), (kind, n, pair)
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
        if kind == 'observations' and visit:
            # The native aggregate authority is intentionally bounded. Open
            # the current observation through the visible drawer each time.
            for row in rows:
                key = str(row['id'])
                times = check_record(page, key, expected)
                visit.rows.append(times)
                # Preserve each completed observation if a later press fails.
                # ID and CSV position are independent synthetic identities.
                print(json.dumps(dict(visitMs=times, obs=key, csv=expected[key][0], page=n)), flush=True)
                assert page.evaluate(
                    'p=>ledgerLab.current?.page===p && state.ctx?.closed && state.ctx?.phase==="closed"', n
                )
            assert [str(k) for k in page.evaluate("ledgerLab.current.rows.map(r=>r.id)")] == [
                str(row['id']) for row in rows
            ]
        elif kind == 'observations' and (n == 1 or n == (count + 49) // 50):
            check_record(page, str(rows[-1]['id']), expected)
        if visit:
            visit.memory(False)
        print(kind, n, 'complete', len(seen), flush=True)
    assert seen == set(expected)
    if kind == 'events':
        assert len(refs) == count


def follow_incidence(page, expected, directions, count):
    """Check every pair of independently numbered source rows through the node list."""
    covered = set()
    peers = set()
    directed = set()
    minima = {}
    for key, (_, row) in expected.items():
        ref = row['跨账簿事件参考号']
        minima[ref] = min(minima.get(ref, int(key)), int(key))
    order = sorted(minima.values())
    assert len(order) == count
    for n in range(1, (count + 49) // 50 + 1):
        ok = page.evaluate("n=>ledgerLab.current.read(n,'relations')", n)
        assert ok, page.locator('#labLedger p').inner_text()
        entries = page.evaluate("""()=>ledgerLab.current.rows.map((edge,i)=>{
            const tr=document.querySelectorAll('#labLedger tr[data-relation]')[i];
            const item=state.graphView.edgeItems.get(edgeKey(edge));
            return {source:edge.source,target:edge.target,ids:edge.ids.map(String),
              key:edgeKey(edge),amounts:edge.amount_totals,funds:edge.funds.totals,
              caption:item.getModel().fundsLabel,cells:[...tr.cells].map(c=>c.textContent),
              enabled:!!tr.querySelector('button:enabled') && tr.dataset.relation===edgeKey(edge)};
        })""")
        assert len(entries) == min(50, count - (n - 1) * 50)
        assert [min(map(int, r['ids'])) for r in entries] == order[50 * (n - 1) : 50 * n]
        assert '按最小来源编号升序' in page.locator('#labLedger p').inner_text()
        for entry in entries:
            ids = entry['ids']
            assert len(set(ids)) == len(ids) == 2 and not covered.intersection(ids)
            assert all(directions[k] == (entry['source'], entry['target']) for k in ids), entry['key']
            rows = [expected[k][1] for k in ids]
            a, b = rows
            assert a['跨账簿事件参考号'] == b['跨账簿事件参考号']
            assert a['收款账号'] == b['收款账号'] and a['收款账号'] not in peers
            assert {a['本方账号'], b['本方账号']} == {'SYN-A', a['收款账号']}
            assert entry['amounts'] == [dict(currency=a['交易币种'], amount=a['交易金额'])]
            assert entry['funds'] == [dict(entry['amounts'][0], lower=a['交易金额'], upper=a['交易金额'])]
            assert entry['key'] not in directed and entry['enabled']
            assert entry['cells'] == ['查看流向', entry['source'], entry['target'], entry['caption'], '2']
            covered.update(ids)
            peers.add(a['收款账号'])
            directed.add(entry['key'])
    assert covered == set(expected) and len(peers) == len(directed) == count
    last = entries[-1]
    page.locator('#labLedger tr[data-relation] button').last.press('Enter')
    page.wait_for_function(
        "key=>edgeWorkspace?.key===key && ledgerLab.current?.rows.length===1", arg=last['key']
    )
    assert set(page.evaluate("ledgerLab.current.rows[0].observation_ids.map(String)")) == set(last['ids'])
    page.locator('#labLedger [data-kind=observations]').click()
    page.wait_for_function("ledgerLab.current?.rows.length===2")
    for key in last['ids']:
        check_record(page, key, expected)
    print('source-backed incident relationships', len(directed), 'complete', len(covered), flush=True)


def open_remove_menu(page, trigger, align):
    """Observe the native menu without intercepting clicks, focus or scroll."""
    trigger.evaluate("""button=>{
      const panel=document.querySelector('#drawerBody'),menu=document.querySelector('#edgeMenu');
      const events=[],started=performance.now(),scope=new AbortController();
      function note(what,element) {
        const r=button.getBoundingClientRect();
        events.push([Math.round(performance.now()-started),what,
          element?.id||element?.tagName||'-',Math.round(r.top),Math.round(r.right),
          panel.scrollTop,document.querySelector('#edgeTableScroll')?.scrollTop,
          menu.hidden,button.getAttribute('aria-expanded')]);
      }
      for(const kind of ['pointerdown','click','focusin','scroll','resize'])
        window.addEventListener(kind,e=>note(kind,e.target),
          {passive:true,capture:true,signal:scope.signal});
      const observer=new MutationObserver(records=>{
        for (const change of records) note('hidden from '+change.oldValue,menu);
      });
      observer.observe(menu,{attributeFilter:['hidden'],attributeOldValue:true});
      note('before',button);
      window.sourceMenuResult=()=>{
        scope.abort();observer.disconnect();note('after',document.activeElement);
        const active=edgeWorkspace?.menu;
        return {events,hidden:menu.hidden,focus:document.activeElement?.id,
          bound:edgeWorkspaceIsCurrent(edgeWorkspace),phase:edgeWorkspace?.phase,
          expected:button.dataset.id,actual:String(active?.row.id),same:active?.trigger===button};
      };
    }""")
    if align:
        # A trusted pointer can target a previously clipped row only after
        # scrolling it into view. The app closes menus when the drawer scrolls.
        trigger.scroll_into_view_if_needed()
        page.evaluate(
            "()=>new Promise(done=>requestAnimationFrame(()=>requestAnimationFrame(()=>done(true))))"
        )
    trigger.click()
    state = page.evaluate("""async()=>{
      await new Promise(done=>requestAnimationFrame(()=>requestAnimationFrame(done)));
      const result=window.sourceMenuResult();
      delete window.sourceMenuResult;
      return result;
    }""")
    print('source menu', 'aligned' if align else 'ordinary', state, flush=True)
    if not state['hidden']:
        assert state['actual'] == state['expected'] and state['same'] and state['bound'], state
        assert state['phase'] == 'ready' and state['focus'] == 'edgeRemove', state


def verify_projection(expected, directions, want, actual):
    """Verify each directed edge against generated rows, including the surviving peers after undo."""
    groups = {}
    assert want <= expected.keys() and want <= directions.keys()
    for key in want:
        pair = directions[key]
        keys, events = groups.setdefault(pair, (set(), {}))
        keys.add(key)
        declaration = expected[key][1]
        ref = declaration['跨账簿事件参考号']
        currency, amount = declaration['交易币种'], declaration['交易金额']
        observations, unit, value = events.setdefault(ref, (set(), currency, amount))
        observations.add(key)
        assert (unit, value) == (currency, amount)
    assert len(groups) == len(actual)
    for source, target, members, amounts, ranges in actual:
        pair = (source, target)
        assert pair in groups, pair
        keys, events = groups.pop(pair)
        assert len(members) == len(keys) and set(members) == keys, pair
        totals = {}
        for observations, currency, value in events.values():
            assert len(observations) == 2
            totals[currency] = totals.get(currency, Decimal(0)) + Decimal(value)
        exact = [dict(currency=unit, amount=format(value, '.2f')) for unit, value in sorted(totals.items())]
        assert amounts == exact, (pair, amounts, exact)
        assert ranges == [dict(a, lower=a['amount'], upper=a['amount']) for a in exact], pair
    assert not groups


def removal_history(page, expected, directions, events, fan, align):
    """Exercise the native later-page menu and editor history on a paired event."""
    from interaction_lab import idle

    number = 1 if fan else (events + 49) // 50
    assert page.evaluate("p=>ledgerLab.current.read(p,'events')", number)
    item = page.locator('#edgeTbody tr[data-flow-id]').last
    key = item.get_attribute('data-flow-id')
    serial = expected[key][1]['跨账簿事件参考号']
    group = {k for k, (_, r) in expected.items() if r['跨账簿事件参考号'] == serial}
    assert len(group) == 2 and group == set(
        page.evaluate("ledgerLab.current.rows.at(-1).observation_ids.map(String)")
    )
    complete = set(expected)
    reduced = complete - group
    assert reduced
    page.evaluate("()=>{window.disposedPager=ledgerLab.current;}")
    payments = {r['跨账簿事件参考号']: r for _, r in expected.values()}
    assert len(payments) == events

    def verify(included):
        want = complete if included else reduced
        result = page.evaluate("""()=>{
          const g=state.graph,v=state.graphView,data=state.lastGraph;
          const ids=[],pairs=new Set(),drawn=[];
          const project=e=>[e.source,e.target,e.ids.map(String),e.amount_totals,e.funds.totals];
          for(const item of g.getEdges()){
            const model=item.getModel(),key=edgeKey(model),edge=v.fullIndex.edgeByKey.get(key);
            if(!edge || pairs.has(key) || v.edgeItems.get(key)!==item ||
               model.fundsLabel!==edgeLabel(edge) || JSON.stringify(model.data.ids)!==JSON.stringify(edge.ids))
              throw Error('stale display edge');
            if(model.source!==edge.source || model.target!==edge.target || JSON.stringify(project(edge))!==JSON.stringify(project(model.data)))
              throw Error('relationship facts diverged from index');
            drawn.push(project(model.data));
            pairs.add(key);
            ids.push(...edge.ids.map(String));
          }
          return {tracked:[...state.tracked].map(String),published:data.tracked_ids.map(String),
            drawn,projection:data.edges.map(project),ids,count:pairs.size,events:data.funds.confirmed_event_count,
            observations:data.funds.observation_count,totals:data.funds.totals,
            digest:data.membership_digest,camera:g.get('group').getMatrix(),
            positions:g.getNodes().map(item=>{const m=item.getModel();return [m.id,m.x,m.y];}).sort()};
        }""")
        for name in ['projection', 'drawn']:
            verify_projection(expected, directions, want, result.pop(name))
        for name in ['tracked', 'published', 'ids']:
            assert len(result[name]) == len(want) and set(result[name]) == want, name
        count = len(want) // 2
        assert result['count'] == (count if fan else 1)
        assert result['events'] == count and result['observations'] == len(want)
        # Fixture-only oracle. Each original pair was generated from a
        # single known amount and currency before the synthetic import.
        totals = {}
        for ref, r in payments.items():
            if included or ref != serial:
                c = r['交易币种']
                totals[c] = totals.get(c, Decimal(0)) + Decimal(r['交易金额'])
        assert result['totals'] == [
            dict(currency=c, amount=str(v), lower=str(v), upper=str(v)) for c, v in sorted(totals.items())
        ], result['totals']
        return result

    before = verify(True)
    prior = complete
    short = None
    for action, included in [('remove', False), ('undo', True), ('redo', False), ('undo', True)]:
        want = complete if included else reduced
        with page.expect_response(
            lambda r: r.url.endswith('/api/track/state') and r.request.method == 'PUT'
        ) as pending:
            if action == 'remove':
                open_remove_menu(page, item.locator('.edge-more'), align)
                page.locator('#edgeRemove').click()
            else:
                assert page.evaluate(f'FundsCanvasEditor.history.{action}()') is True
        receipt = pending.value
        assert receipt.status == 200, receipt.status
        body = receipt.request.post_data_json
        for values, goal in [
            (body['expected_ids'], prior),
            (body['desired_ids'], want),
            (receipt.json()['tracked_ids'], want),
        ]:
            assert set(map(str, values)) == goal and len(values) == len(goal), action
        idle(page)
        state = verify(included)
        if action == 'remove':
            assert not page.evaluate("disposedPager.read(1,'observations')")
            page.evaluate('()=>{delete window.disposedPager;}')
            rows = page.evaluate(
                """async keys=>(await api('/api/flows?'+new URLSearchParams({
              case_id:1,canvas_id:0,ids:keys.join(','),granularity:'observations',size:50,page:1
            }))).rows""",
                sorted(group),
            )
            assert {str(row['id']) for row in rows} == group
            for row in rows:
                src = expected[str(row['id'])][1]
                assert (
                    row['trade_no'] == src['交易流水号']
                    and row['amount'] == src['交易金额']
                    and row['currency'] == src['交易币种']
                )
            short = state
        reference = before if included else short
        for field in ('camera', 'positions', 'digest'):
            assert state[field] == reference[field], (action, field)
        positions = {key: (x, y) for key, x, y in before['positions']}
        assert state['camera'] == before['camera'], (action, state['camera'], before['camera'])
        assert {key for key, _, _ in state['positions']} == {
            endpoint for key in want for endpoint in directions[key]
        }
        assert all(positions[key] == (x, y) for key, x, y in state['positions']), action
        if not fan:
            assert state['positions'] == before['positions'], action
        prior = want
    print(
        'paired event removed from page', number, 'members', len(complete), 'undo redo undo exact', flush=True
    )


def run(args):
    from app import main

    if args.challenge and args.events < 2:
        raise ValueError('Page challenge requires two pairs')
    if args.history and args.events < 2:
        raise ValueError('History control requires at least two events')
    if args.all_originals and (args.fan or args.events > 512):
        raise ValueError('all-originals needs one edge within the native 1024-member cap')
    mount(main.app, all_tools=args.all_tools)
    server, thread, url, _ = serve(0, args.wasm)
    try:
        expected, directions, totals = population(url, args.events, args.fan)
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
            if args.challenge:
                page.add_script_tag(path=HERE / 'event_sources.js')
                checks = page.evaluate("fan=>checkEventSources(fan)", args.fan)
                print('Original comparisons', checks, flush=True)
                assert checks['issues'] == [] and len(checks['checked']) == 6
                if len(expected) > 50:
                    assert checks['hold']['reads'] == 2
            pages(page, expected, directions, 'events', args.events, args.fan)
            if args.visit_originals:
                visits = OriginalVisits(page)
                with Peak() as peak:
                    pages(page, expected, directions, 'observations', len(expected), args.fan, visits)
                visits.report(expected, peak)
            else:
                pages(page, expected, directions, 'observations', len(expected), args.fan)
            if args.fan:
                follow_incidence(page, expected, directions, args.events)
            if args.history:
                removal_history(page, expected, directions, args.events, args.fan, args.align_menu)
            assert not errors, errors
            browser.close()
    finally:
        stop_service(server, thread)


if __name__ == '__main__':
    cli = argparse.ArgumentParser()
    cli.add_argument('--events', type=int, default=501)
    cli.add_argument('--fan', action='store_true')
    cli.add_argument('--all-tools', action='store_true')
    cli.add_argument('--all-originals', action='store_true')
    cli.add_argument('--challenge', action='store_true', help='alter paired event replies before publication')
    cli.add_argument(
        '--visit-originals',
        action='store_true',
        help='Open each original through its visible observation and review buttons',
    )
    cli.add_argument(
        '--history',
        action='store_true',
        help='remove a paired event through its menu and travel through membership history',
    )
    cli.add_argument(
        '--align-menu',
        action='store_true',
        help='Scroll the intended native action into view before clicking',
    )
    cli.add_argument('--browser', default='/usr/bin/chromium')
    cli.add_argument('--wasm', type=Path, required=True)
    with tempfile.TemporaryDirectory(prefix='canvas-source-') as tmp:
        os.environ['FUND_DATA_DIR'] = tmp
        run(cli.parse_args())
