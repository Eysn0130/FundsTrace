"""Trusted selection, drawer opening, paging and article latency over the same
synthetic live backend. Serial, fresh browser profiles, opposite block order.
"""

import argparse
from collections import defaultdict
import hashlib
import json
import math
import os
from pathlib import Path
from statistics import median
import tempfile
import time
from urllib.parse import urlsplit

from playwright.sync_api import sync_playwright

from interaction_lab import idle
from lab import HERE, Peak, serve, stop_service
from ledger_input import install, prepare, oracle
from ledger_report import validate_transport


def emit(**row):
    print(json.dumps(row, ensure_ascii=False, separators=(',', ':')), flush=True)


def digest(values):
    return hashlib.sha256(
        json.dumps(values, ensure_ascii=False, sort_keys=True, separators=(',', ':')).encode()
    ).hexdigest()


def measures(values):
    if not values:
        return None
    ordered = sorted(values)
    return dict(
        n=len(ordered),
        median=round(median(ordered), 2),
        p95=round(ordered[math.ceil(0.95 * len(ordered)) - 1], 2),
        worst=round(ordered[-1], 2),
    )


def summarize(rows):
    result = {}
    by = defaultdict(list)
    for r in rows:
        by[(r['kind'], r['name'])].append(r)
    for (kind, name), items in sorted(by.items()):
        result[kind + '/' + name] = {
            k: measures([r[k] for r in items if r[k] is not None])
            for k in ('elapsed', 'queue', 'worst', 'event')
        }
    return result


def full(page, expected, nodes, edges, base):
    data = json.loads(page.evaluate('JSON.stringify(pagingProbe.inventory())'))
    assert not data['fallbacks']
    framed = len(nodes) >= 8000
    assert data['frame'] == framed
    assert data['streams'] >= 1 if framed else data['streams'] == 0, data['streams']
    if base:
        assert data['updates'] == 0
    else:
        assert data['updates'] >= 2 and data['wasmBytes'] > 0
    complete = set(expected) | {i for ids, _ in edges.values() for i in ids}
    for k in ['published', 'tracked']:
        assert len(data[k]) == len(complete) and set(data[k]) == complete
    assert {item[0] for item in data['drawn']} == nodes and len(data['drawn']) == len(nodes)
    seen = set()
    for a, b, ids, totals, label in data['links']:
        want, amounts = edges[(a, b)]
        assert (a, b) not in seen and len(ids) == len(want) and set(ids) == want and label
        seen.add((a, b))
        assert totals == [
            dict(currency=u, amount=format(value, '.2f')) for u, value in sorted(amounts.items())
        ]
    assert seen == set(edges)
    g = data['data']
    # Keep complete nested row values. Compare sequence independently
    # from grouping by identity, including wire and G6 order in every view.
    g['nodes'].sort(key=lambda row: row['account'])
    g['edges'].sort(key=lambda row: (row['source'], row['target']))
    g['tracked_ids'].sort(key=int)
    return dict(
        content=digest(g),
        models=digest([sorted(data['drawn']), sorted(data['links'])]),
        nodes=len(nodes),
        edges=len(edges),
        ids=len(complete),
        streams=data['streams'],
        frame=data['frame'],
        wasm=data['wasmBytes'],
        updates=data['updates'],
    )


def verify(page, kind, mode, step, expected):
    got = page.evaluate('mode=>pagingProbe.capture(mode)', mode)
    count = len(expected)
    assert len(got['members']) == count and set(got['members']) == set(expected)
    assert got['page'] == step and len(got['rows']) == min(50, count - 50 * (step - 1))
    assert got['last'] == (step == math.ceil(count / 50)) and got['first'] == (step == 1)
    assert f'第 {step} / {math.ceil(count / 50)} 页' in got['status'] and f'共 {count} ' in got['status']
    if kind != 'edge':
        ordered = sorted(expected, key=int)
        assert got['members'] == ordered
        if mode != 'events':
            keys = [r[2][0] if mode == 'relations' else r[0] for r in got['rows']]
            assert keys == ordered[50 * (step - 1) : 50 * step]
    ids = set()
    for item in got['rows']:
        if mode == 'relations':
            src, dst, (key,), amounts = item
            payer, payee, amount, unit, _ = expected[key]['row']
            assert (src, dst) == (payer, payee) and amounts == [dict(currency=unit, amount=amount)]
        else:
            key, group, *fields = item
            assert group == [key] and fields[:5] == expected[key]['row']
            if expected[key]['who'] == ['unknown']:
                assert fields[5:] == ['unknown', 'unknown' if fields[2] == '12.34' else 'no_movement']
        assert key in expected and key not in ids
        ids.add(key)
    return ids, got['rows']


def sample(page, rows, kind, name, action, total, mode=None, step=1):
    job = dict(name=name, mode=mode, page=step, count=min(50, total - 50 * (step - 1)), total=total)
    page.evaluate('job=>pagingProbe.arm(job)', job)
    action()
    stats = page.evaluate('pagingProbe.finish()')
    entry = dict(kind=kind, name=name, mode=mode, page=step, **stats)
    rows.append(entry)
    return entry


def page_walk(page, rows, kind, expected, complete):
    total = len(expected)
    initial = 'events' if kind == 'edge' else 'observations'
    result = {}
    modes = [initial]
    if complete:
        modes.append('observations' if initial == 'events' else 'events')
        if kind == 'fan':
            modes.append('relations')
    for mode in modes:
        name = 'page' if mode == initial else mode + 'Page'
        seen = set()
        values = []
        pages = math.ceil(total / 50) if complete else min(2, math.ceil(total / 50))
        for step in range(1, pages + 1):
            if step > 1 or mode != initial:
                selector = '[data-next]' if step > 1 else f'[data-kind={mode}]'
                sample(
                    page,
                    rows,
                    kind,
                    name,
                    lambda: page.locator('#labLedger ' + selector).click(),
                    total,
                    mode,
                    step,
                )
            ids, chunk = verify(page, kind, mode, step, expected)
            assert not seen.intersection(ids)
            seen.update(ids)
            values.extend(chunk)
        if complete:
            assert seen == set(expected)
        result[mode] = dict(
            members=digest(sorted(values, key=str)), sequence=digest(values), count=len(values)
        )
    return result


def article(page, rows, expected):
    kind = 'unknown'
    checked = {}
    for key, entry in expected.items():
        handle = page.locator(f'#labLedger tr[data-flow="{key}"] button')
        sample(page, rows, kind, 'article', handle.click, len(expected))
        modal = page.locator('#labOriginal')
        assert modal.evaluate(
            "e=>e.matches(':modal') && e.contains(document.activeElement) && e.scrollWidth<=e.clientWidth+1"
        )
        body = modal.locator('article')
        cells = body.locator('dl').evaluate('dl=>Array.from(dl.children,c=>c.textContent)')
        assert cells == [text for label, val in entry['fields'].items() for text in (label, val or '—')]
        assert body.locator(':scope > p').inner_text() == f"native.csv · table.csv · 原行 {entry['origin']}"
        checked[key] = digest(cells)
        sample(page, rows, kind, 'articleClose', modal.locator('header button').click, len(expected))
        assert handle.evaluate('e=>document.activeElement===e')
    return checked


def action(page, rows, kind, expected, complete):
    coords = page.evaluate('kind=>pagingProbe.focus(kind)', kind)
    target = coords['client']
    total = len(expected)
    if complete:
        visual = page.evaluate("""async ()=>{
          const scene=await sceneDigest(), view=await auditVisibleFrame();
          const {overlays,blocked,...detail}=view;
          return {scene,view:detail,overlays:overlays.length,blocked:blocked.length,clarity:clarity()};
        }""")
        visual['posture'] = coords['posture']
    else:
        visual = None
    page.mouse.move(target['x'], target['y'])
    start = sample(page, rows, kind, 'pick', lambda: page.mouse.click(target['x'], target['y']), total)
    # The native ribbon accepts Enter only from the focused graph container.
    page.locator('#graphContainer').focus()
    mode = 'events' if kind == 'edge' else 'observations'
    opened = sample(page, rows, kind, 'open', lambda: page.keyboard.press('Enter'), total, mode)
    rows.append(
        dict(
            kind=kind,
            name='pickAndOpen',
            elapsed=opened['end'] - start['start'],
            queue=start['queue'],
            worst=max(start['worst'], opened['worst']),
            event=max([v for v in [start['event'], opened['event']] if v is not None], default=None),
        )
    )
    pages = page_walk(page, rows, kind, expected, complete)
    originals = article(page, rows, expected) if kind == 'unknown' else None
    sample(page, rows, kind, 'close', lambda: page.locator('#btnCloseDrawer').click(), total)
    return dict(pages=pages, articles=originals, view=visual, font=coords['font'], clipped=coords['clipped'])


def retained(client):
    client.send('HeapProfiler.collectGarbage')
    heap = client.send('Runtime.getHeapUsage')
    dom = client.send('Memory.getDOMCounters')
    return dict(heap=heap['usedSize'], backing=heap.get('backingStorageSize'), **dom)


def profile(pw, url, args, setup, base, block):
    arm = 'nativePager' if base else 'rustPager'
    accounts, records, peers, number = setup
    rows, errors, walks = [], [], []
    peak = Peak(timeline=True)
    with peak:
        browser = pw.chromium.launch(executable_path=args.browser)
        try:
            page = browser.new_page(viewport={'width': 1600, 'height': 1000})
            page.set_default_timeout(180000)
            page.on('pageerror', lambda error: errors.append(str(error)))
            transport, responses = [], []

            def observe(response):
                if urlsplit(response.url).path == '/api/graph':
                    request = response.request.headers.get('x-fundstrace-graph', '')
                    responses.append(
                        dict(
                            status=response.status,
                            media=response.headers.get('content-type', '').split(';')[0],
                            versioned=request.startswith('rows-v1'),
                            base=request.startswith('rows-v1:'),
                        )
                    )

            def note(stage):
                summary = page.evaluate('last=>pagingProbe.transfer(last)', stage == 'restore')
                transport.append(dict(stage=stage, reads=list(responses), **summary))
                responses.clear()

            page.on('response', observe)
            start = time.monotonic()
            page.goto(url + ('/lab/ledger-control' if base else '/lab/'))
            page.wait_for_function(
                "n=>state.lastGraph?.nodes.length===n && !state.firstScreen && !layoutJob", arg=args.n
            )
            if not base:
                page.wait_for_function("document.documentElement.dataset.canvasLab==='ready'")
            assert page.evaluate("!!window.ledgerLab && G6.version==='4.8.19' && !!window.canvasExact")
            assert page.evaluate("!!window.canvasDelta") != base
            idle(page)
            cold = (time.monotonic() - start) * 1000
            for name in ['check.js', 'paging_probe.js']:
                page.add_script_tag(path=HERE / name)
            note('open')
            leaf = page.evaluate(
                'o=>pagingProbe.setup(o)', dict(accounts=accounts, peers=peers, number=number)
            )
            idle(page)
            nodes, edges = oracle(accounts, records, peers, number, leaf)
            assert len(nodes) == len(edges) == args.n
            # Drive the same two real membership commits before measurement.
            # The first withdraws a single posting, the second restores it.
            key = next(k for k, v in records.items() if v['tag'] == 'SYN-SINGLE-0000')
            for flag in [False, True]:
                changed = page.evaluate(
                    "([k,include])=>FundsCanvasEditor.membership.set([k],include)", [key, flag]
                )
                assert changed['ok'] and changed['status'] == 'confirmed'
                idle(page)
                assert page.evaluate('k=>state.lastGraph.tracked_ids.map(String).includes(k)', key) == flag
                note('restore' if flag else 'remove')
            page.remove_listener('response', observe)
            emit(transportTrace=arm, block=block, observations=transport)
            validate_transport(transport, args.n)
            graph = full(page, records, nodes, edges, base)
            emit(opened=arm, block=block, coldMs=round(cold, 2), inventory=graph)
            client = page.context.new_cdp_session(page)
            begin = retained(client)
            first_use = None
            orders = ['mixed', 'edge', 'fan', 'unknown']
            interactions_start = time.monotonic()
            for i in range(args.rounds):
                current = {}
                for kind in orders:
                    selected = {k: v for k, v in records.items() if kind in v['who']}
                    assert len(selected) == (2 if kind == 'unknown' else args.size)
                    mark = len(rows)
                    current[kind] = action(page, rows, kind, selected, args.all_pages or i == 0)
                    emit(
                        arm=arm,
                        block=block,
                        round=i + 1,
                        kind=kind,
                        actions=len(rows),
                        ms=round(rows[-1]['end'] - rows[mark]['start'], 1),
                        openMs=round(rows[mark + 1]['elapsed'], 1),
                    )
                walks.append(current)
                if i == 0 and args.rounds > 1:
                    first_use = retained(client)
            interactions_end = time.monotonic()
            after = retained(client)
            assert not errors, errors
            assert page.evaluate("!ledgerLab.current && ledgerLab.stats.denied===0 && !state.graphLoading")
            final = full(page, records, nodes, edges, base)
            assert final['content'] == graph['content']
            assert page.evaluate("!document.querySelector('#labOriginal')")
            client.detach()
        finally:
            browser.close()
    memory = peak.results()
    if not args.route_timing:
        for entry in rows:
            entry.pop('service', None)
    emit(
        measured=arm,
        block=block,
        coldMs=round(cold, 2),
        memory=memory,
        active=peak.window(interactions_start, interactions_end),
        start=begin,
        firstUse=first_use,
        transport=transport,
        end=after,
        opening=graph,
        final=final,
        walks=walks,
        timings=rows,
    )
    return dict(arm=arm, walks=walks, rows=rows, graph=graph, final=final, memory=memory, cold=cold)


def compare(left, right):
    assert left['arm'] != right['arm'] and len(left['walks']) == len(right['walks'])
    diffs = []
    for stage in ('graph', 'final'):
        for key in ('content', 'models', 'nodes', 'edges', 'ids'):
            if left[stage][key] != right[stage][key]:
                diffs.append([stage, key])
    for i, (a, b) in enumerate(zip(left['walks'], right['walks'], strict=True), 1):
        assert a.keys() == b.keys()
        for kind, v in a.items():
            right_item = b[kind]
            assert v['pages'].keys() == right_item['pages'].keys()
            for mode, page in v['pages'].items():
                for key in ('members', 'sequence', 'count'):
                    if page[key] != right_item['pages'][mode][key]:
                        diffs.append([i, kind, 'pages', mode, key])
            for label in ['articles', 'font', 'clipped']:
                if v[label] != right_item[label]:
                    diffs.append([i, kind, label])
            if v['view']:
                for key in ('scene', 'view', 'clarity', 'posture'):
                    for name, value in v['view'].get(key, {}).items():
                        if value != right_item['view'][key][name]:
                            diffs.append([i, kind, key, name])
                for key in ('overlays', 'blocked'):
                    if v['view'][key] != right_item['view'][key]:
                        diffs.append([i, kind, key])
    return diffs


def run(args):
    from app import main

    install(main.app)
    if args.route_timing:
        from response_clock import ResponseClock

        main.app.add_middleware(ResponseClock)
    server, thread, url, _ = serve(0, args.wasm, stable_wire=args.stable_wire)
    try:
        fixture = prepare(url, args.n, args.size)
        emit(
            fixture=args.n,
            size=args.size,
            rounds=args.rounds,
            blocks=args.blocks,
            allPages=args.all_pages,
            stableWire=args.stable_wire,
            routeTiming=args.route_timing,
        )
        results = defaultdict(list)
        differences = []
        with sync_playwright() as pw:
            for block in range(args.blocks):
                arms = (True, False) if block % 2 == 0 else (False, True)
                pair = []
                for base in arms:
                    item = profile(pw, url, args, fixture, base, block + 1)
                    pair.append(item)
                    results[item['arm']].extend(item['rows'])
                delta = compare(*pair)
                emit(block=block + 1, differences=delta)
                differences.append(delta)
        for arm, values in results.items():
            emit(summary=arm, metrics=summarize(values))
        if args.strict and any(differences):
            raise AssertionError('Preserved matched differences')
    finally:
        stop_service(server, thread)


if __name__ == '__main__':
    cli = argparse.ArgumentParser()
    cli.add_argument('--wasm', required=True, type=Path)
    cli.add_argument('--browser', default='/usr/bin/chromium')
    cli.add_argument('--n', type=int, default=8000)
    cli.add_argument('--size', type=int, default=501)
    cli.add_argument('--rounds', type=int, default=10)
    cli.add_argument('--blocks', type=int, default=2)
    cli.add_argument('--strict', action='store_true')
    cli.add_argument('--route-timing', action='store_true', help='measure isolated ASGI response headers')
    cli.add_argument('--all-pages', action='store_true', help='repeat full walks in every round')
    cli.add_argument('--stable-wire', action='store_true', help='separate ordered diagnostic only')
    args = cli.parse_args()
    if not 5 <= args.size <= 1000 or args.n < args.size + 16 or min(args.blocks, args.rounds) < 1:
        cli.error('Use size 5..1000, at least size+16 accounts, positive rounds and blocks')
    with tempfile.TemporaryDirectory(prefix='canvas-paging-') as root:
        os.environ['FUND_DATA_DIR'] = root
        run(args)
