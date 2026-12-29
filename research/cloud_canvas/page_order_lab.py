"""Ordered node pages on both sides of a pair of adjacent wide source IDs."""

import argparse
import os
from pathlib import Path
import tempfile

from playwright.sync_api import sync_playwright

from lab import serve, stop_service
from terminal_lab import open_node
from workbench import mount


def fixture():
    from app import db

    # Forty-nine ordinary IDs place two adjacent integers which round to
    # the same double in slots 50 and 51. Every pair of peers is reciprocal.
    first = [i * i + 9 for i in range(49)] + [2**53 + i for i in range(5)]
    records = {}
    routes = []
    params = []
    for i, key in enumerate(first):
        peer = 'Synthetic-' + str(i // 2)
        src, dst = ('Origin', peer) if i % 2 == 0 else (peer, 'Origin')
        keys = [str(key), str(2**63 - 1 - i)]
        routes.append([src, dst, keys])
        for j, token in enumerate(keys):
            amount, unit = ('0.17', 'CNY') if j == 0 else ('0.31', 'EUR')
            tag = f'SYN-PAGE-{i}-{j}'
            records[token] = [src, dst, amount, unit, tag]
            params.append((int(token), tag, src, dst, amount, unit))
    db.executemany(
        """insert into flows(id,case_id,trade_no,trade_time,payer_account,payee_account,
            self_account,amount,currency,summary)
            values (?,1,?,timestamp '2026-07-02',?,?,?,?,?,?)""",
        [(key, tag, a, b, a, amount, unit, tag) for key, tag, a, b, amount, unit in reversed(params)],
    )
    db.x('insert into tracked_flows(case_id,flow_id,canvas_id) select 1,id,0 from flows where case_id=1')
    return records, routes


def inventory(page):
    return page.evaluate("""()=>{
      const lists=edges=>edges.map(e=>[e.source,e.target,e.ids.map(String)]);
      const ix=state.graphView.fullIndex;
      return {wire:lists(state.lastGraph.edges),drawn:lists(state.graph.getEdges().map(e=>e.getModel().data)),
        index:lists([...ix.incidentEdges.get('Origin')].map(k=>ix.edgeByKey.get(k)))};
    }""")


def check(page, records, routes):
    before = inventory(page)
    for edges in before.values():
        assert sorted([a, b, sorted(ids, key=int)] for a, b, ids in edges) == sorted(routes)
    keys = sorted(records, key=int)
    assert keys[49:51] == [str(2**53), str(2**53 + 1)]
    node = open_node(page, 'Origin')
    print(
        'First node page',
        node['phase'],
        node['rows'],
        'members',
        len(node['ids']),
        'same set',
        set(node['ids']) == set(keys),
        'same order',
        node['ids'] == keys,
        'boundary correct',
        node['ids'][49:51] == keys[49:51],
        flush=True,
    )
    assert node['phase'] == 'ready' and node['rows'] == 50
    assert len(node['ids']) == len(keys) and set(node['ids']) == set(keys)
    assert node['ids'] == keys
    for mode in ('observations', 'events', 'relations'):
        seen = {}
        for n in [2, 1, 2] if mode == 'relations' else [3, 1, 2, 1]:
            assert page.evaluate('([n,m])=>ledgerLab.current.read(n,m)', [n, mode])
            rows = page.evaluate(
                """mode=>ledgerLab.current.rows.map((r,i)=>{
              const tr=document.querySelectorAll('#labLedger tbody tr')[i];
              if(mode==='relations') {
                if(tr.dataset.relation!==edgeKey(r)) throw Error('relation changed');
                return [r.source,r.target,r.ids.map(String)];
              }
              if(tr.dataset.flow!==String(r.id) || tr.cells[1].textContent!==String(r.id) ||
                  r.observation_ids.length!==1 || String(r.observation_ids[0])!==String(r.id))
                throw Error('ID changed');
              return [String(r.id),[r.payer_account,r.payee_account,r.amount,r.currency,r.summary]];
            })""",
                mode,
            )
            assert seen.setdefault(n, rows) == rows
            part = slice(50 * (n - 1), 50 * n)
            if mode == 'relations':
                assert [[a, b, sorted(ids, key=int)] for a, b, ids in rows] == routes[part]
            else:
                if mode == 'observations':
                    assert [k for k, _ in rows] == keys[part]
                else:
                    # Event order belongs to the server. Repeated pages are checked below.
                    assert len(rows) == len(keys[part])
                assert all(value == records[key] for key, value in rows)
            assert inventory(page) == before
        if mode == 'events':
            assert sorted([key for batch in seen.values() for key, _ in batch], key=int) == keys
    page.click('#btnCloseDrawer')
    assert inventory(page) == before
    print(
        'Verified 108 exact observations, 54 routes, two reciprocal pages and unchanged native order',
        flush=True,
    )


def run(args):
    from app import main

    mount(main.app, all_tools=True)
    server, thread, url, _ = serve(0, args.wasm)
    try:
        records, routes = fixture()
        with sync_playwright() as pw:
            browser = pw.chromium.launch(executable_path=args.browser)
            try:
                page = browser.new_page(viewport={'width': 1600, 'height': 1000})
                page.set_default_timeout(90000)
                errors = []
                page.on('pageerror', lambda error: errors.append(str(error)))
                page.goto(url + '/lab/')
                page.wait_for_function("document.documentElement.dataset.canvasLab==='ready'")
                check(page, records, routes)
                page.evaluate('loadGraph(false,caseContext())')
                check(page, records, routes)
                assert not errors, errors
            finally:
                browser.close()
    finally:
        stop_service(server, thread)


if __name__ == '__main__':
    cli = argparse.ArgumentParser()
    cli.add_argument('--wasm', required=True, type=Path)
    cli.add_argument('--browser', default='/usr/bin/chromium')
    args = cli.parse_args()
    with tempfile.TemporaryDirectory(prefix='canvas-order-') as root:
        os.environ['FUND_DATA_DIR'] = root
        run(args)
